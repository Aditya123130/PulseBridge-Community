// Coverage-guided fuzz target for the V8.5 data plane (pb_dataplane.h, ABI 1).
//
// Every call of pb_dp_feed_binary is compared with an independent reference: a
// transcription of pi/protocol.py BinaryFrames.feed and parse_binary that uses a
// growable buffer and a bitwise CRC instead of the library's fixed buffer and
// table. Identity handling follows SerialWorker.exchange. Any difference in frames,
// error counters, error order, rejection events, the accepted frame or the
// identity update aborts, so the sanitizers and the fuzzer both report it.
//
// Input: byte 0 holds options (bit 0 repairs the CRC of every "PB" candidate in a
// chunk so mutations reach the field and identity checks; bits 1-2 select the
// expected boot mode). The rest is a sequence of chunks, each a little-endian
// 16-bit length (masked to 0..8191, so oversized chunks occur; 8191 resets the
// reassembly buffer instead) followed by that many bytes, or fewer at the end.
//
// Builds:
//   clang++ -std=c++20 -g -O1 -fsanitize=fuzzer,address,undefined
//       native/fuzz/dataplane_fuzz.cpp native/dataplane.cpp -o dataplane_fuzz
//   g++ -std=c++20 -g -O1 -fsanitize=address,undefined -DPB_FUZZ_STANDALONE
//       native/fuzz/dataplane_fuzz.cpp native/dataplane.cpp -o dataplane_replay
// (the .github/workflows/v85-development.yml fuzz job adds -ffp-contract=off).
// The standalone build runs files given as arguments, or with --random N SEED runs
// N generated inputs (a quarter of their chunks hold well-formed frames).
#include "../pb_dataplane.h"

#include <array>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {

constexpr std::size_t kFrame = 34;
constexpr std::size_t kMaxRead = 4096;
constexpr std::uint32_t kNonce = 0x01020304u, kRequest = 7u, kBoot = 0xAABBCCDDu;
// Reached-path counts, reported by the standalone driver to show the generated inputs
// get past the CRC and identity checks.
std::uint64_t g_frames = 0, g_accepted = 0, g_rejected = 0;

[[noreturn]] void fail(const char* what) {
    std::fprintf(stderr, "dataplane_fuzz: mismatch: %s\n", what);
    std::abort();
}

void check(bool condition, const char* what) {
    if (!condition) fail(what);
}

std::uint16_t crc_bitwise(const std::uint8_t* data, std::size_t length) {
    std::uint32_t crc = 0xFFFFu;
    for (std::size_t i = 0; i < length; ++i) {
        crc ^= static_cast<std::uint32_t>(data[i]) << 8;
        for (int bit = 0; bit < 8; ++bit) crc = (crc & 0x8000u) ? ((crc << 1) ^ 0x1021u) & 0xFFFFu : (crc << 1) & 0xFFFFu;
    }
    return static_cast<std::uint16_t>(crc);
}

std::uint32_t le32(const std::uint8_t* p) {
    return std::uint32_t{p[0]} | std::uint32_t{p[1]} << 8 | std::uint32_t{p[2]} << 16 | std::uint32_t{p[3]} << 24;
}

struct Expected {
    std::uint32_t format = 0, crc = 0, overflow = 0;
    std::vector<std::uint32_t> order;
    std::vector<std::array<std::uint8_t, kFrame>> frames;
    void error(std::uint32_t kind) {
        std::uint32_t& counter = kind == PB_DP_FORMAT_ERRORS ? format : kind == PB_DP_CRC_ERRORS ? crc : overflow;
        if (counter++ == 0) order.push_back(kind);
    }
};

// pi/protocol.py BinaryFrames: the oracle's behaviour, written independently.
struct ReferenceFrames {
    std::vector<std::uint8_t> buffer;

    Expected feed(const std::uint8_t* chunk, std::size_t length) {
        Expected out;
        if (length > kMaxRead) {
            out.error(PB_DP_PARSER_OVERFLOWS);
            buffer.clear();
            chunk += length - kMaxRead;
            length = kMaxRead;
        }
        buffer.insert(buffer.end(), chunk, chunk + length);
        std::size_t offset = 0;
        const std::size_t end = buffer.size();
        while (offset < end) {
            std::size_t start = end;  // buffer.find(MAGIC, offset)
            for (std::size_t i = offset; i + 1 < end; ++i)
                if (buffer[i] == 'P' && buffer[i + 1] == 'B') { start = i; break; }
            if (start == end) {
                const std::size_t keep = buffer.back() == 'P' ? 1 : 0;
                if (end - offset > keep) out.error(PB_DP_FORMAT_ERRORS);
                offset = end - keep;
                break;
            }
            if (start > offset) out.error(PB_DP_FORMAT_ERRORS);
            offset = start;
            if (end - offset < kFrame) break;
            const std::uint8_t* f = buffer.data() + offset;
            if (crc_bitwise(f, kFrame - 2) != (f[32] | f[33] << 8)) {
                out.error(PB_DP_CRC_ERRORS);
                ++offset;
                continue;
            }
            const auto ppm = static_cast<std::int32_t>(le32(f + 24));
            if (f[2] != 3 || f[3] != 2 || f[28] >= PB_DP_SYMBOLS || f[29] != 1 || f[30] != 0 || f[31] != 0 ||
                ppm > 1'000'000 || ppm < -1'000'000) {
                out.error(PB_DP_FORMAT_ERRORS);
                ++offset;
                continue;
            }
            std::array<std::uint8_t, kFrame> frame{};
            std::memcpy(frame.data(), f, kFrame);
            out.frames.push_back(frame);
            offset += kFrame;
        }
        buffer.erase(buffer.begin(), buffer.begin() + static_cast<std::ptrdiff_t>(offset));
        return out;
    }
};

// SerialWorker.exchange identity checks on the parsed frames of one chunk.
struct ReferenceIdentity {
    std::uint32_t mode;
    bool boot_valid = false, sequence_valid = false;
    std::uint32_t boot = 0, sequence = 0;

    void apply(const Expected& expected, const pb_dp_result& r, const pb_dp_identity& id) {
        std::vector<std::uint8_t> events;
        const std::array<std::uint8_t, kFrame>* taken = nullptr;
        std::uint32_t gap = 0, changed = 0;
        for (const auto& frame : expected.frames) {
            const std::uint8_t* f = frame.data();
            const std::uint32_t b = le32(f + 12), s = le32(f + 16);
            if (le32(f + 4) != kNonce || le32(f + 8) != kRequest) { events.push_back(PB_DP_STALE_REQUEST); continue; }
            if (mode == PB_DP_BOOT_NEVER || (mode == PB_DP_BOOT_EQUAL && b != kBoot)) { events.push_back(PB_DP_STALE_BOOT); continue; }
            if (boot_valid && boot == b && sequence_valid) {
                const std::uint32_t difference = s - sequence;
                if (difference == 0) { events.push_back(PB_DP_DUPLICATE); continue; }
                if (difference >= 0x80000000u) { events.push_back(PB_DP_OUT_OF_ORDER); continue; }
                if (difference > 1) gap = difference - 1;
            } else if (boot_valid && boot != b) {
                changed = 1;
            }
            boot_valid = sequence_valid = true;
            boot = b;
            sequence = s;
            taken = &frame;
            break;
        }
        check(r.events == events.size(), "rejection event count");
        for (std::size_t i = 0; i < events.size(); ++i) check(r.event_codes[i] == events[i], "rejection event code");
        check(r.accepted == (taken != nullptr), "accepted");
        check(id.boot_valid == boot_valid && id.sequence_valid == sequence_valid, "identity validity");
        if (boot_valid) check(id.boot == boot && id.sequence == sequence, "identity update");
        if (!taken) return;
        const std::uint8_t* f = taken->data();
        check(r.nonce == kNonce && r.request_id == kRequest && r.boot == boot && r.sequence == sequence, "accepted ids");
        check(r.esp_us == le32(f + 20) && r.ppm == static_cast<std::int32_t>(le32(f + 24)) && r.symbol == f[28], "accepted fields");
        check(r.sequence_gap == gap && r.boot_changed == changed, "gap and boot change");
        check(r.parse_end_ns <= r.analysis_start_ns && r.analysis_start_ns <= r.analysis_end_ns, "stage clock order");
        check(r.analysis.decision <= PB_DP_SELL && r.analysis.history_n <= PB_DP_WINDOW, "analysis range");
    }
};

void repair_crcs(std::uint8_t* chunk, std::size_t length) {
    for (std::size_t i = 0; i + kFrame <= length; ++i) {
        if (chunk[i] != 'P' || chunk[i + 1] != 'B') continue;
        const std::uint16_t crc = crc_bitwise(chunk + i, kFrame - 2);
        chunk[i + 32] = static_cast<std::uint8_t>(crc);
        chunk[i + 33] = static_cast<std::uint8_t>(crc >> 8);
    }
}

void run_one(const std::uint8_t* data, std::size_t size) {
    if (size < 1) return;
    const bool repair = data[0] & 1u;
    const std::uint32_t mode = (data[0] >> 1) % 3u;
    pb_dp_config config{1.5, 128, 0};
    pb_dataplane* plane = nullptr;
    check(pb_dp_create(&config, &plane) == 0, "create");
    pb_dp_identity id{kNonce, kRequest, mode, kBoot, 0, 0, 0, 0};
    ReferenceFrames frames;
    ReferenceIdentity identity{mode};
    std::vector<std::uint8_t> chunk;
    std::size_t at = 1;
    while (at + 2 <= size) {
        const std::size_t declared = (data[at] | data[at + 1] << 8) & 0x1FFF;
        at += 2;
        if (declared == 0x1FFF) {  // reset the reassembly buffer, as a reconnect does
            pb_dp_reset_frames(plane);
            frames.buffer.clear();
            continue;
        }
        const std::size_t length = declared < size - at ? declared : size - at;
        chunk.assign(data + at, data + at + length);
        at += length;
        if (repair) repair_crcs(chunk.data(), chunk.size());
        const Expected expected = frames.feed(chunk.data(), chunk.size());
        pb_dp_result r;
        std::memset(&r, 0xA5, sizeof r);  // the library must define every reported field
        check(pb_dp_feed_binary(plane, chunk.empty() ? nullptr : chunk.data(), chunk.size(), &id, &r) == 0, "feed status");
        check(r.frames == expected.frames.size() && r.frames <= PB_DP_MAX_EVENTS, "frame count");
        check(r.format_errors == expected.format && r.crc_errors == expected.crc && r.parser_overflows == expected.overflow,
              "error counters");
        check(r.error_kinds == expected.order.size(), "error kind count");
        for (std::size_t i = 0; i < expected.order.size(); ++i) check(r.error_order[i] == expected.order[i], "error order");
        identity.apply(expected, r, id);
        g_frames += r.frames;
        g_accepted += r.accepted;
        g_rejected += r.events;
        for (std::uint32_t s = 0; s < PB_DP_SYMBOLS; ++s) {
            const std::uint32_t n = pb_dp_window_length(plane, s);
            check(n <= PB_DP_WINDOW && pb_dp_window_values(plane, s, nullptr, 0) == n, "window length");
            if (r.accepted) check(r.window_lengths[s] == n, "reported window length");
        }
    }
    // Argument validation never touches state.
    pb_dp_analysis analysis{};
    check(pb_dp_analyze(plane, PB_DP_SYMBOLS, 0, &analysis) == EINVAL, "analyze symbol check");
    check(pb_dp_analyze(plane, 0, 1'000'001, &analysis) == EINVAL, "analyze range check");
    check(pb_dp_feed_binary(plane, nullptr, 1, &id, nullptr) == EINVAL, "feed null check");
    pb_dp_destroy(plane);
}

}  // namespace

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t* data, std::size_t size) {
    run_one(data, size);
    return 0;
}

#ifdef PB_FUZZ_STANDALONE
namespace {

struct Random {
    std::uint64_t state;
    std::uint64_t next() {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        return state;
    }
    std::uint32_t below(std::uint32_t n) { return static_cast<std::uint32_t>(next() % n); }
};

void put_frame(std::vector<std::uint8_t>& out, Random& rng, std::uint32_t& sequence) {
    std::uint8_t f[kFrame] = {'P', 'B', 3, 2};
    const std::uint32_t fields[] = {rng.below(8) ? kNonce : rng.below(4), rng.below(8) ? kRequest : 9u,
                                    rng.below(8) ? kBoot : rng.below(3), sequence += rng.below(4),
                                    static_cast<std::uint32_t>(rng.next())};
    for (int i = 0; i < 5; ++i) for (int b = 0; b < 4; ++b) f[4 + 4 * i + b] = static_cast<std::uint8_t>(fields[i] >> (8 * b));
    const auto ppm = static_cast<std::int32_t>(rng.below(2'000'003)) - 1'000'001;
    for (int b = 0; b < 4; ++b) f[24 + b] = static_cast<std::uint8_t>(static_cast<std::uint32_t>(ppm) >> (8 * b));
    f[28] = static_cast<std::uint8_t>(rng.below(7));
    f[29] = rng.below(16) ? 1 : 0;
    const std::uint16_t crc = crc_bitwise(f, kFrame - 2);
    f[32] = static_cast<std::uint8_t>(crc);
    f[33] = static_cast<std::uint8_t>(crc >> 8);
    if (!rng.below(16)) f[rng.below(kFrame)] ^= static_cast<std::uint8_t>(1u << rng.below(8));
    out.insert(out.end(), f, f + kFrame);
}

std::vector<std::uint8_t> generate(Random& rng) {
    std::vector<std::uint8_t> input{static_cast<std::uint8_t>(rng.below(256))};
    std::uint32_t sequence = rng.below(4) ? 1u : 0xFFFFFFF0u;
    const std::uint32_t chunks = 1 + rng.below(24);
    for (std::uint32_t c = 0; c < chunks; ++c) {
        std::vector<std::uint8_t> chunk;
        const std::uint32_t kind = rng.below(16);
        if (kind == 0) {
            chunk.resize(kMaxRead + 1 + rng.below(2048));  // oversized
            for (auto& byte : chunk) byte = static_cast<std::uint8_t>(rng.below(4) ? 'P' : rng.below(256));
        } else if (kind < 12) {
            const std::uint32_t frames = rng.below(kind < 4 ? 130 : 8);
            for (std::uint32_t i = 0; i < frames; ++i) {
                if (!rng.below(6)) chunk.push_back(static_cast<std::uint8_t>(rng.below(3) ? 'P' : rng.below(256)));
                put_frame(chunk, rng, sequence);
            }
            if (!chunk.empty() && rng.below(2)) chunk.resize(rng.below(static_cast<std::uint32_t>(chunk.size())));
        } else if (kind == 12) {
            input.push_back(0xFF);
            input.push_back(0x1F);  // reset
            continue;
        } else {
            chunk.resize(rng.below(96));
            for (auto& byte : chunk) byte = static_cast<std::uint8_t>(static_cast<std::uint8_t>("PB\x03\x02"[rng.below(4)]) ^ (rng.below(4) ? 0u : rng.below(256)));
        }
        const std::size_t length = chunk.size() & 0x1FFF;
        input.push_back(static_cast<std::uint8_t>(length));
        input.push_back(static_cast<std::uint8_t>(length >> 8));
        input.insert(input.end(), chunk.begin(), chunk.begin() + static_cast<std::ptrdiff_t>(length));
    }
    return input;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 4 && std::strcmp(argv[1], "--random") == 0) {
        const unsigned long count = std::strtoul(argv[2], nullptr, 10);
        Random rng{std::strtoull(argv[3], nullptr, 10) | 1u};
        for (unsigned long i = 0; i < count; ++i) {
            const auto input = generate(rng);
            run_one(input.data(), input.size());
        }
        std::printf("dataplane_fuzz: %lu generated inputs, no mismatch; %llu valid frames, %llu accepted, %llu rejected by identity\n",
                    count, static_cast<unsigned long long>(g_frames), static_cast<unsigned long long>(g_accepted),
                    static_cast<unsigned long long>(g_rejected));
        return 0;
    }
    for (int i = 1; i < argc; ++i) {
        std::FILE* file = std::fopen(argv[i], "rb");
        if (!file) { std::perror(argv[i]); return 2; }
        std::vector<std::uint8_t> input;
        for (int c; (c = std::fgetc(file)) != EOF;) input.push_back(static_cast<std::uint8_t>(c));
        std::fclose(file);
        run_one(input.data(), input.size());
    }
    std::printf("dataplane_fuzz: %d inputs, no mismatch\n", argc - 1);
    return 0;
}
#endif
