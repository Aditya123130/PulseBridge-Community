// Small shared pieces: clock, descriptor ownership, signal mask, identifiers.
#pragma once
#include <signal.h>
#include <time.h>
#include <unistd.h>

#include <array>
#include <cstdint>
#include <string>
#include <utility>

namespace pbrt {

constexpr std::uint64_t kSecond = 1'000'000'000;
constexpr std::uint64_t kHour = 3600 * kSecond;
constexpr std::uint64_t kNever = ~std::uint64_t{0};

inline std::uint64_t clock_ns(clockid_t clock) noexcept {
    timespec t{};
    ::clock_gettime(clock, &t);
    return static_cast<std::uint64_t>(t.tv_sec) * kSecond + static_cast<std::uint64_t>(t.tv_nsec);
}
inline std::uint64_t now_ns() noexcept { return clock_ns(CLOCK_MONOTONIC); }

inline std::uint64_t add_saturating(std::uint64_t a, std::uint64_t b) noexcept { return b > kNever - a ? kNever : a + b; }
inline std::uint64_t multiply_saturating(std::uint64_t a, std::uint64_t b) noexcept {
    return a != 0 && b > kNever / a ? kNever : a * b;
}

// Sole owner of a file descriptor.
class Descriptor {
public:
    Descriptor() noexcept = default;
    explicit Descriptor(int fd) noexcept : fd_(fd) {}
    Descriptor(Descriptor&& other) noexcept : fd_(std::exchange(other.fd_, -1)) {}
    Descriptor& operator=(Descriptor&& other) noexcept {
        if (this != &other) {
            reset();
            fd_ = std::exchange(other.fd_, -1);
        }
        return *this;
    }
    ~Descriptor() { reset(); }
    [[nodiscard]] int get() const noexcept { return fd_; }
    [[nodiscard]] int release() noexcept { return std::exchange(fd_, -1); }
    void reset() noexcept {
        if (fd_ >= 0) ::close(std::exchange(fd_, -1));  // Never retried: Linux has released it.
    }

private:
    int fd_ = -1;
};

// Blocks asynchronous signals while a thread is created, so it inherits the mask and
// the host's threads keep receiving them. Faults stay deliverable.
class BlockedSignals {
public:
    BlockedSignals() noexcept {
        sigset_t blocked;
        sigfillset(&blocked);
        for (const int fault : {SIGSEGV, SIGBUS, SIGFPE, SIGILL, SIGABRT, SIGTRAP}) sigdelset(&blocked, fault);
        active_ = pthread_sigmask(SIG_SETMASK, &blocked, &previous_) == 0;
    }
    BlockedSignals(const BlockedSignals&) = delete;
    BlockedSignals& operator=(const BlockedSignals&) = delete;
    ~BlockedSignals() {
        if (active_) pthread_sigmask(SIG_SETMASK, &previous_, nullptr);
    }

private:
    sigset_t previous_;
    bool active_ = false;
};

constexpr std::size_t kUuid = 36;
[[nodiscard]] bool is_uuid(const char* text) noexcept;  // Lowercase; reads at most 36 characters.
[[nodiscard]] std::string random_uuid();                // Version 4. Throws std::system_error.
[[nodiscard]] std::uint32_t random_nonce();             // Nonzero. Throws std::system_error.

}  // namespace pbrt
