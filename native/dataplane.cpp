// PulseBridge native data plane (pb_dataplane.h). C++20, no dependencies.
//
// Every function here reproduces a Python reference function exactly; the
// differential tests in tests/test_dataplane_native.py compare the two.
#include "pb_dataplane.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cerrno>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <limits>
#include <new>

namespace {

constexpr std::size_t kResponse = 34;
constexpr std::size_t kMaxRead = 4096;
// The tail kept after a feed is shorter than one frame.
constexpr std::size_t kBuffer = kMaxRead + kResponse;
constexpr std::int64_t kMaxPpm = 1'000'000;

static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);
static_assert(std::endian::native == std::endian::little, "the frame decoder assumes little endian");
static_assert((kBuffer + kResponse - 1) / kResponse <= PB_DP_MAX_EVENTS);

// CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no xorout.
// binascii.crc_hqx(data, 0xFFFF) computes the same function.
constexpr std::array<std::uint16_t, 256> make_crc_table() {
    std::array<std::uint16_t, 256> table{};
    for (unsigned i = 0; i < 256; ++i) {
        std::uint32_t crc = i << 8;  // unsigned throughout: no promotion to int
        for (int bit = 0; bit < 8; ++bit)
            crc = ((crc & 0x8000u) ? (crc << 1) ^ 0x1021u : crc << 1) & 0xFFFFu;
        table[i] = static_cast<std::uint16_t>(crc);
    }
    return table;
}
constexpr auto kCrcTable = make_crc_table();

constexpr std::uint16_t crc16(const std::uint8_t* data, std::size_t length) noexcept {
    std::uint32_t crc = 0xFFFFu;
    for (std::size_t i = 0; i < length; ++i)
        crc = ((crc << 8) ^ kCrcTable[((crc >> 8) ^ std::uint32_t{data[i]}) & 0xFFu]) & 0xFFFFu;
    return static_cast<std::uint16_t>(crc);
}
constexpr std::uint8_t kCheck[] = {0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39};  // "123456789"
static_assert(crc16(kCheck, sizeof kCheck) == 0x29B1);
static_assert(crc16(kCheck, 0) == 0xFFFF);

std::uint32_t le32(const std::uint8_t* p) noexcept {
    std::uint32_t value;
    std::memcpy(&value, p, 4);
    return value;
}

std::uint64_t now_ns() noexcept {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<std::uint64_t>(ts.tv_sec) * 1'000'000'000u + static_cast<std::uint64_t>(ts.tv_nsec);
}

// Python's int / int true division: the correctly rounded (half-even) double of
// the exact quotient. numerator < 2^63, 0 < denominator < 2^63.
double ratio(std::uint64_t numerator, std::uint64_t denominator) noexcept {
    if (numerator == 0) return 0.0;
    constexpr std::uint64_t kExact = std::uint64_t{1} << 53;
    if (numerator <= kExact && denominator <= kExact)
        return static_cast<double>(numerator) / static_cast<double>(denominator);  // IEEE: one rounding.
    __extension__ typedef unsigned __int128 u128;  // GCC and Clang on 64-bit targets
    // Scale by 2^s so the integer quotient has at least 55 significant bits;
    // the bits below it survive only as the sticky remainder flag.
    const int numerator_bits = 64 - std::countl_zero(numerator);
    const int denominator_bits = 64 - std::countl_zero(denominator);
    const int s = std::max(0, 56 + denominator_bits - numerator_bits);  // <= 118, fits u128
    const u128 scaled = static_cast<u128>(numerator) << s;
    u128 quotient = scaled / denominator;
    const bool sticky = scaled % denominator != 0;
    const auto high = static_cast<std::uint64_t>(quotient >> 64);
    const int bits = high ? 128 - std::countl_zero(high)
                          : 64 - std::countl_zero(static_cast<std::uint64_t>(quotient));
    // bits >= 55 by the choice of s; round to 53 bits, ties to even.
    const int shift = bits - 53;
    const u128 rest = quotient & ((static_cast<u128>(1) << shift) - 1);
    const u128 half = static_cast<u128>(1) << (shift - 1);
    quotient >>= shift;
    if (rest > half || (rest == half && (sticky || (quotient & 1)))) ++quotient;  // may reach 2^53: exact
    return std::ldexp(static_cast<double>(static_cast<std::uint64_t>(quotient)), shift - s);
}

struct Window {
    std::array<std::int32_t, PB_DP_WINDOW> values{};
    std::uint32_t head = 0;   // index of the oldest value
    std::uint32_t count = 0;
    std::int64_t total = 0;
    std::int64_t squares = 0;

    void append(std::int32_t ppm) noexcept {
        if (count == PB_DP_WINDOW) {
            const std::int64_t old = values[head];
            total -= old;
            squares -= old * old;
            values[head] = ppm;
            head = (head + 1) % PB_DP_WINDOW;
        } else {
            values[(head + count) % PB_DP_WINDOW] = ppm;
            ++count;
        }
        total += ppm;
        squares += static_cast<std::int64_t>(ppm) * ppm;
    }
};

}  // namespace

struct pb_dataplane {
    double threshold;
    std::uint32_t ready_n;
    std::size_t length = 0;
    std::array<std::uint8_t, kBuffer> buffer{};
    std::array<Window, PB_DP_SYMBOLS> windows{};

    // engine.py Analyzer.process for movement = ppm / 10000.
    void analyze(std::uint32_t symbol, std::int32_t ppm, pb_dp_analysis& out) noexcept {
        Window& window = windows[symbol];
        const std::uint32_t n = window.count;
        const bool ready = n >= ready_n;
        out = {};
        out.history_n = n;
        double mean = 0.0, std_pct = 0.0;
        if (n) {
            // total / n / 10000: total and n are exact doubles (|total| < 2^28).
            mean = static_cast<double>(window.total) / static_cast<double>(n) / 10000.0;
            out.has_mean = 1;
            out.mean_pct = mean;
        }
        if (n >= 2) {
            // n * squares - total^2 is exact in int64 (< 2^55) and never negative.
            const std::int64_t numerator = static_cast<std::int64_t>(n) * window.squares - window.total * window.total;
            const double variance = ratio(static_cast<std::uint64_t>(numerator),
                                          static_cast<std::uint64_t>(n) * (n - 1));
            std_pct = std::sqrt(variance) / 10000.0;
            out.has_std = 1;
            out.std_pct = std_pct;
        }
        out.decision = PB_DP_WARMUP;
        if (ready) {
            if (out.has_mean && out.has_std && std_pct >= 0.0001) {
                const double movement = static_cast<double>(ppm) / 10000.0;
                const double z = (movement - mean) / std_pct;
                out.z = z;
                out.has_z = 1;
                const bool unusual = std::fabs(z) >= threshold;
                out.decision = unusual && movement > 0 ? PB_DP_BUY : unusual && movement < 0 ? PB_DP_SELL : PB_DP_STAY;
                out.stats_valid = 1;
            } else {
                out.decision = PB_DP_STAY;
            }
        }
        window.append(ppm);  // After scoring: no look-ahead.
    }

    // protocol.py parse_binary after the CRC: 0 valid, else an error kind.
    static std::uint32_t check_fields(const std::uint8_t* f) noexcept {
        std::int32_t ppm;
        std::memcpy(&ppm, f + 24, 4);
        if (f[0] != 'P' || f[1] != 'B' || f[2] != 3 || f[3] != 2 || f[28] >= PB_DP_SYMBOLS || f[29] != 1 ||
            f[30] != 0 || f[31] != 0 || ppm > kMaxPpm || ppm < -kMaxPpm)
            return PB_DP_FORMAT_ERRORS;
        return 0;
    }
};

namespace {

struct Feed {
    pb_dp_result& result;
    void error(std::uint32_t kind) noexcept {
        std::uint32_t* counter = kind == PB_DP_FORMAT_ERRORS ? &result.format_errors
                               : kind == PB_DP_CRC_ERRORS ? &result.crc_errors : &result.parser_overflows;
        if ((*counter)++ == 0) result.error_order[result.error_kinds++] = kind;
    }
};

}  // namespace

extern "C" {

uint32_t pb_dp_abi_version(void) noexcept { return PB_DP_ABI_VERSION; }

int pb_dp_abi_matches(size_t config, size_t identity, size_t analysis, size_t result) noexcept {
    return config == sizeof(pb_dp_config) && identity == sizeof(pb_dp_identity) &&
           analysis == sizeof(pb_dp_analysis) && result == sizeof(pb_dp_result);
}

int pb_dp_create(const pb_dp_config* config, pb_dataplane** out) noexcept {
    if (!config || !out || !std::isfinite(config->threshold) || !(config->threshold > 0) ||
        config->ready_n < 2 || config->ready_n > PB_DP_WINDOW || config->reserved)
        return EINVAL;
    auto* plane = new (std::nothrow) pb_dataplane{};
    if (!plane) return ENOMEM;
    plane->threshold = config->threshold;
    plane->ready_n = config->ready_n;
    *out = plane;
    return 0;
}

void pb_dp_destroy(pb_dataplane* plane) noexcept { delete plane; }

void pb_dp_reset_frames(pb_dataplane* plane) noexcept {
    if (plane) plane->length = 0;
}

int pb_dp_feed_binary(pb_dataplane* plane, const uint8_t* chunk, size_t length,
                      pb_dp_identity* identity, pb_dp_result* result) noexcept {
    if (!plane || (!chunk && length) || !identity || !result) return EINVAL;
    pb_dp_result& r = *result;
    std::memset(&r, 0, offsetof(pb_dp_result, event_codes));
    Feed feed{r};
    // BinaryFrames.feed: oversized input keeps only its last MAX_READ bytes.
    if (length > kMaxRead) {
        feed.error(PB_DP_PARSER_OVERFLOWS);
        plane->length = 0;
        chunk += length - kMaxRead;
        length = kMaxRead;
    }
    std::uint8_t* const buffer = plane->buffer.data();
    if (length) std::memcpy(buffer + plane->length, chunk, length);
    const std::size_t end = plane->length + length;
    std::size_t offset = 0;
    // Frames that passed the CRC and field checks, in order: offsets into buffer.
    std::array<std::uint16_t, PB_DP_MAX_EVENTS> frames{};
    std::uint32_t count = 0;
    while (offset < end) {
        std::size_t start = offset;
        while (start + 1 < end && !(buffer[start] == 'P' && buffer[start + 1] == 'B')) ++start;
        if (start + 1 >= end) {  // No magic: keep a final 'P' that may begin one.
            const std::size_t keep = buffer[end - 1] == 'P' ? 1 : 0;
            if (end - offset > keep) feed.error(PB_DP_FORMAT_ERRORS);
            offset = end - keep;
            break;
        }
        if (start > offset) feed.error(PB_DP_FORMAT_ERRORS);
        offset = start;
        if (end - offset < kResponse) break;
        const std::uint8_t* frame = buffer + offset;
        const auto stored = static_cast<std::uint16_t>(frame[32] | (frame[33] << 8));
        if (crc16(frame, kResponse - 2) != stored) {
            feed.error(PB_DP_CRC_ERRORS);
            ++offset;
            continue;
        }
        if (const auto kind = pb_dataplane::check_fields(frame)) {
            feed.error(kind);
            ++offset;
            continue;
        }
        frames[count++] = static_cast<std::uint16_t>(offset);
        offset += kResponse;
    }
    r.frames = count;
    r.parse_end_ns = now_ns();
    // SerialWorker.exchange: the first frame that passes every check is used;
    // later frames of the same chunk are consumed without effect.
    pb_dp_identity& id = *identity;
    std::uint32_t i = 0;
    for (; i < count; ++i) {
        const std::uint8_t* f = buffer + frames[i];
        const std::uint32_t nonce = le32(f + 4), request = le32(f + 8), boot = le32(f + 12), sequence = le32(f + 16);
        if (nonce != id.nonce || request != id.request_id) {
            r.event_codes[r.events++] = PB_DP_STALE_REQUEST;
            continue;
        }
        if (id.expected_mode == PB_DP_BOOT_NEVER || (id.expected_mode == PB_DP_BOOT_EQUAL && boot != id.expected_boot)) {
            r.event_codes[r.events++] = PB_DP_STALE_BOOT;
            continue;
        }
        if (id.boot_valid && id.boot == boot && id.sequence_valid) {
            const std::uint32_t difference = sequence - id.sequence;  // modulo 2^32
            if (difference == 0 || difference >= 0x80000000u) {
                r.event_codes[r.events++] = difference == 0 ? PB_DP_DUPLICATE : PB_DP_OUT_OF_ORDER;
                continue;
            }
            if (difference > 1) r.sequence_gap = difference - 1;
        } else if (id.boot_valid && id.boot != boot) {
            r.boot_changed = 1;
        }
        id.boot_valid = 1;
        id.boot = boot;
        id.sequence_valid = 1;
        id.sequence = sequence;
        r.accepted = 1;
        r.nonce = nonce;
        r.request_id = request;
        r.boot = boot;
        r.sequence = sequence;
        r.esp_us = le32(f + 20);
        std::memcpy(&r.ppm, f + 24, 4);
        r.symbol = f[28];
        break;
    }
    if (r.accepted) {
        r.analysis_start_ns = now_ns();
        plane->analyze(r.symbol, r.ppm, r.analysis);
        r.analysis_end_ns = now_ns();
        for (std::uint32_t s = 0; s < PB_DP_SYMBOLS; ++s) r.window_lengths[s] = plane->windows[s].count;
    }
    // del self.buffer[:offset]
    plane->length = end - offset;
    if (offset && plane->length) std::memmove(buffer, buffer + offset, plane->length);
    return 0;
}

int pb_dp_analyze(pb_dataplane* plane, uint32_t symbol, int32_t ppm, pb_dp_analysis* analysis) noexcept {
    if (!plane || !analysis || symbol >= PB_DP_SYMBOLS || ppm > kMaxPpm || ppm < -kMaxPpm) return EINVAL;
    plane->analyze(symbol, ppm, *analysis);
    return 0;
}

int pb_dp_window_append(pb_dataplane* plane, uint32_t symbol, int32_t ppm) noexcept {
    if (!plane || symbol >= PB_DP_SYMBOLS || ppm > kMaxPpm || ppm < -kMaxPpm) return EINVAL;
    plane->windows[symbol].append(ppm);
    return 0;
}

uint32_t pb_dp_window_values(const pb_dataplane* plane, uint32_t symbol, int32_t* out, uint32_t capacity) noexcept {
    if (!plane || symbol >= PB_DP_SYMBOLS) return 0;
    const Window& window = plane->windows[symbol];
    for (std::uint32_t i = 0; out && i < window.count && i < capacity; ++i)
        out[i] = window.values[(window.head + i) % PB_DP_WINDOW];
    return window.count;
}

uint32_t pb_dp_window_length(const pb_dataplane* plane, uint32_t symbol) noexcept {
    return plane && symbol < PB_DP_SYMBOLS ? plane->windows[symbol].count : 0;
}

uint16_t pb_dp_crc16(const uint8_t* data, size_t length) noexcept {
    return data || !length ? crc16(data, length) : 0;
}

double pb_dp_ratio(uint64_t numerator, uint64_t denominator) noexcept {
    if (!denominator || numerator >> 63 || denominator >> 63) return std::nan("");
    return ratio(numerator, denominator);
}

}  // extern "C"
