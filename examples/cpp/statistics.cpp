// Counters and times of a session. A count of 0 means that nothing was measured.
#include <array>
#include <chrono>
#include <cstdio>
#include <pulsebridge.hpp>

using namespace std::chrono_literals;

int main() {
    pulsebridge::Session session(pulsebridge::Config().every(1ms).max_events(200));
    session.start();
    std::array<pulsebridge::Sample, 64> buffer;
    while (session.read(buffer)) {}
    if (!session.wait(5s)) return 1;
    const auto metrics = session.metrics();
    const auto seen = session.observe();
    const auto number = [](std::uint64_t n) { return static_cast<unsigned long>(n); };
    std::printf("requests %lu, replies %lu, timeouts %lu\n", number(metrics.requests), number(metrics.responses), number(metrics.timeouts));
    if (metrics.exchange.count != 0)
        std::printf("exchange: mean %lu ns, longest %lu ns\n", number(metrics.exchange.sum_ns / metrics.exchange.count),
                    number(metrics.exchange.max_ns));
    std::printf("queue: at most %lu of %lu samples\n", number(seen.queue_high_water), number(seen.queue_capacity));
    for (const auto& event : session.events())
        std::printf("event %lu %s\n", number(event.sequence), pulsebridge::name(PB_RT_NAME_EVENT, event.code).data());
    return metrics.responses != 200;
}
