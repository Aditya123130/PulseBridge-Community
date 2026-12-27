#include "serial_transport.h"

#include <fcntl.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <termios.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <string_view>

#include "../pb_capture.h"
#include "../pb_dataplane.h"

namespace pbrt {

namespace {

constexpr std::uint32_t kBaseBaud = 115200;  // The handshake always uses it.
// Reads that find nothing although the port was reported readable. A driver that keeps
// doing this would otherwise turn the wait into a busy loop.
constexpr int kEmptyReads = 16;

speed_t speed(std::uint32_t baud) noexcept {
    return baud == 921600 ? B921600 : baud == 460800 ? B460800 : B115200;
}

std::uint16_t crc(std::string_view text) noexcept {
    return pb_dp_crc16(reinterpret_cast<const std::uint8_t*>(text.data()), text.size());
}

// Only digits, as in pi/protocol.py: no sign, no space, no prefix.
bool hex(std::string_view text, std::uint32_t& value) noexcept {
    value = 0;
    for (const char c : text) {
        const int digit = c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
        if (digit < 0) return false;
        value = value << 4 | static_cast<std::uint32_t>(digit);
    }
    return true;
}

// A,3,<nonce>,B,<baud>,<boot, 8 hex digits>,<board, 1..5>*<CRC, 4 hex digits>
bool parse_ack(std::string_view line, std::string_view expected, std::uint32_t& boot, std::uint32_t& board) noexcept {
    while (!line.empty() && line.back() == '\r') line.remove_suffix(1);
    std::uint32_t check = 0;
    if (line.size() != expected.size() + 15 || !line.starts_with(expected)) return false;
    const auto body = line.substr(0, line.size() - 5);
    const auto fields = body.substr(expected.size());  // "XXXXXXXX,N"
    if (line[body.size()] != '*' || !hex(line.substr(body.size() + 1), check) || check != crc(body)) return false;
    if (!hex(fields.substr(0, 8), boot) || fields[8] != ',' || fields[9] < '1' || fields[9] > '5') return false;
    board = static_cast<std::uint32_t>(fields[9] - '0');
    return true;
}

// Says what the samples may be called. Only a USB serial adapter or a USB CDC device
// is "physical_usb"; a pseudo-terminal always has software at its other end.
std::uint32_t kind_of(dev_t device) noexcept {
    const auto number = major(device);
    if (number >= 136 && number <= 143) return PB_SOURCE_SOFTWARE_FIXTURE;  // Unix98 pseudo-terminals.
    if (number == 166 || number == 188) return PB_SOURCE_PHYSICAL_USB;      // ttyACM, ttyUSB.
    return PB_SOURCE_CUSTOM;
}

}  // namespace

int SerialTransport::open(const StopToken& stop) noexcept {
    if (stop.requested()) return ECANCELED;
    // Look first: opening some devices has effects of its own.
    struct stat info {};
    if (::stat(port_.c_str(), &info) != 0) return errno;
    if (!S_ISCHR(info.st_mode)) return ENOTTY;
    Descriptor fd;
    do {
        fd = Descriptor(::open(port_.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC));
    } while (fd.get() < 0 && errno == EINTR && !stop.requested());
    if (fd.get() < 0) return errno == EINTR ? ECANCELED : errno;
    // The advisory lock pyserial takes with exclusive=True, so the two never share a port.
    if (::flock(fd.get(), LOCK_EX | LOCK_NB) != 0) return errno == EWOULDBLOCK ? EBUSY : errno;
    port_fd_ = std::move(fd);
    source_kind_ = kind_of(info.st_rdev);
    // The session rate is tried here, so a port that lacks it fails before the handshake,
    // and a device that is no terminal fails with ENOTTY.
    int rc = configure(config_.baud);
    if (rc == 0) rc = configure(kBaseBaud);
    if (rc != 0) {
        close();
        return rc;
    }
    // As in the Python transport: both lines low, so an ESP32 is not held in reset. A
    // pseudo-terminal has no such lines.
    const int lines = TIOCM_DTR | TIOCM_RTS;
    if (::ioctl(port_fd_.get(), TIOCMBIC, &lines) != 0 && errno != ENOTTY && errno != EINVAL) {
        rc = errno;
        close();
        return rc;
    }
    last_write_ns_ = now_ns();
    return 0;
}

// Raw 8N1 without flow control. tcsetattr succeeds when any part was applied, so the
// result is read back; a port that kept something else is not supported.
int SerialTransport::configure(std::uint32_t baud) const noexcept {
    termios wanted{};
    if (::tcgetattr(port_fd_.get(), &wanted) != 0) return errno;
    ::cfmakeraw(&wanted);
    wanted.c_iflag &= ~static_cast<tcflag_t>(IXOFF | IXANY | INPCK);
    wanted.c_cflag &= ~static_cast<tcflag_t>(CSIZE | CSTOPB | PARENB | CRTSCTS);
    wanted.c_cflag |= CS8 | CLOCAL | CREAD;
    wanted.c_cc[VMIN] = 1;  // With 0, a read without data would look like a hangup.
    wanted.c_cc[VTIME] = 0;
    if (::cfsetispeed(&wanted, speed(baud)) != 0 || ::cfsetospeed(&wanted, speed(baud)) != 0) return errno;
    int rc = 0;
    do {
        rc = ::tcsetattr(port_fd_.get(), TCSANOW, &wanted);
    } while (rc != 0 && errno == EINTR);
    if (rc != 0) return errno == EINVAL ? ENOTSUP : errno;
    termios got{};
    if (::tcgetattr(port_fd_.get(), &got) != 0) return errno;
    const bool same = got.c_iflag == wanted.c_iflag && got.c_oflag == wanted.c_oflag && got.c_lflag == wanted.c_lflag &&
                      got.c_cflag == wanted.c_cflag && ::cfgetispeed(&got) == speed(baud) &&
                      ::cfgetospeed(&got) == speed(baud) && got.c_cc[VMIN] == 1 && got.c_cc[VTIME] == 0;
    return same ? 0 : ENOTSUP;
}

int SerialTransport::establish(std::uint32_t nonce, std::uint64_t timeout_ns, std::uint64_t end, const StopToken& stop,
                               Peer& peer) noexcept {
    if (port_fd_.get() < 0) return ENOTCONN;
    // The device refuses a handshake until its old session is idle.
    const auto idle_at = add_saturating(last_write_ns_, timing_.recovery_ns);
    if (const int rc = stop.wait(std::min(idle_at, end)); rc != ETIMEDOUT) return rc;
    if (end <= idle_at) return ETIMEDOUT;
    if (const int rc = configure(kBaseBaud); rc != 0) return rc;
    if (::tcflush(port_fd_.get(), TCIFLUSH) != 0) return errno;
    const auto deadline = std::min(end, add_saturating(now_ns(), std::max(timeout_ns, timing_.handshake_ns)));
    return acknowledged(nonce, deadline, stop, peer);
}

int SerialTransport::acknowledged(std::uint32_t nonce, std::uint64_t deadline, const StopToken& stop,
                                  Peer& peer) noexcept {
    std::array<char, 64> request;  // The first newline ends whatever line the device had begun.
    const int body = std::snprintf(request.data(), request.size(), "\nH,3,%08X,B,%u,%u", nonce, config_.baud,
                                   config_.device_seed);
    const auto check = crc({request.data() + 1, static_cast<std::size_t>(body) - 1});
    const int tail = std::snprintf(request.data() + body, request.size() - static_cast<std::size_t>(body), "*%04X\n",
                                   static_cast<unsigned>(check));
    const auto* bytes = reinterpret_cast<const std::uint8_t*>(request.data());
    if (const int rc = write({bytes, static_cast<std::size_t>(body + tail)}, deadline, stop); rc != 0) return rc;

    std::array<char, 48> prefix;
    const int length = std::snprintf(prefix.data(), prefix.size(), "A,3,%08X,B,%u,", nonce, config_.baud);
    const std::string_view expected(prefix.data(), static_cast<std::size_t>(length));
    // Reassembly as in pi/protocol.py Lines: a longer line is discarded up to its newline.
    std::array<char, 191> line;
    std::size_t used = 0;
    bool discard = false;
    std::array<std::uint8_t, 256> chunk;
    while (true) {
        std::size_t count = 0;
        if (const int rc = read(chunk, deadline, stop, count); rc != 0) return rc;
        for (std::size_t i = 0; i < count; ++i) {
            const char c = static_cast<char>(chunk[i]);
            if (c != '\n') {
                if (used == line.size()) discard = true;
                else line[used++] = c;
                continue;
            }
            std::uint32_t boot = 0, board = 0;
            const bool valid = !discard && parse_ack({line.data(), used}, expected, boot, board);
            used = 0;
            discard = false;
            if (!valid) continue;  // Boot messages and old replies.
            if (config_.board_profile != 0 && board != config_.board_profile) return EPROTO;
            if (const int rc = configure(config_.baud); rc != 0) return rc;
            if (const int rc = stop.wait(add_saturating(now_ns(), timing_.settle_ns)); rc != ETIMEDOUT) return rc;
            if (::tcflush(port_fd_.get(), TCIFLUSH) != 0) return errno;
            peer.boot_id = boot;
            last_read_ns_ = now_ns();
            return 0;
        }
        if (now_ns() >= deadline) return ETIMEDOUT;  // Endless other traffic is not an answer.
    }
}

bool SerialTransport::expired(std::uint64_t at) const noexcept {
    return std::max(at, now_ns()) >= add_saturating(last_read_ns_, timing_.renew_ns);
}

int SerialTransport::write(std::span<const std::uint8_t> data, std::uint64_t deadline, const StopToken& stop) noexcept {
    while (!data.empty()) {
        if (stop.requested()) return ECANCELED;
        const auto written = ::write(port_fd_.get(), data.data(), data.size());
        if (written > 0) {
            last_write_ns_ = now_ns();
            data = data.subspan(static_cast<std::size_t>(written));
            continue;
        }
        if (written == 0) return EIO;
        if (errno == EINTR) continue;
        if (errno != EAGAIN) return errno;
        if (now_ns() >= deadline) return ETIMEDOUT;
        if (const int rc = stop.wait(deadline, port_fd_.get(), POLLOUT); rc != 0) return rc;
    }
    return 0;
}

int SerialTransport::read(std::span<std::uint8_t> buffer, std::uint64_t deadline, const StopToken& stop,
                          std::size_t& count) noexcept {
    count = 0;
    for (int empty = 0; empty < kEmptyReads;) {
        // Waiting first: right after a request there is nothing to read yet.
        if (const int rc = stop.wait(deadline, port_fd_.get(), POLLIN); rc != 0) return rc;
        const auto received = ::read(port_fd_.get(), buffer.data(), buffer.size());
        if (received > 0) {
            count = static_cast<std::size_t>(received);
            last_read_ns_ = now_ns();
            return 0;
        }
        if (received == 0) return EIO;  // The device is gone.
        if (errno != EINTR && errno != EAGAIN) return errno;
        ++empty;
    }
    return EIO;
}

void SerialTransport::close() noexcept {
    // Without the flush, closing a port with unsent bytes can wait 30 s for them.
    if (port_fd_.get() >= 0) ::tcflush(port_fd_.get(), TCOFLUSH);
    port_fd_.reset();
}

}  // namespace pbrt
