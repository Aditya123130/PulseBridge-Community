// FIPS 180-4 SHA-256 with no external dependency. The portable code is the
// reference; x86-64 CPUs with the SHA extensions use them for the same digest.
#pragma once
#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <cstring>
#if defined(__x86_64__) && defined(__GNUC__)
#define PB_SHA256_X86 1
#include <cpuid.h>
#include <immintrin.h>
#endif

namespace pb {

// Whether this CPU has every instruction the accelerated path uses. These are
// SSE registers, which every x86-64 system saves, so no XGETBV check is needed.
inline bool sha256_accelerated() noexcept {
#ifdef PB_SHA256_X86
    static const bool available = [] {
        unsigned a = 0, b = 0, c = 0, d = 0;
        if (__get_cpuid(1, &a, &b, &c, &d) == 0 || (c & bit_SSSE3) == 0 || (c & bit_SSE4_1) == 0) return false;
        return __get_cpuid_count(7, 0, &a, &b, &c, &d) != 0 && (b & (1U << 29)) != 0;
    }();
    return available;
#else
    return false;
#endif
}

class Sha256 {
public:
    // accelerate == false forces the portable path, so tests can compare both.
    explicit Sha256(bool accelerate = true) noexcept : accelerated_(accelerate && sha256_accelerated()) {}

    void update(const char* data, std::size_t size) noexcept {
        if (size == 0) return;
        total_ += size;
        if (used_ != 0) {
            const std::size_t take = size < 64 - used_ ? size : 64 - used_;
            std::memcpy(block_.data() + used_, data, take);
            used_ += take;
            data += take;
            size -= take;
            if (used_ < 64) return;
            compress(block_.data());
            used_ = 0;
        }
        for (; size >= 64; data += 64, size -= 64)
            compress(reinterpret_cast<const unsigned char*>(data));
        if (size != 0) {
            std::memcpy(block_.data(), data, size);
            used_ = size;
        }
    }

    std::array<char, 64> finish_hex() noexcept {
        const std::uint64_t bits = total_ * 8;
        block_[used_++] = 0x80;
        if (used_ > 56) {
            std::memset(block_.data() + used_, 0, 64 - used_);
            compress(block_.data());
            used_ = 0;
        }
        std::memset(block_.data() + used_, 0, 56 - used_);
        for (std::size_t i = 0; i < 8; ++i)
            block_[56 + i] = static_cast<unsigned char>(bits >> (56 - 8 * i));
        compress(block_.data());
        std::array<char, 64> hex;
        static constexpr char digits[] = "0123456789abcdef";
        for (std::size_t i = 0; i < 64; ++i)
            hex[i] = digits[(state_[i / 8] >> (28 - 4 * (i % 8))) & 15];
        return hex;
    }

private:
    static constexpr std::array<std::uint32_t, 64> K{
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

    void compress(const unsigned char* p) noexcept {
#ifdef PB_SHA256_X86
        if (accelerated_) return compress_x86(p);
#endif
        std::uint32_t w[64];
        for (std::size_t i = 0; i < 16; ++i)
            w[i] = std::uint32_t{p[4 * i]} << 24 | std::uint32_t{p[4 * i + 1]} << 16 |
                   std::uint32_t{p[4 * i + 2]} << 8 | std::uint32_t{p[4 * i + 3]};
        for (std::size_t i = 16; i < 64; ++i) {
            const auto x = w[i - 15], y = w[i - 2];
            w[i] = w[i - 16] + (std::rotr(x, 7) ^ std::rotr(x, 18) ^ (x >> 3)) + w[i - 7] +
                   (std::rotr(y, 17) ^ std::rotr(y, 19) ^ (y >> 10));
        }
        auto [a, b, c, d, e, f, g, h] = state_;
        for (std::size_t i = 0; i < 64; ++i) {
            const auto t1 = h + (std::rotr(e, 6) ^ std::rotr(e, 11) ^ std::rotr(e, 25)) +
                            ((e & f) ^ (~e & g)) + K[i] + w[i];
            const auto t2 = (std::rotr(a, 2) ^ std::rotr(a, 13) ^ std::rotr(a, 22)) +
                            ((a & b) ^ (a & c) ^ (b & c));
            h = g;
            g = f;
            f = e;
            e = d + t1;
            d = c;
            c = b;
            b = a;
            a = t1 + t2;
        }
        const std::array<std::uint32_t, 8> next{a, b, c, d, e, f, g, h};
        for (std::size_t i = 0; i < 8; ++i) state_[i] += next[i];
    }

#ifdef PB_SHA256_X86
    // The instructions keep the state as {a,b,e,f} and {c,d,g,h}, high word first.
    __attribute__((target("sha,sse4.1,ssse3"))) void compress_x86(const unsigned char* p) noexcept {
        const auto load = [](const void* from) noexcept {
            return _mm_loadu_si128(static_cast<const __m128i*>(from));
        };
        const __m128i swap = _mm_set_epi64x(0x0c0d0e0f08090a0b, 0x0405060700010203);
        const __m128i badc = _mm_shuffle_epi32(load(state_.data()), 0xb1);
        const __m128i efgh = _mm_shuffle_epi32(load(state_.data() + 4), 0x1b);
        const __m128i abef_before = _mm_alignr_epi8(badc, efgh, 8);
        const __m128i cdgh_before = _mm_blend_epi16(efgh, badc, 0xf0);
        __m128i abef = abef_before, cdgh = cdgh_before;
        __m128i w[4];  // The last 16 schedule words, oldest group first.
        for (std::size_t i = 0; i < 4; ++i) w[i] = _mm_shuffle_epi8(load(p + 16 * i), swap);
        for (std::size_t group = 0; group < 16; ++group) {
            __m128i& now = w[group % 4];
            if (group >= 4) {
                const __m128i last = w[(group + 3) % 4];
                const __m128i middle = _mm_alignr_epi8(last, w[(group + 2) % 4], 4);
                now = _mm_sha256msg2_epu32(_mm_add_epi32(_mm_sha256msg1_epu32(now, w[(group + 1) % 4]), middle), last);
            }
            const __m128i round = _mm_add_epi32(now, load(K.data() + 4 * group));
            cdgh = _mm_sha256rnds2_epu32(cdgh, abef, round);
            abef = _mm_sha256rnds2_epu32(abef, cdgh, _mm_shuffle_epi32(round, 0x0e));
        }
        abef = _mm_add_epi32(abef, abef_before);
        cdgh = _mm_add_epi32(cdgh, cdgh_before);
        const __m128i feba = _mm_shuffle_epi32(abef, 0x1b);
        const __m128i dchg = _mm_shuffle_epi32(cdgh, 0xb1);
        _mm_storeu_si128(reinterpret_cast<__m128i*>(state_.data()), _mm_blend_epi16(feba, dchg, 0xf0));
        _mm_storeu_si128(reinterpret_cast<__m128i*>(state_.data() + 4), _mm_alignr_epi8(dchg, feba, 8));
    }
#endif

    std::array<std::uint32_t, 8> state_{0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    std::array<unsigned char, 64> block_{};
    std::size_t used_ = 0;
    std::uint64_t total_ = 0;
    bool accelerated_;
};

}  // namespace pb
