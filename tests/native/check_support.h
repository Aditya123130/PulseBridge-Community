// Shared by the native checks: replaced system calls and allocation, and helpers around the C ABI.
//
// Allocation is replaced through operator new, and eventfd, open, write and
// pthread_create through the linker's --wrap option. The runtime has no test hooks.
// Each check is one source file, so this file defines the replacements itself.
#pragma once
#include <dirent.h>
#include <execinfo.h>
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

namespace check {

[[noreturn]] inline void failed(const char* expression, int line) {
    std::fprintf(stderr, "check failed at line %d: %s\n", line, expression);
    std::_Exit(1);
}
#define CHECK(x) ((x) ? void() : failed(#x, __LINE__))

constexpr std::int64_t kLong = 20'000'000'000;  // Only a deadlock takes this long.

enum class Role { kUnknown, kHost, kAcquire, kOther };
inline thread_local Role role = Role::kUnknown;
inline std::atomic<long> live{0}, acquire_allocations{0};
inline std::atomic<long> fail_host{-1}, fail_acquire{-1};  // Countdown to one failed allocation.
inline std::atomic<int> eventfd_error{0}, create_error{0}, open_error{0};
inline std::atomic<int> create_skip{0};     // pthread_create calls that succeed before create_error applies.
inline std::atomic<bool> gate_closed{false};
inline std::atomic<int> gated{0};           // Threads waiting at the gate.
inline std::atomic<bool> hold_acquire{false};  // Holds the acquisition thread once the capture's writer exists.
inline std::atomic<bool> hold_other{false};    // The same for a capture that another host thread starts.
inline std::atomic<int> held{0};

inline Role this_role() noexcept {
    if (role == Role::kUnknown) {
        char name[16] = {};
        pthread_getname_np(pthread_self(), name, sizeof name);
        role = std::strcmp(name, "pb-acquire") == 0 ? Role::kAcquire : Role::kOther;
    }
    return role;
}

// Accounting of every allocation by the kind of thread and the phase of the session, for
// allocation_check. Only counting: no allocation is changed or delayed.
enum Kind { kHostThread, kAcquireThread, kWriterThread, kDeviceThread, kOtherThread, kKinds };
enum Phase { kCreatePhase, kStartPhase, kSteadyPhase, kStopPhase, kDestroyPhase, kPhases };
inline std::atomic<int> phase{kCreatePhase};
inline std::atomic<long> counted[kKinds][kPhases], counted_bytes[kKinds][kPhases];
struct Site {
    int kind, phase;
    std::size_t size;
    int depth;
    void* frames[16];
};
inline std::array<Site, 128> sites;
inline std::atomic<int> site_count{0};
inline std::atomic<bool> tracing{false};  // Records the call stack of steady allocations of the runtime's threads.
inline thread_local int thread_kind_cache = -1;

inline int thread_kind() noexcept {
    if (role == Role::kHost) return kHostThread;
    if (thread_kind_cache >= 0) return thread_kind_cache;
    char name[16] = {};
    pthread_getname_np(pthread_self(), name, sizeof name);
    const int found = std::strcmp(name, "pb-acquire") == 0      ? kAcquireThread
                      : std::strcmp(name, "pb-capture") == 0    ? kWriterThread
                      : std::strcmp(name, "pb-pty-device") == 0 ? kDeviceThread
                                                                 : kOtherThread;
    if (found != kOtherThread) thread_kind_cache = found;  // A thread is named after it starts.
    return found;
}

inline void account(std::size_t size) noexcept {
    const int k = thread_kind(), p = phase.load(std::memory_order_relaxed);
    counted[k][p].fetch_add(1, std::memory_order_relaxed);
    counted_bytes[k][p].fetch_add(static_cast<long>(size), std::memory_order_relaxed);
    if (tracing.load(std::memory_order_relaxed) && p == kSteadyPhase && (k == kAcquireThread || k == kWriterThread)) {
        const int i = site_count.fetch_add(1);
        if (i < static_cast<int>(sites.size())) {
            Site& s = sites[static_cast<std::size_t>(i)];
            s.kind = k;
            s.phase = p;
            s.size = size;
            s.depth = ::backtrace(s.frames, 16);  // Loaded before tracing starts, so it does not allocate.
        }
    }
}

inline void reset_accounting() noexcept {
    for (auto& row : counted) for (auto& c : row) c = 0;
    for (auto& row : counted_bytes) for (auto& c : row) c = 0;
    site_count = 0;
}

inline bool countdown(std::atomic<long>& left) noexcept { return left.load() >= 0 && left.fetch_sub(1) == 0; }

inline void* allocate(std::size_t size) {
    const Role who = this_role();
    account(size);
    if (who == Role::kAcquire) ++acquire_allocations;
    if ((who == Role::kHost && countdown(fail_host)) || (who == Role::kAcquire && countdown(fail_acquire)))
        throw std::bad_alloc();
    void* memory = std::malloc(size == 0 ? 1 : size);
    if (memory == nullptr) throw std::bad_alloc();
    ++live;
    return memory;
}
inline void release(void* memory) noexcept {
    if (memory != nullptr) --live;
    std::free(memory);
}

}  // namespace check

extern "C" {
using namespace check;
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
    unsigned mode = 0;
    if ((flags & O_CREAT) != 0) {
        va_list arguments;
        va_start(arguments, flags);
        mode = va_arg(arguments, unsigned);
        va_end(arguments);
    }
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
    auto& hold = this_role() == Role::kAcquire ? hold_acquire : hold_other;
    if (hold && this_role() != Role::kHost) {
        ++held;
        while (hold) std::this_thread::sleep_for(std::chrono::microseconds(50));
        --held;
    }
    return result;
}
}

namespace check {

inline std::string directory;
inline int files_made = 0;

inline pb_rt_config defaults() {
    pb_rt_config config;
    CHECK(pb_rt_config_init(&config, sizeof config) == 0);
    return config;
}
inline std::string new_path() { return directory + "/check-" + std::to_string(files_made++) + ".jsonl"; }
inline void set_capture(pb_rt_config& config, const std::string& path) {
    config.capture.path = path.c_str();
    config.capture.path_length = static_cast<std::uint32_t>(path.size());
}
inline bool exists(const std::string& path) {
    struct stat found {};
    return ::lstat(path.c_str(), &found) == 0;
}
inline pb_runtime* create(const pb_rt_config& config) {
    pb_runtime* runtime = nullptr;
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == 0);
    return runtime;
}
inline pb_rt_status_data status_of(pb_runtime* runtime) {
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
inline std::vector<pb_rt_event> events_of(pb_runtime* runtime) {
    std::vector<pb_rt_event> events(PB_RT_EVENT_CAPACITY);
    std::uint32_t count = 0;
    CHECK(pb_rt_events(runtime, 0, events.data(), sizeof events[0], PB_RT_EVENT_CAPACITY, &count) == 0);
    events.resize(count);
    return events;
}
inline bool has_event(pb_runtime* runtime, std::uint32_t code) {
    const auto events = events_of(runtime);
    return std::any_of(events.begin(), events.end(), [code](const auto& e) { return e.code == code; });
}
inline void until(const std::function<bool()>& ready) {
    for (int i = 0; i < 200'000; ++i) {
        if (ready()) return;
        std::this_thread::sleep_for(std::chrono::microseconds(100));
    }
    CHECK(!"the expected condition");
}
inline int entries(const char* path) {
    int count = 0;
    DIR* listing = ::opendir(path);
    CHECK(listing != nullptr);
    while (::readdir(listing) != nullptr) ++count;
    ::closedir(listing);
    return count;
}
inline int descriptors() { return entries("/proc/self/fd"); }
inline int threads() { return entries("/proc/self/task"); }

// Runs body and requires that it leaves no allocation, descriptor or thread behind.
inline void balanced(const char* name, const std::function<void()>& body) {
    const int fds = descriptors(), tasks = threads();
    const long memory = live;
    body();
    CHECK(live == memory);
    CHECK(descriptors() == fds);
    until([tasks] { return threads() <= tasks; });  // A joined thread leaves /proc a moment later.
    std::printf("ok %s\n", name);
    std::fflush(stdout);
}

}  // namespace check
