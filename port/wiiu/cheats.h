#pragma once

#include <cstddef>
#include <string>

namespace wiiu {
void load_cheats();
bool reload_cheats();
std::size_t cheat_count();
std::string cheat_name(std::size_t index);
unsigned selected_cheat(); // zero is off
bool select_cheat(unsigned choice);
bool inspect_cheat(unsigned choice);
void cheat_vblank(); // guest kernel lock held
}
