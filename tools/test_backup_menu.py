"""Compile the actual menu input handler with host controls; never launches a game."""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools' / 'win'))
import build3ds


def function(source, signature):
    start = source.index(signature)
    brace = source.index('{', start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


source = (ROOT / 'port' / 'wiiu' / 'gx2_backend.cpp').read_text()
code = r'''
#undef NDEBUG
#define RECOMP_RESUMABLE
namespace checkpoint { int requested; void request(int kind) { requested = kind; } }
#include <cassert>
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <map>
#include <string>
#include <type_traits>
#include "menu_shortcut.h"
#include "overlay_rows.h"
#include "save_backup.h"
using u32 = unsigned;
enum { VPAD_BUTTON_STICK_L=1, VPAD_BUTTON_ZL=2, VPAD_BUTTON_ZR=4,
       VPAD_BUTTON_A=8, VPAD_BUTTON_B=16, VPAD_BUTTON_UP=32,
       VPAD_BUTTON_DOWN=64, VPAD_BUTTON_LEFT=128, VPAD_BUTTON_RIGHT=256, VPAD_BUTTON_X=512 };
std::string settings_directory;
namespace kernel { int speed = 100; void set_clock_speed(int value) { speed = value; } std::string save_root() { return settings_directory; } }
namespace audio { bool dsp; void set_volume(float) {} void menu_click() {} bool adpcm_ahead_requested() { return dsp; } void set_debug_dsp_test(bool enabled) { dsp = enabled; } }
namespace network_menu { bool active() { return false; } void open() {} void close() {} void buttons(unsigned) {} }
namespace network_keyboard { bool active() { return false; } }
SETTINGS_DECLARATION
namespace wiiu {
save_backup::Requests save_backup::requests;
static std::atomic<int> frame_limit_mode{0};
static bool darkmoon_profile;
static unsigned available_cheats, cheat_choice;
unsigned cheat_count() { return available_cheats; }
unsigned selected_cheat() { return cheat_choice; }
void select_cheat(unsigned choice) { assert(choice <= available_cheats); cheat_choice = choice; }
static int selected_resolution() { return g_settings.resolution; }
struct { unsigned long long program_id; } g_game{};
bool has_darkmoon_profile() { return darkmoon_profile; }
void apply_darkmoon_profile() {}
static volatile bool menu_is_open, menu_quit;
static std::atomic<bool> screen_smooth{true};
static std::atomic<const char *> recovery_menu_pending{nullptr}, recovery_menu_reason{nullptr};
static bool menu_can_open_converter_home, menu_converter_home;
static volatile int menu_item, menu_volume=100;
int game_speed() { return kernel::speed; }
static bool menu_allowed=true, settings_due;
static std::atomic<bool> performance_open{false};
static std::atomic<int> performance_selection{0};
static std::atomic<u32> vertex_page_reuse{1};
static std::atomic<bool> use_vtx_cache{true}, vtx_drop_all{false};
static bool vertex_tracker_available = true, vertex_reuse_sd_disabled, vertex_cache_default;
static bool vc_enabled; static volatile bool vc_fresh, vc_options;  // the DS Virtual Console menu (off here)
void next_language(int) {} void next_tv_layout(int) {} void next_pad_layout(int) {}
'''
settings = (ROOT / 'third_party/3dsrecomp/runtime/settings.cpp').read_text()
header = (ROOT / 'third_party/3dsrecomp/runtime/settings.h').read_text()
declaration = '#define TARGET_OS_IOS 0\nusing s64 = long long;\n' + function(header, 'struct Settings {') + ';\nSettings g_settings;'
code = code.replace('SETTINGS_DECLARATION', declaration)
settings_code = 'int test_setenv(const char *, const char *, int) { return 0; }\n#define setenv test_setenv\n'
for signature in ['static std::string settings_path()', 'void settings_load()', 'void settings_save()']:
    settings_code += function(settings, signature) + '\n'
code = code.replace('namespace wiiu {', settings_code + '\nnamespace wiiu {', 1)
code += 'u32 top_rows = 720; int start_resolution = 720;\n'
startup = next(line for line in source.splitlines() if line.strip().startswith('top_rows = start_resolution = '))
code += 'void start_resolution_for_test() { ' + startup + '\n}\n'
code += function(source, 'void rt_scale(') + '\n' + function(source, 'static void next_resolution(') + '\n'
for signature in ['static void open_performance_menu()', 'static void performance_buttons(u32 pressed, bool toggle)', 'static overlay::Rows menu_rows()', 'void menu_show_recovery(const char *reason)', 'void menu_input(u32 pressed, bool toggle)', 'void menu_touch(int x, int y)']:
    code += function(source, signature) + '\n'
frontend = (ROOT / 'port' / 'wiiu' / 'frontend_wiiu.cpp').read_text()
code += 'u32 overlay_combo;\n' + function(frontend, 'static bool overlay_pressed(')
code += r'''
}
int main(int argc, char **argv) {
    assert(argc == 2); settings_directory = argv[1];
    int checks = 0, failures = 0;
#define CHECK(test) do { ++checks; if (!(test)) { ++failures; std::printf("FAIL line %d: %s\n", __LINE__, #test); } } while (0)
    using namespace wiiu;

    constexpr menu_shortcut::Button keys[] = {{"A", VPAD_BUTTON_A}, {"B", VPAD_BUTTON_B}};
    constexpr u32 ab = VPAD_BUTTON_A | VPAD_BUTTON_B;
    constexpr u32 triggers = VPAD_BUTTON_ZL | VPAD_BUTTON_ZR;
    CHECK(overlay_pressed(VPAD_BUTTON_STICK_L, VPAD_BUTTON_STICK_L));
    CHECK(!overlay_pressed(VPAD_BUTTON_ZR, triggers));
    CHECK(!overlay_pressed(triggers, triggers));
    CHECK(!overlay_pressed(VPAD_BUTTON_ZR, VPAD_BUTTON_ZR));
    CHECK(!overlay_pressed(0, triggers));
    for (auto invalid : {"", "A", "A+A", "A+B+C", "A+X", "A+"})
        CHECK(menu_shortcut::parse(invalid, keys) == 0);
    overlay_combo = menu_shortcut::parse("B+A", keys);
    CHECK(overlay_combo == ab && menu_shortcut::parse("A+B", keys) == ab);
    CHECK(!overlay_pressed(VPAD_BUTTON_STICK_L, VPAD_BUTTON_STICK_L));
    CHECK(!overlay_pressed(VPAD_BUTTON_ZR, triggers));
    CHECK(!overlay_pressed(VPAD_BUTTON_A, VPAD_BUTTON_A));
    CHECK(!overlay_pressed(VPAD_BUTTON_B, VPAD_BUTTON_B));
    CHECK(overlay_pressed(VPAD_BUTTON_A, ab | VPAD_BUTTON_STICK_L));
    CHECK(!overlay_pressed(0, ab));
    menu_input(VPAD_BUTTON_B, overlay_pressed(VPAD_BUTTON_B, ab));
    CHECK(menu_is_open);
    menu_input(VPAD_BUTTON_B, overlay_pressed(VPAD_BUTTON_B, ab));
    CHECK(!menu_is_open);
    menu_allowed = false;
    menu_input(VPAD_BUTTON_A, overlay_pressed(VPAD_BUTTON_A, ab));
    CHECK(!menu_is_open);
    menu_allowed = true;
    overlay_combo = 0;

    CHECK(Settings{}.resolution == 720);
    for (int rows : {240, 440, 480, 720, 1080}) {
        g_settings = Settings{}; g_settings.resolution = rows; settings_save();
        g_settings = Settings{}; settings_load();
        CHECK(g_settings.resolution == rows);
        start_resolution_for_test();
        CHECK(top_rows == (u32)rows && start_resolution == rows);
        float sx, sy;
        rt_scale(240, 400, sx, sy);
        CHECK(std::fabs(sx - rows / 240.0f) < 0.000001f && std::fabs(sy - rows / 240.0f) < 0.000001f);
        CHECK((u32)(240 * sx) == (u32)rows);
        std::printf("resolution %dp: top target %ux%u, scale %.8f\n", rows, (u32)(400 * sy), (u32)(240 * sx), sx);
        rt_scale(480, 400, sx, sy);
        CHECK(std::fabs(sx - rows / 480.0f) < 0.000001f && std::fabs(sy - rows / 240.0f) < 0.000001f);
        rt_scale(256, 416, sx, sy);
        CHECK(std::fabs(sx - rows / 240.0f) < 0.000001f && std::fabs(sy - rows / 240.0f) < 0.000001f);
        rt_scale(240, 320, sx, sy); CHECK(sx == 2 && sy == 2);
        rt_scale(256, 512, sx, sy, 240, 400);
        CHECK(std::fabs(sx - rows / 240.0f) < 0.000001f && sx == sy);
        rt_scale(512, 800, sx, sy); CHECK(sx == (rows == 1080 ? 2.25f : 1.5f) && sy == sx);
        rt_scale(64, 64, sx, sy); CHECK(sx == 1 && sy == 1);
    }
    for (const char *invalid : {"0", "-1", "241", "439", "441", "479", "481", "721", "bad"}) {
        { std::ofstream file(settings_directory + "/settings.ini"); file << "resolution=" << invalid << '\n'; }
        g_settings = Settings{}; settings_load(); CHECK(g_settings.resolution == 720);
    }
    g_settings = Settings{}; top_rows = start_resolution = 720; menu_is_open = true; menu_item = 6;
    for (int rows : {1080, 240, 440, 480, 720}) {
        settings_due = false; menu_input(VPAD_BUTTON_RIGHT, 0);
        CHECK(g_settings.resolution == rows && settings_due);
        CHECK(top_rows == 720 && start_resolution == 720);
    }
    for (int rows : {480, 440, 240, 1080, 720}) {
        settings_due = false; menu_input(VPAD_BUTTON_LEFT, 0);
        CHECK(g_settings.resolution == rows && settings_due);
        CHECK(top_rows == 720 && start_resolution == 720);
    }
    menu_is_open = false;
    for (bool profile : {false, true}) {
        darkmoon_profile=profile; frame_limit_mode=0; menu_is_open=false; menu_quit=false;
        menu_input(0, true);
        CHECK(menu_is_open);
        const auto rows = menu_rows();
        CHECK(rows.count() == (profile ? 16 : 15));
        CHECK(rows.network == rows.states + 2 && rows.quit == rows.network + 1);
        menu_item = rows.states; menu_input(VPAD_BUTTON_A, false);
        CHECK(checkpoint::requested == 4 && !menu_is_open);
        menu_input(0, true);
        menu_item = rows.states + 1; menu_input(VPAD_BUTTON_A, false);
        CHECK(checkpoint::requested == 2 && !menu_is_open);
        menu_input(0, true);
        menu_item=8; menu_input(VPAD_BUTTON_A,0);
        CHECK(frame_limit_mode == 1 && g_settings.wiiu_frame_limit == 1);
        const int render_mode = g_settings.wiiu_render_mode;
        menu_input(VPAD_BUTTON_A,0);
        CHECK(frame_limit_mode == 2 && g_settings.wiiu_render_mode == render_mode);
        menu_input(VPAD_BUTTON_A,0);
        CHECK(frame_limit_mode == 3 && g_settings.wiiu_render_mode == render_mode);
        settings_save();
        g_settings = Settings{}; settings_load();
        CHECK(g_settings.wiiu_frame_limit == 3);
        menu_input(VPAD_BUTTON_A,0);
        CHECK(frame_limit_mode == 0);
        menu_item=menu_rows().quit; menu_input(VPAD_BUTTON_A,0);
        assert(menu_quit);
    }
    menu_quit = false;
    menu_is_open = true;
    available_cheats = 2;
    const auto cheat_rows = menu_rows();
    CHECK(cheat_rows.cheats == cheat_rows.quit - 1);
    menu_item = cheat_rows.cheats;
    menu_input(VPAD_BUTTON_A, false);
    CHECK(cheat_choice == 1 && !menu_quit);
    menu_input(VPAD_BUTTON_RIGHT, false);
    CHECK(cheat_choice == 2);
    menu_input(VPAD_BUTTON_RIGHT, false);
    CHECK(cheat_choice == 0);
    menu_input(VPAD_BUTTON_LEFT, false);
    CHECK(cheat_choice == 2);
    available_cheats = cheat_choice = 0;
    const auto rows = menu_rows();
    auto tap = [&](int row) { menu_touch(700, (int)(rows.top(row) + rows.height() / 2)); };
    g_settings = Settings{};
    tap(rows.smooth);
    CHECK(menu_item == rows.smooth && g_settings.smooth);
    tap(rows.smooth);
    CHECK(!g_settings.smooth && !screen_smooth);
    settings_save();
    g_settings = Settings{}; settings_load();
    CHECK(!g_settings.smooth);

    CHECK(rows.performance == rows.smooth + 1 && rows.states == rows.performance + 1);
    CHECK(!rows.adjustable(rows.performance) && rows.adjustable(rows.smooth));
    tap(rows.performance);
    tap(rows.performance);
    CHECK(performance_open && !audio::dsp);
    menu_input(VPAD_BUTTON_A, false);
    CHECK(audio::dsp);
    menu_input(VPAD_BUTTON_DOWN, false);
    menu_input(VPAD_BUTTON_A, false);
    CHECK(!g_settings.wiiu_guarded_vertex_reuse && !use_vtx_cache && vtx_drop_all);
    settings_save();
    g_settings = Settings{};
    settings_load();
    CHECK(!g_settings.wiiu_guarded_vertex_reuse);
    vertex_reuse_sd_disabled = true;
    menu_input(VPAD_BUTTON_A, false);
    CHECK(!vertex_page_reuse);
    vertex_reuse_sd_disabled = false;
    menu_input(VPAD_BUTTON_A, false);
    CHECK(g_settings.wiiu_guarded_vertex_reuse && vertex_page_reuse == 1);
    menu_input(VPAD_BUTTON_B, false);
    CHECK(!performance_open);

    checkpoint::requested = 0;
    tap(rows.states);
    CHECK(menu_item == rows.states && checkpoint::requested == 0);
    tap(rows.states);
    CHECK(checkpoint::requested == 4 && !menu_is_open);
    CHECK(!save_backup::requests.view().busy);

    menu_is_open = false;
    menu_show_recovery("Cache stalled");
    menu_input(0, false);
    CHECK(menu_is_open && menu_item == 0 && vc_options);
    CHECK(std::string(recovery_menu_reason.load()) == "Cache stalled");
    CHECK(!recovery_menu_pending.load());
    menu_input(VPAD_BUTTON_B, false);
    CHECK(!menu_is_open);
    menu_input(0, false);
    CHECK(!menu_is_open);
    menu_input(0, true);
    CHECK(menu_is_open && !recovery_menu_reason.load());

    std::printf("overlay checks: %d, failures: %d\n", checks, failures);
    return failures ? 1 : 0;
}
'''
out = ROOT / 'build_win' / 'checkpoint_backup'
out.mkdir(parents=True, exist_ok=True)
cpp = out / 'test_menu.cpp'
exe = out / 'test_menu.exe'
cpp.write_text(code)
subprocess.run(build3ds.HOST_CXX + ['-std=c++20', '-O1', '-static', '-I' + str(ROOT / 'port' / 'wiiu'), str(cpp), '-lpthread', '-o', str(exe)], check=True)
with tempfile.TemporaryDirectory(prefix='3dii-resolution-') as folder:
    subprocess.run([str(exe), folder], check=True, timeout=10)
print('Save menu: state requests, touch and capped/uncapped rows passed')
