// Measurements of the native runtime for tools/runtime_baseline.py. Prints one JSON object.
//
//   runtime_bench floor EVENTS                    the synthetic device and the data plane, no runtime
//   runtime_bench closed EVENTS                   the same work through the runtime, as fast as it goes
//   runtime_bench paced EVENTS INTERVAL_NS FILE POLICY   FILE -: no capture; POLICY as PB_WAKE_*
//   runtime_bench lifecycle CYCLES DIRECTORY      DIRECTORY -: no capture; else one file per cycle
#include <dirent.h>
#include <sys/resource.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "pb_dataplane.h"
#include "pb_runtime.h"
#include "runtime/stop_token.h"
#include "runtime/support.h"
#include "runtime/synthetic_transport.h"
#include "runtime/wire.h"

namespace {

void require(bool ok, const char* what) {
    if (ok) return;
    std::fprintf(stderr, "runtime_bench: %s (errno %s)\n", what, std::strerror(errno));
    std::exit(1);
}

struct Usage {
    long rss_kib = 0, peak_kib = 0, threads = 0, descriptors = 0;
};
Usage usage() {
    Usage out;
    std::FILE* file = std::fopen("/proc/self/status", "re");
    require(file != nullptr, "/proc/self/status");
    char line[256];
    while (std::fgets(line, sizeof line, file) != nullptr) {
        if (std::strncmp(line, "VmRSS:", 6) == 0) out.rss_kib = std::atol(line + 6);
        if (std::strncmp(line, "VmHWM:", 6) == 0) out.peak_kib = std::atol(line + 6);
        if (std::strncmp(line, "Threads:", 8) == 0) out.threads = std::atol(line + 8);
    }
    std::fclose(file);
    DIR* directory = ::opendir("/proc/self/fd");
    require(directory != nullptr, "/proc/self/fd");
    while (const dirent* entry = ::readdir(directory)) out.descriptors += entry->d_name[0] != '.';
    ::closedir(directory);
    --out.descriptors;  // The directory itself.
    return out;
}
void print(const char* name, const Usage& u) {
    std::printf(",\"%s\":{\"rss_kib\":%ld,\"peak_kib\":%ld,\"threads\":%ld,\"descriptors\":%ld}", name, u.rss_kib,
                u.peak_kib, u.threads, u.descriptors);
}
std::uint64_t process_cpu() { return pbrt::clock_ns(CLOCK_PROCESS_CPUTIME_ID); }

int floor_loop(std::uint64_t events) {
    pb_rt_config config;
    require(pb_rt_config_init(&config, sizeof config) == 0, "config_init");
    pbrt::SyntheticTransport device(config.synthetic);
    const pbrt::StopToken stop;
    pbrt::Peer peer;
    require(device.open(stop) == 0 && device.establish(7, pbrt::kNever, pbrt::kNever, stop, peer) == 0, "device");
    const pb_dp_config settings{config.threshold, config.ready_n, 0};
    pb_dataplane* plane = nullptr;
    require(pb_dp_create(&settings, &plane) == 0, "pb_dp_create");
    pb_dp_identity identity{};
    identity.nonce = 7;
    identity.expected_mode = PB_DP_BOOT_EQUAL;
    identity.expected_boot = peer.boot_id;
    std::array<std::uint8_t, 4096> buffer;
    const auto wall = pbrt::now_ns(), cpu = pbrt::clock_ns(CLOCK_THREAD_CPUTIME_ID);
    for (std::uint64_t i = 0; i < events; ++i) {
        std::uint8_t request[pbrt::wire::kRequest];
        pbrt::wire::write_request(request, 7, ++identity.request_id);
        std::size_t count = 0;
        pb_dp_result result;
        require(device.write(request, pbrt::kNever, stop) == 0 && device.read(buffer, pbrt::kNever, stop, count) == 0 &&
                    pb_dp_feed_binary(plane, buffer.data(), count, &identity, &result) == 0 && result.accepted != 0,
                "exchange");
    }
    std::printf("{\"events\":%llu,\"wall_ns\":%llu,\"acquire_cpu_ns\":%llu}\n", static_cast<unsigned long long>(events),
                static_cast<unsigned long long>(pbrt::now_ns() - wall),
                static_cast<unsigned long long>(pbrt::clock_ns(CLOCK_THREAD_CPUTIME_ID) - cpu));
    pb_dp_destroy(plane);
    return 0;
}

int session(std::uint64_t events, std::uint64_t interval_ns, const char* path, std::uint32_t policy) {
    const Usage idle = usage();
    pb_rt_config config;
    require(pb_rt_config_init(&config, sizeof config) == 0, "config_init");
    config.max_events = events;
    if (interval_ns != 0) {
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;
        config.workload.interval_ns = interval_ns;
    }
    if (path != nullptr) {
        config.capture.path = path;
        config.capture.path_length = static_cast<std::uint32_t>(std::strlen(path));
        config.capture.wake_policy = policy;
    }
    pb_runtime* runtime = nullptr;
    require(pb_rt_create(&config, sizeof config, &runtime) == 0, "create");
    std::array<pb_rt_sample, 256> samples;
    Usage running;
    const auto cpu = process_cpu();
    require(pb_rt_start(runtime) == 0, "start");
    // The closed loop measures the acquisition thread alone, so nobody reads and the queue drops.
    std::uint64_t delivered = 0;
    for (int rc = 0; interval_ns != 0 && rc != ENODATA;) {
        std::uint32_t count = 0;
        rc = pb_rt_read(runtime, samples.data(), sizeof samples[0], samples.size(), 1'000'000'000, &count);
        require(rc == 0 || rc == ENODATA, "read");
        const bool before = delivered < events / 2;
        delivered += count;
        if (before && delivered >= events / 2) running = usage();
    }
    require(pb_rt_wait(runtime, -1) == 0, "wait");
    const auto process = process_cpu() - cpu;
    pb_rt_status_data s;
    pb_rt_metrics_data m;
    require(pb_rt_status(runtime, &s, sizeof s) == 0 && pb_rt_metrics(runtime, &m, sizeof m) == 0, "status");
    require(s.outcome == PB_RT_COMPLETE && s.samples == events, "the session did not complete");
    std::printf("{\"events\":%llu,\"wall_ns\":%llu,\"acquire_cpu_ns\":%llu,\"process_cpu_ns\":%llu,\"dropped\":%llu"
                ",\"captured\":%llu,\"exchange_sum_ns\":%llu,\"host_sum_ns\":%llu",
                static_cast<unsigned long long>(events), static_cast<unsigned long long>(m.running_ns),
                static_cast<unsigned long long>(m.acquire_cpu_ns), static_cast<unsigned long long>(process),
                static_cast<unsigned long long>(s.dropped), static_cast<unsigned long long>(s.capture_written),
                static_cast<unsigned long long>(m.exchange.sum_ns), static_cast<unsigned long long>(m.host.sum_ns));
    print("idle", idle);
    print("running", running);
    print("ended", usage());
    std::puts("}");
    require(pb_rt_destroy(runtime) == 0, "destroy");
    return 0;
}

int lifecycle(int cycles, const char* directory) {
    constexpr int kSteps = 4;
    std::array<std::vector<std::uint64_t>, kSteps> times;
    for (auto& column : times) column.reserve(static_cast<std::size_t>(cycles));
    std::array<Usage, 5> usages;
    for (int cycle = 0; cycle < cycles; ++cycle) {
        if (cycle % (cycles / 4) == 0 && cycle / (cycles / 4) < 4) usages[static_cast<std::size_t>(cycle / (cycles / 4))] = usage();
        pb_rt_config config;
        require(pb_rt_config_init(&config, sizeof config) == 0, "config_init");
        config.workload.kind = PB_RT_WORKLOAD_PERIODIC;  // The session is idle when it is stopped.
        config.workload.interval_ns = 1'000'000'000;
        std::string path;
        if (directory != nullptr) {
            path = std::string(directory) + "/cycle-" + std::to_string(cycle);
            config.capture.path = path.c_str();
            config.capture.path_length = static_cast<std::uint32_t>(path.size());
        }
        pb_runtime* runtime = nullptr;
        std::array<std::uint64_t, kSteps + 1> at;
        at[0] = pbrt::now_ns();
        require(pb_rt_create(&config, sizeof config, &runtime) == 0, "create");
        at[1] = pbrt::now_ns();
        require(pb_rt_start(runtime) == 0, "start");
        at[2] = pbrt::now_ns();
        require(pb_rt_request_stop(runtime, 0) == 0 && pb_rt_wait(runtime, -1) == 0, "stop");
        at[3] = pbrt::now_ns();
        require(pb_rt_destroy(runtime) == 0, "destroy");
        at[4] = pbrt::now_ns();
        for (std::size_t i = 0; i < kSteps; ++i) times[i].push_back(at[i + 1] - at[i]);
        if (directory != nullptr) require(::unlink(path.c_str()) == 0, "unlink");
    }
    usages[4] = usage();
    std::printf("{\"cycles\":%d", cycles);
    constexpr std::array<const char*, kSteps> kNames = {"create_ns", "start_ns", "stop_ns", "destroy_ns"};
    for (std::size_t step = 0; step < kSteps; ++step) {
        std::printf(",\"%s\":[", kNames[step]);
        for (std::size_t i = 0; i < times[step].size(); ++i)
            std::printf("%s%llu", i == 0 ? "" : ",", static_cast<unsigned long long>(times[step][i]));
        std::printf("]");
    }
    constexpr std::array<const char*, 5> kAt = {"at_0", "at_25", "at_50", "at_75", "at_100"};
    for (std::size_t i = 0; i < kAt.size(); ++i) print(kAt[i], usages[i]);
    std::puts("}");
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    const std::string mode = argc > 1 ? argv[1] : "";
    const auto number = [&](int i) { return std::strtoull(argv[i], nullptr, 10); };
    const auto path = [&](int i) { return std::strcmp(argv[i], "-") == 0 ? nullptr : argv[i]; };
    if (mode == "floor" && argc == 3) return floor_loop(number(2));
    if (mode == "closed" && argc == 3) return session(number(2), 0, nullptr, 0);
    if (mode == "paced" && argc == 6) return session(number(2), number(3), path(4), static_cast<std::uint32_t>(number(5)));
    if (mode == "lifecycle" && argc == 4 && number(2) >= 4) return lifecycle(static_cast<int>(number(2)), path(3));
    std::fputs("usage: runtime_bench floor|closed|paced|lifecycle ...\n", stderr);
    return 2;
}
