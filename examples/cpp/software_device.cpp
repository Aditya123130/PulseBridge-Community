// Reads ten samples of the software device. They are not hardware measurements.
#include <array>
#include <cstdio>
#include <pulsebridge.hpp>

int main() {
    pulsebridge::Session session(pulsebridge::Config().software_device(7).max_events(10));
    session.start();
    std::array<pulsebridge::Sample, 16> buffer;
    while (const auto batch = session.read(buffer)) {
        for (const auto& s : batch.samples)
            std::printf("%llu %s %+.4f %%\n", static_cast<unsigned long long>(s.index),
                        pb_rt_name(PB_RT_NAME_SYMBOL, s.symbol), s.movement_ppm / 1e4);
    }
}
