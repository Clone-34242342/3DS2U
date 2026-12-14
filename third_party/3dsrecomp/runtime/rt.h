// Shared runtime declarations.
#pragma once
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#include "cpu.h"
#ifdef __WIIU__
#include "../../../port/wiiu/vram_write_tracking.h"
#endif

void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
[[noreturn]] void rt_fatal(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define LOG(...) rt_log(__VA_ARGS__)
#define FATAL(...) rt_fatal(__VA_ARGS__)
// Also write the log to a file (truncated; the previous run's log is kept as <path>.prev).
void rt_log_open(const std::string &path);
// Called with the message before a fatal error exits (the frontend shows it in a dialog).
extern void (*g_fatal_hook)(const char *msg);
extern std::string g_save_base;  // save/ (or Application Support/3dsrecomp in an app bundle)
extern int g_verbose;
extern u64 g_frame;  // VBlanks since boot (for logs)
#define VLOG(...) do { if (g_verbose) rt_log(__VA_ARGS__); } while (0)
// A game is built without what only measures it: the clock reads and counts behind the five-second lines on the log, those lines, and
// the PC's way in over the network (the user, 2026-11-11: nothing in a game that is only there to measure it). The checks in Cemu and
// the PC build are built with RECOMP_MEASURE and have all of it.
#ifdef RECOMP_MEASURE
constexpr bool kMeasure = true;
#else
constexpr bool kMeasure = false;
#endif

#ifdef __WIIU__
#define EXEFS_PREFIX "/exefs_"  // the title's content folder is flat
#else
#define EXEFS_PREFIX "/exefs/"
#endif

// ---- guest memory
#ifdef __BIG_ENDIAN__  // guest memory and the game's files are little-endian
inline u16 le16(u16 v) { return __builtin_bswap16(v); }
inline u32 le32(u32 v) { return __builtin_bswap32(v); }
inline u64 le64(u64 v) { return __builtin_bswap64(v); }
#else
inline u16 le16(u16 v) { return v; }
inline u32 le32(u32 v) { return v; }
inline u64 le64(u64 v) { return v; }
#endif
inline u8 *gptr(u32 a) { return g_mem + a; }
inline u8 r8(u32 a) { return g_mem[a]; }
inline u16 r16(u32 a) { u16 v; memcpy(&v, g_mem + a, 2); return le16(v); }
inline u32 r32(u32 a) { u32 v; memcpy(&v, g_mem + a, 4); return le32(v); }
inline u64 r64(u32 a) { u64 v; memcpy(&v, g_mem + a, 8); return le64(v); }
class GuestWriteScope {
public:
#ifdef __WIIU__
    GuestWriteScope(u32 address, size_t bytes)
        : address_(address), bytes_(bytes > UINT32_MAX ? UINT32_MAX : static_cast<u32>(bytes)),
          tracked_(wiiu::VramWriteTracking::overlaps(address, bytes_)),
          linear_(wiiu::linear_write_audit_enabled.load(std::memory_order_relaxed) &&
                  wiiu::LinearWriteTracking::overlaps(address, bytes_)) {
        if (tracked_) wiiu::vram_writes.begin();
        if (linear_) wiiu::linear_writes.begin();
    }
    ~GuestWriteScope() {
        if (tracked_) wiiu::vram_writes.end(address_, bytes_);
        if (linear_) wiiu::linear_writes.end(address_, bytes_);
    }
private:
    u32 address_, bytes_;
    bool tracked_, linear_;
#else
    GuestWriteScope(u32, size_t) {}
#endif
    GuestWriteScope(const GuestWriteScope &) = delete;
    GuestWriteScope &operator=(const GuestWriteScope &) = delete;
};

inline void guest_memcpy(u32 dst, const void *src, size_t bytes) {
    const GuestWriteScope writing(dst, bytes);
    memcpy(gptr(dst), src, bytes);
}
inline void guest_memmove(u32 dst, const void *src, size_t bytes) {
    const GuestWriteScope writing(dst, bytes);
    memmove(gptr(dst), src, bytes);
}
inline void guest_memset(u32 dst, int value, size_t bytes) {
    const GuestWriteScope writing(dst, bytes);
    memset(gptr(dst), value, bytes);
}
inline void w8(u32 a, u8 v) { guest_memcpy(a, &v, 1); }
inline void w16(u32 a, u16 v) { v = le16(v); guest_memcpy(a, &v, 2); }
inline void w32(u32 a, u32 v) { v = le32(v); guest_memcpy(a, &v, 4); }
inline void w64(u32 a, u64 v) { v = le64(v); guest_memcpy(a, &v, 8); }
std::string read_cstr(u32 a, size_t max = 256);

// Guest virtual memory layout (old 3DS application, kernel < 2.44)
namespace mem {
constexpr u32 CODE_BASE = 0x00100000;
constexpr u32 HEAP_BASE = 0x08000000;
constexpr u32 STACK_TOP = 0x10000000;
constexpr u32 LINEAR_BASE = 0x14000000;
constexpr u32 LINEAR_SIZE = 0x08000000;
constexpr u32 VRAM_BASE = 0x1F000000;
constexpr u32 VRAM_SIZE = 0x00600000;
constexpr u32 DSP_BASE = 0x1FF00000;
constexpr u32 DSP_SIZE = 0x00080000;
constexpr u32 CONFIG_MEM = 0x1FF80000;
constexpr u32 SHARED_PAGE = 0x1FF81000;
constexpr u32 TLS_BASE = 0x1FF82000;
constexpr u32 TLS_SLOT = 0x200;
// physical
constexpr u32 FCRAM_PADDR = 0x20000000;
constexpr u32 VRAM_PADDR = 0x18000000;
constexpr u32 DSP_PADDR = 0x1FF00000;

// HLE allocations (service shared memory etc.), outside anything the game maps
constexpr u32 HLE_BASE = 0x1E000000;
constexpr u32 HLE_SIZE = 0x00800000;

void init();
u32 paddr_to_vaddr(u32 paddr);  // 0 if not mapped
u8 *paddr_ptr(u32 paddr);
u32 vaddr_to_paddr(u32 vaddr);
u32 hle_alloc(u32 size, u32 align = 0x1000);
#ifdef __WIIU__
// The stretch of the block from the end of the game's program to its heap, where a game can map nothing, as the host's memory (core.cpp)
void lend(u32 from, u32 to);
bool lent(u32 addr, u32 size);          // whether a guest range reaches into it
void *host_alloc(u32 align, u32 size);  // from that stretch, or from the heap once it's full; nullptr when neither has it
void host_free(void *p);
#else
inline bool lent(u32, u32) { return false; }
#endif
}  // namespace mem

// ---- dispatch
const GuestEntry *dispatch_lookup(u32 addr);
void set_game_code(const GuestEntry *entries, u32 count);  // (RECOMP_MODULES) the loaded game's table
void set_game_cros(const GuestCro *cros, u32 count);       // (RECOMP_MODULES) its CRO modules' slots, if any
void set_game_classes(const GuestClass *c, u32 count);     // (RECOMP_MODULES) its classes, if any
u32 function_start(u32 addr);  // the recompiled function that contains addr (0: none)
void run_guest(CPU *c);  // runs until the thread returns to EXIT_MAGIC
#ifdef RECOMP_RESUMABLE
void run_guest_step(CPU *c);  // one generated continuation, with no suspended guest C frame
#endif
constexpr u32 EXIT_MAGIC = 0xFFFF0000u;
// Guest calls made by the host, on a guest thread: the hook runs when a thread dispatches to <addr> (an indirect
// call, such as a virtual method, is about to run there), and may call guest functions with rt_guest_call, which
// leaves the thread's state as it found it. Up to 4 hooks (several may share an address).
void rt_add_dispatch_hook(u32 addr, void (*hook)(CPU *c));
u32 rt_guest_call(CPU *c, u32 fn, u32 a0 = 0, u32 a1 = 0, u32 a2 = 0, u32 a3 = 0);  // fn's r0
