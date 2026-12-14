// What the Wii U frontend and its graphics backend share.
#pragma once
#include <string>
#include <vector>

#include "cpu.h"

namespace audio {
void shutdown();
void pause(bool on);
// The DS Virtual Console menu's sounds (audio_wiiu.cpp): a sound's channels each a big-endian 16-bit buffer of its own, in memory the
// voices may read (64-byte aligned, flushed), kept for as long as it may play. Played over the game's sound, on the TV and the GamePad.
struct MenuSound {
    s16 *data[2] = {nullptr, nullptr};  // one, or left and right
    u32 frames = 0, rate = 0;
    int channels = 0;
};
void play_menu_sound(const MenuSound &s, float volume);
void stop_menu_sounds();
void menu_click();
bool adpcm_ahead_requested();
void set_debug_dsp_test(bool enabled);
void report_output_timing();  // audio thread only; bounded queue/recovery summary
}

namespace wiiu {
void clear_own_update_requirement();

void set_av_timing(bool on);  // opt-in audio/scheduler/GPU-pump timing, no alarms
#ifdef RECOMP_MODULES
void report_guest_vram_writes();
void gfx_enable_tracked_vertex_reuse(bool available);
#endif
bool av_timing_enabled();
// this title's save storage on the console, for saves and logs
const std::string &data_dir();
// save_storage.cpp. Mount before anything goes near data_dir. A change to a save makes it dirty, and the card thread flushes it.
void save_mount();
bool shared_save_path(u64 title, const char *relative, char *path, size_t size);
bool unlock_private_fsa(int client);
void save_dirty();
void save_flush(bool now);
long save_write(int fd, const void *data, u32 len, u64 at);
void save_resize(int fd, u64 size);
bool ensure_save_capacity(const std::string &file, u64 incoming);  // grow native WUP quota before a write; SD Homebrew unchanged
const std::string &save_account_dir();  // the player's storage, /vol/save/<persistent id>, or empty without one
bool save_dir_lacks(const std::string &path, const char *first, const char *second, const char *third = nullptr);  // confirmed by a complete listing
bool save_pending();                     // saved by the game and not flushed yet
bool save_copy_tree(const std::string &from, const std::string &to);
bool save_migrate_common(const std::string &from, const std::string &to);
void save_finish_migration(const std::string &to);  // confirm a published account save if its previous tree still exists
extern volatile u32 files_copied;  // by save_copy_tree: the watchdog counts them as work while a game starts
// a 3DS save packed into the game by the builder, taken in once before it starts (save_storage.cpp)
inline constexpr char save_import_pending[] = "savedata.secure_import";
bool recover_content_import(const std::string &save, const std::string &done);
void save_from_content(const std::string &packed, const std::string &save, const std::string &done);
extern volatile bool settings_due;  // the options menu changed settings.ini's values: the card thread writes the file
// (input thread) the right stick is held in: the microphone hears blowing
void mic_blow(bool on);
void camera_pause(bool on);
void camera_shutdown();
// a line in trace.txt, which survives a forced power-off, and the last one is on the screen if the game freezes: for first uses of what Cemu can't test
void note(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// takes turns with every other file operation once the game runs; a frozen game reports what's been going on for how long
void fs_begin(u32 op);
void fs_end();
enum class ShaderReadPhase { Idle, WaitingForRomFS, ReadingHeader, ReadingProgram };
void shader_read_phase(ShaderReadPhase phase);
const char *shader_read_phase_name();
void romfs_begin();  // the game's RomFS reads: they take turns only with each other, never with saves being written out or flushed
void romfs_end();
void fsa_direct_check_writes();
// Returns 1 for a quota, 0 for an ordinary directory, -1 if unknown.
int fsa_report_save_quota(const char *path);
void fsa_direct_report();  // fsa_direct.cpp: which way file calls go, for the log
bool fsa_direct_flush_quota(const char *path, int &result);
// direct_read.cpp: the game's RomFS read past Aroma's hook on the file calls, once three stretches of it have matched the ordinary path. false: read it the ordinary way.
void direct_read_open(const char *path, int fd, u64 size);
bool direct_read(void *dst, u32 len, u64 off, bool *cached = nullptr);
void gfx_report_draw_trace();  // (card thread) sends a sampled frame to the console log
void gfx_write_misses();  // (card thread) adds what the GPU thread has noted to shader_misses.bin
void gfx_take_misses(std::vector<u8> &out);  // independent bounded copy for the PC
void gfx_shader_profile(const char *line);  // queues a diagnostic line for SD export
int net_thread(int, void *);  // net_console.cpp: the PC's way in, over the network
bool net_connected();
void log_status();   // how things stand, into the log, from any thread
void log_threads();  // that and every thread in the process
// (GPU thread) set up GX2 and everything drawn with it
void gfx_thread_init();
// GX2 is up: the main thread can wait for the TV's VBlanks
bool gfx_ready();
// (GPU thread) present the screens if a new VBlank arrived, service in-game overlay
void gfx_pump(bool quiet);  // quiet: the GPU thread had nothing to do for its whole wait
void gfx_shutdown();
void gfx_set_menu_title(const char *title);
void gfx_report_final();  // GPU thread completion, after the final drain; logging only
void gfx_reacquire();  // (GPU thread) back from the HOME Menu
void gfx_note_busy(u32 us);
// (main thread) a VBlank passed: present what is ready
void gfx_vblank();
// log timing and memory statistics; returns draws per flip since the last report
float gfx_report();
u64 gfx_flips();  // frames shown so far, from any thread
bool tv_shot(u32 step, std::vector<u8> &ppm, u32 addr = 0);  // (net thread) the TV or a target or texture at a guest address, at 1/step size, by the next present
bool gfx_set(const char *name, u32 v);  // (net thread) a renderer switch: uberall, uberfb, cpuvs, trace
void gfx_list();  // (net thread) every target, in the log
std::string save_folder();  // (at boot, once) where the game's saves go: see net_console.cpp
bool test_run();
bool debug_flag(const char *name);  // a file of that name in the data folder, or named by the PC when it started this test run
extern volatile u32 last_vs, last_ps;  // the shaders most recently loaded: a shader the GPU can't run hangs it, which only a real GPU shows
void profile_this_core();  // console_profile.cpp
void profile_stop();
void profile_write();
void profile_send();  // (net thread) "prof"
void set_video_worker(bool enabled);
#ifdef RECOMP_MODULES
bool queue_debugger_launch(u64 title);
#endif
void set_diagnostics_level(u32 level);
bool video_conversion_worker(void (*work)(void *), void *context);
// GamePad touch position -> 3DS bottom-screen pixel, if the touch is on it
void touch_to_bottom(u16 x, u16 y, bool &touch, u16 &tx, u16 &ty);
// (input thread) the menu overlay takes input while it is open
void input_override(u32 &buttons, bool &touch, u16 &tx, u16 &ty);
// the options menu
void menu_input(u32 pressed, bool toggle);
void menu_show_recovery(const char *reason);  // reason must have static storage
void menu_touch(int x, int y);
bool menu_wants_restart();  // the GamePad's buttons (VPAD_BUTTON_*), from either controller
bool menu_open();
void menu_disable();  // a game built with the Builder's "In-game menu: Off" (content/no_menu)
int game_speed();  // percent
bool menu_wants_quit();
void menu_enable_converter_home();
bool menu_wants_converter_home();
bool menu_wants_reset();  // the DS Virtual Console menu's reset, or a restore point loaded: start the title again
// (input thread) the GamePad as the DS Virtual Console menu reads it: what's held (VPAD_BUTTON_*), the sticks (-1 to 1, y up), a touch
void menu_pad(u32 held, float lx, float ly, float rx, float ry, bool touch, u16 x, u16 y);
void menu_quit_now();  // as choosing Quit there: a test route's "KEY quit", so a run in Cemu ends the way a player ends one
// the game's software keyboard and Mii selector (GamePad pixels)
void keyboard_poll();
bool keyboard_open();
void mii_selector_input(u32 pressed, bool touch_began, u16 x, u16 y);
bool mii_selector_open();
}  // namespace wiiu
