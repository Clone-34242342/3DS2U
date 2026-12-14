#include <cerrno>
#include "launcher_shader_store.h"

#if defined(RECOMP_MODULES) || defined(RECOMP_SD_SHADERS)
#include <coreinit/debug.h>
#include <coreinit/dynload.h>
#include <coreinit/filesystem_fsa.h>
#include <coreinit/mcp.h>
#include <nn/save/save.h>
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <memory>
#include <set>
#include <sys/iosupport.h>
#include <vector>
#include "../../third_party/3dsrecomp/runtime/s3.h"
#include "../../third_party/nlohmann/json.hpp"
#include "wiiu.h"
#include "rt.h"

namespace wiiu {
namespace {
namespace fs = std::filesystem;
using Json = nlohmann::json;
using File = std::unique_ptr<FILE, decltype(&fclose)>;
constexpr const char *namespace_id = "edc83de4-6e36-4d27-961a-7a42dcaab123";
const fs::path common = "fs:/vol/save/common";
const fs::path sd = "fs:/vol/external01/3DS2U";
const fs::path legacy_configs = "3dsu:/vol/storage_mlc01/usr/3DS2U configs";
const fs::path prior_managed_configs = "3dsu:/vol/storage_mlc01/usr/save/00050000/3df3c704/user/common";
const fs::path managed_configs = "3dsu:/vol/storage_mlc01/usr/save/00050000/3df3c800/user/common";
std::atomic<const fs::path *> active_configs{&legacy_configs};

const fs::path &nand_configs() {
    return *active_configs.load();
}
const fs::path legacy_nand_shaders = "3dsu:/vol/storage_mlc01/usr/3DS2U shaders";
const fs::path managed_nand_shaders = "3dsu:/vol/storage_mlc01/usr/save/00050000/3df3c703/user/common";
const fs::path *nand_shaders = &legacy_nand_shaders;
constexpr auto shader_migration_marker = ".migrated-to-3df3c703";
constexpr auto shader_migration_id = "3DS2U shader library migrated to 3df3c703";
const fs::path legacy_sd = "fs:/vol/external01/3ds-converter";
std::string configured_device;
fs::path usb_shader_root();
const fs::path modules = common / "converter-modules";
const fs::path module_selection = modules / "selection.json";
const fs::path module_trial = modules / "trial.json";
Json pending_module;
fs::path pending_saved_package;
Json prior_module;
Json retired_selection;
bool has_retired_modules;
bool factory_bound;
std::atomic<bool> module_presented{false};
constexpr std::array<const char *, 3> names{"shaders.gsh", "shaders.idx", "fallback-shaders.bin"};
constexpr std::array<std::uint64_t, 3> limits{128ull << 20, 8ull << 20, (16ull << 20) + 16396};

// WUT's FSA devoptab reads its client from deviceData. Give the shared
// store its own device so the normal fs: client keeps its title permissions.
struct SharedDevice {
    devoptab_t ops;
    bool setup, mounted, is_sd_card;
    char name[32];
    char mount_path[0x80];
    char cwd[FS_MAX_PATH + 1];
    FSAClientHandle client;
    uint64_t sectors;
    uint32_t sector_size;
};
static_assert(sizeof(SharedDevice) == 0x3b8 && offsetof(SharedDevice, client) == 0x3a4,
              "Check the WUT FSA devoptab layout");

FSAClientHandle shared_client() {
    static SharedDevice device{};
    static const auto client = [] {
        const auto *ops = GetDeviceOpTab("fs:/");
        const auto handle = FSAAddClient(nullptr);
        if (handle < 0) return handle;
        if (ops && ops->name && std::strcmp(ops->name, "fs") == 0 && unlock_private_fsa(handle)) {
            device.ops = *ops;
            device.ops.name = "3dsu";
            device.ops.deviceData = &device;
            device.client = handle;
            device.cwd[0] = '/';
            if (AddDevice(&device.ops) >= 0) return handle;
        }
        FSADelClient(handle);
        OSReport("[converter] shared NAND and USB storage unavailable\n");
        return FSAClientHandle{-1};
    }();
    return client;
}

std::string field(const Json &object, const char *name) {
    const auto it = object.find(name);
    const auto *text = it == object.end() ? nullptr : it->get_ptr<const std::string *>();
    return text ? *text : std::string{};
}

bool hex_string(const std::string &text, size_t size) {
    return text.size() == size && text.find_first_not_of("0123456789abcdef") == std::string::npos;
}

bool utc_timestamp(const std::string &text) {
    constexpr std::string_view pattern = "0000-00-00T00:00:00.000000+00:00";
    if (text.size() != pattern.size() || !text.ends_with("+00:00")) return false;
    for (size_t i = 0; i < pattern.size(); ++i) {
        if (pattern[i] == '0' ? text[i] < '0' || text[i] > '9' : text[i] != pattern[i]) return false;
    }
    return true;
}

std::string base_marker(const fs::path &base, const char *name) {
    File file(fopen((base / name).c_str(), "rb"), fclose);
    if (!file) return {};
    char line[80]{};
    if (!fgets(line, sizeof line, file.get()) || fgetc(file.get()) != EOF || ferror(file.get())) return {};
    std::string result(line);
    if (result.empty() || result.back() != '\n') return {};
    result.pop_back();
    return result;
}

Json read_json(const fs::path &path) {
    File file(fopen(path.c_str(), "rb"), fclose);
    if (!file) return {};
    std::array<char, 8192> bytes{};
    const auto size = fread(bytes.data(), 1, bytes.size(), file.get());
    if (!size || fgetc(file.get()) != EOF || ferror(file.get())) return {};
    return Json::parse(bytes.data(), bytes.data() + size, nullptr, false);
}

// MCP describes the launcher that owns /vol/save/common. Cache the result for
// this process so repeated lookups never scan either device.
const std::string &native_storage_device() {
    static const std::string device = []() -> std::string {
        const int handle = MCP_Open();
        if (handle < 0) return {};
        MCPTitleListType title{};
        const int result = MCP_GetOwnTitleInfo(handle, &title);
        MCP_Close(handle);
        if (result < 0) return {};
        if (std::strncmp(title.indexedDevice, "mlc", 3) == 0 ||
            std::strncmp(title.indexedDevice, "nand", 4) == 0) return "nand";
        if (std::strncmp(title.indexedDevice, "usb", 3) == 0) return "usb";
        return {};
    }();
    return device;
}

fs::path storage_root(const std::string &device) {
    if (device == "sd") return sd / "shared-shaders";
    if (device == "nand") return shared_client() >= 0 ? *nand_shaders : fs::path{};
    if (device == "shared-usb") return usb_shader_root();
    if (device == "legacy-sd") return legacy_sd / "shared-shaders";
    const auto &native = native_storage_device();
    // An unspecified preference follows the launcher save: internal storage
    // first, or USB when the launcher was installed there.
    if (device != "save" && (native.empty() || (!device.empty() && native != device))) return {};
    return common / "shared-shaders";
}

fs::path usb_shader_root() {
    if (shared_client() < 0) return {};
    for (const char *volume : {"/vol/storage_usb01", "/vol/storage_usb02"}) {
        const fs::path usr = std::string("3dsu:") + volume + "/usr";
        std::error_code error;
        if (fs::is_directory(usr, error)) return usr / "3DS2U shaders";
    }
    return {};
}

std::string program_id(const Json &inputs) {
    auto id = field(inputs, "program_id");
    for (char &digit : id) {
        if (digit >= 'A' && digit <= 'F') digit += 'a' - 'A';
    }
    return id;
}

std::string digest(const fs::path &path, std::uint64_t size, FILE *out = nullptr) {
    File input(fopen(path.c_str(), "rb"), fclose);
    if (!input) return {};
    s3::Sha256 sha;
    std::vector<unsigned char> buffer(64 << 10);
    while (size) {
        const auto chunk = static_cast<size_t>(std::min<std::uint64_t>(size, buffer.size()));
        if (fread(buffer.data(), 1, chunk, input.get()) != chunk ||
            (out && fwrite(buffer.data(), 1, chunk, out) != chunk)) return {};
        sha.add(buffer.data(), chunk);
        size -= chunk;
    }
    return fgetc(input.get()) == EOF && !ferror(input.get()) ? sha.finish() : std::string{};
}

Json program_hashes(const fs::path &content) {
    Json hashes = Json::object();
    for (const char *name : {"code.bin", "exheader.bin"}) {
        std::error_code error;
        const auto path = content / name;
        const auto size = fs::file_size(path, error);
        if (error || !size || size > (128ull << 20)) return {};
        const auto hash = digest(path, size);
        if (hash.empty()) return {};
        hashes[name] = hash;
    }
    return hashes;
}

bool matches_program(const Json &manifest, const fs::path &content) {
    const auto hashes = program_hashes(content);
    return hashes.is_object() && hashes == manifest.value("program_sha256", Json{});
}

bool valid_manifest(const Json &manifest, const std::string &title) {
    const auto inputs = manifest.find("inputs");
    return manifest.contains("format") && manifest["format"] == 1 &&
           field(manifest, "kind") == "shaders" &&
           field(manifest, "library_namespace") == namespace_id &&
           field(manifest, "shader_contract") == CONVERTER_SHADER_CONTRACT &&
           inputs != manifest.end() && program_id(*inputs) == title;
}

bool publish_blob(const fs::path &source, const fs::path &dest, const std::string &hash, std::uint64_t size) {
    if (digest(dest, size) == hash) return true;
    if (!ensure_save_capacity(dest.string(), size)) return false;
    const auto temporary = dest.string() + ".new";
    FILE *output = fopen(temporary.c_str(), "wb");
    if (!output) return false;
    const bool copied = digest(source, size, output) == hash;
    const bool closed = fclose(output) == 0;
    const bool published = copied && closed && rename(temporary.c_str(), dest.c_str()) == 0;
    if (!published) remove(temporary.c_str());
    return published;
}

std::array<std::string, 3> resolve(const Json &manifest, const std::string &title, const fs::path *incoming = nullptr,
                                   bool read_inbox = false) {
    if (!valid_manifest(manifest, title)) return {};
    const auto store = read_inbox ? *incoming : storage_root(field(manifest, "storage"));
    const auto files = manifest.find("files");
    if (store.empty() || files == manifest.end() || !files->is_object() || files->size() != names.size()) return {};
    std::error_code error;
    if (incoming && !read_inbox) fs::create_directories(store / "blobs", error);
    if (error) return {};
    std::array<std::string, 3> paths;
    for (size_t i = 0; i < names.size(); ++i) {
        const auto item = files->find(names[i]);
        if (item == files->end() || !item->is_object()) return {};
        const auto length = item->find("size");
        const auto hash = field(*item, "sha256");
        if (length == item->end() || !length->is_number_unsigned() || !hex_string(hash, 64)) return {};
        const auto size = length->get<std::uint64_t>();
        if (!size || size > limits[i]) return {};
        const auto blob = read_inbox ? store / names[i] : store / "blobs" / hash;
        if (incoming && !read_inbox) {
            const auto source = *incoming / names[i];
            if (!publish_blob(source, blob, hash, size)) return {};
        } else if (fs::file_size(blob, error) != size || error || digest(blob, size) != hash) {
            return {};
        }
        paths[i] = blob.string();
    }
    return paths;
}

fs::path selection(const std::string &title, const Json &hashes, const std::string &device) {
    if (device != "sd" && device != "nand" && device != "shared-usb" && device != "legacy-sd")
        return common / "shader-generations" / (title + ".json");
    const auto code = field(hashes, "code.bin");
    const auto exheader = field(hashes, "exheader.bin");
    if (!hex_string(code, 64) || !hex_string(exheader, 64)) return {};
    const auto root = storage_root(device);
    return root.empty() ? fs::path{} : root / "shader-generations" / title / code / (exheader + ".json");
}

Json read_selection(const fs::path &path) {
    auto state = read_json(path);
    if (!state.is_object()) state = read_json(path.string() + ".previous");
    return state;
}

bool publish_selection(const fs::path &path, const Json &state, bool keep_previous = false) {
    std::error_code error;
    fs::create_directories(path.parent_path(), error);
    if (error) return false;
    const auto temp = path.string() + ".new";
    const auto bytes = state.dump();
    FILE *file = fopen(temp.c_str(), "wb");
    if (!file) return false;
    const bool written = fwrite(bytes.data(), 1, bytes.size(), file) == bytes.size();
    const bool closed = fclose(file) == 0;
    if (written && closed) {
        if (rename(temp.c_str(), path.c_str()) == 0) return true;
        // Cafe save storage can refuse rename over an existing destination.
        // Keep the last confirmed selection recoverable if publication stops midway.
        if (keep_previous && read_json(path).is_object()) {
            const auto backup = path.string() + ".previous";
            if ((remove(backup.c_str()) == 0 || errno == ENOENT) &&
                rename(path.c_str(), backup.c_str()) == 0) {
                if (rename(temp.c_str(), path.c_str()) == 0) return true;
                rename(backup.c_str(), path.c_str());
            }
        }
    }
    remove(temp.c_str());
    return false;
}

bool valid_config(const Json &value) {
    const auto device = field(value, "shader_storage");
    return value.is_object() && value.value("format", Json{}) == 1 &&
           (device == "nand" || device == "usb" || device == "sd") && utc_timestamp(field(value, "written_at"));
}

bool flush_volume(const char *volume = "/vol/storage_mlc01") {
    const auto client = shared_client();
    if (client < 0) return false;
    const auto status = FSAFlushVolume(client, volume);
    if (status != FS_ERROR_OK) OSReport("[converter] shared volume flush failed (%d): %s\n", int(status), volume);
    return status == FS_ERROR_OK;
}

// Publish metadata last so Data Management only discovers initialized saves.
void register_managed_save(const char *low_id) {
    const auto input = fs::path("fs:/vol/content/3ds2u-shared-saves") / low_id;
    const auto metadata = input / "meta.xml";
    const auto icon = input / "iconTex.tga";
    constexpr std::uint64_t quota_size = 4ull << 20;
    std::error_code error;
    const auto metadata_size = fs::file_size(metadata, error);
    if (error || !metadata_size || metadata_size > (32u << 10)) {
        OSReport("[shared-save] %s registration metadata unavailable (%d)\n", low_id, error.value());
        return;
    }
    const auto icon_size = fs::file_size(icon, error);
    if (error || icon_size != 65580) {
        OSReport("[shared-save] %s registration icon unavailable (%d)\n", low_id, error.value());
        return;
    }
    const auto client = shared_client();
    if (client < 0) {
        OSReport("[shared-save] %s shared filesystem client unavailable (%d)\n", low_id, int(client));
        return;
    }

    const auto suffix = fs::path("00050000") / low_id;
    const auto destination = fs::path("/vol/storage_mlc01/usr/save") / suffix;
    const auto work = fs::path("3dsu:" + destination.string());
    const bool exists = fs::exists(work, error);
    if (error) return;
    const bool published = fs::exists(work / "meta/meta.xml", error);
    if (error) return;
    constexpr auto owner = "3DS2U managed save";
    const auto ownership = base_marker(work, ".3ds2u-owner");
    const bool owned_probe = exists && ownership != owner &&
        base_marker(work, ".3ds2u-probe") == "3DS2U managed save probe";
    if (exists && ownership != owner && !owned_probe) {
        OSReport("[shared-save] %s save root has no matching ownership marker\n", low_id);
        return;
    }
    for (const auto *volume : {"/vol/storage_mlc01", "/vol/storage_usb01", "/vol/storage_usb02"}) {
        const auto usr = fs::path(std::string("3dsu:") + volume) / "usr";
        const bool available = fs::exists(usr, error);
        if (error) {
            OSReport("[shared-save] %s cannot check title ownership on %s\n", low_id, volume);
            return;
        }
        if (!available) continue;
        if (fs::exists(usr / "title" / suffix, error) || error) return;
    }

    const auto write_text = [](const fs::path &path, const char *text) {
        File file(fopen(path.c_str(), "wb"), fclose);
        if (!file) return false;
        const bool written = fputs(text, file.get()) >= 0;
        return fclose(file.release()) == 0 && written;
    };
    if (!exists && (!fs::create_directory(work, error) ||
                    !write_text(work / ".3ds2u-owner", "3DS2U managed save\n"))) return;
    fs::create_directories(work / "meta", error);
    if (error) return;
    fs::create_directories(work / "user", error);
    if (error) return;
    const auto common_path = (destination / "user/common").string();
    FSStat stat{};
    if (FSAGetStat(client, common_path.c_str(), &stat) != FS_ERROR_OK) {
        const auto result = FSAMakeQuota(client, common_path.c_str(), 0x660, quota_size);
        if (result != FS_ERROR_OK) OSReport("[shared-save] %s quota creation returned %d\n", low_id, int(result));
    }
    if (FSAGetStat(client, common_path.c_str(), &stat) != FS_ERROR_OK ||
        (stat.flags & FS_STAT_QUOTA) != FS_STAT_QUOTA || stat.quotaSize < quota_size) {
        OSReport("[shared-save] %s common quota unavailable\n", low_id);
        return;
    }

    if (owned_probe) {
        if (!write_text(work / ".3ds2u-owner", "3DS2U managed save\n") ||
            !flush_volume() || base_marker(work, ".3ds2u-owner") != owner) {
            OSReport("[shared-save] %s could not confirm probe ownership\n", low_id);
            return;
        }
        OSReport("[shared-save] %s adopted verified managed save probe\n", low_id);
    }
    if (published) return;
    const auto icon_hash = digest(icon, icon_size);
    const auto metadata_hash = digest(metadata, metadata_size);
    if (icon_hash.empty() || metadata_hash.empty() ||
        !publish_blob(icon, work / "meta/iconTex.tga", icon_hash, icon_size) ||
        !write_text(work / "meta/saveinfo.xml",
                    "<?xml version=\"1.0\"?><info><account persistentId=\"00000000\">"
                    "<timestamp>0000000000000000</timestamp></account></info>\n") ||
        !publish_blob(metadata, work / "meta/meta.xml", metadata_hash, metadata_size)) {
        OSReport("[shared-save] %s metadata publication failed\n", low_id);
        return;
    }
    OSReport("[shared-save] %s published, NAND flush %s\n", low_id, flush_volume() ? "OK" : "failed");
}

void migrate_console_configs() {
    if (shared_client() < 0) return;
    constexpr auto migration_id = "3DS2U configs migrated to 3df3c800";
    constexpr auto migration_marker = ".migrated-to-3df3c800";
    const bool committed = base_marker(legacy_configs, migration_marker) == migration_id;
    const auto prior_root = prior_managed_configs.parent_path().parent_path();
    const bool have_prior = !committed &&
        base_marker(legacy_configs, ".migrated-to-native") == "3DS2U configs migrated" &&
        base_marker(prior_root, ".3ds2u-owner") == "3DS2U managed save";
    const auto &source_root = have_prior ? prior_managed_configs : legacy_configs;
    if (have_prior) active_configs = &prior_managed_configs;
    std::error_code error;
    const auto save_root = managed_configs.parent_path().parent_path();
    if (base_marker(save_root, ".3ds2u-owner") != "3DS2U managed save" ||
        !fs::is_directory(managed_configs, error) || error ||
        !fs::is_regular_file(save_root / "meta/meta.xml", error) || error) return;
    if (committed) {
        active_configs = &managed_configs;
        return;
    }

    // Preserve recovery copies and pending requests as well as the active selections.
    for (const auto *name : {"config.json", "config.json.previous", "multiplayer-room.txt",
                             "multiplayer-room.txt.bak", "storage-request.json", "storage-request.json.previous",
                             "storage-result.json", "storage-result.json.previous"}) {
        const auto source = source_root / name;
        const bool exists = fs::exists(source, error);
        if (error) return;
        if (!exists) continue;
        const auto size = fs::file_size(source, error);
        if (error || size > (64u << 10)) return;
        const auto hash = digest(source, size);
        const auto destination = managed_configs / name;
        const bool already_copied = fs::exists(destination, error);
        if (hash.empty() || error || (!already_copied && !publish_blob(source, destination, hash, size)) ||
            digest(destination, size) != hash) {
            OSReport("[shared-save] config migration could not verify %s; preserving both copies\n", name);
            return;
        }
    }
    if (!flush_volume()) return;
    fs::create_directories(legacy_configs, error);
    if (error) return;
    const auto marker_path = legacy_configs / migration_marker;
    const auto pending_marker = marker_path.string() + ".new";
    File marker(fopen(pending_marker.c_str(), "wb"), fclose);
    if (!marker) return;
    const bool written = fprintf(marker.get(), "%s\n", migration_id) >= 0;
    if (fclose(marker.release()) != 0 || !written ||
        rename(pending_marker.c_str(), marker_path.c_str()) != 0 || !flush_volume()) return;
    active_configs = &managed_configs;
    OSReport("[shared-save] using managed console configs\n");
}

fs::path storage_request() { return nand_configs() / "storage-request.json"; }
fs::path storage_result() { return nand_configs() / "storage-result.json"; }
fs::path storage_config() { return nand_configs() / "config.json"; }
constexpr std::array<const char *, 3> library_directories{"blobs", "shader-generations", "cache"};

bool library_device(std::string_view name) {
    return name == "nand" || name == "usb" || name == "sd";
}

fs::path library_root(const std::string &device) {
    if (!library_device(device)) return {};
    if (device == "sd") {
        std::error_code error;
        if (!fs::is_directory(sd.parent_path(), error)) return {};
    }
    return storage_root(device == "usb" ? "shared-usb" : device);
}

bool flush_library(const std::string &device, const fs::path &root) {
    if (device == "sd") return flush_volume("/vol/external01");
    if (device == "nand") return flush_volume();
    if (device != "usb") return false;
    const auto path = root.string();
    for (const char *volume : {"/vol/storage_usb01", "/vol/storage_usb02"}) {
        if (path.starts_with(std::string("3dsu:") + volume + "/")) return flush_volume(volume);
    }
    return false;
}

std::string storage_timestamp() {
    const auto time = std::time(nullptr);
    std::tm calendar{};
    char timestamp[40]{};
    if (gmtime_r(&time, &calendar))
        std::strftime(timestamp, sizeof timestamp, "%Y-%m-%dT%H:%M:%S.000000+00:00", &calendar);
    return timestamp;
}

fs::path library_member(const fs::path &root, const std::string &device, const char *folder) {
    if (device == "sd" && std::string_view(folder) == "cache") return root.parent_path() / folder;
    return root / folder;
}

bool merge_library_selection(const fs::path &target, const Json &incoming, bool exists) {
    const auto existing = read_json(target);
    if (!exists) return publish_selection(target, incoming) && read_json(target) == incoming;
    if (existing == incoming) return true;
    if (!existing.is_object()) return false;

    // Preserve both originals before publishing the joined selection. The
    // loader uses the two best candidates, while the archive retains history.
    for (const auto *record : {&existing, &incoming}) {
        s3::Sha256 sha;
        const auto encoded = record->dump();
        sha.add(encoded.data(), encoded.size());
        const auto archive = target.parent_path() / (".merged-" + sha.finish() + ".json");
        if (read_json(archive) != *record &&
            (!publish_selection(archive, *record) || read_json(archive) != *record)) return false;
    }
    std::vector<Json> candidates;
    for (const auto *record : {&existing, &incoming}) {
        for (const char *slot : {"current", "previous"}) {
            const auto entry = record->find(slot);
            if (entry != record->end() && entry->is_object() &&
                std::find(candidates.begin(), candidates.end(), *entry) == candidates.end())
                candidates.push_back(*entry);
        }
    }
    if (candidates.empty()) return false;
    std::stable_sort(candidates.begin(), candidates.end(), [](const Json &a, const Json &b) {
        const bool a_compatible = field(a, "shader_contract") == CONVERTER_SHADER_CONTRACT;
        const bool b_compatible = field(b, "shader_contract") == CONVERTER_SHADER_CONTRACT;
        if (a_compatible != b_compatible) return a_compatible;
        return field(a, "built_at") > field(b, "built_at");
    });
    const Json merged{{"current", candidates[0]}, {"previous", candidates.size() > 1 ? candidates[1] : Json{}}};
    return (existing == merged || publish_selection(target, merged, true)) && read_json(target) == merged;
}

bool verify_selection_blobs(const Json &record, const fs::path &destination, std::set<std::string> &verified) {
    if (!record.is_object()) return false;
    std::error_code error;
    for (const char *slot : {"current", "previous"}) {
        const auto value = record.find(slot);
        if (value == record.end() || value->is_null()) continue;
        if (!value->is_object()) return false;
        const auto files = value->find("files");
        if (files == value->end() || !files->is_object()) return false;
        for (const auto *name : names) {
            const auto info = files->find(name);
            if (info == files->end() || !info->is_object()) return false;
            const auto hash = field(*info, "sha256");
            const auto size = info->find("size");
            if (!hex_string(hash, 64) || size == info->end() || !size->is_number_unsigned()) return false;
            const auto blob = destination / "blobs" / hash;
            const auto bytes = size->get<std::uint64_t>();
            if (fs::file_size(blob, error) != bytes || error) return false;
            if (!verified.contains(hash)) {
                if (digest(blob, bytes) != hash) return false;
                verified.insert(hash);
            }
        }
    }
    return true;
}

bool copy_library(const fs::path &source, const std::string &source_device,
                  const fs::path &destination, const std::string &device) {
    std::error_code error;
    std::set<std::string> checked_blobs;
    for (const auto *folder : library_directories) {
        const auto root = library_member(source, source_device, folder);
        if (!fs::exists(root, error)) {
            if (error) return false;
            continue;
        }
        for (fs::recursive_directory_iterator it(root, error), end; !error && it != end; it.increment(error)) {
            const auto type = it->symlink_status(error);
            if (error) return false;
            if (fs::is_directory(type)) continue;
            if (!fs::is_regular_file(type)) return false;
            const auto target = library_member(destination, device, folder) / it->path().lexically_relative(root);
            fs::create_directories(target.parent_path(), error);
            if (error) return false;
            const bool already_exists = fs::exists(target, error);
            if (error) return false;
            if (std::string_view(folder) == "shader-generations") {
                auto record = read_json(it->path());
                if (!verify_selection_blobs(record, destination, checked_blobs)) return false;
                for (const char *slot : {"current", "previous"}) {
                    auto value = record.find(slot);
                    if (value != record.end() && value->is_object())
                        (*value)["storage"] = device == "usb" ? "shared-usb" : device;
                }
                if (!merge_library_selection(target, record, already_exists) ||
                    !verify_selection_blobs(read_json(target), destination, checked_blobs)) return false;
            } else {
                const auto size = it->file_size(error);
                if (error) return false;
                const auto hash = digest(it->path(), size);
                if (hash.empty() || (std::string_view(folder) == "blobs" && it->path().filename() != hash))
                    return false;
                // Generated caches use a fixed filename. Preserve a distinct
                // source cache beside an existing one without replacing it.
                const auto output = already_exists && std::string_view(folder) == "cache" && digest(target, size) != hash
                    ? target.parent_path() / (".moved-" + hash + ".bin") : target;
                if (!publish_blob(it->path(), output, hash, size) || digest(output, size) != hash)
                    return false;
                if (std::string_view(folder) == "blobs") checked_blobs.insert(hash);
            }
            files_copied = files_copied + 1;
        }
        if (error) return false;
    }
    return true;
}

bool preflight_shader_selections(const fs::path &source) {
    const auto selections = source / "shader-generations";
    std::error_code error;
    if (!fs::exists(selections, error)) return !error;
    std::set<std::string> checked;
    for (fs::recursive_directory_iterator it(selections, error), end;
         !error && it != end; it.increment(error)) {
        const auto type = it->symlink_status(error);
        if (error) return false;
        if (fs::is_directory(type)) continue;
        if (!fs::is_regular_file(type) || !verify_selection_blobs(read_json(it->path()), source, checked)) {
            OSReport("[shared-storage] invalid source shader selection: %s\n", it->path().filename().c_str());
            return false;
        }
    }
    return !error;
}

void select_managed_nand_shaders() {
    if (base_marker(legacy_nand_shaders, shader_migration_marker) != shader_migration_id) return;
    const auto save_root = managed_nand_shaders.parent_path().parent_path();
    if (base_marker(save_root, ".3ds2u-owner") != "3DS2U managed save") return;
    std::error_code error;
    if (!fs::is_regular_file(save_root / "meta/meta.xml", error) ||
        !fs::is_directory(managed_nand_shaders, error)) return;
    const auto client = shared_client();
    FSStat quota{};
    if (client < 0 ||
        FSAGetStat(client, managed_nand_shaders.c_str() + sizeof("3dsu:") - 1, &quota) != FS_ERROR_OK ||
        (quota.flags & FS_STAT_QUOTA) != FS_STAT_QUOTA) return;
    nand_shaders = &managed_nand_shaders;
}

void migrate_nand_shaders() {
    if (nand_shaders == &managed_nand_shaders || configured_device != "nand") return;
    const auto client = shared_client();
    if (client < 0) return;
    const auto save_root = managed_nand_shaders.parent_path().parent_path();
    if (base_marker(save_root, ".3ds2u-owner") != "3DS2U managed save") return;
    std::error_code error;
    if (!fs::is_regular_file(save_root / "meta/meta.xml", error)) return;

    FSStat quota{};
    if (FSAGetStat(client, managed_nand_shaders.c_str() + sizeof("3dsu:") - 1, &quota) != FS_ERROR_OK ||
        (quota.flags & FS_STAT_QUOTA) != FS_STAT_QUOTA) return;

    // Budget metadata, directory entries and the temporary copy of the largest
    // file. Migration may be retried with files already in the new quota.
    std::uint64_t required = 2ull << 20;
    std::uint64_t largest = 0;
    for (const auto *folder : library_directories) {
        const auto root = legacy_nand_shaders / folder;
        if (!fs::exists(root, error)) {
            if (error) return;
            continue;
        }
        for (fs::recursive_directory_iterator it(root, error), end;
             !error && it != end; it.increment(error)) {
            const auto type = it->symlink_status(error);
            if (error) return;
            const auto size = fs::is_regular_file(type) ? it->file_size(error) : 0;
            if (error || (!fs::is_directory(type) && !fs::is_regular_file(type))) return;
            if (size > quota.quotaSize || required > quota.quotaSize - size) {
                OSReport("[shared-save] managed shader quota too small; using original library\n");
                return;
            }
            required += size;
            largest = std::max(largest, size);
        }
        if (error) return;
    }
    if (largest == 0 || required > quota.quotaSize || largest > quota.quotaSize - required) return;
    if (!preflight_shader_selections(legacy_nand_shaders) ||
        !copy_library(legacy_nand_shaders, "nand", managed_nand_shaders, "nand") ||
        !flush_volume()) return;

    const auto marker = legacy_nand_shaders / shader_migration_marker;
    const auto temporary = marker.string() + ".new";
    fs::create_directories(legacy_nand_shaders, error);
    if (error) return;
    File file(fopen(temporary.c_str(), "wb"), fclose);
    if (!file) return;
    const bool written = fprintf(file.get(), "%s\n", shader_migration_id) >= 0;
    if (fclose(file.release()) != 0 || !written || rename(temporary.c_str(), marker.c_str()) != 0 ||
        !flush_volume()) return;
    select_managed_nand_shaders();
    if (nand_shaders == &managed_nand_shaders)
        OSReport("[shared-save] using migrated NAND shader library\n");
}

bool erase_library(const fs::path &root, const std::string &device,
                   std::string_view category = {}) {
    // Remove selections before blobs so an interrupted cleanup can be retried.
    for (const auto *folder : {"shader-generations", "blobs", "cache"}) {
        std::error_code error;
        if (category == "generated" && std::string_view(folder) != "cache") continue;
        if (category == "builder" && std::string_view(folder) == "cache") continue;
        fs::remove_all(library_member(root, device, folder), error);
        if (error) return false;
    }
    return true;
}

void process_storage_request() {
    if (shared_client() < 0) return;
    const auto request = read_selection(storage_request());
    const auto action = field(request, "action");
    if (action.empty()) return;
    const auto source_name = field(request, "source");
    const auto destination_name = field(request, "destination");
    const auto source = library_root(source_name);
    const auto destination = library_root(destination_name);
    const auto finish = [](const char *message, bool retry = false) {
        OSReport("[shared-storage] %s\n", message);
        if (!publish_selection(storage_result(), {{"message", message}}, true) || !flush_volume()) return;
        if (!retry) {
            // Retire the fallback first. If power is lost after removing the
            // active request, the fallback must not replay an older operation.
            if ((remove((storage_request().string() + ".previous").c_str()) == 0 || errno == ENOENT) &&
                flush_volume() && (remove(storage_request().c_str()) == 0 || errno == ENOENT))
                flush_volume();
        }
    };
    if (action == "reset") {
        for (const auto &name : {"config.json", "config.json.previous", "config.json.new",
                                 "multiplayer-room.txt", "multiplayer-room.txt.bak", "multiplayer-room.txt.tmp"}) {
            if (remove((nand_configs() / name).c_str()) != 0 && errno != ENOENT) {
                finish("Could not reset shared settings.", true);
                return;
            }
        }
        finish("Shared NAND settings reset. SD overrides still apply.");
    } else if (source.empty()) {
        finish("Source unavailable. Reconnect it and try again.");
    } else if (action == "clear-generated" || action == "clear-builder") {
        const bool generated = action == "clear-generated";
        const bool cleared = erase_library(source, source_name, generated ? "generated" : "builder") &&
                             flush_library(source_name, source);
        finish(cleared ? (generated ? "Wii U shader cache cleared." : "Builder shader library cleared.")
                       : "Could not clear the selected shaders.", !cleared);
    } else if (action == "move") {
        if (destination.empty() || source == destination) {
            finish("Destination unavailable. Move canceled.");
            return;
        }
        const auto written = field(request, "written_at");
        if (!utc_timestamp(written)) {
            finish("Invalid storage request. Source kept.");
            return;
        }
        const auto previous = read_selection(storage_config());
        auto selected = valid_config(previous) ? previous : Json{{"format", 1}};
        const bool switched = field(selected, "shader_storage") == destination_name &&
                              field(selected, "written_at") == written;
        const auto label = destination_name == "usb" ? "USB" : destination_name == "sd" ? "SD card" : "NAND";
        const auto override_path = sd / "config.json";
        const auto completed_with_retry = std::string(label) + " is now the default. Source cleanup will retry.";
        const auto source_kept = std::string(label) + " is now the default. Some source files were kept.";
        if (switched && field(read_selection(storage_result()), "message") == completed_with_retry) {
            // Older builds left this request behind even after verifying and committing the destination.
            const auto override_config = read_selection(override_path);
            if (!valid_config(override_config) || field(override_config, "shader_storage") == destination_name) {
                finish(source_kept.c_str());
                return;
            }
        }
        // Check the complete source before writing the destination. On a
        // cleanup retry selections may already be gone, so verify the
        // remaining files as they are copied instead.
        if (!switched && !preflight_shader_selections(source)) {
            finish("Source shader library could not be verified. Source kept.");
            return;
        }
        // Also check any remaining source files after an interrupted cleanup.
        wiiu::note("shader storage: %s %s to %s", switched ? "verifying retry" : "copying",
                   source_name.c_str(), destination_name.c_str());
        if (!copy_library(source, source_name, destination, destination_name) ||
            !flush_library(destination_name, destination)) {
            finish("Move could not be verified. Source kept.");
            return;
        }
        selected["shader_storage"] = destination_name;
        selected["written_at"] = written;
        if (read_json(storage_config()) != selected) {
            if (!publish_selection(storage_config(), selected, true)) {
                finish("Could not save the destination choice. Source kept.", true);
                return;
            }
        }
        if (!flush_volume() || read_json(storage_config()) != selected) {
            finish("Could not confirm NAND settings. Source kept.", true);
            return;
        }
        auto override_config = read_selection(override_path);
        if (valid_config(override_config)) {
            if (field(override_config, "shader_storage") != destination_name) {
                override_config["shader_storage"] = destination_name;
                override_config["written_at"] = written;
            }
            if (read_json(override_path) != override_config &&
                !publish_selection(override_path, override_config, true)) {
                finish("Could not update SD storage selection. Source kept.", true);
                return;
            }
        }
        // Also flush on retry: an earlier attempt may have renamed the config
        // successfully and then failed to commit it to the SD card.
        if (valid_config(override_config) &&
            (!flush_volume("/vol/external01") || read_json(override_path) != override_config)) {
            finish("Could not confirm SD storage selection. Source kept.", true);
            return;
        }
        wiiu::note("shader storage: cleaning up %s after move", source_name.c_str());
        const bool cleaned = erase_library(source, source_name) && flush_library(source_name, source);
        const auto message = cleaned ? std::string(label) + " is now the default for shaders." : source_kept;
        finish(message.c_str());
    }
}

bool load_console_config(const std::vector<fs::path> &packages) {
    const auto destination = storage_config();
    const bool nand_ready = shared_client() >= 0;
    const auto saved = nand_ready ? read_selection(destination) : Json{};
    Json selected = valid_config(saved) ? saved : Json{};
    const auto consider = [&](const fs::path &path) {
        const auto candidate = read_json(path);
        if (valid_config(candidate) && field(candidate, "written_at") > field(selected, "written_at"))
            selected = candidate;
    };
    for (const auto &package : packages) consider(package / "config.json");
    const auto explicit_config = read_json(sd / "config.json");
    if (valid_config(explicit_config)) selected = explicit_config;
    bool persisted = true;
    if (selected != saved && !selected.is_null()) {
        if (nand_ready && publish_selection(destination, selected, true) && flush_volume()) {
            OSReport("[converter] persisted 3DS2U configs on NAND\n");
        } else {
            OSReport("[converter] could not persist 3DS2U configs on NAND\n");
            persisted = false;
        }
    } else if (valid_config(saved) && !valid_config(explicit_config)) {
        OSReport("[converter] loaded saved 3DS2U configs from NAND\n");
    }
    configured_device = field(selected, "shader_storage");
    if (configured_device == "usb") configured_device = "shared-usb";
    return persisted;
}

void prune_module_blobs(const Json &selection) {
    const auto retained = selection.dump();
    std::error_code error;
    for (fs::directory_iterator it(modules, error), end; !error && it != end; it.increment(error)) {
        const auto path = it->path();
        const auto hash = path.stem().string();
        if (path.extension() != ".rpl" || !hex_string(hash, 64) ||
            retained.find(hash) != std::string::npos) continue;
        if (remove(path.c_str()) == 0)
            OSReport("[converter] retired superseded replacement %s\n", path.filename().c_str());
    }
}

bool flush_remote_common(const fs::path &common_save) {
    const auto native = common_save.string().substr(3);  // remove the fs: device prefix
    int result;
    if (fsa_direct_flush_quota(native.c_str(), result)) return result == FS_ERROR_OK;
    const auto client = FSAAddClient(nullptr);
    if (client < 0) return false;
    const auto status = FSAFlushQuota(client, native.c_str());
    FSADelClient(client);
    return status == FS_ERROR_OK;
}

bool import_package(const fs::path &path, const std::string &installed_program) {
    auto manifest = read_json(path / "manifest.json");
    if (!manifest.is_object()) return false;
    const auto inputs = manifest.find("inputs");
    const auto title = inputs == manifest.end() ? std::string{} : program_id(*inputs);
    if (!configured_device.empty()) manifest["storage"] = configured_device;
    const auto device = field(manifest, "storage");
    const auto contract = field(manifest, "shader_contract");
    if (contract != CONVERTER_SHADER_CONTRACT) {
        OSReport("[converter] shader contract mismatch for %s\n", path.filename().c_str());
        return false;
    }
    if (!hex_string(title, 16) || !valid_manifest(manifest, title)) return false;
    const auto date = field(manifest, "built_at");
    if (manifest.contains("built_at") && !utc_timestamp(date)) return false;
    if (device != "sd" && device != "nand" && device != "shared-usb") {
        const bool installed = title == installed_program && matches_program(manifest, "fs:/vol/content");
        if (!installed && (device == "save" ||
            !matches_program(manifest, common / "converter-games" / title / "content"))) return false;
    }
    const auto target = selection(title, manifest.value("program_sha256", Json{}), device);
    if (target.empty()) return false;
    const auto state = read_selection(target);
    const auto current = state.find("current");
    const bool working = current != state.end() && !resolve(*current, title).front().empty();
    const auto flush_target = [&] {
        if (device == "nand") return flush_volume();
        if (device == "sd") return flush_volume("/vol/external01");
        if (device == "shared-usb") {
            const auto root = target.parent_path().parent_path().parent_path().parent_path();
            return flush_library("usb", root);
        }
        save_flush(true);
        return true;
    };
    const auto confirm_selection = [&](const Json &expected) {
        if (!flush_target() || read_json(target) != expected || resolve(manifest, title).front().empty()) return false;
        const auto hashes = manifest.value("program_sha256", Json{});
        const auto code = field(hashes, "code.bin");
        const auto exheader = field(hashes, "exheader.bin");
        const auto receipt = sd / "shader-receipts" / title / code / (exheader + ".json");
        const Json evidence{{"format", 1}, {"package", path.filename().string()}, {"active", manifest}};
        if (read_json(receipt) == evidence) return true;
        return publish_selection(receipt, evidence, true) && flush_volume("/vol/external01") &&
               read_json(receipt) == evidence;
    };
    if (working && *current == manifest) {
        if (read_json(target) != state && !publish_selection(target, state, true)) return false;
        return confirm_selection(state);
    }
    if (working) {
        const auto current_date = field(*current, "built_at");
        if (utc_timestamp(current_date) &&
            (date < current_date || (date == current_date && manifest.dump() <= current->dump()))) {
            OSReport("[converter] ignoring older shader generation for %s\n", title.c_str());
            return true;
        }
    }
    if (resolve(manifest, title, &path).front().empty()) return false;
    save_flush(true);
    Json previous;
    if (working) {
        previous = *current;
    } else if (const auto prior = state.find("previous"); prior != state.end()) {
        previous = *prior;
    }
    const Json updated{{"current", manifest}, {"previous", previous}};
    return publish_selection(target, updated, true) && confirm_selection(updated);
}
}  // namespace

void stage_remote_launcher_modules(std::uint64_t running_title) {
    const auto inbox = sd / "inbox";
    std::error_code error;
    for (fs::directory_iterator it(inbox, error), end; !error && it != end; it.increment(error)) {
        const auto name = it->path().filename().string();
        if ((!name.starts_with("module-000500001D") && !name.starts_with("module-000500001E")) || name.size() <= 24 || name[23] != '-' ||
            name.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_") != std::string::npos)
            continue;
        const auto native = name.substr(7, 16);
        if (native.find_first_not_of("0123456789ABCDEF") != std::string::npos || !native.ends_with("00")) continue;
        const auto title = std::strtoull(native.c_str(), nullptr, 16);
        if (title == running_title) continue;
        char low_id[9], guest[17];
        snprintf(low_id, sizeof low_id, "%08x", static_cast<unsigned>(title));
        const auto new_3ds_bits = (title & 0xff000000ull) == 0x1e000000ull ? 0x0f000000ull : 0;
        snprintf(guest, sizeof guest, "%016llx", 0x0004000000000000ull | new_3ds_bits | (title & 0x00ffff00ull));
        const auto manifest = read_json(it->path() / "manifest.json");
        if (!manifest.is_object() || manifest.value("format", Json{}) != 1 ||
            manifest.value("module_abi", Json{}) != 1 || field(manifest, "kind") != "module" ||
            field(manifest, "library_namespace") != namespace_id || field(manifest, "base_title_id") != native ||
            field(manifest, "execution_mode") != "classic" || !utc_timestamp(field(manifest, "built_at")) ||
            program_id(manifest.value("inputs", Json{})) != guest) continue;

        const int mcp = MCP_Open();
        if (mcp < 0) continue;
        alignas(0x40) MCPTitleListType info{};
        const int found = MCP_GetTitleInfo(mcp, title, &info);
        MCP_Close(mcp);
        if (found < 0 || info.titleId != title) continue;
        const std::string_view device(info.indexedDevice, strnlen(info.indexedDevice, sizeof info.indexedDevice));
        const std::string installed(info.path, strnlen(info.path, sizeof info.path));
        const auto title_suffix = std::string("/usr/title/00050000/") + low_id;
        std::string volume;
        if (device.starts_with("mlc") || device.starts_with("nand")) {
            volume = "/vol/storage_mlc01";
        } else if (device.starts_with("usb")) {
            for (const char *candidate : {"/vol/storage_usb01", "/vol/storage_usb02"}) {
                if (installed == candidate + title_suffix) {
                    volume = candidate;
                    break;
                }
            }
        }
        if (volume.empty() || installed != volume + title_suffix) continue;
        const auto base = fs::path("fs:" + installed) / "content";
        const auto identity = field(manifest, "base_identity");
        const auto built_at = field(manifest, "base_built_at");
        if (!hex_string(identity, 64) || !utc_timestamp(built_at) ||
            base_marker(base, "3dii-base-id.txt") != identity ||
            base_marker(base, "3dii-base-built-at.txt") != built_at) continue;
        std::error_code local;
        if (!fs::is_regular_file(base / "converter-factory.rpl", local) ||
            !matches_program(manifest, base)) continue;

        const auto files = manifest.value("files", Json{});
        if (!files.is_object()) continue;
        const auto payload = files.value("module.rpl", Json{});
        if (!payload.is_object()) continue;
        const auto size = payload.value("size", Json{});
        const auto hash = field(payload, "sha256");
        if (!size.is_number_unsigned() || size == 0 || size > (64u << 20) || !hex_string(hash, 64)) continue;

        char path[256] = "fs:";
        const bool located = shared_save_path(title, "converter-modules", path + 3, sizeof path - 3);
        const auto expected_save = "fs:" + volume + "/usr/save/00050000/" + low_id + "/user/common/converter-modules";
        if (!located || std::string_view(path, strnlen(path, sizeof path)) != expected_save) {
            OSReport("[converter] deferred replacement for %s: the target save is not accessible on its install device\n",
                     native.c_str());
            continue;
        }
        const fs::path target(path);
        if (!fs::is_directory(target.parent_path(), local)) continue;
        const auto installed_state = read_json(target / "selection.json");
        if (installed_state.is_object()) {
            const auto current = installed_state.value("current", Json{});
            if (current == manifest ||
                (field(current, "base_identity") == identity && field(current, "base_built_at") == built_at &&
                 field(current, "built_at") > field(manifest, "built_at"))) continue;
        }
        const auto destination = target / "inbox" / name;
        if (read_json(destination / "manifest.json") == manifest &&
            digest(destination / "module.rpl", size.get<std::uint64_t>()) == hash) {
            flush_remote_common(target.parent_path());
            continue;
        }
        fs::create_directories(destination, local);
        if (local || !publish_blob(it->path() / "module.rpl", destination / "module.rpl", hash, size.get<std::uint64_t>()) ||
            !publish_selection(destination / "manifest.json", manifest)) continue;
        if (!flush_remote_common(target.parent_path())) {
            OSReport("[converter] target save flush failed for %s; SD replacement retained\n", native.c_str());
            continue;
        }
        OSReport("[converter] staged remote replacement for %s in its common save\n", native.c_str());
    }
}

std::array<std::string, 3> launcher_modules(std::uint64_t title, std::uint64_t program, const std::string &content) {
#ifdef RECOMP_RESUMABLE
    return {};
#else
    const auto base = fs::path(content);
    std::error_code error;
    if (!fs::is_regular_file(base / "converter-factory.rpl", error)) return {};
    const auto identity = base_marker(base, "3dii-base-id.txt");
    const auto built_at = base_marker(base, "3dii-base-built-at.txt");
    if (!hex_string(identity, 64) || !utc_timestamp(built_at)) return {};
    char native[17], guest[17];
    snprintf(native, sizeof native, "%016llX", static_cast<unsigned long long>(title));
    snprintf(guest, sizeof guest, "%016llx", static_cast<unsigned long long>(program));
    const auto compatible = [&](const Json &manifest) {
        return manifest.is_object() && manifest.value("format", Json{}) == 1 &&
            manifest.value("module_abi", Json{}) == 1 && field(manifest, "kind") == "module" &&
            field(manifest, "library_namespace") == namespace_id && field(manifest, "base_title_id") == native &&
            field(manifest, "base_identity") == identity && field(manifest, "base_built_at") == built_at &&
            field(manifest, "execution_mode") == "classic" &&
            program_id(manifest.value("inputs", Json{})) == guest;
    };
    const auto payload = [](const Json &manifest) -> Json {
        const auto files = manifest.value("files", Json{});
        return files.is_object() ? files.value("module.rpl", Json{}) : Json{};
    };
    const auto valid_payload = [](const Json &file) {
        if (!file.is_object()) return false;
        const auto size = file.value("size", Json{});
        return size.is_number_unsigned() && size != 0 && size <= (64u << 20) &&
            hex_string(field(file, "sha256"), 64);
    };
    std::array<std::string, 3> paths;
    const auto state = read_selection(module_selection);
    const auto trial = read_json(module_trial);
    const auto hashes = program_hashes(base);
    if (!hashes.is_object()) return paths;
    if (state.is_object()) {
        retired_selection = state;
        for (const char *slot : {"current", "previous"}) {
            const auto manifest = state.value(slot, Json{});
            if (!manifest.is_object() || compatible(manifest) || field(manifest, "base_title_id") != native ||
                field(manifest, "library_namespace") != namespace_id) continue;
            const auto date = field(manifest, "built_at");
            const auto file = payload(manifest);
            if (!utc_timestamp(date) || date >= built_at || !valid_payload(file)) continue;
            retired_selection[slot] = nullptr;
            has_retired_modules = true;
        }
    }
    std::string selected_date, selected_hash;
    for (size_t i = 1; i < paths.size(); ++i) {
        if (!state.is_object()) break;
        const auto manifest = state.value(i == 1 ? "current" : "previous", Json{});
        if (!compatible(manifest) || manifest.value("program_sha256", Json{}) != hashes) continue;
        const auto file = payload(manifest);
        if (!valid_payload(file)) continue;
        const auto hash = field(file, "sha256");
        const auto path = modules / (hash + ".rpl");
        if (digest(path, file["size"].get<std::uint64_t>()) != hash) continue;
        paths[i] = path.string();
        if (prior_module.is_null()) {
            prior_module = manifest;
            selected_date = field(manifest, "built_at");
            selected_hash = hash;
        }
    }
    const std::string prefix = std::string("module-") + native + "-";
    fs::path selected;
    Json selected_manifest;
    std::uint64_t selected_size = 0;
    for (const auto &inbox : {modules / "inbox", sd / "inbox"}) {
        std::error_code scan;
        for (fs::directory_iterator it(inbox, scan), end; !scan && it != end; it.increment(scan)) {
            if (!it->path().filename().string().starts_with(prefix)) continue;
            const auto manifest = read_json(it->path() / "manifest.json");
            if (!compatible(manifest) || manifest == trial || manifest.value("program_sha256", Json{}) != hashes) continue;
            const auto date = field(manifest, "built_at");
            if (!utc_timestamp(date) || date < selected_date) continue;
            const auto file = payload(manifest);
            if (!valid_payload(file)) continue;
            const auto size = file["size"].get<std::uint64_t>();
            const auto hash = field(file, "sha256");
            if (date == selected_date && hash <= selected_hash) continue;
            const auto source = it->path() / "module.rpl";
            if (digest(source, size) != hash) continue;
            selected = source;
            selected_manifest = manifest;
            selected_date = date;
            selected_hash = hash;
            selected_size = size;
        }
    }
    if (selected.empty()) return paths;
    const auto candidate = modules / (selected_hash + ".rpl");
    fs::create_directories(modules, error);
    if (error || !publish_blob(selected, candidate, selected_hash, selected_size) ||
        !publish_selection(module_trial, selected_manifest)) return paths;
    save_flush(true);
    pending_module = std::move(selected_manifest);
    if (selected.parent_path().parent_path() == modules / "inbox")
        pending_saved_package = selected.parent_path();
    paths[0] = candidate.string();
    return paths;
#endif
}

void reject_launcher_module() {
    pending_module = {};
}

void launcher_module_presented() {
    module_presented.store(true, std::memory_order_release);
}

void launcher_factory_bound() {
    factory_bound = true;
}

void confirm_launcher_module() {
    if (!module_presented.load(std::memory_order_acquire)) return;
    if (factory_bound && has_retired_modules) {
        if (publish_selection(module_selection, retired_selection, true)) {
            save_flush(true);
            prune_module_blobs(retired_selection);
            save_flush(true);
        }
        has_retired_modules = false;
    }
    if (pending_module.is_null()) return;
    const Json selection = {{"current", pending_module}, {"previous", prior_module}};
    const bool published = publish_selection(module_selection, selection, true);
    if (published) {
        save_flush(true);
        remove(module_trial.c_str());
        prune_module_blobs(selection);
        if (!pending_saved_package.empty()) {
            remove((pending_saved_package / "manifest.json").c_str());
            remove((pending_saved_package / "module.rpl").c_str());
            std::error_code error;
            fs::remove(pending_saved_package, error);
        }
        save_flush(true);
    }
    LOG("[converter] replacement activation %s\n", published ? "saved" : "could not be saved");
    OSReport("[converter] replacement activation %s\n", published ? "saved" : "could not be saved");
    pending_module = {};
}

const char *managed_network_config_directory() {
    const auto *current = active_configs.load();
    return current == &legacy_configs ? nullptr : current->c_str();
}

bool flush_managed_network_config() { return flush_volume(); }

std::string launcher_shader_cache_root() {
    if (configured_device == "nand" || configured_device == "shared-usb") {
        const auto root = storage_root(configured_device).string();
        return root.empty() ? root : root.substr(sizeof("3dsu:") - 1);
    }
    return "/vol/external01/3DS2U";
}

std::string shared_shader_device() {
    if (configured_device == "shared-usb") return "usb";
    if (library_device(configured_device)) return configured_device;
    return {};
}

bool shared_storage_available(const std::string &device) {
    return !library_root(device).empty();
}

std::string shared_storage_usage(const std::string &device) {
    const auto root = library_root(device);
    if (root.empty()) return "Device unavailable";
    std::uint64_t builder = 0, generated = 0;
    for (const auto *folder : library_directories) {
        const auto path = library_member(root, device, folder);
        std::error_code error;
        const bool exists = fs::exists(path, error);
        if (error) return "Size unavailable";
        if (!exists) continue;
        auto &bytes = std::string_view(folder) == "cache" ? generated : builder;
        for (fs::recursive_directory_iterator it(path, error), end; !error && it != end; it.increment(error)) {
            if (fs::is_regular_file(it->symlink_status(error))) {
                const auto size = it->file_size(error);
                if (!error) bytes += size;
            }
            if (error) break;
        }
        if (error) return "Size unavailable";
    }
    char usage[100];
    std::snprintf(usage, sizeof usage, "Builder %.1f MiB   |   Wii U cache %.1f MiB",
                  double(builder) / 1048576, double(generated) / 1048576);
    return usage;
}

std::string shared_storage_status() {
    if (shared_client() < 0) return "Shared storage unavailable.";
    if (!field(read_selection(storage_request()), "action").empty()) return "A storage operation is pending.";
    return field(read_selection(storage_result()), "message");
}

bool request_shared_storage(const std::string &action, const std::string &source, const std::string &destination) {
    if (shared_client() < 0 || !field(read_selection(storage_request()), "action").empty()) return false;
    if (action != "reset" && (!library_device(source) || library_root(source).empty())) return false;
    if (action == "move" && (!library_device(destination) || destination == source || library_root(destination).empty()))
        return false;
    if (action != "move" && action != "clear-generated" && action != "clear-builder" && action != "reset") return false;
    const auto written = storage_timestamp();
    return utc_timestamp(written) &&
           publish_selection(storage_request(), {{"action", action}, {"source", source},
                                               {"destination", destination}, {"written_at", written}}) &&
           flush_volume();
}

static std::vector<fs::path> shader_inbox_packages() {
    std::vector<fs::path> packages;
    std::error_code scan_error;
    for (fs::directory_iterator it(sd / "inbox", scan_error), end;
         !scan_error && it != end; it.increment(scan_error)) {
        std::error_code type_error;
        if (it->path().filename().string().starts_with("shaders-") && it->is_directory(type_error))
            packages.push_back(it->path());
    }
    return packages;
}

void import_launcher_shaders(std::uint64_t installed_program) {
    char title[17];
    snprintf(title, sizeof title, "%016llx", static_cast<unsigned long long>(installed_program));
    std::error_code error;
    const auto inbox = sd / "inbox";
    auto packages = shader_inbox_packages();
    std::sort(packages.begin(), packages.end());
    wiiu::note("shader startup: registering shared saves");
    register_managed_save("3df3c703");
    register_managed_save("3df3c800");
    migrate_console_configs();
    select_managed_nand_shaders();
    wiiu::note("shader startup: checking pending storage requests");
    process_storage_request();
    wiiu::note("shader startup: reading configuration");
    const bool config_saved = load_console_config(packages);
    wiiu::note("shader startup: checking NAND library migration");
    migrate_nand_shaders();
    for (const auto &path : packages) {
        wiiu::note("shader startup: importing %s", path.filename().c_str());
        const bool imported = import_package(path, title);
        OSReport("[converter] shader import %s: %s\n", imported ? "accepted" : "rejected", path.filename().c_str());
        if (imported && config_saved) {
            fs::rename(path, inbox / (".imported-" + path.filename().string()), error);
            if (error) break;
        }
    }
}

std::array<std::string, 3> launcher_shader_files(std::uint64_t program_id, const std::string &content,
                                                 bool previous_only) {
    char title[17];
    snprintf(title, sizeof title, "%016llx", static_cast<unsigned long long>(program_id));
    const auto hashes = program_hashes(content);
    if (!hashes.is_object()) return {};
    std::vector<std::string> search;
    if (!configured_device.empty()) search.push_back(configured_device);
    for (const char *device : {"nand", "shared-usb", "", "sd", "legacy-sd"})
        if (configured_device != device) search.emplace_back(device);
    for (const auto &device : search) {
        const auto state = read_selection(selection(title, hashes, device));
        for (const char *slot : {"current", "previous"}) {
            if (previous_only && std::string_view(slot) == "current") continue;
            const auto manifest = state.find(slot);
            if (manifest == state.end() || !manifest->is_object() ||
                manifest->value("program_sha256", Json{}) != hashes) continue;
            auto selected = *manifest;
            if (device == "legacy-sd") selected["storage"] = device;
            const auto paths = resolve(selected, title);
            if (!paths.front().empty()) {
                OSReport("[converter] loading %s shared shaders for %s from %s\n", slot, title, field(*manifest, "storage").c_str());
                return paths;
            }
        }
    }
    if (!previous_only) {
        // A write failure on the selected device must not block first launch.
        // Read the newest intact, matching SD package without consuming it.
        std::array<std::string, 3> fallback;
        std::string newest;
        for (const auto &package : shader_inbox_packages()) {
            const auto manifest = read_json(package / "manifest.json");
            if (!manifest.is_object() || manifest.value("program_sha256", Json{}) != hashes) continue;
            const auto date = field(manifest, "built_at");
            if (!utc_timestamp(date) || date <= newest) continue;
            auto paths = resolve(manifest, title, &package, true);
            if (!paths.front().empty()) {
                fallback = std::move(paths);
                newest = date;
            }
        }
        if (!fallback.front().empty()) {
            OSReport("[converter] reading matching shaders directly from the SD inbox for %s\n", title);
            return fallback;
        }
    }
    return {};
}
}
#endif
