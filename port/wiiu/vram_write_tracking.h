#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdint>

namespace wiiu {
// Generation zero is reserved for an in-flight write or a saturated page.
// Store completion publishes the generation before the last writer leaves.
template<std::uint32_t Base, std::uint32_t Size>
class GuestPageWriteTracking {
public:
    static constexpr std::uint32_t page_size = 4096;
    static constexpr std::uint32_t guest_base = Base;
    static constexpr std::uint32_t size = Size;

    static bool overlaps(std::uint32_t address, std::uint32_t bytes) {
        return bytes && address < guest_base + size &&
               std::uint64_t(address) + bytes > guest_base;
    }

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

    // Snapshot only the pages touched by a range. Reject a snapshot if any
    // write overlaps its collection, even when that write touches another page.
    template<std::size_t Capacity>
    std::uint32_t snapshot(std::uint32_t address, std::uint32_t bytes,
                           std::array<std::uint32_t, Capacity> &tokens,
                           std::size_t page_limit = Capacity) const {
        const auto end = std::uint64_t(address) + bytes;
        if (!bytes || address < guest_base || end > guest_base + size) return 0;
        const auto first = (address - guest_base) / page_size;
        const auto count = (end - 1 - guest_base) / page_size - first + 1;
        if (count > std::min(Capacity, page_limit)) return 0;
        const auto serial = stamp();
        if (!serial) return 0;
        for (std::uint32_t i = 0; i < count; ++i) {
            // The serial and active-writer checks bracket the entire scan.
            // Checking the writer count twice per page adds acquire barriers.
            const auto value = pages_[first + i].load(std::memory_order_acquire);
            if (value == UINT32_MAX) return 0;
            tokens[i] = value + 1;
        }
        return stamp() == serial ? static_cast<std::uint32_t>(count) : 0;
    }

    // A hit can bind the existing GPU allocation without reading source bytes
    // or building a second token array. The caller's stamp brackets the scan.
    bool matches(std::uint32_t address, std::uint32_t bytes, const std::uint32_t *tokens,
                 std::uint32_t count, std::uint32_t serial) const {
        const auto end = std::uint64_t(address) + bytes;
        if (!serial || !bytes || address < guest_base || end > guest_base + size) return false;
        const auto first = (address - guest_base) / page_size;
        if (count != (end - 1 - guest_base) / page_size - first + 1) return false;
        for (std::uint32_t i = 0; i < count; ++i) {
            const auto value = pages_[first + i].load(std::memory_order_acquire);
            if (value == UINT32_MAX || value + 1 != tokens[i]) return false;
        }
        return stamp() == serial;
    }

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

using VramWriteTracking = GuestPageWriteTracking<0x1f000000, 0x00600000>;
using LinearWriteTracking = GuestPageWriteTracking<0x14000000, 0x08000000>;
inline VramWriteTracking vram_writes;
inline LinearWriteTracking linear_writes;
inline std::atomic<bool> linear_write_audit_enabled{false};
}
