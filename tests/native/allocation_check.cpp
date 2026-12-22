// Allocations of the runtime, by kind of thread and phase of the session (stage A3).
//
//   allocation_check DIRECTORY            every scenario, one JSON line each; fails on an allocation
//                                         of the acquisition or capture thread in the steady phase
//   allocation_check DIRECTORY --report   the same lines, and never fails on a count
//
// The phases: create (pb_rt_create), start (until pb_rt_start returns: open, handshake,
// capture start, writer thread), steady (until the host asks for the stop), stop (until
// pb_rt_wait returns) and destroy. Every allocation through operator new is counted
// (check_support.h); the call stacks of steady ones of the runtime's threads are printed.
// Allocations inside the C library itself are outside operator new: mallinfo2() gives the
// process-wide bytes in use around the steady phase. This program measures counts, not time.
#include <malloc.h>

#include <memory>
#include <optional>

#include "check_support.h"
#include "fixture/pty_device.h"

using namespace check;
using pbfix::DeviceOptions;
using pbfix::PtyDevice;

namespace {

constexpr const char* kKindNames[] = {"host", "acquire", "writer", "device", "other"};
constexpr const char* kPhaseNames[] = {"create", "start", "steady", "stop", "destroy"};
constexpr std::uint64_t kNonce = 0x1234;
bool verbose = false;

// Phase markers on stderr, so a session that hangs shows where.
void mark(const char* scenario, const char* step) {
    const auto t = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    std::fprintf(stderr, "mark %.3f %s %s\n", t, scenario, step);
    std::fflush(stderr);
}

struct Scenario {
    const char* name;
    bool serial = false;
    int policy = -1;           // PB_WAKE_*, -1: no capture.
    std::uint64_t samples = 3000;  // Samples in the steady phase.
    bool cancel = false;       // The stop is a cancel.
    bool capture_limit = false;  // The capture fails on its file limit during the steady phase.
    bool rehandshake = false;  // The device ends its session between requests (serial only).
    bool faults = false;       // Fragments, noise and damaged replies (serial only).
    std::uint64_t event_limit = 0;  // A1's window: the runtime ends at this many events, the host reads none.
};

std::size_t in_use() {
    const struct mallinfo2 m = ::mallinfo2();
    return m.uordblks + m.hblkhd;
}

long resident_kb(const char* field) {
    FILE* f = std::fopen("/proc/self/status", "r");
    if (f == nullptr) return -1;
    char line[256];
    long value = -1;
    const std::size_t n = std::strlen(field);
    while (std::fgets(line, sizeof line, f) != nullptr)
        if (std::strncmp(line, field, n) == 0) value = std::atol(line + n + 1);
    std::fclose(f);
    return value;
}

void print_sites(const char* scenario) {
    const int n = std::min<int>(site_count, static_cast<int>(sites.size()));
    for (int i = 0; i < n; ++i) {
        const Site& s = sites[static_cast<std::size_t>(i)];
        std::fprintf(stderr, "site %s %d %s %zu:", scenario, i, kKindNames[s.kind], s.size);
        char** names = ::backtrace_symbols(s.frames, s.depth);
        for (int f = 0; f < s.depth; ++f) std::fprintf(stderr, " %s", names != nullptr ? names[f] : "?");
        std::fputc('\n', stderr);
        std::free(names);
    }
}

// Returns whether the runtime's threads allocated nothing in the steady phase.
bool run(const Scenario& s) {
    std::optional<PtyDevice> device;
    if (s.serial) {
        DeviceOptions options;
        if (s.faults) {
            options.fragment = 7;
            options.noise_every = 9;
            options.corrupt_every = 50;  // Each damaged response costs one request timeout.
            options.duplicate_every = 13;
        }
        device.emplace(options);
    }
    auto config = defaults();
    config.max_events = 0;
    config.sample_capacity = 4096;
    std::string port, path;
    if (s.serial) {
        port = device->path();
        config.transport = PB_RT_TRANSPORT_SERIAL;
        config.serial.port = port.c_str();
        config.serial.port_length = static_cast<std::uint32_t>(port.size());
        config.nonce = kNonce;
        if (s.rehandshake) {
            config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
            config.workload.interval_ns = 2'400'000'000;  // Longer than the device's 2 s idle time.
        }
    } else {
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        config.workload.interval_ns = 100'000;
    }
    if (s.event_limit != 0) {
        config.max_events = s.event_limit;
        config.sample_capacity = 6000;
    }
    if (s.policy >= 0) {
        path = new_path();
        set_capture(config, path);
        config.capture.wake_policy = static_cast<std::uint32_t>(s.policy);
        if (s.capture_limit) config.capture.max_file_bytes = 32768 + config.capture.max_record_bytes;
    }
    reset_accounting();
    phase = kCreatePhase;
    auto* runtime = create(config);
    phase = kStartPhase;
    mark(s.name, "start");
    CHECK(pb_rt_start(runtime) == 0);
    mark(s.name, "steady");
    const std::size_t before = in_use();
    tracing = true;
    phase = kSteadyPhase;
    std::array<pb_rt_sample, 256> taken;
    std::uint64_t delivered = 0;
    while (s.event_limit != 0 && status_of(runtime).state != PB_RT_TERMINAL)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    auto progress = std::chrono::steady_clock::now();
    for (int i = 0; s.event_limit == 0 && delivered < s.samples; ++i) {
        std::uint32_t count = 0;
        const int rc = pb_rt_read(runtime, taken.data(), sizeof taken[0], static_cast<std::uint32_t>(taken.size()),
                                  1'000'000, &count);
        CHECK(rc == 0 || rc == ETIMEDOUT || rc == ENODATA);
        delivered += count;
        const auto now = std::chrono::steady_clock::now();
        if (count != 0) progress = now;
        if (verbose && i % 2000 == 0) {
            const auto st = status_of(runtime);
            std::fprintf(stderr, "progress %s: delivered %llu state %u samples %llu reason %u\n", s.name,
                         static_cast<unsigned long long>(delivered), st.state,
                         static_cast<unsigned long long>(st.samples), st.reason);
        }
        CHECK(now - progress < std::chrono::seconds(30));  // A request at least every 2.4 s.
        if (status_of(runtime).state == PB_RT_TERMINAL) break;
    }
    tracing = false;
    const std::size_t after = in_use();
    const auto status = status_of(runtime);
    phase = kStopPhase;
    mark(s.name, "stop");
    CHECK(pb_rt_request_stop(runtime, s.cancel ? 1 : 0) == 0);
    mark(s.name, "wait");
    CHECK(pb_rt_wait(runtime, kLong) == 0);
    mark(s.name, "waited");
    const auto final = status_of(runtime);
    phase = kDestroyPhase;
    CHECK(pb_rt_destroy(runtime) == 0);
    std::uint64_t handshakes = 0;
    mark(s.name, "device");
    if (device) handshakes = device->stop().handshakes;
    mark(s.name, "done");
    phase = kCreatePhase;

    const bool clean = counted[kAcquireThread][kSteadyPhase] == 0 && counted[kWriterThread][kSteadyPhase] == 0;
    std::printf("{\"scenario\":\"%s\",\"delivered\":%llu,\"state_at_stop\":%u,\"capture_admitted\":%llu,"
                "\"capture_rejected\":%llu,\"capture_written\":%llu,\"reason\":%u,\"handshakes\":%llu,"
                "\"steady_in_use_delta\":%lld,\"vm_hwm_kb\":%ld,\"vm_rss_kb\":%ld,\"clean\":%s,\"counts\":{",
                s.name, static_cast<unsigned long long>(delivered), status.state,
                static_cast<unsigned long long>(final.capture_admitted), static_cast<unsigned long long>(final.capture_rejected),
                static_cast<unsigned long long>(final.capture_written), final.reason,
                static_cast<unsigned long long>(handshakes), static_cast<long long>(after) - static_cast<long long>(before),
                resident_kb("VmHWM:"), resident_kb("VmRSS:"), clean ? "true" : "false");
    for (int k = 0; k < kKinds; ++k) {
        std::printf("%s\"%s\":{", k ? "," : "", kKindNames[k]);
        for (int p = 0; p < kPhases; ++p)
            std::printf("%s\"%s\":[%ld,%ld]", p ? "," : "", kPhaseNames[p], counted[k][p].load(), counted_bytes[k][p].load());
        std::printf("}");
    }
    std::printf("}}\n");
    std::fflush(stdout);
    print_sites(s.name);
    if (s.rehandshake) CHECK(handshakes >= 3);
    if (s.capture_limit) CHECK(final.capture_rejected != 0);
    return clean;
}

// An allocation whose result escapes here cannot be removed by the compiler.
void keep(const void* p) { asm volatile("" : : "r"(p) : "memory"); }

// The accounting finds allocations made on purpose, by the right kind of thread and phase.
void positive_control() {
    reset_accounting();
    phase = kSteadyPhase;
    tracing = true;
    std::thread([] {
        ::pthread_setname_np(::pthread_self(), "pb-acquire");
        auto a = std::make_unique<int>(1);
        std::string b(100, 'x');
        std::vector<int> c(10);
        keep(a.get());
        keep(b.data());
        keep(c.data());
    }).join();
    std::thread([] {
        ::pthread_setname_np(::pthread_self(), "pb-capture");
        auto a = std::make_unique<long>(2);
        keep(a.get());
    }).join();
    tracing = false;
    phase = kCreatePhase;
    const long acquire = counted[kAcquireThread][kSteadyPhase], writer = counted[kWriterThread][kSteadyPhase];
    std::printf("{\"scenario\":\"positive_control\",\"acquire\":%ld,\"writer\":%ld,\"sites\":%d}\n", acquire, writer,
                site_count.load());
    std::fprintf(stderr, "positive control: acquire %ld, writer %ld, sites %d\n", acquire, writer, site_count.load());
    CHECK(acquire == 3 && writer == 1 && site_count == 4);
    CHECK(counted_bytes[kAcquireThread][kSteadyPhase] >= static_cast<long>(sizeof(int) + 100 + 10 * sizeof(int)));
}

}  // namespace

int main(int argc, char** argv) {
    role = Role::kHost;
    CHECK(argc >= 2);
    directory = argv[1];
    const bool report = argc > 2 && std::strcmp(argv[2], "--report") == 0;
    std::thread([] {}).join();  // A sanitizer starts its own thread with the first one.
    void* frame[1];
    ::backtrace(frame, 1);  // Loads the unwinder now, not inside an allocation.
    positive_control();
    const Scenario scenarios[] = {
        {.name = "synthetic_no_capture", .samples = 5000},
        {.name = "synthetic_immediate_1500", .policy = PB_WAKE_IMMEDIATE, .samples = 1500},
        {.name = "synthetic_immediate_6000", .policy = PB_WAKE_IMMEDIATE, .samples = 6000},
        {.name = "synthetic_batch_6000", .policy = PB_WAKE_BATCH, .samples = 6000},
        {.name = "synthetic_adaptive_6000", .policy = PB_WAKE_ADAPTIVE, .samples = 6000},
        {.name = "synthetic_immediate_cancel", .policy = PB_WAKE_IMMEDIATE, .samples = 3000, .cancel = true},
        {.name = "synthetic_immediate_file_limit", .policy = PB_WAKE_IMMEDIATE, .samples = 3000, .capture_limit = true},
        {.name = "serial_no_capture", .serial = true, .samples = 3000},
        {.name = "serial_immediate", .serial = true, .policy = PB_WAKE_IMMEDIATE, .samples = 3000},
        {.name = "serial_batch", .serial = true, .policy = PB_WAKE_BATCH, .samples = 3000},
        {.name = "serial_immediate_faults", .serial = true, .policy = PB_WAKE_IMMEDIATE, .samples = 500, .faults = true},
        {.name = "serial_immediate_rehandshake", .serial = true, .policy = PB_WAKE_IMMEDIATE, .samples = 3, .rehandshake = true},
        {.name = "a1_window_1500", .policy = PB_WAKE_IMMEDIATE, .event_limit = 1500},
        {.name = "a1_window_6000", .policy = PB_WAKE_IMMEDIATE, .event_limit = 6000},
    };
    const char* only = argc > 3 ? argv[3] : nullptr;  // One scenario, with progress lines.
    verbose = only != nullptr;
    bool all = true;
    for (const auto& s : scenarios) {
        if (only != nullptr && std::strcmp(only, s.name) != 0) continue;
        const int fds = descriptors();
        const long memory = live;
        all = run(s) && all;
        CHECK(live == memory);
        CHECK(descriptors() == fds);
    }
    if (!report) CHECK(all);
    std::puts(all ? "allocation check: no steady-state allocation by the runtime's threads"
                  : "allocation check: steady-state allocations found");
    return 0;
}
