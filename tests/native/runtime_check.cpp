// Fault injection, ownership and concurrency checks for the native runtime.
//
// Allocation is replaced through operator new, and eventfd, open, write and
// pthread_create through the linker's --wrap option. The runtime has no test hooks.
// Every check runs in both the plain and the sanitizer builds.
//
//   runtime_check DIRECTORY [ROUNDS]
#include <dirent.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <new>
#include <random>
#include <string>
#include <thread>
#include <vector>

#include "pb_capture.h"
#include "pb_runtime.h"

namespace {

[[noreturn]] void failed(const char* expression, int line) {
    std::fprintf(stderr, "check failed at line %d: %s\n", line, expression);
    std::_Exit(1);
}
#define CHECK(x) ((x) ? void() : failed(#x, __LINE__))

constexpr std::int64_t kLong = 20'000'000'000;  // Only a deadlock takes this long.

enum class Role { kUnknown, kHost, kAcquire, kOther };
thread_local Role role = Role::kUnknown;
std::atomic<long> live{0}, acquire_allocations{0};
std::atomic<long> fail_host{-1}, fail_acquire{-1};  // Countdown to one failed allocation.
std::atomic<int> eventfd_error{0}, create_error{0}, open_error{0};
std::atomic<int> create_skip{0};     // pthread_create calls that succeed before create_error applies.
std::atomic<bool> gate_closed{false};
std::atomic<int> gated{0};           // Threads waiting at the gate.
std::atomic<bool> hold_acquire{false};  // Holds the acquisition thread once the capture's writer exists.
std::atomic<int> held{0};

Role this_role() noexcept {
    if (role == Role::kUnknown) {
        char name[16] = {};
        pthread_getname_np(pthread_self(), name, sizeof name);
        role = std::strcmp(name, "pb-acquire") == 0 ? Role::kAcquire : Role::kOther;
    }
    return role;
}

bool countdown(std::atomic<long>& left) noexcept { return left.load() >= 0 && left.fetch_sub(1) == 0; }

void* allocate(std::size_t size) {
    const Role who = this_role();
    if (who == Role::kAcquire) ++acquire_allocations;
    if ((who == Role::kHost && countdown(fail_host)) || (who == Role::kAcquire && countdown(fail_acquire)))
        throw std::bad_alloc();
    void* memory = std::malloc(size == 0 ? 1 : size);
    if (memory == nullptr) throw std::bad_alloc();
    ++live;
    return memory;
}
void release(void* memory) noexcept {
    if (memory != nullptr) --live;
    std::free(memory);
}

}  // namespace

extern "C" {
// operator new and delete by their linker names. They are wrapped, not replaced: clang's
// ThreadSanitizer library defines the operators itself, and a second definition does not link.
void* __wrap__Znwm(std::size_t size) { return allocate(size); }
void* __wrap__ZnwmRKSt9nothrow_t(std::size_t size, const std::nothrow_t&) noexcept {
    try {
        return allocate(size);
    } catch (...) {
        return nullptr;
    }
}
void __wrap__ZdlPv(void* memory) noexcept { release(memory); }
void __wrap__ZdlPvm(void* memory, std::size_t) noexcept { release(memory); }

int __real_eventfd(unsigned, int);
int __real_open(const char*, int, ...);
ssize_t __real_write(int, const void*, size_t);
int __real_pthread_create(pthread_t*, const pthread_attr_t*, void* (*)(void*), void*);

int __wrap_eventfd(unsigned value, int flags) {
    if (const int error = eventfd_error.exchange(0); error != 0) {
        errno = error;
        return -1;
    }
    return __real_eventfd(value, flags);
}
int __wrap_open(const char* path, int flags, ...) {
    va_list arguments;
    va_start(arguments, flags);
    const auto mode = va_arg(arguments, unsigned);
    va_end(arguments);
    if (const int error = open_error.exchange(0); error != 0) {
        errno = error;
        return -1;
    }
    return __real_open(path, flags, mode);
}
ssize_t __wrap_write(int fd, const void* data, size_t size) {
    if (size != sizeof(std::uint64_t) && gate_closed) {  // Eight bytes: the stop token's own signal.
        ++gated;
        while (gate_closed) std::this_thread::sleep_for(std::chrono::microseconds(50));
        --gated;
    }
    return __real_write(fd, data, size);
}
int __wrap_pthread_create(pthread_t* thread, const pthread_attr_t* attributes, void* (*body)(void*), void* argument) {
    if (create_error != 0 && create_skip-- == 0) return create_error.exchange(0);
    const int result = __real_pthread_create(thread, attributes, body, argument);
    if (hold_acquire && this_role() == Role::kAcquire) {
        ++held;
        while (hold_acquire) std::this_thread::sleep_for(std::chrono::microseconds(50));
        --held;
    }
    return result;
}
}

namespace {

std::string directory;
int files_made = 0;

pb_rt_config defaults() {
    pb_rt_config config;
    CHECK(pb_rt_config_init(&config, sizeof config) == 0);
    return config;
}
std::string new_path() { return directory + "/check-" + std::to_string(files_made++) + ".jsonl"; }
void set_capture(pb_rt_config& config, const std::string& path) {
    config.capture.path = path.c_str();
    config.capture.path_length = static_cast<std::uint32_t>(path.size());
}
bool exists(const std::string& path) {
    struct stat found {};
    return ::lstat(path.c_str(), &found) == 0;
}
pb_runtime* create(const pb_rt_config& config) {
    pb_runtime* runtime = nullptr;
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == 0);
    return runtime;
}
pb_rt_status_data status_of(pb_runtime* runtime) {
    pb_rt_status_data s;
    CHECK(pb_rt_status(runtime, &s, sizeof s) == 0);
    CHECK(s.samples == s.queued + s.delivered + s.dropped + s.discarded);
    CHECK(s.capture_offered == s.capture_admitted + s.capture_rejected);
    CHECK(s.capture_admitted == s.capture_written + s.capture_failed + s.capture_discarded + s.capture_pending);
    CHECK((s.outcome == PB_RT_NONE) == (s.state != PB_RT_TERMINAL));
    CHECK(s.state != PB_RT_TERMINAL || (s.reason != PB_RT_REASON_NONE && s.capture_pending == 0));
    CHECK(s.state < PB_RT_FINALIZING || s.capture_pending == 0);
    return s;
}
std::vector<pb_rt_event> events_of(pb_runtime* runtime) {
    std::vector<pb_rt_event> events(PB_RT_EVENT_CAPACITY);
    std::uint32_t count = 0;
    CHECK(pb_rt_events(runtime, 0, events.data(), sizeof events[0], PB_RT_EVENT_CAPACITY, &count) == 0);
    events.resize(count);
    return events;
}
bool has_event(pb_runtime* runtime, std::uint32_t code) {
    const auto events = events_of(runtime);
    return std::any_of(events.begin(), events.end(), [code](const auto& e) { return e.code == code; });
}
void until(const std::function<bool()>& ready) {
    for (int i = 0; i < 200'000; ++i) {
        if (ready()) return;
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
    CHECK(!"the expected condition");
}
int entries(const char* path) {
    int count = 0;
    DIR* listing = ::opendir(path);
    CHECK(listing != nullptr);
    while (::readdir(listing) != nullptr) ++count;
    ::closedir(listing);
    return count;
}
int descriptors() { return entries("/proc/self/fd"); }
int threads() { return entries("/proc/self/task"); }

// Runs body and requires that it leaves no allocation, descriptor or thread behind.
void balanced(const char* name, const std::function<void()>& body) {
    const int fds = descriptors(), tasks = threads();
    const long memory = live;
    body();
    CHECK(live == memory);
    CHECK(descriptors() == fds);
    until([tasks] { return threads() <= tasks; });  // A joined thread leaves /proc a moment later.
    std::printf("ok %s\n", name);
    std::fflush(stdout);
}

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

// The disk blocks. No control call may wait for it, a cancel must still reach the
// capture while stopping, and the records it removes must be counted.
void blocked_disk() {
    for (const bool cancel : {false, true}) {
        const auto path = new_path();
        auto config = defaults();
        set_capture(config, path);
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        config.workload.interval_ns = 20'000;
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
        std::atomic<int> started{0};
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
        std::atomic<std::uint64_t> received{0};
        for (int i = 0; i < 2; ++i)
            host([&] {
                std::array<pb_rt_sample, 8> rows;
                std::uint32_t count = 0;
                std::uint64_t next = 0;
                int rc = 0;
                while (rc != ENODATA) {
                    rc = pb_rt_read(runtime, rows.data(), sizeof rows[0], rows.size(), 1'000'000, &count);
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
        CHECK(s.outcome != PB_RT_COMPLETE || s.capture_written == s.capture_offered);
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

int main(int argc, char** argv) {
    role = Role::kHost;
    CHECK(argc >= 2);
    directory = argv[1];
    std::thread([] {}).join();  // A sanitizer starts its own thread with the first one.
    const int rounds = argc > 2 ? std::atoi(argv[2]) : 200;
    balanced("start failures", start_failures);
    balanced("allocation failures", allocation_failures);
    balanced("stop during start", stop_during_start);
    balanced("stop wins after the capture started", stop_wins_after_capture_start);
    balanced("stop interrupts waits", stop_interrupts_waits);
    balanced("stop closes admission", stop_closes_admission);
    balanced("blocked disk", blocked_disk);
    balanced("capture failure is not fatal", capture_failure_is_not_fatal);
    balanced("link loss", link_loss);
    balanced("allocation budget", allocation_budget);
    balanced("repeated lifecycles", [rounds] { repeated_lifecycles(rounds); });
    balanced("concurrent hosts", [rounds] { concurrent_hosts(rounds); });
    std::puts("runtime check: all checks passed");
    return 0;
}
