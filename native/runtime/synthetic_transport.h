// A software device in the process: the firmware's seeded sample sequence, as in
// pi/simulator.py, behind the Protocol 3 binary frames. Never a hardware measurement.
#pragma once
#include <array>

#include "../pb_runtime.h"
#include "transport.h"

namespace pbrt {

class SyntheticTransport final : public Transport {
public:
    explicit SyntheticTransport(const pb_rt_synthetic& config) noexcept;
    int open(const StopToken& stop) noexcept override;
    int establish(std::uint32_t nonce, std::uint64_t timeout_ns, std::uint64_t end, const StopToken& stop,
                  Peer& peer) noexcept override;
    [[nodiscard]] bool expired(std::uint64_t) const noexcept override { return false; }
    int write(std::span<const std::uint8_t> data, std::uint64_t deadline, const StopToken& stop) noexcept override;
    int read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
             std::size_t& count) noexcept override;
    void close() noexcept override { link_ = Link::kClosed; }
    std::uint32_t source_kind() const noexcept override;
    const char* source() const noexcept override { return "SYNTHETIC"; }

private:
    enum class Link { kClosed, kOpen, kReady, kLost };
    static constexpr std::uint32_t kBoot = 0x53494D33;
    std::uint32_t random() noexcept;
    void queue_reply(std::uint32_t request_id, std::int32_t movement, std::uint32_t symbol, bool corrupt) noexcept;

    const pb_rt_synthetic config_;
    Link link_ = Link::kClosed;
    std::uint32_t nonce_ = 0, rng_, sequence_ = 0;
    std::uint64_t requests_ = 0, ready_ns_ = 0;
    std::array<std::uint32_t, 6> counts_{};
    // Replies not read yet. A reply that does not fit is lost, as in a UART.
    std::array<std::uint8_t, 1024> output_{};
    std::size_t begin_ = 0, end_ = 0;
};

}  // namespace pbrt
