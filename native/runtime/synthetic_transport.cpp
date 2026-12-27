#include "synthetic_transport.h"

#include <algorithm>
#include <cstring>

#include "../pb_capture.h"
#include "wire.h"

namespace pbrt {

namespace {
bool every(std::uint64_t n, std::uint64_t request) noexcept { return n != 0 && request % n == 0; }
}  // namespace

SyntheticTransport::SyntheticTransport(const pb_rt_synthetic& config) noexcept
    : config_(config), rng_(config.seed != 0 ? config.seed : 42) {}

std::uint32_t SyntheticTransport::source_kind() const noexcept { return PB_SOURCE_SOFTWARE_FIXTURE; }

int SyntheticTransport::open(const StopToken& stop) noexcept {
    if (stop.requested()) return ECANCELED;
    if (config_.fail_open != 0) return static_cast<int>(config_.fail_open);
    link_ = Link::kOpen;
    return 0;
}

int SyntheticTransport::establish(std::uint32_t nonce, std::uint64_t timeout_ns, std::uint64_t end,
                                  const StopToken& stop, Peer& peer) noexcept {
    if (link_ != Link::kOpen) return ENOTCONN;
    const auto deadline = std::min(end, add_saturating(now_ns(), timeout_ns));
    if (config_.reply_delay_ns != 0) {  // The device answers the handshake after the same delay.
        const auto ready = add_saturating(now_ns(), config_.reply_delay_ns);
        const int rc = stop.wait(std::min(ready, deadline));
        if (rc != ETIMEDOUT || ready > deadline) return rc;
    }
    if (config_.fail_handshake != 0) return static_cast<int>(config_.fail_handshake);
    nonce_ = nonce;
    peer.boot_id = kBoot;
    link_ = Link::kReady;
    return 0;
}

std::uint32_t SyntheticTransport::random() noexcept {
    rng_ ^= rng_ << 13;
    rng_ ^= rng_ >> 17;
    rng_ ^= rng_ << 5;
    return rng_;
}

void SyntheticTransport::queue_reply(std::uint32_t request_id, std::int32_t movement, std::uint32_t symbol,
                                     bool corrupt) noexcept {
    if (output_.size() - end_ < wire::kResponse) {
        std::memmove(output_.data(), output_.data() + begin_, end_ - begin_);
        end_ -= begin_;
        begin_ = 0;
        if (output_.size() - end_ < wire::kResponse) return;
    }
    auto* frame = output_.data() + end_;
    wire::write_response(frame, {nonce_, request_id, kBoot, sequence_, static_cast<std::uint32_t>(now_ns() / 1000),
                                 movement, symbol});
    if (corrupt) frame[wire::kResponse - 1] ^= 0xff;
    end_ += wire::kResponse;
}

int SyntheticTransport::write(std::span<const std::uint8_t> data, std::uint64_t, const StopToken&) noexcept {
    if (link_ != Link::kReady) return EIO;
    std::uint32_t nonce = 0, request_id = 0;
    if (!wire::read_request(data, nonce, request_id) || nonce != nonce_) return 0;  // Ignored, as in the firmware.
    ++requests_;
    if (config_.disconnect_after != 0 && requests_ > config_.disconnect_after) {
        link_ = Link::kLost;
        return EIO;
    }
    const std::uint32_t symbol = sequence_ % 6;
    ++sequence_;
    const std::uint32_t n = ++counts_[symbol];
    std::int32_t movement = static_cast<std::int32_t>(random() % 10001) - 5000;
    movement += static_cast<std::int32_t>(random() % 10001) - 5000;
    if (n % 17 == 0) {
        movement = 24000 + static_cast<std::int32_t>(random() % 10001);
        if (n / 17 % 2 == 0) movement = -movement;
    }
    ready_ns_ = config_.reply_delay_ns == 0 ? 0 : add_saturating(now_ns(), config_.reply_delay_ns);
    if (every(config_.drop_every, requests_)) return 0;
    if (every(config_.stale_every, requests_)) queue_reply(request_id - 1, movement, symbol, false);
    queue_reply(request_id, movement, symbol, every(config_.corrupt_every, requests_));
    if (every(config_.duplicate_every, requests_)) queue_reply(request_id, movement, symbol, false);
    return 0;
}

int SyntheticTransport::read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
                             std::size_t& count) noexcept {
    count = 0;
    if (link_ != Link::kReady) return EIO;
    if (stop.requested()) return ECANCELED;
    if (begin_ == end_) return stop.wait(deadline);  // Nothing is coming: only a request makes a reply.
    if (ready_ns_ != 0) {
        const int rc = stop.wait(std::min(ready_ns_, deadline));
        if (rc != ETIMEDOUT || ready_ns_ > deadline) return rc;
    }
    const std::size_t chunk = config_.read_chunk != 0 ? config_.read_chunk : buffer.size();
    count = std::min({buffer.size(), chunk, end_ - begin_});
    std::memcpy(buffer.data(), output_.data() + begin_, count);
    begin_ += count;
    if (begin_ == end_) begin_ = end_ = 0;
    return 0;
}

}  // namespace pbrt
