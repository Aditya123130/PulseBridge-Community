// The boundary to the capture engine. Creates the file, writes the same header as the
// Python SDK, and hands samples to an unchanged pb_engine (pb_capture.h, ABI 2).
#pragma once
#include <string>

#include "../pb_capture.h"
#include "config.h"
#include "support.h"

namespace pbrt {

// The canonical header body of pi/capture_format.py make_header.
[[nodiscard]] std::string capture_header(const Config& config);

class CaptureSink {
public:
    CaptureSink() = default;
    CaptureSink(const CaptureSink&) = delete;
    CaptureSink& operator=(const CaptureSink&) = delete;
    ~CaptureSink();  // Requires a joined writer, or no engine.
    void swap(CaptureSink& other) noexcept;

    // 0 or an errno value. On an error, or an exception, no file is left behind.
    [[nodiscard]] int start(const Config& config);
    [[nodiscard]] bool started() const noexcept { return engine_ != nullptr; }
    [[nodiscard]] bool offer(const pb_rt_sample& sample, const char* source) noexcept;
    void request_stop(bool cancel) noexcept;
    [[nodiscard]] bool join(std::int64_t timeout_ns) noexcept;
    [[nodiscard]] pb_status status() const noexcept;
    // The engine's own snapshots, all zero without a capture.
    void observe(pb_progress& progress, pb_wake_stats& wake, pb_stage_stats& stages) const noexcept;
    // For a session that never ran: ends the engine and removes the file it created.
    void abandon(const std::string& path) noexcept;

private:
    void remove_file(const std::string& path) const noexcept;

    pb_engine* engine_ = nullptr;
    std::uint64_t generation_ = 0, device_ = 0, inode_ = 0;
};

}  // namespace pbrt
