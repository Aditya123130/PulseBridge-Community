#include "config.h"

#include <cerrno>
#include <cmath>
#include <cstring>
#include <string_view>

#include "../pb_capture.h"
#include "../pb_dataplane.h"
#include "support.h"

namespace pbrt {

namespace {

constexpr std::uint64_t kFileReserve = 32768;  // The capture engine's header and footer reserve.

bool within(std::uint64_t value, std::uint64_t low, std::uint64_t high) noexcept {
    return value >= low && value <= high;
}

bool valid_workload(const pb_rt_workload& w) noexcept {
    if (w.reserved != 0) return false;
    switch (w.kind) {
        case PB_RT_WORKLOAD_CLOSED_LOOP: return true;
        case PB_RT_WORKLOAD_PERIODIC: return within(w.interval_ns, 1, kHour);
        case PB_RT_WORKLOAD_BURST:
            // A burst must fit its period, or due times would go backwards.
            return w.interval_ns <= kHour && within(w.period_ns, 1, kHour) &&
                   within(w.burst_events, 1, PB_RT_MAX_SCHEDULE) &&
                   (w.burst_events - 1) * w.interval_ns <= w.period_ns;
        case PB_RT_WORKLOAD_SCHEDULE:
            if (w.schedule_ns == nullptr || !within(w.schedule_length, 1, PB_RT_MAX_SCHEDULE)) return false;
            for (std::uint64_t i = 1; i < w.schedule_length; ++i)
                if (w.schedule_ns[i] < w.schedule_ns[i - 1]) return false;
            return true;
        default: return false;
    }
}

bool valid_synthetic(const pb_rt_synthetic& s) noexcept {
    return s.read_chunk <= 4096 && s.reply_delay_ns <= kHour && s.fail_open < 4096 && s.fail_handshake < 4096;
}

// 0, EINVAL, or ENOTSUP for a rate Protocol 3 does not use in binary.
int check_serial(const pb_rt_serial& s) noexcept {
    constexpr std::string_view kDevices = "/dev/";
    if (s.port == nullptr || !within(s.port_length, kDevices.size() + 1, 4095) ||
        std::memchr(s.port, 0, s.port_length) != nullptr || s.board_profile > 5 ||
        !std::string_view(s.port, s.port_length).starts_with(kDevices))
        return EINVAL;
    return s.baud == 460800 || s.baud == 921600 ? 0 : ENOTSUP;
}

}  // namespace

bool valid_capture(const pb_rt_capture& c) noexcept {
    if (c.path_length == 0) return c.path == nullptr;  // A path without a length is a mistake.
    return c.path != nullptr && c.path_length <= 4095 && std::memchr(c.path, 0, c.path_length) == nullptr &&
           (c.capture_id == nullptr || is_uuid(c.capture_id)) && c.fsync <= 1 && c.stage_timing <= 1 &&
           c.reserved == 0 && within(c.max_pending_records, 1, 65536) &&
           within(c.max_pending_bytes, 1, std::uint64_t{1} << 28) && within(c.max_record_bytes, 256, 65536) &&
           within(c.max_file_bytes, kFileReserve + c.max_record_bytes, std::uint64_t{1} << 40) &&
           within(c.max_duration_ns, 1, 24 * kHour) && within(c.flush_records, 1, 65536) &&
           within(c.flush_interval_ns, 1, 60 * kSecond) && c.wake_policy <= PB_WAKE_IMMEDIATE_COLOCATED &&
           within(c.wake_max_batch, 1, 65536) && within(c.wake_budget_ns, 1, c.flush_interval_ns);
}

void set_defaults(pb_rt_config& config) noexcept {
    config = {};
    config.abi_version = PB_RT_ABI_VERSION;
    config.transport = PB_RT_TRANSPORT_SYNTHETIC;
    config.response_timeout_ns = kSecond;
    config.threshold = 2.0;
    config.ready_n = PB_DP_WINDOW;
    config.serial.baud = 460800;
    config.sample_capacity = 256;
    config.generation = 1;
    // CaptureConfig's defaults, with the native engine's wake policy.
    config.capture.max_pending_records = 1024;
    config.capture.max_pending_bytes = 8u << 20;
    config.capture.max_record_bytes = 65536;
    config.capture.max_file_bytes = 256u << 20;
    config.capture.max_duration_ns = kHour;
    config.capture.flush_records = 64;
    config.capture.flush_interval_ns = 50'000'000;
    config.capture.wake_budget_ns = 2'000'000;
    config.capture.wake_policy = PB_WAKE_BATCH;
    config.capture.wake_max_batch = 16;
    config.capture.stage_timing = 1;
}

int validate(const pb_rt_config& c) noexcept {
    if (c.abi_version != PB_RT_ABI_VERSION) return ENOTSUP;
    if (c.transport != PB_RT_TRANSPORT_SYNTHETIC && c.transport != PB_RT_TRANSPORT_SERIAL) return EINVAL;
    if ((c.required_capabilities & ~kCapabilities) != 0) return ENOTSUP;
    const bool valid = within(c.response_timeout_ns, 1, kHour) && std::isfinite(c.threshold) && c.threshold > 0 &&
                       within(c.ready_n, 2, PB_DP_WINDOW) && within(c.sample_capacity, 1, 65536) &&
                       c.reserved == 0 && c.generation != 0 && (c.session_id == nullptr || is_uuid(c.session_id)) &&
                       valid_workload(c.workload) && valid_synthetic(c.synthetic) && valid_capture(c.capture);
    if (!valid) return EINVAL;
    return c.transport == PB_RT_TRANSPORT_SERIAL ? check_serial(c.serial) : 0;
}

CaptureSpec::CaptureSpec(const pb_rt_capture& capture) : values(capture) {
    if (capture.path_length != 0) {
        path.assign(capture.path, capture.path_length);
        id = capture.capture_id ? std::string(capture.capture_id, kUuid) : random_uuid();
    }
    values.path = values.capture_id = nullptr;
}

Config::Config(const pb_rt_config& config)
    : values(config), session_id(config.session_id ? std::string(config.session_id, kUuid) : random_uuid()),
      capture(config.capture) {
    if (config.workload.kind == PB_RT_WORKLOAD_SCHEDULE)
        schedule.assign(config.workload.schedule_ns, config.workload.schedule_ns + config.workload.schedule_length);
    if (config.transport == PB_RT_TRANSPORT_SERIAL) serial_port.assign(config.serial.port, config.serial.port_length);
    if (values.nonce == 0) values.nonce = random_nonce();
    values.session_id = values.capture.path = values.capture.capture_id = values.serial.port = nullptr;
    values.workload.schedule_ns = nullptr;
}

}  // namespace pbrt
