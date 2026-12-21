// Two controls for tools/serial_baseline.py. Prints one JSON object.
//
//   serial_bench crc ROUNDS       time per 32 checked bytes: bit by bit, by table (used), by 8 tables, by carry-less multiply
//   serial_bench timer EVENTS     how late the runtime's wait wakes up for the burst schedule, with no runtime
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#if defined(__x86_64__)
#include <immintrin.h>
#endif

#include "pb_dataplane.h"
#include "runtime/stop_token.h"
#include "runtime/support.h"

namespace {

constexpr std::size_t kChecked = 32;  // Bytes of a response before its CRC.
using Table = std::array<std::uint16_t, 256>;

std::uint16_t bitwise(const std::uint8_t* data, std::size_t size) noexcept {
    std::uint32_t crc = 0xffff;
    for (std::size_t i = 0; i < size; ++i) {
        crc ^= std::uint32_t{data[i]} << 8;
        for (int bit = 0; bit < 8; ++bit) crc = (crc & 0x8000u ? crc << 1 ^ 0x1021u : crc << 1) & 0xffffu;
    }
    return static_cast<std::uint16_t>(crc);
}

// tables[k][b]: the CRC of byte b followed by k zero bytes, starting from zero.
const std::array<Table, 8> kTables = [] {
    std::array<Table, 8> tables{};
    for (std::uint32_t b = 0; b < 256; ++b) {
        std::uint32_t crc = b << 8;
        for (std::size_t k = 0; k < 8; ++k) {
            for (int bit = 0; bit < 8; ++bit) crc = (crc & 0x8000u ? crc << 1 ^ 0x1021u : crc << 1) & 0xffffu;
            tables[k][b] = static_cast<std::uint16_t>(crc);
        }
    }
    return tables;
}();

std::uint16_t eight_tables(const std::uint8_t* p, std::size_t size) noexcept {
    std::uint32_t crc = 0xffff;
    for (; size >= 8; size -= 8, p += 8) {
        std::uint32_t next = static_cast<std::uint32_t>(kTables[7][p[0] ^ crc >> 8] ^ kTables[6][p[1] ^ (crc & 0xff)]);
        for (std::size_t k = 2; k < 8; ++k) next ^= kTables[7 - k][p[k]];
        crc = next;
    }
    return static_cast<std::uint16_t>(crc);
}

#if defined(__x86_64__)
// x^n modulo the generator.
constexpr std::uint64_t power(int n) {
    std::uint32_t r = 1;
    for (int i = 0; i < n; ++i) r = (r & 0x8000u ? r << 1 ^ 0x1021u : r << 1) & 0xffffu;
    return r;
}
// Folds the two 16-byte halves of the 32 bytes into one, then finishes by table.
__attribute__((target("pclmul,ssse3"))) std::uint16_t multiply(const std::uint8_t* p, std::size_t) noexcept {
    const __m128i reverse = _mm_set_epi8(0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15);
    const auto load = [&](const std::uint8_t* at) __attribute__((target("pclmul,ssse3"))) {
        __m128i value;
        std::memcpy(&value, at, sizeof value);
        return _mm_shuffle_epi8(value, reverse);
    };
    const __m128i first = _mm_xor_si128(load(p), _mm_set_epi64x(static_cast<long long>(0xffff000000000000u), 0));
    const __m128i keys = _mm_set_epi64x(static_cast<long long>(power(192)), static_cast<long long>(power(128)));
    const __m128i folded = _mm_xor_si128(load(p + 16), _mm_xor_si128(_mm_clmulepi64_si128(first, keys, 0x11),
                                                                    _mm_clmulepi64_si128(first, keys, 0x00)));
    std::array<std::uint8_t, 16> rest;
    const __m128i ordered = _mm_shuffle_epi8(folded, reverse);
    std::memcpy(rest.data(), &ordered, rest.size());
    std::uint32_t crc = 0;
    for (std::size_t at = 0; at < 16; at += 8) {
        std::uint32_t next = static_cast<std::uint32_t>(kTables[7][rest[at] ^ crc >> 8] ^ kTables[6][rest[at + 1] ^ (crc & 0xff)]);
        for (std::size_t k = 2; k < 8; ++k) next ^= kTables[7 - k][rest[at + k]];
        crc = next;
    }
    return static_cast<std::uint16_t>(crc);
}
#endif

using Function = std::uint16_t (*)(const std::uint8_t*, std::size_t) noexcept;

int crc(std::uint64_t rounds) {
    std::vector<std::pair<const char*, Function>> all = {{"bitwise", bitwise}, {"table", pb_dp_crc16}, {"eight_tables", eight_tables}};
#if defined(__x86_64__)
    if (__builtin_cpu_supports("pclmul") && __builtin_cpu_supports("ssse3")) all.emplace_back("carryless_multiply", multiply);
#endif
    std::array<std::array<std::uint8_t, kChecked>, 64> frames;
    std::uint32_t random = 1;
    for (auto& frame : frames)
        for (auto& byte : frame) {
            random ^= random << 13, random ^= random >> 17, random ^= random << 5;
            byte = static_cast<std::uint8_t>(random >> 9);
        }
    for (const auto& [name, function] : all)
        for (const auto& frame : frames)
            if (function(frame.data(), kChecked) != bitwise(frame.data(), kChecked)) {
                std::fprintf(stderr, "serial_bench: %s is wrong\n", name);
                return 1;
            }
    std::printf("{\"checked_bytes\":%zu,\"rounds\":%llu", kChecked, static_cast<unsigned long long>(rounds));
    for (const auto& [name, function] : all) {
        // Each frame depends on the last result, so the calls cannot overlap: this is latency.
        std::uint32_t last = 0;
        const auto begin = pbrt::now_ns();
        for (std::uint64_t i = 0; i < rounds; ++i) {
            auto& frame = frames[i % frames.size()];
            frame[4] = static_cast<std::uint8_t>(last);
            last = function(frame.data(), kChecked);
        }
        const auto spent = pbrt::now_ns() - begin;
        std::printf(",\"%s_ns\":%.3f", name, static_cast<double>(spent) / static_cast<double>(rounds));
        if (last == 0x10000u) std::puts("");  // Keeps the result alive.
    }
    std::puts("}");
    return 0;
}

int timer(std::uint64_t events) {
    const pbrt::StopToken stop;
    std::vector<std::uint64_t> late;
    late.reserve(events);
    // As the burst workload of pulsebridge-runtime: 250 requests 50 us apart, every 250 ms.
    constexpr std::uint64_t kBurst = 250, kSpacing = 50'000, kPeriod = 250'000'000;
    const auto begin = pbrt::now_ns();
    for (std::uint64_t i = 0; i < events; ++i) {
        const auto due = begin + i / kBurst * kPeriod + i % kBurst * kSpacing;
        if (stop.wait(due) != ETIMEDOUT) return 1;
        late.push_back(pbrt::now_ns() - due);
    }
    std::printf("{\"late_ns\":[");
    for (std::size_t i = 0; i < late.size(); ++i) std::printf("%s%llu", i == 0 ? "" : ",", static_cast<unsigned long long>(late[i]));
    std::puts("]}");
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    const std::string mode = argc == 3 ? argv[1] : "";
    if (mode == "crc") return crc(std::strtoull(argv[2], nullptr, 10));
    if (mode == "timer") return timer(std::strtoull(argv[2], nullptr, 10));
    std::fputs("usage: serial_bench crc|timer N\n", stderr);
    return 2;
}
