#include "session.h"

#include <algorithm>
#include <cerrno>
#include <new>
#include <system_error>

#include "wire.h"

namespace pbrt {

namespace {
// As in pi/transport.py: the third consecutive silent request means the link is gone.
constexpr int kSilentRequests = 3;
// A new handshake begins this long before the request that needs it: enough for the
// handshake and for the device's change of rate.
constexpr std::uint64_t kRenewLead = 250'000'000;
}  // namespace

Session::Session(const Config& config, Transport& transport)
    : config_(config.values), transport_(transport), workload_(config.values.workload, config.schedule) {
    const pb_dp_config plane{config_.threshold, config_.ready_n, 0};
    pb_dataplane* created = nullptr;
    const int rc = pb_dp_create(&plane, &created);
    if (rc == ENOMEM) throw std::bad_alloc();
    if (rc != 0) throw std::system_error(rc, std::generic_category(), "pb_dp_create");
    plane_.reset(created);
}

End Session::run(const Peer& peer, const StopToken& stop, ExchangeSink& sink) noexcept {
    identity_ = {};
    identity_.nonce = config_.nonce;
    identity_.expected_mode = PB_DP_BOOT_EQUAL;
    identity_.expected_boot = peer.boot_id;
    const std::uint64_t begin = now_ns();
    epoch_ = 1;
    epoch_started_ns_ = begin;
    const std::uint64_t end = config_.max_duration_ns == 0 ? kNever : add_saturating(begin, config_.max_duration_ns);
    int silent = 0;
    for (std::uint64_t request = 0;; ++request) {
        if (stop.requested()) return {};
        if (config_.max_events != 0 && request == config_.max_events) return {PB_RT_REASON_EVENT_LIMIT};
        if (workload_.ended(request)) return {PB_RT_REASON_WORKLOAD_END};
        Exchange result;
        pb_rt_sample& sample = result.sample;
        if (workload_.paced()) sample.due_ns = add_saturating(begin, workload_.offset_ns(request));
        if (const int rc = renew(sample.due_ns, end, stop); rc != 0) {
            if (rc == ECANCELED) return {};
            if (rc == ETIMEDOUT && now_ns() >= end) return {PB_RT_REASON_DURATION_LIMIT};
            return {PB_RT_REASON_LINK_LOST, rc};
        }
        if (workload_.paced()) {
            const int rc = now_ns() < sample.due_ns ? stop.wait(std::min(sample.due_ns, end)) : ETIMEDOUT;
            if (rc == ECANCELED) return {};
            if (rc != ETIMEDOUT) return {PB_RT_REASON_INTERNAL, rc};
        }
        sample.request_started_ns = now_ns();
        if (sample.request_started_ns >= end) return {PB_RT_REASON_DURATION_LIMIT};
        if (!workload_.paced()) sample.due_ns = sample.request_started_ns;
        result.epoch = epoch_;
        result.epoch_started_ns = epoch_started_ns_;
        result.epoch_nonce = identity_.nonce;
        const auto answer_by = add_saturating(sample.request_started_ns, config_.response_timeout_ns);
        const int rc = exchange(std::min(answer_by, end), stop, result);
        const bool session_over = rc == ETIMEDOUT && end < answer_by;  // Not the reply's deadline.
        if (rc == 0) result.result = Exchange::Result::kAccepted;
        if (rc == ETIMEDOUT && !session_over) result.result = Exchange::Result::kTimeout;
        sink.exchange_finished(result);
        if (rc == ECANCELED) return {};
        if (session_over) return {PB_RT_REASON_DURATION_LIMIT};
        if (rc == 0) {
            silent = 0;
            continue;
        }
        if (rc != ETIMEDOUT || ++silent == kSilentRequests) return {PB_RT_REASON_LINK_LOST, rc};
        pb_dp_reset_frames(plane_.get());
    }
}

int Session::renew(std::uint64_t at, std::uint64_t end, const StopToken& stop) noexcept {
    if (!transport_.expired(at)) return 0;
    const auto begin = at - std::min(at, kRenewLead);
    if (const int rc = stop.wait(std::min(begin, end)); rc != ETIMEDOUT) return rc;
    if (end <= begin) return ETIMEDOUT;
    if (++identity_.nonce == 0) identity_.nonce = 1;  // A late reply to the old session is never accepted.
    Peer peer;
    if (const int rc = transport_.establish(identity_.nonce, config_.response_timeout_ns, end, stop, peer); rc != 0)
        return rc;
    identity_.request_id = 0;
    identity_.sequence_valid = 0;  // The device counts from the start again.
    identity_.expected_boot = peer.boot_id;
    pb_dp_reset_frames(plane_.get());
    ++epoch_;
    epoch_started_ns_ = now_ns();
    return 0;
}

int Session::exchange(std::uint64_t deadline, const StopToken& stop, Exchange& out) noexcept {
    std::uint8_t request[wire::kRequest];
    ++identity_.request_id;
    wire::write_request(request, identity_.nonce, identity_.request_id);
    if (const int rc = transport_.write(request, deadline, stop); rc != 0) return rc;
    out.bytes_tx = wire::kRequest;
    pb_rt_sample& s = out.sample;
    s.written_ns = now_ns();
    pb_dp_result r;
    while (true) {
        std::size_t count = 0;
        if (const int rc = transport_.read(buffer_, deadline, stop, count); rc != 0) return rc;
        s.received_ns = now_ns();
        if (count == 0) return EIO;
        ++out.reads;
        out.bytes_rx += count;
        if (const int rc = pb_dp_feed_binary(plane_.get(), buffer_.data(), count, &identity_, &r); rc != 0) return rc;
        out.frames += r.frames;
        out.format_errors += r.format_errors;
        out.crc_errors += r.crc_errors;
        out.parser_overflows += r.parser_overflows;
        for (std::uint32_t i = 0; i < r.events; ++i) {
            if (r.event_codes[i] == PB_DP_DUPLICATE) ++out.duplicate;
            else if (r.event_codes[i] == PB_DP_OUT_OF_ORDER) ++out.out_of_order;
            else ++out.stale;
        }
        if (r.accepted != 0) break;
        if (s.received_ns >= deadline) return ETIMEDOUT;  // A chattering link cannot hold the request open.
    }
    out.validated_ns = r.analysis_start_ns;
    out.sequence_gap = r.sequence_gap;
    out.boot_changes = r.boot_changed;
    s.classified_ns = r.analysis_end_ns;
    s.mean_pct = r.analysis.has_mean ? r.analysis.mean_pct : 0;
    s.std_pct = r.analysis.has_std ? r.analysis.std_pct : 0;
    s.z = r.analysis.has_z ? r.analysis.z : 0;
    if (r.analysis.has_mean) s.flags |= PB_RT_HAS_MEAN;
    if (r.analysis.has_std) s.flags |= PB_RT_HAS_STD;
    if (r.analysis.has_z) s.flags |= PB_RT_HAS_Z;
    if (r.analysis.stats_valid) s.flags |= PB_RT_STATS_VALID;
    s.movement_ppm = r.ppm;
    s.symbol = r.symbol;
    s.decision = r.analysis.decision;
    s.history_n = r.analysis.history_n;
    s.request_id = r.request_id;
    s.nonce = r.nonce;
    s.sequence = r.sequence;
    s.sequence_gap = r.sequence_gap;
    s.boot_id = r.boot;
    s.device_us = r.esp_us;
    s.source_kind = transport_.source_kind();
    return 0;
}

}  // namespace pbrt
