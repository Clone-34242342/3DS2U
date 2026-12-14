// Runs the Wii U cheat state machine with a mock guest mapping and scheduler.
#include <cassert>

#include "../port/wiiu/cheats.cpp"

GameInfo g_game;
void rt_log(const char *, ...) {}
static std::array<u8, 64> guest{};
u8 *g_mem = guest.data();
static u32 held_buttons, writes_notified;

namespace kernel {
bool guest_writable(u32 address, u32 size) {
    return address >= 16 && u64(address) + size <= guest.size();
}
void gsp_cpu_wrote(u32 address, u32 size) {
    assert(guest_writable(address, size));
    ++writes_notified;
}
void run_when_quiescent(std::function<void()> callback) { callback(); }
u32 hid_held_buttons() { return held_buttons; }
}

int main() {
    const auto header = std::string("code.sha256=") + std::string(64, 'a') + "\n";
    const auto contents = header +
        "[Hold R]\nD3000000 00000000\n20000010 00000001\nDD000000 00000100\n"
        "20000010 00000002\nD0000000 00000000\n"
        "[Invalid destination]\n20000011 0000000F\n20000050 00000001\n";
    assert(action_replay::parse_list(contents, list));
    assert(wiiu::cheat_count() == 2 && wiiu::selected_cheat() == 0);
    guest[16] = 39;
    guest[17] = 42;

    assert(wiiu::select_cheat(1));
    wiiu::cheat_vblank();
    assert(guest[16] == 1 && writes_notified == 1);
    wiiu::cheat_vblank();
    assert(writes_notified == 1);
    held_buttons = 0x100;
    wiiu::cheat_vblank();
    assert(guest[16] == 2 && writes_notified == 2);
    assert(wiiu::select_cheat(0));
    wiiu::cheat_vblank();
    assert(guest[16] == 39 && writes_notified == 3);

    assert(wiiu::select_cheat(2));
    wiiu::cheat_vblank();
    assert(guest[17] == 42 && wiiu::selected_cheat() == 0);
    assert(writes_notified == 3);

    held_buttons = 0;
    assert(wiiu::select_cheat(1));
    wiiu::cheat_vblank();
    guest[16] = 19;
    assert(wiiu::select_cheat(0));
    wiiu::cheat_vblank();
    assert(guest[16] == 19);
    assert(!wiiu::select_cheat(3));
    assert(!action_replay::parse_list(header + "[Bad]\nDD000000 00000100", list));
    assert(wiiu::cheat_count() == 2);
}
