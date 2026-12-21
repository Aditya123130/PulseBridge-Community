// The link to a device: the synthetic device or a serial port.
//
// One thread, the acquisition thread, makes every call. The implementation owns its
// handle and releases it in close() and in its destructor. No call may block past its
// deadline or after the token is signalled. Calls return 0 or an errno value;
// ETIMEDOUT and ECANCELED are the deadline and the token, anything else means the
// link cannot be used any more.
#pragma once
#include <cstddef>
#include <cstdint>
#include <span>

#include "stop_token.h"

namespace pbrt {

struct Peer {
    std::uint32_t boot_id = 0;
};

class Transport {
public:
    Transport() = default;
    Transport(const Transport&) = delete;
    Transport& operator=(const Transport&) = delete;
    virtual ~Transport() = default;

    [[nodiscard]] virtual int open(const StopToken& stop) noexcept = 0;
    // The session handshake: afterwards the peer answers binary requests with this nonce.
    // timeout_ns bounds the wait for the peer's answer, and end the whole call.
    [[nodiscard]] virtual int establish(std::uint32_t nonce, std::uint64_t timeout_ns, std::uint64_t end,
                                        const StopToken& stop, Peer& peer) noexcept = 0;
    // True if the peer may have ended the session by then, or already. Establish it again,
    // with a new nonce, before the next request.
    [[nodiscard]] virtual bool expired(std::uint64_t at) const noexcept = 0;
    // Writes all of data, or fails.
    [[nodiscard]] virtual int write(std::span<const std::uint8_t> data, std::uint64_t deadline,
                                    const StopToken& stop) noexcept = 0;
    // Reads at least one byte, or fails.
    [[nodiscard]] virtual int read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
                                   std::size_t& count) noexcept = 0;
    virtual void close() noexcept = 0;

    // PB_SOURCE_* and the source label of the samples. Constant after open.
    [[nodiscard]] virtual std::uint32_t source_kind() const noexcept = 0;
    [[nodiscard]] virtual const char* source() const noexcept = 0;
};

}  // namespace pbrt
