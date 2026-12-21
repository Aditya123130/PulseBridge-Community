// Validation of the host's configuration, and the copy the runtime keeps.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

#include "../pb_runtime.h"

namespace pbrt {

constexpr std::uint64_t kCapabilities = PB_RT_CAP_SERIAL | PB_RT_CAP_CAPTURE | PB_RT_CAP_SYNTHETIC | PB_RT_CAP_SCHEDULE;

void set_defaults(pb_rt_config& config) noexcept;
// 0, EINVAL or ENOTSUP. Reads every borrowed pointer, keeps none.
[[nodiscard]] int validate(const pb_rt_config& config) noexcept;

// Owns everything the config pointed to. The copied struct's pointers are null, so
// no borrowed pointer can be used after create.
struct Config {
    explicit Config(const pb_rt_config& config);  // A validated config. Allocates.
    pb_rt_config values;
    std::vector<std::uint64_t> schedule;
    std::string session_id, capture_id, capture_path;  // The last two are empty without a capture.
    std::string serial_port;  // Empty with the synthetic device.
};

}  // namespace pbrt
