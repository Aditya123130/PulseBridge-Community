// Protocol 3 binary frames (pi/protocol.py): little endian, CRC-16/CCITT-FALSE.
// Decoding received replies is the data plane's work. This is the request side and
// the synthetic device's side.
#pragma once
#include <cstdint>
#include <span>

#include "../pb_dataplane.h"

namespace pbrt::wire {

constexpr std::size_t kRequest = 14, kResponse = 34;

inline std::uint8_t* put(std::uint8_t* out, std::uint32_t value, int bytes) noexcept {
    for (int i = 0; i < bytes; ++i) *out++ = static_cast<std::uint8_t>(value >> (8 * i));
    return out;
}
inline std::uint32_t get(const std::uint8_t* in, int bytes) noexcept {
    std::uint32_t value = 0;
    for (int i = 0; i < bytes; ++i) value |= static_cast<std::uint32_t>(in[i]) << (8 * i);
    return value;
}
inline std::uint8_t* put_header(std::uint8_t* out, std::uint32_t kind) noexcept {
    *out++ = 'P';
    *out++ = 'B';
    return put(put(out, 3, 1), kind, 1);
}

inline void write_request(std::uint8_t* out, std::uint32_t nonce, std::uint32_t request_id) noexcept {
    auto* end = put(put(put_header(out, 1), nonce, 4), request_id, 4);
    put(end, pb_dp_crc16(out, kRequest - 2), 2);
}

[[nodiscard]] inline bool read_request(std::span<const std::uint8_t> in, std::uint32_t& nonce,
                                       std::uint32_t& request_id) noexcept {
    if (in.size() != kRequest || in[0] != 'P' || in[1] != 'B' || in[2] != 3 || in[3] != 1 ||
        get(in.data() + 12, 2) != pb_dp_crc16(in.data(), kRequest - 2))
        return false;
    nonce = get(in.data() + 4, 4);
    request_id = get(in.data() + 8, 4);
    return true;
}

struct Response {
    std::uint32_t nonce, request_id, boot, sequence, stamp_us;
    std::int32_t movement_ppm;
    std::uint32_t symbol;
};

inline void write_response(std::uint8_t* out, const Response& r) noexcept {
    auto* p = put_header(out, 2);
    for (const std::uint32_t word :
         {r.nonce, r.request_id, r.boot, r.sequence, r.stamp_us, static_cast<std::uint32_t>(r.movement_ppm)})
        p = put(p, word, 4);
    p = put(put(put(p, r.symbol, 1), 1, 1), 0, 2);
    put(p, pb_dp_crc16(out, kResponse - 2), 2);
}

}  // namespace pbrt::wire
