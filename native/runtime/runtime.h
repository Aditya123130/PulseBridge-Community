// The lifecycle: who may do what, when. Owns every other part of a session.
//
// Locking: mutex_ protects everything declared after it. Lock order: mutex_, then the
// capture engine's own lock. Nothing that waits for a link, a disk or a thread runs
// under mutex_. The members before it are constant after construction, or belong to
// the acquisition thread (docs/V85_A1_RUNTIME_LIFECYCLE_SPEC.md).
#pragma once
#include <condition_variable>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>

#include "capture_sink.h"
#include "config.h"
#include "observability.h"
#include "sample_queue.h"
#include "session.h"
#include "transport.h"

namespace pbrt {

class Runtime final : private ExchangeSink {
public:
    explicit Runtime(const pb_rt_config& config);  // A validated config.
    Runtime(const Runtime&) = delete;
    Runtime& operator=(const Runtime&) = delete;
    ~Runtime();  // Requires idle().

    [[nodiscard]] int start() noexcept;
    void request_stop(bool cancel) noexcept;
    [[nodiscard]] int wait(std::int64_t timeout_ns) noexcept;
    [[nodiscard]] int read(pb_rt_sample* out, std::uint32_t capacity, std::int64_t timeout_ns,
                           std::uint32_t& count) noexcept;
    void status(pb_rt_status_data& out) noexcept;
    void metrics(pb_rt_metrics_data& out) noexcept;
    void observe(pb_rt_observation& out) noexcept;
    [[nodiscard]] std::uint32_t events(std::uint64_t after, pb_rt_event* out, std::uint32_t capacity) noexcept;
    [[nodiscard]] bool idle() noexcept;  // Created or terminal, with no start in progress.

private:
    using Lock = std::unique_lock<std::mutex>;

    // The acquisition thread.
    void acquire() noexcept;
    [[nodiscard]] End start_and_run();
    void finish(const End& end) noexcept;
    void exchange_finished(const Exchange& exchange) noexcept override;
    void log(std::uint32_t code) noexcept;

    // With mutex_ held.
    [[nodiscard]] bool unstarted() const noexcept { return state_ == PB_RT_CREATED && !starting_; }
    void begin_stopping() noexcept;
    void end_session(std::uint32_t outcome) noexcept;

    const Config config_;
    const std::unique_ptr<Transport> transport_;
    Session session_;
    StopToken stop_;
    std::thread thread_;

    std::mutex mutex_;
    std::condition_variable changed_;   // state_ or start_result_
    std::condition_variable readable_;  // queue_, or no sample can come any more
    std::uint32_t state_ = PB_RT_CREATED, outcome_ = PB_RT_NONE, reason_ = PB_RT_REASON_NONE;
    int os_error_ = 0;
    bool starting_ = false, stop_requested_ = false, cancel_requested_ = false;
    bool capture_ended_ = false;
    std::optional<int> start_result_;
    std::uint32_t readers_ = 0;
    std::uint64_t samples_ = 0, running_since_ns_ = 0, stopping_since_ns_ = 0;
    CaptureSink capture_;  // Its engine is set once, before running, and has its own lock.
    SampleQueue queue_;
    EventLog events_;
    pb_rt_metrics_data metrics_{};
    pb_rt_observation observed_{};  // Only the counters that nothing above has.
};

}  // namespace pbrt
