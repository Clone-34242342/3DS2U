// Grow the current WUP's own native save quota through nn_save, never by
// replacing a quota or moving its files. Homebrew directories remain unchanged.
// The CFW capability protocol is documented by wiiu-env/libmocha's
// Mocha_CheckAPIVersion / Mocha_UnlockFSClientEx. Only our private client is unlocked.
#include <coreinit/debug.h>
#include <coreinit/filesystem_fsa.h>
#include <coreinit/ios.h>
#include <coreinit/title.h>
#include <nn/save/save.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <malloc.h>
#include <memory>
#include <string>
#include <string_view>
#include <vector>
#include "rt.h"
#include "wiiu.h"
#include "quota_policy.h"
#include "version_table.h"
namespace wiiu {
bool unlock_private_fsa(int client) {
    if (client < 0) return false;
    alignas(64) u32 request[16]{};
    request[0] = 0xF8;
    const int mcp = IOS_Open("/dev/mcp", IOS_OPEN_READ);
    if (mcp < 0) return false;
    const int result = IOS_Ioctl(mcp, 100, request, 4, request, 8);
    IOS_Close(mcp);
    if (result || request[0] != 0xCAFEBABE || request[1] < 1) return false;
    memset(request, 0, sizeof request);
    return IOS_Ioctl(client, 0x28, request, sizeof request, request, sizeof request) == 0;
}

namespace {
struct FileScope { FileScope(){fs_begin(0xC011);} ~FileScope(){fs_end();} };
struct Client {
    FSAClientHandle fd=-1;
    bool unlocked=false;
    Client(){fd=FSAAddClient(nullptr);}
    ~Client(){if(fd>=0)FSADelClient(fd);}
    bool unlock(){
        if(unlocked)return true;
        if(fd<0)return false;
        unlocked=unlock_private_fsa(fd);
        return unlocked;
    }
};
struct Journal {char magic[8];u64 title;u64 target;u64 previous;u32 account;u32 reserved;};
constexpr const char *journal_path="/vol/save/common/.3dii-quota-request";
std::map<std::string,u64> available;
std::string strip_device(std::string path){if(path.compare(0,3,"fs:")==0)path.erase(0,3);return path;}
std::string quota_root(const std::string &path){
    if(path.compare(0,10,"/vol/save/") || path.find("/../")!=std::string::npos || path.find("/./")!=std::string::npos)return {};
    const size_t end=path.find('/',10);if(end==std::string::npos)return {};
    const auto name=path.substr(10,end-10);
    if(name!="common" && (name.size()!=8 || name.find_first_not_of("0123456789abcdefABCDEF")!=std::string::npos))return {};
    return path.substr(0,end);
}
bool read_file(Client &c,const std::string &path,std::string &data){
    // Callers hold the filesystem lock. Give the IOS read an entire aligned
    // region so the last cache line cannot overlap allocator metadata.
    alignas(64) static std::array<char,131072> buffer;
    FSAStat stat{};if(FSAGetStat(c.fd,path.c_str(),&stat) || stat.size>buffer.size())return false;
    FSAFileHandle f;bool ok=FSAOpenFileEx(c.fd,path.c_str(),"r",static_cast<FSMode>(0x660),FS_OPEN_FLAG_NONE,0,&f)==0;
    if(ok){ok=FSAReadFile(c.fd,buffer.data(),1,stat.size,f,0)==(int)stat.size;ok=FSACloseFile(c.fd,f)==0 && ok;}
    if(ok)data.assign(buffer.data(),stat.size);
    return ok;
}
bool write_at(Client &c,const std::string &path,const void *data,u32 bytes,u32 offset,bool create){
    alignas(64) std::array<char,64> buffer{};
    static_assert(sizeof(Journal) <= 64);
    if(bytes>buffer.size())return false;
    memcpy(buffer.data(),data,bytes);FSAFileHandle f;bool ok=FSAOpenFileEx(c.fd,path.c_str(),create?"w":"r+",static_cast<FSMode>(0x660),FS_OPEN_FLAG_NONE,0,&f)==0;
    if(ok){if(offset)ok=FSASetPosFile(c.fd,f,offset)==0;if(ok)ok=FSAWriteFile(c.fd,buffer.data(),1,bytes,f,0)==(int)bytes;ok=FSACloseFile(c.fd,f)==0 && ok;}
    return ok;
}
bool field(std::string_view xml,std::string_view tag,size_t &at,u64 &value){
    at=xml.find(tag);if(at==std::string_view::npos)return false;
    at=xml.find('>',at);if(at==std::string::npos)return false;++at;
    if(at+16>=xml.size() || xml[at+16]!='<' || xml.substr(at,16).find_first_not_of("0123456789abcdefABCDEF")!=std::string::npos)return false;
    const char *const end=xml.data()+at+16;
    const auto parsed=std::from_chars(xml.data()+at,end,value,16);
    return parsed.ec==std::errc{} && parsed.ptr==end;
}
bool own_metadata(Client &c,u64 title,std::string &path,std::string &volume,std::string &xml){
    const unsigned prefix=(title>>24)&255;
    if((title>>32)!=0x00050000 || (prefix!=0x3d && prefix!=0x1d && prefix!=0x1e))return false;
    char tail[128];snprintf(tail,sizeof tail,"/usr/title/%08x/%08x/meta/meta.xml",(u32)(title>>32),(u32)title);
    for(const char *v:{"/vol/storage_usb01","/vol/storage_mlc01"}){
        std::string candidate=std::string(v)+tail;
        if(!read_file(c,candidate,xml))continue;
        size_t at;u64 id;if(!field(xml,"<title_id ",at,id) || id!=title)return false;
        path=candidate;volume=v;return true;
    }
    return false;
}

bool check_account_quotas(Client &c, const std::string &volume, u64 title, u64 declared) {
    char relative[64];
    snprintf(relative, sizeof relative, "/usr/save/%08x/%08x/user", (u32)(title >> 32), (u32)title);
    const auto accounts = volume + relative;
    FSADirectoryHandle directory;
    if (FSAOpenDir(c.fd, accounts.c_str(), &directory) != FS_ERROR_OK) return false;
    bool safe = true;
    FSADirectoryEntry entry{};
    FSError status;
    while ((status = FSAReadDir(c.fd, directory, &entry)) == FS_ERROR_OK) {
        const std::string_view name(entry.name, strnlen(entry.name, sizeof entry.name));
        if (name.size() != 8 || name.find_first_not_of("0123456789abcdefABCDEF") != std::string_view::npos)
            continue;
        const auto path = accounts + "/" + std::string(name);
        FSAStat quota{};
        if (FSAGetStat(c.fd, path.c_str(), &quota) != FS_ERROR_OK ||
            ((quota.flags & FS_STAT_QUOTA) == FS_STAT_QUOTA && quota.quotaSize > declared)) {
            OSReport("[save-quota] deferred: account %s has an unreadable or larger allocation\n", entry.name);
            safe = false;
            break;
        }
    }
    const bool closed = FSACloseDir(c.fd, directory) == FS_ERROR_OK;
    return safe && status == FS_ERROR_END_OF_DIR && closed;
}

bool apply(Client &c,const Journal &j){
    if(j.title!=OSGetTitleID() || j.account>1 || !j.target || j.target>quota_policy::maximum || j.target%quota_policy::unit)return false;
    if(j.account){
        const auto current=strip_device(save_account_dir());
        char expected[32];snprintf(expected,sizeof expected,"/vol/save/%08x",j.reserved);
        if(current!=expected)return false;
    }else if(j.reserved)return false;
    std::string meta,volume,xml;if(!own_metadata(c,j.title,meta,volume,xml))return false;
    size_t offset;u64 declared;const char *tag=j.account?"<account_save_size ":"<common_save_size ";
    if(!field(xml,tag,offset,declared) || declared>quota_policy::maximum)return false;
    const std::string root = j.account ? strip_device(save_account_dir()) : "/vol/save/common";
    FSAStat mounted{};
    if(FSAGetStat(c.fd,root.c_str(),&mounted) ||
        (mounted.flags & FS_STAT_QUOTA) != FS_STAT_QUOTA || mounted.quotaSize > quota_policy::maximum) return false;
    // Fixed-width hexadecimal update keeps the title XML present and well-formed.
    // The durable save journal records the full intended value for retry after interruption.
    const u64 target=j.target;
    // A newer full install may already declare more space than this journal.
    // Keep that declaration and let nn_save bring the mounted quota up to it.
    const u64 desired=std::max({target,declared,mounted.quotaSize});
    char digits[17],before[17];
    snprintf(digits,sizeof digits,"%016llX",(unsigned long long)desired);
    snprintf(before,sizeof before,"%016llX",(unsigned long long)j.previous);
    // A torn field write may contain a mixture of old/new digits. Repair only
    // that known transition; leave unrelated metadata changes for investigation.
    char actual[17];snprintf(actual,sizeof actual,"%016llX",(unsigned long long)declared);
    if(declared<desired){
        char requested[17];
        snprintf(requested,sizeof requested,"%016llX",(unsigned long long)target);
        // A full reinstall can replace the metadata with its original quota.
        // The mounted quota is authoritative when that declaration is lower.
        if(declared<target && declared>=mounted.quotaSize){
            for(size_t i=0;i<16;++i)
                if(actual[i]!=before[i] && actual[i]!=requested[i] && actual[i]!=digits[i])return false;
        }
        if(!write_at(c,meta,digits,16,(u32)offset,false) || FSAFlushVolume(c.fd,volume.c_str()))return false;
        std::string verify;if(!read_file(c,meta,verify) || std::string_view(verify).substr(offset,16)!=digits)return false;
    }
    const std::string other_root = j.account ? "/vol/save/common" : strip_device(save_account_dir());
    const char *other_tag = j.account ? "<common_save_size " : "<account_save_size ";
    FSAStat other{};
    size_t other_offset;
    u64 other_declared;
    if (other_root.empty() || FSAGetStat(c.fd, other_root.c_str(), &other) ||
        !field(xml, other_tag, other_offset, other_declared) ||
        ((other.flags & FS_STAT_QUOTA) == FS_STAT_QUOTA && other.quotaSize > other_declared)) {
        OSReport("[save-quota] deferred native update: the other mounted quota does not match title metadata\n");
        return false;
    }
    // ACP checks title-wide metadata even when we are growing one account.
    // Never enter it if another profile on this volume already exceeds it.
    char save_meta_relative[64];
    snprintf(save_meta_relative, sizeof save_meta_relative, "/usr/save/%08x/%08x/meta/meta.xml",
             (u32)(j.title >> 32), (u32)j.title);
    std::string save_metadata;
    size_t save_id_offset, save_account_offset, save_common_offset;
    u64 save_title, save_account, save_common;
    if (!read_file(c, volume + save_meta_relative, save_metadata) ||
        !field(save_metadata, "<title_id ", save_id_offset, save_title) || save_title != j.title ||
        !field(save_metadata, "<account_save_size ", save_account_offset, save_account) ||
        !field(save_metadata, "<common_save_size ", save_common_offset, save_common) ||
        save_account > quota_policy::maximum || save_common > quota_policy::maximum) {
        OSReport("[save-quota] deferred native update: could not verify the save metadata copy\n");
        return false;
    }
    const u64 live_account = j.account ? mounted.quotaSize : other.quotaSize;
    const u64 live_common = j.account ? other.quotaSize : mounted.quotaSize;
    if ((j.account && save_common < live_common) || (!j.account && save_account < live_account)) {
        OSReport("[save-quota] deferred native update: the other save metadata understates its mounted quota\n");
        return false;
    }
    if (!check_account_quotas(c, volume, j.title, j.account ? desired : std::min(save_account, other_declared))) return false;
    // Both manifests are consulted during recovery on USB. Keep the staged
    // declaration monotonic and retain the journal until the live quota agrees.
    const u64 save_declared = j.account ? save_account : save_common;
    const auto save_offset = j.account ? save_account_offset : save_common_offset;
    if (save_declared > desired) {
        OSReport("[save-quota] deferred native update: the save declares a larger quota than this request\n");
        return false;
    }
    if (save_declared < desired) {
        const std::string save_path = volume + save_meta_relative;
        if (!write_at(c, save_path, digits, 16, (u32)save_offset, false) ||
            FSAFlushVolume(c.fd, volume.c_str())) return false;
        std::string verify;
        if (!read_file(c, save_path, verify) ||
            std::string_view(verify).substr(save_offset, 16) != digits) return false;
        OSReport("[save-quota] staged save metadata for %llu bytes\n", (unsigned long long)desired);
    }
    if (mounted.quotaSize >= desired) return true;
    int needed=-1;uint64_t space=~uint64_t{};
    const int checked=SAVECheckSaveDirRequiredUpdate(&needed,&space);
    OSReport("[save-quota] native check=%d needed=%d temporary-space=%llu target=%llu\n",checked,needed,(unsigned long long)space,(unsigned long long)desired);
    // Treat missing or unimplemented output as a failed check.
    if(checked || needed<0 || needed>1)return false;
    if(needed){
        const int result=SAVEUpdateSaveDir();
        OSReport("[save-quota] native update=%d\n",result);
        if(result)return false;
    }
    FSAStat after{};
    return FSAGetStat(c.fd,root.c_str(),&after)==0 && after.quotaSize>=desired;
}
bool recover(Client &c){
    FSAStat status{};const int stat=FSAGetStat(c.fd,journal_path,&status);
    if(stat==FS_ERROR_NOT_FOUND)return true;
    if(stat)return false;
    std::string bytes;if(!read_file(c,journal_path,bytes) || bytes.size()!=sizeof(Journal))return false;
    Journal j;memcpy(&j,bytes.data(),sizeof j);
    if(memcmp(j.magic,"3DQUOTA",8) || !apply(c,j))return false;
    if(FSARemove(c.fd,journal_path) || FSAFlushQuota(c.fd,"/vol/save/common"))return false;
    available.clear();return true;
}
}
bool ensure_save_capacity(const std::string &file,u64 incoming){
    const auto path=strip_device(file),root=quota_root(path);
    if(root.empty())return true; // SD-backed Homebrew is not native title-quota storage.
    FileScope serial;
    auto found=available.find(root);
    if(found!=available.end() && found->second>=incoming){found->second-=incoming;return true;}
    Client c;if(c.fd<0)return false;
    FSAStat status{};int result=FSAGetStat(c.fd,root.c_str(),&status);
    if(!result && (status.flags&FS_STAT_QUOTA)!=FS_STAT_QUOTA){available[root]=~u64{};return true;}
    if(!c.unlock()){OSReport("[save-quota] CFW filesystem access unavailable; no quota metadata changed\n");return false;}
    const bool recovered = recover(c);
    if(FSAGetStat(c.fd,root.c_str(),&status))return false;
    if((status.flags&FS_STAT_QUOTA)!=FS_STAT_QUOTA){available[root]=~u64{};return true;}
    uint64_t free=0;if(FSAGetFreeSpaceSize(c.fd,root.c_str(),&free))return false;
    FSAStat old{};u64 old_size=FSAGetStat(c.fd,path.c_str(),&old)==0?old.size:0;
    const u64 target=quota_policy::required(status.quotaSize,free,old_size,incoming);
    if(!target)return false;
    const u64 extra=incoming>old_size?incoming-old_size:0;
    // A pending resize is only a dependency for writes that cannot fit.
    // Keep the existing journal instead of replacing it with another request.
    if (!recovered) return extra <= free;
    if(target==status.quotaSize){available[root]=free>=extra+quota_policy::headroom?free-extra-quota_policy::headroom:0;return true;}
    Journal j{};memcpy(j.magic,"3DQUOTA",8);j.title=OSGetTitleID();j.target=target;j.account=root!="/vol/save/common";
    if(j.account)j.reserved=strtoul(root.substr(10).c_str(),nullptr,16);
    std::string meta,volume,xml;size_t offset;
    if(!own_metadata(c,j.title,meta,volume,xml) || !field(xml,j.account?"<account_save_size ":"<common_save_size ",offset,j.previous))return false;
    if(j.previous>quota_policy::maximum)return false;
    j.target=std::max(target,j.previous);
    OSReport("[save-quota] grow %s: old=%llu free=%llu incoming=%llu target=%llu\n",root.c_str(),(unsigned long long)status.quotaSize,(unsigned long long)free,(unsigned long long)incoming,(unsigned long long)target);
    if(!write_at(c,journal_path,&j,sizeof j,0,true) || FSAFlushQuota(c.fd,"/vol/save/common"))return false;
    if(!apply(c,j))return false;
    FSAStat after{};if(FSAGetStat(c.fd,root.c_str(),&after) || after.quotaSize<target)return false;
    if(FSARemove(c.fd,journal_path) || FSAFlushQuota(c.fd,"/vol/save/common"))return false;
    available.clear();return true;
}
}

void wiiu::clear_own_update_requirement() {
    const auto title = OSGetTitleID();
    if ((title & 0xffffffffff0000ffULL) != 0x000500001d000000ULL) return;
    Client client;
    if (!client.unlock()) return;

    constexpr const char* paths[] = {
        "/vol/system_slc/security/versions.bin",
        "/vol/storage_slc01/sys/security/versions.bin",
    };
    FSAFileHandle file;
    const char* opened = nullptr;
    for (const auto* path : paths) {
        if (FSAOpenFileEx(client.fd, path, "r+", FSMode(0), FS_OPEN_FLAG_NONE, 0, &file) >= 0) {
            opened = path;
            break;
        }
    }
    if (!opened) return;
    struct Close {
        FSAClientHandle client;
        FSAFileHandle file;
        ~Close() { FSACloseFile(client, file); }
    } close{client.fd, file};

    constexpr size_t chunk_size = 65536;
    struct Free { void operator()(void* ptr) const { std::free(ptr); } };
    std::unique_ptr<void, Free> chunk(memalign(64, chunk_size));
    FSAStat stat{};
    if (!chunk || FSAGetStatFile(client.fd, file, &stat) < 0 || stat.size != versions::table_size)
        return;
    versions::Bytes bytes(versions::table_size);
    for (size_t offset = 0; offset < bytes.size(); offset += chunk_size) {
        const size_t size = std::min(chunk_size, bytes.size() - offset);
        if (FSAReadFileWithPos(client.fd, chunk.get(), 1, size, offset, file, 0) != int(size)) return;
        std::memcpy(bytes.data() + offset, chunk.get(), size);
    }

    std::vector<versions::Edit> edits;
    if (!versions::plan(bytes, {{title, 0}}, edits) || edits.empty()) return;
    auto* word = static_cast<uint8_t*>(chunk.get());
    for (const auto& edit : edits) {
        const auto row = edit.offset - 12;
        if (FSAReadFileWithPos(client.fd, word, 1, 16, row, file, 0) != 16 ||
            std::memcmp(word, bytes.data() + row, 16) != 0) {
            OSReport("[version-reset] title record changed before write\n");
            return;
        }
        word[0] = word[1] = 0;
        if (FSAWriteFileWithPos(client.fd, word, 1, 2, edit.offset, file, 0) != 2 ||
            FSAFlushFile(client.fd, file) < 0 ||
            FSAReadFileWithPos(client.fd, word, 1, 2, edit.offset, file, 0) != 2 ||
            word[0] || word[1]) {
            OSReport("[version-reset] write or readback failed for %016llx\n",
                     static_cast<unsigned long long>(edit.title));
            return;
        }
        OSReport("[version-reset] %016llx: %u -> 0, NAND readback verified\n",
                 static_cast<unsigned long long>(edit.title), unsigned(edit.before));
    }
}
