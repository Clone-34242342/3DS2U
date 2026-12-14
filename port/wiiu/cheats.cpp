#include "cheats.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <map>
#include <memory>
#include <mutex>
#include <string>

#include "action_replay.h"
#include "kernel.h"
#include "loader.h"
#include "s3.h"
#include "services/services.h"

namespace {
action_replay::CheatList list;
std::mutex list_mutex;
std::atomic<bool> ready{false};
std::atomic<unsigned> selected{0}, inspect_requested{0};
struct PatchedByte { u8 original, applied; };
std::map<u32, PatchedByte> patched;
bool tick_pending;
unsigned last_reported;

std::string code_hash() {
    const std::string path = g_game.dir + "/code.bin";
    std::unique_ptr<FILE, decltype(&fclose)> input(fopen(path.c_str(), "rb"), fclose);
    if (!input) return {};
    s3::Sha256 hash;
    std::array<unsigned char, 16384> block;
    for (size_t read; (read = fread(block.data(), 1, block.size(), input.get()));)
        hash.add(block.data(), read);
    return ferror(input.get()) ? std::string{} : hash.finish();
}

void write_byte(u32 address, u8 value) {
    w8(address, value);
    kernel::gsp_cpu_wrote(address, 1);
}

void report_memory(unsigned choice) {
    const auto &cheat = list.cheats[choice - 1];
    std::map<u32, unsigned> ranges;
    action_replay::visit_writes(cheat.instructions, 0xfffu, [&](u32 address, u32, unsigned bytes) {
        if (ranges.size() >= 16) return false;
        ranges[address] = bytes;
        return true;
    });
    LOG("[cheats] inspecting %s, held buttons %03x\n", cheat.name.c_str(),
        kernel::hid_held_buttons() & 0xfffu);
    for (const auto &[address, bytes] : ranges) {
        if (!kernel::guest_writable(address, bytes)) {
            LOG("[cheats] %08x unavailable\n", address);
            continue;
        }
        const u32 current = bytes == 1 ? r8(address) : bytes == 2 ? r16(address) : r32(address);
        LOG("[cheats] %08x width=%u value=%08x\n", address, bytes, current);
    }
}

void apply() {
    tick_pending = false;
    std::lock_guard lock(list_mutex);
    const auto choice = selected.load(std::memory_order_relaxed);
    std::map<u32, u8> writes;
    if (choice) {
        const auto &cheat = list.cheats[choice - 1];
        if (!action_replay::visit_writes(cheat.instructions, kernel::hid_held_buttons(),
            [&](u32 address, u32 value, unsigned bytes) {
                if (!kernel::guest_writable(address, bytes)) return false;
                for (unsigned i = 0; i < bytes; ++i)
                    writes[address + i] = static_cast<u8>(value >> (8 * i));
                return true;
            })) {
            LOG("[cheats] blocked invalid write in %s\n", cheat.name.c_str());
            selected.store(0, std::memory_order_relaxed);
            writes.clear();
        }
    }

    for (auto it = patched.begin(); it != patched.end();) {
        const auto [address, byte] = *it;
        if (writes.count(address)) {
            ++it;
            continue;
        }
        if (kernel::guest_writable(address, 1) && r8(address) == byte.applied)
            write_byte(address, byte.original);
        it = patched.erase(it);
    }
    for (const auto [address, value] : writes) {
        const auto previous = r8(address);
        if (previous == value) continue;
        auto [it, inserted] = patched.try_emplace(address, PatchedByte{previous, value});
        if (!inserted) {
            if (previous != it->second.applied) it->second.original = previous;
            it->second.applied = value;
        }
        write_byte(address, value);
    }
    const auto active = selected.load(std::memory_order_relaxed);
    if (active != last_reported) {
        LOG("[cheats] %s\n", active ? list.cheats[active - 1].name.c_str() : "Off");
        last_reported = active;
    }
    if (const unsigned inspect = inspect_requested.exchange(0, std::memory_order_relaxed))
        report_memory(inspect);
}

bool read_list() {
    char path[96];
    snprintf(path, sizeof path, "fs:/vol/external01/3DS2U/cheats/%016llx.txt",
             static_cast<unsigned long long>(g_game.program_id));
    std::unique_ptr<FILE, decltype(&fclose)> input(fopen(path, "rb"), fclose);
    if (!input) return false;
    constexpr size_t limit = 64 * 1024;
    std::string text(limit, '\0');
    const size_t length = fread(text.data(), 1, limit, input.get());
    if (ferror(input.get()) || (length == limit && fgetc(input.get()) != EOF)) {
        LOG("[cheats] file unreadable or too large\n");
        return false;
    }
    action_replay::CheatList candidate;
    if (!action_replay::parse_list(std::string_view(text.data(), length), candidate)) {
        LOG("[cheats] rejected invalid cheat list\n");
        return false;
    }
    if (candidate.program_hash != code_hash()) {
        LOG("[cheats] ignored list for a different game revision\n");
        return false;
    }
    if (g_game.program_id == 0x0004000000113200ULL) {
        // Keep the unfinished frame-timing patches out of the public menu,
        // including lists copied from earlier diagnostic builds.
        std::erase_if(candidate.cheats, [](const auto &cheat) {
            return !action_replay::visit_writes(cheat.instructions, 0xfffu,
                [](u32 address, u32, unsigned bytes) {
                    return address > 0x745d2a || static_cast<u64>(address) + bytes <= 0x745d29;
                });
        });
    }
    std::lock_guard lock(list_mutex);
    selected.store(0, std::memory_order_relaxed);
    inspect_requested.store(0, std::memory_order_relaxed);
    list = std::move(candidate);
    LOG("[cheats] loaded %u cheat entries, all off\n", static_cast<unsigned>(list.cheats.size()));
    return true;
}
}

void wiiu::load_cheats() {
    read_list();
    ready.store(true, std::memory_order_release);
}

bool wiiu::reload_cheats() {
    return ready.load(std::memory_order_acquire) && read_list();
}

std::size_t wiiu::cheat_count() {
    std::lock_guard lock(list_mutex);
    return list.cheats.size();
}
std::string wiiu::cheat_name(std::size_t index) {
    std::lock_guard lock(list_mutex);
    return index < list.cheats.size() ? list.cheats[index].name : "Off";
}
unsigned wiiu::selected_cheat() { return selected.load(std::memory_order_relaxed); }
bool wiiu::select_cheat(unsigned choice) {
    std::lock_guard lock(list_mutex);
    if (choice > list.cheats.size()) return false;
    selected.store(choice, std::memory_order_relaxed);
    return true;
}

bool wiiu::inspect_cheat(unsigned choice) {
    std::lock_guard lock(list_mutex);
    if (!choice || choice > list.cheats.size()) return false;
    inspect_requested.store(choice, std::memory_order_relaxed);
    return true;
}

void wiiu::cheat_vblank() {
    if (tick_pending || (!selected_cheat() && patched.empty() && !last_reported &&
                         !inspect_requested.load(std::memory_order_relaxed))) return;
    tick_pending = true;
    kernel::run_when_quiescent(apply);
}
