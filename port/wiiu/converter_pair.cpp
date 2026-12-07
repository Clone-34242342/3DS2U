#include "converter_pair.h"

#include <coreinit/debug.h>
#include <coreinit/dynload.h>
#include <nn/save/save.h>
#include <coreinit/mcp.h>
#include <coreinit/title.h>
#include <sysapp/launch.h>
#include <atomic>
#include <cstdio>
#include <filesystem>

#include "services/services.h"
#include "wiiu.h"

namespace wiiu {
namespace {
namespace fs = std::filesystem;
constexpr std::uint64_t home_wiiu = 0x000500003d008f02ull;
constexpr std::uint64_t urban_wiiu = 0x000500001d054500ull;
constexpr std::uint64_t home_3ds = 0x0004003000008f02ull;
constexpr std::uint64_t urban_3ds = 0x0004000000054500ull;
const fs::path bundled = "fs:/vol/content/converter-system";
const fs::path shared = "fs:/vol/external01/3DS2U/paired-system";
bool urban_active, home_active;
fs::path native_shared;
std::atomic<bool> launch_urban, launching_urban;

fs::path home_save_path() {
    OSDynLoad_Module save;
    if (OSDynLoad_Acquire("nn_save.rpl", &save) != OS_DYNLOAD_OK) return {};
    decltype(&SAVEGetSharedSaveDataPath) lookup = nullptr;
    OSDynLoad_FindExport(save, OS_DYNLOAD_EXPORT_FUNC, "SAVEGetSharedSaveDataPath",
                         reinterpret_cast<void **>(&lookup));
    char path[256] = "fs:";
    const bool found = lookup && lookup(home_wiiu, "converter-system", path + 3, sizeof path - 3) == SAVE_STATUS_OK && path[3] == '/';
    OSDynLoad_Release(save);
    return found ? fs::path(path) : fs::path{};
}

bool installed(std::uint64_t title) {
    const int mcp = MCP_Open();
    if (mcp < 0) return false;
    alignas(0x40) MCPTitleListType info{};
    const int result = MCP_GetTitleInfo(mcp, title, &info);
    MCP_Close(mcp);
    return result == 0 && info.titleId == title;
}

bool prepare_game(std::uint64_t title) {
    return title == urban_3ds && installed(urban_wiiu);
}

bool launch_game(std::uint64_t title) {
    if (!prepare_game(title)) return false;
    launch_urban.store(true);
    return true;
}

void publish_system_files(const fs::path &destination) {
    std::error_code error;
    fs::create_directories(destination, error);
    if (error) {
        OSReport("[converter] could not create system archive directory %s\n", destination.c_str());
        return;
    }
    for (fs::directory_iterator it(bundled, error), end; !error && it != end; it.increment(error)) {
        const auto source = it->path();
        if (source.extension() != ".romfs" || !it->is_regular_file(error)) continue;
        const auto target = destination / source.filename();
        const auto size = fs::file_size(source, error);
        if (error) break;
        std::error_code existing;
        if (fs::file_size(target, existing) == size && !existing) continue;
        if (!ensure_save_capacity(target.string(), size)) break;
        const auto temporary = target.string() + ".new";
        fs::copy_file(source, temporary, fs::copy_options::overwrite_existing, error);
        if (!error) fs::rename(temporary, target, error);
        if (error) {
            std::error_code cleanup;
            fs::remove(temporary, cleanup);
            break;
        }
        OSReport("[converter] published shared archive %s\n", source.filename().c_str());
    }
    if (error) OSReport("[converter] shared system data could not be published\n");
}
}

void configure_converter_pair(std::uint64_t guest_title) {
    if (OSGetTitleID() == home_wiiu && guest_title == home_3ds) {
        std::error_code error;
        if (!fs::is_directory(bundled, error)) return;
        home_active = true;
        publish_system_files("fs:/vol/save/common/converter-system");
        save_flush(true);
        publish_system_files(shared);
        kernel::configure_home_menu_launch(prepare_game, launch_game);
    }
    if (OSGetTitleID() == urban_wiiu && guest_title == urban_3ds) {
        std::error_code error;
        urban_active = fs::is_regular_file("fs:/vol/content/converter-paired-urban", error);
        if (urban_active && installed(home_wiiu)) {
            native_shared = home_save_path();
            menu_enable_converter_home();
        }
    }
}

bool return_to_converter_home() {
    if (!urban_active || !installed(home_wiiu)) return false;
    save_flush(true);
    OSReport("[converter] returning to the installed 3DS HOME Menu\n");
    _SYSLaunchTitleWithStdArgsInNoSplash(home_wiiu, nullptr);
    return true;
}

bool converter_pair_guest_exit() {
    return home_active && (launch_urban.load() || launching_urban.load());
}

void dispatch_converter_pair() {
    if (!launch_urban.load()) return;
    launching_urban.store(true);
    launch_urban.store(false);
    save_flush(true);
    OSReport("[converter] launching installed Urban Champion\n");
    _SYSLaunchTitleWithStdArgsInNoSplash(urban_wiiu, nullptr);
}

std::string paired_system_archive(const char *name) {
    if (home_active) {
        const auto path = bundled / name;
        std::error_code error;
        return fs::is_regular_file(path, error) ? path.string() : std::string{};
    }
    if (!urban_active) return {};
    for (const auto &root : {native_shared, shared}) {
        if (root.empty()) continue;
        const auto path = root / name;
        if (FILE *file = fopen(path.c_str(), "rb")) {
            fclose(file);
            OSReport("[converter] system archive %s from %s\n", name, root == native_shared ? "HOME save" : "SD fallback");
            return path.string();
        }
    }
    return {};
}
}
