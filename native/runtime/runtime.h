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
    [[nodiscard]] int read(pb_rt_sample* out, std::uint32_t capacity, std::uint32_t wanted, std::int64_t timeout_ns,
                           std::uint32_t& count) noexcept;
    [[nodiscard]] int start_capture(const pb_rt_capture& capture) noexcept;  // A valid one with a path.
    [[nodiscard]] int stop_capture(bool cancel) noexcept;
    [[nodiscard]] int wait_capture(std::int64_t timeout_ns) noexcept;
    void capture_status(pb_status& out) noexcept;
    void status(pb_rt_status_data& out) noexcept;
    void metrics(pb_rt_metrics_data& out) noexcept;
    void observe(pb_rt_observation& out) noexcept;
    [[nodiscard]] std::uint32_t events(std::uint64_t after, pb_rt_event* out, std::uint32_t capacity) noexcept;
    [[nodiscard]] bool idle() noexcept;  // Created or terminal, with no start or capture start in progress.

private:
    using Lock = std::unique_lock<std::mutex>;
    // One blocked read, on its caller's stack. A sample wakes only a reader that it can satisfy.
    struct Reader {
        std::condition_variable ready;
        std::uint32_t wanted;
        bool woken = false;
        Reader* next = nullptr;
    };

    // The acquisition thread.
    void acquire() noexcept;
    [[nodiscard]] End start_and_run();
    void finish(const End& end) noexcept;
    void exchange_finished(const Exchange& exchange) noexcept override;
    void log(std::uint32_t code) noexcept;

    // With mutex_ held.
    [[nodiscard]] bool unstarted() const noexcept { return state_ == PB_RT_CREATED && !starting_; }
    void wake_reader() noexcept;   // After the queue changed.
    void wake_readers() noexcept;  // No sample can come any more.
    void begin_stopping() noexcept;
    void end_session(std::uint32_t outcome) noexcept;

    const Config config_;
    const std::unique_ptr<Transport> transport_;
    Session session_;
    StopToken stop_;
    std::thread thread_;

    std::mutex mutex_;
    std::condition_variable changed_;   // state_ or start_result_
    std::uint32_t state_ = PB_RT_CREATED, outcome_ = PB_RT_NONE, reason_ = PB_RT_REASON_NONE;
    int os_error_ = 0;
    bool starting_ = false, start_returning_ = false, stop_requested_ = false, cancel_requested_ = false;
    bool capture_ended_ = false, capture_starting_ = false, capture_cancelled_ = false;
    std::optional<int> start_result_;
    Reader* readers_ = nullptr;  // Oldest first.
    std::uint64_t samples_ = 0, running_since_ns_ = 0, stopping_since_ns_ = 0;
    // The newest capture; never null. Replaced only while running, and only after its writer
    // ended. A call that waits for the writer without mutex_ holds its own reference.
    std::shared_ptr<CaptureSink> capture_;
    SampleQueue queue_;
    EventLog events_;
    pb_rt_metrics_data metrics_{};
    pb_rt_observation observed_{};  // Only the counters that nothing above has.
};

}  // namespace pbrt
