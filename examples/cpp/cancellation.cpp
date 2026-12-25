// Ends a read that is waiting, from another thread.
#include <array>
#include <chrono>
#include <cstdio>
#include <thread>
#include <pulsebridge.hpp>

using namespace std::chrono_literals;

int main() {
    pulsebridge::Session session(pulsebridge::Config().every(1h));  // The second sample would take an hour.
    session.start();
    std::jthread other([&session] {
        std::this_thread::sleep_for(100ms);
        session.cancel();  // stop() would keep the samples that are queued.
    });
    std::array<pulsebridge::Sample, 8> buffer;
    unsigned samples = 0;
    while (const auto batch = session.read(buffer)) samples += static_cast<unsigned>(batch.samples.size());
    if (!session.wait(5s)) return 1;
    const auto status = session.status();
    std::printf("%s after %u sample(s)\n", pulsebridge::name(PB_RT_NAME_OUTCOME, status.outcome).data(), samples);
    return status.cancel_requested == 0;
}
