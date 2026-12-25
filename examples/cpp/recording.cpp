// Records a part of a running session: recording NEW_FILE. Any PulseBridge reader can open it.
#include <chrono>
#include <cstdio>
#include <thread>
#include <pulsebridge.hpp>

using namespace std::chrono_literals;

int main(int argc, char** argv) {
    if (argc != 2) return std::fprintf(stderr, "usage: recording NEW_FILE\n"), 2;
    pulsebridge::Session session(pulsebridge::Config().every(1ms));
    session.start();
    std::this_thread::sleep_for(50ms);  // These samples are not recorded.
    session.start_capture(pulsebridge::Capture(argv[1]).batch(16).fsync());
    std::this_thread::sleep_for(200ms);
    session.stop_capture();
    if (!session.wait_capture(5s)) return std::fprintf(stderr, "the disk is not ready\n"), 1;
    const auto status = session.status();
    std::printf("%s: %lu records\n", pulsebridge::name(PB_RT_NAME_CAPTURE_STATE, status.capture_state).data(),
                static_cast<unsigned long>(status.capture_written));
    return status.capture_state != PB_RT_CAPTURE_COMPLETE;
}
