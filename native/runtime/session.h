// The acquisition loop: pace, request, read, decode, analyse, hand over. It knows the
// transport and the data plane, and nothing about lifecycle, queues or capture.
#pragma once
#include <array>
#include <memory>

#include "../pb_dataplane.h"
#include "config.h"
#include "transport.h"
#include "workload.h"

namespace pbrt {

// Why the loop returned. PB_RT_REASON_NONE: the stop token.
struct End {
    std::uint32_t reason = PB_RT_REASON_NONE;
    int os_error = 0;
};

// One request and what came back. The counts cover this exchange only.
struct Exchange {
    enum class Result { kAccepted, kTimeout, kAbandoned } result = Result::kAbandoned;
    // Complete when accepted, except index. due_ns and request_started_ns are always set.
    pb_rt_sample sample{};
    std::uint64_t reads = 0, bytes_rx = 0, bytes_tx = 0, format_errors = 0, crc_errors = 0, parser_overflows = 0;
    std::uint64_t stale = 0, duplicate = 0, out_of_order = 0, sequence_gap = 0, boot_changes = 0;
    std::uint64_t frames = 0;        // CRC-valid frames, accepted or not.
    std::uint64_t validated_ns = 0;  // T1 of the accepted frame, 0 without one.
    std::uint64_t epoch = 0, epoch_started_ns = 0;  // The handshake this exchange belongs to.
    std::uint32_t epoch_nonce = 0;
};

class ExchangeSink {
public:
    // Called on the acquisition thread after every exchange. Must not block on IO.
    virtual void exchange_finished(const Exchange& exchange) noexcept = 0;

protected:
    ~ExchangeSink() = default;
};

class Session {
public:
    // Allocates everything the loop needs. config and transport must outlive the session.
    Session(const Config& config, Transport& transport);
    // The peer comes from Transport::establish. Allocates nothing.
    [[nodiscard]] End run(const Peer& peer, const StopToken& stop, ExchangeSink& sink) noexcept;

private:
    struct DestroyPlane {
        void operator()(pb_dataplane* plane) const noexcept { pb_dp_destroy(plane); }
    };
    // Shakes hands again when the peer may have ended the session by the time at.
    [[nodiscard]] int renew(std::uint64_t at, std::uint64_t end, const StopToken& stop) noexcept;
    // 0 when accepted, or the errno value that ended the exchange.
    [[nodiscard]] int exchange(std::uint64_t deadline, const StopToken& stop, Exchange& out) noexcept;

    const pb_rt_config& config_;
    Transport& transport_;
    const Workload workload_;
    std::unique_ptr<pb_dataplane, DestroyPlane> plane_;
    pb_dp_identity identity_{};
    std::uint64_t epoch_ = 0, epoch_started_ns_ = 0;
    std::array<std::uint8_t, 4096> buffer_{};
};

}  // namespace pbrt
