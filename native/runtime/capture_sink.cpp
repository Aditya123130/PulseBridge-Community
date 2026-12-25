#include "capture_sink.h"

#include <fcntl.h>
#include <sys/stat.h>

#include <cerrno>
#include <cstring>

#include "../json.h"

namespace pbrt {

std::string capture_header(const CaptureSpec& capture, const Config& session) {
    const auto& c = capture.values;
    std::string out = "{\"capture_id\":\"" + capture.id;
    out += "\",\"clock_domain\":\"host_monotonic_admission\",\"configuration_digest\":null,"
           "\"device_provenance\":\"unavailable\",\"durable_requested\":";
    out += c.fsync != 0 ? "true" : "false";
    out += ",\"format\":\"pulsebridge.capture\",\"generation\":";
    pb::append_integer(out, session.values.generation);
    out += ",\"kind\":\"header\",\"limits\":{\"file_bytes\":";
    pb::append_integer(out, c.max_file_bytes);
    out += ",\"record_bytes\":";
    pb::append_integer(out, c.max_record_bytes);
    out += "},\"mode\":\"decoded\",\"protocol_version\":3,\"session_id\":\"" + session.session_id;
    out += "\",\"software_version\":\"" PB_SOFTWARE_VERSION
           "\",\"units\":{\"latency_ns\":\"nanoseconds\",\"movement_micro_pct\":\"1e-6 percent\"},\"version\":1}";
    return out;
}

CaptureSink::~CaptureSink() {
    if (engine_ == nullptr) return;
    [[maybe_unused]] const bool joined = join(-1);
    pb_engine_destroy(engine_);
}

int CaptureSink::start(const CaptureSpec& capture, const Config& session) {
    const auto& c = capture.values;
    const std::string header = capture_header(capture, session);  // Before the file exists: this may throw.
    path_ = capture.path;
    id_ = capture.id;
    Descriptor file(::open(path_.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600));
    if (file.get() < 0) return errno;
    struct stat created {};
    if (::fstat(file.get(), &created) != 0) return errno;  // Without an identity the file is not removed.
    device_ = created.st_dev;
    inode_ = created.st_ino;
    pb_config engine{};
    engine.max_pending_records = c.max_pending_records;
    engine.max_pending_bytes = c.max_pending_bytes;
    engine.max_record_bytes = c.max_record_bytes;
    engine.max_file_bytes = c.max_file_bytes;
    engine.max_duration_ns = c.max_duration_ns;
    engine.flush_records = c.flush_records;
    engine.flush_interval_ns = c.flush_interval_ns;
    engine.generation = generation_ = session.values.generation;
    engine.capture_id = id_.c_str();
    engine.session_id = session.session_id.c_str();
    engine.header_body = header.data();
    engine.header_length = header.size();
    engine.fd = file.get();
    engine.fsync = c.fsync;
    if (const int rc = pb_engine_start(&engine, &engine_); rc != 0) {
        engine_ = nullptr;
        file.reset();
        remove_file();
        return rc;
    }
    [[maybe_unused]] const int transferred = file.release();  // The engine closes it.
    const pb_wake_config wake{c.wake_policy, c.wake_max_batch, c.wake_budget_ns};
    int rc = pb_engine_set_wake(engine_, &wake, sizeof wake);
    if (rc == 0) rc = pb_engine_set_timing(engine_, static_cast<int>(c.stage_timing));
    if (rc != 0) abandon();
    return rc;
}

bool CaptureSink::offer(const pb_rt_sample& s, const char* source) noexcept {
    char boot[8];
    for (std::uint32_t i = 0; i < 8; ++i) boot[i] = "0123456789ABCDEF"[s.boot_id >> (28 - 4 * i) & 15];
    const char* symbol = pb_rt_name(PB_RT_NAME_SYMBOL, s.symbol);
    pb_sample out{};
    out.index = s.index;
    out.request_started_ns = s.request_started_ns;
    out.received_ns = s.received_ns;
    out.classified_ns = s.classified_ns;
    out.latency_ns = s.classified_ns - s.request_started_ns;
    out.movement_micro_pct = std::int64_t{s.movement_ppm} * 100;
    out.request_id = s.request_id;
    out.sequence = s.sequence;
    out.nonce = s.nonce;
    out.source_kind = s.source_kind;
    out.boot_id = boot;
    out.boot_id_length = sizeof boot;
    out.symbol = symbol;
    out.symbol_length = static_cast<std::uint32_t>(std::strlen(symbol));
    out.source = source;
    out.source_length = static_cast<std::uint32_t>(std::strlen(source));
    return pb_engine_offer(engine_, generation_, &out) != 0;
}

void CaptureSink::request_stop(bool cancel) noexcept {
    if (engine_ != nullptr) pb_engine_request_stop(engine_, cancel);
}

bool CaptureSink::join(std::int64_t timeout_ns) noexcept {
    return engine_ == nullptr || pb_engine_join(engine_, timeout_ns, 0) != 0;
}

pb_status CaptureSink::status() const noexcept {
    pb_status status{};
    if (engine_ != nullptr) pb_engine_status(engine_, &status);
    return status;
}

void CaptureSink::observe(pb_progress& progress, pb_wake_stats& wake, pb_stage_stats& stages) const noexcept {
    progress = {};
    wake = {};
    stages = {};
    if (engine_ == nullptr) return;
    pb_engine_progress(engine_, &progress, sizeof progress);
    pb_engine_wake_stats(engine_, &wake, sizeof wake);
    pb_engine_stage_stats(engine_, &stages, sizeof stages);
}

void CaptureSink::abandon() noexcept {
    if (engine_ == nullptr) return;
    request_stop(true);
    [[maybe_unused]] const bool joined = join(-1);
    pb_engine_destroy(engine_);
    engine_ = nullptr;
    remove_file();
}

void CaptureSink::remove_file() const noexcept {
    // Only the file this sink created: another one may have taken its place.
    struct stat now {};
    if (::lstat(path_.c_str(), &now) == 0 && now.st_dev == device_ && now.st_ino == inode_) ::unlink(path_.c_str());
}

}  // namespace pbrt
