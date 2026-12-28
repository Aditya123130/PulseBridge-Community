// A live session for one second: live_session [PORT]. Without a port it uses the software device.
#include <array>
#include <chrono>
#include <cstdio>
#include <pulsebridge.hpp>

using namespace std::chrono_literals;

int main(int argc, char** argv) {
    pulsebridge::Config config;
    config.every(50ms).max_duration(1s);
    if (argc > 1) config.serial(argv[1]);
    pulsebridge::Session session(config);
    session.start();  // About 2.4 seconds with a serial port.
    std::array<pulsebridge::Sample, 64> buffer;
    unsigned samples = 0;
    while (const auto batch = session.read(buffer)) samples += static_cast<unsigned>(batch.samples.size());
    std::printf("%u samples\n", samples);
    return samples == 0;
}
