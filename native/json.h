// Canonical JSON fragments identical to Python json.dumps(sort_keys=True,
// separators=(',', ':'), ensure_ascii=True) for the fixed capture schemas.
// Out is std::string or any type with push_back(char) and append(const char*, size_t).
#pragma once
#include <charconv>
#include <cstdint>
#include <string>
#include <string_view>

namespace pb {

template <class Out, class Integer>
inline void append_integer(Out& out, Integer value) {
    char digits[24];
    const auto result = std::to_chars(digits, digits + sizeof digits, value);
    out.append(digits, static_cast<std::size_t>(result.ptr - digits));
}

template <class Out>
inline void append_unit(Out& out, std::uint32_t unit) {
    static constexpr char digits[] = "0123456789abcdef";
    const char text[6] = {'\\', 'u', digits[unit >> 12 & 15], digits[unit >> 8 & 15],
                          digits[unit >> 4 & 15], digits[unit & 15]};
    out.append(text, 6);
}

// Strict UTF-8: rejects overlong forms, surrogates, truncation and values above
// U+10FFFF. Returns false on invalid input; the caller discards the fragment.
template <class Out>
[[nodiscard]] inline bool append_string(Out& out, std::string_view text) {
    out.push_back('"');
    std::size_t start = 0, i = 0;
    const auto at = [&](std::size_t n) { return static_cast<unsigned char>(text[n]); };
    while (i < text.size()) {
        const std::uint32_t lead = at(i);
        if (lead >= 0x20 && lead < 0x7f && lead != '"' && lead != '\\') {
            ++i;
            continue;
        }
        out.append(text.data() + start, i - start);
        if (lead < 0x80) {
            switch (lead) {
                case '"': out.append("\\\"", 2); break;
                case '\\': out.append("\\\\", 2); break;
                case '\b': out.append("\\b", 2); break;
                case '\f': out.append("\\f", 2); break;
                case '\n': out.append("\\n", 2); break;
                case '\r': out.append("\\r", 2); break;
                case '\t': out.append("\\t", 2); break;
                default: append_unit(out, lead);
            }
            ++i;
        } else {
            const std::size_t extra = lead >= 0xf0 ? 3 : lead >= 0xe0 ? 2 : 1;
            if (lead < 0xc2 || lead > 0xf4 || text.size() - i <= extra) return false;
            std::uint32_t point = lead & (0x3fu >> extra);
            for (std::size_t n = 1; n <= extra; ++n) {
                if ((at(i + n) & 0xc0u) != 0x80u) return false;
                point = point << 6 | (at(i + n) & 0x3fu);
            }
            if ((extra == 2 && (point < 0x800 || (point >= 0xd800 && point < 0xe000))) ||
                (extra == 3 && (point < 0x10000 || point > 0x10ffff)))
                return false;
            if (point < 0x10000) {
                append_unit(out, point);
            } else {
                append_unit(out, 0xd800 + ((point - 0x10000) >> 10));
                append_unit(out, 0xdc00 + ((point - 0x10000) & 0x3ff));
            }
            i += extra + 1;
        }
        start = i;
    }
    out.append(text.data() + start, i - start);
    out.push_back('"');
    return true;
}

}  // namespace pb
