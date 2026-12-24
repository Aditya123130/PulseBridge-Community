// Histograms and the bounded event log. The runtime's lock protects them.
#pragma once
#include <algorithm>
#include <array>
#include <bit>

#include "../pb_runtime.h"
#include "support.h"

namespace pbrt {

inline void record(pb_rt_histogram& histogram, std::uint64_t duration_ns) noexcept {
    ++histogram.count;
    histogram.sum_ns += duration_ns;
    histogram.max_ns = std::max(histogram.max_ns, duration_ns);
    ++histogram.buckets[std::bit_width(duration_ns)];
}

// One stage from its first to its last clock reading, both CLOCK_MONOTONIC. A stage that
// would end before it began is a clock error: it is counted and never becomes a duration.
inline void record_stage(pb_rt_stage& stage, std::uint64_t from, std::uint64_t to, std::uint64_t& anomalies) noexcept {
    if (to < from) {
        ++anomalies;
        return;
    }
    const std::uint64_t duration = to - from;
    if (stage.durations.count == 0 || duration < stage.min_ns) stage.min_ns = duration;
    record(stage.durations, duration);
}

// For the histograms of pb_rt_metrics_data, which have no minimum.
inline void record_between(pb_rt_histogram& histogram, std::uint64_t from, std::uint64_t to,
                           std::uint64_t& anomalies) noexcept {
    if (to < from) ++anomalies;
    else record(histogram, to - from);
}

class EventLog {
public:
    void add(std::uint32_t code, std::uint64_t detail = 0, std::uint32_t os_error = 0) noexcept {
        events_[last_ % events_.size()] = {last_ + 1, now_ns(), detail, code, os_error};
        ++last_;
    }
    [[nodiscard]] std::uint32_t copy(std::uint64_t after, pb_rt_event* out, std::uint32_t capacity) const noexcept {
        const std::uint64_t oldest = last_ > events_.size() ? last_ - events_.size() : 0;
        std::uint32_t count = 0;
        for (auto next = std::max(after, oldest); next < last_ && count < capacity; ++next)
            out[count++] = events_[next % events_.size()];
        return count;
    }

private:
    std::array<pb_rt_event, PB_RT_EVENT_CAPACITY> events_{};
    std::uint64_t last_ = 0;
};

}  // namespace pbrt
