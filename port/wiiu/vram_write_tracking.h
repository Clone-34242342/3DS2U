#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>

namespace wiiu {
// Generation zero is reserved for an in-flight write or a saturated page.
// Store completion publishes the generation before the last writer leaves.
class VramWriteTracking {
public:
    static constexpr std::uint32_t page_size = 4096;
    static constexpr std::uint32_t guest_base = 0x1f000000;
    static constexpr std::uint32_t size = 0x00600000;

    void begin() { writers_.fetch_add(1, std::memory_order_acq_rel); }

    void end(std::uint32_t address, std::uint32_t bytes) {
        dirty(address, bytes);
        writers_.fetch_sub(1, std::memory_order_acq_rel);
    }

    void dirty(std::uint32_t address, std::uint32_t bytes) {
        const auto first = std::max(address, guest_base);
        const auto end = std::min<std::uint64_t>(std::uint64_t(address) + bytes, guest_base + size);
        if (first >= end) return;
        for (auto i = (first - guest_base) / page_size; i <= (end - 1 - guest_base) / page_size; ++i)
            advance(pages_[i]);
        advance(serial_);
    }

    std::uint32_t token(std::uint32_t page) const { return stable(pages_[page]); }
    std::uint32_t stamp() const { return stable(serial_); }

private:
    static void advance(std::atomic<std::uint32_t> &counter) {
        auto value = counter.load(std::memory_order_relaxed);
        // Latch at the maximum to keep any old cache token from becoming valid again.
        while (value != UINT32_MAX &&
               !counter.compare_exchange_weak(value, value + 1, std::memory_order_release,
                                              std::memory_order_relaxed)) {}
    }

    std::uint32_t stable(const std::atomic<std::uint32_t> &counter) const {
        if (writers_.load(std::memory_order_acquire)) return 0;
        const auto value = counter.load(std::memory_order_acquire);
        if (value == UINT32_MAX || writers_.load(std::memory_order_acquire)) return 0;
        return value + 1;
    }

    std::atomic<std::uint32_t> writers_{0};
    std::atomic<std::uint32_t> serial_{0};
    std::array<std::atomic<std::uint32_t>, size / page_size> pages_{};
};

inline VramWriteTracking vram_writes;
}
