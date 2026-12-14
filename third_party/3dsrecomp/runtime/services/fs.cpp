// fs:USER: RomFS from romfs.bin, save data / extdata / sdmc in host folders.
#ifdef __WIIU__
#include "converter_pair.h"
#include <coreinit/mcp.h>
#include <coreinit/debug.h>
#endif
#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef _WIN32
#include <io.h>
#endif

#if defined(__WIIU__) && defined(__WUT__)
#define ROMFS_WIIU_WORKERS
#include <coreinit/event.h>
#include <coreinit/thread.h>
#include <coreinit/time.h>
#include <malloc.h>
#include <new>
#endif

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <charconv>
#include <filesystem>
#include <chrono>
#include <functional>
#include <limits>
#include <map>
#include <memory>
#include <mutex>

#include "../cloud.h"
#include "../loader.h"
#include "../service.h"
#include "services.h"

namespace stacks {
void save_written(const std::string &path);  // (runtime/stacks.h)
}

namespace fsys = std::filesystem;

#ifdef __WIIU__
namespace wiiu {
bool av_timing_enabled();
void note(const char *fmt, ...);  // frontend_wiiu.cpp
void fs_begin(u32 op);
void fs_end();
void romfs_begin();  // the game data's reads: a lock of their own (frontend_wiiu.cpp)
void romfs_end();
void direct_read_open(const char *path, int fd, u64 size);  // direct_read.cpp
bool direct_read(void *dst, u32 len, u64 off, bool *cached = nullptr);
long save_write(int fd, const void *data, u32 len, u64 at);  // save_storage.cpp
void save_resize(int fd, u64 size);
void save_dirty();
bool ensure_save_capacity(const std::string &file, u64 incoming);
// the game's save files held in memory, written out by the card thread (save_storage.cpp)
struct SaveFile;
std::shared_ptr<SaveFile> save_file_open(const std::string &path, int fd);
void save_file_close(SaveFile &f);
void save_file_close_direct(const std::string &path);
long save_file_read(SaveFile &f, void *to, u32 len, u64 at);
long save_file_write(SaveFile &f, const void *from, u32 len, u64 at);
u64 save_file_size(SaveFile &f);
void save_file_resize(SaveFile &f, u64 size);
bool save_settle(const std::string &prefix, bool forget);
}
using wiiu::save_write;
using wiiu::save_resize;
#define FS_NOTE(...) wiiu::note(__VA_ARGS__)
#define SAVE_DIRTY() wiiu::save_dirty()
#define SAVE_SETTLE(prefix, forget) wiiu::save_settle(prefix, forget)
#define SAVE_CAPACITY(path, size) wiiu::ensure_save_capacity(path, size)
// a file operation of the game's: it takes its turn with the others, and a frozen game reports which one it's stuck in. Reads of the game's RomFS (0x0802, read
// only, from the title's content) take turns only among themselves, so a save being written out or flushed (seconds, for Tomodachi Life) never holds up loading.
struct FsIo {
    const bool romfs;
    explicit FsIo(u32 op) : romfs(op == 0x0802) { romfs ? wiiu::romfs_begin() : wiiu::fs_begin(op); }
    ~FsIo() { romfs ? wiiu::romfs_end() : wiiu::fs_end(); }
};
#else
#define FS_NOTE(...)
#define SAVE_DIRTY()
#define SAVE_SETTLE(prefix, forget) true
#define SAVE_CAPACITY(path, size) true
struct FsIo {
    explicit FsIo(u32) {}
};
static long save_write(int fd, const void *data, u32 len, u64 at) { return pwrite(fd, data, len, (off_t)at); }
static void save_resize(int fd, u64 size) {
    if (ftruncate(fd, (off_t)size)) {
    }
}
#endif

namespace kernel {

static u32 fs_err(u32 desc, u32 summary, u32 level = 25) { return (level << 27) | (summary << 21) | (17 << 10) | desc; }
static const u32 ERR_FILE_NOT_FOUND = fs_err(112, 4);
static const u32 ERR_PATH_NOT_FOUND = fs_err(113, 4);
static const u32 ERR_NOT_FOUND = fs_err(120, 4);
static const u32 ERR_NOT_FORMATTED = fs_err(340, 5);
static const u32 ERR_FILE_EXISTS = fs_err(180, 1);
static const u32 ERR_DIR_EXISTS = fs_err(185, 1);
static const u32 ERR_ARCHIVE = fs_err(101, 4);
static const u32 ERR_UNSUPPORTED = fs_err(760, 6, 28);
static const u32 ERR_FS_IO = fs_err(0, 11, 27);  // FS/Internal/Permanent: host cause has no verified CTR description
static const u32 ERR_FS_PERMISSION = fs_err(630, 8, 27);  // CommandNotAllowed

static u32 delete_error(const std::error_code &ec) {
    if (!ec || ec == std::errc::no_such_file_or_directory) return ERR_FILE_NOT_FOUND;
    if (ec == std::errc::not_a_directory) return ERR_PATH_NOT_FOUND;
    if (ec == std::errc::permission_denied || ec == std::errc::operation_not_permitted ||
        ec == std::errc::read_only_file_system) return ERR_FS_PERMISSION;
    if (ec == std::errc::directory_not_empty) return fs_err(240, 9);
    if (ec == std::errc::is_a_directory) return fs_err(250, 9);
    if (ec == std::errc::no_space_on_device) return fs_err(210, 3);
    return ERR_FS_IO;
}

static u32 delete_host_file(const std::string &path, std::error_code &ec) {
    // Aroma versions can turn remove(ENOENT) into MEDIA_ERROR/EIO. Check
    // absence explicitly, so normal startup cleanup retains the missing-file
    // result without hiding an actual I/O or permission failure.
    const auto status = fsys::symlink_status(path, ec);
    if (ec || status.type() == fsys::file_type::not_found) return delete_error(ec);
    if (fsys::is_directory(status)) return fs_err(250, 9);  // DeleteFile must not remove directories
    const bool removed = fsys::remove(path, ec);
    return removed && !ec ? 0 : delete_error(ec);
}

static const u32 ERR_IO = fs_err(1007, 11);  // NoData, Internal: cached changes could not reach storage

}  // namespace kernel
extern std::string g_save_base;
namespace kernel {

std::string save_root() {
    char tid[32];
    snprintf(tid, sizeof tid, "%016llx", (unsigned long long)g_game.program_id);
    return g_save_base + "/" + std::string(tid);
}

}  // namespace kernel
// Held while the game writes its save, and while cloud saves read it (runtime/cloud.mm): never half a write
static std::mutex g_save_mx;
void save_lock() { g_save_mx.lock(); }
void save_unlock() { g_save_mx.unlock(); }
namespace kernel {
// A change to the game's own save (savedata/, extdata/): cloud saves upload it a little later
#ifdef RECOMP_RESUMABLE
static u64 checkpoint_write_epoch;
#endif
static void save_mutated() {
#ifdef RECOMP_RESUMABLE
    ++checkpoint_write_epoch;
#endif
    SAVE_DIRTY();
}
static void save_changed(const std::string &path) {
    save_mutated();
    static const std::string root = save_root() + "/";
    if (path.compare(0, root.size(), root)) return;
    stacks::save_written(path);  // (before the cloud copy is made: the stacks file goes with the save)
    cloud_save_written();
}

// ---- paths
struct LowPath {
    u32 type = 1;
    std::vector<u8> data;
    std::string str() const {
        if (type == 3) return std::string(data.begin(), std::find(data.begin(), data.end(), 0));
        if (type == 4) {
            std::string s;
            for (size_t i = 0; i + 1 < data.size(); i += 2) {
                u16 ch = data[i] | (data[i + 1] << 8);
                if (!ch) break;
                if (ch < 0x80) s += (char)ch;
                else if (ch < 0x800) {
                    s += (char)(0xC0 | (ch >> 6));
                    s += (char)(0x80 | (ch & 0x3F));
                } else {
                    s += (char)(0xE0 | (ch >> 12));
                    s += (char)(0x80 | ((ch >> 6) & 0x3F));
                    s += (char)(0x80 | (ch & 0x3F));
                }
            }
            return s;
        }
        if (type == 1) return "";
        std::string s;  // binary: hex
        char b[4];
        for (u8 c : data) {
            snprintf(b, sizeof b, "%02x", c);
            s += b;
        }
        return s;
    }
    u32 word(int i) const {
        u32 v = 0;
        if ((size_t)(4 * i + 4) <= data.size()) memcpy(&v, &data[4 * i], 4);
        return le32(v);
    }
};

static LowPath read_path(u32 type, u32 size, u32 ptr) {
    LowPath p;
    p.type = type;
    if (size && ptr) p.data.assign(gptr(ptr), gptr(ptr) + size);
    return p;
}

static std::string sanitize(const std::string &s) {
    // resolve . and .. (homebrew passes paths like /3ds/../rom.nes), never leaving the archive folder
    std::vector<std::string> parts;
    for (const auto &part : fsys::path(s)) {
        std::string q = part.string();
        if (q == "/" || q == "." || q.empty()) continue;
        if (q == "..") {
            if (!parts.empty()) parts.pop_back();
            continue;
        }
        parts.push_back(q);
    }
    std::string out;
    for (auto &q : parts) out += "/" + q;
    return out;
}

// ---- archives
struct Archive {
#ifdef RECOMP_RESUMABLE
    void state_fields(checkpoint::Archive &a) { a.fields(id, host, romfs, dlc); }
#endif
    u32 id;
    std::string host;  // host folder for directory-backed archives, or the RomFS image of a system archive
    bool romfs = false;
    bool dlc = false;  // add-on content: host is the prefix of its contents' RomFS images, dlc_<content index>.romfs (builder/dumps.py)
};

#ifdef __WIIU__
static std::string shared_system_archive_path(const char *name) {
    constexpr char root[] = "fs:/vol/external01/3DS2U/system-archives";
    const std::string index = std::string(root) + "/active.txt";
    const std::unique_ptr<FILE, decltype(&fclose)> file(fopen(index.c_str(), "rb"), fclose);
    if (!file) return {};
    char line[84];
    if (!fgets(line, sizeof line, file.get()) || strcmp(line, "3ds-system-archives 1\n")) return {};
    std::string match, previous_id;
    for (unsigned count = 0; fgets(line, sizeof line, file.get()); ++count) {
        if (count >= 7 || strlen(line) != 82 || line[16] != ' ' || line[81] != '\n')
            return {};
        constexpr char hex[] = "0123456789abcdef";
        if (strspn(line, hex) != 16 || strspn(line + 17, hex) != 64) return {};
        std::string id(line, 16);
        if (id <= previous_id) return {};
        previous_id = id;
        if (!strncmp(line, name, 16)) {
            match = std::string(root) + "/blobs/" + std::string(line + 17, 64) + ".romfs";
        }
    }
    if (ferror(file.get()) || match.empty() || !fsys::exists(match)) return {};
    return match;
}
#endif

// System archives (NCCH archive 0x2345678A) come from system_archives/<title id>.romfs, next to the game files
// in the working directory or in the source tree (tools/import_system_archives.py makes them).
static std::string converter_library_root() {
    return g_game.dir + "/converter-library";
}

static std::string manual_archive_path;
static u64 manual_archive_title;

void configure_manual_archive(const std::string &path) {
    manual_archive_path = path;
    const auto id = fsys::path(path).parent_path().parent_path().filename().string();
    std::from_chars(id.data(), id.data() + id.size(), manual_archive_title, 16);
}

static bool converter_file_magic(const fsys::path &path, const char *expected) {
    FILE *file = fopen(path.c_str(), "rb");
    if (!file) return false;
    char magic[4];
    const bool valid = fread(magic, 1, sizeof magic, file) == sizeof magic &&
                       memcmp(magic, expected, sizeof magic) == 0;
    fclose(file);
    return valid;
}

static bool converter_valid_icon(const fsys::path &path) {
    std::error_code error;
    return fsys::file_size(path, error) == 0x36c0 && !error && converter_file_magic(path, "SMDH");
}

#ifdef __WIIU__
struct ConverterWup {
    u64 title;
    fsys::path icon;
};

static const std::map<u64, ConverterWup> &converter_wup_titles() {
    static const auto titles = [] {
        std::map<u64, ConverterWup> result;
        if ((g_game.program_id >> 32) != 0x00040030) return result;
        const int mcp = MCP_Open();
        if (mcp < 0) return result;
        const fsys::path roots[] = {
            "fs:/vol/external01/3DS2U/wup-icons",
            "fs:/vol/storage_mlc01/usr/title/00050000",
            "fs:/vol/storage_usb01/usr/title/00050000",
            "fs:/vol/storage_usb02/usr/title/00050000"
        };
        for (const auto &root : roots) {
            const bool sd = root.filename() == "wup-icons";
            std::error_code error;
            for (fsys::directory_iterator it(root, error), end; !error && it != end; it.increment(error)) {
                const auto name = it->path().filename().string();
                if (sd ? name.size() != 13 || !name.ends_with(".smdh") : name.size() != 8) continue;
                u32 low = 0;
                const auto parsed = std::from_chars(name.data(), name.data() + 8, low, 16);
                const auto prefix = low >> 24;
                if (parsed.ec != std::errc{} || parsed.ptr != name.data() + 8 ||
                    (low & 0xff) || (prefix != 0x1d && prefix != 0x1e)) continue;
                const u64 guest = 0x0004000000000000ull | (low & 0xffff00) |
                                  (prefix == 0x1e ? 0xf000000u : 0);
                if (result.contains(guest)) continue;
                const u64 title = 0x0005000000000000ull | low;
                struct alignas(64) TitleBuffer { MCPTitleListType info; } buffer{};
                if (MCP_GetTitleInfo(mcp, title, &buffer.info) != 0 ||
                    buffer.info.titleId != title) continue;
                const auto icon = sd ? it->path() : it->path() / "content/exefs_icon.bin";
                if (!converter_valid_icon(icon)) continue;
                result.emplace(guest, ConverterWup{title, icon});
            }
        }
        MCP_Close(mcp);
        OSReport("[3DS2U] HOME found %u installed WUP games\n", static_cast<unsigned>(result.size()));
        return result;
    }();
    return titles;
}

void preload_converter_wup_titles() {
    converter_wup_titles();
}

u64 converter_wup_title(u64 guest) {
    const auto &titles = converter_wup_titles();
    const auto it = titles.find(guest);
    return it != titles.end() ? it->second.title : 0;
}

static std::map<u64, fsys::path> converter_homebrew_icons() {
    std::map<u64, fsys::path> icons;
    if ((g_game.program_id >> 32) != 0x00040030) return icons;
    const fsys::path apps = "fs:/vol/external01/wiiu/apps";
    std::error_code error;
    for (fsys::directory_iterator it(apps, error), end; !error && it != end; it.increment(error)) {
        const auto icon = it->path();
        const auto name = icon.filename().string();
        if (name.size() <= 27 || !name.ends_with(".smdh")) continue;
        const auto at = name.size() - 21;
        if (name.compare(at - 6, 6, ".wuhb.") != 0) continue;
        u64 title = 0;
        const auto id = std::from_chars(name.data() + at, name.data() + at + 16, title, 16);
        if (id.ec != std::errc{} || id.ptr != name.data() + at + 16 || (title >> 32) != 0x00040000) continue;
        if (!converter_valid_icon(icon) || !converter_file_magic(apps / name.substr(0, at - 1), "WUHB")) continue;
        const auto existing = icons.find(title);
        if (existing == icons.end() || icon < existing->second) icons[title] = icon;
    }
    return icons;
}

std::string converter_homebrew_bundle(u64 title) {
    const auto icons = converter_homebrew_icons();
    const auto found = icons.find(title);
    if (found == icons.end()) return {};
    const auto name = found->second.filename().string();
    return "wiiu/apps/" + name.substr(0, name.size() - 22);
}
#endif

std::string converter_title_icon(u64 tid) {
    if ((tid >> 32) != 0x00040000) return {};
    char name[32];
    snprintf(name, sizeof name, "/%016llx.smdh", (unsigned long long)tid);
    const auto path = converter_library_root() + name;
    if (converter_valid_icon(path)) return path;
#ifdef __WIIU__
    const auto &wups = converter_wup_titles();
    if (const auto found = wups.find(tid); found != wups.end()) return found->second.icon.string();
    const auto icons = converter_homebrew_icons();
    if (const auto found = icons.find(tid); found != icons.end()) return found->second.string();
#endif
    return {};
}

std::vector<u64> converter_library_titles() {
    std::vector<u64> titles;
    std::error_code ec;
    for (fsys::directory_iterator it(converter_library_root(), ec), end; !ec && it != end; it.increment(ec)) {
        const auto name = it->path().filename().string();
        if (name.size() != 21 || name.compare(16, 5, ".smdh") != 0) continue;
        u64 tid = 0;
        const auto parsed = std::from_chars(name.data(), name.data() + 16, tid, 16);
        if (parsed.ptr == name.data() + 16 && parsed.ec == std::errc{} &&
            (tid >> 32) == 0x00040000 && converter_valid_icon(it->path()))
            titles.push_back(tid);
    }
#ifdef __WIIU__
    for (const auto &entry : converter_wup_titles()) titles.push_back(entry.first);
    for (const auto &[title, icon] : converter_homebrew_icons())
        titles.push_back(title);
#endif
    std::sort(titles.begin(), titles.end());
    titles.erase(std::unique(titles.begin(), titles.end()), titles.end());
    return titles;
}

std::string home_theme_catalog() {
#ifdef __WIIU__
    if (g_game.program_id == 0x0004003000008f02ull) {
        for (const std::string root : {"fs:/vol/external01/3DS2U/SD3DSCARD/Themes/catalog",
                                       "fs:/vol/external01/SD3DSCARD/Themes/catalog"}) {
            const std::array<const char *, 4> files{"dlc_title.bin", "dlc_ticket.bin", "dlc_contents.bin", "dlc_00000000.romfs"};
            if (std::all_of(files.begin(), files.end(), [&](const char *file) {
                std::error_code error;
                return fsys::is_regular_file(root + "/" + file, error);
            })) return root;
        }
    }
#endif
    return {};
}

std::string system_archive_path(u64 tid) {
    char name[64];
    snprintf(name, sizeof name, "%016llx.romfs", (unsigned long long)tid);
    #ifdef __WIIU__
    if (fsys::exists(g_game.dir + "/" + name)) return g_game.dir + "/" + name;
    auto paired = wiiu::paired_system_archive(name);
    if (!paired.empty()) return paired;
    return shared_system_archive_path(name);
#endif
    for (std::string dir : {g_game.dir + "/../system_archives/", g_game.dir + "/system_archives/", std::string("system_archives/")
#ifdef RECOMP_SOURCE_DIR
                            , std::string(RECOMP_SOURCE_DIR "/system_archives/")
#endif
         }) {
        if (fsys::exists(dir + name)) return dir + name;
    }
    return "";
}

std::vector<u8> system_archive_file(u64 tid, const std::string &want) {
    std::string host = system_archive_path(tid);
    FILE *f = host.empty() ? nullptr : fopen(host.c_str(), "rb");
    if (!f) return {};
    std::vector<u8> d;
    u8 buf[65536];
    for (size_t n; (n = fread(buf, 1, sizeof buf, f)) > 0;) d.insert(d.end(), buf, buf + n);
    fclose(f);
    size_t base = d.size() >= 4 && !memcmp(d.data(), "IVFC", 4) ? 0x1000 : 0;  // level 3 image
    auto u = [&](size_t o) { u32 v = 0; if (base + o + 4 <= d.size()) memcpy(&v, &d[base + o], 4); return le32(v); };
    u32 dmo = u(0x0C), fmo = u(0x1C), dato = u(0x24);
    auto name = [&](size_t o, u32 len) {
        std::string s;
        for (u32 i = 0; i + 1 < len && base + o + i < d.size(); i += 2) s += (char)d[base + o + i];
        return s;
    };
    std::vector<u8> out;
    std::function<void(u32, std::string)> walk = [&](u32 dir, std::string path) {
        for (u32 fe = u(dmo + dir + 12); fe != 0xFFFFFFFF && out.empty(); fe = u(fmo + fe + 4)) {
            if (path + "/" + name(fmo + fe + 32, u(fmo + fe + 28)) != want) continue;
            u64 off = base + dato + ((u64)u(fmo + fe + 8) | (u64)u(fmo + fe + 12) << 32);
            u64 size = (u64)u(fmo + fe + 16) | (u64)u(fmo + fe + 20) << 32;
            if (off + size <= d.size()) out.assign(d.begin() + off, d.begin() + off + size);
        }
        for (u32 c = u(dmo + dir + 8); c != 0xFFFFFFFF && out.empty(); c = u(dmo + c + 4))
            walk(c, path + "/" + name(dmo + c + 24, u(dmo + c + 20)));
    };
    walk(0, "");
    return out;
}

static std::map<u64, Archive> archives;
static u64 next_archive = 1;

static int romfs_fd = -1;
static u64 romfs_size;

// RomFS index, for logging which files the game reads
struct RomfsFile {
    u64 off, size;
    std::string path;
};
static std::vector<RomfsFile> romfs_index;
// RECOMP_ROMFS_SWAP="A=B,...": every RomFS file whose name contains A gets the data of the file named with B
// instead (by rewriting its metadata entry as the game reads it), e.g. FirstStage=CaveInkStage to load another
// level in place of World 1-1 when testing.
struct RomfsPatch { u64 at; u8 bytes[16]; };
static std::vector<RomfsPatch> romfs_patches;
// RECOMP_ROMFS_REPLACE="<path>=<host file>,...": serve a host file in place of a RomFS file (for mods and tests).
// Its data is placed past the end of the image, where reads are redirected to the host file.
struct RomfsExtra { u64 off, size; int fd; };
static std::vector<RomfsExtra> romfs_extra;

static ssize_t romfs_read_at(void *dst, size_t len, u64 off) {
#ifdef __WIIU__
    if (len <= UINT32_MAX && wiiu::direct_read(dst, (u32)len, off)) return (ssize_t)len;
#endif
    return pread(romfs_fd, dst, len, (off_t)off);
}

static void build_romfs_index() {
    std::vector<u8> hdr(0x28);
    if (romfs_read_at(hdr.data(), 0x28, 0) != 0x28) return;
    auto u32at = [](const std::vector<u8> &b, size_t o) { u32 v; memcpy(&v, &b[o], 4); return le32(v); };
    u32 dmeta_off = u32at(hdr, 0x0C), dmeta_len = u32at(hdr, 0x10);
    u32 fmeta_off = u32at(hdr, 0x1C), fmeta_len = u32at(hdr, 0x20);
    u32 data_off = u32at(hdr, 0x24);
    std::vector<u8> dm(dmeta_len), fm(fmeta_len);
    if (romfs_read_at(dm.data(), dmeta_len, dmeta_off) != (ssize_t)dmeta_len) return;
    if (romfs_read_at(fm.data(), fmeta_len, fmeta_off) != (ssize_t)fmeta_len) return;
    auto name = [](const std::vector<u8> &b, size_t o, u32 len) {
        std::string s;
        for (u32 i = 0; i + 1 < len; i += 2) s += (char)b[o + i];
        return s;
    };
    std::function<void(u32, std::string)> walk = [&](u32 d, std::string path) {
        u32 child = u32at(dm, d + 8), file = u32at(dm, d + 12);
        while (file != 0xFFFFFFFF) {
            u64 fo, fs;
            memcpy(&fo, &fm[file + 8], 8);
            memcpy(&fs, &fm[file + 16], 8);
            fo = le64(fo);
            fs = le64(fs);
            romfs_index.push_back({data_off + fo, fs, path + "/" + name(fm, file + 32, u32at(fm, file + 28))});
            file = u32at(fm, file + 4);
        }
        while (child != 0xFFFFFFFF) {
            walk(child, path + "/" + name(dm, child + 24, u32at(dm, child + 20)));
            child = u32at(dm, child + 4);
        }
    };
    walk(0, "");
    if (const char *rp = getenv("RECOMP_ROMFS_REPLACE")) {
        std::map<std::string, u32> entry;
        std::function<void(u32, std::string)> walk2 = [&](u32 d, std::string path) {
            for (u32 f = u32at(dm, d + 12); f != 0xFFFFFFFF; f = u32at(fm, f + 4))
                entry[path + "/" + name(fm, f + 32, u32at(fm, f + 28))] = f;
            for (u32 c = u32at(dm, d + 8); c != 0xFFFFFFFF; c = u32at(dm, c + 4))
                walk2(c, path + "/" + name(dm, c + 24, u32at(dm, c + 20)));
        };
        walk2(0, "");
        u64 end = (romfs_size + 0xFFF) & ~0xFFFull;
        std::string spec = rp;
        for (size_t pos = 0; pos < spec.size();) {
            size_t e = spec.find(',', pos);
            std::string item = spec.substr(pos, e == std::string::npos ? std::string::npos : e - pos);
            pos = e == std::string::npos ? spec.size() : e + 1;
            size_t eq = item.find('=');
            auto it = eq == std::string::npos ? entry.end() : entry.find(item.substr(0, eq));
            int fd = eq == std::string::npos ? -1 : open(item.substr(eq + 1).c_str(), O_RDONLY);
            if (it == entry.end() || fd < 0) {
                LOG("[fs] romfs replace: cannot use '%s'\n", item.c_str());
                continue;
            }
            struct stat st;
            fstat(fd, &st);
            romfs_extra.push_back({end, (u64)st.st_size, fd});
            RomfsPatch p;
            p.at = fmeta_off + it->second + 8;
            u64 fo = end - data_off, sz = (u64)st.st_size;
            memcpy(p.bytes, &fo, 8);
            memcpy(p.bytes + 8, &sz, 8);
            romfs_patches.push_back(p);
            LOG("[fs] romfs replace: %s <- %s\n", it->first.c_str(), item.substr(eq + 1).c_str());
            end = (end + sz + 0xFFF) & ~0xFFFull;
        }
        romfs_size = end;
    }
    if (const char *sw = getenv("RECOMP_ROMFS_SWAP")) {
        std::map<std::string, u32> entry;  // path -> offset of its file metadata entry
        std::function<void(u32, std::string)> walk2 = [&](u32 d, std::string path) {
            for (u32 f = u32at(dm, d + 12); f != 0xFFFFFFFF; f = u32at(fm, f + 4))
                entry[path + "/" + name(fm, f + 32, u32at(fm, f + 28))] = f;
            for (u32 c = u32at(dm, d + 8); c != 0xFFFFFFFF; c = u32at(dm, c + 4))
                walk2(c, path + "/" + name(dm, c + 24, u32at(dm, c + 20)));
        };
        walk2(0, "");
        std::string spec = sw;
        for (size_t pos = 0; pos < spec.size();) {
            size_t e = spec.find(',', pos);
            std::string item = spec.substr(pos, e == std::string::npos ? std::string::npos : e - pos);
            pos = e == std::string::npos ? spec.size() : e + 1;
            size_t eq = item.find('=');
            if (eq == std::string::npos) continue;
            std::string from = item.substr(0, eq), to = item.substr(eq + 1);
            for (auto &[path, f] : entry) {
                size_t at = path.find(from);
                if (at == std::string::npos) continue;
                auto it = entry.find(path.substr(0, at) + to + path.substr(at + from.size()));
                if (it == entry.end()) continue;
                RomfsPatch p;
                p.at = fmeta_off + f + 8;
                memcpy(p.bytes, &fm[it->second + 8], 16);
                romfs_patches.push_back(p);
                LOG("[fs] romfs swap: %s -> %s\n", path.c_str(), it->first.c_str());
            }
        }
    }
    std::sort(romfs_index.begin(), romfs_index.end(), [](auto &a, auto &b) { return a.off < b.off; });
}

#ifdef __WIIU__
// Mario Kart 7 opens BCSTM streams with a 0x140-byte read, including
// the normal and final-lap versions. Cache the prefix without loading audio data.
constexpr size_t kTrackMusicPrefixBytes = 0x140;
struct StreamHeader {
    u64 offset;
    std::array<u8, kTrackMusicPrefixBytes> bytes;
};
static std::vector<StreamHeader> track_music_headers;

#ifdef ROMFS_WIIU_WORKERS
// A trace-guided hint file names immutable ranges in the currently mounted ROM.
struct RomfsFree {
    void operator()(void *p) const { free(p); }
};
using RomfsBytes = std::unique_ptr<u8, RomfsFree>;
struct RomfsWarmRange {
    u64 offset = 0;
    size_t size = 0;
    RomfsBytes bytes;
};
static std::vector<RomfsWarmRange> romfs_warm_ranges;

struct CourseMusic {
    u64 offset, size;
    std::array<u64, 2> stream_offset, stream_size;
};
static std::vector<CourseMusic> course_music;
static std::array<RomfsWarmRange, 2> active_course_music;
static std::array<size_t, 2> course_music_ready;
static std::mutex course_music_mutex;
static OSEvent course_music_signal;
static OSThread course_music_thread;
static std::atomic<bool> course_music_worker_started;
static CourseMusic requested_course_music{};
static u64 course_music_queued_ns;
static u64 course_music_generation;

static std::atomic<unsigned> foreground_romfs_reads;
static std::atomic<bool> romfs_workers_stopping;
static std::atomic<bool> romfs_workers_active;

struct ForegroundRomfsRead {
    const bool active = romfs_workers_active.load(std::memory_order_relaxed);
    ForegroundRomfsRead() {
        if (active) foreground_romfs_reads.fetch_add(1, std::memory_order_relaxed);
    }
    ~ForegroundRomfsRead() {
        if (active) foreground_romfs_reads.fetch_sub(1, std::memory_order_relaxed);
    }
};
static std::mutex background_romfs_io;

static ssize_t background_romfs_read(int fd, void* buffer, size_t size, u64 offset,
                                     const std::atomic<bool>* enabled = nullptr) {
    while (!romfs_workers_stopping.load(std::memory_order_relaxed) &&
           (!enabled || enabled->load(std::memory_order_relaxed))) {
        if (!foreground_romfs_reads.load(std::memory_order_relaxed)) {
            std::lock_guard<std::mutex> lock(background_romfs_io);
            if (!foreground_romfs_reads.load(std::memory_order_relaxed) &&
                (!enabled || enabled->load(std::memory_order_relaxed))) {
                const OSTime start = wiiu::av_timing_enabled() ? OSGetSystemTime() : 0;
                const auto result = pread(fd, buffer, size, offset);
                if (start) {
                    const OSTime end = OSGetSystemTime();
                    LOG("[frame-trace] romfs-background start=%llu end=%llu offset=%llx length=%u returned=%lld\n",
                        (unsigned long long)OSTicksToMicroseconds(start),
                        (unsigned long long)OSTicksToMicroseconds(end),
                        (unsigned long long)offset, (unsigned)size, (long long)result);
                }
                return result;
            }
        }
        OSSleepTicks(OSMillisecondsToTicks(1));
    }
    return -1;
}

static int cache_course_music(int, void*) {
    if (romfs_workers_stopping) return 0;
    constexpr size_t chunk_size = 128 << 10;
    auto* buffer = static_cast<u8*>(memalign(64, chunk_size));
    const int fd = open((g_game.dir + "/romfs.bin").c_str(), O_RDONLY);
    if (!buffer || fd < 0) {
        free(buffer);
        if (fd >= 0) close(fd);
        LOG("[course-music] background reader unavailable\n");
        return 0;
    }
    u64 last = 0;
    while (!romfs_workers_stopping) {
        OSWaitEvent(&course_music_signal);
        if (romfs_workers_stopping) break;
        u64 picked;
        CourseMusic request;
        u64 generation, queued;
        {
            std::lock_guard<std::mutex> lock(course_music_mutex);
            request = requested_course_music;
            generation = course_music_generation;
            queued = course_music_queued_ns;
            picked = real_ns();
        }
        if (last == generation) continue;
        last = generation;
        std::array<RomfsWarmRange, 2> streams;
        {
            std::lock_guard<std::mutex> lock(course_music_mutex);
            if (course_music_generation != last) continue;
            active_course_music.swap(streams);
            course_music_ready = {};
        }
        streams = {};
        for (unsigned i = 0; i < streams.size(); ++i) {
            streams[i].offset = request.stream_offset[i];
            streams[i].bytes.reset(static_cast<u8*>(malloc(request.stream_size[i])));
        }
        if (!streams[0].bytes || !streams[1].bytes) {
            LOG("[course-music] skipping cache allocation\n");
            continue;
        }
        {
            std::lock_guard<std::mutex> lock(course_music_mutex);
            if (course_music_generation != last) continue;
            active_course_music.swap(streams);
        }
        const u64 started = real_ns();
        size_t loaded[2]{};
        // Publish the first part of both streams early, then fill the remainder.
        for (size_t at = 0; at < std::max(request.stream_size[0], request.stream_size[1]); at += chunk_size) {
            for (unsigned i = 0; i < 2; ++i) {
                if (romfs_workers_stopping) break;
                if (at >= request.stream_size[i] || loaded[i] != at) continue;
                const size_t count = std::min<u64>(chunk_size, request.stream_size[i] - at);
                {
                    std::lock_guard<std::mutex> lock(course_music_mutex);
                    if (course_music_generation != last) break;
                }
                if (background_romfs_read(fd, buffer, count, request.stream_offset[i] + at) != (ssize_t)count) continue;
                {
                    std::lock_guard<std::mutex> lock(course_music_mutex);
                    if (course_music_generation != last) break;
                    memcpy(active_course_music[i].bytes.get() + at, buffer, count);
                    course_music_ready[i] = loaded[i] = at + count;
                }
                // Give other file requests a turn between chunks.
                OSSleepTicks(OSMillisecondsToTicks(1));
            }
            std::lock_guard<std::mutex> lock(course_music_mutex);
            if (romfs_workers_stopping || course_music_generation != last) break;
        }
        LOG("[course-music] course %llx: async normal %u/%u bytes, final %u/%u bytes in %llu ms, queue to worker %llu us\n",
            (unsigned long long)request.offset,
            (unsigned)loaded[0], (unsigned)request.stream_size[0],
            (unsigned)loaded[1], (unsigned)request.stream_size[1],
            (unsigned long long)((real_ns() - started) / 1000000),
            (unsigned long long)((picked - queued) / 1000));
    }
    close(fd);
    free(buffer);
    return 0;
}

static void start_course_music_worker() {
    if (course_music.empty() || romfs_workers_stopping) return;
    alignas(16) static u8 stack[32 << 10];
    OSInitEvent(&course_music_signal, FALSE, OS_EVENT_MODE_AUTO);
    course_music_worker_started = OSCreateThread(&course_music_thread, cache_course_music, 0, nullptr,
        stack + sizeof stack, sizeof stack, 24, OS_THREAD_ATTRIB_AFFINITY_CPU0);
    if (course_music_worker_started) {
        romfs_workers_active = true;
        OSResumeThread(&course_music_thread);
    }
}

// The PC resolves course and stream names against this dump's RomFS index.
static void load_course_music_index() {
    if ((g_game.program_id & ~0xffULL) != 0x0004000000030800ULL) return;
    FILE* hints = fopen((g_game.dir + "/course-music-ranges.txt").c_str(), "r");
    if (!hints) return;
    char line[128];
    u64 previous_end = 0;
    const auto fits = [](u64 at, u64 n) { return n && at < romfs_size && n <= romfs_size - at; };
    while (course_music.size() < 128 && fgets(line, sizeof line, hints)) {
        unsigned long long at, size, normal, normal_size, final, final_size;
        char trailing;
        if (sscanf(line, "%llx %llx %llx %llx %llx %llx %c",
                   &at, &size, &normal, &normal_size, &final, &final_size, &trailing) != 6 ||
            at < previous_end || !fits(at, size) || !fits(normal, normal_size) ||
            !fits(final, final_size) || normal_size + final_size > (20u << 20)) {
            course_music.clear();
            break;
        }
        previous_end = at + size;
        course_music.push_back({at, size, {normal, final}, {normal_size, final_size}});
    }
    fclose(hints);
    LOG("[course-music] %u course archives indexed\n", (unsigned)course_music.size());
}

// The course loader only queues the pair. It never waits for the worker.
static void warm_course_music(u64 offset) {
    if (!course_music_worker_started || romfs_workers_stopping) return;
    auto it = std::upper_bound(course_music.begin(), course_music.end(), offset,
        [](u64 at, const CourseMusic& course) { return at < course.offset; });
    if (it == course_music.begin()) return;
    --it;
    if (offset - it->offset >= it->size) return;
    {
        std::lock_guard<std::mutex> lock(course_music_mutex);
        if (requested_course_music.stream_offset[0] == it->stream_offset[0]) return;
        requested_course_music = *it;
        course_music_queued_ns = real_ns();
        ++course_music_generation;
    }
    OSSignalEvent(&course_music_signal);
}

static bool read_course_music(void* dst, u64 offset, u32 size) {
    if (!course_music_worker_started) return false;
    std::lock_guard<std::mutex> lock(course_music_mutex);
    for (unsigned i = 0; i < active_course_music.size(); ++i) {
        const auto& stream = active_course_music[i];
        if (offset < stream.offset) continue;
        const u64 inside = offset - stream.offset;
        if (inside >= course_music_ready[i] || size > course_music_ready[i] - inside) continue;
        memcpy(dst, stream.bytes.get() + inside, size);
        return true;
    }
    return false;
}

// One bounded window per active file. Replacing a window invalidates in-flight
// results by generation. The read lock is never held across background I/O.
constexpr size_t read_ahead_chunk = 64 << 10;
constexpr size_t read_ahead_window = 256 << 10;
struct ReadAheadLane {
    u64 file = ~0ULL, start = 0, generation = 0, use = 0;
    size_t size = 0, ready = 0;
    std::array<u8, read_ahead_window> bytes;
};
using ReadAheadLanes = std::array<ReadAheadLane, 6>;
static std::unique_ptr<ReadAheadLanes, RomfsFree> read_ahead_lanes;
static std::mutex read_ahead_mutex;
static OSEvent read_ahead_signal;
static OSThread read_ahead_thread;
static std::atomic<bool> read_ahead_started;
static std::atomic<bool> read_ahead_enabled{true};
static u64 read_ahead_clock;

static int read_ahead_main(int, void*) {
    if (romfs_workers_stopping) return 0;
    const int fd = open((g_game.dir + "/romfs.bin").c_str(), O_RDONLY);
    auto* buffer = static_cast<u8*>(memalign(64, read_ahead_chunk));
    if (fd < 0 || !buffer) {
        if (fd >= 0) close(fd);
        free(buffer);
        LOG("[romfs-ahead] worker unavailable\n");
        return 0;
    }
    size_t next = 0;
    while (!romfs_workers_stopping) {
        if (!read_ahead_enabled.load(std::memory_order_relaxed)) {
            OSWaitEvent(&read_ahead_signal);
            continue;
        }
        ReadAheadLane* pending = nullptr;
        u64 generation = 0, offset = 0;
        size_t at = 0, count = 0;
        {
            std::lock_guard<std::mutex> lock(read_ahead_mutex);
            for (size_t checked = 0; checked < read_ahead_lanes->size(); ++checked) {
                auto& lane = (*read_ahead_lanes)[next++ % read_ahead_lanes->size()];
                if (lane.ready == lane.size) continue;
                pending = &lane;
                generation = lane.generation;
                at = lane.ready;
                offset = lane.start + at;
                count = std::min(read_ahead_chunk, lane.size - at);
                break;
            }
        }
        if (!pending) { OSWaitEvent(&read_ahead_signal); continue; }
        const bool ok = background_romfs_read(fd, buffer, count, offset, &read_ahead_enabled) == (ssize_t)count;
        {
            std::lock_guard<std::mutex> lock(read_ahead_mutex);
            if (pending->generation == generation) {
                if (ok) {
                    memcpy(pending->bytes.data() + at, buffer, count);
                    pending->ready += count;
                } else pending->size = pending->ready;
            }
        }
        OSSleepTicks(OSMillisecondsToTicks(1));
    }
    close(fd);
    free(buffer);
    return 0;
}

static void start_read_ahead() {
    if (romfs_workers_stopping) return;
    FILE* flag = fopen((g_game.dir + "/per-file-read-ahead").c_str(), "rb");
    if (!flag) return;
    fclose(flag);
    void *storage = malloc(sizeof(ReadAheadLanes));
    if (!storage) return;
    read_ahead_lanes.reset(new (storage) ReadAheadLanes);
    alignas(16) static u8 stack[32 << 10];
    OSInitEvent(&read_ahead_signal, FALSE, OS_EVENT_MODE_AUTO);
    read_ahead_started = OSCreateThread(&read_ahead_thread, read_ahead_main, 0, nullptr,
        stack + sizeof stack, sizeof stack, 25, OS_THREAD_ATTRIB_AFFINITY_CPU0);
    if (read_ahead_started) {
        romfs_workers_active = true;
        OSResumeThread(&read_ahead_thread);
        LOG("[romfs-ahead] six 256 KiB per-file windows enabled\n");
    } else read_ahead_lanes.reset();
}

void set_romfs_read_ahead_enabled(bool enabled) {
    read_ahead_enabled.store(enabled, std::memory_order_relaxed);
    if (read_ahead_started.load(std::memory_order_relaxed)) OSSignalEvent(&read_ahead_signal);
}

static bool read_ahead_lookup(void* dst, u64 offset, u32 size) {
    if (!read_ahead_started || !size ||
        !read_ahead_enabled.load(std::memory_order_relaxed)) return false;
    auto file = std::upper_bound(romfs_index.begin(), romfs_index.end(), offset,
        [](u64 at, const RomfsFile& f) { return at < f.off; });
    if (file == romfs_index.begin()) return false;
    --file;
    const u64 inside = offset - file->off;
    if (inside >= file->size || size > file->size - inside) return false;
    const u64 end = offset + size, file_end = file->off + file->size;
    bool hit = false, queue = false;
    {
        std::lock_guard<std::mutex> lock(read_ahead_mutex);
        auto lane = std::find_if(read_ahead_lanes->begin(), read_ahead_lanes->end(),
            [&](const ReadAheadLane& x) { return x.file == file->off; });
        if (lane == read_ahead_lanes->end())
            lane = std::min_element(read_ahead_lanes->begin(), read_ahead_lanes->end(),
                [](const ReadAheadLane& a, const ReadAheadLane& b) { return a.use < b.use; });
        else if (offset >= lane->start && end - lane->start <= lane->ready) {
            memcpy(dst, lane->bytes.data() + (offset - lane->start), size);
            hit = true;
        }
        lane->use = ++read_ahead_clock;
        if (end < file_end && (lane->file != file->off || end < lane->start ||
            end >= lane->start + lane->size)) {
            lane->file = file->off;
            lane->start = end;
            lane->size = std::min<u64>(read_ahead_window, file_end - end);
            lane->ready = 0;
            ++lane->generation;
            queue = true;
        }
    }
    if (queue) OSSignalEvent(&read_ahead_signal);
    return hit;
}

static void preload_romfs_warm_ranges() {
    auto* hints = fopen((g_game.dir + "/romfs-warm-ranges.txt").c_str(), "r");
    if (!hints) return;
    constexpr u64 budget = 24 << 20;
    const u64 started = real_ns();
    u64 used = 0, previous_end = 0;
    char line[80];
    while (romfs_warm_ranges.size() < 128 && fgets(line, sizeof line, hints)) {
        unsigned long long offset, size;
        char trailing;
        if (sscanf(line, "%llx %llx %c", &offset, &size, &trailing) != 2 ||
            !size || offset < previous_end || offset >= romfs_size ||
            size > romfs_size - offset || size > budget - used)
            break;
        previous_end = offset + size;
        RomfsWarmRange range{offset, (size_t)size, RomfsBytes(static_cast<u8*>(malloc(size)))};
        if (!range.bytes) break;
        if (romfs_read_at(range.bytes.get(), size, offset) != (ssize_t)size) continue;
        used += size;
        romfs_warm_ranges.push_back(std::move(range));
    }
    fclose(hints);
    LOG("[romfs-cache] preloaded %u trace-guided ranges, %llu KB in %llu ms\n",
        (unsigned)romfs_warm_ranges.size(), (unsigned long long)(used >> 10),
        (unsigned long long)((real_ns() - started) / 1000000));
}

static std::atomic<bool> romfs_warm_enabled{true};
static std::atomic<u32> romfs_warm_hits{0}, romfs_warm_bypasses{0};

void set_romfs_warm_enabled(bool enabled) {
    romfs_warm_enabled.store(enabled, std::memory_order_relaxed);
    LOG("[romfs-warm] %s; previous interval: %u hits, %u bypassed matches\n",
        enabled ? "enabled" : "bypassed",
        romfs_warm_hits.exchange(0, std::memory_order_relaxed),
        romfs_warm_bypasses.exchange(0, std::memory_order_relaxed));
}

static bool read_romfs_warm_range(void* dst, u64 offset, u32 size) {
    if (romfs_warm_ranges.empty()) return false;
    auto it = std::upper_bound(romfs_warm_ranges.begin(), romfs_warm_ranges.end(), offset,
        [](u64 at, const RomfsWarmRange& range) { return at < range.offset; });
    if (it == romfs_warm_ranges.begin()) return false;
    --it;
    const u64 inside = offset - it->offset;
    if (inside >= it->size || size > it->size - inside) return false;
    if (!romfs_warm_enabled.load(std::memory_order_relaxed)) {
        romfs_warm_bypasses.fetch_add(1, std::memory_order_relaxed);
        return false;
    }
    romfs_warm_hits.fetch_add(1, std::memory_order_relaxed);
    memcpy(dst, it->bytes.get() + inside, size);
    return true;
}

void shutdown_romfs_workers() {
    romfs_workers_stopping = true;
    if (course_music_worker_started) OSSignalEvent(&course_music_signal);
    if (read_ahead_started) OSSignalEvent(&read_ahead_signal);
    // An in-flight storage call may outlast shutdown. Process exit owns that case.
    for (int i = 0; i < 100; ++i) {
        if ((!course_music_worker_started || OSIsThreadTerminated(&course_music_thread)) &&
            (!read_ahead_started || OSIsThreadTerminated(&read_ahead_thread))) break;
        OSSleepTicks(OSMillisecondsToTicks(2));
    }
    if (course_music_worker_started && OSIsThreadTerminated(&course_music_thread)) OSJoinThread(&course_music_thread, nullptr);
    if (read_ahead_started && OSIsThreadTerminated(&read_ahead_thread)) OSJoinThread(&read_ahead_thread, nullptr);
}
#endif

static void preload_track_music_headers() {
    if ((g_game.program_id & ~0xffULL) != 0x0004000000030800ULL) return;
    const u64 started = real_ns();
    for (const auto &f : romfs_index) {
        if (!f.path.starts_with("/Sound/stream/") || !f.path.ends_with(".bcstm")) continue;
        if (track_music_headers.size() == 128) break;
        StreamHeader header{f.off, {}};
        if (f.size >= header.bytes.size() &&
            romfs_read_at(header.bytes.data(), header.bytes.size(), f.off) == (ssize_t)header.bytes.size())
            track_music_headers.push_back(header);
    }
    LOG("[romfs-cache] Mario Kart 7 preloaded %u music stream headers in %llu ms\n",
        (unsigned)track_music_headers.size(), (unsigned long long)((real_ns() - started) / 1000000));
}

static bool read_track_music_header(void *dst, u64 offset, u32 size) {
    if (size > kTrackMusicPrefixBytes || track_music_headers.empty()) return false;
    auto it = std::upper_bound(track_music_headers.begin(), track_music_headers.end(), offset,
        [](u64 at, const StreamHeader &header) { return at < header.offset; });
    if (it == track_music_headers.begin()) return false;
    --it;
    const u64 inside = offset - it->offset;
    if (inside > it->bytes.size() - size) return false;
    if (!romfs_warm_enabled.load(std::memory_order_relaxed)) {
        romfs_warm_bypasses.fetch_add(1, std::memory_order_relaxed);
        return false;
    }
    romfs_warm_hits.fetch_add(1, std::memory_order_relaxed);
    memcpy(dst, it->bytes.data() + inside, size);
    return true;
}
#endif

// a RomFS file by path ("/LayoutData/x.szs"), empty if missing (host side: HUD icons)
static std::mutex romfs_mtx;
static bool open_romfs() {
    std::lock_guard<std::mutex> lk(romfs_mtx);
    if (romfs_fd >= 0) return true;
    const int fd = open((g_game.dir + "/romfs.bin").c_str(), O_RDONLY);
    if (fd < 0) return false;
    struct stat st;
    fstat(fd, &st);
    romfs_size = (u64)st.st_size;
    romfs_fd = fd;
#ifdef __WIIU__
    {
        FsIo io(0x0809);
        wiiu::direct_read_open((g_game.dir + "/romfs.bin").c_str(), fd, romfs_size);
    }
#endif
    build_romfs_index();
#ifdef __WIIU__
    preload_track_music_headers();
#ifdef ROMFS_WIIU_WORKERS
    load_course_music_index();
    preload_romfs_warm_ranges();
    start_course_music_worker();
    start_read_ahead();
#endif
#endif
    return true;
}

std::vector<u8> romfs_file(const std::string &path) {
    if (!open_romfs()) return {};
    std::lock_guard<std::mutex> lk(romfs_mtx);
    for (const auto &f : romfs_index)
        if (f.path == path) {
            std::vector<u8> d(f.size);
            if (romfs_read_at(d.data(), f.size, f.off) != (ssize_t)f.size) return {};
            return d;
        }
    return {};
}

static void log_romfs_read(u64 off) {
    if (!g_verbose) return;
    auto it = std::upper_bound(romfs_index.begin(), romfs_index.end(), off,
                               [](u64 v, const RomfsFile &f) { return v < f.off; });
    if (it == romfs_index.begin()) return;
    --it;
    static RomfsFile *last;
    if (off < it->off + it->size && &*it != last) {
        LOG("[fs] romfs: %s%s\n", it->path.c_str(), off == it->off ? "" : " (inside)");
        last = &*it;
    }
}

// A RomFS read takes as long as on a 3DS (the game card's latency and speed, as measured for Citra on an old 3DS
// and a 2DS: 94 ns per byte + 0.58 ms, at least 0.66 ms): the reading thread sleeps that long after the reply.
// Games load in the background and expect the rest of the frame to go on meanwhile; an instant read can finish a
// load before the code that started it has set up for its end (Animal Crossing: New Leaf's map process cleared
// its own "ready" flag after a synchronous load, leaving the village's bottom screen blank and untouchable).
// What the read itself took here (spent_ns) counts towards it: a console's storage is no faster than a game card.
// RECOMP_FS_DELAY=0 turns it off.
static u64 romfs_read_delay(IPC &ipc, u32 len, u64 spent_ns, bool cached = false) {
    static const bool on = !getenv("RECOMP_FS_DELAY") || atoi(getenv("RECOMP_FS_DELAY")) != 0;
    // An opt-in host read-ahead hit already has its bytes in RAM. Preserve the
    // asynchronous minimum, without charging another cartridge transfer for
    // data whose physical read was charged to the earlier miss.
    const u64 on_a_3ds = cached ? 663124 : std::max<u64>((u64)len * 94 + 582778, 663124);
    const u64 wait = on && spent_ns < on_a_3ds ? on_a_3ds - spent_ns : 0;
    if (wait) sleep_current(wait, *ipc.lk);
    return wait;
}

#ifdef __WIIU__
// All updates run with the kernel lock held, after run_blocked has rejoined
// the guest. IO includes waiting for the RomFS read lock; resume is the time
// outside that native operation. Neither is labelled as pure SD-device time.
static void report_read_timing(u32 bytes, u64 io_ns, u64 spent_ns, u64 wait_ns) {
    if (!wiiu::av_timing_enabled()) return;
    static u64 start, total_bytes, count, max_io, max_resume, max_wait, total_io, fast_reads;
    const u64 now = real_ns();
    if (!start) start = now;
    count++;
    total_bytes += bytes;
    total_io += io_ns;
    fast_reads += io_ns < 1000000;
    max_io = std::max(max_io, io_ns);
    max_resume = std::max(max_resume, spent_ns > io_ns ? spent_ns - io_ns : 0);
    max_wait = std::max(max_wait, wait_ns);
    if (now - start < 2000000000ULL) return;
    LOG("[fs-time] %llu reads, %llu KB in %llu ms; max native IO %llu us, resume %llu us, emulated wait %llu us; mean IO %llu us, fast reads %llu\n",
        (unsigned long long)count, (unsigned long long)(total_bytes >> 10), (unsigned long long)((now - start) / 1000000),
        (unsigned long long)(max_io / 1000), (unsigned long long)(max_resume / 1000), (unsigned long long)(max_wait / 1000),
        (unsigned long long)(total_io / count / 1000), (unsigned long long)fast_reads);
    start = now;
    total_bytes = count = max_io = max_resume = max_wait = total_io = fast_reads = 0;
}
#endif

static std::string guest_sd_root() {
#if defined(__WIIU__) && defined(RECOMP_MODULES)
    return "fs:/vol/external01/3DS2U/SD3DSCARD";
#else
    return g_save_base + "/sdmc";
#endif
}

static std::string system_save_root(u32 high, u32 low) {
    char suffix[32];
    snprintf(suffix, sizeof suffix, "/system/%08x%08x", low, high);
    return g_save_base + suffix;
}

static std::string archive_dir(u32 id, const LowPath &p) {
    std::string root = save_root();
    switch (id) {
    case 4: return root + "/savedata";
    case 6:
    case 7: {
        char b[64];
        snprintf(b, sizeof b, "/extdata/%08x%08x", p.word(2), p.word(1));
        return (id == 7 ? g_save_base + "/shared" : root) + b;
    }
    case 8:
        return system_save_root(p.word(0), p.word(1));
    case 9:  // SDMC
    case 10: // SDMCWriteOnly
        return guest_sd_root();
    }
    return "";
}

// ---- file and directory sessions
struct FileSession : Service {
    int fd = -1;
    int open_flags = O_RDONLY;
    bool romfs = false, written = false;
    bool extdata = false;
    bool gamedata = false;  // read-only game data in a file of its own (an update's RomFS, DLC, system archives, ExeFS files): the RomFS's lock, never behind a save write-out
    u64 base = 0, size = 0;
    std::string path;
#ifdef __WIIU__
    std::shared_ptr<wiiu::SaveFile> held;  // a save file of the game's, in memory: no storage behind its reads and writes
    bool direct_save = false;  // this session reserved an uncached save path
#endif
    FileSession() : Service("fs file") {}
#ifdef RECOMP_RESUMABLE
    bool persistent_supported() const override { return true; }
    bool capture(checkpoint::Image &im) override {
        if (im.archive) return persist(im);
        im.take(open_flags); im.take(fd); im.take(romfs); im.take(written); im.take(extdata); im.take(gamedata);
        im.take(base); im.take(size); im.take(path);
#ifdef __WIIU__
        im.take(held);
#endif
        return true;
    }
    bool persist(checkpoint::Image &im) {
        auto &a = *im.archive;
        bool saved_romfs = romfs, saved_written = written, saved_extdata = extdata, saved_gamedata = gamedata;
        u64 saved_base = base, saved_size = size, length = 0, fingerprint = 0;
        int flags = open_flags;
        std::string saved_path = path;
        a.fields(saved_romfs, saved_written, saved_extdata, saved_gamedata, saved_base, saved_size, flags, saved_path);
        if (!a.ok) return false;
        if (!a.reading && !saved_romfs) {
            if (saved_path.empty()) { a.fail("open file has no reopenable path"); return false; }
            if (!file_fingerprint(length, fingerprint)) { a.fail("could not fingerprint open file"); return false; }
        }
        a.fields(length, fingerprint);
        if (a.reading && a.ok) {
            // This instance was freshly constructed by PersistentGraph; no live
            // service is mutated until the staged image is committed.
            romfs = saved_romfs; extdata = saved_extdata; gamedata = saved_gamedata;
            base = saved_base; size = saved_size; path = saved_path; open_flags = flags & O_RDWR;
            if (!romfs) {
                const auto normalized = fsys::path(path).lexically_normal().generic_string();
                auto inside = [&](const std::string &root) { return !root.empty() && normalized.rfind(root + "/", 0) == 0; };
                const bool theme_read = gamedata && open_flags == O_RDONLY && inside(home_theme_catalog());
                if (path.find('\0') != std::string::npos || normalized != path ||
                    (!inside(g_game.dir) && !inside(g_save_base) && !inside(guest_sd_root()) && !theme_read)) {
                    a.fail("saved file path is outside title storage"); return false;
                }
                fd = open(path.c_str(), open_flags); // never create/truncate a permanent save
                if (fd < 0) { a.fail("saved file cannot be reopened"); return false; }
#ifdef __WIIU__
                if (!path.compare(0,g_save_base.size(),g_save_base)) {
                    held = wiiu::save_file_open(path,fd);
                    if (held) { close(fd); fd=-1; }
                }
#endif
                u64 actual_length=0, actual_fingerprint=0;
                if (!file_fingerprint(actual_length,actual_fingerprint) || actual_length!=length || actual_fingerprint!=fingerprint) {
                    a.fail("permanent file changed since this state was saved"); return false;
                }
            }
        }
        // Retain the normal session callbacks too, so subsequent loads of this
        // newly reconstructed state can use the in-memory path.
        auto *stream = im.archive; im.archive = nullptr;
        const bool result = capture(im); im.archive = stream;
        if (a.reading) im.restore.push_back([this, saved_written] { written = saved_written; });
        return result && a.ok;
    }
    bool file_fingerprint(u64 &length, u64 &fingerprint) {
        length = file_size();
        // Immutable game files can be large; their executable/build identity
        // is checked globally, with a per-file size check here.
        if (gamedata) { fingerprint = 0; return true; }
        if (length > (16u << 20)) return false;
        fingerprint = 14695981039346656037ull;
        u8 buffer[4096];
        for (u64 at=0; at<length;) {
            const u32 count = std::min<u64>(sizeof buffer,length-at);
            long got;
#ifdef __WIIU__
            if (held) got = wiiu::save_file_read(*held,buffer,count,at);
            else
#endif
            got = pread(fd,buffer,count,at);
            if (got != (long)count) return false;
            for (u32 i=0;i<count;++i) fingerprint = (fingerprint ^ buffer[i]) * 1099511628211ull;
            at += count;
        }
        return true;
    }
#endif
    ~FileSession() override {
#ifdef __WIIU__
        if (held) {
            wiiu::save_file_close(*held);
            if (written) SAVE_DIRTY();
            return;
        }
#endif
        if (fd >= 0 && !romfs) {
            FsIo io(gamedata ? 0x0802 : 0x0808);
            close(fd);
            if (written) SAVE_DIRTY();  // a file's last changes may only go out as it closes
        }
#ifdef __WIIU__
        if (direct_save) wiiu::save_file_close_direct(path);
#endif
    }
    u64 file_size() {
        if (romfs) return size;
#ifdef __WIIU__
        if (held) return wiiu::save_file_size(*held);
#endif
        FsIo io(gamedata ? 0x0802 : 0x0804);
        struct stat st;
        fstat(fd, &st);
        return (u64)st.st_size;
    }
    void handle(IPC &ipc) override {
        switch (ipc.cmd()) {
        case 0x0802: {  // Read(offset u64, size, mapped buffer)
            u64 off = (u64)ipc[1] | ((u64)ipc[2] << 32);
            u32 len = ipc[3];
            u32 dst = ipc[5];
            s64 n;
            // Storage can take a long time to answer: the game's other threads run meanwhile, as they do on a 3DS (run_blocked)
            const auto began = std::chrono::steady_clock::now();
            u64 io_ns = 0, romfs_lock_ns = 0;
#ifdef __WIIU__
            const OSTime trace_began = romfs && wiiu::av_timing_enabled() ? OSGetSystemTime() : 0;
#endif
            bool cached = false;
            run_blocked(*ipc.lk, [&] {
            const GuestWriteScope writing(dst, len);
            auto io_began = std::chrono::steady_clock::now();
            if (romfs) {
#ifdef ROMFS_WIIU_WORKERS
                ForegroundRomfsRead foreground;
#endif
                FsIo io(0x0802);
                const auto acquired = std::chrono::steady_clock::now();
                romfs_lock_ns = (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(acquired - io_began).count();
                io_began = acquired;
                log_romfs_read(base + off);
#ifdef ROMFS_WIIU_WORKERS
                if (off < size && len) warm_course_music(base + off);
#endif
                if (off >= size) n = 0;
#ifdef __WIIU__
                else if (
#ifdef ROMFS_WIIU_WORKERS
                         read_course_music(gptr(dst), base + off, (u32)std::min<u64>(len, size - off)) ||
                         read_romfs_warm_range(gptr(dst), base + off, (u32)std::min<u64>(len, size - off)) ||
                         read_ahead_lookup(gptr(dst), base + off, (u32)std::min<u64>(len, size - off)) ||
#endif
                         read_track_music_header(gptr(dst), base + off, (u32)std::min<u64>(len, size - off))) {
                    n = (s64)std::min<u64>(len, size - off);
                    cached = true;
                }
                else if (wiiu::direct_read(gptr(dst), (u32)std::min<u64>(len, size - off), base + off, &cached)) n = (s64)std::min<u64>(len, size - off);
#endif
                else n = pread(romfs_fd, gptr(dst), (size_t)std::min<u64>(len, size - off), (off_t)(base + off));
                for (auto &x : romfs_extra)
                    if (base + off >= x.off && base + off < x.off + x.size)
                        n = pread(x.fd, gptr(dst), (size_t)std::min<u64>(len, x.off + x.size - base - off),
                                  (off_t)(base + off - x.off));
                for (auto &p : romfs_patches)
                    for (u32 i = 0; i < 16; i++)
                        if (p.at + i >= base + off && p.at + i < base + off + (u64)std::max<s64>(n, 0))
                            w8(dst + (u32)(p.at + i - base - off), p.bytes[i]);
            } else {
#ifdef __WIIU__
                if (held) n = wiiu::save_file_read(*held, gptr(dst), len, off);
                else
#endif
                {
                    FsIo io(gamedata ? 0x0802 : 0x1802);
                    n = pread(fd, gptr(dst), len, (off_t)off);
                }
            }
            io_ns = (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - io_began).count();
            });
#ifdef __WIIU__
            const OSTime trace_returned = trace_began ? OSGetSystemTime() : 0;
#endif
            const u64 spent_ns = (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - began).count();
            if (n < 0) n = 0;
            if (n) gsp_cpu_wrote(dst, (u32)n);
            if (g_verbose >= 2) LOG("[fs] read %s off %llx len %x -> %lld\n", romfs ? "romfs" : path.c_str(), (unsigned long long)off, len, (long long)n);
            ipc.ok(2, 2);
            ipc.set(2, (u32)n);
            ipc.set(3, (len << 4) | 0xC);
            ipc.set(4, dst);
            if (romfs) {
                const u64 wait_ns = romfs_read_delay(ipc, len, spent_ns, cached);
#ifdef __WIIU__
                report_read_timing(len, io_ns, spent_ns, wait_ns);
                if (trace_began && spent_ns >= 16000000)
                    LOG("[frame-trace] romfs start=%llu end=%llu offset=%llx length=%u io-us=%llu lock-us=%llu delay-us=%llu\n",
                        (unsigned long long)OSTicksToMicroseconds(trace_began),
                        (unsigned long long)OSTicksToMicroseconds(trace_returned),
                        (unsigned long long)(base + off), len,
                        (unsigned long long)(io_ns / 1000), (unsigned long long)(romfs_lock_ns / 1000),
                        (unsigned long long)(wait_ns / 1000));
                if (io_ns + romfs_lock_ns >= 16000000 && wiiu::av_timing_enabled())
                    LOG("[fs-slow] RomFS offset %llx length %u returned %lld native %llu us cached %u lock %llu us\n",
                        (unsigned long long)(base + off), len, (long long)n,
                        (unsigned long long)(io_ns / 1000), (unsigned)cached,
                        (unsigned long long)(romfs_lock_ns / 1000));
#endif
            }
            if (extdata) {
                // Azahar's extdata timing keeps these reads asynchronous to
                // the game. Mario Maker advances its startup after the read.
                const u64 delay = std::max<u64>((u64)len * 183 + 524879, 631826);
                if (spent_ns < delay) sleep_current(delay - spent_ns, *ipc.lk);
            }
            break;
        }
        case 0x0803: {  // Write(offset u64, size, flush, mapped buffer)
            u64 off = (u64)ipc[1] | ((u64)ipc[2] << 32);
            u32 len = ipc[3];
            u32 src = ipc[6];
            const u64 file_limit = std::numeric_limits<off_t>::max();
            if (off > file_limit || len > file_limit - off) { ipc.result(ERR_IO); break; }
            s64 n;
            run_blocked(*ipc.lk, [&] {
            FS_NOTE("save: writing %x bytes to %s", len, path.c_str());
            save_lock();
#ifdef __WIIU__
            if (held) n = wiiu::save_file_write(*held, gptr(src), len, off);
            else
#endif
            {
                FsIo io(0x0803);
                n = 0;
                if (!romfs && len)
                    n = SAVE_CAPACITY(path, off + len) ? save_write(fd, gptr(src), len, off) : -1;
            }
            save_unlock();
            FS_NOTE("save: written, %d", (int)n);
            });
            if (n < 0) { ipc.result(ERR_IO); break; }
            if (g_verbose) LOG("[fs] write %s off %llx len %x\n", path.c_str(), (unsigned long long)off, len);
            if (!romfs && n > 0) {
                written = true;
                save_changed(path);
            }
            ipc.ok(2, 2);
            ipc.set(2, (u32)n);
            ipc.set(3, (len << 4) | 0xA);
            ipc.set(4, src);
            break;
        }
        case 0x0804: {  // GetSize
            u64 size;
            run_blocked(*ipc.lk, [&] { size = file_size(); });
            ipc.ok(3);
            ipc.set64(2, size);
            break;
        }
        case 0x0805: {  // SetSize
            bool resized = true;
            if (!romfs) {
                const u64 size = (u64)ipc[1] | ((u64)ipc[2] << 32);
                if (size > static_cast<u64>(std::numeric_limits<off_t>::max())) { ipc.result(ERR_IO); break; }
                run_blocked(*ipc.lk, [&] {
                save_lock();
#ifdef __WIIU__
                if (held) wiiu::save_file_resize(*held, size);
                else
#endif
                {
                    FsIo io(0x0805);
                    resized = SAVE_CAPACITY(path, size);
                    if (resized) {
                        save_resize(fd, size);
                        struct stat result{};
                        resized = fstat(fd, &result) == 0 && static_cast<u64>(result.st_size) == size;
                    }
                }
                save_unlock();
                });
                if (!resized) { ipc.result(ERR_IO); break; }
                written = true;
                save_changed(path);
            }
            ipc.ok();
            break;
        }
        case 0x0808:  // Close
        case 0x0809:  // Flush
        case 0x080A:  // SetPriority
            ipc.ok();
            break;
        case 0x080B:
            ipc.ok(2);
            ipc.set(2, 0);
            break;
        case 0x080C:  // OpenLinkFile
            ipc.ok(1, 2);
            ipc.handles(2, {get_object_for(shared_from_this())}, true);
            break;
        default:
            unimplemented(ipc);
        }
    }
    static ObjPtr get_object_for(std::shared_ptr<Service> s) {
        auto ses = std::make_shared<Session>();
        ses->service = s;
        return ses;
    }
};

struct DirSession : Service {
    SERVICE_CHECKPOINT(DirSession, entries, pos)
    std::vector<fsys::directory_entry> entries;
    size_t pos = 0;
    DirSession() : Service("fs dir") {}
    void handle(IPC &ipc) override {
        FsIo io(0x2800);
        switch (ipc.cmd()) {
        case 0x0801: {  // Read(count, mapped buffer)
            u32 count = ipc[1];
            u32 dst = ipc[3];
            u32 n = 0;
            while (n < count && pos < entries.size()) {
                auto &e = entries[pos++];
                u32 a = dst + n * 0x228;
                guest_memset(a, 0, 0x228);
                std::string name = e.path().filename().string();
                for (size_t i = 0; i < name.size() && i < 0x105; i++) w16(a + 2 * (u32)i, (u8)name[i]);
                std::string stem = e.path().stem().string(), ext = e.path().extension().string();
                for (size_t i = 0; i < 8 && i < stem.size(); i++) w8(a + 0x20C + (u32)i, (u8)toupper(stem[i]));
                for (size_t i = 1; i < 4 && i < ext.size(); i++) w8(a + 0x216 + (u32)i - 1, (u8)toupper(ext[i]));
                bool dir = e.is_directory();
                w8(a + 0x21C, dir);
                w8(a + 0x21E, !dir);
                w64(a + 0x220, dir ? 0 : (u64)e.file_size());
                n++;
            }
            VLOG("[fs] directory read %u into %08x (buffer %x bytes): %u%s%s\n", count, dst, ipc[2] >> 4, n, n ? ", first " : "", n ? entries[pos - n].path().filename().string().c_str() : "");
            ipc.ok(2, 2);
            ipc.set(2, n);
            ipc.set(3, ((count * 0x228) << 4) | 0xC);
            ipc.set(4, dst);
            break;
        }
        case 0x0802:
            ipc.ok();
            break;
        default:
            unimplemented(ipc);
        }
    }
};

// Shared extdata F000000B always exists on a console (made at system setup): it holds gamecoin.dat, the
// Play Coin counter, which some games read (or fail) without creating it.
// What an archive was formatted with: its size in bytes, how many directories and files it's for, and whether it keeps duplicate data. A game
// asks for these back (GetFormatInfo) and formats again when they aren't what it formats with: The Legend of Zelda: A Link Between Worlds
// wiped its save at every start while the answer was the same four numbers for every game (2026-11-11). Kept in a file beside the archive's
// folder, in the byte order of the machine that formatted it, and read in either: a save made by the PC build read as no save on the Wii U
// (Pokemon Ultra Sun went to its language choice, 2026-11-13).
struct FormatInfo {
    u32 bytes = 0x20000, dirs = 0x10, files = 0x10, duplicate = 0;  // what's answered for an archive formatted before this was kept
};
static bool keep_format_info(const std::string &dir, const FormatInfo &info) {
    FILE *f = fopen((dir + ".format").c_str(), "wb");
    if (!f) return false;
    const bool written = fwrite(&info, sizeof info, 1, f) == 1;
    const int closed = fclose(f);
    return written && !closed;
}
static FormatInfo format_info(const std::string &dir) {
    FormatInfo info, kept;
    if (FILE *f = fopen((dir + ".format").c_str(), "rb")) {
        if (fread(&kept, sizeof kept, 1, f) == 1) info = kept;
        fclose(f);
    }
    // the other byte order's: a count of directories or files, or the flag, reads as millions. shortcut: with all three zero nothing tells
    if ((info.dirs | info.files | info.duplicate) > 0xFFFF)
        info = {__builtin_bswap32(info.bytes), __builtin_bswap32(info.dirs), __builtin_bswap32(info.files), __builtin_bswap32(info.duplicate)};
    return info;
}

// This title's secure values share its user save root, beside the guest-visible archive.
static const char secure_values_dir[] = "/savedata.secure";

static bool secure_path_exists(const std::string &path, fsys::file_type type, std::error_code &ec) {
    const auto status = fsys::symlink_status(path, ec);
    if (ec == std::errc::no_such_file_or_directory) {
        ec.clear();
        return false;
    }
    if (ec || status.type() == fsys::file_type::not_found) return false;
    if (status.type() == type) return true;
    ec = std::make_error_code(std::errc::invalid_argument);
    return false;
}

static bool secure_directory(const std::string &root, std::error_code &ec) {
    return secure_path_exists(root, fsys::file_type::directory, ec) &&
           secure_path_exists(root + secure_values_dir, fsys::file_type::directory, ec);
}

static std::string secure_value_path(const std::string &root, u32 slot) {
    char name[10];
    snprintf(name, sizeof name, "/%08x", slot);
    return root + secure_values_dir + name;
}

static u32 read_secure_value(const std::string &root, u32 slot, bool &exists, u64 &value) {
    std::error_code ec;
    if (!secure_directory(root, ec)) return ec ? ERR_IO : 0;
    auto path = secure_value_path(root, slot);
    if (!secure_path_exists(path, fsys::file_type::regular, ec) && !ec) {
        path += ".old";
        if (!secure_path_exists(path, fsys::file_type::regular, ec)) return ec ? ERR_IO : 0;
    }
    if (ec) return ERR_IO;
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) return ERR_IO;
    u32 words[2];
    const bool read = fread(words, sizeof words, 1, f) == 1 && fgetc(f) == EOF && !ferror(f);
    const int closed = fclose(f);
    if (!read || closed) return ERR_IO;
    exists = true;
    value = (u64)le32(words[0]) | ((u64)le32(words[1]) << 32);
    return 0;
}

static u32 write_secure_value(const std::string &root, u32 slot, u64 value) {
    std::error_code ec;
    if (!secure_directory(root, ec)) {
        if (ec) return ERR_IO;
        fsys::create_directories(root + secure_values_dir, ec);
        if (ec || !secure_directory(root, ec)) return ERR_IO;
    }
    const auto path = secure_value_path(root, slot);
    const bool had_value = secure_path_exists(path, fsys::file_type::regular, ec);
    if (ec) return ERR_IO;
    auto fresh = path + ".XXXXXX";
    const int fd = mkstemp(fresh.data());
    if (fd < 0) return ERR_IO;
    const u32 words[] = {le32((u32)value), le32((u32)(value >> 32))};
#ifdef _WIN32
    bool written = _setmode(fd, O_BINARY) != -1 && write(fd, words, sizeof words) == sizeof words && !_commit(fd);
#else
    bool written = write(fd, words, sizeof words) == sizeof words && !fsync(fd);
#endif
    if (close(fd)) written = false;
    if (written) {
        fsys::rename(fresh, path, ec);
        // Wii U storage can reject replacing an existing file. Keep the old value readable if the second rename fails.
        if (had_value && ec == std::errc::file_exists) {
            const auto old = path + ".old";
            if (secure_path_exists(old, fsys::file_type::regular, ec)) fsys::remove(old, ec);
            if (!ec) fsys::rename(path, old, ec);
            if (!ec) fsys::rename(fresh, path, ec);
        }
        if (!ec) return 0;
    }
    fsys::remove(fresh, ec);
    return ERR_IO;
}

static bool create_gamecoin(const std::string &dir) {
    std::error_code ec;
    fsys::create_directories(dir, ec);
    if (ec) return false;
    struct { u32 magic; u16 coins, coins_today; u32 steps, last_steps; u16 year; u8 month, day; } gc{le32(0x4F00), le16(10), 0, 0, 0, le16(2014), 1, 1};
    const std::string path = dir + "/gamecoin.dat", fresh = path + ".3diiu-new";
    if (fsys::exists(path, ec)) return fsys::is_regular_file(path, ec) && !ec;
    if (ec) return false;
    FILE *f = fopen(fresh.c_str(), "wb");
    if (!f) return false;
    bool ok = fwrite(&gc, sizeof gc, 1, f) == 1;
    if (fflush(f)) ok = false;
    if (fclose(f)) ok = false;
    if (ok && !fsys::exists(path, ec) && !ec && !rename(fresh.c_str(), path.c_str())) {
        LOG("[fs] created shared extdata F000000B with gamecoin.dat (10 Play Coins)\n");
        return true;
    }
    fsys::remove(fresh, ec);
    return fsys::is_regular_file(path, ec) && !ec;
}

// Mii Maker's database (CFL_DB.dat, in the same extdata), with the console's own Miis put in, once a boot: games list them as Mii Maker's
// (Tomodachi Life's import, Mario Kart 7's drivers). Laid out as the games' own Mii library writes it when it's missing, which this
// matches byte for byte: "CFOG", 100 Mii slots of 0x5C at 0x8, "CFHE" with 3000 empty hidden-Mii entries, a CRC-16 of all of it at 0xC81E
// (big-endian), then "CFRA" with its own CRC at 0xE4BE. A Mii already there with the same id and console stays where it is, a new one
// takes the first free place, and each is written naming the place it lies at (page and slot, in its third byte). A 3DS keeps a Mii at
// the place it names, and games find it again by that: Super Mario 3D Land shows no face on a save file whose Mii names a place where the
// database holds another Mii. Existing entries stay in their slots. The player's own is imported first when there is room.
static std::vector<int> mii_places;  // where each of console_miis() lies, or -1: every place was taken
static bool read_mii_db(FILE *f, std::vector<u8> &db) {
    const bool ok = fseek(f, 0, SEEK_END) == 0 && ftell(f) == (long)db.size() && fseek(f, 0, SEEK_SET) == 0 &&
                    fread(db.data(), 1, db.size(), f) == db.size() && !ferror(f);
    const int closed = fclose(f);
    return ok && !closed;
}

static bool write_mii_db(const std::string &path, const std::vector<u8> &db, bool had) {
    const std::string fresh = path + ".3diiu-new", old = path + ".3diiu-old";
    std::error_code ec;
    fsys::remove(fresh, ec);
    if (ec) return false;
    FILE *f = fopen(fresh.c_str(), "wb");
    if (!f) return false;
    bool ok = fwrite(db.data(), 1, db.size(), f) == db.size();
    if (fflush(f)) ok = false;
    if (fclose(f)) ok = false;
    if (ok) {
        std::vector<u8> check(db.size());
        f = fopen(fresh.c_str(), "rb");
        ok = f && read_mii_db(f, check) && check == db;
    }
    if (!ok) {
        fsys::remove(fresh, ec);
        return false;
    }
    if (had) {
        fsys::remove(old, ec);
        if (ec || rename(path.c_str(), old.c_str())) {
            fsys::remove(fresh, ec);
            return false;
        }
    } else if (fsys::exists(path, ec) || ec) {
        fsys::remove(fresh, ec);
        return false;  // a database appeared after the missing-file read
    }
    if (rename(fresh.c_str(), path.c_str())) {
        if (!had || !rename(old.c_str(), path.c_str())) fsys::remove(fresh, ec);
        return false;  // a failed rollback keeps the prior database in .3diiu-old
    }
    if (had) fsys::remove(old, ec);
    return true;
}

static void sync_mii_db(const std::string &dir) {
    static bool done;
    if (done) return;
    static std::chrono::steady_clock::time_point retry_after;
    const auto now = std::chrono::steady_clock::now();
    if (now < retry_after) return;
    struct Cooldown {
        std::chrono::steady_clock::time_point &after;
        ~Cooldown() { after = std::chrono::steady_clock::now() + std::chrono::seconds(1); }
    } cooldown{retry_after};  // include slow failed I/O before the next lookup can retry
    std::error_code ec;
    if (!create_gamecoin(dir)) return;
    int mine;
    const auto &miis = console_miis(&mine);
    std::vector<int> places(miis.size(), -1);
    if (miis.empty()) { mii_places.clear(); done = true; return; }
    const size_t players = mine < 0 ? 0 : (size_t)mine;  // as player_mii() has it
    const std::string path = dir + "/CFL_DB.dat";
    const std::string old = path + ".3diiu-old";
    const bool had_old = fsys::exists(old, ec);
    if (ec) return;
    const bool exists = fsys::exists(path, ec);
    if (ec) return;
    if (had_old && !exists && rename(old.c_str(), path.c_str())) return;
    std::vector<u8> db(0x4BD20, 0);
    bool had = false;
    if (FILE *f = fopen(path.c_str(), "rb")) {
        had = read_mii_db(f, db) && !memcmp(db.data(), "CFOG", 4);
        if (!had) { LOG("[fs] Mii Maker's existing database could not be read; kept unchanged\n"); return; }
    } else if (errno != ENOENT || exists || had_old) {
        LOG("[fs] Mii Maker's database could not be opened; kept unchanged\n");
        return;
    }
    auto put_crc = [&](u32 from, u32 at) {
        const u16 c = mii_crc16(&db[from], at - from);
        db[at] = (u8)(c >> 8);
        db[at + 1] = (u8)c;
    };
    if (!had) {
        std::fill(db.begin(), db.end(), 0);
        memcpy(&db[0], "CFOG\0\x01\0\0", 8);
        memcpy(&db[0x23F8], "CFHE\xff\xff\xff\xff", 8);
        for (u32 i = 0; i < 3000; i++) memcpy(&db[0x2400 + i * 0xE + 10], "\xff\x7f\xff\x7f", 4);
        memcpy(&db[0xC820], "CFRA", 4);
        put_crc(0xC820, 0xE4BE);
    }
    const std::vector<u8> before(db.begin(), db.begin() + 0xC820);
    constexpr int official_slots = 100;
    constexpr int reserved_for_game = 10;  // Leave one page for Miis the game creates or copies to Mii Maker.
    int free_slots = 0;
    for (int i = 0; i < official_slots; i++) {
        if (mii_id_empty(&db[8 + i * 0x5C + 0x0C])) free_slots++;
    }
    u32 placed = 0;
    for (size_t k = 0; k < miis.size(); k++) {
        const size_t n = k == 0 ? players : k <= players ? k - 1 : k;  // the player's, then the rest in their order
        int slot = -1, empty = -1;
        for (int i = 0; i < official_slots && slot < 0; i++) {
            const u8 *s = &db[8 + i * 0x5C];
            if (!memcmp(s + 0x0C, &miis[n][0x0C], 10)) slot = i;  // the same Mii: its id and the console that made it
            else if (empty < 0 && mii_id_empty(s + 0x0C)) empty = i;
        }
        if (slot < 0) {
            if (empty < 0 || free_slots <= reserved_for_game) continue;
            slot = empty;
            free_slots--;
        }
        u8 *s = &db[8 + slot * 0x5C];
        memcpy(s, miis[n].data(), 0x5C);
        s[0x02] = (u8)(slot / 10 | slot % 10 << 4);
        places[n] = slot;
        placed++;
    }
    put_crc(0, 0xC81E);
    if (!(had && std::equal(before.begin(), before.end(), db.begin()))) {
        fsys::create_directories(dir, ec);
        if (ec || !write_mii_db(path, db, had)) {
            LOG("[fs] Mii Maker's database update failed; prior database kept\n");
            return;
        }
    }
    mii_places = std::move(places);
    done = true;
    LOG("[fs] Mii Maker's database: %u Mii%s from this console\n", placed, placed == 1 ? "" : "s");
}

// A Mii handed out elsewhere (the player's: misc.cpp) has to name the same place as its copy in the database, so the database is
// brought up to date here if the game hasn't opened it yet: in the folder a console has from the start, as open_archive makes it.
int mii_maker_place(u32 n) {
    const std::string dir = g_save_base + "/shared/extdata/00000000f000000b";
    sync_mii_db(dir);
    return n < mii_places.size() ? mii_places[n] : -1;
}

// ---- fs:USER
struct FsUser : Service {
    SERVICE_CHECKPOINT(FsUser)
    using Service::Service;

    u32 open_archive(u32 id, const LowPath &p, u64 *out) {
        Archive a{id, "", false};
        if (id == 3) {
            a.romfs = true;
        } else if (id == 0x2345678A) {
            u64 tid = (u64)p.word(0) | ((u64)p.word(1) << 32);
            a.dlc = (tid >> 32) == 0x0004008C;
            if (a.dlc) {
                std::string root = tid == usa_home_theme_dlc ? home_theme_catalog() : std::string{};
                if (root.empty()) root = g_game.dir;
                if (fsys::exists(root + "/dlc_contents.bin")) a.host = root + "/dlc_";
            } else {
                a.host = system_archive_path(tid);
            }
            if (tid == manual_archive_title && !manual_archive_path.empty()) a.host = manual_archive_path;
            if (a.host.empty() && !a.dlc) a.host = converter_title_icon(tid);
            if (a.host.empty()) {
                if (!a.dlc && g_missing_system_archive != tid) {  // a game without DLC asking for it is normal
                    LOG("[fs] system archive %016llx isn't in this build\n", (unsigned long long)tid);
                    g_missing_system_archive = tid;
                }
                return ERR_NOT_FOUND;
            }
        } else {
            a.host = archive_dir(id, p);
            if (a.host.empty()) {
                LOG("[fs] OpenArchive: unsupported archive %x path %s\n", id, p.str().c_str());
                return ERR_NOT_FOUND;
            }
            std::error_code ec;
            if (id == 9 || id == 10) fsys::create_directories(a.host, ec);
            if (ec) return ERR_IO;
            bool exists = fsys::exists(a.host, ec);
            if (ec) return ERR_IO;
            if (id == 7 && p.word(1) == 0xF000000B) {
                if (!create_gamecoin(a.host)) return ERR_IO;
                exists = true;
                sync_mii_db(a.host);
            }
            if (!exists) {
                VLOG("[fs] archive %x (%s) not formatted\n", id, a.host.c_str());
                return id == 4 ? ERR_NOT_FORMATTED : ERR_NOT_FOUND;
            }
            if (!fsys::is_directory(a.host, ec) || ec) return ERR_IO;
        }
        *out = next_archive++;
        archives[*out] = a;
        VLOG("[fs] OpenArchive %x -> %llu (%s)\n", id, (unsigned long long)*out, a.host.c_str());
        g_missing_system_archive = 0;  // the game went on past a missing one it only looked for (a regional font, say): err:f mustn't blame it
        return 0;
    }

    Archive *arch(u32 lo, u32 hi) {
        auto it = archives.find((u64)lo | ((u64)hi << 32));
        return it == archives.end() ? nullptr : &it->second;
    }

    u32 open_file(Archive *a, const LowPath &p, u32 flags, ObjPtr *out) {
        if (a->id == 10 && (flags & 1)) return fs_err(700, 7, 28);
        auto fs = std::make_shared<FileSession>();
        fs->extdata = a->id == 6 || a->id == 7;
        if (a->id == 0x2345678A) {
            std::string host = a->host;
            if (a->dlc) {  // the file path: open type, content index, section (0 RomFS), ExeFS name
                char nm[24];
                snprintf(nm, sizeof nm, "%08x.romfs", p.data.size() >= 8 ? p.word(1) : 0);
                host += nm;
            } else if (!manual_archive_path.empty() && host == manual_archive_path) {
                if (p.data.size() != 20 || p.word(1) != 1 || p.word(2) != 0) return ERR_NOT_FOUND;
            } else if (p.data.size() == 20 && p.word(2) == 2) {
                // NCCH file paths select the section independently of the title.
                // System titles store public ExeFS assets beside their RomFS.
                const char *name = reinterpret_cast<const char *>(p.data.data() + 12);
                const std::string asset(name, strnlen(name, 8));
                VLOG("[fs] system ExeFS content %u, asset %.8s\n", p.word(1), asset.c_str());
                if (p.word(1) != 0 || (asset != "icon" && asset != "banner" && asset != "logo"))
                    return ERR_NOT_FOUND;
                if (fsys::path(host).extension() == ".smdh") {
                    if (asset != "icon")
                        host = fsys::path(host).replace_extension(asset + ".bin").string();
                } else {
                    auto path = fsys::path(host);
                    if (path.filename() == "exefs_icon.bin")
                        path.replace_filename("exefs_" + asset + ".bin");
                    else
                        path.replace_extension("exefs_" + asset + ".bin");
                    host = path.string();
                }
            }
            if (fsys::path(host).extension() == ".smdh" &&
                (p.data.size() != 20 || p.word(2) != 2)) return ERR_NOT_FOUND;
            fs->path = host;
            fs->fd = open(host.c_str(), O_RDONLY);
            if (fs->fd < 0) return ERR_NOT_FOUND;
            fs->gamedata = true;
            VLOG("[fs] system archive file %s\n", host.c_str());
        } else if (a->romfs) {
            // binary path: [type, ...]; type 0 = the RomFS
            open_romfs();
            fs->romfs = true;
            fs->base = 0;
            fs->size = romfs_size;
            if (p.data.size() >= 4 && p.word(0) == 2) {
                // an ExeFS file by name ("icon", "banner", "logo")
                char nm[9] = {};
                memcpy(nm, p.data.data() + 4, std::min<size_t>(8, p.data.size() - 4));
                std::string name = nm;
                if (!name.empty() && name[0] == '.') name = name.substr(1);
                fs->romfs = false;
                fs->gamedata = true;
                fs->path = g_game.dir + EXEFS_PREFIX + name + ".bin";
                fs->fd = open(fs->path.c_str(), O_RDONLY);
                VLOG("[fs] SelfNCCH ExeFS %s -> %s\n", nm, fs->fd >= 0 ? "ok" : "missing");
                if (fs->fd < 0) return ERR_NOT_FOUND;
            } else if (p.data.size() >= 4 && p.word(0) == 5) {
                // an update's own RomFS (builder/dumps.py), which the game lays over its base RomFS itself
                fs->romfs = false;
                fs->gamedata = true;
                fs->path = g_game.dir + "/update_romfs.bin";
                fs->fd = open(fs->path.c_str(), O_RDONLY);
                VLOG("[fs] SelfNCCH update RomFS -> %s\n", fs->fd >= 0 ? "ok" : "missing");
                if (fs->fd < 0) return ERR_NOT_FOUND;
            } else if (p.data.size() >= 4 && p.word(0) != 0) {
                LOG("[fs] SelfNCCH open of non-RomFS section %u\n", p.word(0));
                return ERR_NOT_FOUND;
            }
        } else {
            std::string path = a->host + sanitize(p.str());
            fs->path = path;
            int oflags = (flags & 2) ? O_RDWR : O_RDONLY;
            if (flags & 4) oflags |= O_CREAT;
            if (fsys::is_directory(path)) return fs_err(250, 7, 28);
            fs->open_flags = oflags & O_RDWR;
            fs->fd = open(path.c_str(), oflags, 0644);
            if (fs->fd < 0) {
                VLOG("[fs] open %s failed\n", path.c_str());
                return fsys::exists(fsys::path(path).parent_path()) ? ERR_FILE_NOT_FOUND : ERR_PATH_NOT_FOUND;
            }
            VLOG("[fs] open %s\n", path.c_str());
#ifdef __WIIU__
            // the game's own saves are held in memory from here on (save_storage.cpp)
            if (!path.compare(0, g_save_base.size(), g_save_base)) {
                fs->held = wiiu::save_file_open(path, fs->fd);
                fs->direct_save = !fs->held;
                if (fs->held) {
                    close(fs->fd);
                    fs->fd = -1;
                }
            }
#endif
        }
        auto ses = std::make_shared<Session>();
        ses->service = fs;
        *out = ses;
        return 0;
    }

    void handle(IPC &ipc) override {
        if (ipc.cmd() == 0x080E) {  // CloseArchive only changes the kernel-owned handle table.
            archives.erase((u64)ipc[1] | ((u64)ipc[2] << 32));
            ipc.ok();
            return;
        }
        if (ipc.cmd() == 0x0802) {  // OpenFile: snapshot archive state before storage can block.
            Archive *a = arch(ipc[2], ipc[3]);
            if (!a) { ipc.result(ERR_ARCHIVE); return; }
            Archive archive = *a;
            const LowPath path = read_path(ipc[4], ipc[5], ipc[9]);
            const u32 flags = ipc[6];
            ObjPtr file;
            u32 result;
            run_blocked(*ipc.lk, [&] {
                FsIo io(0x3802);
                result = open_file(&archive, path, flags, &file);
                if (result) file.reset();
            });
            ipc.result(result, 1, 2);
            ipc.handles(2, {file}, true);
            return;
        }
        if (ipc.cmd() == 0x0803 && ipc[2] == 3) {  // Read-only SelfNCCH.
            // The first open builds the RomFS index and may preload music.
            // Keep storage serialized while letting other guest threads run.
            Archive archive{3, "", true};
            const LowPath path = read_path(ipc[5], ipc[6], ipc[12]);
            const u32 flags = ipc[7];
            ObjPtr file;
            u32 result;
            g_missing_system_archive = 0;
            run_blocked(*ipc.lk, [&] {
                FsIo io(0x3803);
                result = open_file(&archive, path, flags, &file);
                if (result) file.reset();
            });
            ipc.result(result, 1, 2);
            ipc.handles(2, {file}, true);
            return;
        }
        // Take the storage lock inside native work. Holding it while
        // run_blocked rejoins the guest can deadlock against the kernel lock.
        if (ipc.cmd() == 0x0808) {  // CreateFile(transaction, archive, path type, size, attrs, filesize u64, desc, ptr)
            Archive *a = arch(ipc[2], ipc[3]);
            if (!a) { ipc.result(ERR_ARCHIVE); return; }
            std::string path = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[10]).str());
            u64 size = (u64)ipc[7] | ((u64)ipc[8] << 32);
            if (size > static_cast<u64>(std::numeric_limits<off_t>::max())) { ipc.result(ERR_IO); return; }
            u32 result = ERR_IO;
            run_blocked(*ipc.lk, [&] {
                FsIo io(0x0808);
                if (fsys::exists(path)) {
                    result = ERR_FILE_EXISTS;
                    return;
                }
                if (!fsys::exists(fsys::path(path).parent_path())) {
                    result = ERR_PATH_NOT_FOUND;
                    return;
                }
                if (!SAVE_CAPACITY(path, size)) return;
                const int fd = open(path.c_str(), O_CREAT | O_EXCL | O_RDWR, 0644);
                if (fd < 0) {
                    result = errno == EEXIST ? ERR_FILE_EXISTS : ERR_PATH_NOT_FOUND;
                    return;
                }
                save_resize(fd, size);
                struct stat actual{};
                const bool sized = fstat(fd, &actual) == 0 && static_cast<u64>(actual.st_size) == size;
                const bool closed = close(fd) == 0;
                if (sized && closed) result = 0;
                else unlink(path.c_str());
            });
            VLOG("[fs] CreateFile %s size %llx\n", path.c_str(), (unsigned long long)size);
            if (!result) save_changed(path);
            ipc.result(result);
            return;
        }
        FsIo io(0x3000 | ipc.cmd());
        switch (ipc.cmd()) {
        case 0x0801:  // Initialize
        case 0x0861:  // InitializeWithSdkVersion
        case 0x0862:  // SetPriority
            ipc.ok();
            break;
        case 0x0863:
            ipc.ok(2);
            ipc.set(2, 0);
            break;
        case 0x080C: {  // OpenArchive(id, path type, path size, static desc, ptr)
            LowPath p = read_path(ipc[2], ipc[3], ipc[5]);
            u64 h = 0;
            u32 r = open_archive(ipc[1], p, &h);
            ipc.result(r, 3);
            ipc.set64(2, h);
            break;
        }
        case 0x080D:  // ControlArchive(archive u64, action, ...)
            if (g_verbose) LOG("[fs] control archive action %u\n", ipc[3]);
            ipc.ok();
            break;
        case 0x0803: {  // OpenFileDirectly
            LowPath ap = read_path(ipc[3], ipc[4], ipc[10]);
            LowPath fp = read_path(ipc[5], ipc[6], ipc[12]);
            u64 h;
            u32 r = open_archive(ipc[2], ap, &h);
            ObjPtr f;
            if (!r) {
                r = open_file(&archives[h], fp, ipc[7], &f);
                archives.erase(h);
            }
            ipc.result(r, 1, 2);
            ipc.handles(2, {f}, true);
            break;
        }
        case 0x0804: {  // DeleteFile(transaction, archive, path type, size, desc, ptr)
            Archive *a = arch(ipc[2], ipc[3]);
            if (!a) { ipc.result(ERR_ARCHIVE); break; }
            std::string path = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[7]).str());
            if (!SAVE_SETTLE(path, false)) { ipc.result(ERR_IO); break; }
            std::error_code ec;
            const u32 result = delete_host_file(path, ec);
            if (ec && ec != std::errc::no_such_file_or_directory)
                LOG("[fs] DeleteFile failed archive=%u path=%s error=%d (%s) result=%08x\n",
                    a->id, path.c_str(), ec.value(), ec.message().c_str(), result);
            ipc.result(result);
            if (!result) {
                save_changed(path);
                if (!SAVE_SETTLE(path, true)) ipc.result(ERR_IO);
            }
            break;
        }
        case 0x0805: {  // RenameFile(transaction, src archive, src type, src size, dst archive, dst type, dst size, ...)
            Archive *a = arch(ipc[2], ipc[3]);
            Archive *b = arch(ipc[6], ipc[7]);
            if (!a || !b) { ipc.result(ERR_ARCHIVE); break; }
            std::string s = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[11]).str());
            std::string d = b->host + sanitize(read_path(ipc[8], ipc[9], ipc[13]).str());
            if (!SAVE_SETTLE(s, true) || !SAVE_SETTLE(d, true)) { ipc.result(ERR_IO); break; }
            std::error_code ec;
            fsys::rename(s, d, ec);
            ipc.result(ec ? ERR_FILE_NOT_FOUND : 0);
            save_changed(d);
            break;
        }
        case 0x0806:    // DeleteDirectory
        case 0x0807: {  // DeleteDirectoryRecursively
            Archive *a = arch(ipc[2], ipc[3]);
            if (!a) { ipc.result(ERR_ARCHIVE); break; }
            std::string path = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[7]).str());
            if (!SAVE_SETTLE(path, true)) { ipc.result(ERR_IO); break; }
            std::error_code ec;
            if (ipc.cmd() == 0x0807) fsys::remove_all(path, ec);
            else fsys::remove(path, ec);
            ipc.result(ec ? ERR_PATH_NOT_FOUND : 0);
            save_changed(path);
            break;
        }
        case 0x0809: {  // CreateDirectory(transaction, archive, type, size, attrs, desc, ptr)
            Archive *a = arch(ipc[2], ipc[3]);
            if (!a) { ipc.result(ERR_ARCHIVE); break; }
            std::string path = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[8]).str());
            if (fsys::exists(path)) { ipc.result(ERR_DIR_EXISTS); break; }
            std::error_code ec;
            fsys::create_directory(path, ec);
            ipc.result(ec ? ERR_PATH_NOT_FOUND : 0);
            save_changed(path);
            break;
        }
        case 0x080A: {  // RenameDirectory
            Archive *a = arch(ipc[2], ipc[3]);
            Archive *b = arch(ipc[6], ipc[7]);
            if (!a || !b) { ipc.result(ERR_ARCHIVE); break; }
            std::string s = a->host + sanitize(read_path(ipc[4], ipc[5], ipc[11]).str());
            std::string d = b->host + sanitize(read_path(ipc[8], ipc[9], ipc[13]).str());
            if (!SAVE_SETTLE(s, true) || !SAVE_SETTLE(d, true)) { ipc.result(ERR_IO); break; }
            std::error_code ec;
            fsys::rename(s, d, ec);
            ipc.result(ec ? ERR_PATH_NOT_FOUND : 0);
            save_changed(d);
            break;
        }
        case 0x080B: {  // OpenDirectory(archive u64, type, size, desc, ptr)
            Archive *a = arch(ipc[1], ipc[2]);
            if (!a || a->romfs) { ipc.result(ERR_ARCHIVE); break; }
            if (a->id == 10) { ipc.result(ERR_UNSUPPORTED, 1, 2); ipc.handles(2, {nullptr}, true); break; }
            std::string path = a->host + sanitize(read_path(ipc[3], ipc[4], ipc[6]).str());
            if (!fsys::is_directory(path)) { VLOG("[fs] OpenDirectory %s: not found\n", path.c_str()); ipc.result(ERR_PATH_NOT_FOUND, 1, 2); ipc.handles(2, {nullptr}, true); break; }
            // The sizes it lists come from storage, which must contain the cached changes.
            if (!SAVE_SETTLE(path, false)) { ipc.result(ERR_IO, 1, 2); ipc.handles(2, {nullptr}, true); break; }
            auto ds = std::make_shared<DirSession>();
            for (auto &e : fsys::directory_iterator(path)) ds->entries.push_back(e);
            VLOG("[fs] OpenDirectory %s: %zu entries\n", path.c_str(), ds->entries.size());
            auto ses = std::make_shared<Session>();
            ses->service = ds;
            ipc.ok(1, 2);
            ipc.handles(2, {ses}, true);
            break;
        }
        case 0x080F:    // FormatThisUserSaveData
        case 0x084C: {  // FormatSaveData
            const std::string root = save_root(), d = root + "/savedata";
            std::error_code ec;
            // size in 512-byte blocks, directories, files, two bucket counts, duplicate data: after the archive's path in FormatSaveData
            const int at = ipc.cmd() == 0x084C ? 4 : 1;
            FS_NOTE("save: formatting");
            const bool had_secure_values = secure_directory(root, ec);
            if (ec) { ipc.result(ERR_IO); break; }
            if (!SAVE_SETTLE(d, true)) { ipc.result(ERR_IO); break; }
            const auto secure = root + secure_values_dir;
            const auto parked = secure + ".format-old";
            if (had_secure_values) {
                // Retire the metadata before touching the save, so a failed sidecar move cannot erase it.
                if (secure_path_exists(parked, fsys::file_type::directory, ec)) fsys::remove_all(parked, ec);
                if (!ec) fsys::rename(secure, parked, ec);
                if (ec) { ipc.result(ERR_IO); break; }
            }
            fsys::remove_all(d, ec);
            const bool created = !ec && fsys::create_directories(d, ec);
            if (ec || !keep_format_info(d, {ipc[at] * 512, ipc[at + 1], ipc[at + 2], ipc[at + 5] & 0xff})) {
                if (created) fsys::remove(d, ec);
                if (had_secure_values) {
                    fsys::rename(parked, secure, ec);
                    if (ec) LOG("[fs] recovery retained the previous secure values at %s\n", parked.c_str());
                }
                ipc.result(ERR_IO);
                break;
            }
            if (had_secure_values) fsys::remove_all(parked, ec);
            FS_NOTE("save: formatted");
            LOG("[fs] formatted save data at %s\n", d.c_str());
            save_changed(d);
            ipc.ok();
            break;
        }
        case 0x0845: {  // GetFormatInfo(archive id, path type, size, desc, ptr)
            std::string d = archive_dir(ipc[1], read_path(ipc[2], ipc[3], ipc[5]));
            if (d.empty() || !fsys::exists(d)) {
                ipc.result(ERR_NOT_FORMATTED, 5);
                break;
            }
            const FormatInfo info = format_info(d);
            ipc.ok(5);
            ipc.set(2, info.bytes);
            ipc.set(3, info.dirs);
            ipc.set(4, info.files);
            ipc.set(5, info.duplicate);
            break;
        }
        case 0x0856: {  // CreateSystemSaveData(high, low, size, block size, dirs, files, buckets, duplicate)
            const std::string dir = system_save_root(ipc[1], ipc[2]);
            std::error_code ec;
            const bool created = fsys::create_directories(dir, ec);
            if (ec || (created && !keep_format_info(dir, {ipc[3], ipc[5], ipc[6], ipc[9] & 1}))) {
                if (created) fsys::remove(dir, ec);
                ipc.result(ERR_IO);
                break;
            }
            if (created) save_changed(dir);
            ipc.ok();
            break;
        }
        case 0x0830:    // legacy CreateExtSaveData(media, save id u64, icon size, directories, files, [icon])
        case 0x0835:    // legacy DeleteExtSaveData(media, save id low)
        case 0x0851:    // CreateExtSaveData(info: media type, save id u64, unknown; directories, files, size limit u64, icon size, [icon])
        case 0x0852: {  // DeleteExtSaveData(info)
            const bool legacy_create = ipc.cmd() == 0x0830;
            const bool deleting = ipc.cmd() == 0x0835 || ipc.cmd() == 0x0852;
            char b[64];
            snprintf(b, sizeof b, "/extdata/%08x%08x", ipc.cmd() == 0x0835 ? 0u : ipc[3], ipc[2]);
            const std::string d = save_root() + b;
            std::error_code ec;
            if (deleting) {  // what a game does before it makes its extra data anew ("initialize")
                if (!SAVE_SETTLE(d, true)) { ipc.result(ERR_IO); break; }
                fsys::remove_all(d, ec);
                if (!ec) fsys::remove(d + ".format", ec);
                if (ec) { ipc.result(ERR_IO); break; }
            } else {
                // The counts are asked back (GetFormatInfo), with no size, as for a save: answered with a save's defaults, Pokemon Ultra Sun
                // called its extra data corrupted at every start after the first (2026-11-13).
                const bool created = fsys::create_directories(d, ec);
                if (ec || !keep_format_info(d, {legacy_create ? ~0u : 0u, ipc[5], ipc[6], 0})) {
                    if (created) fsys::remove(d, ec);
                    ipc.result(ERR_IO);
                    break;
                }
            }
            save_changed(d);
            ipc.ok(1, legacy_create ? 2 : 0);
            if (legacy_create) {
                ipc.set(2, ipc[7]);
                ipc.set(3, ipc[8]);
            }
            break;
        }
        case 0x0812:  // GetFreeBytes
            ipc.ok(3);
            ipc.set64(2, 0x10000000ull);
            break;
        case 0x0813:  // GetCardType
            ipc.ok(2);
            ipc.set(2, 0);
            break;
        case 0x0814:    // GetSdmcArchiveResource
        case 0x0815:    // GetNandArchiveResource
        case 0x0849: {  // GetArchiveResource
            ipc.ok(5);
            ipc.set(2, 0x200);      // sector size
            ipc.set(3, 0x20000);    // cluster size
            ipc.set(4, 0x80000);    // partition capacity in clusters
            ipc.set(5, 0x80000);    // free clusters
            break;
        }
        case 0x0817:  // IsSdmcDetected
        case 0x0818:  // IsSdmcWritable
        case 0x0821:  // CardSlotIsInserted
            ipc.ok(2);
            ipc.set(2, 1);
            break;
        case 0x087D:  // GetNumSeeds
        case 0x0883:  // GetNumTitleTags
            ipc.ok(2);
            ipc.set(2, 0);
            break;
        case 0x082E:  // GetProductInfo(process id)
            ipc.ok(6);
            guest_memset(ipc.buf + 8, 0, 16);
            break;
        case 0x082F:  // GetProgramLaunchInfo
            ipc.ok(5);
            ipc.set64(2, g_game.program_id);
            ipc.set(4, 2);  // game card
            ipc.set(5, 0);
            break;
        case 0x086E: {  // SetThisSaveDataSecureValue
            const u64 value = (u64)ipc[2] | ((u64)ipc[3] << 32);
            const auto root = save_root();
            // Write out the cached save before publishing the value that the game will compare it with.
            const u32 result = SAVE_SETTLE(root + "/savedata", false) ? write_secure_value(root, ipc[1], value) : ERR_IO;
            if (!result) save_mutated();
            ipc.result(result);
            break;
        }
        case 0x0867:  // ControlSecureSave
            ipc.ok();
            break;
        case 0x086F: {  // GetThisSaveDataSecureValue
            bool exists = false;
            u64 value = 0;
            const u32 result = read_secure_value(save_root(), ipc[1], exists, value);
            ipc.result(result, 5);
            ipc.set(2, exists);
            ipc.set(3, 0);  // The save is managed as SD data.
            ipc.set64(4, value);
            break;
        }
        default:
            unimplemented(ipc);
        }
    }
};

void register_fs() { register_service(std::make_shared<FsUser>("fs:USER")); }


#ifdef RECOMP_RESUMABLE
void checkpoint_fs(checkpoint::Image &im) {
    im.take(archives); im.take(next_archive);
    const auto epoch = checkpoint_write_epoch;
    im.validate.push_back([epoch] {
        if (checkpoint_write_epoch == epoch) return true;
        LOG("[state] validation failed: permanent-save epoch %llu -> %llu\n", (unsigned long long)epoch, (unsigned long long)checkpoint_write_epoch);
        return false;
    });
}
#endif

}  // namespace kernel

#ifdef RECOMP_RESUMABLE
namespace kernel {
std::shared_ptr<Service> persistent_file_service(const std::string &name) {
    if (name == "fs file") return std::make_shared<FileSession>();
    if (name == "fs dir") return std::make_shared<DirSession>();
    return nullptr;
}
}
#endif
