// Fault injection, ownership and concurrency checks for the native runtime.
//
// check_support.h replaces the calls that are made to fail. Every check runs in both the
// plain and the sanitizer builds.
//
//   runtime_check DIRECTORY [ROUNDS]
#include "check_support.h"

#include <fstream>

#include "runtime/observability.h"
#include "runtime/sample_queue.h"

using namespace check;

namespace {

void check_failed_start(pb_rt_config config, std::uint32_t reason, std::uint32_t error, const std::string& path) {
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == EIO);
    const auto s = status_of(runtime);
    CHECK(s.state == PB_RT_TERMINAL && s.outcome == PB_RT_FAILED && s.reason == reason && s.os_error == error);
    CHECK(s.capture_state == PB_RT_CAPTURE_NONE && s.samples == 0);
    CHECK(pb_rt_start(runtime) == EPERM && pb_rt_wait(runtime, 0) == 0);
    CHECK(pb_rt_request_stop(runtime, 1) == 0 && status_of(runtime).cancel_requested == 0);
    CHECK(!has_event(runtime, PB_RT_EVENT_RUNNING));
    CHECK(pb_rt_destroy(runtime) == 0);
    CHECK(path.empty() || !exists(path));
}

void start_failures() {
    const auto path = new_path();
    auto config = defaults();
    set_capture(config, path);
    auto broken = config;
    broken.synthetic.fail_open = ENODEV;
    check_failed_start(broken, PB_RT_REASON_OPEN_FAILED, ENODEV, path);
    broken = config;
    broken.synthetic.fail_handshake = EPROTO;
    check_failed_start(broken, PB_RT_REASON_HANDSHAKE_FAILED, EPROTO, path);
    broken = config;
    broken.synthetic.reply_delay_ns = 1'000'000'000;
    broken.response_timeout_ns = 1'000'000;
    check_failed_start(broken, PB_RT_REASON_HANDSHAKE_FAILED, ETIMEDOUT, path);
    open_error = EROFS;
    check_failed_start(config, PB_RT_REASON_CAPTURE_START_FAILED, EROFS, path);
    create_error = EAGAIN;  // The acquisition thread itself.
    check_failed_start(config, PB_RT_REASON_THREAD_FAILED, EAGAIN, path);
    create_error = EAGAIN;  // The capture engine's writer thread: the file already exists then.
    create_skip = 1;
    check_failed_start(config, PB_RT_REASON_CAPTURE_START_FAILED, EAGAIN, path);
    create_skip = 0;
    const auto missing = directory + "/no-such-directory/capture.jsonl";
    set_capture(config, missing);
    check_failed_start(config, PB_RT_REASON_CAPTURE_START_FAILED, ENOENT, missing);
}

// Fails every allocation of create and of start in turn.
void allocation_failures() {
    const auto path = new_path();
    auto config = defaults();
    config.max_events = 10;
    set_capture(config, path);
    const std::uint64_t schedule[] = {0, 1, 2};
    config.workload.kind = PB_RT_WORKLOAD_SCHEDULE;
    config.workload.schedule_ns = schedule;
    config.workload.schedule_length = 3;
    pb_runtime* runtime = nullptr;
    long steps = 0;
    for (;; ++steps) {
        const long before = live;
        fail_host = steps;
        const int rc = pb_rt_create(&config, sizeof config, &runtime);
        const bool done = fail_host >= 0;
        fail_host = -1;
        if (done) {
            CHECK(rc == 0 && pb_rt_destroy(runtime) == 0);
            break;
        }
        CHECK(rc == ENOMEM && runtime == nullptr && live == before);
    }
    CHECK(steps >= 5);
    eventfd_error = EMFILE;
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == EMFILE && runtime == nullptr);

    runtime = create(config);  // The memory for the thread object.
    fail_host = 0;
    CHECK(pb_rt_start(runtime) == EIO);
    CHECK(fail_host < 0);
    CHECK(status_of(runtime).reason == PB_RT_REASON_THREAD_FAILED && status_of(runtime).os_error == ENOMEM);
    CHECK(pb_rt_destroy(runtime) == 0);

    long start_steps = 0;
    for (;; ++start_steps) {
        runtime = create(config);
        fail_acquire = start_steps;
        const int rc = pb_rt_start(runtime);
        const bool failed_at_start = rc != 0;
        CHECK(rc == 0 || rc == EIO);
        CHECK(pb_rt_wait(runtime, kLong) == 0);
        const bool done = fail_acquire >= 0;
        fail_acquire = -1;
        const auto s = status_of(runtime);
        if (failed_at_start) {
            CHECK(s.reason == PB_RT_REASON_OUT_OF_MEMORY || s.reason == PB_RT_REASON_CAPTURE_START_FAILED);
            CHECK(s.os_error == ENOMEM && !exists(path));
        } else {
            // After start only the capture can run out of memory; the session goes on.
            CHECK(s.reason == PB_RT_REASON_WORKLOAD_END && s.samples == 3);
            CHECK(exists(path) && ::unlink(path.c_str()) == 0);
        }
        CHECK(pb_rt_destroy(runtime) == 0);
        if (done) break;
    }
    CHECK(start_steps >= 3);
    std::printf("   failed allocations: %ld in create, %ld in the acquisition thread\n", steps, start_steps);
}

void stop_during_start() {
    for (const int cancel : {0, 1}) {
        const auto path = new_path();
        auto config = defaults();
        set_capture(config, path);
        config.synthetic.reply_delay_ns = 3600'000'000'000ull;  // The handshake never ends by itself.
        config.response_timeout_ns = 3600'000'000'000ull;
        auto* runtime = create(config);
        int result = 0;
        std::thread starter([&] { result = pb_rt_start(runtime); });
        until([&] { return has_event(runtime, PB_RT_EVENT_LINK_OPEN); });
        CHECK(pb_rt_destroy(runtime) == EBUSY && pb_rt_start(runtime) == EPERM);
        CHECK(status_of(runtime).state == PB_RT_CREATED && pb_rt_wait(runtime, 1000) == ETIMEDOUT);
        CHECK(pb_rt_request_stop(runtime, cancel) == 0);
        starter.join();
        CHECK(result == ECANCELED);
        const auto s = status_of(runtime);
        CHECK(s.state == PB_RT_TERMINAL && s.outcome == PB_RT_CANCELLED);
        CHECK(s.reason == static_cast<std::uint32_t>(cancel ? PB_RT_REASON_CANCEL : PB_RT_REASON_STOP));
        CHECK(!exists(path));
        CHECK(pb_rt_destroy(runtime) == 0);
    }
}

// The session has ended, but the host that started it has not run since: a signal holds it inside
// pb_rt_start. Until it returns the runtime is not free to go.
std::atomic<bool> starter_held{false}, starter_free{false};
void hold(int) {
    starter_held = true;
    while (!starter_free) ::usleep(100);
}
void destroy_while_start_returns() {
    starter_held = starter_free = false;
    struct sigaction action{}, before{};
    action.sa_handler = hold;
    CHECK(::sigaction(SIGUSR1, &action, &before) == 0);
    auto config = defaults();
    config.synthetic.reply_delay_ns = 3600'000'000'000ull;
    config.response_timeout_ns = 3600'000'000'000ull;
    auto* runtime = create(config);
    int result = 0;
    std::thread starter([&] { result = pb_rt_start(runtime); });
    until([&] { return has_event(runtime, PB_RT_EVENT_LINK_OPEN); });
    std::this_thread::sleep_for(std::chrono::milliseconds(20));  // Now it waits for the result.
    CHECK(::pthread_kill(starter.native_handle(), SIGUSR1) == 0);
    until([&] { return starter_held.load(); });
    CHECK(pb_rt_request_stop(runtime, 1) == 0 && pb_rt_wait(runtime, -1) == 0);
    CHECK(pb_rt_destroy(runtime) == EBUSY);
    starter_free = true;
    starter.join();
    CHECK(result == ECANCELED && pb_rt_destroy(runtime) == 0);
    CHECK(::sigaction(SIGUSR1, &before, nullptr) == 0);
}

// The stop comes when the capture engine already runs, but the session does not: the
// acquisition thread is held right after it created the writer. The unused file must go.
void stop_wins_after_capture_start() {
    for (const int cancel : {0, 1}) {
        const auto path = new_path();
        auto config = defaults();
        set_capture(config, path);
        auto* runtime = create(config);
        hold_acquire = true;
        int result = 0;
        std::thread starter([&] { result = pb_rt_start(runtime); });
        until([] { return held == 1; });
        CHECK(exists(path) && status_of(runtime).state == PB_RT_CREATED);
        CHECK(pb_rt_request_stop(runtime, cancel) == 0);
        hold_acquire = false;
        starter.join();
        const auto s = status_of(runtime);
        CHECK(result == ECANCELED && s.outcome == PB_RT_CANCELLED);
        CHECK(s.capture_state == PB_RT_CAPTURE_NONE && !exists(path));
        CHECK(pb_rt_destroy(runtime) == 0);
    }
}

void stop_interrupts_waits() {
    auto config = defaults();
    config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
    config.workload.interval_ns = 3600'000'000'000ull;
    auto* runtime = create(config);  // Waiting for the second request.
    CHECK(pb_rt_start(runtime) == 0);
    until([&] { return status_of(runtime).samples == 1; });
    CHECK(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, kLong) == 0);
    pb_rt_sample sample;
    std::uint32_t count = 0;
    // A stop keeps what was queued readable; then there is nothing left.
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 1, 0, &count) == 0 && count == 1);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 1, -1, &count) == ENODATA && count == 0);
    CHECK(pb_rt_destroy(runtime) == 0);

    config = defaults();
    config.synthetic.drop_every = 1;  // Waiting for a reply that never comes.
    config.response_timeout_ns = 3600'000'000'000ull;
    runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    std::thread reader([&] {
        pb_rt_sample row;
        std::uint32_t rows = 0;
        CHECK(pb_rt_read(runtime, &row, sizeof row, 1, -1, &rows) == ENODATA);
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    CHECK(pb_rt_request_stop(runtime, 1) == 0 && pb_rt_wait(runtime, kLong) == 0);
    reader.join();
    pb_rt_metrics_data m;
    CHECK(pb_rt_metrics(runtime, &m, sizeof m) == 0 && m.requests == m.abandoned && m.responses == 0);
    CHECK(status_of(runtime).outcome == PB_RT_CANCELLED);
    CHECK(pb_rt_destroy(runtime) == 0);
}

// A stop closes admission at once, also for the exchange that is under way.
void stop_closes_admission() {
    for (int i = 0; i < 200; ++i) {
        auto* runtime = create(defaults());
        CHECK(pb_rt_start(runtime) == 0);
        while (status_of(runtime).samples == 0) std::this_thread::yield();
        CHECK(pb_rt_request_stop(runtime, 0) == 0);
        const auto at_stop = status_of(runtime).samples;
        CHECK(pb_rt_wait(runtime, kLong) == 0);
        CHECK(status_of(runtime).samples == at_stop);
        CHECK(pb_rt_destroy(runtime) == 0);
    }
}

// A capture that must outlast a blocked disk. The default queue holds 1024 records, 20 ms at the
// 20 us these checks used: a machine that paused the writer for longer ended the capture with
// PB_QUEUE_LIMIT, as it should, before the check had closed the gate. This queue holds 6 s.
constexpr std::uint64_t kDiskInterval = 100'000;
void outlast_a_blocked_disk(pb_rt_capture& capture) {
    capture.max_pending_records = 65536;
    capture.max_pending_bytes = std::uint64_t{1} << 28;
}

// The disk blocks. No control call may wait for it, a cancel must still reach the
// capture while stopping, and the records it removes must be counted.
void blocked_disk() {
    for (const bool cancel : {false, true}) {
        const auto path = new_path();
        auto config = defaults();
        set_capture(config, path);
        outlast_a_blocked_disk(config.capture);
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        config.workload.interval_ns = kDiskInterval;
        config.capture.flush_records = 1;
        config.sample_capacity = 16;
        auto* runtime = create(config);
        CHECK(pb_rt_start(runtime) == 0);
        until([&] { return status_of(runtime).capture_written >= 3; });
        gate_closed = true;
        until([&] { return gated > 0 && status_of(runtime).capture_pending >= 5 && status_of(runtime).dropped > 0; });
        const auto begin = std::chrono::steady_clock::now();
        CHECK(pb_rt_request_stop(runtime, 0) == 0);
        CHECK(status_of(runtime).state == PB_RT_STOPPING);
        CHECK(pb_rt_wait(runtime, 1'000'000) == ETIMEDOUT);
        CHECK(pb_rt_destroy(runtime) == EBUSY);
        const auto stopping = status_of(runtime);
        CHECK(stopping.state == PB_RT_STOPPING && stopping.capture_state == PB_RT_CAPTURE_STOPPING);
        if (cancel) CHECK(pb_rt_request_stop(runtime, 1) == 0 && status_of(runtime).cancel_requested == 1);
        CHECK(std::chrono::steady_clock::now() - begin < std::chrono::seconds(5));
        gate_closed = false;
        CHECK(pb_rt_wait(runtime, kLong) == 0);
        const auto s = status_of(runtime);
        CHECK(s.reason == PB_RT_REASON_STOP && s.dropped > 0 && has_event(runtime, PB_RT_EVENT_FIRST_DROP));
        if (cancel) {
            CHECK(s.outcome == PB_RT_CANCELLED && s.capture_state == PB_RT_CAPTURE_CANCELLED);
            CHECK(s.capture_discarded > 0 && s.queued == 0 && s.discarded > 0);
        } else {
            CHECK(s.outcome == PB_RT_COMPLETE && s.capture_state == PB_RT_CAPTURE_COMPLETE);
            CHECK(s.capture_written == s.samples + 1 && s.queued == 16);  // One lifecycle record opens the file.
        }
        CHECK(pb_rt_destroy(runtime) == 0);
    }
}

// The capture fails while the session runs: acquisition goes on and the outcome says so.
void capture_failure_is_not_fatal() {
    const auto path = new_path();
    auto config = defaults();
    set_capture(config, path);
    config.capture.max_pending_records = 4;
    config.max_events = 2000;
    config.sample_capacity = 2000;
    gate_closed = true;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    until([&] { return status_of(runtime).samples == 2000; });
    gate_closed = false;
    CHECK(pb_rt_wait(runtime, kLong) == 0);
    const auto s = status_of(runtime);
    CHECK(s.outcome == PB_RT_INCOMPLETE && s.reason == PB_RT_REASON_EVENT_LIMIT);
    CHECK(s.capture_state == PB_RT_CAPTURE_FAILED && s.capture_primary_error == PB_QUEUE_LIMIT);
    CHECK(s.queued == 2000 && has_event(runtime, PB_RT_EVENT_CAPTURE_ENDED));
    CHECK(pb_rt_destroy(runtime) == 0);
}

void link_loss() {
    auto config = defaults();
    config.synthetic.disconnect_after = 7;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0 && pb_rt_wait(runtime, kLong) == 0);
    auto s = status_of(runtime);
    CHECK(s.outcome == PB_RT_FAILED && s.reason == PB_RT_REASON_LINK_LOST && s.os_error == EIO && s.samples == 7);
    CHECK(pb_rt_destroy(runtime) == 0);

    config = defaults();
    config.synthetic.drop_every = 1;
    config.response_timeout_ns = 1'000'000;
    runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0 && pb_rt_wait(runtime, kLong) == 0);
    s = status_of(runtime);
    pb_rt_metrics_data m;
    CHECK(pb_rt_metrics(runtime, &m, sizeof m) == 0);
    CHECK(s.reason == PB_RT_REASON_LINK_LOST && s.os_error == ETIMEDOUT && m.timeouts == 3 && m.requests == 3);
    CHECK(pb_rt_destroy(runtime) == 0);
}

// The budget: the acquisition thread allocates nothing after start.
void allocation_budget() {
    auto config = defaults();
    config.max_events = 5000;
    config.sample_capacity = 5000;
    acquire_allocations = 0;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0 && pb_rt_wait(runtime, kLong) == 0);
    CHECK(pb_rt_destroy(runtime) == 0);
    CHECK(acquire_allocations == 0);
    // With a capture the engine's queue buffer grows on the offering thread until it has
    // its working size. That is the engine's V8.4 behaviour; it must stop growing.
    long counts[2];
    for (const int longer : {0, 1}) {
        const auto path = new_path();
        set_capture(config, path);
        config.max_events = longer ? 6000 : 1500;
        config.sample_capacity = 6000;
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        config.workload.interval_ns = 100'000;
        runtime = create(config);
        CHECK(pb_rt_start(runtime) == 0);
        acquire_allocations = 0;  // Within microseconds of the first request.
        CHECK(pb_rt_wait(runtime, kLong) == 0);
        CHECK(pb_rt_destroy(runtime) == 0);
        counts[longer] = acquire_allocations;
    }
    std::printf("   allocations on the acquisition thread after start: 0 without a capture; with one, "
                "%ld for 1500 samples and %ld for 6000\n", counts[0], counts[1]);
    CHECK(counts[1] < 64);
}

pb_rt_capture live_capture(const std::string& path) {
    auto config = defaults();
    set_capture(config, path);
    return config.capture;
}

pb_rt_capture patient_capture(const std::string& path) {
    auto capture = live_capture(path);
    outlast_a_blocked_disk(capture);
    return capture;
}

// Captures of a running session, one after another; the disk may block and the host may cancel.
void live_captures() {
    auto config = defaults();
    config.sample_capacity = 16;
    config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
    config.workload.interval_ns = kDiskInterval;
    auto* runtime = create(config);
    const auto first = new_path(), second = new_path(), third = new_path();
    auto capture = patient_capture(first);
    pb_status s;
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == EPERM && !exists(first));
    CHECK(pb_rt_start(runtime) == 0);
    CHECK(pb_rt_capture_stop(runtime, 0) == EPERM && pb_rt_capture_wait(runtime, 0) == EPERM);
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture - 1) == EINVAL);
    capture.flush_records = 0;
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == EINVAL && !exists(first));
    const pb_rt_capture none = defaults().capture;
    CHECK(pb_rt_capture_start(runtime, &none, sizeof none) == EINVAL);
    capture.flush_records = 1;
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == 0);
    until([&] { return status_of(runtime).capture_written >= 3; });
    // The disk blocks: control stays immediate, and the writer cannot be replaced.
    gate_closed = true;
    until([&] { return gated > 0 && status_of(runtime).capture_pending >= 5; });
    CHECK(pb_rt_capture_stop(runtime, 0) == 0);
    const auto offered = status_of(runtime).capture_offered;
    CHECK(pb_rt_capture_wait(runtime, 1'000'000) == ETIMEDOUT);
    capture = patient_capture(second);
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == EBUSY && !exists(second));
    const auto samples = status_of(runtime).samples;
    until([&] { return status_of(runtime).samples > samples + 5; });
    CHECK(status_of(runtime).capture_offered == offered && status_of(runtime).capture_state == PB_RT_CAPTURE_STOPPING);
    CHECK(pb_rt_capture_stop(runtime, 1) == 0);  // A cancel may follow a stop.
    gate_closed = false;
    CHECK(pb_rt_capture_wait(runtime, kLong) == 0 && pb_rt_capture_status(runtime, &s, sizeof s) == 0);
    CHECK(s.offered == offered && s.discarded > 0 && s.writer_alive == 0);
    CHECK(status_of(runtime).capture_state == PB_RT_CAPTURE_CANCELLED && status_of(runtime).state == PB_RT_RUNNING);
    // The next one starts with its own counters and runs until the session stops.
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == 0);
    CHECK(status_of(runtime).capture_state == PB_RT_CAPTURE_RECORDING && status_of(runtime).capture_discarded == 0);
    CHECK(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, kLong) == 0);
    CHECK(status_of(runtime).outcome == PB_RT_COMPLETE && status_of(runtime).capture_state == PB_RT_CAPTURE_COMPLETE);
    CHECK(pb_rt_capture_stop(runtime, 1) == 0 && pb_rt_capture_wait(runtime, 0) == 0);
    CHECK(status_of(runtime).capture_state == PB_RT_CAPTURE_COMPLETE);
    capture = patient_capture(third);
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == EPERM && !exists(third));
    CHECK(pb_rt_destroy(runtime) == 0);

    // A capture that the host cancelled is no loss of the session, one that failed is.
    for (const bool fails : {false, true}) {
        runtime = create(config);
        CHECK(pb_rt_start(runtime) == 0);
        const auto path = new_path();
        capture = patient_capture(path);
        if (fails) capture.max_record_bytes = 1024, capture.max_file_bytes = 32768 + 1024;
        CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == 0);
        if (!fails) CHECK(pb_rt_capture_stop(runtime, 1) == 0);
        CHECK(pb_rt_capture_wait(runtime, kLong) == 0);
        CHECK(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, kLong) == 0);
        CHECK(status_of(runtime).capture_state ==
              static_cast<std::uint32_t>(fails ? PB_RT_CAPTURE_FAILED : PB_RT_CAPTURE_CANCELLED));
        CHECK(status_of(runtime).outcome == static_cast<std::uint32_t>(fails ? PB_RT_INCOMPLETE : PB_RT_COMPLETE));
        CHECK(pb_rt_destroy(runtime) == 0);
    }
}

// Every way a live capture can fail to start leaves the session, and no file, behind.
void live_capture_failures() {
    auto config = defaults();
    config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
    config.workload.interval_ns = 100'000;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    const auto path = new_path();
    const auto capture = live_capture(path);
    open_error = EMFILE;
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == EMFILE);
    create_skip = 0;
    create_error = EAGAIN;
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) != 0 && !exists(path));
    int steps = 0;
    for (;; ++steps) {
        CHECK(steps < 1000);
        fail_host = steps;
        const int rc = pb_rt_capture_start(runtime, &capture, sizeof capture);
        fail_host = -1;
        if (rc == 0) break;
        CHECK(rc == ENOMEM && !exists(path) && status_of(runtime).state == PB_RT_RUNNING);
        CHECK(status_of(runtime).capture_state == PB_RT_CAPTURE_NONE);
    }
    CHECK(steps >= 3);
    CHECK(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, kLong) == 0);
    CHECK(status_of(runtime).outcome == PB_RT_COMPLETE && pb_rt_destroy(runtime) == 0);

    // The session ends while the capture is being created: its writer already runs, its file exists.
    runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    const auto late = new_path(), other = new_path();
    int result = 0;
    hold_other = true;
    std::thread starter([&] {
        const auto request = live_capture(late);
        result = pb_rt_capture_start(runtime, &request, sizeof request);
    });
    until([] { return held == 1; });
    const auto busy = live_capture(other);
    CHECK(pb_rt_capture_start(runtime, &busy, sizeof busy) == EBUSY && !exists(other));
    CHECK(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, kLong) == 0);
    CHECK(exists(late) && pb_rt_destroy(runtime) == EBUSY);
    hold_other = false;
    starter.join();
    CHECK(result == EPERM && !exists(late));
    CHECK(status_of(runtime).outcome == PB_RT_COMPLETE && status_of(runtime).capture_state == PB_RT_CAPTURE_NONE);
    CHECK(pb_rt_destroy(runtime) == 0);
}

void batch_reads() {
    auto config = defaults();
    std::array<std::uint64_t, 8> schedule{};
    schedule[7] = 3600'000'000'000ull;  // Seven at once, and one that never comes.
    config.workload.kind = PB_RT_WORKLOAD_SCHEDULE;
    config.workload.schedule_ns = schedule.data();
    config.workload.schedule_length = schedule.size();
    config.sample_capacity = 8;
    auto* runtime = create(config);
    std::array<pb_rt_sample, 8> rows;
    std::uint32_t count = 9;
    const auto read = [&](std::uint32_t wanted, std::int64_t timeout) {
        return pb_rt_read_batch(runtime, rows.data(), sizeof rows[0], rows.size(), wanted, timeout, &count);
    };
    CHECK(read(1, 0) == EPERM && count == 0);
    CHECK(pb_rt_start(runtime) == 0);
    CHECK(read(7, kLong) == 0 && count == 7 && rows[6].index == 7);
    CHECK(read(1, 0) == ETIMEDOUT && count == 0 && read(0, 0) == EINVAL && read(9, 0) == EINVAL);
    CHECK(pb_rt_read_batch(runtime, rows.data(), sizeof rows[0] - 1, 8, 1, 0, &count) == EINVAL);
    CHECK(pb_rt_read_batch(runtime, rows.data(), sizeof rows[0], 8, 1, 0, nullptr) == EINVAL);
    // Several blocked readers with different minima all end with a stop.
    std::vector<std::thread> readers;
    for (std::uint32_t wanted = 1; wanted <= 8; ++wanted)
        readers.emplace_back([runtime, wanted] {
            std::array<pb_rt_sample, 8> own;
            std::uint32_t own_count = 9;
            CHECK(pb_rt_read_batch(runtime, own.data(), sizeof own[0], 8, wanted, -1, &own_count) == ENODATA);
            CHECK(own_count == 0);
        });
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    CHECK(pb_rt_request_stop(runtime, 0) == 0);
    for (auto& reader : readers) reader.join();
    CHECK(pb_rt_wait(runtime, kLong) == 0 && pb_rt_destroy(runtime) == 0);
}

// A batch that crosses the end of the ring keeps its order.
void queue_wrap() {
    pbrt::SampleQueue queue(8);
    std::array<pb_rt_sample, 8> rows{};
    pb_rt_sample sample{};
    const auto push = [&](int n) {
        for (int i = 0; i < n; ++i) {
            ++sample.index;
            CHECK(queue.push(sample));
        }
    };
    push(8);
    CHECK(queue.pop(rows.data(), 5) == 5 && rows[4].index == 5);
    push(5);
    CHECK(queue.pop(rows.data(), 8) == 8 && queue.size() == 0);
    for (std::uint64_t i = 0; i < 8; ++i) CHECK(rows[i].index == 6 + i);
}

// A stop ends a blocked read at once, also while the capture cannot finish.
void stop_wakes_readers_before_the_disk() {
    const auto path = new_path();
    auto config = defaults();
    set_capture(config, path);
    config.capture.flush_records = 1;
    config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
    config.workload.interval_ns = 20'000'000;
    config.sample_capacity = 4096;  // More than the check can last, so the read never has enough.
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    until([&] { return status_of(runtime).capture_written >= 2; });
    gate_closed = true;
    until([&] { return gated > 0 && status_of(runtime).capture_pending >= 1; });
    std::atomic<bool> done{false};
    std::thread reader([&] {
        std::vector<pb_rt_sample> own(4096);
        std::uint32_t count = 0;
        CHECK(pb_rt_read_batch(runtime, own.data(), sizeof own[0], 4096, 4096, -1, &count) == 0 && count > 0);
        done = true;
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(5));
    CHECK(!done && pb_rt_request_stop(runtime, 0) == 0);
    until([&] { return done.load(); });
    CHECK(status_of(runtime).state == PB_RT_STOPPING);
    gate_closed = false;
    reader.join();
    CHECK(pb_rt_wait(runtime, kLong) == 0 && pb_rt_destroy(runtime) == 0);
}

// Whether a thread sleeps in the kernel, 20 times in a row: a lock is held for much less.
bool sleeping(pid_t thread) {
    for (int i = 0; i < 20; ++i) {
        std::ifstream file("/proc/self/task/" + std::to_string(thread) + "/stat");
        std::string line;
        std::getline(file, line);
        const auto name_end = line.rfind(')');
        if (name_end == std::string::npos || line.compare(name_end, 3, ") S") != 0) return false;
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
    return true;
}

// One sample, once both readers sleep; false if it came earlier, which proves nothing.
bool one_sample_for_the_small_reader(std::uint64_t due_ns) {
    auto config = defaults();
    std::array<std::uint64_t, 2> schedule{due_ns, 3600'000'000'000ull};  // The second never comes.
    config.workload.kind = PB_RT_WORKLOAD_SCHEDULE;
    config.workload.schedule_ns = schedule.data();
    config.workload.schedule_length = schedule.size();
    config.sample_capacity = 8;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0);
    std::atomic<pid_t> large_id{0}, small_id{0};
    std::atomic<bool> done{false};
    std::thread large([&] {
        std::array<pb_rt_sample, 8> own;
        std::uint32_t count = 0;
        large_id = ::gettid();
        CHECK(pb_rt_read_batch(runtime, own.data(), sizeof own[0], 8, 8, -1, &count) == ENODATA && count == 0);
    });
    until([&] { return large_id != 0 && sleeping(large_id); });  // The large one is the first in line.
    std::thread small([&] {
        pb_rt_sample own;
        std::uint32_t count = 0;
        small_id = ::gettid();
        CHECK(pb_rt_read_batch(runtime, &own, sizeof own, 1, 1, -1, &count) == 0 && count == 1);
        done = true;
    });
    until([&] { return done || (small_id != 0 && sleeping(small_id)); });
    const bool in_time = status_of(runtime).samples == 0;
    until([&] { return done.load(); });
    small.join();
    CHECK(pb_rt_request_stop(runtime, 0) == 0);
    large.join();
    CHECK(pb_rt_wait(runtime, kLong) == 0 && pb_rt_destroy(runtime) == 0);
    return in_time;
}

// A reader that never gets enough does not keep the samples from a later, smaller reader.
void small_reader_behind_a_large_one() {
    std::uint64_t due_ns = 50'000'000;
    while (!one_sample_for_the_small_reader(due_ns)) {
        due_ns *= 4;
        CHECK(due_ns < 20'000'000'000ull);
    }
}

// Readers with different minima share one stream. A reader that waits for more than there
// is must not take the wake-up of one that would be satisfied: this would end in a deadlock.
void mixed_readers() {
    for (int round = 0; round < 20; ++round) {
        auto config = defaults();
        config.sample_capacity = 64;
        auto* runtime = create(config);
        CHECK(pb_rt_start(runtime) == 0);
        std::atomic<std::uint64_t> received{0};
        std::vector<std::thread> readers;
        for (const std::uint32_t wanted : {64u, 1u, 16u, 1u})
            readers.emplace_back([&received, runtime, wanted] {
                std::array<pb_rt_sample, 64> own;
                std::uint32_t own_count = 0;
                for (int i = 0; i < 50; ++i) {
                    const int rc = pb_rt_read_batch(runtime, own.data(), sizeof own[0], 64, wanted, kLong, &own_count);
                    CHECK(rc == 0 && own_count >= wanted);
                    received += own_count;
                }
            });
        for (auto& reader : readers) reader.join();
        CHECK(pb_rt_request_stop(runtime, 1) == 0 && pb_rt_wait(runtime, kLong) == 0);
        CHECK(status_of(runtime).delivered == received && pb_rt_destroy(runtime) == 0);
    }
}

void repeated_lifecycles(int rounds) {
    for (int i = 0; i < rounds; ++i) {
        auto config = defaults();
        const auto path = directory + "/repeat.jsonl";
        if (i % 2 == 0) set_capture(config, path);
        config.max_events = 20;
        auto* runtime = create(config);
        CHECK(pb_rt_start(runtime) == 0 && pb_rt_wait(runtime, kLong) == 0);
        CHECK(status_of(runtime).outcome == PB_RT_COMPLETE);
        CHECK(pb_rt_destroy(runtime) == 0);
        if (i % 2 == 0) CHECK(::unlink(path.c_str()) == 0);
    }
}

// Many host threads use one runtime in every way the interface allows, from before
// start until terminal. Each sees states only move forward and coherent counters.
void concurrent_hosts(int rounds) {
    std::array<int, 5> outcomes{};
    for (int round = 0; round < rounds; ++round) {
        std::mt19937 random(static_cast<unsigned>(round));
        const auto path = directory + "/concurrent.jsonl";
        auto config = defaults();
        if (round % 3 != 0) set_capture(config, path);
        config.sample_capacity = 32;
        config.max_events = round % 4 == 0 ? 200 : 0;
        config.synthetic.reply_delay_ns = random() % 3 * 5'000;
        auto* runtime = create(config);
        std::atomic<bool> go{false}, over{false};
        std::atomic<int> started{0}, dropped{0};  // dropped: captures that the host itself cancelled.
        std::vector<std::thread> hosts;
        const auto host = [&](auto body) {
            hosts.emplace_back([&go, body] {
                while (!go) std::this_thread::yield();
                body();
            });
        };
        for (int i = 0; i < 2; ++i)
            host([&] {
                const int rc = pb_rt_start(runtime);
                CHECK(rc == 0 || rc == EPERM || rc == ECANCELED);
                if (rc == 0) ++started;
            });
        for (int i = 0; i < 3; ++i) {
            const auto delay = std::chrono::microseconds(random() % 600);
            host([&, i, delay] {
                std::this_thread::sleep_for(delay);
                CHECK(pb_rt_request_stop(runtime, i == 2) == 0);
            });
        }
        for (int i = 0; i < 2; ++i)
            host([&] {
                std::uint32_t last = 0;
                std::uint64_t samples = 0;
                while (!over) {
                    const auto s = status_of(runtime);
                    CHECK(s.state >= last && s.samples >= samples);
                    last = s.state;
                    samples = s.samples;
                    pb_rt_metrics_data m;
                    CHECK(pb_rt_metrics(runtime, &m, sizeof m) == 0);
                    CHECK(m.requests == m.responses + m.timeouts + m.abandoned);
                    CHECK(!events_of(runtime).empty());
                }
            });
        for (int i = 0; i < 2; ++i)
            host([&, i] {  // Captures come and go; at most one writer exists at a time.
                const auto live = directory + "/concurrent-live-" + std::to_string(i) + ".jsonl";
                while (!over) {
                    const auto request = live_capture(live);
                    const int rc = pb_rt_capture_start(runtime, &request, sizeof request);
                    CHECK(rc == 0 || rc == EPERM || rc == EBUSY || rc == EEXIST);
                    CHECK(rc != EPERM || !exists(live));
                    if (rc != 0) continue;
                    const int stopped = pb_rt_capture_stop(runtime, i);
                    CHECK(stopped == 0 && pb_rt_capture_wait(runtime, kLong) == 0);
                    dropped += i;
                    ::unlink(live.c_str());
                }
                ::unlink(live.c_str());
            });
        std::atomic<std::uint64_t> received{0};
        for (int i = 0; i < 2; ++i)
            host([&, i] {
                std::array<pb_rt_sample, 8> rows;
                std::uint32_t count = 0;
                std::uint64_t next = 0;
                int rc = 0;
                while (rc != ENODATA) {
                    rc = pb_rt_read_batch(runtime, rows.data(), sizeof rows[0], rows.size(), i == 0 ? 1 : 8, 1'000'000, &count);
                    CHECK(rc == 0 || rc == ETIMEDOUT || rc == ENODATA || rc == EPERM);
                    received += count;
                    for (std::uint32_t n = 0; n < count; ++n) {
                        CHECK(rows[n].index >= next);
                        next = rows[n].index + 1;
                    }
                }
            });
        go = true;
        while (pb_rt_wait(runtime, 100'000) != 0) std::this_thread::yield();  // EPERM until started.
        over = true;
        for (auto& thread : hosts) thread.join();
        const auto s = status_of(runtime);
        CHECK(s.state == PB_RT_TERMINAL && s.outcome != PB_RT_FAILED && s.delivered == received);
        CHECK(started <= 1);
        // A session is complete although the host cancelled only its last capture.
        CHECK(s.outcome != PB_RT_COMPLETE || (s.capture_state == PB_RT_CAPTURE_CANCELLED && dropped > 0) || s.capture_written == s.capture_offered);
        CHECK(s.capture_pending == 0 && s.capture_offered == s.capture_admitted + s.capture_rejected);
        CHECK(s.capture_admitted == s.capture_written + s.capture_failed + s.capture_discarded);
        ++outcomes[s.outcome];
        // Terminal means that nothing changes any more.
        CHECK(pb_rt_request_stop(runtime, 1) == 0);
        const auto later = status_of(runtime);
        CHECK(std::memcmp(&s, &later, sizeof s) == 0);
        CHECK(pb_rt_destroy(runtime) == 0);
        ::unlink(path.c_str());
    }
    std::printf("   outcomes: %d complete, %d cancelled, %d incomplete\n", outcomes[PB_RT_COMPLETE],
                outcomes[PB_RT_CANCELLED], outcomes[PB_RT_INCOMPLETE]);
}

}  // namespace

// A clock that goes back is counted. It gives no duration, not even zero.
void clock_anomalies() {
    std::uint64_t anomalies = 0;
    pb_rt_stage stage{};
    pbrt::record_stage(stage, 200, 100, anomalies);
    CHECK(anomalies == 1 && stage.durations.count == 0 && stage.durations.max_ns == 0 && stage.min_ns == 0);
    pbrt::record_stage(stage, 100, 100, anomalies);  // Zero is a duration.
    pbrt::record_stage(stage, 100, 107, anomalies);
    CHECK(anomalies == 1 && stage.durations.count == 2 && stage.durations.max_ns == 7 && stage.min_ns == 0);
    pb_rt_histogram plain{};
    pbrt::record_between(plain, 200, 100, anomalies);
    CHECK(anomalies == 2 && plain.count == 0 && plain.max_ns == 0);
    pbrt::record_between(plain, 100, 107, anomalies);
    CHECK(anomalies == 2 && plain.count == 1 && plain.max_ns == 7);
}

int main(int argc, char** argv) {
    role = Role::kHost;
    CHECK(argc >= 2);
    directory = argv[1];
    std::thread([] {}).join();  // A sanitizer starts its own thread with the first one.
    const int rounds = argc > 2 ? std::atoi(argv[2]) : 200;
    balanced("clock anomalies", clock_anomalies);
    balanced("start failures", start_failures);
    balanced("allocation failures", allocation_failures);
    balanced("stop during start", stop_during_start);
    balanced("destroy while start returns", destroy_while_start_returns);
    balanced("stop wins after the capture started", stop_wins_after_capture_start);
    balanced("stop interrupts waits", stop_interrupts_waits);
    balanced("stop closes admission", stop_closes_admission);
    balanced("blocked disk", blocked_disk);
    balanced("capture failure is not fatal", capture_failure_is_not_fatal);
    balanced("link loss", link_loss);
    balanced("allocation budget", allocation_budget);
    balanced("live captures", live_captures);
    balanced("live capture failures", live_capture_failures);
    balanced("batch reads", batch_reads);
    balanced("queue wrap", queue_wrap);
    balanced("stop wakes readers before the disk", stop_wakes_readers_before_the_disk);
    balanced("small reader behind a large one", small_reader_behind_a_large_one);
    balanced("mixed readers", mixed_readers);
    balanced("repeated lifecycles", [rounds] { repeated_lifecycles(rounds); });
    balanced("concurrent hosts", [rounds] { concurrent_hosts(rounds); });
    std::puts("runtime check: all checks passed");
    return 0;
}
