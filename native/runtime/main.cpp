// pulsebridge-runtime: live sessions without Python, through the public C ABI only.
// docs/V85_A1_STANDALONE_RUNTIME_GUIDE.md describes the commands, options and output.
#include <signal.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <iterator>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#include "../json.h"
#include "../pb_capture.h"
#include "../pb_runtime.h"
#include "../pulsebridge.hpp"

namespace {

enum Exit { kComplete = 0, kOutputFailed = 1, kUsage = 2, kCancelled = 3, kFailed = 4, kIncomplete = 5 };

constexpr char kHelp[] =
    "Usage: pulsebridge-runtime [COMMAND] [options]\n"
    "Runs one acquisition session. Without a serial port the device is synthetic: its\n"
    "samples come from a software fixture, not from hardware.\n"
    "\n"
    "Commands\n"
    "  demo                  20 samples of the synthetic device\n"
    "  connect PORT          a session with the device on a serial port\n"
    "  capture FILE          record a session to a new file\n"
    "  doctor                check this installation and, with --port, a device\n"
    "  config                check the options and print the configuration; runs nothing\n"
    "  version               versions and capabilities\n"
    "demo, connect and capture send a request every 100 ms unless a workload is given, and\n"
    "print text. Without a command the session is unpaced and prints a JSON summary.\n"
    "  --json                print JSON lines instead of text\n"
    "  --quiet               print the summary only\n"
    "\n"
    "Workload\n"
    "  --workload NAME       closed (default), low-rate, burst or overload\n"
    "  --periodic NS         one request every NS nanoseconds\n"
    "  --schedule FILE       request times: one nondecreasing offset in ns per line\n"
    "  --events N            stop after N requests; 0 is no limit\n"
    "  --duration-ms N       stop after N milliseconds; 0 is no limit\n"
    "Session\n"
    "  --timeout-ms N        time to wait for each reply (1000)\n"
    "  --threshold X         analysis threshold (2.0)\n"
    "  --ready-n N           samples before decisions start (128)\n"
    "  --queue N             samples queued for output (256)\n"
    "  --session-id UUID     random if absent\n"
    "Capture\n"
    "  --capture FILE        write a capture to a new file\n"
    "  --capture-id UUID     random if absent\n"
    "  --capture-queue N     capture queue records (1024)\n"
    "  --wake POLICY[:N[:US]] batch (default), immediate, colocated or adaptive;\n"
    "                        N records per batch (16), US budget in microseconds (2000)\n"
    "  --fsync               sync the file before the capture is complete\n"
    "Serial device\n"
    "  --port PATH           a serial port with a PulseBridge device, such as /dev/ttyUSB0\n"
    "  --baud N              session rate: 460800 (default) or 921600\n"
    "  --board N             accept only this board profile, 1 to 5; 0 is any\n"
    "  --device-seed N       seed of the device's samples; 0 is the firmware's default\n"
    "Synthetic device, without --port\n"
    "  --seed N  --reply-delay-us N  --read-chunk N  --corrupt-every N  --drop-every N\n"
    "  --stale-every N  --duplicate-every N  --disconnect-after N\n"
    "Output\n"
    "  --samples             print every sample as a JSON line before the summary\n"
    "  --version  --help\n"
    "\n"
    "The first SIGINT or SIGTERM stops the session and drains it; the second cancels it.\n"
    "Exit status: 0 complete, 1 output failed, 2 usage, 3 cancelled, 4 failed or a check of\n"
    "doctor failed, 5 capture incomplete.\n";

[[noreturn]] void usage(const std::string& message) {
    std::fprintf(stderr, "pulsebridge-runtime: %s\nTry --help.\n", message.c_str());
    std::exit(kUsage);
}

std::uint64_t number(std::string_view option, std::string_view text, std::uint64_t scale = 1,
                     std::uint64_t limit = UINT64_MAX) {
    std::uint64_t value = 0;
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc() || end != text.data() + text.size() || value > limit / scale)
        usage(std::string(option) + ": not a valid number: " + std::string(text));
    return value * scale;
}
std::uint32_t small(std::string_view option, std::string_view text) {
    return static_cast<std::uint32_t>(number(option, text, 1, UINT32_MAX));
}

std::vector<std::uint64_t> read_schedule(const char* path) {
    const std::unique_ptr<std::FILE, int (*)(std::FILE*)> file(std::fopen(path, "re"), std::fclose);
    if (!file) usage(std::string("--schedule: ") + std::strerror(errno));
    std::vector<std::uint64_t> offsets;
    char line[64];
    while (std::fgets(line, sizeof line, file.get()) != nullptr) {
        std::string_view text(line);
        if (text.size() + 1 == sizeof line && text.back() != '\n') usage("--schedule: line too long");
        while (!text.empty() && (text.back() == '\n' || text.back() == '\r')) text.remove_suffix(1);
        if (offsets.size() == PB_RT_MAX_SCHEDULE) usage("--schedule: too many lines");
        offsets.push_back(number("--schedule", text));
    }
    if (std::ferror(file.get()) != 0) usage("--schedule: read error");
    if (offsets.empty()) usage("--schedule: the file is empty");
    return offsets;
}

enum class Command { session, demo, connect, capture, doctor, config, version };

struct Options {
    Command command = Command::session;
    pb_rt_config config{};
    std::vector<std::uint64_t> schedule;
    bool json = true;
    bool samples = false;
};

Command command_of(std::string_view name) {
    if (name == "demo") return Command::demo;
    if (name == "connect") return Command::connect;
    if (name == "capture") return Command::capture;
    if (name == "doctor") return Command::doctor;
    if (name == "config") return Command::config;
    if (name == "version") return Command::version;
    usage("unknown command " + std::string(name));
}

void select_port(pb_rt_config& config, const char* port) {
    if (config.serial.port_length != 0) usage("the port is given twice");
    config.transport = PB_RT_TRANSPORT_SERIAL;
    config.serial.port = port;
    config.serial.port_length = static_cast<std::uint32_t>(std::strlen(port));
}

void select_capture(pb_rt_config& config, const char* path) {
    if (*path == 0) usage("capture: empty path");
    if (config.capture.path_length != 0) usage("the capture file is given twice");
    config.capture.path = path;
    config.capture.path_length = static_cast<std::uint32_t>(std::strlen(path));
}

// The defaults of a command. Returns the index of the first option.
int apply_command(Options& options, int argc, char** argv) {
    if (argc < 2 || argv[1][0] == '-') return 1;
    const Command command = options.command = command_of(argv[1]);
    options.json = command == Command::config;  // Text is for people, a configuration is for tools.
    if (command == Command::demo) options.config.max_events = 20;
    if (command != Command::demo && command != Command::connect && command != Command::capture) return 2;
    options.samples = command != Command::capture;
    options.config.workload = {PB_RT_WORKLOAD_PERIODIC, 0, 100'000'000, 0, 0, nullptr, 0};
    if (command == Command::demo) return 2;
    const bool connect = command == Command::connect;
    if (argc > 2 && std::string_view(argv[2]) == "--help") return 2;
    if (argc < 3 || argv[2][0] == '-') usage(connect ? "connect: missing PORT" : "capture: missing FILE");
    if (connect) select_port(options.config, argv[2]);
    else select_capture(options.config, argv[2]);
    return 3;
}

void select_workload(pb_rt_config& config, std::string_view name) {
    // The deterministic workloads of tools/workload_study.py.
    if (name == "closed") {
        config.workload = {};
    } else if (name == "low-rate") {
        config.workload = {PB_RT_WORKLOAD_PERIODIC, 0, 50'000'000, 0, 0, nullptr, 0};
        config.max_events = 200;
    } else if (name == "burst") {
        config.workload = {PB_RT_WORKLOAD_BURST, 0, 50'000, 250'000'000, 250, nullptr, 0};
        config.max_events = 4000;
    } else if (name == "overload") {
        config.workload = {PB_RT_WORKLOAD_BURST, 0, 0, 1'000'000'000, 2000, nullptr, 0};
        config.max_events = 6000;
    } else {
        usage("--workload: unknown name " + std::string(name));
    }
}

Options parse(int argc, char** argv) {
    Options options;
    auto& c = options.config;
    bool serial = false, synthetic = false;  // Options that only one of the devices has.
    std::optional<std::uint64_t> events;  // Wins over the number a named workload has, in any order.
    if (pb_rt_config_init(&c, sizeof c) != 0) usage("the runtime rejected its own defaults");
    for (int i = apply_command(options, argc, argv); i < argc; ++i) {
        const std::string_view name = argv[i];
        if (name == "--help" || name == "--version") {
            if (name == "--help") std::fputs(kHelp, stdout);
            else std::printf("pulsebridge-runtime %s (ABI %u)\n", pb_rt_software_version(), pb_rt_abi_version());
            std::exit(std::fflush(stdout) == 0 ? kComplete : kOutputFailed);
        }
        if (name == "--json") { options.json = true; continue; }
        if (options.command == Command::version) usage("version: unknown option " + std::string(name));
        if (options.command == Command::doctor && name != "--port" && name != "--baud" && name != "--board")
            usage("doctor: unknown option " + std::string(name));
        if (name == "--quiet") { options.samples = false; continue; }
        if (name == "--samples") { options.samples = true; continue; }
        if (name == "--fsync") { c.capture.fsync = 1; continue; }
        if (i + 1 == argc) usage(std::string(name) + ": unknown option or missing value");
        const char* value = argv[++i];
        if (name == "--workload") select_workload(c, value);
        else if (name == "--periodic") c.workload = {PB_RT_WORKLOAD_PERIODIC, 0, number(name, value), 0, 0, nullptr, 0};
        else if (name == "--schedule") options.schedule = read_schedule(value);
        else if (name == "--events") events = number(name, value);
        else if (name == "--duration-ms") c.max_duration_ns = number(name, value, 1'000'000);
        else if (name == "--timeout-ms") c.response_timeout_ns = number(name, value, 1'000'000);
        else if (name == "--threshold") {
            const std::string_view text = value;
            const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), c.threshold);
            if (error != std::errc() || end != text.data() + text.size()) usage("--threshold: not a valid number");
        }
        else if (name == "--ready-n") c.ready_n = small(name, value);
        else if (name == "--queue") c.sample_capacity = small(name, value);
        else if (name == "--session-id") {
            if (std::strlen(value) != 36) usage("--session-id: not a lowercase UUID");
            c.session_id = value;
        }
        else if (name == "--capture") select_capture(c, value);
        else if (name == "--capture-id") {
            if (std::strlen(value) != 36) usage("--capture-id: not a lowercase UUID");
            c.capture.capture_id = value;
        }
        else if (name == "--capture-queue") c.capture.max_pending_records = number(name, value);
        else if (name == "--wake") {
            std::string_view policy = value, rest;
            if (const auto colon = policy.find(':'); colon != policy.npos) {
                rest = policy.substr(colon + 1);
                policy = policy.substr(0, colon);
            }
            if (policy == "immediate") c.capture.wake_policy = PB_WAKE_IMMEDIATE;
            else if (policy == "colocated") c.capture.wake_policy = PB_WAKE_IMMEDIATE_COLOCATED;
            else if (policy == "batch") c.capture.wake_policy = PB_WAKE_BATCH;
            else if (policy == "adaptive") c.capture.wake_policy = PB_WAKE_ADAPTIVE;
            else usage("--wake: unknown policy " + std::string(policy));
            if (!rest.empty()) {
                const auto colon = rest.find(':');
                c.capture.wake_max_batch = small("--wake", rest.substr(0, colon));
                if (c.capture.wake_max_batch == 0 || c.capture.wake_max_batch > 65536)
                    usage("--wake: records per batch must be 1 to 65536");
                if (colon != rest.npos) c.capture.wake_budget_ns = number("--wake", rest.substr(colon + 1), 1000);
                if (c.capture.wake_budget_ns == 0) usage("--wake: the budget must be at least 1 microsecond");
            }
        }
        else if (name == "--port") select_port(c, value);
        else if (name == "--baud") serial = true, c.serial.baud = small(name, value);
        else if (name == "--board") serial = true, c.serial.board_profile = small(name, value);
        else if (name == "--device-seed") serial = true, c.serial.device_seed = small(name, value);
        else if (synthetic = true; name == "--seed") c.synthetic.seed = small(name, value);
        else if (name == "--reply-delay-us") c.synthetic.reply_delay_ns = number(name, value, 1000);
        else if (name == "--read-chunk") c.synthetic.read_chunk = small(name, value);
        else if (name == "--corrupt-every") c.synthetic.corrupt_every = number(name, value);
        else if (name == "--drop-every") c.synthetic.drop_every = number(name, value);
        else if (name == "--stale-every") c.synthetic.stale_every = number(name, value);
        else if (name == "--duplicate-every") c.synthetic.duplicate_every = number(name, value);
        else if (name == "--disconnect-after") c.synthetic.disconnect_after = number(name, value);
        else usage("unknown option " + std::string(name));
    }
    if (options.command == Command::demo && c.transport == PB_RT_TRANSPORT_SERIAL) usage("demo has no serial port; use connect");
    if (synthetic && c.transport == PB_RT_TRANSPORT_SERIAL) usage("--port: a synthetic device option is present");
    if (serial && c.transport != PB_RT_TRANSPORT_SERIAL) usage("--baud, --board and --device-seed need --port");
    if (!options.schedule.empty())
        c.workload = {PB_RT_WORKLOAD_SCHEDULE, 0, 0, 0, 0, options.schedule.data(), options.schedule.size()};
    if (events) c.max_events = *events;
    return options;
}

// Builds one JSON object. Keys and names are fixed ASCII text.
class Json {
public:
    Json& text(const char* key, const char* value) { return open(key), out_ += '"', out_ += value, out_ += '"', *this; }
    template <class Integer>
    Json& number(const char* key, Integer value) { return open(key), pb::append_integer(out_, value), *this; }
    Json& real(const char* key, bool present, double value) {
        open(key);
        if (!present) { out_ += "null"; return *this; }
        char digits[32];  // The shortest text that reads back as the same double.
        const auto end = std::to_chars(digits, digits + sizeof digits, value).ptr;
        out_.append(digits, end);
        return *this;
    }
    Json& raw(const char* key, const std::string& value) { return open(key), out_ += value, *this; }
    Json& boolean(const char* key, bool value) { return raw(key, value ? "true" : "false"); }
    // Text from outside. A path that is not UTF-8 is null: JSON cannot hold it.
    Json& foreign(const char* key, const char* value) {
        std::string quoted;
        return raw(key, value != nullptr && pb::append_string(quoted, value) ? quoted : "null");
    }
    [[nodiscard]] std::string close() const { return out_ + '}'; }

private:
    void open(const char* key) {
        if (out_.size() > 1) out_ += ',';
        out_ += '"';
        out_ += key;
        out_ += "\":";
    }
    std::string out_ = "{";
};

std::string sample_line(const pb_rt_sample& s) {
    return Json().text("kind", "sample").number("index", s.index).number("request_id", s.request_id)
        .number("sequence", s.sequence).number("sequence_gap", s.sequence_gap)
        .text("symbol", pb_rt_name(PB_RT_NAME_SYMBOL, s.symbol)).number("movement_ppm", s.movement_ppm)
        .text("decision", pb_rt_name(PB_RT_NAME_DECISION, s.decision)).number("history_n", s.history_n)
        .real("mean_pct", (s.flags & PB_RT_HAS_MEAN) != 0, s.mean_pct)
        .real("std_pct", (s.flags & PB_RT_HAS_STD) != 0, s.std_pct).real("z", (s.flags & PB_RT_HAS_Z) != 0, s.z)
        .number("due_ns", s.due_ns).number("request_started_ns", s.request_started_ns)
        .number("written_ns", s.written_ns).number("received_ns", s.received_ns)
        .number("classified_ns", s.classified_ns).close() + '\n';
}

std::string histogram(const pb_rt_histogram& h) {
    std::string buckets = "[";
    std::size_t used = PB_RT_BUCKETS;
    while (used != 0 && h.buckets[used - 1] == 0) --used;
    for (std::size_t i = 0; i < used; ++i) {
        if (i != 0) buckets += ',';
        pb::append_integer(buckets, h.buckets[i]);
    }
    return Json().number("count", h.count).number("sum_ns", h.sum_ns).number("max_ns", h.max_ns)
        .raw("buckets", buckets + ']').close();
}

std::string stage(const pb_rt_histogram& h, std::uint64_t min_ns) {
    Json out;
    out.raw("durations", histogram(h));
    if (h.count == 0) return out.raw("min_ns", "null").close();
    return out.number("min_ns", min_ns).close();
}

pb_rt_histogram engine_stage(const pb_stage_histogram& h) {
    pb_rt_histogram out{h.count, h.sum_ns, h.max_ns, {}};
    std::copy(std::begin(h.buckets), std::end(h.buckets), out.buckets);
    return out;
}

// What a session measured of itself: epochs, stage timing, queue pressure and the writer's
// wakes. A time that was not measured is null, never 0.
std::string observation(const pb_rt_observation& o) {
    const auto& p = o.capture;
    Json out;
    out.number("version", o.version).number("snapshot_ns", o.snapshot_ns).number("epoch", o.epoch)
        .number("epoch_requests", o.epoch_requests).number("epoch_samples", o.epoch_samples)
        .number("frames", o.frames).number("clock_anomalies", o.clock_anomalies + p.clock_anomalies)
        .number("queue_capacity", o.queue_capacity).number("queue_high_water", o.queue_high_water)
        .raw("validate", stage(o.validate.durations, o.validate.min_ns))
        .raw("process", stage(o.process.durations, o.process.min_ns))
        .raw("accept", stage(o.accept.durations, o.accept.min_ns));
    if (p.version == 0) return out.raw("capture", "null").close();
    Json capture;
    capture.number("flushed", p.flushed).number("refused_closed", p.refused_closed)
        .number("high_water_records", p.high_water_records).number("high_water_bytes", p.high_water_bytes)
        .number("pressure_episodes", p.pressure_episodes).number("pressure_ns", p.pressure_ns);
    if ((p.flags & PB_PROGRESS_DURABLE) != 0) capture.number("durable", p.durable).number("durable_ns", p.durable_ns);
    else capture.raw("durable", "null").raw("durable_ns", "null");
    capture.raw("queue_wait", stage(engine_stage(o.stages.queue_wait), p.queue_wait_min_ns))
        .raw("write", stage(engine_stage(o.stages.write), p.write_min_ns))
        .raw("flush", stage(engine_stage(o.stages.flush), p.flush_min_ns))
        .number("timing_dropped", o.stages.dropped).number("notifies", o.wake.notifies)
        .number("wakes_notified", o.wake.wakes_notified).number("wakes_timed", o.wake.wakes_timed)
        .number("batches", o.wake.batches).number("batched_records", o.wake.batched_records)
        .number("max_batch_taken", o.wake.max_batch_taken).number("max_queue_wait_ns", o.wake.max_queue_wait_ns);
    return out.raw("capture", capture.close()).close();
}

std::string summary_line(const char* source_kind, const pb_rt_status_data& s, const pb_rt_metrics_data& m,
                         const pb_rt_observation& o) {
    Json capture;
    capture.text("state", pb_rt_name(PB_RT_NAME_CAPTURE_STATE, s.capture_state)).text("capture_id", s.capture_id)
        .text("primary_error", pb_rt_name(PB_RT_NAME_CAPTURE_ERROR, s.capture_primary_error))
        .text("cleanup_error", pb_rt_name(PB_RT_NAME_CAPTURE_ERROR, s.capture_cleanup_error))
        .number("os_error", s.capture_os_error).number("offered", s.capture_offered)
        .number("admitted", s.capture_admitted).number("rejected", s.capture_rejected)
        .number("written", s.capture_written).number("failed", s.capture_failed)
        .number("discarded", s.capture_discarded);
    Json metrics;
    metrics.number("requests", m.requests).number("responses", m.responses).number("timeouts", m.timeouts)
        .number("abandoned", m.abandoned).number("format_errors", m.format_errors).number("crc_errors", m.crc_errors)
        .number("parser_overflows", m.parser_overflows).number("stale_replies", m.stale_replies)
        .number("duplicate_replies", m.duplicate_replies).number("out_of_order_replies", m.out_of_order_replies)
        .number("sequence_gaps", m.sequence_gaps).number("boot_changes", m.boot_changes).number("reads", m.reads)
        .number("bytes_rx", m.bytes_rx).number("bytes_tx", m.bytes_tx).number("start_ns", m.start_ns)
        .number("running_ns", m.running_ns).number("stop_ns", m.stop_ns).number("acquire_cpu_ns", m.acquire_cpu_ns)
        .raw("exchange", histogram(m.exchange)).raw("host", histogram(m.host)).raw("lateness", histogram(m.lateness));
    return Json().text("kind", "summary").text("software_version", pb_rt_software_version())
        .text("source_kind", source_kind).text("session_id", s.session_id)
        .text("outcome", pb_rt_name(PB_RT_NAME_OUTCOME, s.outcome)).text("reason", pb_rt_name(PB_RT_NAME_REASON, s.reason))
        .number("os_error", s.os_error).number("samples", s.samples).number("delivered", s.delivered)
        .number("dropped", s.dropped).number("discarded", s.discarded).raw("capture", capture.close())
        .raw("metrics", metrics.close()).raw("observation", observation(o)).close() + '\n';
}

template <class... Values>
std::string format(const char* pattern, Values... values) {
    char text[256];
    const int size = std::snprintf(text, sizeof text, pattern, values...);
    return {text, size < 0 ? 0 : std::min(static_cast<std::size_t>(size), sizeof text - 1)};
}

std::string sample_text(const pb_rt_sample& s) {
    const std::string z = (s.flags & PB_RT_HAS_Z) != 0 ? format("%+.2f", s.z) : "-";
    return format("%8llu  %-10s %+9.4f %%  %-6s  z %6s  %8.1f us\n", static_cast<unsigned long long>(s.index),
                  pb_rt_name(PB_RT_NAME_SYMBOL, s.symbol), s.movement_ppm / 1e4, pb_rt_name(PB_RT_NAME_DECISION, s.decision),
                  z.c_str(), static_cast<double>(s.classified_ns - s.request_started_ns) / 1e3);
}

std::string summary_text(const char* source_kind, const pb_rt_status_data& s, const pb_rt_metrics_data& m) {
    const auto count = [](std::uint64_t n) { return static_cast<unsigned long long>(n); };
    std::string out = format("%s (%s): %llu samples from %s in %.1f s, %llu timeouts, %llu dropped\n",
                             pb_rt_name(PB_RT_NAME_OUTCOME, s.outcome), pb_rt_name(PB_RT_NAME_REASON, s.reason),
                             count(s.samples), source_kind, static_cast<double>(m.running_ns) / 1e9, count(m.timeouts),
                             count(s.dropped));
    if (s.capture_state != PB_RT_CAPTURE_NONE)
        out += format("capture %s: %llu of %llu records written, error %s\n",
                      pb_rt_name(PB_RT_NAME_CAPTURE_STATE, s.capture_state), count(s.capture_written),
                      count(s.capture_offered), pb_rt_name(PB_RT_NAME_CAPTURE_ERROR, s.capture_primary_error));
    return out;
}

const char* source_name(std::uint32_t kind) {
    return kind == PB_SOURCE_PHYSICAL_USB ? "physical_usb" : kind == PB_SOURCE_SOFTWARE_FIXTURE ? "software_fixture" : "custom";
}

// Turns SIGINT and SIGTERM into stop requests, also while pb_rt_start is waiting for a
// device. Every thread has the two signals blocked; this one collects them.
class SignalThread {
public:
    SignalThread(const sigset_t& signals, pb_runtime* runtime)
        : thread_([this, signals, runtime] {
              for (int number = 0, stops = 0; ::sigwait(&signals, &number) == 0 && !done_;)
                  pb_rt_request_stop(runtime, stops++ != 0);
          }) {}
    SignalThread(const SignalThread&) = delete;
    SignalThread& operator=(const SignalThread&) = delete;
    ~SignalThread() {
        done_ = true;
        ::pthread_kill(thread_.native_handle(), SIGTERM);  // Wakes sigwait of this thread only.
        thread_.join();
    }

private:
    std::atomic<bool> done_{false};
    std::thread thread_;  // Last: it uses done_.
};

bool put(const std::string& text) { return std::fwrite(text.data(), 1, text.size(), stdout) == text.size(); }

int exit_status(std::uint32_t outcome) {
    switch (outcome) {
        case PB_RT_COMPLETE: return kComplete;
        case PB_RT_CANCELLED: return kCancelled;
        case PB_RT_INCOMPLETE: return kIncomplete;
        default: return kFailed;
    }
}

int finish_output(bool ok) {
    if (std::fflush(stdout) == 0 && ok) return kComplete;
    std::fprintf(stderr, "pulsebridge-runtime: could not write the output\n");
    return kOutputFailed;
}

struct Capability { std::uint64_t bit; const char* name; };
constexpr Capability kCapabilities[] = {
    {PB_RT_CAP_SERIAL, "serial"}, {PB_RT_CAP_CAPTURE, "capture"}, {PB_RT_CAP_REPLAY, "replay"},
    {PB_RT_CAP_SYNTHETIC, "synthetic"}, {PB_RT_CAP_SCHEDULE, "schedule"},
    {PB_RT_CAP_LIVE_CAPTURE, "live_capture"}, {PB_RT_CAP_BATCH_READ, "batch_read"}};

std::string capability_list(const char* quote) {
    std::string out;
    for (const auto& [bit, name] : kCapabilities)
        if ((pb_rt_capabilities() & bit) != 0) out += (out.empty() ? "" : ", ") + std::string(quote) + name + quote;
    return out;
}

int show_version(const Options& options) {
    if (options.json)
        return finish_output(put(Json().text("kind", "version").text("software_version", pb_rt_software_version())
            .number("abi_version", pb_rt_abi_version()).raw("capabilities", '[' + capability_list("\"") + ']').close() + '\n'));
    return finish_output(put(format("pulsebridge-runtime %s (ABI %u)\n", pb_rt_software_version(), pb_rt_abi_version()) +
                             "capabilities: " + capability_list("") + '\n'));
}

int show_config(const pb_rt_config& c) {
    constexpr const char* workloads[] = {"closed_loop", "periodic", "burst", "schedule"};
    constexpr const char* policies[] = {"immediate", "batch", "adaptive", "colocated"};
    const bool serial = c.transport == PB_RT_TRANSPORT_SERIAL;
    Json out;
    out.text("kind", "config").text("software_version", pb_rt_software_version())
        .text("transport", serial ? "serial" : "synthetic").foreign("session_id", c.session_id)
        .number("max_events", c.max_events).number("max_duration_ns", c.max_duration_ns)
        .number("response_timeout_ns", c.response_timeout_ns).real("threshold", true, c.threshold)
        .number("ready_n", c.ready_n).number("sample_capacity", c.sample_capacity)
        .raw("workload", Json().text("kind", workloads[c.workload.kind]).number("interval_ns", c.workload.interval_ns)
            .number("period_ns", c.workload.period_ns).number("burst_events", c.workload.burst_events)
            .number("schedule_length", c.workload.schedule_length).close());
    if (serial)
        out.raw("serial", Json().foreign("port", c.serial.port).number("baud", c.serial.baud)
            .number("board_profile", c.serial.board_profile).number("device_seed", c.serial.device_seed).close());
    else
        out.raw("synthetic", Json().number("seed", c.synthetic.seed).number("read_chunk", c.synthetic.read_chunk)
            .number("reply_delay_ns", c.synthetic.reply_delay_ns).number("corrupt_every", c.synthetic.corrupt_every)
            .number("drop_every", c.synthetic.drop_every).number("stale_every", c.synthetic.stale_every)
            .number("duplicate_every", c.synthetic.duplicate_every)
            .number("disconnect_after", c.synthetic.disconnect_after).close());
    if (c.capture.path_length == 0) return finish_output(put(out.raw("capture", "null").close() + '\n'));
    const auto& f = c.capture;
    return finish_output(put(out.raw("capture", Json().foreign("path", f.path).foreign("capture_id", f.capture_id)
        .boolean("fsync", f.fsync != 0).number("max_pending_records", f.max_pending_records)
        .number("max_pending_bytes", f.max_pending_bytes).number("max_record_bytes", f.max_record_bytes)
        .number("max_file_bytes", f.max_file_bytes).number("max_duration_ns", f.max_duration_ns)
        .number("flush_records", f.flush_records).number("flush_interval_ns", f.flush_interval_ns)
        .text("wake_policy", policies[f.wake_policy]).number("wake_max_batch", f.wake_max_batch)
        .number("wake_budget_ns", f.wake_budget_ns).close()).close() + '\n'));
}

// One check of doctor: runs a session to its event limit and describes what happened.
struct Check {
    const char* name;
    bool passed;
    std::string detail;
};

Check check_session(const char* name, const pulsebridge::Config& config, std::uint64_t events) {
    try {
        pulsebridge::Session session(config);
        session.start();
        std::array<pulsebridge::Sample, 64> buffer;
        std::uint64_t samples = 0;
        std::string source = "no device";
        while (const auto batch = session.read(buffer)) {
            samples += batch.samples.size();
            source = source_name(batch.samples.front().source_kind);
        }
        const bool ended = session.wait(std::chrono::seconds(5));
        const auto status = session.status();
        std::string detail = std::to_string(samples) + " of " + std::to_string(events) + " samples from " + source;
        if (status.capture_state != PB_RT_CAPTURE_NONE)
            detail += ", capture " + std::string(pulsebridge::name(PB_RT_NAME_CAPTURE_STATE, status.capture_state)) + ", " +
                      std::to_string(status.capture_written) + " records";
        if (status.outcome != PB_RT_COMPLETE) detail += ", " + std::string(pulsebridge::name(PB_RT_NAME_REASON, status.reason));
        return {name, ended && status.outcome == PB_RT_COMPLETE && samples == events, detail};
    } catch (const std::system_error& e) {
        return {name, false, e.what()};
    }
}

// A new directory with one file in it; both are gone afterwards.
Check check_capture() {
    const char* parent = std::getenv("TMPDIR");
    std::string directory = std::string(parent != nullptr && *parent != 0 ? parent : "/tmp") + "/pulsebridge-doctor-XXXXXX";
    // A signal ends the program after the files are gone. The check itself is short.
    sigset_t held, before;
    ::sigemptyset(&held);
    for (const int signal : {SIGINT, SIGTERM, SIGHUP}) ::sigaddset(&held, signal);
    ::pthread_sigmask(SIG_BLOCK, &held, &before);
    Check result{"capture", false, ""};
    if (::mkdtemp(directory.data()) == nullptr) {
        result.detail = std::string("temporary directory: ") + std::strerror(errno);
    } else {
        const std::string file = directory + "/capture.jsonl";
        result = check_session("capture", pulsebridge::Config().max_events(100).queue(100).capture(pulsebridge::Capture(file)), 100);
        ::unlink(file.c_str());
        ::rmdir(directory.c_str());
    }
    ::pthread_sigmask(SIG_SETMASK, &before, nullptr);
    return result;
}

int doctor(const Options& options) {
    std::vector<Check> checks;
    checks.push_back({"runtime", pb_rt_abi_version() == PB_RT_ABI_VERSION,
                      "version " + std::string(pulsebridge::software_version()) + ", ABI " + std::to_string(pb_rt_abi_version()) +
                          ", capabilities: " + capability_list("")});
    checks.push_back(check_session("software device", pulsebridge::Config().max_events(100).queue(100), 100));
    checks.push_back(check_capture());
    if (options.config.transport == PB_RT_TRANSPORT_SERIAL) {
        const auto& serial = options.config.serial;
        checks.push_back(check_session("serial device", pulsebridge::Config().max_events(20).queue(20).serial(
            serial.port, serial.baud, serial.board_profile), 20));
    }
    const bool passed = std::all_of(checks.begin(), checks.end(), [](const Check& c) { return c.passed; });
    std::string out, list;
    for (const auto& c : checks) {
        out += format("%-7s %-16s ", c.passed ? "ok" : "FAILED", c.name) + c.detail + '\n';
        list += (list.empty() ? "" : ",") + Json().text("name", c.name).boolean("passed", c.passed)
            .foreign("detail", c.detail.c_str()).close();
    }
    if (options.json)
        out = Json().text("kind", "doctor").text("software_version", pb_rt_software_version()).boolean("passed", passed)
                  .raw("checks", '[' + list + ']').close() + '\n';
    const int written = finish_output(put(out));
    return written != kComplete ? written : passed ? kComplete : kFailed;
}

int run(int argc, char** argv) {
    const Options options = parse(argc, argv);
    if (options.command == Command::version) return show_version(options);
    if (options.command == Command::doctor) {
        ::signal(SIGPIPE, SIG_IGN);
        return doctor(options);
    }
    // A SignalThread collects the signals, and a closed pipe is a write error.
    sigset_t stop_signals;
    sigemptyset(&stop_signals);
    sigaddset(&stop_signals, SIGINT);
    sigaddset(&stop_signals, SIGTERM);
    ::pthread_sigmask(SIG_BLOCK, &stop_signals, nullptr);
    ::signal(SIGPIPE, SIG_IGN);

    pb_runtime* runtime = nullptr;
    if (const int rc = pb_rt_create(&options.config, sizeof options.config, &runtime); rc != 0) {
        std::fprintf(stderr, "pulsebridge-runtime: invalid options: %s\n", std::strerror(rc));
        return rc == EINVAL || rc == ENOTSUP ? kUsage : kFailed;
    }
    if (options.command == Command::config) {  // The runtime has accepted it.
        pb_rt_destroy(runtime);
        return show_config(options.config);
    }
    bool output_ok = true;
    const char* source_kind = options.config.transport == PB_RT_TRANSPORT_SERIAL ? "unknown" : "software_fixture";
    {
        const SignalThread signals(stop_signals, runtime);
        int rc = pb_rt_start(runtime);  // Its result is in the status too.
        std::array<pb_rt_sample, 64> samples;
        while (rc == 0) {
            std::uint32_t count = 0;
            rc = pb_rt_read(runtime, samples.data(), sizeof samples[0], samples.size(), -1, &count);
            if (count != 0) source_kind = source_name(samples[0].source_kind);
            for (std::uint32_t i = 0; options.samples && output_ok && i < count; ++i)
                output_ok = put(options.json ? sample_line(samples[i]) : sample_text(samples[i]));
            // A reader of a slow session sees each sample at once, a fast session writes in blocks.
            if (options.samples && output_ok && count < samples.size()) output_ok = std::fflush(stdout) == 0;
            if (!output_ok) pb_rt_request_stop(runtime, 1);
        }
        pb_rt_wait(runtime, -1);
    }
    pb_rt_status_data status;
    pb_rt_metrics_data metrics;
    pb_rt_status(runtime, &status, sizeof status);
    pb_rt_metrics(runtime, &metrics, sizeof metrics);
    pb_rt_observation observed;
    pb_rt_observe(runtime, &observed, sizeof observed);
    pb_rt_destroy(runtime);
    output_ok = output_ok && put(options.json ? summary_line(source_kind, status, metrics, observed)
                                           : summary_text(source_kind, status, metrics));
    if (finish_output(output_ok) != kComplete) return kOutputFailed;
    if (status.outcome == PB_RT_FAILED)
        std::fprintf(stderr, "pulsebridge-runtime: %s: %s\n", pb_rt_name(PB_RT_NAME_REASON, status.reason),
                     std::strerror(static_cast<int>(status.os_error)));
    return exit_status(status.outcome);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {  // Only an allocation can fail outside the runtime.
        std::fprintf(stderr, "pulsebridge-runtime: %s\n", e.what());
        return kFailed;
    }
}
