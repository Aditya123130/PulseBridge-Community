// A Linux serial port that speaks Protocol 3 in binary, as pi/transport.py does.
// docs/V85_A2_NATIVE_TRANSPORT_ARCHITECTURE.md describes it.
#pragma once
#include <string>

#include "config.h"
#include "transport.h"

namespace pbrt {

class SerialTransport final : public Transport {
public:
    // The firmware's session rules. Only tests against a software device change them.
    struct Timing {
        std::uint64_t recovery_ns = 2'200'000'000;   // A device silent this long has ended its old session.
        std::uint64_t renew_ns = 1'850'000'000;      // Shake hands again before the device's 2 s idle limit.
        std::uint64_t handshake_ns = 1'000'000'000;  // Shortest time to wait for the acknowledgement.
        std::uint64_t settle_ns = 80'000'000;        // The device changes its rate after acknowledging.
    };
    // The config must outlive the transport.
    explicit SerialTransport(const Config& config) noexcept : SerialTransport(config, Timing{}) {}
    SerialTransport(const Config& config, const Timing& timing) noexcept
        : config_(config.values.serial), port_(config.serial_port), timing_(timing) {}
    ~SerialTransport() override { close(); }

    int open(const StopToken& stop) noexcept override;
    int establish(std::uint32_t nonce, std::uint64_t timeout_ns, std::uint64_t end, const StopToken& stop,
                  Peer& peer) noexcept override;
    [[nodiscard]] bool expired(std::uint64_t at) const noexcept override;
    int write(std::span<const std::uint8_t> data, std::uint64_t deadline, const StopToken& stop) noexcept override;
    int read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
             std::size_t& count) noexcept override;
    void close() noexcept override;
    std::uint32_t source_kind() const noexcept override { return source_kind_; }
    const char* source() const noexcept override { return "SYNTHETIC"; }  // The firmware's movements are generated.

private:
    [[nodiscard]] int configure(std::uint32_t baud) const noexcept;
    [[nodiscard]] int acknowledged(std::uint32_t nonce, std::uint64_t deadline, const StopToken& stop,
                                   Peer& peer) noexcept;

    const pb_rt_serial& config_;
    const std::string& port_;
    const Timing timing_;
    Descriptor port_fd_;
    std::uint32_t source_kind_ = 0;
    std::uint64_t last_write_ns_ = 0, last_read_ns_ = 0;
};

}  // namespace pbrt
