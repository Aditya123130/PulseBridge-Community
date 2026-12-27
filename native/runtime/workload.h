// When each request is due. Pure arithmetic: no clock, no state.
#pragma once
#include <utility>
#include <vector>

#include "../pb_runtime.h"
#include "support.h"

namespace pbrt {

class Workload {
public:
    Workload(const pb_rt_workload& config, std::vector<std::uint64_t> schedule) noexcept
        : config_(config), schedule_(std::move(schedule)) {}
    [[nodiscard]] bool paced() const noexcept { return config_.kind != PB_RT_WORKLOAD_CLOSED_LOOP; }
    [[nodiscard]] bool ended(std::uint64_t request) const noexcept {
        return config_.kind == PB_RT_WORKLOAD_SCHEDULE && request >= schedule_.size();
    }
    // The offset from the session's start. Only for a paced workload that has not ended.
    [[nodiscard]] std::uint64_t offset_ns(std::uint64_t request) const noexcept {
        switch (config_.kind) {
            case PB_RT_WORKLOAD_PERIODIC: return multiply_saturating(request, config_.interval_ns);
            case PB_RT_WORKLOAD_BURST:
                return add_saturating(multiply_saturating(request / config_.burst_events, config_.period_ns),
                                      request % config_.burst_events * config_.interval_ns);
            default: return schedule_[request];
        }
    }

private:
    const pb_rt_workload config_;
    const std::vector<std::uint64_t> schedule_;
};

}  // namespace pbrt
