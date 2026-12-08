#pragma once

#if defined(RECOMP_MODULES) || defined(RECOMP_SD_SHADERS)
#include <array>
#include <cstdint>
#include <string>

namespace wiiu {
std::string launcher_shader_cache_root();
const char *managed_network_config_directory();
bool flush_managed_network_config();
std::string shared_shader_device();
std::string shared_storage_status();
bool shared_storage_available(const std::string &device);
std::string shared_storage_usage(const std::string &device);
bool request_shared_storage(const std::string &action, const std::string &source, const std::string &destination);
void import_launcher_shaders(std::uint64_t installed_program);
void stage_remote_launcher_modules(std::uint64_t running_title);
std::array<std::string, 3> launcher_modules(std::uint64_t title, std::uint64_t program, const std::string &content);
void reject_launcher_module();
void launcher_module_presented();
void launcher_factory_bound();
void confirm_launcher_module();
std::array<std::string, 3> launcher_shader_files(std::uint64_t title, const std::string &content,
                                                 bool previous_only = false);
}
#endif
