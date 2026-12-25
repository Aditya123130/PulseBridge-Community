// The bounded queue of samples for the host, with the rule of the Python SDK's
// SampleBuffer: a full queue drops the new sample and counts it. The runtime's lock
// protects it. The constructor reserves all memory.
#pragma once
#include <algorithm>
#include <vector>

#include "../pb_runtime.h"

namespace pbrt {

class SampleQueue {
public:
    explicit SampleQueue(std::size_t capacity) : slots_(capacity) {}
    [[nodiscard]] bool push(const pb_rt_sample& sample) noexcept {
        if (size_ == slots_.size()) {
            ++dropped_;
            return false;
        }
        slots_[(head_ + size_) % slots_.size()] = sample;
        ++size_;
        high_water_ = std::max(high_water_, size_);
        return true;
    }
    [[nodiscard]] std::uint32_t pop(pb_rt_sample* out, std::uint32_t capacity) noexcept {
        const auto count = static_cast<std::uint32_t>(std::min<std::size_t>(size_, capacity));
        const std::size_t first = std::min<std::size_t>(count, slots_.size() - head_);
        std::copy_n(slots_.data() + head_, first, out);
        std::copy_n(slots_.data(), count - first, out + first);
        head_ = (head_ + count) % slots_.size();
        size_ -= count;
        delivered_ += count;
        return count;
    }
    void discard() noexcept {
        discarded_ += size_;
        size_ = 0;
    }
    // When the oldest queued sample was received. Requires size() != 0.
    [[nodiscard]] std::uint64_t oldest_ns() const noexcept { return slots_[head_].received_ns; }
    [[nodiscard]] std::size_t capacity() const noexcept { return slots_.size(); }
    [[nodiscard]] std::size_t high_water() const noexcept { return high_water_; }
    [[nodiscard]] std::size_t size() const noexcept { return size_; }
    [[nodiscard]] std::uint64_t delivered() const noexcept { return delivered_; }
    [[nodiscard]] std::uint64_t dropped() const noexcept { return dropped_; }
    [[nodiscard]] std::uint64_t discarded() const noexcept { return discarded_; }

private:
    std::vector<pb_rt_sample> slots_;
    std::size_t head_ = 0, size_ = 0, high_water_ = 0;
    std::uint64_t delivered_ = 0, dropped_ = 0, discarded_ = 0;
};

}  // namespace pbrt
