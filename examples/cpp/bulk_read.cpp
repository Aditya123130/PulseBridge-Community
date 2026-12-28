// Reads in blocks: fewer wake-ups per sample, and a later first sample.
#include <chrono>
#include <cstdio>
#include <vector>
#include <pulsebridge.hpp>

using namespace std::chrono_literals;

int main() {
    pulsebridge::Session session(pulsebridge::Config().max_events(20000).queue(4096));
    session.start();
    std::vector<pulsebridge::Sample> buffer(256);
    unsigned long samples = 0, reads = 0;
    // Waits for 64 samples, but never longer than 10 ms, and takes up to 256.
    while (const auto batch = session.read(buffer, 10ms, 64)) {
        samples += batch.samples.size();
        ++reads;
    }
    const auto status = session.status();
    std::printf("%lu samples in %lu reads, %lu dropped\n", samples, reads, static_cast<unsigned long>(status.dropped));
    return samples + status.dropped != 20000;
}
