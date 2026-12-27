// Fault injection and concurrency checks for the native capture engine.
//
// Allocation is replaced through operator new and mmap; write, fsync, close and
// pthread_create, pthread_join and pthread_mutex_lock through the linker's --wrap option. The engine itself has no
// test hooks. The engine source is included so one rare counter can be preset.
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <iterator>
#include <limits>
#include <memory>
#include <mutex>
#include <new>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

#include <malloc.h>

#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsubobject-linkage"  // From including a .cpp file.
#define private public
#include "capture_engine.cpp"
#undef private
#pragma GCC diagnostic pop

namespace {

const std::thread::id main_thread = std::this_thread::get_id();
std::atomic<long> live{0}, writer_allocations{0}, main_allocations{0};
long fail_allocation = -1;  // Main thread only: countdown to one failure.

std::atomic<int> write_mode{0}, sync_error{0}, close_error{0}, create_error{0}, join_error{0};
std::atomic<int> delay_start_ms{0};  // The next thread created runs only after this long.
std::atomic<bool> writer_lock_fails{false};  // The writer thread's next mutex lock fails once.
std::atomic<long> write_budget{0};
std::atomic<int> gate{0};  // Writes allowed through in kGated mode.
std::atomic<bool> blocked{false};
enum { kPass, kTiny, kInterrupted, kFull, kZero, kGated, kOneError };

[[noreturn]] void failed(const char* expression, int line) {
    std::fprintf(stderr, "check failed at line %d: %s\n", line, expression);
    std::_Exit(1);
}
#define CHECK(x) ((x) ? void() : failed(#x, __LINE__))

void* allocate(std::size_t size) {
    if (std::this_thread::get_id() == main_thread) {
        ++main_allocations;
        if (fail_allocation >= 0 && fail_allocation-- == 0) throw std::bad_alloc();
    } else {
        ++writer_allocations;
    }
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

void* operator new(std::size_t size) { return allocate(size); }
void operator delete(void* memory) noexcept { release(memory); }
void operator delete(void* memory, std::size_t) noexcept { release(memory); }

extern "C" {
void* __real_mmap(void*, size_t, int, int, int, off_t);
int __real_munmap(void*, size_t);

// The queue buffers are mapped (A4-F6): counted and failed like any other allocation.
void* __wrap_mmap(void* address, size_t size, int protection, int flags, int fd, off_t offset) {
    if (std::this_thread::get_id() == main_thread) {
        ++main_allocations;
        if (fail_allocation >= 0 && fail_allocation-- == 0) {
            errno = ENOMEM;
            return MAP_FAILED;
        }
    } else {
        ++writer_allocations;
    }
    void* memory = __real_mmap(address, size, protection, flags, fd, offset);
    if (memory != MAP_FAILED) ++live;
    return memory;
}

int __wrap_munmap(void* memory, size_t size) {
    --live;
    return __real_munmap(memory, size);
}

ssize_t __real_write(int, const void*, size_t);
int __real_fsync(int);
int __real_close(int);
int __real_pthread_create(pthread_t*, const pthread_attr_t*, void* (*)(void*), void*);
int __real_pthread_join(pthread_t, void**);
int __real_pthread_mutex_lock(pthread_mutex_t*);

ssize_t __wrap_write(int fd, const void* data, size_t size) {
    static std::atomic<unsigned> calls{0};
    switch (write_mode.load()) {
        case kTiny: return __real_write(fd, data, std::min<size_t>(size, 1 + calls++ % 7));
        case kInterrupted:
            if (calls++ % 2 == 0) {
                errno = EINTR;
                return -1;
            }
            break;
        case kFull: {
            const long left = write_budget.load();
            if (left <= 0) {
                errno = ENOSPC;
                return -1;
            }
            size = std::min(size, static_cast<size_t>(left));
            write_budget -= static_cast<long>(size);
            break;
        }
        case kZero: return 0;
        case kOneError:  // Part of one write succeeds, the next fails, then all is well.
            if (write_budget-- == 1) {
                errno = ENOSPC;
                return -1;
            }
            size = std::min<size_t>(size, 100);
            break;
        case kGated:
            while (gate.load() <= 0) {
                blocked = true;
                std::this_thread::yield();
            }
            blocked = false;
            --gate;
            break;
        default: break;
    }
    return __real_write(fd, data, size);
}

int __wrap_fsync(int fd) {
    if (const int code = sync_error.exchange(0); code != 0) {
        errno = code;
        return -1;
    }
    return __real_fsync(fd);
}

int __wrap_close(int fd) {
    const int result = __real_close(fd);
    if (const int code = close_error.exchange(0); code != 0) {
        errno = code;
        return -1;
    }
    return result;
}

// A thread whose start is held back: it exists, but has run nothing yet.
struct Delayed {
    void* (*run)(void*);
    void* data;
    int ms;
};

void* delayed(void* p) {
    const Delayed d = *static_cast<Delayed*>(p);
    std::free(p);
    std::this_thread::sleep_for(std::chrono::milliseconds(d.ms));
    return d.run(d.data);
}

int __wrap_pthread_create(pthread_t* thread, const pthread_attr_t* attributes, void* (*run)(void*), void* data) {
    if (const int code = create_error.exchange(0); code != 0) return code;
    if (const int ms = delay_start_ms.exchange(0); ms != 0) {
        auto* d = static_cast<Delayed*>(std::malloc(sizeof(Delayed)));
        if (d == nullptr) return EAGAIN;
        *d = Delayed{run, data, ms};
        const int code = __real_pthread_create(thread, attributes, delayed, d);
        if (code != 0) std::free(d);
        return code;
    }
    return __real_pthread_create(thread, attributes, run, data);
}

int __wrap_pthread_mutex_lock(pthread_mutex_t* mutex) {
    if (writer_lock_fails.load()) {
        char name[16] = {};
        if (pthread_getname_np(pthread_self(), name, sizeof name) == 0 && std::strcmp(name, "pb-capture") == 0 &&
            writer_lock_fails.exchange(false))
            return EINVAL;  // std::mutex::lock then throws std::system_error.
    }
    return __real_pthread_mutex_lock(mutex);
}

int __wrap_pthread_join(pthread_t thread, void** result) {
    if (const int code = join_error.load(); code != 0) return code;
    return __real_pthread_join(thread, result);
}
}

namespace {

constexpr char kId[] = "12345678-1234-5678-1234-567812345678";
std::filesystem::path directory;
std::string header;  // Supplied by the Python driver, so finished files verify.

int open_file(const std::string& name) {
    const int fd = ::open((directory / name).c_str(), O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    CHECK(fd >= 0);
    return fd;
}

pb_config config(int fd) {
    pb_config c{};
    c.max_pending_records = 1024;
    c.max_pending_bytes = 8u << 20;
    c.max_record_bytes = 65536;
    c.max_file_bytes = 256u << 20;
    c.max_duration_ns = 3'600'000'000'000;
    c.flush_records = 64;
    c.flush_interval_ns = 50'000'000;
    c.generation = 3;
    c.capture_id = c.session_id = kId;
    c.header_body = header.data();
    c.header_length = header.size();
    c.fd = fd;
    return c;
}

pb_sample sample(std::uint64_t index) {
    pb_sample s{};
    s.index = index;
    s.request_started_ns = s.received_ns = s.classified_ns = index;
    s.boot_id = s.symbol = s.source = "text";
    s.boot_id_length = s.symbol_length = s.source_length = 4;
    return s;
}

pb_status status(pb_engine* engine) {
    pb_status s{};
    pb_engine_status(engine, &s);
    CHECK(s.offered == s.admitted + s.rejected);
    CHECK(s.admitted == s.written + s.failed + s.discarded + s.pending);
    return s;
}

// Set while records carry an admission time in the future, so that every stage is a clock error.
bool future_clock = false;

// Every use checks the invariants of pb_progress, in every fault and race below.
// True once ready() holds; false after 20 s, so that a lost wake fails here and does not hang.
template <class F>
bool soon(F ready) {
    const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    while (!ready()) {
        if (std::chrono::steady_clock::now() > limit) return false;
        std::this_thread::yield();
    }
    return true;
}

pb_progress progress(pb_engine* engine) {
    pb_progress p{};
    CHECK(pb_engine_progress(engine, &p, sizeof p) == 0 && p.version == PB_PROGRESS_VERSION);
    CHECK(p.offered == p.admitted + p.rejected);
    CHECK(p.admitted == p.written + p.failed + p.discarded + p.pending);
    CHECK(p.durable <= p.flushed && p.flushed <= p.written);
    CHECK(p.pending <= p.high_water_records && p.pending_bytes <= p.high_water_bytes);
    CHECK(((p.flags & PB_PROGRESS_OLDEST) != 0) == (p.pending != 0));
    CHECK(p.oldest_pending_ns <= p.snapshot_ns && p.pressure_ns <= p.snapshot_ns);
    CHECK(p.pressure_episodes != 0 || (p.pressure_ns == 0 && (p.flags & PB_PROGRESS_PRESSURE) == 0));
    CHECK(((p.flags & PB_PROGRESS_DURABLE) != 0) == (p.durable_ns != 0));
    return p;
}

pb_engine* start(const pb_config& c) {
    pb_engine* engine = nullptr;
    CHECK(pb_engine_start(&c, &engine) == 0 && engine != nullptr);
    return engine;
}

pb_status finish(pb_engine* engine, bool cancel = false) {
    pb_engine_request_stop(engine, cancel);
    CHECK(pb_engine_join(engine, 30'000'000'000, 1) == 1);
    const auto s = status(engine);
    CHECK(s.pending == 0 && s.pending_bytes == 0 && !s.writer_alive);
    const auto p = progress(engine);
    CHECK((p.flags & (PB_PROGRESS_WRITER_ALIVE | PB_PROGRESS_PRESSURE | PB_PROGRESS_OLDEST)) == 0);
    CHECK(p.written == s.written && p.rejected == s.rejected && p.discarded == s.discarded && p.failed == s.failed);
    CHECK(((p.flags & PB_PROGRESS_DURABLE) != 0) == (s.synced != 0));
    CHECK(future_clock ? p.written <= 1 || p.clock_anomalies != 0 : p.clock_anomalies == 0);
    if (s.complete) CHECK(p.flushed == p.written && (!s.synced || p.durable == p.written));
    const auto late = sample(0);  // Refused and counted, outside the offered population.
    CHECK(pb_engine_offer(engine, 3, &late) == 0 && pb_engine_offer(engine, 4, &late) == 0);
    const auto refused = progress(engine);
    CHECK(refused.refused_closed == p.refused_closed + 1 && refused.refused_generation == p.refused_generation + 1);
    CHECK(refused.offered == p.offered);
    pb_engine_request_stop(engine, 1);  // Too late: a finished result never changes.
    const auto after = status(engine);
    CHECK(after.cancelled == s.cancelled && after.complete == s.complete && after.closed == s.closed);
    CHECK(pb_engine_destroy(engine) == 0);
    return s;
}

void offer_paced(pb_engine* engine, std::uint64_t count) {
    for (std::uint64_t i = 0; i < count; ++i) {
        const auto s = sample(i);
        if (pb_engine_offer(engine, 3, &s) == 0) return;
        while (status(engine).pending > 500) std::this_thread::yield();
    }
}

void invalid_configuration() {
    const int fd = open_file("partial-config");
    const std::vector<std::function<void(pb_config&)>> breaks = {
        [](auto& c) { c.max_pending_records = 0; },     [](auto& c) { c.max_pending_records = 65537; },
        [](auto& c) { c.max_pending_bytes = 0; },       [](auto& c) { c.max_pending_bytes = (1u << 28) + 1; },
        [](auto& c) { c.max_record_bytes = 255; },      [](auto& c) { c.max_record_bytes = 65537; },
        [](auto& c) { c.max_file_bytes = 32768 + 65535; }, [](auto& c) { c.max_file_bytes = ~0ull; },
        [](auto& c) { c.max_duration_ns = 0; },         [](auto& c) { c.max_duration_ns = ~0ull; },
        [](auto& c) { c.flush_records = 0; },           [](auto& c) { c.flush_interval_ns = 0; },
        [](auto& c) { c.flush_interval_ns = ~0ull; },   [](auto& c) { c.generation = 0; },
        [](auto& c) { c.capture_id = nullptr; },        [](auto& c) { c.session_id = "short"; },
        [](auto& c) { c.capture_id = "12345678-1234-5678-1234-56781234567\""; },
        [](auto& c) { c.header_body = nullptr; },       [](auto& c) { c.header_length = 0; },
        [](auto& c) { c.header_length = 1u << 20; },    [](auto& c) { c.fd = -1; }};
    for (const auto& change : breaks) {
        auto c = config(fd);
        change(c);
        auto* engine = reinterpret_cast<pb_engine*>(1);
        CHECK(pb_engine_start(&c, &engine) == EINVAL && engine == nullptr);
    }
    pb_engine* engine = nullptr;
    const auto c = config(fd);
    CHECK(pb_engine_start(&c, nullptr) == EINVAL);
    CHECK(pb_engine_start(nullptr, &engine) == EINVAL);
    auto unopened = config(1'000'000);
    CHECK(pb_engine_start(&unopened, &engine) == EBADF);
    CHECK(::fcntl(fd, F_GETFD) >= 0);  // Still the caller's.
    ::close(fd);
    pb_engine_request_stop(nullptr, 1);  // Null engines are harmless.
    pb_engine_status(nullptr, nullptr);
    CHECK(pb_engine_offer(nullptr, 1, nullptr) == 0 && pb_engine_join(nullptr, 0, 0) == 1);
    CHECK(pb_engine_destroy(nullptr) == 0);
    CHECK(pb_abi_version() == PB_ABI_VERSION);
    CHECK(pb_abi_matches(sizeof(pb_config), sizeof(pb_sample), sizeof(pb_status)) == 1);
    CHECK(pb_abi_matches(sizeof(pb_config) + 8, sizeof(pb_sample), sizeof(pb_status)) == 0);
}

void start_failures() {
    int failures = 0;
    for (long n = 0;; ++n) {
        const int fd = open_file("partial-start-" + std::to_string(n));
        const auto c = config(fd);
        const long before = live;
        pb_engine* engine = nullptr;
        fail_allocation = n;
        const int code = pb_engine_start(&c, &engine);
        const bool injected = fail_allocation < 0;
        fail_allocation = -1;
        if (!injected) {
            CHECK(code == 0);
            finish(engine);
            break;
        }
        CHECK(code == ENOMEM && engine == nullptr && live == before);
        CHECK(::fcntl(fd, F_GETFD) >= 0 && ::close(fd) == 0);
        ++failures;
    }
    CHECK(failures >= 6);
    const int fd = open_file("partial-thread");
    const auto c = config(fd);
    const long before = live;
    pb_engine* engine = nullptr;
    create_error = EAGAIN;
    CHECK(pb_engine_start(&c, &engine) == EAGAIN && engine == nullptr && live == before);
    CHECK(::fcntl(fd, F_GETFD) >= 0 && ::close(fd) == 0);
}

// N-01: std::thread::join throws when pthread_join fails. The C ABI must not let
// that escape: the join reports "not finished", destroy keeps the engine, the
// result is untouched, and a later join succeeds.
void failed_thread_join() {
    auto* engine = start(config(open_file("complete-join")));
    const auto s = sample(1);
    CHECK(pb_engine_offer(engine, 3, &s) == 1);
    pb_engine_request_stop(engine, 0);
    pb_status before{};
    do {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        before = status(engine);
    } while (before.writer_alive);
    join_error = EINVAL;
    CHECK(pb_engine_join(engine, 30'000'000'000, 1) == 0);
    CHECK(pb_engine_destroy(engine) == EBUSY);
    const auto during = status(engine);
    CHECK(during.complete && during.shutdown_error == PB_OK && during.written == before.written);
    join_error = 0;
    const auto after = finish(engine);
    CHECK(after.complete && after.shutdown_error == PB_OK && after.primary_error == PB_OK && after.written == before.written);
}

// N-01: an exception inside the writer's loop must end the capture visibly as
// failed, never escape the thread (which would terminate the process).
void writer_exception() {
    writer_lock_fails = true;
    auto* engine = start(config(open_file("partial-writer-exception")));
    const auto s = finish(engine);
    CHECK(!writer_lock_fails);  // The fault was actually reached.
    CHECK(!s.complete && s.primary_error == PB_WRITE_FAILED);
}

// A3 (A1-04): offers never allocate. Start reserves both queue buffers, so with every
// allocation of the offering thread failing, the queue still fills to its record limit
// while the writer is held, and the limit, not memory, refuses the next record.
void offers_never_allocate() {
    gate = 0;
    blocked = false;
    write_mode = kGated;
    const auto c = config(open_file("partial-offer"));
    auto* engine = start(c);
    while (!blocked.load()) std::this_thread::yield();  // Held in its first write: it takes no record of ours.
    std::uint64_t accepted = 0, offered = 0;
    fail_allocation = 0;  // The first allocation by this thread would throw.
    for (; offered < 3 * c.max_pending_records; ++offered) {
        const auto s = sample(offered);
        if (pb_engine_offer(engine, 3, &s) == 0) break;
        ++accepted;
    }
    CHECK(fail_allocation == 0);  // Never reached.
    fail_allocation = -1;
    write_mode = kPass;
    gate = 1'000'000;
    const auto after = finish(engine);
    CHECK(offered < 3 * c.max_pending_records);  // One was refused.
    CHECK(after.primary_error == PB_QUEUE_LIMIT && after.rejected == 1 && after.admitted == accepted + 1);
    CHECK(accepted >= c.max_pending_records - 1);  // A full queue; the lifecycle record may hold one place.
    CHECK(!after.complete);
}

// A3: a record longer than the room left in the queue buffer is counted, not stored, and
// refused by its length. Nothing grows: the escaped text (6 bytes for each control
// character) is far longer than the buffer reserved for these limits.
void oversized_record_never_allocates() {
    auto c = config(open_file("partial-oversized"));
    c.max_pending_bytes = 4096;
    c.max_record_bytes = 1024;  // Room: 4096 + 1024 bytes.
    auto* engine = start(c);
    const std::string controls(4096, '\x01');
    auto s = sample(1);
    s.symbol = controls.data();
    s.symbol_length = static_cast<std::uint32_t>(controls.size());
    fail_allocation = 0;
    CHECK(pb_engine_offer(engine, 3, &s) == 0);
    CHECK(fail_allocation == 0);
    fail_allocation = -1;
    const auto after = finish(engine);
    CHECK(after.primary_error == PB_RECORD_LIMIT && after.rejected == 1 && after.admitted == 1);
    CHECK(!after.complete);
}

// A3: the queue fills to its byte limit with the writer held. The buffer has room for every
// byte admission allows plus the record being encoded, so the next record is refused by the
// byte limit and never by its length. The writer is held before the first offer, so every
// record offered stays in the incoming buffer and the last one is encoded at its very end.
void queue_fills_to_its_byte_limit() {
    gate = 0;
    blocked = false;
    write_mode = kGated;
    auto c = config(open_file("partial-bytes"));
    c.max_pending_bytes = 16384;
    c.max_record_bytes = 4096;
    auto* engine = start(c);
    while (!blocked.load()) std::this_thread::yield();
    const std::string text(3000, 'y');  // About 3.4 KB a record: four fit, the fifth does not.
    std::uint64_t accepted = 0;
    for (std::uint64_t i = 0; i < 10; ++i) {
        auto s = sample(i);
        s.symbol = text.data();
        s.symbol_length = static_cast<std::uint32_t>(text.size());
        if (pb_engine_offer(engine, 3, &s) == 0) break;
        ++accepted;
    }
    write_mode = kPass;
    gate = 1'000'000;
    const auto after = finish(engine);
    CHECK(after.primary_error == PB_BYTE_LIMIT && after.rejected == 1);
    CHECK(accepted >= 3 && after.admitted == accepted + 1);
}

// A5: a blocked writer under load. Pressure begins at half the queue, grows with the clock,
// ends at a quarter, and the record that is refused is counted once.
void progress_under_pressure() {
    gate = 0;
    blocked = false;
    write_mode = kGated;
    auto c = config(open_file("partial-pressure"));
    c.max_pending_records = 64;
    c.flush_records = 1;
    auto* engine = start(c);
    while (!blocked.load()) std::this_thread::yield();  // On the first flush: nothing left the buffer.
    std::uint64_t index = 0;
    const auto offer = [&] {
        const auto s = sample(++index);
        return pb_engine_offer(engine, 3, &s);
    };
    auto p = progress(engine);
    CHECK(p.flushed == 0 && p.pressure_episodes == 0);
    while (progress(engine).pending < 31) CHECK(offer() == 1);
    CHECK(progress(engine).pressure_episodes == 0);
    CHECK(offer() == 1);
    p = progress(engine);
    CHECK(p.pending == 32 && p.pressure_episodes == 1 && (p.flags & PB_PROGRESS_PRESSURE) != 0);
    std::this_thread::sleep_for(std::chrono::milliseconds(2));
    const auto later = progress(engine);
    CHECK(later.pressure_ns >= p.pressure_ns + 1'000'000 && later.oldest_pending_ns >= p.oldest_pending_ns + 1'000'000);
    // Between a quarter and half: the same episode, however often the queue crosses half again.
    const auto step = [&] {
        const auto before = progress(engine).flushed;
        ++gate;
        CHECK(soon([&] { return progress(engine).flushed != before; }));
    };
    for (int round = 0; round < 3; ++round) {
        while (progress(engine).pending > 28) step();
        while (progress(engine).pending < 33) CHECK(offer() == 1);
    }
    CHECK(progress(engine).pressure_episodes == 1);
    // The writer holds records of its batch: the oldest is one of them, not the one just queued.
    const auto only_held = [&] {
        const std::lock_guard lock(engine->mutex_);
        return engine->held_ >= 2 && engine->held_ == engine->pending_;
    };
    while (!only_held()) step();
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    CHECK(offer() == 1 && progress(engine).oldest_pending_ns >= 20'000'000);
    write_mode = kPass;
    gate = 1'000'000;
    CHECK(soon([&] { return progress(engine).pending == 0; }));
    p = progress(engine);
    CHECK((p.flags & PB_PROGRESS_PRESSURE) == 0 && p.pressure_episodes == 1 && p.pressure_ns > 0);
    const auto settled = p.pressure_ns;
    CHECK(progress(engine).pressure_ns == settled);  // The clock of an ended episode has stopped.
    const auto s = finish(engine);
    CHECK(s.complete && s.written == index + 1);
}

// A5: a stage that would end before it began is counted and gives no duration, and the
// minimum belongs to the durations that were recorded.
void clock_anomalies() {
    auto* engine = start(config(open_file("complete-anomalies")));
    {
        const std::lock_guard lock(engine->mutex_);
        pb_stage_histogram h{};
        std::uint64_t least = 0;
        engine->observe_stage(h, least, 100, 99);
        CHECK(h.count == 0 && h.sum_ns == 0 && least == 0 && engine->progress_.clock_anomalies == 1);
        engine->observe_stage(h, least, 100, 150);
        engine->observe_stage(h, least, 100, 107);
        engine->observe_stage(h, least, 0, 90);
        CHECK(h.count == 3 && least == 7 && h.max_ns == 90 && h.sum_ns == 147);
        engine->observe_stage(h, least, 5, 5);  // Zero is a real duration here.
        CHECK(h.count == 4 && least == 0 && h.buckets[0] == 1);
    }
    CHECK(progress(engine).clock_anomalies == 1);
    {
        const std::lock_guard lock(engine->mutex_);
        engine->progress_.clock_anomalies = 0;  // finish expects none.
    }
    CHECK(finish(engine).complete);
}

void progress_arguments() {
    auto* engine = start(config(open_file("complete-arguments")));
    pb_progress p{};
    CHECK(pb_engine_progress(nullptr, &p, sizeof p) == EINVAL);
    CHECK(pb_engine_progress(engine, nullptr, sizeof p) == EINVAL);
    CHECK(pb_engine_progress(engine, &p, sizeof p - 8) == EINVAL && p.version == 0);
    const auto s = sample(1);
    CHECK(pb_engine_offer(engine, 2, &s) == 0 && progress(engine).refused_generation == 1);
    CHECK(finish(engine).written == 1);
}

long resident_kb() {
    std::ifstream status("/proc/self/status");
    for (std::string line; std::getline(status, line);)
        if (line.rfind("VmRSS:", 0) == 0) return std::stol(line.substr(6));
    return -1;
}

// A3: the largest configuration reserves two queue buffers of 256 MiB plus a record each.
// They are address space: pages become resident only when records reach them. ASan writes
// shadow memory for every allocation, so the resident check is left to the other builds.
void largest_configuration_stays_virtual() {
    auto c = config(open_file("complete-largest"));
    c.max_pending_records = 65536;
    c.max_pending_bytes = std::uint64_t{1} << 28;
    c.max_record_bytes = 65536;
    const long before = resident_kb();
    auto* engine = start(c);
    CHECK(engine != nullptr);
    const long after = resident_kb();
#if !defined(__SANITIZE_ADDRESS__)
    CHECK(before > 0 && after - before < 16 * 1024);
#endif
    for (std::uint64_t i = 0; i < 2000; ++i) {
        const auto s = sample(i);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
    }
    const auto s = finish(engine);
    CHECK(s.complete && s.admitted == 2001);
}

// A4-F6: starting and destroying engines leaves the host's allocator as it was. Freeing one
// large malloc block raises glibc's mmap threshold for the whole process, after which the
// host's own 4 MiB block comes from the main heap instead of a mapping of its own.
// The sanitizers replace malloc, so they have no such state to check.
void host_allocator_is_unchanged() {
#if defined(__GLIBC__) && !defined(__SANITIZE_ADDRESS__) && !defined(__SANITIZE_THREAD__)
    const auto before = mallinfo2();
    for (int i = 0; i < 20; ++i) {
        auto* engine = start(config(open_file("complete-host-" + std::to_string(i))));
        offer_paced(engine, 50);
        CHECK(finish(engine).complete);
    }
    void* volatile probe = std::malloc(4u << 20);  // The host's own large block.
    CHECK(probe != nullptr);
    const auto after = mallinfo2();
    std::free(probe);
    CHECK(after.hblks == before.hblks + 1);          // Still a mapping of its own.
    CHECK(after.arena <= before.arena + (1u << 20));  // The main heap did not take the buffers.
#endif
}

bool thread_named(std::string_view wanted) {
    for (const auto& task : std::filesystem::directory_iterator("/proc/self/task")) {
        std::ifstream comm(task.path() / "comm");
        std::string name;
        if (std::getline(comm, name) && name == wanted) return true;
    }
    return false;
}

// A2-T12: the writer can be found by its name as soon as start returns, though it has not run.
void writer_named_before_it_runs() {
    delay_start_ms = 200;
    auto* engine = start(config(open_file("complete-named")));
    CHECK(delay_start_ms == 0);  // The writer's start was held back.
    CHECK(thread_named("pb-capture"));
    const auto s = finish(engine);
    CHECK(s.complete);
}

void steady_state_allocations() {
    auto* engine = start(config(open_file("complete-steady")));
    const long started = main_allocations;
    offer_paced(engine, 25000);
    const long extra = main_allocations - started;
    const auto s = finish(engine);
    CHECK(s.complete && s.written == 25001);
    CHECK(writer_allocations == 0);
    CHECK(extra == 0);  // A3: start reserves both queue buffers; offers never allocate.
    std::printf("allocations: writer 0, producer 0 for 25000 records after start\n");
}

void write_faults() {
    for (const int mode : {kTiny, kInterrupted}) {
        write_mode = mode;
        auto* engine = start(config(open_file("complete-write-" + std::to_string(mode))));
        offer_paced(engine, 2000);
        const auto s = finish(engine);
        write_mode = kPass;
        CHECK(s.complete && s.written == 2001 && s.os_error == 0);
    }
    for (const long budget : {0L, 1L, 500L, 5000L, 50000L}) {
        write_budget = budget;
        write_mode = kFull;
        const std::string name = "partial-full-" + std::to_string(budget);
        auto* engine = start(config(open_file(name)));
        offer_paced(engine, 2000);
        const auto s = finish(engine);
        write_mode = kPass;
        CHECK(!s.complete && s.os_error == ENOSPC && s.cleanup_error == PB_CLOSE_FAILED);
        CHECK(s.primary_error == PB_WRITE_FAILED || s.primary_error == PB_FLUSH_FAILED);
        CHECK(std::filesystem::file_size(directory / name) == static_cast<std::uintmax_t>(budget));
        CHECK(s.bytes_written == static_cast<std::uint64_t>(budget));
    }
    write_mode = kZero;
    const auto zero = finish(start(config(open_file("partial-zero"))));
    write_mode = kPass;
    CHECK(!zero.complete && zero.os_error == EIO);
}

void transient_write_failure() {
    write_budget = 2;
    write_mode = kOneError;
    const auto s = finish(start(config(open_file("partial-transient"))));
    write_mode = kPass;
    // Recovery at close may save the tail, but must not repeat or bless anything.
    CHECK(!s.complete && s.primary_error == PB_FLUSH_FAILED && s.cleanup_error == PB_OK && s.os_error == ENOSPC);
    std::ifstream file(directory / "partial-transient", std::ios::binary);
    const std::string text(std::istreambuf_iterator<char>(file), {});
    CHECK(text.size() == s.bytes_written && text.starts_with("{\"data\":" + header));
    CHECK(text.find(header, header.size()) == std::string::npos && text.ends_with("\"}\n"));
}

void flush_failure_inside_a_batch() {
    gate = 0;
    blocked = false;
    write_mode = kGated;
    auto c = config(open_file("partial-flush"));
    c.flush_records = 1;
    auto* engine = start(c);
    while (!blocked.load()) std::this_thread::yield();
    for (std::uint64_t i = 0; i < 50; ++i) {
        const auto s = sample(i);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
    }
    write_budget = 3000;  // Room for a few of the queued records.
    write_mode = kFull;
    gate = 1;
    CHECK(pb_engine_join(engine, 30'000'000'000, 0) == 1);  // It ends without being told to stop.
    const auto s = finish(engine);
    write_mode = kPass;
    CHECK(s.primary_error == PB_FLUSH_FAILED && s.os_error == ENOSPC && !s.complete && s.failed == 0);
    CHECK(s.written > 2 && s.written + s.discarded == 51 && s.discarded > 30);
}

void sync_and_close_faults() {
    auto c = config(open_file("partial-sync"));
    c.fsync = 1;
    sync_error = EIO;
    const auto sync = finish(start(c));
    CHECK(!sync.complete && !sync.synced && sync.primary_error == PB_SYNC_FAILED && sync.os_error == EIO);
    c = config(open_file("complete-sync-interrupted"));
    c.fsync = 1;
    sync_error = EINTR;
    const auto retried = finish(start(c));
    CHECK(retried.complete && retried.synced);
    c = config(open_file("partial-close"));
    auto* engine = start(c);
    close_error = EIO;
    const auto closed = finish(engine);
    CHECK(!closed.complete && closed.cleanup_error == PB_CLOSE_FAILED && closed.primary_error == PB_OK);
    CHECK(closed.os_error == EIO && ::fcntl(c.fd, F_GETFD) < 0);
}

void cancel_during_a_batch() {
    gate = 0;
    write_mode = kGated;
    auto* engine = start(config(open_file("partial-cancel")));
    for (std::uint64_t i = 0; i < 1000; ++i) {
        const auto s = sample(i);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
    }
    // Let it get past the first block, then catch it in the middle of a batch.
    gate = 3;
    while (gate.load() > 0 || !blocked.load()) std::this_thread::yield();
    const auto before = status(engine).written;
    pb_engine_request_stop(engine, 1);
    gate = 1'000'000;
    const auto s = finish(engine);
    write_mode = kPass;
    CHECK(s.cancelled && !s.complete && s.written + s.discarded == 1001);
    CHECK(s.written <= before + 1);  // Only the record already being written.
}

void counter_limit() {
    auto* engine = start(config(open_file("partial-counter")));
    {
        const std::lock_guard lock(engine->mutex_);
        engine->offered_ = std::numeric_limits<std::uint64_t>::max();
    }
    const auto s = sample(1);
    CHECK(pb_engine_offer(engine, 3, &s) == 0);
    {
        const std::lock_guard lock(engine->mutex_);
        CHECK(engine->offered_ == std::numeric_limits<std::uint64_t>::max());
        engine->offered_ = engine->admitted_;  // Make the counts coherent again.
    }
    CHECK(finish(engine).primary_error == PB_COUNTER_LIMIT);
}

// Every admission limit, exactly at and one past its value. A preset clock makes
// each record's encoded size the same.
void exact_limits() {
    future_clock = true;
    const auto s = sample(7);
    const auto attempt = [&s](int number, auto&& limit) {
        gate = 0;
        blocked = false;
        write_mode = kGated;
        auto c = config(open_file("partial-limit-" + std::to_string(number)));
        c.flush_records = 1;  // The start record blocks the writer, so the queue only grows.
        auto* engine = start(c);
        while (!blocked.load()) std::this_thread::yield();
        std::uint64_t size = 0;
        {
            const std::lock_guard lock(engine->mutex_);
            engine->last_logical_ = 1'000'000'000'000;
        }
        const auto before = status(engine);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
        const auto one = status(engine);
        size = one.pending_bytes - before.pending_bytes;
        CHECK(one.pending == before.pending + 1 && one.high_water_bytes == one.pending_bytes);
        {
            const std::lock_guard lock(engine->mutex_);
            limit(*engine, size);
        }
        const int admitted = pb_engine_offer(engine, 3, &s);
        const auto after = status(engine);
        CHECK(after.pending == one.pending + static_cast<std::uint64_t>(admitted));
        CHECK(after.pending_bytes == one.pending_bytes + (admitted != 0 ? size : 0));
        gate = 1'000'000;
        const auto last = finish(engine);
        write_mode = kPass;
        CHECK((last.primary_error == PB_OK) == (admitted == 1) && (last.complete != 0) == (admitted == 1));
        return last.primary_error;
    };
    int number = 0;
    for (const std::uint64_t short_by : {0u, 1u}) {
        const auto wanted = [short_by](std::uint32_t code) { return short_by == 0 ? std::uint32_t{PB_OK} : code; };
        CHECK(attempt(number++, [=](auto& e, auto size) { e.config_.max_record_bytes = size - short_by; }) ==
              wanted(PB_RECORD_LIMIT));
        CHECK(attempt(number++, [=](auto& e, auto) { e.config_.max_pending_records = e.pending_ + 1 - short_by; }) ==
              wanted(PB_QUEUE_LIMIT));
        CHECK(attempt(number++, [=](auto& e, auto size) {
                  e.config_.max_pending_bytes = e.pending_bytes_ + size - short_by;
              }) == wanted(PB_BYTE_LIMIT));
        CHECK(attempt(number++, [=](auto& e, auto size) {
                  e.config_.max_file_bytes = e.reserved_ + size + 32768 - short_by;
              }) == wanted(PB_FILE_LIMIT));
        CHECK(attempt(number++, [=](auto& e, auto) {
                  e.config_.max_duration_ns = 1'000'000'000'000 - short_by;
              }) == wanted(PB_DURATION_LIMIT));
    }
    future_clock = false;
}

pb_wake_stats wake_stats(pb_engine* engine);

// Each record must wake a sleeping writer; a lost wake-up would hang here.
void every_record_wakes_the_writer() {
    auto c = config(open_file("complete-wake"));
    c.flush_interval_ns = 60'000'000'000;
    c.flush_records = 65536;
    auto* engine = start(c);
    for (std::uint64_t i = 0; i < 5000; ++i) {
        const auto s = sample(i);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
        const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
        while (status(engine).pending != 0) {
            CHECK(std::chrono::steady_clock::now() < limit);
            std::this_thread::yield();
        }
    }
    // Stop only once the writer sleeps (more waits entered than returned from), so
    // a stop that does not wake it always hangs the join below: a writer still
    // busy with the last record would see the stop by itself and hide the defect.
    const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    for (;;) {
        const auto entered = status(engine).writer_waits;
        const auto w = wake_stats(engine);
        if (entered > w.wakes_notified + w.wakes_timed) break;
        CHECK(std::chrono::steady_clock::now() < limit);
        std::this_thread::yield();
    }
    const auto s = finish(engine);
    CHECK(s.complete && s.written == 5001 && s.writer_waits > 0);
}

// V8.5 wake policies: a held record is still taken within its budget, a stop
// takes a partial batch, and concurrent producers lose no wakeup.
void set_wake(pb_engine* engine, std::uint32_t policy, std::uint32_t batch, std::uint64_t budget_ns) {
    const pb_wake_config wake{policy, batch, budget_ns};
    CHECK(pb_engine_set_wake(engine, &wake, sizeof wake) == 0);
}

pb_wake_stats wake_stats(pb_engine* engine) {
    pb_wake_stats s{};
    CHECK(pb_engine_wake_stats(engine, &s, sizeof s) == 0);
    return s;
}

void wake_policies() {
    auto c = config(open_file("complete-wake-budget"));
    auto* engine = start(c);
    pb_wake_config bad{PB_WAKE_BATCH, 16, c.flush_interval_ns + 1};
    CHECK(pb_engine_set_wake(engine, &bad, sizeof bad) == EINVAL);
    bad = {4, 16, 1'000'000};
    CHECK(pb_engine_set_wake(engine, &bad, sizeof bad) == EINVAL);
    CHECK(pb_engine_set_wake(engine, &bad, sizeof bad - 1) == EINVAL);
    pb_wake_stats stats{};
    CHECK(pb_engine_wake_stats(engine, &stats, sizeof stats - 1) == EINVAL);
    set_wake(engine, PB_WAKE_BATCH, 1000, 2'000'000);
    for (std::uint64_t i = 0; i < 20; ++i) {
        const auto s = sample(i);
        const auto offered = std::chrono::steady_clock::now();
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
        const auto limit = offered + std::chrono::seconds(20);
        while (status(engine).pending != 0) {
            CHECK(std::chrono::steady_clock::now() < limit);
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        // Held for the budget: a late writer only makes this longer. Sample 0
        // may share the batch of the lifecycle record, which the policy change
        // takes at once.
        CHECK(i == 0 || std::chrono::steady_clock::now() - offered >= std::chrono::milliseconds(2));
    }
    // One batch per sample, and one more when sample 0 missed the lifecycle
    // record's batch. How each was taken (a held wait that timed out, or a late
    // wake that found the budget spent) depends on scheduling, so it is not checked.
    const auto w = wake_stats(engine);
    CHECK(w.batches >= 20 && w.batches <= 21 && w.batched_records == 21);
    auto s = finish(engine);
    CHECK(s.complete && s.written == 21);

    // A stop takes a partial batch at once.
    engine = start(config(open_file("complete-wake-stop")));
    set_wake(engine, PB_WAKE_BATCH, 1000, 50'000'000);
    for (std::uint64_t i = 0; i < 3; ++i) {
        const auto one = sample(i);
        CHECK(pb_engine_offer(engine, 3, &one) == 1);
    }
    s = finish(engine);
    CHECK(s.complete && s.written == 4);
}

// Owner decision of 2026-12-24: a host that never calls pb_engine_set_wake gets batches of
// 16 and a budget of 2 ms, or of the flush interval if that is shorter.
void wake_default() {
    // The lifecycle record is never held, so no wait is a held one. A writer that starts later than
    // the budget would hide a hold (V8.5 A4-F15), so one start is not enough.
    for (int i = 0; i < 50; ++i) {
        auto* engine = start(config(open_file("complete-wake-lifecycle-" + std::to_string(i))));
        const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
        while (status(engine).written != 1) {
            CHECK(std::chrono::steady_clock::now() < limit);
            std::this_thread::yield();
        }
        CHECK(wake_stats(engine).held_waits == 0);
        CHECK(finish(engine).complete);
    }
    const auto shortest_hold = [](const std::string& name, std::uint64_t flush_ns) {
        auto c = config(open_file(name));
        c.flush_interval_ns = flush_ns;
        auto* engine = start(c);
        CHECK(wake_stats(engine).target_batch == 16);
        auto shortest = std::chrono::nanoseconds::max();
        for (std::uint64_t i = 0; i < 40; ++i) {
            while (status(engine).pending != 0) std::this_thread::sleep_for(std::chrono::microseconds(20));
            std::this_thread::sleep_for(std::chrono::milliseconds(3));  // No deadline is left over.
            const auto s = sample(i);
            const auto offered = std::chrono::steady_clock::now();
            CHECK(pb_engine_offer(engine, 3, &s) == 1);
            while (status(engine).pending != 0) std::this_thread::sleep_for(std::chrono::microseconds(20));
            shortest = std::min<std::chrono::nanoseconds>(shortest, std::chrono::steady_clock::now() - offered);
        }
        const auto s = finish(engine);
        CHECK(s.complete && s.written == 41);
        return shortest;
    };
    CHECK(shortest_hold("complete-wake-default", 50'000'000) >= std::chrono::milliseconds(2));
    CHECK(shortest_hold("complete-wake-default-short", 200'000) < std::chrono::milliseconds(2));
}

void concurrent_use_with_wake_policies() {
    for (int round = 0; round < 30; ++round) {
        const bool cancel = round % 3 == 0;
        auto c = config(open_file((cancel ? "partial-wake-race-" : "complete-wake-race-") + std::to_string(round)));
        c.max_pending_records = 65536;
        c.max_pending_bytes = 1u << 28;
        c.flush_interval_ns = 2'000'000;
        auto* engine = start(c);
        set_wake(engine, static_cast<std::uint32_t>(round % 4), 1 + round % 64, 1 + 100'000 * (round % 20));
        std::atomic<std::uint64_t> accepted{0};
        std::vector<std::thread> threads;
        for (int slot = 0; slot < 3; ++slot)
            threads.emplace_back([&, slot] {
                const auto s = sample(static_cast<std::uint64_t>(slot));
                for (int n = 0; pb_engine_offer(engine, 3, &s) != 0; ++n) {
                    ++accepted;
                    if (n % 97 == 0) std::this_thread::sleep_for(std::chrono::microseconds(n % 300));
                    while (status(engine).pending > 30000) std::this_thread::yield();
                }
            });
        threads.emplace_back([&] {  // Policy changes while records wait.
            for (int n = 0; n < 20 && status(engine).writer_alive; ++n) {
                set_wake(engine, static_cast<std::uint32_t>(n % 4), 1 + n, 1'000'000);
                (void)wake_stats(engine);
                std::this_thread::sleep_for(std::chrono::microseconds(200));
            }
        });
        std::this_thread::sleep_for(std::chrono::microseconds(500 * (round % 10)));
        pb_engine_request_stop(engine, cancel);
        for (auto& thread : threads) thread.join();
        const auto s = finish(engine);
        CHECK(s.admitted == accepted + 1);
        CHECK((s.complete != 0) == !cancel);
    }
}

// V8.5 A4: the co-located form of IMMEDIATE takes every record at once and wakes the writer
// for it, like IMMEDIATE. The writer waits on one CPU of its own set, and gets its own set
// back under any other policy.
cpu_set_t writer_cpus(pb_engine* engine) {
    cpu_set_t set;
    CPU_ZERO(&set);
    CHECK(pthread_getaffinity_np(engine->writer_.native_handle(), sizeof set, &set) == 0);
    return set;
}

void wait_until_the_writer_waits(pb_engine* engine) {
    const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    for (;;) {
        const auto entered = status(engine).writer_waits;
        const auto w = wake_stats(engine);
        if (entered > w.wakes_notified + w.wakes_timed) return;
        CHECK(std::chrono::steady_clock::now() < limit);
        std::this_thread::yield();
    }
}

void offer_one_and_wait(pb_engine* engine, std::uint64_t index) {
    const auto s = sample(index);
    CHECK(pb_engine_offer(engine, 3, &s) == 1);
    const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
    while (status(engine).pending != 0) {
        CHECK(std::chrono::steady_clock::now() < limit);
        std::this_thread::yield();
    }
}

long visible_lines(const std::string& name) {
    std::ifstream in(directory / name, std::ios::binary);
    return std::count(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>(), '\n');
}

// V8.5 A4-F8: a flush deadline that passes at any position of a batch flushes the whole batch.
// The record at the position fills the output buffer, so its write is held at the gate until the
// deadline has passed. Position -1: the deadline has passed before the batch is taken.
void flush_deadline_inside_a_batch() {
    constexpr int kRecords = 6;
    const std::string big(4000, 'x');
    for (const std::uint32_t policy : {PB_WAKE_BATCH, PB_WAKE_IMMEDIATE})
        for (const int position : {-1, 0, 1, kRecords / 2, kRecords - 1}) {
            // Immediate takes several records at once only after a stall: one position shows it.
            if (policy == PB_WAKE_IMMEDIATE && position != 1) continue;
            const std::string name = "complete-deadline-" + std::to_string(policy) + "-" + std::to_string(position + 1);
            auto c = config(open_file(name));
            c.flush_interval_ns = 150'000'000;
            const auto interval = std::chrono::nanoseconds(c.flush_interval_ns);
            const bool batch = policy == PB_WAKE_BATCH;
            auto* engine = start(c);
            pb_wake_config wake{policy, batch ? std::uint32_t{kRecords} : 64u, c.flush_interval_ns};
            CHECK(pb_engine_set_wake(engine, &wake, sizeof wake) == 0);
            while (visible_lines(name) != 2) std::this_thread::yield();  // Header and lifecycle record.
            wait_until_the_writer_waits(engine);
            const auto offer = [&](std::uint64_t index, bool large) {
                auto s = sample(index);
                if (large) {
                    s.boot_id = s.symbol = s.source = big.data();
                    s.boot_id_length = s.symbol_length = s.source_length = static_cast<std::uint32_t>(big.size());
                }
                CHECK(pb_engine_offer(engine, 3, &s) == 1);
            };
            std::uint64_t index = 0;
            if (!batch) {  // The writer is held in this record's write while the batch queues up.
                gate = 0;
                blocked = false;
                write_mode = kGated;
                offer(index++, true);
                while (!blocked.load()) std::this_thread::yield();
            } else if (position < 0) {
                std::this_thread::sleep_for(interval + std::chrono::milliseconds(20));
            } else {
                gate = 0;
                blocked = false;
                write_mode = kGated;
            }
            for (int i = 0; i < kRecords; ++i) offer(index++, i == position);
            if (!batch) {
                blocked = false;
                gate = 1;  // The held record goes through; the writer then takes the others as one batch.
            }
            if (position >= 0) {
                while (!blocked.load() || gate.load() > 0) std::this_thread::yield();
                std::this_thread::sleep_for(interval + std::chrono::milliseconds(20));
                write_mode = kPass;
                gate = 1'000'000;
            }
            const auto limit = std::chrono::steady_clock::now() + std::chrono::seconds(20);
            while (status(engine).pending != 0) {
                CHECK(std::chrono::steady_clock::now() < limit);
                std::this_thread::yield();
            }
            wait_until_the_writer_waits(engine);
            // Every record is in the file before the writer waits again, not one interval later.
            CHECK(visible_lines(name) == static_cast<long>(index) + 2);
            const auto s = finish(engine);
            CHECK(s.complete && s.written == index + 1);
        }
}

void colocated_immediate() {
    auto c = config(open_file("complete-colocated"));
    c.flush_interval_ns = 60'000'000'000;
    c.flush_records = 65536;
    auto* engine = start(c);
    const cpu_set_t own = writer_cpus(engine);
    set_wake(engine, PB_WAKE_IMMEDIATE_COLOCATED, 1, 1);
    for (std::uint64_t i = 0; i < 3000; ++i) offer_one_and_wait(engine, i);
    wait_until_the_writer_waits(engine);
    const auto w = wake_stats(engine);
    // Nothing was held: the lifecycle record may share sample 0's batch, no other batch has two.
    CHECK(w.held_waits == 0 && w.batched_records == 3001 && w.max_batch_taken <= 2 && w.batches >= 3000);
    const cpu_set_t placed = writer_cpus(engine);
    CHECK(CPU_COUNT(&placed) == 1);
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu)
        if (CPU_ISSET(static_cast<std::size_t>(cpu), &placed)) CHECK(CPU_ISSET(static_cast<std::size_t>(cpu), &own));
    {
        const std::lock_guard lock(engine->mutex_);
        CHECK(engine->placements_ >= 1 && engine->writer_cpu_ >= 0);
    }
    set_wake(engine, PB_WAKE_IMMEDIATE, 1, 1);
    offer_one_and_wait(engine, 3000);
    wait_until_the_writer_waits(engine);
    const cpu_set_t back = writer_cpus(engine);
    CHECK(CPU_EQUAL(&back, &own));
    const auto s = finish(engine);
    CHECK(s.complete && s.written == 3002);
}

// V8.5 A4 fault matrix: every scheduling configuration compared in A4 keeps the capture
// contracts under short and interrupted writes, ENOSPC, sync and close failures, a stalled
// writer with stop, cancel and saturation, and low-rate partial batches.
struct Policy {
    const char* name;
    std::uint32_t policy, batch;
    std::uint64_t budget_ns;
};
constexpr Policy kPolicies[] = {
    {"immediate", PB_WAKE_IMMEDIATE, 1, 1}, {"colocated", PB_WAKE_IMMEDIATE_COLOCATED, 1, 1},
    {"fixed4", PB_WAKE_BATCH, 4, 2'000'000}, {"fixed16", PB_WAKE_BATCH, 16, 2'000'000},
    {"fixed64", PB_WAKE_BATCH, 64, 2'000'000}, {"timeout", PB_WAKE_BATCH, 65536, 2'000'000},
    {"adaptive", PB_WAKE_ADAPTIVE, 64, 2'000'000}};

pb_engine* start_with(const pb_config& c, const Policy& p) {
    auto* engine = start(c);
    set_wake(engine, p.policy, p.batch, p.budget_ns);
    return engine;
}

// The writer blocks in its first write: the lifecycle record's flush (flush_records 1).
pb_engine* start_stalled(pb_config c, const Policy& p) {
    gate = 0;
    blocked = false;
    write_mode = kGated;
    c.flush_records = 1;
    auto* engine = start_with(c, p);
    while (!blocked.load()) std::this_thread::yield();
    return engine;
}

void faults_under_every_policy() {
    for (const auto& p : kPolicies) {
        const std::string tag = p.name;
        for (const int mode : {kTiny, kInterrupted}) {
            write_mode = mode;
            auto* engine = start_with(config(open_file("complete-matrix-" + tag + "-write-" + std::to_string(mode))), p);
            offer_paced(engine, 500);
            const auto s = finish(engine);
            write_mode = kPass;
            CHECK(s.complete && s.written == 501 && s.os_error == 0);
        }
        {
            const std::string name = "partial-matrix-" + tag + "-full";
            write_budget = 5000;
            write_mode = kFull;
            auto* engine = start_with(config(open_file(name)), p);
            offer_paced(engine, 500);
            const auto s = finish(engine);
            write_mode = kPass;
            CHECK(!s.complete && s.os_error == ENOSPC && s.cleanup_error == PB_CLOSE_FAILED);
            CHECK(s.primary_error == PB_WRITE_FAILED || s.primary_error == PB_FLUSH_FAILED);
            CHECK(std::filesystem::file_size(directory / name) == 5000 && s.bytes_written == 5000);
        }
        {
            auto c = config(open_file("partial-matrix-" + tag + "-sync"));
            c.fsync = 1;
            sync_error = EIO;
            auto* engine = start_with(c, p);
            offer_paced(engine, 100);
            const auto s = finish(engine);
            CHECK(!s.complete && !s.synced && s.primary_error == PB_SYNC_FAILED && s.os_error == EIO && s.written == 101);
        }
        {
            auto* engine = start_with(config(open_file("partial-matrix-" + tag + "-close")), p);
            offer_paced(engine, 100);
            close_error = EIO;
            const auto s = finish(engine);
            CHECK(!s.complete && s.cleanup_error == PB_CLOSE_FAILED && s.primary_error == PB_OK && s.written == 101);
        }
        {  // A stalled writer, then a stop: every queued record is written.
            auto* engine = start_stalled(config(open_file("complete-matrix-" + tag + "-stall")), p);
            for (std::uint64_t i = 0; i < 50; ++i) {
                const auto s = sample(i);
                CHECK(pb_engine_offer(engine, 3, &s) == 1);
            }
            pb_engine_request_stop(engine, 0);
            gate = 1'000'000;
            const auto s = finish(engine);
            write_mode = kPass;
            CHECK(s.complete && s.written == 51);
        }
        {  // A stalled writer, then a cancel: the queued records are discarded, not written.
            auto* engine = start_stalled(config(open_file("partial-matrix-" + tag + "-cancel")), p);
            for (std::uint64_t i = 0; i < 100; ++i) {
                const auto s = sample(i);
                CHECK(pb_engine_offer(engine, 3, &s) == 1);
            }
            pb_engine_request_stop(engine, 1);
            gate = 1'000'000;
            const auto s = finish(engine);
            write_mode = kPass;
            CHECK(s.cancelled && !s.complete && s.written + s.discarded == 101 && s.discarded >= 99);
        }
        {  // Saturation: the queue limit refuses a record, visibly, and nothing grows.
            auto c = config(open_file("partial-matrix-" + tag + "-saturated"));
            c.max_pending_records = 64;
            auto* engine = start_stalled(c, p);
            std::uint64_t accepted = 0;
            for (std::uint64_t i = 0; i < 200; ++i) {
                const auto s = sample(i);
                if (pb_engine_offer(engine, 3, &s) == 0) break;
                ++accepted;
            }
            const auto full = status(engine);
            CHECK(full.rejected == 1 && full.primary_error == PB_QUEUE_LIMIT && full.high_water_records <= 64);
            gate = 1'000'000;
            const auto s = finish(engine);
            write_mode = kPass;
            CHECK(!s.complete && s.admitted == accepted + 1 && s.rejected == 1 && accepted <= 64);
        }
        {  // Low rate: each record is a partial batch, taken within its budget, not at the flush
           // interval (10 s here) or the duration limit. Scheduling delay is allowed for.
            auto c = config(open_file("complete-matrix-" + tag + "-low-rate"));
            c.flush_interval_ns = 10'000'000'000;
            auto* engine = start_with(c, p);
            for (std::uint64_t i = 0; i < 5; ++i) {
                offer_one_and_wait(engine, i);
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            }
            const auto w = wake_stats(engine);
            CHECK(w.max_queue_wait_ns < p.budget_ns + 500'000'000);
            const auto s = finish(engine);
            CHECK(s.complete && s.written == 6);
        }
    }
}

void malformed_samples() {
    const std::vector<std::function<void(pb_sample&)>> breaks = {
        [](auto& s) { s.source_kind = 3; },
        [](auto& s) { s.boot_id_length = 4097; },
        [](auto& s) { s.symbol_length = 4097; },
        [](auto& s) { s.source_length = 4097; },
        [](auto& s) { s.boot_id = nullptr; },
        [](auto& s) { s.symbol = nullptr; },
        [](auto& s) { s.source = nullptr; },
        [](auto& s) { s.boot_id = "a\xffzz"; },
        [](auto& s) { s.symbol = "\x80zzz"; },
        [](auto& s) { s.source = "\xf0\x8f\xbf\xbf"; },
        [](auto& s) { s.source = "\xe0\x9f\xbfz"; },
        [](auto& s) { s.source = "\xe2(\xa1z"; },
        [](auto& s) { s.request_started_ns = 10, s.received_ns = 1; },
        [](auto& s) { s.received_ns = 10, s.classified_ns = 1; },
        [](auto& s) { s.source = "\xff\xfe\xfd\xfc"; },
        [](auto& s) { s.source = "ab\xe2\x82"; },
        [](auto& s) { s.source = "\xed\xa0\x80z"; },
        [](auto& s) { s.source = "\xc0\x80zz"; },
        [](auto& s) { s.source = "\xf4\x90\x80\x80"; }};
    int number = 0;
    for (const auto& change : breaks) {
        auto* engine = start(config(open_file("partial-sample-" + std::to_string(number++))));
        auto s = sample(1);
        change(s);
        CHECK(pb_engine_offer(engine, 3, &s) == 0);
        const auto after = finish(engine);
        CHECK(after.primary_error == PB_INVALID_RECORD && after.rejected == 1 && after.written + after.discarded == 1);
    }
    auto* engine = start(config(open_file("complete-empty-text")));
    auto s = sample(1);
    s.boot_id = nullptr;
    s.boot_id_length = 0;
    CHECK(pb_engine_offer(engine, 3, &s) == 1 && pb_engine_offer(engine, 2, &s) == 0);
    CHECK(finish(engine).complete);
}

void ownership_and_signals() {
    auto* engine = start(config(open_file("complete-unjoined")));
    CHECK(pb_engine_destroy(engine) == EBUSY);
    // The writer must not take the host's Ctrl-C, yet must still crash visibly.
    bool found = false;
    for (int tries = 0; tries < 1000 && !found; ++tries) {
        for (const auto& task : std::filesystem::directory_iterator("/proc/self/task")) {
            std::string name, line;
            std::ifstream(task.path() / "comm") >> name;
            if (name != "pb-capture") continue;
            std::ifstream file(task.path() / "status");
            while (std::getline(file, line)) {
                if (!line.starts_with("SigBlk:")) continue;
                const auto mask = std::strtoull(line.c_str() + 8, nullptr, 16);
                const auto has = [mask](int number) { return (mask >> (number - 1) & 1) != 0; };
                // A new thread starts with every signal blocked until the C library restores its mask:
                // look again. A mask that stays that way is never found, and fails below.
                if (has(SIGSEGV)) continue;
                CHECK(has(SIGINT) && has(SIGTERM) && has(SIGALRM) && !has(SIGSEGV) && !has(SIGABRT));
                found = true;
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    CHECK(found);
    sigset_t mine;
    pthread_sigmask(SIG_SETMASK, nullptr, &mine);
    CHECK(sigismember(&mine, SIGINT) == 0);  // The host's own mask is restored.
    pb_engine_request_stop(engine, 0);
    while (status(engine).writer_alive) std::this_thread::yield();
    CHECK(pb_engine_destroy(engine) == 0);  // Ended but never joined.
}

void many_lifecycles() {
    const long before = live;
    for (int i = 0; i < 300; ++i) {
        const int fd = ::open("/dev/null", O_WRONLY | O_CLOEXEC);
        auto* engine = start(config(fd));
        const auto s = sample(1);
        CHECK(pb_engine_offer(engine, 3, &s) == 1);
        finish(engine, i % 2 == 0);
        CHECK(::fcntl(fd, F_GETFD) < 0);
    }
    CHECK(live == before);
}

void concurrent_use() {
    for (int round = 0; round < 60; ++round) {
        const bool cancel = round % 3 == 0;
        auto c = config(open_file((cancel ? "partial-race-" : "complete-race-") + std::to_string(round)));
        c.max_pending_records = 65536;
        c.max_pending_bytes = 1u << 28;
        c.flush_interval_ns = 200'000;
        auto* engine = start(c);
        std::atomic<std::uint64_t> accepted{0};
        std::vector<std::thread> threads;
        for (int slot = 0; slot < 3; ++slot)
            threads.emplace_back([&, slot] {
                const auto s = sample(static_cast<std::uint64_t>(slot));
                while (pb_engine_offer(engine, 3, &s) != 0) {
                    ++accepted;
                    while (status(engine).pending > 30000) std::this_thread::yield();
                }
            });
        for (int slot = 0; slot < 2; ++slot)
            threads.emplace_back([&] {
                while (status(engine).writer_alive) pb_engine_join(engine, 50'000, 0);
            });
        threads.emplace_back([&] { CHECK(pb_engine_join(engine, -1, 0) == 1); });
        std::this_thread::sleep_for(std::chrono::microseconds(100 * (round % 20)));
        pb_engine_request_stop(engine, cancel);
        for (auto& thread : threads) thread.join();
        const auto s = finish(engine);
        CHECK(s.admitted == accepted + 1);
        CHECK((s.complete != 0) == !cancel);
    }
}

// D-11: once the footer is decided, a cancel is too late to discard anything, so it
// changes no flag, even after a timed-out stop. Later errors still count.
void late_cancel_after_a_timed_out_stop() {
    for (const bool sync_fails : {false, true}) {
        gate = 0;
        blocked = false;
        write_mode = kGated;
        auto c = config(open_file(sync_fails ? "partial-late-cancel" : "complete-late-cancel"));
        c.flush_records = 65536;  // Nothing is written before the footer's flush.
        c.flush_interval_ns = 60'000'000'000;
        c.fsync = sync_fails ? 1 : 0;
        auto* engine = start(c);
        const auto one = sample(1);
        CHECK(pb_engine_offer(engine, 3, &one) == 1);
        pb_engine_request_stop(engine, 0);
        while (!blocked.load()) std::this_thread::yield();
        {
            const std::lock_guard lock(engine->mutex_);
            CHECK(engine->decided_ && !engine->cancelled_);
        }
        CHECK(pb_engine_join(engine, 1'000'000, 1) == 0);
        pb_engine_request_stop(engine, 1);
        if (sync_fails) sync_error = EIO;
        gate = 1'000'000;
        const auto s = finish(engine);
        write_mode = kPass;
        CHECK(!s.cancelled && !s.complete && s.discarded == 0 && s.written == 2);
        CHECK(s.shutdown_error == PB_CLEANUP_TIMEOUT);
        CHECK(s.primary_error == (sync_fails ? PB_SYNC_FAILED : PB_OK));
    }
}

}  // namespace

// V8.5 A4 corrective (A4-F1): the adaptive controller alone, on a fixed admission
// trace. The same trace in tests/test_capture_wake_policy.py must give the same
// numbers from pi/capture.py's _AdaptiveTarget, so the engines' arithmetic agrees.
struct TracePhase {
    std::uint64_t mean, count, idle;
};
constexpr TracePhase kTrace[] = {{333'333, 3000, 0},     {20'000, 3000, 50'000'000}, {20'000, 2000, 0},
                                 {80'000, 3000, 0},      {2'000'000, 200, 0},        {5'000, 1500, 400'000'000},
                                 {900'000, 500, 0}};

void adaptive_controller() {
    AdaptiveTarget a;
    a.reset(2'000'000, 64);
    std::uint64_t x = 0x85, now = 0, target = 1, changes = 0, sum = 0, index = 0;
    for (const auto& phase : kTrace) {
        for (std::uint64_t k = 0; k < phase.count; ++k) {
            x = x * 6364136223846793005ULL + 1442695040888963407ULL;
            now += phase.mean * (700 + (x >> 33) % 600) / 1000;
            const std::uint64_t next = a.observe(now, target);
            changes += next != target;
            target = next;
            sum += target * ++index;
        }
        now += phase.idle;
    }
    CHECK(changes == 24 && target == 2 && a.ewma == 895'582 && sum == 2'536'190'357ULL);
    // A4-F1 case: 3,000 records/s with a 2 ms budget (q = 3), jittered +-30 %:
    // after 512 admissions at most 4 changes per 10,000 (the declared criterion).
    a.reset(2'000'000, 64);
    a.last = now = target = 1;
    std::uint64_t late = 0;
    for (std::uint64_t k = 0; k < 20'000; ++k) {
        x = x * 6364136223846793005ULL + 1442695040888963407ULL;
        now += 333'333 * (700 + (x >> 33) % 600) / 1000;
        const std::uint64_t next = a.observe(now, target);
        late += k >= 512 && next != target;
        target = next;
    }
    CHECK(late <= 7 && target >= 2 && target <= 6);
}

// Both SHA-256 paths give the FIPS 180-4 example digests, and the same digest for
// every length around the block and padding limits, however the data is split.
void sha256_paths() {
    const auto digest = [](bool accelerate, std::string_view data, std::size_t split) {
        pb::Sha256 hash(accelerate);
        hash.update(data.data(), split);
        hash.update(data.data() + split, data.size() - split);
        const auto hex = hash.finish_hex();
        return std::string(hex.data(), hex.size());
    };
    CHECK(!pb::Sha256(false).accelerated_);
    CHECK(pb::Sha256().accelerated_ == pb::sha256_accelerated());
    for (const bool accelerate : {false, true}) {
        CHECK(digest(accelerate, "", 0) == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        CHECK(digest(accelerate, "abc", 1) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        CHECK(digest(accelerate, "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", 7) ==
              "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
    }
    std::string data(700, '\0');
    std::uint32_t x = 1;
    for (char& byte : data) byte = static_cast<char>((x = x * 1664525U + 1013904223U) >> 24);
    for (std::size_t size = 0; size <= data.size(); ++size) {
        const std::string_view part(data.data(), size);
        const std::size_t split = size == 0 ? 0 : (size * 37) % size;
        CHECK(digest(true, part, split) == digest(false, part, size - split));
    }
    std::printf("sha256 instructions: %s\n", pb::sha256_accelerated() ? "used" : "not available, portable path only");
}

int main(int argc, char** argv) {
    CHECK(argc == 3);
    directory = argv[1];
    std::ifstream input(argv[2], std::ios::binary);
    header.assign(std::istreambuf_iterator<char>(input), {});
    CHECK(!header.empty());
    const std::pair<const char*, void (*)()> checks[] = {
        {"sha256_paths", sha256_paths},
        {"host_allocator_is_unchanged", host_allocator_is_unchanged},  // First: nothing large was freed yet.
        {"invalid_configuration", invalid_configuration},
        {"start_failures", start_failures},
        {"offers_never_allocate", offers_never_allocate},
        {"oversized_record_never_allocates", oversized_record_never_allocates},
        {"queue_fills_to_its_byte_limit", queue_fills_to_its_byte_limit},
        {"progress_under_pressure", progress_under_pressure},
        {"clock_anomalies", clock_anomalies},
        {"progress_arguments", progress_arguments},
        {"steady_state_allocations", steady_state_allocations},
        {"writer_named_before_it_runs", writer_named_before_it_runs},
        {"largest_configuration_stays_virtual", largest_configuration_stays_virtual},
        {"write_faults", write_faults},
        {"transient_write_failure", transient_write_failure},
        {"flush_failure_inside_a_batch", flush_failure_inside_a_batch},
        {"flush_deadline_inside_a_batch", flush_deadline_inside_a_batch},
        {"sync_and_close_faults", sync_and_close_faults},
        {"cancel_during_a_batch", cancel_during_a_batch},
        {"late_cancel_after_a_timed_out_stop", late_cancel_after_a_timed_out_stop},
        {"failed_thread_join", failed_thread_join},
        {"writer_exception", writer_exception},
        {"counter_limit", counter_limit},
        {"exact_limits", exact_limits},
        {"every_record_wakes_the_writer", every_record_wakes_the_writer},
        {"malformed_samples", malformed_samples},
        {"ownership_and_signals", ownership_and_signals},
        {"many_lifecycles", many_lifecycles},
        {"concurrent_use", concurrent_use},
        {"wake_policies", wake_policies},
        {"wake_default", wake_default},
        {"concurrent_use_with_wake_policies", concurrent_use_with_wake_policies},
        {"colocated_immediate", colocated_immediate},
        {"adaptive_controller", adaptive_controller},
        {"faults_under_every_policy", faults_under_every_policy}};
    for (const auto& [name, run] : checks) {
        run();
        std::printf("ok %s\n", name);
        std::fflush(stdout);
    }
}
