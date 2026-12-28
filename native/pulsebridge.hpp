// PulseBridge C++20 SDK (V8.5 stage A6): one header over the C ABI of pb_runtime.h.
//
//     pulsebridge::Config config;
//     config.serial("/dev/ttyUSB0");
//     pulsebridge::Session session(config);
//     session.start();
//     std::array<pulsebridge::Sample, 64> buffer;
//     while (auto batch = session.read(buffer)) { for (const auto& s : batch.samples) ...; }
//
// Link with libpulsebridge_runtime. No other library and no Python is needed.
//
// Errors: what a program must expect is a result (a timeout, the end of the session, a
// writer that is not finished). What it cannot continue from is an exception: SessionError
// from start(), std::system_error for every other refused call. try_start() does not throw.
//
// Ownership: a Session is moved, never copied, and owns its runtime. Its destructor cancels
// the session and waits up to five seconds. If a disk still blocks the runtime then, it is
// left allocated: freeing it would be undefined behaviour. Call stop() and wait() first to
// keep everything that was recorded. A moved-from Session may only be destroyed or assigned.
//
// Threads: every member function may be called from any thread, except the destructor and
// a move. To end a session that other threads use: call close(), join those threads, then
// destroy it. After close() no call of theirs waits any more. Destroying a Session while
// another thread is in one of its functions is undefined behaviour, as for every C++ object.
// Do not use a Session in a child process after fork.
#ifndef PULSEBRIDGE_HPP
#define PULSEBRIDGE_HPP
#include <cerrno>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

#include "pb_runtime.h"

namespace pulsebridge {

using Sample = pb_rt_sample;
using Status = pb_rt_status_data;
using Metrics = pb_rt_metrics_data;
using Observation = pb_rt_observation;
using CaptureStatus = pb_status;
using Event = pb_rt_event;
using Duration = std::chrono::nanoseconds;

// As a timeout: no limit. A negative timeout, such as one from a deadline that passed, does not wait.
inline constexpr Duration forever = Duration::max();

// The public name of a code, such as name(PB_RT_NAME_SYMBOL, sample.symbol).
[[nodiscard]] inline std::string_view name(std::uint32_t kind, std::uint32_t code) noexcept {
    const char* text = pb_rt_name(kind, code);
    return text == nullptr ? std::string_view("unknown") : std::string_view(text);
}

[[nodiscard]] inline std::string_view software_version() noexcept { return pb_rt_software_version(); }
[[nodiscard]] inline std::uint64_t capabilities() noexcept { return pb_rt_capabilities(); }

// start() failed. code() has the system error, reason() a PB_RT_REASON_* value.
class SessionError : public std::system_error {
public:
    SessionError(int error, std::uint32_t reason)
        : std::system_error(error, std::generic_category(), std::string(name(PB_RT_NAME_REASON, reason))), reason_(reason) {}
    [[nodiscard]] std::uint32_t reason() const noexcept { return reason_; }

private:
    std::uint32_t reason_;
};

namespace detail {

inline void check(int error, const char* what) {
    if (error != 0) throw std::system_error(error, std::generic_category(), what);
}

// A duration of a configuration. The runtime does not refuse every large value, so a negative
// one must not become one.
inline std::uint64_t unsigned_ns(Duration d) {
    if (d.count() < 0) throw std::system_error(EINVAL, std::generic_category(), "negative duration");
    return static_cast<std::uint64_t>(d.count());
}

// In the ABI every negative timeout means no limit.
constexpr std::int64_t timeout_ns(Duration d) noexcept { return d == forever ? -1 : d.count() < 0 ? 0 : d.count(); }

// Before any other call: the sizes of the structures belong to the ABI version.
inline pb_rt_config defaults() {
    if (pb_rt_abi_version() != PB_RT_ABI_VERSION)
        throw std::system_error(ENOTSUP, std::generic_category(), "libpulsebridge_runtime has another ABI version");
    pb_rt_config config;
    check(pb_rt_config_init(&config, sizeof config), "pb_rt_config_init");
    return config;
}

inline std::uint32_t length(const std::string& text) {
    if (text.size() > std::numeric_limits<std::uint32_t>::max()) throw std::system_error(ENAMETOOLONG, std::generic_category());
    return static_cast<std::uint32_t>(text.size());
}

}  // namespace detail

// One capture file. Limits that are not named here are set through native.
struct Capture {
    explicit Capture(std::string file) : path(std::move(file)), native(detail::defaults().capture) {}
    Capture& immediate() noexcept { return native.wake_policy = PB_WAKE_IMMEDIATE, *this; }
    Capture& batch(std::uint32_t records) noexcept {
        return native.wake_policy = PB_WAKE_BATCH, native.wake_max_batch = records, *this;
    }
    Capture& fsync(bool on = true) noexcept { return native.fsync = on, *this; }

    std::string path;  // A new file. An existing one is never replaced.
    pb_rt_capture native;

    // Valid while this object is alive and unchanged.
    [[nodiscard]] pb_rt_capture view() const {
        pb_rt_capture out = native;
        out.path = path.c_str();
        out.path_length = detail::length(path);
        return out;
    }
};

// What to run. The default is the software device without a pause. Its samples come from a
// fixture and are never measurements. Settings without a function are set through native.
class Config {
public:
    Config() : native(detail::defaults()) {}

    Config& serial(std::string port, std::uint32_t baud = 460800, std::uint32_t board_profile = 0) {
        port_ = std::move(port);
        native.transport = PB_RT_TRANSPORT_SERIAL;
        native.serial.baud = baud;
        native.serial.board_profile = board_profile;
        return *this;
    }
    Config& software_device(std::uint32_t seed = 0, Duration reply_delay = {}) {
        native.synthetic.reply_delay_ns = detail::unsigned_ns(reply_delay);
        native.synthetic.seed = seed;
        native.transport = PB_RT_TRANSPORT_SYNTHETIC;
        return *this;
    }
    Config& every(Duration interval) {  // One request per interval.
        const auto interval_ns = detail::unsigned_ns(interval);
        native.workload = {};
        native.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        native.workload.interval_ns = interval_ns;
        return *this;
    }
    Config& max_events(std::uint64_t count) noexcept { return native.max_events = count, *this; }
    Config& max_duration(Duration limit) { return native.max_duration_ns = detail::unsigned_ns(limit), *this; }
    Config& response_timeout(Duration limit) {
        return native.response_timeout_ns = detail::unsigned_ns(limit), *this;
    }
    Config& queue(std::uint32_t samples) noexcept { return native.sample_capacity = samples, *this; }
    Config& capture(Capture value) { return capture_ = std::move(value), *this; }  // From the first sample on.

    pb_rt_config native;

    // Valid while this object is alive and unchanged.
    [[nodiscard]] pb_rt_config view() const {
        pb_rt_config out = native;
        if (!port_.empty()) {
            out.serial.port = port_.c_str();
            out.serial.port_length = detail::length(port_);
        }
        if (capture_) out.capture = capture_->view();
        return out;
    }

private:
    std::string port_;
    std::optional<Capture> capture_;
};

enum class ReadState {
    ready,    // samples has at least one sample
    timeout,  // none came in time; the session goes on
    ended     // none is left and none will come
};

struct Batch {
    std::span<const Sample> samples;  // The filled part of the caller's buffer.
    ReadState state = ReadState::ended;
    explicit operator bool() const noexcept { return state != ReadState::ended; }
};

class Session {
public:
    // Checks the config and reserves memory. Opens nothing.
    explicit Session(const Config& config) {
        const pb_rt_config view = config.view();
        pb_runtime* runtime = nullptr;
        detail::check(pb_rt_create(&view, sizeof view, &runtime), "invalid session configuration");
        runtime_.reset(runtime);
    }

    // Opens the link and shakes hands: about 2.4 s with a serial port.
    void start() {
        const int error = try_start();
        if (error == 0) return;
        if (error == EIO || error == ECANCELED) {
            const Status s = status();
            throw SessionError(s.os_error != 0 ? static_cast<int>(s.os_error) : error, s.reason);
        }
        detail::check(error, "pb_rt_start");
    }
    // 0, or the error of pb_rt_start. status() has the reason.
    [[nodiscard]] int try_start() noexcept { return pb_rt_start(runtime_.get()); }

    // Fills the front of buffer, after waiting for wanted samples. When the time passes with
    // fewer, it returns those.
    [[nodiscard]] Batch read(std::span<Sample> buffer, Duration timeout = forever, std::uint32_t wanted = 1) {
        constexpr std::size_t limit = std::numeric_limits<std::uint32_t>::max();
        std::uint32_t count = 0;
        const int error = pb_rt_read_batch(runtime_.get(), buffer.data(), sizeof(Sample),
                                           static_cast<std::uint32_t>(buffer.size() < limit ? buffer.size() : limit),
                                           wanted, detail::timeout_ns(timeout), &count);
        if (error == ETIMEDOUT) return {{}, ReadState::timeout};
        if (error == ENODATA) return {{}, ReadState::ended};
        detail::check(error, "pb_rt_read_batch");
        return {buffer.first(count), ReadState::ready};
    }

    // stop keeps queued samples and finishes the capture. cancel discards both and counts them.
    // Neither waits.
    void stop() noexcept { pb_rt_request_stop(runtime_.get(), 0); }
    void cancel() noexcept { pb_rt_request_stop(runtime_.get(), 1); }

    // Cancels the session and waits until it has ended, whether it was started, is starting or
    // was never started. From then on start is refused (EPERM) and read and wait return at once.
    // Any thread may call it, also several and more than once. False: the time passed first, which
    // only a blocked disk or device can cause; the destructor would have to leave the runtime allocated.
    [[nodiscard]] bool close(Duration timeout = std::chrono::seconds(5)) noexcept {
        cancel();
        return pb_rt_wait(runtime_.get(), detail::timeout_ns(timeout)) != ETIMEDOUT;
    }

    // Whether the session has ended. It does not end by itself without a limit or a stop.
    [[nodiscard]] bool wait(Duration timeout = forever) { return ended(pb_rt_wait(runtime_.get(), detail::timeout_ns(timeout)), "pb_rt_wait"); }

    // One capture at a time, while the session runs. Acquisition never waits for the disk.
    void start_capture(const Capture& capture) {
        const pb_rt_capture view = capture.view();
        detail::check(pb_rt_capture_start(runtime_.get(), &view, sizeof view), "pb_rt_capture_start");
    }
    void stop_capture() { detail::check(pb_rt_capture_stop(runtime_.get(), 0), "pb_rt_capture_stop"); }
    void cancel_capture() { detail::check(pb_rt_capture_stop(runtime_.get(), 1), "pb_rt_capture_stop"); }
    // Whether the writer has ended and the file is closed.
    [[nodiscard]] bool wait_capture(Duration timeout = forever) {
        return ended(pb_rt_capture_wait(runtime_.get(), detail::timeout_ns(timeout)), "pb_rt_capture_wait");
    }

    [[nodiscard]] Status status() const { return copy<Status>(pb_rt_status, "pb_rt_status"); }
    [[nodiscard]] Metrics metrics() const { return copy<Metrics>(pb_rt_metrics, "pb_rt_metrics"); }
    [[nodiscard]] Observation observe() const { return copy<Observation>(pb_rt_observe, "pb_rt_observe"); }
    [[nodiscard]] CaptureStatus capture_status() const { return copy<CaptureStatus>(pb_rt_capture_status, "pb_rt_capture_status"); }
    // The events after a sequence number, oldest first. The runtime keeps the newest 64.
    [[nodiscard]] std::vector<Event> events(std::uint64_t after = 0) const {
        std::vector<Event> out(PB_RT_EVENT_CAPACITY);
        std::uint32_t count = 0;
        detail::check(pb_rt_events(runtime_.get(), after, out.data(), sizeof(Event), PB_RT_EVENT_CAPACITY, &count), "pb_rt_events");
        out.resize(count);
        return out;
    }

    // For functions of the C ABI that this class does not have. The Session keeps ownership.
    [[nodiscard]] pb_runtime* native_handle() const noexcept { return runtime_.get(); }

private:
    struct End {
        void operator()(pb_runtime* runtime) const noexcept {
            if (pb_rt_destroy(runtime) == 0) return;  // Never started, or already ended.
            pb_rt_request_stop(runtime, 1);
            if (pb_rt_wait(runtime, std::chrono::nanoseconds(std::chrono::seconds(5)).count()) == 0) pb_rt_destroy(runtime);
        }
    };
    static bool ended(int error, const char* what) {
        if (error == ETIMEDOUT) return false;
        detail::check(error, what);
        return true;
    }
    template <class T, class Function>
    [[nodiscard]] T copy(Function function, const char* what) const {
        T out;
        detail::check(function(runtime_.get(), &out, sizeof out), what);
        return out;
    }
    std::unique_ptr<pb_runtime, End> runtime_;
};

}  // namespace pulsebridge
#endif
