#pragma once
#include <string>
#include <vector>

#include "rt.h"

struct GameInfo {
    std::string dir, title;
    std::string name;  // display name: the SMDH's English short title, else the exheader title
    u64 program_id = 0;
    u32 text_addr = 0, text_size = 0, ro_addr = 0, ro_size = 0, data_addr = 0, data_size = 0, bss_size = 0;
    u32 stack_size = 0;
    int priority = 0x30;
    u32 system_mode = 0, app_memory = 0x04000000;  // the memory mode its header asks for, and the application memory that mode gives
    bool new3ds = false;  // made only for the New 3DS (loader.cpp): it gets that console's memory and is told it runs on one
    bool may_load_modules = true;  // unknown ACLs retain the guest module region
    int region = -1;  // from the SMDH region lockout: 0 JPN, 1 USA, 2 EUR, 3 AUS, 4 CHN, 5 KOR, 6 TWN; -1 region free
    u32 regions = 0;  // all of its region lockout bits, as region numbers them (cfg.cpp tells the game one of them)
};
extern GameInfo g_game;

void load_game(const std::string &dir);
u32 code_memory_lend_begin(u32 clear, bool generated_modules);
std::string smdh_title(const std::string &path);  // an SMDH's English (else Japanese) short title, as UTF-8
std::vector<u32> smdh_icon(const std::string &path);  // its 48x48 icon as RGBA (empty without one)
void update_shared_page_time();
