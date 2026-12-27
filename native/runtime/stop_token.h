// The control channel from host threads to the acquisition thread: one flag and one
// eventfd. Any thread may signal; only the acquisition thread waits.
#pragma once
#include <poll.h>
#include <sys/eventfd.h>

#include <atomic>
#include <cerrno>
#include <system_error>

#include "support.h"

namespace pbrt {

class StopToken {
public:
    StopToken() : event_(::eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK)) {
        if (event_.get() < 0) throw std::system_error(errno, std::generic_category(), "eventfd");
    }
    // Never blocks. Later signals change nothing.
    void signal() noexcept {
        if (requested_.exchange(true, std::memory_order_acq_rel)) return;
        const std::uint64_t one = 1;
        [[maybe_unused]] const auto written = ::write(event_.get(), &one, sizeof one);
    }
    [[nodiscard]] bool requested() const noexcept { return requested_.load(std::memory_order_acquire); }

    // ECANCELED once signalled, ETIMEDOUT at the deadline (kNever: none), 0 when fd has
    // one of the events (or an error to collect), or the errno of a failed poll.
    [[nodiscard]] int wait(std::uint64_t deadline, int fd = -1, short events = 0) const noexcept {
        while (true) {
            if (requested()) return ECANCELED;
            const auto now = now_ns();
            const auto left = now >= deadline ? 0 : deadline - now;
            if (left == 0 && fd < 0) return ETIMEDOUT;
            const timespec timeout{static_cast<time_t>(left / kSecond), static_cast<long>(left % kSecond)};
            pollfd fds[2] = {{event_.get(), POLLIN, 0}, {fd, events, 0}};
            const int ready = ::ppoll(fds, fd < 0 ? 1 : 2, deadline == kNever ? nullptr : &timeout, nullptr);
            if (ready < 0 && errno != EINTR) return errno;
            if (ready > 0) return fds[0].revents != 0 ? ECANCELED : 0;
            if (ready == 0 && now_ns() >= deadline) return ETIMEDOUT;
        }
    }

private:
    std::atomic<bool> requested_{false};
    Descriptor event_;
};

}  // namespace pbrt
