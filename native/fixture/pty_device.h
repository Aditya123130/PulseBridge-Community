// A software Protocol 3 device behind a pseudo-terminal, for tests, measurements and the
// demonstration without hardware. It follows pi/simulator.py and the firmware: a text
// handshake at 115200 baud, then binary requests and replies. Its traffic goes through
// the kernel's terminal layer, but not through a UART, a USB adapter or an ESP32.
//
// Everything it does follows from its options and seed, except when it does it. What it
// was due to do and when it did it are recorded separately.
#pragma once
#include <fcntl.h>
#include <pthread.h>
#include <sys/prctl.h>
#include <termios.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <vector>

#include "../runtime/stop_token.h"
#include "../runtime/wire.h"

namespace pbfix {

struct DeviceOptions {
    std::uint32_t seed = 1;            // Of the faults and the fragments. The host's handshake seeds the samples.
    std::uint32_t board = 1;
    std::uint32_t boot = 0x53494D33;
    std::uint32_t first_sequence = 1;  // As in the firmware. Set it high to cross the wrap.
    std::uint64_t idle_ns = 2'000'000'000;  // The session ends after this long without a request.
    // Timing of a reply: due reply_delay_ns after its request, later by up to jitter_ns, and
    // after every pause_every-th request by pause_ns more.
    std::uint64_t reply_delay_ns = 0, jitter_ns = 0, pause_every = 0, pause_ns = 0;
    // Writes of at most fragment bytes (random length, 0: whole), fragment_gap_ns apart.
    std::uint32_t fragment = 0;
    std::uint64_t fragment_gap_ns = 0;
    // Faults: n acts on every nth request, 0 is never.
    std::uint64_t corrupt_every = 0;       // Wrong CRC.
    std::uint64_t drop_every = 0;          // No reply.
    std::uint64_t truncate_every = 0;      // The reply stops half way.
    std::uint64_t noise_every = 0;         // 1 to noise_bytes random bytes come first.
    std::uint32_t noise_bytes = 80;
    bool flip_bits = false;                // A copy with one wrong bit comes first: bit n mod 272 for the nth reply.
    bool split_positions = false;          // The nth reply comes in two parts, the first of 1 + (n - 1) mod 33 bytes.
    std::uint64_t bad_field_every = 0;     // A frame with a valid CRC and an unknown symbol comes first.
    std::uint64_t wrong_type_every = 0;    // A frame of an unexpected type comes first.
    std::uint64_t stale_every = 0;         // The reply to another request comes first.
    std::uint64_t old_sequence_every = 0;  // The reply with an earlier sequence number comes first.
    std::uint64_t foreign_boot_every = 0;  // The reply of another boot comes first.
    std::uint64_t duplicate_every = 0;     // The reply comes twice.
    std::uint64_t repeat_sequence_every = 0;  // The reply repeats the previous sequence number.
    std::uint64_t skip_sequence_every = 0;    // One sequence number is left out.
    std::uint64_t reboot_every = 0;        // The session ends and the boot identity changes.
    std::uint64_t hangup_after = 0;        // The terminal closes instead of the reply after this request.
    bool hangup_half_way = false;          // ... after half of the reply.
    bool deaf = false;                     // Never reads.
    bool silent = false;                   // Reads, never answers.
    bool chatter = false;                  // Answers the handshake with endless other lines.
    std::uint32_t boot_messages = 0;       // Text lines before the acknowledgement, one of them too long.
    std::string before_ack;                // Written before the acknowledgement.
    bool bad_ack = false;                  // The acknowledgement has a wrong CRC.
    bool ignore_rate = false;              // Accept requests whatever the terminal's settings are.
    bool record = false;                   // Keep all bytes written after the handshake.
};

struct DeviceReport {
    std::uint64_t handshakes = 0, requests = 0, repeated = 0, rejected = 0, wrong_settings = 0, replies = 0;
    std::uint64_t reused_nonces = 0;  // Handshakes with the nonce of the session before.
    std::uint64_t bytes_rx = 0, bytes_tx = 0, reads = 0, writes = 0;
    std::vector<std::uint32_t> late_ns;  // Per reply: first write minus due time. Saturates at 4.29 s.
    std::vector<std::uint8_t> written;   // With record.
};

class PtyDevice {
public:
    explicit PtyDevice(const DeviceOptions& options) : o_(options), random_(options.seed != 0 ? options.seed : 1) {
        master_ = pbrt::Descriptor(::posix_openpt(O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC));
        std::array<char, 64> name{};
        if (master_.get() < 0 || ::grantpt(master_.get()) != 0 || ::unlockpt(master_.get()) != 0 ||
            ::ptsname_r(master_.get(), name.data(), name.size()) != 0)
            throw std::system_error(errno, std::generic_category(), "pseudo-terminal");
        // Held open, so the terminal exists between two sessions of the host.
        slave_ = pbrt::Descriptor(::open(name.data(), O_RDWR | O_NOCTTY | O_CLOEXEC));
        if (slave_.get() < 0) throw std::system_error(errno, std::generic_category(), name.data());
        path_ = name.data();
        report_.late_ns.reserve(1 << 16);
        restart(42);
        thread_ = std::thread([this]() noexcept { serve(); });
    }
    PtyDevice(const PtyDevice&) = delete;
    PtyDevice& operator=(const PtyDevice&) = delete;
    ~PtyDevice() { [[maybe_unused]] const auto& report = stop(); }

    [[nodiscard]] const std::string& path() const noexcept { return path_; }
    // Ends the device and hangs the terminal up. The report is complete afterwards.
    const DeviceReport& stop() {
        stop_.signal();
        if (thread_.joinable()) thread_.join();
        return report_;
    }
    // A deaf device starts to listen.
    void listen() noexcept { listening_.signal(); }

private:
    [[nodiscard]] static bool every(std::uint64_t n, std::uint64_t request) noexcept { return n != 0 && request % n == 0; }
    static std::uint32_t next(std::uint32_t& state) noexcept {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        return state;
    }

    void serve() noexcept {
        ::pthread_setname_np(::pthread_self(), "pb-pty-device");
        ::prctl(PR_SET_TIMERSLACK, 1UL);
        if (o_.deaf) {
            while (!listening_.requested() && stop_.wait(pbrt::now_ns() + 1'000'000) == ETIMEDOUT) {}
        }
        std::array<std::uint8_t, 4096> chunk;
        while (stop_.wait(pbrt::kNever, master_.get(), POLLIN) == 0) {
            const auto count = ::read(master_.get(), chunk.data(), chunk.size());
            if (count < 0 && (errno == EAGAIN || errno == EINTR)) continue;
            if (count <= 0) break;
            ++report_.reads;
            report_.bytes_rx += static_cast<std::uint64_t>(count);
            const auto now = pbrt::now_ns();
            if (active_ && now - last_ns_ > o_.idle_ns) end_session();
            for (std::size_t i = 0; i < static_cast<std::size_t>(count); ++i) {
                if (active_ ? !frame_byte(chunk[i], now) : !line_byte(static_cast<char>(chunk[i]))) return hang_up();
            }
        }
        hang_up();
    }

    void hang_up() noexcept {
        master_.reset();
        slave_.reset();
    }
    void end_session() noexcept {
        active_ = false;
        used_ = 0;
    }

    void restart(std::uint32_t seed) noexcept {
        samples_ = seed;
        sequence_ = o_.first_sequence - 1;
        generated_ = 0;
        counts_ = {};
    }

    // The host must have set raw 8N1 at the right rate: a UART would receive garbage.
    [[nodiscard]] bool settings(std::uint32_t baud) noexcept {
        if (o_.ignore_rate) return true;
        termios t{};
        const speed_t rate = baud == 921600 ? B921600 : baud == 460800 ? B460800 : B115200;
        const bool right = ::tcgetattr(slave_.get(), &t) == 0 && ::cfgetispeed(&t) == rate && ::cfgetospeed(&t) == rate &&
                           (t.c_lflag & (ICANON | ECHO | ISIG)) == 0 && (t.c_iflag & (IXON | IXOFF | ICRNL | INLCR)) == 0 &&
                           (t.c_oflag & OPOST) == 0 &&
                           (t.c_cflag & (CSIZE | PARENB | CSTOPB | CRTSCTS)) == CS8;
        if (!right) ++report_.wrong_settings;
        return right;
    }

    // These return false when the device must hang up or stop.
    bool line_byte(char c) noexcept {
        if (c != '\n') {
            if (used_ < 96) line_[used_++] = c;  // 96: too long, discarded at the newline.
            return true;
        }
        const std::string_view line(line_.data(), used_);
        const bool whole = used_ <= 95;
        used_ = 0;
        unsigned nonce = 0, baud = 0, seed = 0, check = 0;
        char mode = 0;
        int body = 0;
        std::array<char, 97> text{};
        line.copy(text.data(), text.size() - 1);
        if (!whole || std::sscanf(text.data(), "H,3,%8X,%c,%u,%u%n*%4X", &nonce, &mode, &baud, &seed, &body, &check) != 5 ||
            check != pb_dp_crc16(reinterpret_cast<const std::uint8_t*>(text.data()), static_cast<std::size_t>(body)) ||
            mode != 'B' || (baud != 460800 && baud != 921600) || !settings(115200))
            return true;
        ++report_.handshakes;
        if (nonce == nonce_) ++report_.reused_nonces;
        if (o_.silent) return true;
        std::string out = o_.before_ack;
        for (std::uint32_t i = 0; i < o_.boot_messages; ++i)
            out += i == 1 ? std::string(300, 'x') + "\n" : "boot message " + std::to_string(i) + "\r\n";
        while (o_.chatter && send(as_bytes("A,3,00000000,B,460800,00000000,1*0000\n"))) {}
        if (o_.chatter) return false;
        std::array<char, 64> ack{};
        const int length = std::snprintf(ack.data(), ack.size(), "A,3,%08X,B,%u,%08X,%u", nonce, baud, o_.boot + reboots_, o_.board);
        const auto crc = pb_dp_crc16(reinterpret_cast<const std::uint8_t*>(ack.data()), static_cast<std::size_t>(length));
        std::snprintf(ack.data() + length, ack.size() - static_cast<std::size_t>(length), "*%04X\n", (crc ^ (o_.bad_ack ? 1u : 0u)));
        out += ack.data();
        active_ = !o_.bad_ack;
        nonce_ = nonce;
        baud_ = baud;
        if (seed != 0) restart(seed);  // Without a seed the firmware continues its series.
        answered_ = false;
        last_ns_ = pbrt::now_ns();
        return send_pieces(as_bytes(out));
    }

    static std::span<const std::uint8_t> as_bytes(std::string_view text) noexcept {
        return {reinterpret_cast<const std::uint8_t*>(text.data()), text.size()};
    }

    bool frame_byte(std::uint8_t c, std::uint64_t now) noexcept {
        line_[used_++] = static_cast<char>(c);
        while (used_ >= pbrt::wire::kRequest) {
            std::uint32_t nonce = 0, request = 0;
            if (pbrt::wire::read_request({reinterpret_cast<const std::uint8_t*>(line_.data()), pbrt::wire::kRequest}, nonce, request)) {
                used_ = 0;
                return answer(nonce, request, now);
            }
            ++report_.rejected;
            std::memmove(line_.data(), line_.data() + 1, --used_);
        }
        return true;
    }

    bool answer(std::uint32_t nonce, std::uint32_t request, std::uint64_t now) noexcept {
        if (!settings(baud_) || nonce != nonce_) {
            ++report_.rejected;
            return true;
        }
        if (answered_ && request == last_request_) {
            ++report_.repeated;
            last_ns_ = now;
            return send({frame_.data(), frame_.size()});
        }
        if (answered_ && request - last_request_ >= 0x80000000u) return true;
        const auto n = ++report_.requests;
        answered_ = true;
        last_request_ = request;
        last_ns_ = now;
        if (every(o_.skip_sequence_every, n)) ++sequence_;
        if (!every(o_.repeat_sequence_every, n)) ++sequence_;
        const std::uint32_t symbol = generated_++ % 6;
        const std::uint32_t k = ++counts_[symbol];
        std::int32_t movement = static_cast<std::int32_t>(next(samples_) % 10001) - 5000;
        movement += static_cast<std::int32_t>(next(samples_) % 10001) - 5000;
        if (k % 17 == 0) {
            movement = 24000 + static_cast<std::int32_t>(next(samples_) % 10001);
            if (k / 17 % 2 == 0) movement = -movement;
        }
        const pbrt::wire::Response reply{nonce, request, o_.boot + reboots_, sequence_, static_cast<std::uint32_t>(now / 1000),
                                         movement, symbol};
        pbrt::wire::write_response(frame_.data(), reply);

        auto due = now + o_.reply_delay_ns;
        if (o_.jitter_ns != 0) due += next(random_) % o_.jitter_ns;
        if (every(o_.pause_every, n)) due += o_.pause_ns;
        if (due > now && stop_.wait(due) != ETIMEDOUT) return false;

        const bool hangup = o_.hangup_after != 0 && n > o_.hangup_after;
        if (hangup && !o_.hangup_half_way) return false;
        if (o_.silent || every(o_.drop_every, n)) return true;
        out_.clear();
        if (every(o_.noise_every, n)) {
            for (auto left = 1 + next(random_) % std::max(1u, o_.noise_bytes); left != 0; --left) out_.push_back(static_cast<std::uint8_t>(next(random_) >> 11));
        }
        const auto frame = [this](auto change) {
            auto copy = frame_;
            change(copy.data());
            pbrt::wire::put(copy.data() + 32, pb_dp_crc16(copy.data(), 32), 2);
            out_.insert(out_.end(), copy.begin(), copy.end());
        };
        if (every(o_.bad_field_every, n)) frame([](std::uint8_t* f) { f[28] = 6; });
        if (every(o_.wrong_type_every, n)) frame([](std::uint8_t* f) { f[3] = 1; });
        if (every(o_.stale_every, n)) frame([&](std::uint8_t* f) { pbrt::wire::put(f + 8, request - 1, 4); });
        if (n > 2 && every(o_.old_sequence_every, n)) frame([&](std::uint8_t* f) { pbrt::wire::put(f + 16, reply.sequence - 2, 4); });
        if (every(o_.foreign_boot_every, n)) frame([&](std::uint8_t* f) { pbrt::wire::put(f + 12, reply.boot ^ 1, 4); });
        if (o_.flip_bits) {
            out_.insert(out_.end(), frame_.begin(), frame_.end());
            const auto bit = n % (8 * pbrt::wire::kResponse);
            out_[out_.size() - pbrt::wire::kResponse + bit / 8] ^= static_cast<std::uint8_t>(1u << bit % 8);
        }
        out_.insert(out_.end(), frame_.begin(), frame_.end());
        if (every(o_.corrupt_every, n)) out_.back() ^= 0xff;
        if (every(o_.duplicate_every, n)) out_.insert(out_.end(), frame_.begin(), frame_.end());
        if (every(o_.truncate_every, n) || hangup) out_.resize(out_.size() - 17);
        const auto late = pbrt::now_ns() - due;
        if (report_.late_ns.size() < report_.late_ns.capacity())
            report_.late_ns.push_back(static_cast<std::uint32_t>(std::min<std::uint64_t>(late, 0xffffffffu)));
        ++report_.replies;
        std::span<const std::uint8_t> rest = out_;
        if (o_.split_positions) {
            const auto first = std::min<std::size_t>(out_.size(), 1 + (n - 1) % (pbrt::wire::kResponse - 1));
            if (!send(rest.first(first)) || stop_.wait(pbrt::now_ns() + o_.fragment_gap_ns) != ETIMEDOUT) return false;
            rest = rest.subspan(first);
        }
        if (!send_pieces(rest)) return false;
        if (hangup) return false;
        if (every(o_.reboot_every, n)) {
            ++reboots_;
            restart(42);
            end_session();
        }
        return true;
    }

    bool send_pieces(std::span<const std::uint8_t> data) noexcept {
        while (o_.fragment != 0 && !data.empty()) {
            const auto size = std::min<std::size_t>(data.size(), 1 + next(random_) % o_.fragment);
            if (!send(data.first(size))) return false;
            data = data.subspan(size);
            if (!data.empty() && o_.fragment_gap_ns != 0 && stop_.wait(pbrt::now_ns() + o_.fragment_gap_ns) != ETIMEDOUT)
                return false;
        }
        return send(data);
    }

    bool send(std::span<const std::uint8_t> data) noexcept {
        while (!data.empty()) {
            const auto written = ::write(master_.get(), data.data(), data.size());
            if (written > 0) {
                ++report_.writes;
                report_.bytes_tx += static_cast<std::uint64_t>(written);
                const auto part = data.first(static_cast<std::size_t>(written));
                if (o_.record && active_ && report_.requests != 0) report_.written.insert(report_.written.end(), part.begin(), part.end());
                data = data.subspan(part.size());
                continue;
            }
            if (errno != EAGAIN && errno != EINTR) return false;
            if (stop_.wait(pbrt::kNever, master_.get(), POLLOUT) != 0) return false;
        }
        return true;
    }

    const DeviceOptions o_;
    std::uint32_t random_;
    pbrt::StopToken stop_, listening_;
    pbrt::Descriptor master_, slave_;
    std::string path_;
    DeviceReport report_;

    // The device thread's own.
    bool active_ = false, answered_ = false;
    std::uint32_t nonce_ = 0, baud_ = 0, samples_ = 42, sequence_ = 0, generated_ = 0, last_request_ = 0, reboots_ = 0;
    std::uint64_t last_ns_ = 0;
    std::array<std::uint32_t, 6> counts_{};
    std::array<char, 97> line_{};
    std::size_t used_ = 0;
    std::array<std::uint8_t, pbrt::wire::kResponse> frame_{};
    std::vector<std::uint8_t> out_;
    std::thread thread_;
};

}  // namespace pbfix
