// Loads an extracted game (exheader + code.bin) into guest memory and sets up the kernel pages.
#include "loader.h"

#include <algorithm>
#include <ctime>
#include <fstream>
#include <vector>

#include "kernel.h"
#include "settings.h"

static std::vector<u8> read_file(const std::string &path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) FATAL("cannot open %s\n", path.c_str());
    return std::vector<u8>((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
}

GameInfo g_game;

// Missing, empty or malformed ACLs can be extraction placeholders; they cannot release module space.
static bool exheader_may_load_modules(const std::vector<u8> &ex) {
    if (ex.size() < 0x400) return true;
    bool any = false, loader = false;
    for (u32 slot = 0; slot < 34; ++slot) {
        const u8 *name = ex.data() + 0x250 + slot * 8;
        u32 length = 0;
        bool padding = false;
        for (u32 i = 0; i < 8; ++i) {
            const u8 ch = name[i];
            if (!ch) { padding = true; continue; }
            if (padding || ch < 0x21 || ch > 0x7E || ch == '*') return true;
            ++length;
        }
        any |= length != 0;
        loader |= length == 6 && memcmp(name, "ldr:ro", 6) == 0;
    }
    return !any || loader;
}

u32 code_memory_lend_begin(u32 clear, bool generated_modules) {
    return generated_modules || g_game.may_load_modules ? std::max(clear, 0x04000000u) : clear;
}

static void init_config_mem() {
    u32 c = mem::CONFIG_MEM;
    guest_memset(c, 0, 0x1000);
    w8(c + 0x01, 0);       // kernel version revision
    w8(c + 0x02, 0x34);    // kernel version minor
    w8(c + 0x03, 0x02);    // kernel version major
    w64(c + 0x08, 0x0004013000008002ull);  // NS title id
    w32(c + 0x10, 2);      // sys core version
    w8(c + 0x14, 1);       // unit info: retail
    w8(c + 0x16, 1);       // prev firm
    w32(c + 0x18, 0x0000F297);
    w32(c + 0x30, g_game.system_mode);  // app memory type
    w32(c + 0x40, g_game.app_memory);
    w32(c + 0x44, g_game.new3ds ? 0x06400000 : 0x06C00000 - g_game.app_memory);  // system memory: the rest of the 108 MB the two share (256 MB on a New 3DS)
    w32(c + 0x48, g_game.new3ds ? 0x02000000 : 0x01400000);  // base memory
    w8(c + 0x61, 0);
    w8(c + 0x62, 0x34);
    w8(c + 0x63, 0x02);
    w32(c + 0x64, 2);
    w32(c + 0x68, 0x0000F297);
}

void update_shared_page_time() {
    u32 sp = mem::SHARED_PAGE;
    // milliseconds since 1900-01-01
    time_t now = time(nullptr) + (time_t)g_settings.clock_offset;  // the menu's Clock page
    struct tm lt;
    localtime_r(&now, &lt);
#ifdef __WIIU__
    s64 local = (s64)now;  // newlib's clock here is already the console's local time
#elif defined(_WIN32)
    s64 local = (s64)_mkgmtime(&lt);  // no tm_gmtoff here: local time taken as UTC comes to the same
#else
    s64 local = (s64)now + lt.tm_gmtoff;
#endif
    u64 ms = (u64)(local + 2208988800ll) * 1000ull;
    u32 counter = r32(sp);
    u32 which = (counter + 1) & 1;
    u32 dt = sp + 0x20 + which * 0x20;
    w64(dt + 0, ms);
    w64(dt + 8, kernel::system_tick());
    w64(dt + 16, 268111856ull);
    w64(dt + 24, 0);
    w32(sp, counter + 1);
}

static void init_shared_page() {
    u32 sp = mem::SHARED_PAGE;
    guest_memset(sp, 0, 0x1000);
    w8(sp + 0x04, 1);  // running hw: product
    w8(sp + 0x05, 0);  // mcu hw info
    update_shared_page_time();
    u8 mac[6] = {0x40, 0xF4, 0x07, 0x12, 0x34, 0x56};
    guest_memcpy(sp + 0x60, mac, 6);
    w8(sp + 0x66, 0);   // wifi link level
    w8(sp + 0x67, 7);   // network state: not connected
    float slider = 0.0f;
    guest_memcpy(sp + 0x80, &slider, 4);
    w8(sp + 0x84, 0);
    w8(sp + 0x85, 0x1E);  // battery: charging, full, adapter
    w8(sp + 0x86, 1);     // bit 0: set on a real 3DS; Luigi's Mansion: Dark Moon sleeps at startup until it is
    w64(sp + 0xA0, 0x0004003000008F02ull);  // home menu
}

// The English (else Japanese) short title of an SMDH icon file, as UTF-8; "" without one.
std::string smdh_title(const std::string &path) {
    std::ifstream f(path, std::ios::binary);
    std::vector<u8> d((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    if (d.size() < 0x2040 || memcmp(d.data(), "SMDH", 4) != 0) return "";
    for (int lang : {1, 0}) {
        std::string s;
        for (u32 o = 8 + lang * 0x200; o < 8 + lang * 0x200 + 0x80; o += 2) {
            u32 c = d[o] | (d[o + 1] << 8);
            if (!c) break;
            if (c < 0x80) s += (char)c;
            else if (c < 0x800) s += {(char)(0xC0 | c >> 6), (char)(0x80 | (c & 0x3F))};
            else s += {(char)(0xE0 | c >> 12), (char)(0x80 | ((c >> 6) & 0x3F)), (char)(0x80 | (c & 0x3F))};
        }
        if (!s.empty()) return s;
    }
    return "";
}

// The 48x48 icon of an SMDH icon file as RGBA (8x8 tiles of RGB565 in Morton order); empty without one.
std::vector<u32> smdh_icon(const std::string &path) {
    std::ifstream f(path, std::ios::binary);
    std::vector<u8> d((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    if (d.size() < 0x24C0 + 48 * 48 * 2 || memcmp(d.data(), "SMDH", 4) != 0) return {};
    std::vector<u32> px(48 * 48);
    const u8 *src = d.data() + 0x24C0;
    for (int t = 0; t < 36; t++)
        for (int k = 0; k < 64; k++, src += 2) {
            int x = 0, y = 0;
            for (int b = 0; b < 3; b++) {
                x |= ((k >> (2 * b)) & 1) << b;
                y |= ((k >> (2 * b + 1)) & 1) << b;
            }
            const u32 v = src[0] | src[1] << 8, r = (v >> 11 & 31) * 255 / 31, g = (v >> 5 & 63) * 255 / 63,
                      bl = (v & 31) * 255 / 31;
            px[(t / 6 * 8 + y) * 48 + t % 6 * 8 + x] = r | g << 8 | bl << 16 | 0xFF000000u;
        }
    return px;
}

// The regions a game is for: its SMDH region lockout bits (0 JPN ... 6 TWN), 0 if it has none.
static u32 smdh_regions(const std::string &path) {
    std::ifstream f(path, std::ios::binary);
    std::vector<u8> d((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    if (d.size() < 0x2040 || memcmp(d.data(), "SMDH", 4) != 0) return 0;
    return (d[0x2018] | d[0x2019] << 8 | d[0x201A] << 16 | (u32)d[0x201B] << 24) & 0x7F;
}

void load_game(const std::string &dir) {
    g_game.may_load_modules = true;
    g_game.dir = dir;
    auto ex = read_file(dir + "/exheader.bin");
    if (ex.size() < 0x210) FATAL("exheader is too short: %s\n", dir.c_str());
    g_game.may_load_modules = exheader_may_load_modules(ex);
    auto code = read_file(dir + "/code.bin");
    auto rd = [&](size_t o) { u32 v; memcpy(&v, &ex[o], 4); return le32(v); };
    g_game.title = std::string((const char *)&ex[0], strnlen((const char *)&ex[0], 8));
    g_game.name = smdh_title(dir + EXEFS_PREFIX "icon.bin");
    if (g_game.name.empty()) g_game.name = g_game.title;
    g_game.regions = smdh_regions(dir + EXEFS_PREFIX "icon.bin");
    g_game.region = g_game.regions && g_game.regions != 0x7F ? __builtin_ctz(g_game.regions) : -1;  // the first (EUR for EUR+AUS)
    g_game.text_addr = rd(0x10);
    g_game.text_size = rd(0x18);
    g_game.ro_addr = rd(0x20);
    g_game.ro_size = rd(0x28);
    g_game.data_addr = rd(0x30);
    g_game.data_size = rd(0x38);
    g_game.stack_size = rd(0x1C);
    g_game.bss_size = rd(0x3C);
    memcpy(&g_game.program_id, &ex[0x200], 8);
    g_game.program_id = le64(g_game.program_id);
    // The HOME Menu has no SMDH region mask. Its own title ID identifies
    // the system region and keeps its archive requests on the same NAND set.
    if (!g_game.regions && g_game.program_id >> 32 == 0x00040030) {
        u32 region = 0;
        for (u32 id : {0x00008202u, 0x00008F02u, 0x00009802u, 0u, 0x0000A102u, 0x0000A902u, 0x0000B102u}) {
            if (id && id == (u32)g_game.program_id) {
                g_game.regions = 1u << region;
                g_game.region = region;
                break;
            }
            ++region;
        }
    }
    g_game.priority = ex[0x20F];
    // The memory mode the header asks for: 64 MB, or one of the larger ones an old 3DS restarts into. A game that needs one checks what
    // it was given before anything else and stops if it is less.
    static const u32 k_app_memory[6] = {0x04000000, 0x04000000, 0x06000000, 0x05000000, 0x04800000, 0x02000000};
    const u32 mode = ex[0x20E] >> 4;
    g_game.system_mode = mode >= 2 && mode <= 5 ? mode : 0;
    g_game.app_memory = k_app_memory[g_game.system_mode];
    // A game made only for the New 3DS (its unique number in the 0xF0000s, as Xenoblade Chronicles 3D's 0xF7002) asks for 64 MB on an
    // old one and one of the New 3DS's modes too (byte 0x20D): it checks for that console and its 124 MB before anything else, and stays
    // on a black screen without them. Those it gets. Games that also run on an old 3DS keep the old one's, as they were tested.
    const u32 new_mode = ex[0x20D] & 15;
    g_game.new3ds = new_mode >= 1 && new_mode <= 3 && ((g_game.program_id >> 8) & 0xFFFFF) >= 0xF0000;
    if (g_game.new3ds) {
        g_game.system_mode = 5 + new_mode;  // the New 3DS's APPMEMTYPE: 6 (124 MB), 7 (178 MB) or 8 (124 MB)
        g_game.app_memory = 0x07C00000;     // 124 MB in each: 178 MB would not fit under the stack in the old address map
    }
    u32 base = g_game.text_addr;
    // code.bin is the three segments at their page-aligned offsets
    auto copy = [&](u32 addr, u32 size) {
        u32 off = addr - base;
        if (off + size > code.size()) size = (u32)code.size() - off;
        guest_memcpy(addr, &code[off], size);
    };
    copy(g_game.text_addr, g_game.text_size);
    copy(g_game.ro_addr, g_game.ro_size);
    copy(g_game.data_addr, g_game.data_size);
    guest_memset(g_game.data_addr + g_game.data_size, 0, g_game.bss_size);
    init_config_mem();
    init_shared_page();
    LOG("[loader] %s (%016llx): text %08x+%x ro %08x+%x data %08x+%x bss %x stack %x prio %d\n", g_game.title.c_str(),
        (unsigned long long)g_game.program_id, g_game.text_addr, g_game.text_size, g_game.ro_addr, g_game.ro_size,
        g_game.data_addr, g_game.data_size, g_game.bss_size, g_game.stack_size, g_game.priority);
}
