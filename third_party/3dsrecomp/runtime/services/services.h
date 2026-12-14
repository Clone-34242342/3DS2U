// Cross-service hooks.
#pragma once
#include <array>
#include <vector>

#include "../kernel.h"
#include "languages.h"

namespace kernel {
u64 cfg_console_id();
// The host console's own Miis (the Wii U's accounts: frontend_wiiu.cpp), as 0x60-byte store data, filled before the services start.
// Games see them in Mii Maker's database (fs.cpp), as the player's Mii (frd:u) and in the Mii Selector (apt.cpp).
extern std::vector<std::array<u8, 0x60>> g_host_miis;
extern int g_host_my_mii;  // the current account's, or -1
bool mii_3ds(const std::array<u8, 0x60> &host, std::array<u8, 0x60> &out);  // false: not a usable Mii
const std::vector<std::array<u8, 0x60>> &console_miis(int *mine);  // the ones a game can take, each once; mine: the current account's number among them, or -1
int mii_maker_place(u32 n);            // where the nth of console_miis() lies in the game's Mii Maker database (fs.cpp), or -1: no place was free
std::array<u8, 0x60> console_mii(u32 n);  // the nth of console_miis(), as a game reads it: where its Mii Maker has it, and its checksum
std::array<u8, 0x60> player_mii();     // the current account's Mii, or a stand-in "Mario" when it has no usable one
u16 mii_crc16(const u8 *p, size_t n);  // CRC-16/XMODEM, as Mii data and Mii Maker's database use
inline bool mii_id_empty(const u8 *id) {
    for (unsigned i = 0; i < 10; i++) if (id[i]) return false;
    return true;
}
// The frontend resolves the program against its installed module library
// during prepare and queues the validated selection on the start request.
void configure_home_menu_launch(bool (*prepare)(u64), bool (*start)(u64));
bool handle_converter_guest_exit();
void configure_manual_launch(bool (*start)(const u8 *, u32));
void configure_manual_archive(const std::string &path);
void set_manual_startup_argument(const u8 *data, u32 size);
void register_apt();
void register_fs();
void register_cfg();
void register_gsp();
void register_hid();
void register_dsp();
void register_misc();
#ifdef __WIIU__
void shutdown_room_uds();
void shutdown_romfs_workers();
#endif
void register_ro();
bool ro_has_modules();  // whether ldr:ro maps a static or dynamic module where the game says

std::shared_ptr<SharedMem> load_shared_font();
// a file of a system archive (system_archives/<title id>.romfs), empty if missing
std::string system_archive_path(u64 tid);
std::string home_theme_catalog();
inline constexpr u64 usa_home_theme_dlc = 0x0004008c00008f00ull;
std::string converter_title_icon(u64 tid);
#ifdef __WIIU__
std::string converter_homebrew_bundle(u64 tid);
void preload_converter_wup_titles();
u64 converter_wup_title(u64 guest);
#endif
std::vector<u64> converter_library_titles();
std::vector<u8> system_archive_file(u64 tid, const std::string &path);
// a file of the game's RomFS by path ("/LayoutData/x.szs"), empty if missing
std::vector<u8> romfs_file(const std::string &path);
void apt_notify(u32 signal);

// cfg (languages.h has the rule)
extern int g_system_language;  // the console's own language: the frontend sets it before the game starts (-1: none)
u32 cfg_languages();           // the languages the game's regions have, a bit each
int cfg_menu_language(int chosen);  // apply the build and console defaults to a menu choice
int cfg_language();            // the one the game is told, the same all run

// gsp
struct FramebufferInfo {
    u32 addr_left, addr_right, stride, format;
    bool valid;
};
FramebufferInfo gsp_framebuffer(int screen);  // what the LCD shows (any thread)
u32 hid_held_buttons();                      // guest kernel lock held
void gsp_vblank();                             // (host thread, lock not held) VBlank interrupts
u32 gsp_swaps(int screen);                     // (any thread) the VBlanks at which that screen changed buffer, so far
struct GspFrameStats {
    u32 vblanks, requests[2], changes[2];
    u64 top_request_ticks;  // Wii U diagnostic clock, or zero when disabled
};
GspFrameStats gsp_frame_stats();  // one coherent snapshot, protected by the framebuffer mutex

void gsp_process_gx();                         // (GPU/host thread) run queued GX commands
extern volatile bool gx_hold;                  // while set, gsp_process_gx leaves the rest of the queue for later
void gsp_cpu_wrote(u32 vaddr, u32 size);       // a service wrote guest memory the GPU may read
void gsp_cache_op(u32 vaddr, u32 size, bool cpu_will_read);  // the game flushed or invalidated its cache, by any of the calls that do that
void register_y2r();
void register_cam();
bool gsp_gx_pending();
struct GxStats { u64 cmdlists, gpu_ns, transfers; };
extern GxStats gx_stats;
#ifdef __WIIU__
void gsp_report_frame_gap();
#endif
// hid
void hid_update(u32 buttons, s16 cx, s16 cy, bool touch, u16 tx, u16 ty);  // (host thread, lock not held)
void hid_motion(const s16 *accel, const s16 *gyro);                        // (the thread that calls hid_update) x, y, z in the 3DS's units
// ir (misc.cpp): the Circle Pad Pro a New 3DS answers with, from the host's second stick (-1..1, up positive) and ZL, ZR, R
void hid_extra_pad(float x, float y, bool zl, bool zr, bool r);  // (host thread)
void hid_extra_pad_live(u32 buttons);  // keep scripted extra-pad holds separate from physical refreshes
bool extra_pad_connected();  // a game is reading it: ZL and ZR are its own then, not L and R as well
// dsp
void dsp_tick();  // (host thread, lock not held) one audio frame, played whether or not the game has come for the last one shortly
}
// The host's microphone, for mic:u (lock held). misc.cpp has weak defaults that give silence.
void mic_host_start();
void mic_host_stop();
void mic_host_read(s16 *out, u32 n, u32 rate);
u32 mic_host_read_available(s16 *out, u32 n, u32 rate);  // up to n consecutive samples at this rate
// The host's camera (lock held). A fresh immutable 640x480 NV12 snapshot, pitch 768; false means unavailable/no new frame.
bool cam_host_start();
void cam_host_stop();
bool cam_host_frame(u8 *out, u32 capacity);
