// Errors as exceptions, and the same error as a value.
#include <array>
#include <cstdio>
#include <pulsebridge.hpp>

int main() {
    const auto config = pulsebridge::Config().serial("/dev/pulsebridge-no-such-port");
    try {
        pulsebridge::Session session(config);
        session.start();
        return 1;
    } catch (const pulsebridge::SessionError& e) {
        std::printf("start failed: %s (system error %d, reason %u)\n", e.what(), e.code().value(), e.reason());
    }
    pulsebridge::Session quiet(config);
    if (quiet.try_start() == 0) return 1;
    std::printf("without an exception: %s\n", pulsebridge::name(PB_RT_NAME_REASON, quiet.status().reason).data());

    try {
        const pulsebridge::Session invalid(pulsebridge::Config().queue(0));
        return 1;
    } catch (const std::system_error& e) {
        std::printf("refused: %s\n", e.what());
    }

    // A device that disappears ends the session. Reading stops, and the status has the cause.
    pulsebridge::Config unplugged;
    unplugged.native.synthetic.disconnect_after = 3;
    pulsebridge::Session session(unplugged);
    session.start();
    std::array<pulsebridge::Sample, 8> buffer;
    while (session.read(buffer)) {}
    if (!session.wait()) return 1;
    std::printf("ended: %s\n", pulsebridge::name(PB_RT_NAME_REASON, session.status().reason).data());
    return session.status().reason != PB_RT_REASON_LINK_LOST;
}
