#include "support.h"

#include <sys/random.h>

#include <cerrno>
#include <cstring>
#include <system_error>

namespace pbrt {

namespace {

void random_bytes(void* out, std::size_t size) {
    auto* bytes = static_cast<unsigned char*>(out);
    while (size != 0) {
        const auto count = ::getrandom(bytes, size, 0);
        if (count < 0) {
            if (errno == EINTR) continue;
            throw std::system_error(errno, std::generic_category(), "getrandom");
        }
        bytes += count;
        size -= static_cast<std::size_t>(count);
    }
}

}  // namespace

bool is_uuid(const char* text) noexcept {
    if (text == nullptr) return false;
    for (std::size_t i = 0; i < kUuid; ++i) {
        const char c = text[i];
        const bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? c != '-' : !((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

std::string random_uuid() {
    std::array<unsigned char, 16> bytes{};
    random_bytes(bytes.data(), bytes.size());
    bytes[6] = static_cast<unsigned char>((bytes[6] & 0x0fu) | 0x40u);
    bytes[8] = static_cast<unsigned char>((bytes[8] & 0x3fu) | 0x80u);
    static constexpr char digits[] = "0123456789abcdef";
    std::string text;
    text.reserve(kUuid);
    for (std::size_t i = 0; i < bytes.size(); ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) text.push_back('-');
        text.push_back(digits[bytes[i] >> 4]);
        text.push_back(digits[bytes[i] & 15]);
    }
    return text;
}

std::uint32_t random_nonce() {
    std::uint32_t nonce = 0;
    while (nonce == 0) random_bytes(&nonce, sizeof nonce);
    return nonce;
}

}  // namespace pbrt
