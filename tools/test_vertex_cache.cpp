#include "../port/wiiu/vram_write_tracking.h"
// Exercise the cache and list boundary extracted from gx2_backend.cpp, not a model of them.
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <unordered_map>
#include <utility>
#include <vector>

using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;
using s32 = int32_t;
using u64 = uint64_t;
constexpr bool cpu_timing_enabled() { return true; }
bool use_vtx_cache = true, fail_alloc;
std::atomic<bool> vtx_drop_all{false};
u64 st_flips, hash_calls, hash_reads, flush_bytes, fill_calls, invalidated_attribute_bytes;
[[maybe_unused]] constexpr u32 RING_SIZE = 24u << 20;
std::vector<u8> ring(64u << 20);
u32 ring_used;
void *ring_alloc(u32 size, u32 align, u32 = 0) {
    ring_used = (ring_used + align - 1) & ~(align - 1);
    assert(ring_used + size <= ring.size());
    void *p = ring.data() + ring_used; ring_used += size; return p;
}
void *memalign(u32, u32 size) { return fail_alloc ? nullptr : malloc(size); }
void DCFlushRange(void *, u32 size) { flush_bytes += size; }
enum GX2InvalidateMode { GX2_INVALIDATE_MODE_CPU_ATTRIBUTE_BUFFER };
[[maybe_unused]] void GX2Invalidate(GX2InvalidateMode mode, void *p, u32 size) {
    assert(mode == GX2_INVALIDATE_MODE_CPU_ATTRIBUTE_BUFFER);
    DCFlushRange(p, size);
    invalidated_attribute_bytes += size;
}
u16 le16(u16 x) { return x; }
u64 production_hash_bytes(const u8 *, size_t);
u64 hash_bytes(const u8 *src, size_t size) { hash_calls++; hash_reads += size; return production_hash_bytes(src, size); }

struct Surface { bool in_list, was_sampled; u32 addr; u32 bytes() const { return 0; } };
std::vector<Surface *> read_targets;
namespace surface_readback { int owned(const Surface &, int) { return 0; } }
int surfaces;
void write_back(Surface &, int) {}
void mark_textures(u32, u32, bool) {}
void GX2Flush() {}

namespace mem {
constexpr u32 VRAM_PADDR = 0x18000000;
constexpr u32 FCRAM_PADDR = 0x20000000;
constexpr u32 VRAM_BASE = wiiu::VramWriteTracking::guest_base;
constexpr u32 VRAM_SIZE = 6u << 20;
}
using OSTime = uint64_t;
constexpr OSTime prof_now() { return 0; }
constexpr OSTime OSGetSystemTime() { return 0; }
OSTime gx_submitted = 1, gx_retired = 1;
[[maybe_unused]] OSTime GX2GetLastSubmittedTimeStamp() { return gx_submitted; }
[[maybe_unused]] OSTime GX2GetRetiredTimeStamp() { return gx_retired; }
[[maybe_unused]] void GX2SetAttribBuffer(u32, u32, u32, const void *) {}
[[maybe_unused]] void LOG(const char *, ...) {}
#include "vertex_cache_production.inc"

void clear() {
    for (auto &entry : vtx_cache) free(entry.second.buf);
    for (auto &entry : vtx_retired) free(entry.buffer);
    vtx_cache.clear(); vtx_retired.clear(); ring_used = 0;
    vtx_cache_size = st_vtx_hits = st_vtx_misses = 0;
    vtx_retired_bytes = vtx_retired_peak_bytes = 0;
    hash_calls = hash_reads = flush_bytes = fill_calls = 0;
    invalidated_attribute_bytes = 0;
    fail_alloc = false; use_vtx_cache = true;
}

const u8 *copy(u32 addr, const u8 *src, u32 count = 4, u32 stride = 16) {
    return (const u8 *)vtx_cached(addr, src, stride, count, 0x80, count * stride,
        [=](void *out, const u8 *from) { fill_calls++; memcpy(out, from, count * stride); }, count * stride);
}

int main(int argc, char **) {
    {
        // Linear-memory writes must leave VRAM generations undisturbed.
        const u32 before = wiiu::vram_writes.stamp();
        const u32 address = wiiu::LinearWriteTracking::guest_base + 4095;
        std::array<u32, 2> pages{};
        assert(wiiu::linear_writes.snapshot(address, 2, pages) == 2);
        wiiu::linear_writes.begin();
        assert(!wiiu::linear_writes.stamp());
        wiiu::linear_writes.end(address, 2);
        assert(wiiu::linear_writes.token(0) != pages[0]);
        assert(wiiu::linear_writes.token(1) != pages[1]);
        assert(wiiu::vram_writes.stamp() == before);
    }
    {
        // The alternate full-byte hash must notice writes at every byte offset.
        std::array<u8, 8192> bytes{};
        for (u32 mode : {1u, 2u}) {
            vertex_hash_experiment.store(mode);
            const size_t size = bytes.size() - 1;
            const u64 original = vertex_hash_bytes(bytes.data(), size);
            for (size_t offset = 0; offset < size; ++offset) {
                bytes[offset] = 1;
                assert(vertex_hash_bytes(bytes.data(), size) != original);
                bytes[offset] = 0;
            }
        }
        vertex_hash_experiment.store(0);
    }
#ifdef CONSTANT_VERTEX_REUSE
    const float one[] = {1, 0, 2, 3}, negative_zero[] = {1, -0.0f, 2, 3};
    const float *first = constant_vertex(one);
    assert(constant_vertex(one) == first && flush_bytes == sizeof one);
    const float *second = constant_vertex(negative_zero);
    assert(second != first && memcmp(first, one, sizeof one) == 0);
    assert(memcmp(second, negative_zero, sizeof negative_zero) == 0);
    ring_constant = nullptr;
    assert(constant_vertex(negative_zero) != second && flush_bytes == 3 * sizeof one);
    ring_constant = nullptr;
    clear();
#endif

    {
        // One byte attribute and one float per vertex both occupy four
        // output bytes. Switching formats must still select distinct uploads.
        std::array<u8, 64> source{};
        const auto upload = [&](u32 kind, u8 value) {
            return static_cast<const u8 *>(vtx_cached(0x20000800, source.data(), 4, 4, kind, 16,
                [value](void *out, const u8 *) { memset(out, value, 16); }, 0, false));
        };
        const auto *converted = upload(0x11, 0xA1);
        const auto *packed = upload(0x111, 0xB2);
        assert(converted != packed && converted[0] == 0xA1 && packed[0] == 0xB2);
        assert(upload(0x11, 0) == converted && upload(0x111, 0) == packed);
        clear();
    }

    {
        std::array<u8, 64> source{};
        wiiu::linear_write_audit_enabled = true;
        const auto upload = [&] {
            return static_cast<const u8 *>(vtx_cached(mem::FCRAM_PADDR, source.data(), 16, 4,
                0x80, 64, [](void *out, const u8 *from) { memcpy(out, from, 64); }, 64, false));
        };
        const auto *first_upload = upload();
        ++vtx_list;
        assert(upload() == first_upload && linear_audit_candidate_bytes == 64);
        linear_vertex_reuse = true;
        const u64 checks_before = hash_calls;
        for (int list = 0; list < 4; ++list) {
            ++vtx_list;
            assert(upload() == first_upload);
        }
        assert(hash_calls <= checks_before + 1 && linear_vertex_hash_bytes_avoided >= 3 * 64);
        const u64 same_list_checks = hash_calls;
        assert(upload() == first_upload && hash_calls == same_list_checks);
        const u64 matching_bytes = linear_changed_page_matching_bytes;
        wiiu::linear_writes.dirty(wiiu::LinearWriteTracking::guest_base + 128, 1);
        assert(upload() == first_upload);
        assert(linear_changed_page_matching_bytes == matching_bytes + 64);
        wiiu::linear_writes.begin();
        source[1] = 0x41;
        wiiu::linear_writes.end(wiiu::LinearWriteTracking::guest_base + 1, 1);
        // The write must invalidate a checked allocation even in the same list.
        const auto *tracked_upload = upload();
        assert(tracked_upload != first_upload && tracked_upload[1] == 0x41 && first_upload[1] == 0);
        linear_vertex_reuse = false;
        source[0] = 0x5a;  // Model a writer the tracking hooks missed.
        ++vtx_list;
        const auto *updated = upload();
        assert(updated != tracked_upload && updated[0] == 0x5a && linear_audit_mismatches == 1);
        assert(linear_vertex_reuse_rejected);
        linear_vertex_reuse_rejected = false;  // A new launch would clear this latch.
        linear_vertex_reuse = true;
        source[2] = 0x87;
        ++vtx_list;
        while ((vtx_cache.begin()->first + vtx_list) & 255) ++vtx_list;
        const auto *sampled = upload();
        assert(sampled != updated && sampled[2] == 0x87 && updated[2] == 0);
        assert(!linear_vertex_reuse && linear_vertex_reuse_rejected && vtx_drop_all);
        linear_vertex_reuse_rejected = false;
        vtx_drop_all = false;
        wiiu::linear_write_audit_enabled = false;
        clear();
    }

    std::vector<u8> src(128);
    for (size_t i = 0; i < src.size(); i++) src[i] = (u8)i;
#ifdef VTX_REUSE_ADMISSION
    const u8 *streamed = copy(0x20001000, src.data());
    assert(memcmp(streamed, src.data(), 64) == 0 && hash_calls == 0 && invalidated_attribute_bytes == 0);
#endif
    const u8 *old = copy(0x20001000, src.data());
    assert(memcmp(old, src.data(), 64) == 0);
    assert(invalidated_attribute_bytes == 64);
    const u64 hashes = hash_calls, fills = fill_calls;
    for (int draw = 0; draw < 10; draw++) assert(copy(0x20001000, src.data()) == old);
    assert(hash_calls == hashes && fill_calls == fills && invalidated_attribute_bytes == 64);
    gx2_finish_list();
    src[31] ^= 0xff;  // ordinary guest store, no cache maintenance, no flip
    const u8 *next = copy(0x20001000, src.data());
    assert(next != old && memcmp(next, src.data(), 64) == 0);
    assert(invalidated_attribute_bytes == 128);
    assert(old[31] == 31);  // a pending GPU draw retains its immutable copy
    use_vtx_cache = false;
    assert(memcmp(next, copy(0x20001000, src.data()), 64) == 0);
    assert(invalidated_attribute_bytes == 128);
    use_vtx_cache = true;
    gx2_finish_list();
    const u64 before_static = hash_calls;
    assert(copy(0x20001000, src.data()) == next);
    assert(hash_calls == before_static + 1 && fill_calls == fills + 2);  // hash once, no new conversion
    vtx_invalidate(0x20001040, 16);  // adjacent range
    assert(copy(0x20001000, src.data()) == next);
    src[63] ^= 0x80;
    vtx_invalidate(0x2000103f, 1);  // last byte of source
    assert(memcmp(copy(0x20001000, src.data()), src.data(), 64) == 0);
    assert(next[63] == 63);
    // Explicit flush/DMA notifications also invalidate after the first draw in the same list.
    const u8 *flushed = copy(0x20001000, src.data());
    src[0] ^= 0x40; vtx_invalidate(0x20001000, 1);
    assert(copy(0x20001000, src.data())[0] == src[0] && flushed[0] == 0);
    assert(!vtx_retired.empty());
    gx_submitted = 2;
    st_flips += 3; vtx_cache_flip();
    assert(!vtx_retired.empty());
    ++st_flips; vtx_cache_flip();
    assert(!vtx_retired.empty());  // The CPU advanced while GX2 was still reading.
    assert(vtx_retired_bytes && vtx_retired_peak_bytes >= vtx_retired_bytes);
    gx_retired = gx_submitted;
    vtx_cache_flip();
    assert(vtx_retired.empty());
    assert(vtx_retired_bytes == 0 && vtx_retired_peak_bytes > 0);

    clear();
#ifdef VTX_LIST_GENERATION
    vtx_list = 0;
#ifdef VTX_REUSE_ADMISSION
    copy(0x20001000, src.data());
#endif
    const u8 *wrap_old = copy(0x20001000, src.data());
    copy(0x20002000, src.data() + 64);
    vtx_list = UINT32_MAX;
    assert(copy(0x20001000, src.data()) == wrap_old);  // another entry still has the ancient generation zero
    gx2_finish_list();
    assert(vtx_list == 0 && vtx_cache.empty());  // a wrap cannot mistake that ancient entry for a current check
    src[1] ^= 0x80; src[65] ^= 0x40;
    assert(copy(0x20001000, src.data())[1] == src[1] && wrap_old[1] != src[1]);
    assert(copy(0x20002000, src.data() + 64)[1] == src[65]);
    clear();
#endif
#ifdef VTX_ADAPTIVE_CACHE
    // Changing buffers stream during probation, then become cacheable again.
    adaptive_vertex_cache = true;
    copy(0x20004000, src.data());
    copy(0x20004000, src.data());
    for (int change = 0; change < 2; ++change) {
        gx2_finish_list();
        ++src[0];
        assert(copy(0x20004000, src.data())[0] == src[0]);
    }
    const u64 hashes_before_bypass = hash_calls;
    gx2_finish_list();
    ++src[0];
    assert(copy(0x20004000, src.data())[0] == src[0]);
    assert(hash_calls == hashes_before_bypass);
    assert(adaptive_vertex_bypasses == 2);
    st_flips += 8;
    assert(copy(0x20004000, src.data())[0] == src[0]);
    const u8 *readmitted = copy(0x20004000, src.data());
    assert(readmitted[0] == src[0] && hash_calls > hashes_before_bypass);
    gx2_finish_list();
    assert(copy(0x20004000, src.data()) == readmitted);
    adaptive_vertex_cache = false;
    clear();
#endif
#ifdef VTX_ADAPTIVE_CACHE
    vertex_write_audit = true;
    const u32 audited = mem::VRAM_PADDR + 0x2000;
    copy(audited, src.data());
    const u8 *audited_old = copy(audited, src.data());
    gx2_finish_list();
    assert(copy(audited, src.data()) == audited_old);
    assert(vertex_audit_eligible_bytes == 64 && vertex_audit_mismatches == 0);
    assert(vertex_audit_page_bytes == 64 && vertex_audit_page_mismatches == 0);
    gx2_finish_list();
    wiiu::vram_writes.dirty(mem::VRAM_BASE + 0x4000, 1);
    assert(copy(audited, src.data()) == audited_old);
    assert(vertex_audit_page_bytes == 128 && vertex_audit_eligible_bytes == 64);
    gx2_finish_list();
    ++src[0];  // A writer outside the tracker must still render the new bytes.
    const u8 *audited_new = copy(audited, src.data());
    assert(audited_new[0] == src[0] && audited_old[0] != src[0]);
    assert(vertex_audit_mismatches == 1 && vertex_audit_page_mismatches == 1);
    gx2_finish_list();
    wiiu::vram_writes.dirty(mem::VRAM_BASE + 0x2000, 1);
    ++src[0];
    assert(copy(audited, src.data())[0] == src[0]);
    assert(vertex_audit_mismatches == 1 && vertex_audit_page_mismatches == 1);
    // Reset and explicit overlapping writes invalidate the same physical range
    // even if the new frame allocates a buffer at that identical guest address.
    const u32 crossing = mem::VRAM_PADDR + 0x4fe0;
    copy(crossing, src.data());
    const u8 *prior = copy(crossing, src.data());
    const u64 skipped = vertex_invalidation_scans_avoided;
    const u32 before_write = wiiu::vram_writes.stamp();
    vtx_invalidate(mem::VRAM_PADDR + 0xa000, 16);
    assert(vertex_invalidation_scans_avoided == skipped + 1);
    assert(wiiu::vram_writes.stamp() != before_write);
    assert(copy(crossing, src.data()) == prior);
    const u8 previous_byte = prior[32];
    vtx_invalidate(crossing + 32, 8);
    src[32] ^= 0x80;
    const u8 *replacement = copy(crossing, src.data());
    assert(replacement != prior && replacement[32] == src[32] && prior[32] == previous_byte);
    vtx_invalidate(0, ~0u);
    assert(vtx_cache.empty() && !vtx_retired.empty());
    assert(copy(crossing, src.data())[32] == src[32]);

    wiiu::VramWriteTracking tracker;
    std::array<u32, 2> before{}, after{};
    const auto tail = mem::VRAM_BASE + wiiu::VramWriteTracking::page_size - 1;
    assert(tracker.snapshot(tail, 2, before) == 2);
    const u32 initial_stamp = tracker.stamp();
    assert(tracker.matches(tail, 2, before.data(), 2, initial_stamp));
    assert(!tracker.matches(tail, 2, before.data(), 1, initial_stamp));
    tracker.begin();
    tracker.begin();
    assert(!tracker.matches(tail, 2, before.data(), 2, initial_stamp));
    assert(tracker.snapshot(tail, 2, after) == 0);
    tracker.end(tail, 1);
    assert(tracker.snapshot(tail, 2, after) == 0);
    tracker.end(tail + 1, 1);
    assert(tracker.snapshot(tail, 2, after) == 2);
    assert(before[0] != after[0] && before[1] != after[1]);
    assert(!tracker.matches(tail, 2, before.data(), 2, tracker.stamp()));
    assert(!tracker.matches(tail, 2, after.data(), 2, initial_stamp));
    assert(tracker.matches(tail, 2, after.data(), 2, tracker.stamp()));
    vertex_write_audit = false;
    clear();
#endif
#ifdef VTX_ADAPTIVE_CACHE
    vertex_tracker_available = true;
    vertex_page_reuse = true;
    const u32 watched = mem::VRAM_PADDR + 0x6000;
    const u32 watched_guest = mem::VRAM_BASE + 0x6000;
    copy(watched, src.data());
    const u8 *old_upload = copy(watched, src.data());
    vtx_list = 1;
    const u64 checked_bytes = hash_reads;
    vertex_ranges_active = true;
    vertex_ranges_count = 0;
    wiiu::vram_writes.dirty(watched_guest + 4096, 1);
    assert(copy(watched, src.data()) == old_upload && hash_reads == checked_bytes);
    assert(vertex_page_reuses == 1);
    assert(vertex_ranges_count == 1 && vertex_ranges[0].address == watched);
    assert(vertex_ranges[0].kind == 0x80 && vertex_ranges[0].upload_bytes == 64);
    assert(vertex_ranges[0].pages.count == 1 && vertex_ranges[0].pages.tokens[0] != 0);
    vertex_ranges_active = false;

    // The same stable write stamp permits reuse across another command list.
    ++vtx_list;
    assert(copy(watched, src.data()) == old_upload && hash_reads == checked_bytes);
    assert(vertex_page_reuses == 2);

    // A tracked write in the same list must defeat the list's earlier check.
    const u8 old_first = old_upload[0];
    wiiu::vram_writes.begin();
    src[0] ^= 0x40;
    wiiu::vram_writes.end(watched_guest, 1);
    const u8 *updated = copy(watched, src.data());
    assert(updated[0] == src[0] && old_upload[0] == old_first);
    assert(hash_reads == checked_bytes + 64);  // the changed source is scanned once

    const auto before_busy_ring = ring_used;
    const auto before_busy_retired = vtx_retired.size();
    wiiu::vram_writes.begin();
    const auto *outline = static_cast<const u8 *>(vtx_cached(watched + 8192, src.data(), 16, 4, 0x80, 64,
        [](void *out, const u8 *from) { memcpy(out, from, 64); }, 64, false));
    wiiu::vram_writes.end(watched_guest + 8192, 1);
    assert(outline[0] == src[0] && ring_used == before_busy_ring);
    assert(vtx_retired.size() == before_busy_retired + 1);

    // Explicit audit forces validation even when the page tokens agree.
    vertex_page_reuse = 2;
    const auto before_linear_hash = hash_reads;
    const auto before_linear_cache = vtx_cache.size();
    const auto *linear = copy(0x20006000, src.data());
    src[0] ^= 0x10;
    const auto *linear_updated = copy(0x20006000, src.data());
    assert(linear_updated != linear && linear_updated[0] == src[0]);
    assert(hash_reads == before_linear_hash && vtx_cache.size() == before_linear_cache);
    src[0] ^= 0x10;

    vertex_write_audit = true;
    gx2_finish_list();
    src[0] ^= 0x20;
    assert(copy(watched, src.data())[0] == src[0] && !vertex_page_reuse);
    vertex_write_audit = false;
    vertex_tracker_available = false;
    vtx_drop_all = false;
    clear();

    // The cutscene has an aligned GX2 stream covering 68 guest pages.
    vertex_tracker_available = true;
    vertex_page_reuse = 1;
    constexpr u32 mesh_offset = 0x17cce0, mesh_size = 272524;
    constexpr u32 mesh_guest = mem::VRAM_BASE + mesh_offset;
    const auto mesh = [&](const u8 *src) {
        return static_cast<const u8 *>(vtx_cached(mem::VRAM_PADDR + mesh_offset, src, 4, mesh_size / 4, 0x80, mesh_size,
            [](void *out, const u8 *from) { memcpy(out, from, mesh_size); }, mesh_size));
    };
    std::vector<u8> mesh_source(mesh_size + 16, 0x35);
    mesh(mesh_source.data());
    const auto *mesh_upload = mesh(mesh_source.data());
    assert(vtx_cache.begin()->second.audit_pages.size() == 68);
    const u64 mesh_hash_reads = hash_reads;
    ++vtx_list;
    wiiu::vram_writes.dirty(mesh_guest - 4096, 1);
    assert(mesh(mesh_source.data()) == mesh_upload && hash_reads == mesh_hash_reads);
    wiiu::vram_writes.begin();
    mesh_source[mesh_size - 1] = 0xcb;
    wiiu::vram_writes.end(mesh_guest + mesh_size - 1, 1);
    const auto *changed_mesh = mesh(mesh_source.data());
    assert(changed_mesh != mesh_upload && changed_mesh[mesh_size - 1] == 0xcb);
    assert(mesh_upload[mesh_size - 1] == 0x35);
    vertex_proof_page_limit = 32;
    ++vtx_list;
    const u64 limited_hash_reads = hash_reads;
    assert(mesh(mesh_source.data()) == changed_mesh && hash_reads > limited_hash_reads);
    assert(vtx_cache.begin()->second.audit_pages.empty());
    vertex_proof_page_limit = VertexAuditPages::capacity;
    vertex_tracker_available = false;
    vertex_page_reuse = 0;
    clear();
#endif
    u32 lo, hi;
    u8 indices[6] = {2, 0, 3, 1, 0, 2};
    const u16 *indices_old = draw_indices(0x20002000, indices, 6, false, lo, hi);
    assert(lo == 0 && hi == 3 && indices_old[2] == 3);
    gx2_finish_list(); indices[2] = 7;
    const u16 *indices_new = draw_indices(0x20002000, indices, 6, false, lo, hi);
    assert(hash_reads == sizeof(indices));
    assert(lo == 0 && hi == 7 && indices_new[2] == 7 && indices_old[2] == 3);
    use_vtx_cache = false;
    const u16 *indices_off = draw_indices(0x20002000, indices, 6, false, lo, hi);
    assert(memcmp(indices_new, indices_off, 16) == 0 && lo == 0 && hi == 7);
    clear();
    u16 wide[4] = {5, 9, 2, 9};
    draw_indices(0x20003000, (const u8 *)wide, 4, true, lo, hi);
    assert(lo == 2 && hi == 9);
    gx2_finish_list(); wide[2] = 12;
    draw_indices(0x20003000, (const u8 *)wide, 4, true, lo, hi);
    assert(lo == 5 && hi == 12);
    clear();
    fail_alloc = true;
    assert(memcmp(copy(0x20001000, src.data()), src.data(), 64) == 0);
    assert(memcmp(copy(0x20001000, src.data()), src.data(), 64) == 0 && vtx_cache_size == 0);
    fail_alloc = false;
    copy(0x20001000, src.data());
    copy(0x20001000, src.data());
    vtx_drop_all = true; vtx_cache_flip();
    assert(vtx_cache.empty() && !vtx_retired.empty());
    clear();
    puts("vertex cache: list reuse, unannounced writes, indices, overlap, retirement, fallback and cache off agree");

    // A stream draws from a range once before the guest flushes and writes it again.
    constexpr u32 streams = 237, stream_size = 384 * 32, flips = 16;
    std::vector<u8> stream_source(stream_size, 0x56);
    for (u32 flip = 0; flip < flips; flip++) {
        stream_source[17] = (u8)flip;
        for (u32 i = 0; i < streams; i++)
            assert(copy(0x20000000 + i * stream_size, stream_source.data(), 384, 32)[17] == flip);
        vtx_invalidate(0x20000000, streams * stream_size);
        gx2_finish_list(); st_flips++; vtx_cache_flip();
        ring_used = 0;
    }
    assert(st_vtx_hits == 0 && fill_calls == streams * flips && vtx_cache.empty());
#ifdef VTX_REUSE_ADMISSION
    assert(hash_reads == 0 && invalidated_attribute_bytes == 0 && vtx_retired.empty());
    copy(0x20001000, src.data());
    st_flips = (st_flips + 8) & ~7u;
    vtx_cache_flip();
    assert(vtx_cache.empty());  // unreferenced admission entries do not accumulate
#endif
    if (argc > 1)
        printf("one-use geometry: %.3f MiB hashed/flip, %.3f MiB heap-allocated/flip\n",
            hash_reads / (1048576.0 * flips), invalidated_attribute_bytes / (1048576.0 * flips));
    clear();
#ifdef VTX_REUSE_ADMISSION
    std::vector<u8> large(6000 * 128, 0x39);
    assert(copy(0x20001000, large.data(), 6000, 128)[17] == 0x39 && vtx_cache_size == large.size());
    const u32 before_outline = ring_used;
    vtx_cached(0x20002000, src.data(), 16, 4, 0x80, 64,
        [](void *out, const u8 *from) { memcpy(out, from, 64); }, 64, false);
    assert(vtx_cache_size == large.size() + 64 && ring_used == before_outline);
    clear();
#endif

    {
        st_flips = 0;
        std::array<u8, 5 * kVertexBlockSize> geometry{};
        constexpr u32 base = mem::VRAM_PADDR + 0x4000;
        u32 scanned = 0;
        gx2_finish_list();
        const auto first = vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 1);
        assert(scanned == 4 * kVertexBlockSize);
        vertex_block_hash(base + kVertexBlockSize, geometry.data() + kVertexBlockSize, 4 * kVertexBlockSize, scanned, 1);
        assert(scanned == kVertexBlockSize);
        geometry[2 * kVertexBlockSize] = 1;
        vtx_invalidate(base + 2 * kVertexBlockSize, 1);
        assert(vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 1) != first);
        assert(scanned == kVertexBlockSize);
        geometry[2 * kVertexBlockSize] = 0;
        gx2_finish_list();
        vertex_setup_profile = {};
        assert(vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 2) == first);
        assert(vertex_setup_profile.cross_list_checked == 4 && vertex_setup_profile.cross_list_changed == 1);
        assert(scanned == 4 * kVertexBlockSize);
        // Frame zero samples no block in this range.
        gx2_finish_list();
        assert(vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 3) == first);
        assert(scanned == 0);
        geometry[0] = 1;
        ++st_flips;
        assert(vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 3) != first);
        assert(scanned == 4 * kVertexBlockSize);
        st_flips = 28; // samples the first block at this address
        gx2_finish_list();
        const auto before_write = vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 3);
        vertex_block_mode.store(3);
        geometry[0] = 2;
        gx2_finish_list();
        assert(vertex_block_hash(base, geometry.data(), 4 * kVertexBlockSize, scanned, 3) != before_write);
        assert(vertex_block_mode.load() == 0);
        clear();
    }

    {
        constexpr u32 base = mem::VRAM_PADDR + 0x8000;
        constexpr u32 guest = mem::VRAM_BASE + (base - mem::VRAM_PADDR);
        std::array<u8, 3 * kVertexBlockSize> geometry{};
        const auto draw = [&] {
            return copy(base, geometry.data(), geometry.size() / 16);
        };
        vertex_block_mode.store(4);
        draw();
        const u8 *cached = draw();
        gx2_finish_list();
        const auto before = hash_reads;
        assert(draw() == cached && hash_reads == before);
        wiiu::vram_writes.begin();
        geometry[kVertexBlockSize + 1] = 73;
        assert(wiiu::vram_writes.stamp() == 0);
        assert(draw() != cached);
        wiiu::vram_writes.end(guest + kVertexBlockSize + 1, 1);
        const u8 *changed = draw();
        assert(changed != cached && changed[kVertexBlockSize + 1] == 73);
        assert(cached[kVertexBlockSize + 1] == 0);
        wiiu::vram_writes.dirty(guest + geometry.size(), 1);
        assert(draw() == changed);
        geometry[kVertexBlockSize + 1] = 99;
        vtx_invalidate(base + kVertexBlockSize + 1, 1);
        assert(draw()[kVertexBlockSize + 1] == 99);
        vertex_block_mode.store(0);
        clear();
    }

    if (argc > 1) {
        // 256 arrays of 3000 16-byte vertices, four draws each: 46.9 MiB copied per list with cache off.
        constexpr u32 arrays = 256, count = 3000, stride = 16, lists = 20;
        std::vector<u8> geometry(arrays * count * stride + 16, 0x53);
        for (bool enabled : {false, true}) {
            clear(); use_vtx_cache = enabled;
            const auto begin = std::chrono::steady_clock::now();
            for (u32 list = 0; list < lists; list++) {
                for (u32 a = 0; a < arrays; a++)
                    for (u32 draw = 0; draw < 4; draw++) {
                        const u32 offset = a * count * stride;
                        assert(copy(0x20000000 + offset, geometry.data() + offset, count, stride)[17] == 0x53);
                    }
                gx2_finish_list(); st_flips++; vtx_cache_flip();
                ring_used = 0;
            }
            const double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - begin).count() / lists;
            printf("static geometry cache %s: %.3f ms/list, %.3f MiB hashed/list, %.3f MiB copied+flushed/list, %.1f%% hits\n",
                enabled ? "on" : "off", ms, hash_reads / (1048576.0 * lists), flush_bytes / (1048576.0 * lists),
                100.0 * st_vtx_hits / std::max<u64>(1, st_vtx_hits + st_vtx_misses));
        }
        for (bool enabled : {false, true}) {
            clear(); use_vtx_cache = enabled;
            constexpr u32 icon_lists = 2000;
            const auto begin = std::chrono::steady_clock::now();
            for (u32 list = 0; list < icon_lists; list++) {
                src[31]++;
                for (u32 draw = 0; draw < 100; draw++) assert(copy(0x20001000, src.data())[31] == src[31]);
                gx2_finish_list(); st_flips++; vtx_cache_flip(); ring_used = 0;
            }
            printf("mutating UI cache %s: %.3f us/list, %.0f bytes hashed/list, %.0f bytes copied+flushed/list\n",
                enabled ? "on" : "off", std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - begin).count() / icon_lists,
                (double)hash_reads / icon_lists, (double)flush_bytes / icon_lists);
        }
        clear();
    }
}
