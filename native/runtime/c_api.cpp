// The C boundary: argument checks, exceptions to codes, and the names of the codes.
#include <cerrno>
#include <new>
#include <system_error>

#include "../pb_runtime.h"
#include "runtime.h"

struct pb_runtime {
    explicit pb_runtime(const pb_rt_config& config) : runtime(config) {}
    pbrt::Runtime runtime;
};

namespace {

constexpr const char* kStates[] = {"created", "running", "stopping", "finalizing", "terminal"};
constexpr const char* kOutcomes[] = {"none", "complete", "cancelled", "failed", "incomplete"};
constexpr const char* kReasons[] = {"none", "stop", "cancel", "event_limit", "duration_limit", "workload_end",
                                    "open_failed", "handshake_failed", "link_lost", "capture_start_failed",
                                    "thread_failed", "out_of_memory", "internal"};
constexpr const char* kCaptureStates[] = {"none", "recording", "stopping", "complete", "cancelled", "failed",
                                          "incomplete"};
constexpr const char* kCaptureErrors[] = {"none", "counter_limit", "duration_limit", "invalid_record", "record_limit",
                                          "queue_limit", "byte_limit", "file_limit", "write_failed", "flush_failed",
                                          "sync_failed", "close_failed", "drain_timeout", "cleanup_timeout"};
constexpr const char* kEvents[] = {nullptr, "created", "link_open", "link_ready", "capture_started", "running",
                                   "stop_requested", "cancel_requested", "first_timeout", "first_drop",
                                   "capture_ended", "stopping", "link_closed", "finalizing", "terminal"};
constexpr const char* kSymbols[] = {"RELIANCE", "TCS", "INFY", "HDFCBANK", "ITC", "LT"};
constexpr const char* kDecisions[] = {"WARMUP", "STAY", "BUY", "SELL"};

template <std::size_t N>
const char* name(const char* const (&names)[N], std::uint32_t code) noexcept {
    return code < N ? names[code] : nullptr;
}

}  // namespace

uint32_t pb_rt_abi_version(void) noexcept { return PB_RT_ABI_VERSION; }
uint64_t pb_rt_capabilities(void) noexcept { return pbrt::kCapabilities; }
const char* pb_rt_software_version(void) noexcept { return PB_SOFTWARE_VERSION; }

int pb_rt_config_init(pb_rt_config* config, size_t size) noexcept {
    if (config == nullptr || size != sizeof *config) return EINVAL;
    pbrt::set_defaults(*config);
    return 0;
}

int pb_rt_create(const pb_rt_config* config, size_t size, pb_runtime** out) noexcept {
    if (out == nullptr) return EINVAL;
    *out = nullptr;
    if (config == nullptr || size != sizeof *config) return EINVAL;
    if (const int rc = pbrt::validate(*config); rc != 0) return rc;
    try {
        *out = new pb_runtime(*config);
        return 0;
    } catch (const std::system_error& e) {
        return e.code().value();
    } catch (...) {
        return ENOMEM;
    }
}

int pb_rt_start(pb_runtime* runtime) noexcept { return runtime == nullptr ? EINVAL : runtime->runtime.start(); }

int pb_rt_request_stop(pb_runtime* runtime, int cancel) noexcept {
    if (runtime == nullptr) return EINVAL;
    runtime->runtime.request_stop(cancel != 0);
    return 0;
}

int pb_rt_wait(pb_runtime* runtime, int64_t timeout_ns) noexcept {
    return runtime == nullptr ? EINVAL : runtime->runtime.wait(timeout_ns);
}

int pb_rt_status(pb_runtime* runtime, pb_rt_status_data* out, size_t size) noexcept {
    if (runtime == nullptr || out == nullptr || size != sizeof *out) return EINVAL;
    runtime->runtime.status(*out);
    return 0;
}

int pb_rt_metrics(pb_runtime* runtime, pb_rt_metrics_data* out, size_t size) noexcept {
    if (runtime == nullptr || out == nullptr || size != sizeof *out) return EINVAL;
    runtime->runtime.metrics(*out);
    return 0;
}

int pb_rt_observe(pb_runtime* runtime, pb_rt_observation* out, size_t size) noexcept {
    if (runtime == nullptr || out == nullptr || size != sizeof *out) return EINVAL;
    runtime->runtime.observe(*out);
    return 0;
}

int pb_rt_read(pb_runtime* runtime, pb_rt_sample* out, size_t size, uint32_t capacity, int64_t timeout_ns,
               uint32_t* count) noexcept {
    if (count == nullptr) return EINVAL;
    *count = 0;
    if (runtime == nullptr || out == nullptr || size != sizeof *out || capacity == 0) return EINVAL;
    return runtime->runtime.read(out, capacity, 1, timeout_ns, *count);
}

int pb_rt_read_batch(pb_runtime* runtime, pb_rt_sample* out, size_t size, uint32_t capacity, uint32_t wanted,
                     int64_t timeout_ns, uint32_t* count) noexcept {
    if (count == nullptr) return EINVAL;
    *count = 0;
    if (runtime == nullptr || out == nullptr || size != sizeof *out || wanted == 0 || wanted > capacity) return EINVAL;
    return runtime->runtime.read(out, capacity, wanted, timeout_ns, *count);
}

int pb_rt_capture_start(pb_runtime* runtime, const pb_rt_capture* capture, size_t size) noexcept {
    if (runtime == nullptr || capture == nullptr || size != sizeof *capture || capture->path_length == 0 ||
        !pbrt::valid_capture(*capture))
        return EINVAL;
    return runtime->runtime.start_capture(*capture);
}

int pb_rt_capture_stop(pb_runtime* runtime, int cancel) noexcept {
    return runtime == nullptr ? EINVAL : runtime->runtime.stop_capture(cancel != 0);
}

int pb_rt_capture_wait(pb_runtime* runtime, int64_t timeout_ns) noexcept {
    return runtime == nullptr ? EINVAL : runtime->runtime.wait_capture(timeout_ns);
}

int pb_rt_capture_status(pb_runtime* runtime, pb_status* out, size_t size) noexcept {
    if (runtime == nullptr || out == nullptr || size != sizeof *out) return EINVAL;
    runtime->runtime.capture_status(*out);
    return 0;
}

int pb_rt_events(pb_runtime* runtime, uint64_t after, pb_rt_event* out, size_t size, uint32_t capacity,
                 uint32_t* count) noexcept {
    if (count == nullptr) return EINVAL;
    *count = 0;
    if (runtime == nullptr || out == nullptr || size != sizeof *out || capacity == 0) return EINVAL;
    *count = runtime->runtime.events(after, out, capacity);
    return 0;
}

int pb_rt_destroy(pb_runtime* runtime) noexcept {
    if (runtime == nullptr) return EINVAL;
    if (!runtime->runtime.idle()) return EBUSY;
    delete runtime;
    return 0;
}

const char* pb_rt_name(uint32_t kind, uint32_t code) noexcept {
    switch (kind) {
        case PB_RT_NAME_STATE: return name(kStates, code);
        case PB_RT_NAME_OUTCOME: return name(kOutcomes, code);
        case PB_RT_NAME_REASON: return name(kReasons, code);
        case PB_RT_NAME_CAPTURE_STATE: return name(kCaptureStates, code);
        case PB_RT_NAME_CAPTURE_ERROR: return name(kCaptureErrors, code);
        case PB_RT_NAME_EVENT: return name(kEvents, code);
        case PB_RT_NAME_SYMBOL: return name(kSymbols, code);
        case PB_RT_NAME_DECISION: return name(kDecisions, code);
        default: return nullptr;
    }
}
