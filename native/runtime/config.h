// Validation of the host's configuration, and the copy the runtime keeps.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

#include "../pb_runtime.h"

namespace pbrt {

constexpr std::uint64_t kCapabilities = PB_RT_CAP_SERIAL | PB_RT_CAP_CAPTURE | PB_RT_CAP_SYNTHETIC | PB_RT_CAP_SCHEDULE |
                                        PB_RT_CAP_LIVE_CAPTURE | PB_RT_CAP_BATCH_READ;

void set_defaults(pb_rt_config& config) noexcept;
// 0, EINVAL or ENOTSUP. Reads every borrowed pointer, keeps none.
[[nodiscard]] int validate(const pb_rt_config& config) noexcept;
[[nodiscard]] bool valid_capture(const pb_rt_capture& capture) noexcept;  // Also true for "no capture".

// One capture request, with everything it pointed to. The path is empty for "no capture".
struct CaptureSpec {
    explicit CaptureSpec(const pb_rt_capture& capture);  // A valid one. Allocates.
    pb_rt_capture values;  // Its pointers are null.
    std::string path, id;
};

// Owns everything the config pointed to. The copied struct's pointers are null, so
// no borrowed pointer can be used after create.
struct Config {
    explicit Config(const pb_rt_config& config);  // A validated config. Allocates.
    pb_rt_config values;
    std::vector<std::uint64_t> schedule;
    std::string session_id;
    CaptureSpec capture;
    std::string serial_port;  // Empty with the synthetic device.
};

}  // namespace pbrt
