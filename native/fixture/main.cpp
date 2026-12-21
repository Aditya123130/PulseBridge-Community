// pulsebridge-pty-device: a software device behind a pseudo-terminal. It prints the
// terminal's path, serves until SIGINT, SIGTERM or --seconds, and prints a JSON report.
// docs/V85_A2_NATIVE_SERIAL_USER_GUIDE.md shows how to use it with pulsebridge-runtime.
#include <signal.h>

#include <charconv>
#include <cstdio>
#include <exception>
#include <functional>
#include <string_view>

#include "../json.h"
#include "pty_device.h"

namespace {

using pbfix::DeviceOptions;

struct Number {
    const char* name;
    const char* help;
    std::function<void(DeviceOptions&, std::uint64_t)> set;
};

#define PB_FIELD(field, scale) [](DeviceOptions& o, std::uint64_t v) { o.field = static_cast<decltype(o.field)>(v * (scale)); }
const Number kNumbers[] = {
    {"--seed", "seed of the faults and fragments (1)", PB_FIELD(seed, 1)},
    {"--board", "board profile, 1 to 5 (1)", PB_FIELD(board, 1)},
    {"--first-sequence", "first sequence number (1)", PB_FIELD(first_sequence, 1)},
    {"--reply-delay-us", "time from a request to its reply", PB_FIELD(reply_delay_ns, 1000)},
    {"--jitter-us", "random extra delay, below N", PB_FIELD(jitter_ns, 1000)},
    {"--pause-every", "every nth reply waits --pause-us more", PB_FIELD(pause_every, 1)},
    {"--pause-us", "the length of that pause", PB_FIELD(pause_ns, 1000)},
    {"--fragment", "write replies in random pieces of 1 to N bytes", PB_FIELD(fragment, 1)},
    {"--fragment-gap-us", "time between two pieces", PB_FIELD(fragment_gap_ns, 1000)},
    {"--corrupt-every", "every nth reply has a wrong CRC", PB_FIELD(corrupt_every, 1)},
    {"--drop-every", "every nth request gets no reply", PB_FIELD(drop_every, 1)},
    {"--truncate-every", "every nth reply stops half way", PB_FIELD(truncate_every, 1)},
    {"--noise-every", "random bytes before every nth reply", PB_FIELD(noise_every, 1)},
    {"--bad-field-every", "an invalid frame before every nth reply", PB_FIELD(bad_field_every, 1)},
    {"--wrong-type-every", "an unexpected frame before every nth reply", PB_FIELD(wrong_type_every, 1)},
    {"--stale-every", "an old reply before every nth reply", PB_FIELD(stale_every, 1)},
    {"--old-sequence-every", "an earlier sequence number before every nth reply", PB_FIELD(old_sequence_every, 1)},
    {"--duplicate-every", "every nth reply comes twice", PB_FIELD(duplicate_every, 1)},
    {"--skip-sequence-every", "a sequence gap before every nth reply", PB_FIELD(skip_sequence_every, 1)},
    {"--hangup-after", "close the terminal after N requests", PB_FIELD(hangup_after, 1)},
};
#undef PB_FIELD

[[noreturn]] void usage(const char* message, std::string_view what) {
    std::fprintf(stderr, "pulsebridge-pty-device: %s: %.*s\nTry --help.\n", message, static_cast<int>(what.size()), what.data());
    std::exit(2);
}

std::string percentiles(std::vector<std::uint32_t> values) {
    std::ranges::sort(values);
    std::string out = "{\"count\":";
    pb::append_integer(out, values.size());
    const auto at = [&](std::size_t per_mille) { return values.empty() ? 0u : values[(values.size() - 1) * per_mille / 1000]; };
    for (const auto& [name, share] : {std::pair{"p50", 500}, {"p95", 950}, {"p99", 990}, {"p999", 999}, {"max", 1000}}) {
        out += std::string(",\"") + name + "\":";
        pb::append_integer(out, at(static_cast<std::size_t>(share)));
    }
    return out + '}';
}

int run(int argc, char** argv) {
    DeviceOptions options;
    std::uint64_t seconds = 0;
    for (int i = 1; i < argc; ++i) {
        const std::string_view name = argv[i];
        if (name == "--help") {
            std::puts("Usage: pulsebridge-pty-device [--seconds N] [options]\n"
                      "A software Protocol 3 device behind a pseudo-terminal. It is not hardware.\n"
                      "It prints the terminal's path, then a JSON report when it is stopped.\n");
            for (const auto& number : kNumbers) std::printf("  %-22s N  %s\n", number.name, number.help);
            return std::fflush(stdout) == 0 ? 0 : 1;
        }
        const auto* number = std::ranges::find_if(kNumbers, [&](const Number& n) { return name == n.name; });
        if (number == std::end(kNumbers) && name != "--seconds") usage("unknown option", name);
        if (++i == argc) usage("missing value", name);
        const std::string_view text = argv[i];
        std::uint64_t value = 0;
        const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
        if (error != std::errc() || end != text.data() + text.size() || value > 0xffffffffu) usage("not a valid number", text);
        if (name == "--seconds") seconds = value;
        else number->set(options, value);
    }
    if (options.board < 1 || options.board > 5) usage("not a board profile", "--board");
    sigset_t signals;
    sigemptyset(&signals);
    sigaddset(&signals, SIGINT);
    sigaddset(&signals, SIGTERM);
    ::pthread_sigmask(SIG_BLOCK, &signals, nullptr);
    pbfix::PtyDevice device(options);
    std::puts(device.path().c_str());
    std::fflush(stdout);
    const timespec limit{static_cast<time_t>(seconds), 0};
    while (::sigtimedwait(&signals, nullptr, seconds != 0 ? &limit : nullptr) < 0 && errno == EINTR) {}
    const auto& r = device.stop();
    std::string out = "{\"kind\":\"device\",\"source_kind\":\"software_fixture\"";
    for (const auto& [key, value] : {std::pair{"handshakes", r.handshakes}, {"requests", r.requests}, {"repeated", r.repeated},
                                     {"rejected", r.rejected}, {"wrong_settings", r.wrong_settings}, {"replies", r.replies},
                                     {"bytes_rx", r.bytes_rx}, {"bytes_tx", r.bytes_tx}, {"reads", r.reads}, {"writes", r.writes}}) {
        out += std::string(",\"") + key + "\":";
        pb::append_integer(out, value);
    }
    std::printf("%s,\"reply_late_ns\":%s}\n", out.c_str(), percentiles(r.late_ns).c_str());
    return std::fflush(stdout) == 0 ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception& e) {
        std::fprintf(stderr, "pulsebridge-pty-device: %s\n", e.what());
        return 1;
    }
}
