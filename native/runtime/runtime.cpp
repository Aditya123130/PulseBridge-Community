#include "runtime.h"

#include <pthread.h>
#include <sys/prctl.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <new>
#include <system_error>
#include <utility>

#include "serial_transport.h"
#include "synthetic_transport.h"

namespace pbrt {

namespace {

std::unique_ptr<Transport> make_transport(const Config& config) {
    if (config.values.transport == PB_RT_TRANSPORT_SERIAL) return std::make_unique<SerialTransport>(config);
    return std::make_unique<SyntheticTransport>(config.values.synthetic);
}

bool is_failure(std::uint32_t reason) noexcept { return reason >= PB_RT_REASON_OPEN_FAILED; }

std::uint32_t capture_state(bool started, const pb_status& s) noexcept {
    if (!started) return PB_RT_CAPTURE_NONE;
    if (!s.closed) return PB_RT_CAPTURE_RECORDING;
    if (s.writer_alive) return PB_RT_CAPTURE_STOPPING;
    if (s.primary_error != PB_OK || s.cleanup_error != PB_OK) return PB_RT_CAPTURE_FAILED;
    // Complete before cancelled, as in the Python SDK: a cancel after the footer discarded nothing.
    if (s.complete) return PB_RT_CAPTURE_COMPLETE;
    return s.cancelled ? PB_RT_CAPTURE_CANCELLED : PB_RT_CAPTURE_INCOMPLETE;
}

// False on timeout. A negative timeout waits without limit.
template <class Ready>
bool wait_for(std::condition_variable& condition, std::unique_lock<std::mutex>& lock, std::int64_t timeout_ns,
              Ready ready) {
    if (timeout_ns < 0) {
        condition.wait(lock, ready);
        return true;
    }
    // steady_clock is CLOCK_MONOTONIC. The deadline stays inside its range.
    constexpr std::uint64_t kLast = std::uint64_t{1} << 62;
    const auto deadline = std::min(add_saturating(now_ns(), static_cast<std::uint64_t>(timeout_ns)), kLast);
    const std::chrono::steady_clock::time_point until{std::chrono::nanoseconds(deadline)};
    return condition.wait_until(lock, until, ready);
}

}  // namespace

Runtime::Runtime(const pb_rt_config& config)
    : config_(config), transport_(make_transport(config_)), session_(config_, *transport_),
      capture_(std::make_shared<CaptureSink>()), queue_(config_.values.sample_capacity) {
    events_.add(PB_RT_EVENT_CREATED);
}

Runtime::~Runtime() {
    if (thread_.joinable()) thread_.join();  // Terminal: the thread has nothing left to do.
}

bool Runtime::idle() noexcept {
    const Lock lock(mutex_);
    return (unstarted() || state_ == PB_RT_TERMINAL) && !start_returning_ && !capture_starting_;
}

int Runtime::start() noexcept {
    const auto begin = now_ns();
    Lock lock(mutex_);
    if (!unstarted()) return EPERM;
    starting_ = start_returning_ = true;  // The second keeps destroy away until this call is done.
    int error = 0;
    try {
        const BlockedSignals blocked;
        thread_ = std::thread([this]() noexcept { acquire(); });
    } catch (const std::system_error& e) {
        error = e.code().value();
    } catch (...) {
        error = ENOMEM;
    }
    if (error != 0) {
        reason_ = PB_RT_REASON_THREAD_FAILED;
        os_error_ = error;
        start_result_ = EIO;
        end_session(PB_RT_FAILED);
    }
    changed_.wait(lock, [this] { return start_result_.has_value(); });
    metrics_.start_ns = now_ns() - begin;
    start_returning_ = false;
    return *start_result_;
}

void Runtime::acquire() noexcept {
    ::pthread_setname_np(::pthread_self(), "pb-acquire");
    ::prctl(PR_SET_TIMERSLACK, 1UL);  // This thread's waits end at their deadline, not up to 50 us later.
    End end;
    try {
        end = start_and_run();
    } catch (const std::bad_alloc&) {
        end = {PB_RT_REASON_OUT_OF_MEMORY, ENOMEM};
    } catch (...) {
        end = {PB_RT_REASON_INTERNAL, EIO};
    }
    finish(end);
}

void Runtime::log(std::uint32_t code) noexcept {
    const Lock lock(mutex_);
    events_.add(code);
}

End Runtime::start_and_run() {
    const auto ended = [](std::uint32_t reason, int error) { return error == ECANCELED ? End{} : End{reason, error}; };
    if (const int rc = transport_->open(stop_); rc != 0) return ended(PB_RT_REASON_OPEN_FAILED, rc);
    log(PB_RT_EVENT_LINK_OPEN);
    Peer peer;
    if (const int rc = transport_->establish(config_.values.nonce, config_.values.response_timeout_ns, kNever, stop_, peer); rc != 0)
        return ended(PB_RT_REASON_HANDSHAKE_FAILED, rc);
    log(PB_RT_EVENT_LINK_READY);
    if (stop_.requested()) return {};
    std::shared_ptr<CaptureSink> created;  // Becomes capture_ below, unless a stop wins.
    if (!config_.capture.path.empty()) {
        created = std::make_shared<CaptureSink>();
        if (const int rc = created->start(config_.capture, config_); rc != 0) return {PB_RT_REASON_CAPTURE_START_FAILED, rc};
    }
    bool running = false;
    {
        const Lock lock(mutex_);
        if (!stop_requested_) {
            running = true;
            if (created != nullptr) {
                events_.add(PB_RT_EVENT_CAPTURE_STARTED);
                capture_ = std::move(created);
            }
            state_ = PB_RT_RUNNING;
            running_since_ns_ = now_ns();
            events_.add(PB_RT_EVENT_RUNNING);
            start_result_ = 0;
            changed_.notify_all();
        }
    }
    if (!running) {
        if (created != nullptr) created->abandon();
        return {};
    }
    return session_.run(peer, stop_, *this);
}

void Runtime::exchange_finished(const Exchange& e) noexcept {
    const Lock lock(mutex_);
    auto& m = metrics_;
    ++m.requests;
    m.reads += e.reads;
    m.bytes_rx += e.bytes_rx;
    m.bytes_tx += e.bytes_tx;
    m.format_errors += e.format_errors;
    m.crc_errors += e.crc_errors;
    m.parser_overflows += e.parser_overflows;
    m.stale_replies += e.stale;
    m.duplicate_replies += e.duplicate;
    m.out_of_order_replies += e.out_of_order;
    m.sequence_gaps += e.sequence_gap;
    m.boot_changes += e.boot_changes;
    auto& o = observed_;
    if (e.epoch != o.epoch) {
        o.epoch = e.epoch;
        o.epoch_started_ns = e.epoch_started_ns;
        o.epoch_nonce = e.epoch_nonce;
        o.epoch_requests = o.epoch_samples = 0;
    }
    ++o.epoch_requests;
    o.frames += e.frames;
    if (config_.values.workload.kind != PB_RT_WORKLOAD_CLOSED_LOOP)
        record_between(m.lateness, e.sample.due_ns, e.sample.request_started_ns, o.clock_anomalies);
    if (e.result == Exchange::Result::kTimeout) {
        if (++m.timeouts == 1) events_.add(PB_RT_EVENT_FIRST_TIMEOUT);
        return;
    }
    // A stop closes admission at once, also for the exchange that was under way.
    if (e.result == Exchange::Result::kAbandoned || state_ != PB_RT_RUNNING) {
        ++m.abandoned;
        return;
    }
    ++m.responses;
    ++o.epoch_samples;
    record_between(m.exchange, e.sample.request_started_ns, e.sample.classified_ns, o.clock_anomalies);
    record_between(m.host, e.sample.received_ns, e.sample.classified_ns, o.clock_anomalies);
    record_stage(o.validate, e.sample.received_ns, e.validated_ns, o.clock_anomalies);
    record_stage(o.process, e.validated_ns, e.sample.classified_ns, o.clock_anomalies);
    pb_rt_sample sample = e.sample;
    sample.index = ++samples_;  // From 1, as in the Python SDK.
    if (capture_->started()) {
        if (capture_->offer(sample, transport_->source())) {
            // T3 exists only for a record the capture admitted.
            record_stage(o.accept, e.sample.classified_ns, now_ns(), o.clock_anomalies);
        } else if (!capture_ended_) {
            // The capture has ended by its own rules. Acquisition goes on, as in the Python SDK.
            const auto status = capture_->status();
            if (status.closed) {
                capture_ended_ = true;
                events_.add(PB_RT_EVENT_CAPTURE_ENDED, status.primary_error, status.os_error);
            }
        }
    }
    if (!queue_.push(sample)) {
        if (queue_.dropped() == 1) events_.add(PB_RT_EVENT_FIRST_DROP);
    } else {
        wake_reader();
    }
}

void Runtime::wake_reader() noexcept {
    // One at a time: a reader that was woken takes its samples and then wakes the next one.
    for (auto* reader = readers_; reader != nullptr; reader = reader->next) {
        if (reader->woken || queue_.size() < reader->wanted) continue;
        reader->woken = true;
        reader->ready.notify_one();
        return;
    }
}

void Runtime::wake_readers() noexcept {
    for (auto* reader = readers_; reader != nullptr; reader = reader->next) reader->ready.notify_one();
}

void Runtime::begin_stopping() noexcept {
    state_ = PB_RT_STOPPING;
    stopping_since_ns_ = now_ns();
    metrics_.running_ns = stopping_since_ns_ - running_since_ns_;
    events_.add(PB_RT_EVENT_STOPPING, reason_, static_cast<std::uint32_t>(os_error_));
    capture_->request_stop(cancel_requested_);
    if (cancel_requested_) queue_.discard();
    changed_.notify_all();
    wake_readers();
}

void Runtime::end_session(std::uint32_t outcome) noexcept {
    outcome_ = outcome;
    state_ = PB_RT_TERMINAL;
    if (stopping_since_ns_ != 0) metrics_.stop_ns = now_ns() - stopping_since_ns_;
    events_.add(PB_RT_EVENT_TERMINAL, outcome, static_cast<std::uint32_t>(os_error_));
    changed_.notify_all();
    wake_readers();
}

void Runtime::request_stop(bool cancel) noexcept {
    const Lock lock(mutex_);
    if (state_ >= PB_RT_FINALIZING) return;
    if (cancel ? cancel_requested_ : stop_requested_ || state_ == PB_RT_STOPPING) return;
    stop_requested_ = true;
    cancel_requested_ = cancel_requested_ || cancel;
    if (reason_ == PB_RT_REASON_NONE) reason_ = cancel ? PB_RT_REASON_CANCEL : PB_RT_REASON_STOP;
    events_.add(cancel ? PB_RT_EVENT_CANCEL_REQUESTED : PB_RT_EVENT_STOP_REQUESTED);
    if (unstarted()) {
        end_session(PB_RT_CANCELLED);
        return;
    }
    stop_.signal();
    if (state_ == PB_RT_RUNNING) {
        begin_stopping();
    } else if (state_ == PB_RT_STOPPING) {  // A cancel after a stop.
        capture_->request_stop(true);
        queue_.discard();
    }
}

void Runtime::finish(const End& end) noexcept {
    bool ran = false;
    {
        const Lock lock(mutex_);
        ran = state_ != PB_RT_CREATED;
        if (reason_ == PB_RT_REASON_NONE) {  // The first cause is kept.
            reason_ = end.reason;
            os_error_ = end.os_error;
        }
        if (state_ == PB_RT_RUNNING) begin_stopping();
    }
    transport_->close();
    log(PB_RT_EVENT_LINK_CLOSED);
    if (ran) {
        // Stopping: a cancel still reaches the capture until its queue is empty.
        while (true) {
            const bool joined = capture_->join(0);
            {
                const Lock lock(mutex_);
                if (joined || capture_->status().pending == 0) {
                    state_ = PB_RT_FINALIZING;
                    events_.add(PB_RT_EVENT_FINALIZING);
                    changed_.notify_all();
                    break;
                }
            }
            [[maybe_unused]] const bool ended = capture_->join(1'000'000);
        }
        [[maybe_unused]] const bool joined = capture_->join(-1);
    }
    const Lock lock(mutex_);
    metrics_.acquire_cpu_ns = clock_ns(CLOCK_THREAD_CPUTIME_ID);
    std::uint32_t outcome = PB_RT_COMPLETE;
    if (is_failure(reason_)) {
        outcome = PB_RT_FAILED;
    } else if (!ran) {
        outcome = PB_RT_CANCELLED;
    } else {
        auto capture = capture_state(capture_->started(), capture_->status());
        // The host cancelled only the capture: that is no loss of the session.
        if (capture_cancelled_ && capture == PB_RT_CAPTURE_CANCELLED) capture = PB_RT_CAPTURE_NONE;
        if (capture != PB_RT_CAPTURE_COMPLETE && (capture != PB_RT_CAPTURE_NONE || cancel_requested_))
            outcome = cancel_requested_ ? PB_RT_CANCELLED : PB_RT_INCOMPLETE;
    }
    if (!ran) start_result_ = outcome == PB_RT_CANCELLED ? ECANCELED : EIO;
    end_session(outcome);
}

int Runtime::wait(std::int64_t timeout_ns) noexcept {
    Lock lock(mutex_);
    if (unstarted()) return EPERM;
    return wait_for(changed_, lock, timeout_ns, [this] { return state_ == PB_RT_TERMINAL; }) ? 0 : ETIMEDOUT;
}

int Runtime::read(pb_rt_sample* out, std::uint32_t capacity, std::uint32_t wanted, std::int64_t timeout_ns,
                  std::uint32_t& count) noexcept {
    Lock lock(mutex_);
    if (unstarted()) return EPERM;
    if (wanted > queue_.capacity()) return EINVAL;  // The queue would drop samples and never hold that many.
    const auto satisfied = [&] { return queue_.size() >= wanted || state_ >= PB_RT_STOPPING; };
    if (!satisfied()) {
        Reader reader{.ready = {}, .wanted = wanted};
        auto** link = &readers_;
        while (*link != nullptr) link = &(*link)->next;
        *link = &reader;
        [[maybe_unused]] const bool ready = wait_for(reader.ready, lock, timeout_ns, [&] {
            if (satisfied()) return true;
            reader.woken = false;  // Another reader was faster.
            return false;
        });
        for (link = &readers_; *link != &reader;) link = &(*link)->next;
        *link = reader.next;
    }
    count = queue_.pop(out, capacity);
    wake_reader();
    if (count != 0) return 0;
    return state_ >= PB_RT_STOPPING ? ENODATA : ETIMEDOUT;
}

int Runtime::start_capture(const pb_rt_capture& request) noexcept {
    {
        const Lock lock(mutex_);
        if (state_ != PB_RT_RUNNING) return EPERM;
        if (capture_starting_ || capture_->status().writer_alive != 0) return EBUSY;
        capture_starting_ = true;  // Keeps destroy away until this call is done.
    }
    std::shared_ptr<CaptureSink> created;
    bool late = false;
    int rc = 0;
    try {
        created = std::make_shared<CaptureSink>();
        const BlockedSignals blocked;  // For the writer thread.
        rc = created->start(CaptureSpec(request), config_);
    } catch (const std::system_error& e) {
        rc = e.code().value();
    } catch (...) {
        rc = ENOMEM;
    }
    if (rc == 0) {
        const Lock lock(mutex_);
        if (state_ == PB_RT_RUNNING) {
            capture_.swap(created);  // The ended one is freed below, after the lock.
            capture_ended_ = capture_cancelled_ = false;
            events_.add(PB_RT_EVENT_CAPTURE_STARTED);
        } else {
            late = true;
            rc = EPERM;
        }
    }
    if (late) created->abandon();
    created.reset();
    const Lock lock(mutex_);
    capture_starting_ = false;
    return rc;
}

int Runtime::stop_capture(bool cancel) noexcept {
    const Lock lock(mutex_);
    if (!capture_->started()) return EPERM;
    if (state_ >= PB_RT_FINALIZING) return 0;
    capture_->request_stop(cancel);
    capture_cancelled_ = capture_cancelled_ || cancel;
    if (state_ == PB_RT_RUNNING && !capture_ended_) {
        const auto status = capture_->status();
        capture_ended_ = true;
        events_.add(PB_RT_EVENT_CAPTURE_ENDED, status.primary_error, status.os_error);
    }
    return 0;
}

int Runtime::wait_capture(std::int64_t timeout_ns) noexcept {
    std::shared_ptr<CaptureSink> capture;
    {
        const Lock lock(mutex_);
        if (!capture_->started()) return EPERM;
        capture = capture_;
    }
    return capture->join(timeout_ns) ? 0 : ETIMEDOUT;
}

void Runtime::capture_status(pb_status& out) noexcept {
    const Lock lock(mutex_);
    out = capture_->status();
}

void Runtime::status(pb_rt_status_data& out) noexcept {
    out = {};
    std::memcpy(out.session_id, config_.session_id.data(), config_.session_id.size());
    const Lock lock(mutex_);
    const auto& capture_id = capture_->started() ? capture_->id() : config_.capture.id;
    std::memcpy(out.capture_id, capture_id.data(), capture_id.size());
    out.state = state_;
    out.outcome = outcome_;
    out.reason = reason_;
    out.os_error = static_cast<std::uint32_t>(os_error_);
    out.stop_requested = stop_requested_;
    out.cancel_requested = cancel_requested_;
    out.samples = samples_;
    out.queued = queue_.size();
    out.delivered = queue_.delivered();
    out.dropped = queue_.dropped();
    out.discarded = queue_.discarded();
    const auto capture = capture_->status();
    out.capture_state = capture_state(capture_->started(), capture);
    out.capture_primary_error = capture.primary_error;
    out.capture_cleanup_error = capture.cleanup_error;
    out.capture_os_error = capture.os_error;
    out.capture_offered = capture.offered;
    out.capture_admitted = capture.admitted;
    out.capture_rejected = capture.rejected;
    out.capture_written = capture.written;
    out.capture_failed = capture.failed;
    out.capture_discarded = capture.discarded;
    out.capture_pending = capture.pending;
}

void Runtime::metrics(pb_rt_metrics_data& out) noexcept {
    const Lock lock(mutex_);
    out = metrics_;
    if (state_ == PB_RT_RUNNING) out.running_ns = now_ns() - running_since_ns_;
}

void Runtime::observe(pb_rt_observation& out) noexcept {
    const Lock lock(mutex_);
    out = observed_;
    out.version = PB_RT_OBSERVATION_VERSION;
    out.state = state_;
    out.capture_state = capture_state(capture_->started(), capture_->status());
    out.samples = samples_;
    out.queue_capacity = queue_.capacity();
    out.queue_high_water = queue_.high_water();
    out.queued = queue_.size();
    capture_->observe(out.capture, out.wake, out.stages);
    out.snapshot_ns = now_ns();
    if (out.queued != 0) out.oldest_queued_ns = out.snapshot_ns - std::min(out.snapshot_ns, queue_.oldest_ns());
}

std::uint32_t Runtime::events(std::uint64_t after, pb_rt_event* out, std::uint32_t capacity) noexcept {
    const Lock lock(mutex_);
    return events_.copy(after, out, capacity);
}

}  // namespace pbrt
