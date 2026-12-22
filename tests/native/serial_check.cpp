// Checks of the serial transport over real pseudo-terminals.
//
//   serial_check DIRECTORY [ROUNDS]     faults, cancellation, ownership and sessions
//   serial_check --differential A N     N seeded sessions from seed A, one JSON line each
//   serial_check --splits               one session with every split position of a reply
//   serial_check --flips                one session with every single-bit error of a reply
//   serial_check --acks                 hex lines on stdin: which acknowledgement is taken?
//
// tests/test_serial_native.py replays the JSON lines through the Python reference. A
// pseudo-terminal has the kernel's terminal layer, but no UART, baud rate or USB.
#include <sys/file.h>
#include <termios.h>

#include <bit>
#include <filesystem>
#include <iostream>
#include <memory>

#include "check_support.h"
#include "fixture/pty_device.h"
#include "runtime/config.h"
#include "runtime/serial_transport.h"
#include "runtime/session.h"

using namespace check;
using pbfix::DeviceOptions;
using pbfix::PtyDevice;
using pbrt::now_ns;
using pbrt::SerialTransport;
using pbrt::StopToken;

// Faults of the calls that only the serial transport makes.
inline constexpr int kNoBytes = -1;               // read returns 0.
inline constexpr std::size_t kSessionRead = 4096;  // Only reads of a session fail, not those of a handshake.
inline std::atomic<int> read_error{0}, read_faults{0}, reads_failed{0};
inline std::atomic<int> attributes_error{0}, lock_error{0};
inline std::atomic<bool> attributes_ignored{false};  // tcsetattr succeeds and changes nothing.

extern "C" {
ssize_t __real_read(int, void*, size_t);
int __real_tcsetattr(int, int, const termios*);
int __real_flock(int, int);

ssize_t __wrap_read(int fd, void* data, size_t size) {
    if (read_faults > 0 && size == kSessionRead && this_role() != Role::kOther) {
        --read_faults;
        ++reads_failed;
        if (read_error == kNoBytes) return 0;
        errno = read_error;
        return -1;
    }
    return __real_read(fd, data, size);
}
int __wrap_tcsetattr(int fd, int when, const termios* wanted) {
    if (const int error = attributes_error.exchange(0); error != 0) {
        errno = error;
        return -1;
    }
    return attributes_ignored ? 0 : __real_tcsetattr(fd, when, wanted);
}
int __wrap_flock(int fd, int operation) {
    if (const int error = lock_error.exchange(0); error != 0) {
        errno = error;
        return -1;
    }
    return __real_flock(fd, operation);
}
}

namespace {

constexpr std::uint64_t kMs = 1'000'000;
constexpr std::uint32_t kNonce = 0x1234ABCD;
// No recovery wait and no settling: the software device needs neither.
constexpr SerialTransport::Timing kFast{0, pbrt::kNever, 1000 * kMs, 0};

void sleep_ms(int ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }

pb_rt_config serial_config(const std::string& port) {
    auto config = defaults();
    config.transport = PB_RT_TRANSPORT_SERIAL;
    config.serial.port = port.c_str();
    config.serial.port_length = static_cast<std::uint32_t>(port.size());
    config.nonce = kNonce;
    return config;
}

pb_rt_config link_config(const std::string& port, std::uint32_t board, std::uint32_t baud) {
    auto config = serial_config(port);
    config.serial.board_profile = board;
    config.serial.baud = baud;
    CHECK(pbrt::validate(config) == 0);
    return config;
}

// One transport on one device, without the runtime around it.
struct Link {
    explicit Link(const std::string& port, const SerialTransport::Timing& timing = kFast, std::uint32_t board = 0,
                  std::uint32_t baud = 460800)
        : config(link_config(port, board, baud)), transport(config, timing) {}
    int establish(std::uint64_t timeout = 1000 * kMs) {
        return transport.establish(kNonce, timeout, pbrt::kNever, stop, peer);
    }
    void ready() {
        CHECK(transport.open(stop) == 0);
        CHECK(establish() == 0);
    }
    int request(std::uint32_t id) {
        std::uint8_t frame[pbrt::wire::kRequest];
        pbrt::wire::write_request(frame, kNonce, id);
        return transport.write(frame, now_ns() + 1000 * kMs, stop);
    }
    int read(std::uint64_t timeout_ns, std::size_t& count) {
        return transport.read(buffer, timeout_ns == pbrt::kNever ? timeout_ns : now_ns() + timeout_ns, stop, count);
    }
    pbrt::Config config;
    StopToken stop;
    SerialTransport transport;
    pbrt::Peer peer;
    std::array<std::uint8_t, kSessionRead> buffer{};
};

// Descriptors of this process that refer to path. A failed open of path can keep only such a
// descriptor, and no other thread opens the port, so the number is exact.
int referring(const std::string& path) {
    std::error_code error;
    const auto target = std::filesystem::canonical(path, error);
    if (error) return 0;
    int count = 0;
    for (const auto& entry : std::filesystem::directory_iterator("/proc/self/fd"))
        count += std::filesystem::read_symlink(entry.path(), error) == target;
    return count;
}

int open_result(const std::string& port) {
    Link link(port);
    const int before = descriptors(), on_port = referring(port);
    const int rc = link.transport.open(link.stop);
    // A2-T11: a failed open keeps no descriptor of the port, checked exactly, at once.
    if (rc != 0) CHECK(referring(port) == on_port);
    // Nor any other. The count is of the whole process, where another thread (a sanitizer's, the
    // device's) may hold a descriptor for a moment: in this sample, so a new one must last 2 s,
    // or in the first, so fewer now is no leak.
    if (rc != 0 && descriptors() > before) {
        for (int i = 0; i < 2000 && descriptors() > before; ++i) sleep_ms(1);
        if (descriptors() > before) {
            std::fprintf(stderr, "descriptors before the open: %d, now:\n", before);
            for (const auto& entry : std::filesystem::directory_iterator("/proc/self/fd")) {
                std::error_code error;
                std::fprintf(stderr, "  %s -> %s\n", entry.path().filename().c_str(),
                             std::filesystem::read_symlink(entry.path(), error).c_str());
            }
            CHECK(!"a failed open keeps nothing");
        }
    }
    return rc;
}

void open_failures() {
    PtyDevice device{DeviceOptions{}};
    CHECK(open_result("/dev/pb-no-such-port") == ENOENT);
    CHECK(open_result("/dev/null") == ENOTTY);
    CHECK(open_result("/dev/shm") == ENOTTY);
    for (const int error : {EACCES, EMFILE, ENFILE, ENXIO, EIO}) {
        open_error = error;
        CHECK(open_result(device.path()) == error);
    }
    if (::geteuid() != 0) {
        CHECK(::chmod(device.path().c_str(), 0) == 0);
        CHECK(open_result(device.path()) == EACCES);
        CHECK(::chmod(device.path().c_str(), 0600) == 0);
    }
    lock_error = EWOULDBLOCK;
    CHECK(open_result(device.path()) == EBUSY);
    lock_error = ENOLCK;
    CHECK(open_result(device.path()) == ENOLCK);
    attributes_error = EINVAL;  // The driver refuses the rate.
    CHECK(open_result(device.path()) == ENOTSUP);
    attributes_error = EIO;
    CHECK(open_result(device.path()) == EIO);
    attributes_error = EINTR;  // Tried again.
    CHECK(open_result(device.path()) == 0);
    {   // The port keeps other settings although tcsetattr reports success.
        const pbrt::Descriptor other(::open(device.path().c_str(), O_RDWR | O_NOCTTY | O_CLOEXEC));
        termios cooked{};
        CHECK(::tcgetattr(other.get(), &cooked) == 0);
        cooked.c_lflag |= ICANON | ECHO;
        CHECK(::tcsetattr(other.get(), TCSANOW, &cooked) == 0);
        attributes_ignored = true;
        CHECK(open_result(device.path()) == ENOTSUP);
        attributes_ignored = false;
    }
    {
        Link first(device.path()), second(device.path());
        CHECK(first.transport.open(first.stop) == 0);
        CHECK(second.transport.open(second.stop) == EBUSY);
        first.transport.close();
        first.transport.close();  // Harmless.
        CHECK(first.establish() == ENOTCONN);
        CHECK(second.transport.open(second.stop) == 0);
    }
    Link stopped(device.path());
    stopped.stop.signal();
    CHECK(stopped.transport.open(stopped.stop) == ECANCELED);
    CHECK(open_result(device.path()) == 0);
}

void handshakes() {
    for (const std::uint32_t baud : {460800u, 921600u}) {
        DeviceOptions options;
        options.boot_messages = 4;  // One of them is too long for a line.
        options.fragment = 5;
        options.boot = 0xCAFE0001;
        options.board = 3;
        PtyDevice device(options);
        Link link(device.path(), kFast, 3, baud);
        link.ready();
        CHECK(link.peer.boot_id == 0xCAFE0001 && link.transport.source_kind() == PB_SOURCE_SOFTWARE_FIXTURE);
        std::size_t count = 0;
        CHECK(link.request(1) == 0 && link.read(1000 * kMs, count) == 0 && count > 0);
        link.transport.close();
        const auto& report = device.stop();
        CHECK(report.handshakes == 1 && report.requests == 1 && report.wrong_settings == 0 && report.rejected == 0);
    }
    const auto result = [](const DeviceOptions& options, std::uint32_t board = 0, std::uint64_t handshake_ns = 60 * kMs) {
        PtyDevice device(options);
        auto timing = kFast;
        timing.handshake_ns = handshake_ns;
        Link link(device.path(), timing, board);
        CHECK(link.transport.open(link.stop) == 0);
        const auto begin = now_ns();
        const int rc = link.establish(1);
        CHECK(now_ns() - begin < 5000 * kMs);
        CHECK(rc != ETIMEDOUT || now_ns() - begin >= handshake_ns);
        return rc;
    };
    DeviceOptions options;
    CHECK(result(options, 0, 1000 * kMs) == 0);
    CHECK(result(options, 2, 1000 * kMs) == EPROTO);  // The device has board profile 1.
    options.bad_ack = true;
    CHECK(result(options) == ETIMEDOUT);
    options = {};
    options.silent = true;
    CHECK(result(options) == ETIMEDOUT);
    options = {};
    options.chatter = true;  // Endless wrong answers do not extend the deadline.
    CHECK(result(options) == ETIMEDOUT);
    {   // The session's end cuts the recovery wait short.
        PtyDevice device{DeviceOptions{}};
        auto timing = kFast;
        timing.recovery_ns = 80 * kMs;
        Link link(device.path(), timing);
        CHECK(link.transport.open(link.stop) == 0);
        const auto begin = now_ns();
        CHECK(link.transport.establish(1, 1, begin + 10 * kMs, link.stop, link.peer) == ETIMEDOUT);
        CHECK(now_ns() - begin >= 10 * kMs && device.stop().handshakes == 0);
    }
    {   // The wait lasts from the last write, and the session expires after the last read.
        PtyDevice device{DeviceOptions{}};
        auto timing = kFast;
        timing.recovery_ns = 80 * kMs;
        timing.renew_ns = 50 * kMs;
        Link link(device.path(), timing);
        const auto before = now_ns();
        CHECK(link.transport.open(link.stop) == 0);
        CHECK(link.establish() == 0 && now_ns() - before >= 80 * kMs);
        const bool expired = link.transport.expired(0);
        CHECK(!expired || now_ns() - before >= 130 * kMs);
        CHECK(link.transport.expired(now_ns() + 50 * kMs));
    }
    {   // The device goes away during the handshake.
        DeviceOptions silent;
        silent.silent = true;
        PtyDevice device(silent);
        Link link(device.path());
        CHECK(link.transport.open(link.stop) == 0);
        std::thread remover([&device] {
            sleep_ms(20);
            [[maybe_unused]] const auto& report = device.stop();
        });
        CHECK(link.establish(5000 * kMs) == EIO);
        remover.join();
    }
}

void read_faults_are_classified() {
    PtyDevice device{DeviceOptions{}};
    Link link(device.path());
    link.ready();
    std::size_t count = 0;
    std::uint32_t request = 0;
    const auto exchange = [&](int error, int times) {
        CHECK(link.request(++request) == 0);
        reads_failed = 0;
        read_error = error;
        read_faults = times;
        const int rc = link.read(5000 * kMs, count);
        read_faults = 0;
        // After a failure the reply is still there.
        CHECK(rc == 0 || (count == 0 && link.read(5000 * kMs, count) == 0));
        CHECK(count == pbrt::wire::kResponse);
        return rc;
    };
    CHECK(exchange(EINTR, 1) == 0 && exchange(EINTR, 3) == 0 && exchange(EAGAIN, 15) == 0);
    CHECK(reads_failed == 15);
    CHECK(exchange(EAGAIN, 1000) == EIO && reads_failed == 16);  // No endless loop on a wrong driver.
    for (const int error : {EIO, ENXIO, ENODEV, EBADF, ENOMEM}) CHECK(exchange(error, 1) == error && reads_failed == 1);
    CHECK(exchange(kNoBytes, 1) == EIO);
    CHECK(link.read(5 * kMs, count) == ETIMEDOUT && count == 0);

    // Something else in the process closes the descriptor.
    int found = -1;
    for (int fd = 3; fd < 1024 && found < 0; ++fd) {
        char target[64] = {};
        const auto length = ::readlink(("/proc/self/fd/" + std::to_string(fd)).c_str(), target, sizeof target - 1);
        if (length > 0 && device.path() == target && (::fcntl(fd, F_GETFL) & O_NONBLOCK) != 0) found = fd;
    }
    CHECK(found >= 0 && ::close(found) == 0);
    CHECK(link.read(1000 * kMs, count) == EBADF && link.request(++request) == EBADF);
}

void a_device_that_does_not_read() {
    DeviceOptions options;
    options.deaf = true;
    PtyDevice device(options);
    Link link(device.path());
    CHECK(link.transport.open(link.stop) == 0);
    const std::vector<std::uint8_t> data(1 << 20, 0x55);
    auto begin = now_ns();
    CHECK(link.transport.write(data, begin + 30 * kMs, link.stop) == ETIMEDOUT);
    CHECK(now_ns() - begin >= 30 * kMs && now_ns() - begin < 5000 * kMs);
    std::thread stopper([&link] {
        sleep_ms(20);
        link.stop.signal();
    });
    CHECK(link.transport.write(data, pbrt::kNever, link.stop) == ECANCELED);
    stopper.join();
    begin = now_ns();
    link.transport.close();  // Does not wait for the unsent bytes.
    CHECK(now_ns() - begin < 1000 * kMs);
}

// A stop during each kind of wait, and a stop and a hangup at the same time.
void cancellation(int rounds) {
    std::mt19937 random(7);
    int cancelled = 0, lost = 0;
    for (int round = 0; round < rounds; ++round) {
        DeviceOptions options;
        options.fragment = round % 3 == 0 ? 0 : 7;
        options.truncate_every = round % 4 == 1 ? 1 : 0;  // Waits with a partial frame.
        options.drop_every = round % 4 == 2 ? 1 : 0;
        options.silent = round % 8 == 7;                  // Waits for the acknowledgement.
        PtyDevice device(options);
        Link link(device.path());
        CHECK(link.transport.open(link.stop) == 0);
        const auto delay = std::chrono::microseconds(random() % 400);
        const bool hang_up = round % 2 == 1;
        std::atomic<bool> go{false};
        std::thread stopper([&] {
            while (!go) std::this_thread::yield();
            std::this_thread::sleep_for(delay);
            link.stop.signal();
            link.stop.signal();  // Repeated.
        });
        std::thread remover([&] {
            while (!go) std::this_thread::yield();
            std::this_thread::sleep_for(delay);
            if (hang_up) [[maybe_unused]] const auto& report = device.stop();
        });
        go = true;
        int rc = link.establish(20'000 * kMs);
        std::size_t count = 0;
        for (std::uint32_t id = 1; rc == 0; ++id) {
            rc = link.request(id);
            if (rc == 0) rc = link.read(pbrt::kNever, count);
        }
        CHECK(rc == ECANCELED || (hang_up && rc == EIO));
        ++(rc == ECANCELED ? cancelled : lost);
        stopper.join();
        remover.join();
        CHECK(link.request(1) == ECANCELED && link.read(0, count) == ECANCELED && count == 0);  // It stays stopped.
    }
    std::printf("   stops: %d cancelled, %d hung up first\n", cancelled, lost);
}

class Counter final : public pbrt::ExchangeSink {
public:
    void exchange_finished(const pbrt::Exchange& exchange) noexcept override {
        if (exchange.result == pbrt::Exchange::Result::kAccepted) ++accepted;
        else ++others;
        if (stop != nullptr && accepted == stop_after) stop->signal();
    }
    std::uint64_t accepted = 0, others = 0, stop_after = 0;
    StopToken* stop = nullptr;
};

// Timing for a device that ends an idle session after 400 ms instead of 2 s, in the same proportions.
DeviceOptions impatient() {
    DeviceOptions options;
    options.idle_ns = 400 * kMs;
    return options;
}
constexpr SerialTransport::Timing kImpatient{440 * kMs, 300 * kMs, 1000 * kMs, 0};

// Sessions one after the other on the same port, on several ports at once.
void repeated_sessions() {
    constexpr int kPorts = 8, kSessions = 6;
    std::vector<std::thread> ports;
    for (int port = 0; port < kPorts; ++port) {
        ports.emplace_back([] {
            PtyDevice device(impatient());
            for (int round = 0; round < kSessions; ++round) {
                Link link(device.path(), kImpatient);
                link.config.values.max_events = 20;
                pbrt::Session session(link.config, link.transport);
                link.ready();
                Counter sink;
                const bool stops = round % 3 == 2;
                if (stops) sink.stop = &link.stop, sink.stop_after = 5;
                const auto end = session.run(link.peer, link.stop, sink);
                CHECK(end.reason == static_cast<std::uint32_t>(stops ? PB_RT_REASON_NONE : PB_RT_REASON_EVENT_LIMIT));
                CHECK(sink.accepted == (stops ? 5 : 20) && sink.others == 0);
            }
            const auto& report = device.stop();
            CHECK(report.handshakes == kSessions && report.wrong_settings == 0);
        });
    }
    for (auto& port : ports) port.join();
}

// Renewal of a session that the device lets expire.
void renewals() {
    PtyDevice device(impatient());
    Link link(device.path(), kImpatient);
    link.config.values.max_events = 3;
    link.config.values.workload.kind = PB_RT_WORKLOAD_PERIODIC;
    link.config.values.workload.interval_ns = 1000 * kMs;
    CHECK(link.transport.open(link.stop) == 0);
    for (const bool limited : {false, true}) {
        if (limited) link.config.values.max_duration_ns = 1500 * kMs;  // The session's end wins over a renewal.
        pbrt::Session session(link.config, link.transport);
        CHECK(link.establish() == 0);
        Counter sink;
        const auto end = session.run(link.peer, link.stop, sink);
        CHECK(end.reason == static_cast<std::uint32_t>(limited ? PB_RT_REASON_DURATION_LIMIT : PB_RT_REASON_EVENT_LIMIT));
        CHECK(sink.accepted == (limited ? 2 : 3) && sink.others == 0);
    }
    const auto& report = device.stop();
    CHECK(report.handshakes == 5 && report.reused_nonces == 0);
}

// The whole runtime. Every start takes 2.3 s because of the firmware's rules, so these run at once.
struct Case {
    const char* name;
    DeviceOptions device;
    std::function<void(pb_rt_config&)> configure;
    std::function<void(pb_runtime*, PtyDevice&)> body;  // After create and before the final wait.
    std::uint32_t outcome, reason, error;
    std::function<void(const pb_rt_status_data&, const pb_rt_metrics_data&, const pbfix::DeviceReport&)> verify;
};

std::uint64_t samples_of(pb_runtime* runtime) { return status_of(runtime).samples; }

void run_case(const Case& c, const std::string& path) {
    PtyDevice device(c.device);
    auto config = serial_config(device.path());
    set_capture(config, path);
    config.capture.max_pending_records = 65536;
    config.sample_capacity = 65536;
    if (c.configure) c.configure(config);
    auto* runtime = create(config);
    c.body(runtime, device);
    CHECK(pb_rt_wait(runtime, kLong) == 0);
    const auto s = status_of(runtime);
    if (s.outcome != c.outcome || s.reason != c.reason || s.os_error != c.error) {
        std::fprintf(stderr, "%s: outcome %u, reason %u, error %u\n", c.name, s.outcome, s.reason, s.os_error);
        CHECK(!"the expected end");
    }
    pb_rt_metrics_data m;
    CHECK(pb_rt_metrics(runtime, &m, sizeof m) == 0);
    CHECK(m.responses == s.samples && m.requests == m.responses + m.timeouts + m.abandoned);
    const bool ran = has_event(runtime, PB_RT_EVENT_RUNNING);
    CHECK(ran == exists(path) && ran == (s.capture_state != PB_RT_CAPTURE_NONE));
    CHECK(!ran || s.outcome == PB_RT_CANCELLED || s.capture_written == s.capture_offered);
    CHECK(pb_rt_destroy(runtime) == 0);
    const auto& report = device.stop();
    CHECK(report.wrong_settings == 0 && report.rejected == 0 && report.requests <= m.requests);
    if (c.verify) c.verify(s, m, report);
    ::unlink(path.c_str());
}

void start(pb_runtime* runtime, PtyDevice&) { CHECK(pb_rt_start(runtime) == 0); }
void start_fails(pb_runtime* runtime, PtyDevice&) { CHECK(pb_rt_start(runtime) == EIO); }

// Stops a start that is waiting, ms after it began.
std::function<void(pb_runtime*, PtyDevice&)> stop_start_after(int ms) {
    return [ms](pb_runtime* runtime, PtyDevice&) {
        std::atomic<std::uint64_t> asked{0};
        std::thread stopper([&asked, runtime, ms] {
            sleep_ms(ms);
            asked = now_ns();
            CHECK(pb_rt_request_stop(runtime, 0) == 0);
        });
        CHECK(pb_rt_start(runtime) == ECANCELED);
        CHECK(now_ns() - asked < 500 * kMs);  // Not the end of the wait.
        stopper.join();
    };
}

std::vector<Case> cases() {
    std::vector<Case> all;
    all.push_back({"complete", {}, [](auto& c) { c.max_events = 3000; }, start, PB_RT_COMPLETE, PB_RT_REASON_EVENT_LIMIT, 0,
                   [](const auto& s, const auto& m, const auto& d) {
                       CHECK(s.samples == 3000 && m.timeouts == 0 && d.requests == 3000 && m.bytes_rx == d.replies * 34);
                       CHECK(m.bytes_tx == 3000 * 14 && s.capture_written == 3001);
                   }});
    DeviceOptions options;
    options.first_sequence = 0xFFFFFFF0;  // Across the wrap, without a gap.
    options.fragment = 9;
    all.push_back({"wrap", options, [](auto& c) { c.max_events = 100, c.serial.baud = 921600, c.serial.device_seed = 9; }, start,
                   PB_RT_COMPLETE, PB_RT_REASON_EVENT_LIMIT, 0,
                   [](const auto& s, const auto& m, const auto&) { CHECK(s.samples == 100 && m.sequence_gaps == 0); }});
    all.push_back({"stop in the recovery wait", {}, {}, stop_start_after(200), PB_RT_CANCELLED, PB_RT_REASON_STOP, 0,
                   [](const auto&, const auto&, const auto& d) { CHECK(d.handshakes == 0); }});
    options = {};
    options.silent = true;
    all.push_back({"stop in the handshake", options, {}, stop_start_after(2500), PB_RT_CANCELLED, PB_RT_REASON_STOP, 0,
                   [](const auto&, const auto&, const auto& d) { CHECK(d.handshakes == 1); }});
    all.push_back({"no answer", options, {}, start_fails, PB_RT_FAILED, PB_RT_REASON_HANDSHAKE_FAILED, ETIMEDOUT, {}});
    all.push_back({"another board", {}, [](auto& c) { c.serial.board_profile = 5; }, start_fails, PB_RT_FAILED,
                   PB_RT_REASON_HANDSHAKE_FAILED, EPROTO, {}});
    for (const bool cancel : {false, true})
        all.push_back({cancel ? "cancel in traffic" : "stop in traffic", {}, {}, [cancel](pb_runtime* r, PtyDevice& d) {
                           start(r, d);
                           until([r] { return samples_of(r) >= 500; });
                           for (int i = 0; i < 3; ++i) CHECK(pb_rt_request_stop(r, cancel) == 0);
                       }, static_cast<std::uint32_t>(cancel ? PB_RT_CANCELLED : PB_RT_COMPLETE),
                       static_cast<std::uint32_t>(cancel ? PB_RT_REASON_CANCEL : PB_RT_REASON_STOP), 0,
                       [](const auto& s, const auto& m, const auto&) { CHECK(s.samples >= 500 && m.abandoned <= 1); }});
    options = {};
    options.truncate_every = 11;
    all.push_back({"stop in a partial frame", options, [](auto& c) { c.response_timeout_ns = pbrt::kHour; },
                   [](pb_runtime* r, PtyDevice& d) {
                       start(r, d);
                       until([r] { return samples_of(r) == 10; });
                       sleep_ms(200);
                       CHECK(samples_of(r) == 10 && pb_rt_request_stop(r, 0) == 0);
                   }, PB_RT_COMPLETE, PB_RT_REASON_STOP, 0,
                   [](const auto& s, const auto& m, const auto&) {
                       CHECK(s.samples == 10 && m.abandoned == 1 && m.bytes_rx == 10 * 34 + 17);
                   }});
    options = {};
    options.hangup_after = 40;
    for (const bool half : {false, true}) {
        options.hangup_half_way = half;
        all.push_back({half ? "hangup in a frame" : "hangup", options, {}, start, PB_RT_FAILED, PB_RT_REASON_LINK_LOST, EIO,
                       [](const auto& s, const auto& m, const auto&) {
                           CHECK(s.samples == 40 && m.abandoned == 1 && s.capture_written == 41);
                       }});
    }
    options = {};
    options.reboot_every = 25;  // The new boot does not know the session: three silent requests.
    all.push_back({"device restart", options, [](auto& c) { c.response_timeout_ns = 200 * kMs; }, start, PB_RT_FAILED,
                   PB_RT_REASON_LINK_LOST, ETIMEDOUT,
                   [](const auto& s, const auto& m, const auto&) { CHECK(s.samples == 25 && m.timeouts == 3); }});
    all.push_back({"renewal", {}, [](auto& c) {
                       c.max_events = 3;
                       c.workload.kind = PB_RT_WORKLOAD_PERIODIC;
                       c.workload.interval_ns = 2500 * kMs;
                   }, start, PB_RT_COMPLETE, PB_RT_REASON_EVENT_LIMIT, 0,
                   [](const auto& s, const auto& m, const auto& d) {
                       CHECK(s.samples == 3 && m.timeouts == 0 && d.handshakes == 3);
                   }});
    all.push_back({"hangup in an idle wait", {}, [](auto& c) {
                       c.workload.kind = PB_RT_WORKLOAD_PERIODIC;
                       c.workload.interval_ns = 1000 * kMs;
                   }, [](pb_runtime* r, PtyDevice& d) {
                       start(r, d);
                       until([r] { return samples_of(r) == 1; });
                       [[maybe_unused]] const auto& report = d.stop();  // Noticed at the next request.
                   }, PB_RT_FAILED, PB_RT_REASON_LINK_LOST, EIO, {}});
    all.push_back({"stop and hangup together", {}, {}, [](pb_runtime* r, PtyDevice& d) {
                       start(r, d);
                       until([r] { return samples_of(r) >= 100; });
                       CHECK(pb_rt_request_stop(r, 0) == 0);  // Asked first, so it is the reason.
                       [[maybe_unused]] const auto& report = d.stop();
                   }, PB_RT_COMPLETE, PB_RT_REASON_STOP, 0, {}});
    all.push_back({"time limit", {}, [](auto& c) { c.max_duration_ns = 100 * kMs; }, start, PB_RT_COMPLETE,
                   PB_RT_REASON_DURATION_LIMIT, 0, {}});
    all.push_back({"port in use", {}, {}, [](pb_runtime* r, PtyDevice& d) {
                       const pbrt::Descriptor other(::open(d.path().c_str(), O_RDWR | O_NOCTTY | O_CLOEXEC));
                       CHECK(::flock(other.get(), LOCK_EX | LOCK_NB) == 0);  // As pyserial does.
                       CHECK(pb_rt_start(r) == EIO);
                   }, PB_RT_FAILED, PB_RT_REASON_OPEN_FAILED, EBUSY, {}});
    return all;
}

void runtime_sessions() {
    const auto all = cases();
    std::vector<std::string> paths;
    for (std::size_t i = 0; i < all.size(); ++i) paths.push_back(new_path());
    std::vector<std::thread> running;
    for (std::size_t i = 0; i < all.size(); ++i) running.emplace_back([&, i] { run_case(all[i], paths[i]); });
    for (auto& thread : running) thread.join();
    std::printf("   %zu sessions of the whole runtime\n", all.size());
}

void allocation_budget() {
    PtyDevice device{DeviceOptions{}};
    auto config = serial_config(device.path());
    config.max_events = 5000;
    config.sample_capacity = 5000;
    acquire_allocations = 0;
    auto* runtime = create(config);
    CHECK(pb_rt_start(runtime) == 0 && pb_rt_wait(runtime, kLong) == 0);
    CHECK(status_of(runtime).samples == 5000 && pb_rt_destroy(runtime) == 0);
    std::printf("   allocations on the acquisition thread in a session of 5000 samples: %ld\n", acquire_allocations.load());
    CHECK(acquire_allocations == 0);  // Opening, the handshake and closing included.
}

// The rest prints what the transport delivered, for the comparison with Python.
constexpr char kHex[] = "0123456789abcdef";
std::string hex(std::span<const std::uint8_t> data) {
    std::string out;
    out.reserve(2 * data.size());
    for (const auto byte : data) out += kHex[byte >> 4], out += kHex[byte & 15];
    return out;
}
template <class... Values>
std::string list(Values... values) {
    std::string out = "[";
    ((out += std::to_string(values), out += ','), ...);
    out.back() = ']';
    return out;
}

// Passes every call on and keeps the data, with the boundaries the kernel gave the reads.
class Recorder final : public pbrt::Transport, public pbrt::ExchangeSink {
public:
    explicit Recorder(SerialTransport& link) : link_(link) {}
    int open(const StopToken& stop) noexcept override { return link_.open(stop); }
    int establish(std::uint32_t nonce, std::uint64_t timeout, std::uint64_t end, const StopToken& stop,
                  pbrt::Peer& peer) noexcept override {
        return link_.establish(nonce, timeout, end, stop, peer);
    }
    bool expired(std::uint64_t at) const noexcept override { return link_.expired(at); }
    int write(std::span<const std::uint8_t> data, std::uint64_t deadline, const StopToken& stop) noexcept override {
        request_ = hex(data);
        return link_.write(data, deadline, stop);
    }
    int read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
             std::size_t& count) noexcept override {
        const int rc = link_.read(buffer, deadline, stop, count);
        if (rc == 0) chunks_ += (chunks_.empty() ? "\"" : ",\"") + hex(buffer.first(count)) + '"';
        return rc;
    }
    void close() noexcept override { link_.close(); }
    std::uint32_t source_kind() const noexcept override { return link_.source_kind(); }
    const char* source() const noexcept override { return link_.source(); }

    void exchange_finished(const pbrt::Exchange& e) noexcept override {
        const auto& s = e.sample;
        const auto real = [](double value) { return std::bit_cast<std::uint64_t>(value); };
        out += (out.empty() ? "" : ",") + std::string("{\"q\":\"") + request_ + "\",\"c\":[" + chunks_ + "],\"r\":" +
               std::to_string(static_cast<int>(e.result)) + ",\"n\":" +
               list(e.format_errors, e.crc_errors, e.parser_overflows, e.stale, e.duplicate, e.out_of_order, e.sequence_gap,
                    e.boot_changes, e.reads, e.bytes_rx, e.bytes_tx) +
               ",\"s\":" +
               list(s.flags, real(s.mean_pct), real(s.std_pct), real(s.z), s.movement_ppm, s.symbol, s.decision, s.history_n,
                    s.request_id, s.nonce, s.sequence, s.sequence_gap, s.boot_id, s.device_us, s.source_kind) +
               "}";
        request_.clear();
        chunks_.clear();
    }
    std::string out;

private:
    SerialTransport& link_;
    std::string request_, chunks_;
};

void print_session(const std::string& name, DeviceOptions options, std::uint32_t nonce, std::uint32_t events,
                   std::uint64_t timeout_ns) {
    options.record = true;
    PtyDevice device(options);
    Link link(device.path());
    auto& c = link.config.values;
    c.nonce = nonce;
    c.max_events = events;
    c.response_timeout_ns = timeout_ns;
    Recorder recorder(link.transport);
    pbrt::Session session(link.config, recorder);
    CHECK(recorder.open(link.stop) == 0);
    CHECK(recorder.establish(nonce, 5000 * kMs, pbrt::kNever, link.stop, link.peer) == 0);
    const auto end = session.run(link.peer, link.stop, recorder);
    recorder.close();
    const auto& report = device.stop();
    std::printf("{\"name\":\"%s\",\"nonce\":%u,\"boot\":%u,\"reason\":%u,\"os_error\":%d,\"requests\":%llu,"
                "\"wrong_settings\":%llu,\"written\":\"%s\",\"exchanges\":[%s]}\n",
                name.c_str(), nonce, link.peer.boot_id, end.reason, end.os_error,
                static_cast<unsigned long long>(report.requests), static_cast<unsigned long long>(report.wrong_settings),
                hex(report.written).c_str(), recorder.out.c_str());
}

void differential(std::uint32_t seed) {
    std::mt19937 random(seed);
    const auto below = [&random](unsigned n) { return static_cast<std::uint32_t>(random() % n); };
    const auto chance = [&below](unsigned percent) { return below(100) < percent; };
    const auto often = [&](unsigned percent) -> std::uint64_t { return chance(percent) ? 2 + below(12) : 0; };
    const auto seldom = [&](unsigned percent) -> std::uint64_t { return chance(percent) ? 9 + below(12) : 0; };
    DeviceOptions o;
    o.seed = 1 + below(0x7fffffff);
    o.boot = static_cast<std::uint32_t>(random());
    if (chance(20)) o.first_sequence = 0xFFFFFFFF - below(40);
    if (chance(70)) o.fragment = 1 + below(80);
    if (chance(30)) o.fragment_gap_ns = below(40'000);
    o.corrupt_every = seldom(15);  // These cost the response timeout.
    o.drop_every = seldom(10);
    o.truncate_every = seldom(15);
    o.repeat_sequence_every = seldom(15);
    o.noise_every = often(35);
    if (chance(5)) o.noise_bytes = 9000;  // Longer than one read.
    o.bad_field_every = often(25);
    o.wrong_type_every = often(25);
    o.stale_every = often(25);
    o.old_sequence_every = often(20);
    o.foreign_boot_every = often(20);
    o.duplicate_every = often(30);
    o.skip_sequence_every = often(20);
    o.flip_bits = chance(20);
    if (chance(10)) o.hangup_after = 1 + below(30);
    o.hangup_half_way = chance(50);
    if (chance(5)) o.reboot_every = 10 + below(20);
    const auto nonce = 1 + below(0xfffffffe), events = 20 + below(30);
    print_session("seed " + std::to_string(seed), o, nonce, events, 25 * kMs);
}

void acknowledgements() {
    const auto digit = [](char c) { return static_cast<int>(std::strchr(kHex, c) - kHex); };
    for (std::string line; std::getline(std::cin, line);) {
        DeviceOptions options;
        options.boot = 0xFFFFFFFF;  // Of the correct acknowledgement that follows each case.
        for (std::size_t i = 0; i + 1 < line.size(); i += 2)
            options.before_ack += static_cast<char>(digit(line[i]) << 4 | digit(line[i + 1]));
        PtyDevice device(options);
        Link link(device.path());
        CHECK(link.transport.open(link.stop) == 0 && link.establish(5000 * kMs) == 0);
        std::printf("%u\n", link.peer.boot_id);
    }
}

}  // namespace

int main(int argc, char** argv) {
    role = Role::kHost;
    CHECK(argc >= 2);
    const std::string mode = argv[1];
    if (mode == "--differential") {
        CHECK(argc == 4);
        for (int i = 0; i < std::atoi(argv[3]); ++i) differential(static_cast<std::uint32_t>(std::atoi(argv[2]) + i));
        return 0;
    }
    if (mode == "--splits" || mode == "--flips") {
        DeviceOptions options;
        options.split_positions = mode == "--splits";
        options.flip_bits = mode == "--flips";
        options.fragment_gap_ns = options.split_positions ? kMs : 0;
        print_session(mode.substr(2), options, kNonce, options.flip_bits ? 272 : 99, 5000 * kMs);
        return 0;
    }
    if (mode == "--acks") return acknowledgements(), 0;
    directory = mode;
    std::thread([] {}).join();  // A sanitizer starts its own thread with the first one.
    const int rounds = argc > 2 ? std::atoi(argv[2]) : 200;
    balanced("open failures", open_failures);
    balanced("handshakes", handshakes);
    balanced("read faults are classified", read_faults_are_classified);
    balanced("a device that does not read", a_device_that_does_not_read);
    balanced("cancellation", [rounds] { cancellation(rounds); });
    balanced("repeated sessions", repeated_sessions);
    balanced("renewals", renewals);
    balanced("runtime sessions", runtime_sessions);
    balanced("allocation budget", allocation_budget);
    std::puts("serial check: all checks passed");
    return 0;
}
