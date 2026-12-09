// Vertex loading, vertex shader invocation (parallel for batched draws), geometry shader pipeline
// and primitive assembly.
#include <algorithm>
#include <atomic>
#include <array>

#include "gpu/pica.h"
#ifdef __WIIU__
#include "wiiu.h"
#endif

namespace gpu {
#ifdef __WIIU__
u64 g_cpu_route[4];
#endif

VtxCpuStats vtx_cpu;
GpuFallbackWhy gpu_fallback_why=GPUF_MISSING_VS;
u64 gpu_fallback_key=0;
u64 gpu_fallback_draws[GPUF_COUNT]{};
std::atomic<bool> g_cpu_vs_simd{true};
std::atomic<bool> g_cpu_timing{false};
bool g_gs_shared = false;  // measured on a console in Dark Moon's rain (2026-11-14): no faster than one thread, so off unless asked
// adds the time to the end of its scope to one of vtx_cpu's reasons
struct VtxCpuTimer {
    VtxCpuWhy why;
    double t0 = cpu_timing_enabled() ? now_ms() : 0;
    ~VtxCpuTimer() {
        if (t0 != 0) vtx_cpu.ms[why] += now_ms() - t0;
    }
};

// ---------------------------------------------------------------- vertex loader
namespace {
struct LoaderAttr {
    u32 offset = 0, stride = 0;
    u8 fmt = 0, elems = 0;
    bool is_default = false;
};
struct Loader {
    u32 base;
    u32 num;
    LoaderAttr a[16];
};

void setup_loader(Loader &L) {
    const u32 *regs = g.regs;
    L.base = bits(regs[R::ATTR_BASE], 1, 28) * 16;
    const u64 fmts = (u64)regs[R::ATTR_FMT_LO] | ((u64)(regs[R::ATTR_FMT_HI] & 0xffff) << 32);
    const u32 mask = bits(regs[R::ATTR_FMT_HI], 16, 12);
    L.num = bits(regs[R::ATTR_FMT_HI], 28, 4) + 1;
    auto fmt_of = [&](u32 i) { return (u32)((fmts >> (4 * i)) & 3); };
    auto elems_of = [&](u32 i) { return (u32)((fmts >> (4 * i + 2)) & 3) + 1; };
    auto esize = [&](u32 i) { u32 f = fmt_of(i); return f == 3 ? 4u : f == 2 ? 2u : 1u; };
    for (u32 i = 0; i < 16; i++) {
        L.a[i] = LoaderAttr{};
        L.a[i].is_default = i >= 12 || ((mask >> i) & 1);
    }
    for (u32 l = 0; l < 12; l++) {
        const u32 r0 = regs[R::ATTR_LOADER + 3 * l];
        const u32 r1 = regs[R::ATTR_LOADER + 3 * l + 1];
        const u32 r2 = regs[R::ATTR_LOADER + 3 * l + 2];
        const u64 comps = (u64)r1 | ((u64)(r2 & 0xffff) << 32);
        const u32 data_offset = r0 & 0x0fffffff;
        const u32 byte_count = bits(r2, 16, 8);
        const u32 ncomp = bits(r2, 28, 4);
        u32 offset = 0;
        for (u32 c = 0; c < ncomp && c < 12; c++) {
            u32 ai = (comps >> (4 * c)) & 0xf;
            if (ai < 12) {
                u32 es = esize(ai);
                offset = (offset + es - 1) / es * es;
                L.a[ai].offset = data_offset + offset;
                L.a[ai].stride = byte_count;
                L.a[ai].fmt = fmt_of(ai);
                L.a[ai].elems = elems_of(ai);
                offset += es * elems_of(ai);
            } else {
                offset = (offset + 3) & ~3u;
                offset += (ai - 11) * 4;
            }
        }
    }
}

inline void load_vertex(const Loader &L, u32 vertex, V4 *in, const V4 *defaults = g.default_attr) {
    for (u32 i = 0; i < L.num; i++) {
        const LoaderAttr &A = L.a[i];
        if (A.is_default) {
            in[i] = defaults[i];
            continue;
        }
        if (A.elems == 0) {
            in[i] = V4{{0, 0, 0, 1}};  // "vertex retention" (not tracked)
            continue;
        }
        const u8 *p = pptr(L.base + A.offset + A.stride * vertex);
        if (!p) {
            in[i] = V4{{0, 0, 0, 1}};
            continue;
        }
        float *o = in[i].v;
        switch (A.fmt) {
        case 0: for (u32 c = 0; c < A.elems; c++) o[c] = (float)(s8)p[c]; break;
        case 1: for (u32 c = 0; c < A.elems; c++) o[c] = (float)p[c]; break;
        case 2:
            for (u32 c = 0; c < A.elems; c++) {
                s16 v;
                memcpy(&v, p + 2 * c, 2);
                o[c] = (float)(s16)le16((u16)v);
            }
            break;
        default:
            for (u32 c = 0; c < A.elems; c++) {
                u32 v;
                memcpy(&v, p + 4 * c, 4);
                v = le32(v);
                memcpy(&o[c], &v, 4);
            }
            break;
        }
        for (u32 c = A.elems; c < 4; c++) o[c] = c == 3 ? 1.0f : 0.0f;
    }
}

// ---------------------------------------------------------------- output mapping
struct OutMap {
    s8 slot_src[24];  // attrib*4+comp in the output buffer, or -1 (=1.0)
};

void setup_outmap(OutMap &m) {
    for (auto &s : m.slot_src) s = -1;
    const u32 total = g.regs[R::VS_OUT_TOTAL] & 7;
    for (u32 a = 0; a < total; a++) {
        const u32 map = g.regs[R::VS_OUT_MAP + a];
        for (u32 c = 0; c < 4; c++) {
            u32 sem = (map >> (8 * c)) & 0x1f;
            if (sem < 24) m.slot_src[sem] = (s8)(a * 4 + c);
        }
    }
}

inline void map_vertex(const OutMap &m, const V4 *buf, OutVertex &o) {
    float *d = (float *)&o;
    const float *s = buf[0].v;
    for (u32 i = 0; i < 24; i++) d[i] = m.slot_src[i] >= 0 ? s[m.slot_src[i]] : 1.0f;
    for (u32 i = 0; i < 4; i++) {
        float c = fabsf(o.color[i]);
        o.color[i] = c < 1.0f ? c : 1.0f;
    }
}

// collect shader outputs in output-mask order
inline u32 gather_outputs(const ShaderUnit &u, u32 mask, V4 *buf) {
    u32 n = 0;
    for (u32 reg = 0; reg < 16; reg++)
        if (mask & (1u << reg)) buf[n++] = u.r[REG_OUT + reg];
    return n;
}

inline void load_inputs(ShaderUnit &u, u32 base, const V4 *in) {
    const u32 maxi = g.regs[base + R::SH_INPUT_CFG] & 0xf;
    const u64 map = (u64)g.regs[base + R::SH_PERM_LO] | ((u64)g.regs[base + R::SH_PERM_HI] << 32);
    for (u32 a = 0; a <= maxi; a++) u.r[REG_IN + ((map >> (4 * a)) & 0xf)] = in[a];
}

// ---------------------------------------------------------------- primitive assembly
const DrawState *cur_ds;

void submit_triangle(const OutVertex &a, const OutVertex &b, const OutVertex &c) {
    if (cur_ds && !cur_ds->skip) raster_triangle(cur_ds, a, b, c);
}

void pa_submit(const OutVertex &v) {
    PrimAssembler &pa = g.pa;
    switch (pa.topology) {
    case 0:
    case 3:
        if (pa.index < 2) {
            pa.buf[pa.index++] = v;
        } else {
            pa.index = 0;
            if (pa.topology == 3 && pa.winding) {
                submit_triangle(pa.buf[1], pa.buf[0], v);
                pa.winding = false;
            } else {
                submit_triangle(pa.buf[0], pa.buf[1], v);
            }
        }
        break;
    case 1:
    case 2:
        if (pa.strip_ready) submit_triangle(pa.buf[0], pa.buf[1], v);
        pa.buf[pa.index] = v;
        pa.strip_ready |= pa.index == 1;
        pa.index = pa.topology == 1 ? !pa.index : 1;
        break;
    default: break;
    }
}

// ---------------------------------------------------------------- geometry shader pipeline
struct GsPipe {
    bool active = false;
    u32 mode = 0;
    u32 vs_out_num = 0;
    V4 buffer[16];
    u32 cur = 0, end = 0;  // point: into buffer; fixed/variable: into gs uniforms
    u32 begin = 0;
    bool need_index = true;
    u32 main_num = 0, total_num = 0;
    OutMap map;
} gsp;

OutVertex gs_mapped[3];  // the emitter's vertices as the assembler takes them (gs_native_emit, below)
u32 gs_mapped_ok;

// Three vertices as one triangle, as three pa_submit calls would make of them where a triangle is all they can make
inline void pa_submit3(const OutVertex &a, const OutVertex &b, const OutVertex &c) {
    PrimAssembler &pa = g.pa;
    if ((pa.topology == 0 || pa.topology == 3) && pa.index == 0) {
        if (pa.topology == 3 && pa.winding) {
            submit_triangle(b, a, c);
            pa.winding = false;
        } else {
            submit_triangle(a, b, c);
        }
        return;
    }
    pa_submit(a);
    pa_submit(b);
    pa_submit(c);
}

void gs_emit_prim(Emitter *e) {
    if (e->winding) g.pa.winding = true;
    for (u32 i = 0; i < 3; i++) {
        OutVertex v;
        map_vertex(gsp.map, e->buf[i], v);
        pa_submit(v);
    }
}

void gs_reconfigure() {
    gs_mapped_ok = 0;
    gsp.active = (g.regs[R::GS_MISC] & 3) == 2;
    if (!gsp.active) return;
    const u32 *regs = g.regs;
    gsp.mode = regs[R::GS_CONFIG] & 0xff;
    gsp.vs_out_num = (regs[R::VS_OUTMAP_TOTAL1] & 0xf) + 1;
    g.gs_emitter.output_mask = regs[R::GS + R::SH_OUTMASK] & 0xffff;
    g.gs_emitter.emit_prim = gs_emit_prim;
    g.gs_unit.emitter = &g.gs_emitter;
    g.gs_unit.r[REG_ONE] = V4{{1, 1, 1, 1}};
    setup_outmap(gsp.map);
    switch (gsp.mode) {
    case 0:  // point
        gsp.cur = 0;
        gsp.end = (regs[R::GS + R::SH_INPUT_CFG] & 0xf) + 1;
        break;
    case 1:  // variable primitive
        gsp.need_index = true;
        break;
    default: {  // fixed primitive
        u32 vnum = bits(regs[R::GS_CONFIG], 8, 4) + 1;
        gsp.begin = gsp.cur = bits(regs[R::GS_CONFIG], 16, 8);
        gsp.end = gsp.begin + gsp.vs_out_num * vnum;
        break;
    }
    }
}

// ---- geometry shaders as native code
// A geometry shader runs here in the interpreter, a couple of hundred cycles an instruction on a console: Luigi's Mansion: Dark Moon's rain
// (90 instructions for each of 1600 vertices a frame) took 28 ms of every frame (2026-11-13). The game's build can bring its programs as C
// (tools/pica_to_c.py, from the programs its runs logged: its own code, so only in a build made from the user's logs), which this finds by
// entry and a hash of the words each was made from, and runs instead; with none, the interpreter runs everything as before.
// These optional C symbols must have external linkage. Declaring them
// inside the anonymous namespace leaves GCC looking for namespace-mangled
// weak symbols instead of the generated C table, silently disabling it.
}  // namespace
extern "C" {
typedef void (*gs_emit_fn)(void *ctx, unsigned vid, unsigned prim, unsigned wind);
typedef int (*gs_native_fn)(float (*r)[4], unsigned *bank, unsigned char *cond, const unsigned char *b, const unsigned char (*ui)[4], gs_emit_fn emit,
                            void *ctx);
struct gs_native {
    unsigned long long code_hash, swizzle_hash;
    unsigned entry, end, nswizzles;
    const unsigned short *swizzles;
    gs_native_fn fn;
    unsigned independent, outmask;  // a run reads only what it wrote itself; and the outputs that are its own at every EMIT (pica_to_c.py)
};
extern const gs_native gs_native_table[] __attribute__((weak));
extern const unsigned gs_native_count __attribute__((weak));
}
#if defined(__WIIU__) && defined(RECOMP_MODULES)
static const gs_native *module_geometry;
static u32 module_geometry_count;
void set_module_geometry(const void *table, u32 count) {
    module_geometry = static_cast<const gs_native *>(table);
    module_geometry_count = count;
}
#endif
static_assert(sizeof(V4) == 16 && sizeof(bool) == 1, "the generated code takes the register file as floats, and bools as bytes");

namespace {
static u64 gs_fnv(u64 h, u32 w) {
    for (int i = 0; i < 4; i++) h = (h ^ ((w >> (8 * i)) & 0xff)) * 0x100000001b3ull;
    return h;
}

// the native program for this code at this entry, or none (remembered per decoded program and entry)
const gs_native *gs_native_find(const ShaderProgram *p, const ShaderSetup &s, u32 entry) {
    static std::vector<std::pair<std::pair<const ShaderProgram *, u32>, const gs_native *>> known;
    for (const auto &k : known)
        if (k.first.first == p && k.first.second == entry) return k.second;
    const gs_native *fn = nullptr;
#if defined(__WIIU__) && defined(RECOMP_MODULES)
    const auto *table = module_geometry;
    const u32 n = module_geometry_count;
#else
    const auto *table = gs_native_table;
    const u32 n = &gs_native_count ? gs_native_count : 0;
#endif
    for (u32 i = 0; i < n && !fn; i++) {
        const gs_native &t = table[i];
        if (t.entry != entry || t.end > s.code_size) continue;
        u64 h = 0xcbf29ce484222325ull;
        for (u32 a = t.entry; a < t.end; a++) h = gs_fnv(h, s.code[a]);
        if (h != t.code_hash) continue;
        h = 0xcbf29ce484222325ull;
        for (u32 k = 0; k < t.nswizzles; k++) h = gs_fnv(h, t.swizzles[k] < 4096 ? s.swizzle[t.swizzles[k]] : 0);
        if (h == t.swizzle_hash) fn = &t;
    }
    if (known.size() > 64) known.clear();
    known.push_back({{p, entry}, fn});
    if (fn) LOG("[vtx] geometry shader at %u runs as native code\n", entry);
    return fn;
}

// The emitter's three vertices as the assembler takes them, each mapped when it was emitted: a strip's vertex is in three triangles, and
// gs_emit_prim maps all three again for each. Dark Moon's rain before the mansion's gate emits 22 vertices a loop turn, and its EMITs were
// most of the 16 ms a flip its geometry shader still took as native code on a console (2026-11-14). A bit per slot that's current; none
// after the interpreter has run (its EMIT fills the emitter's buffer alone) or the output map may have changed.

// EMIT, as the interpreter does it (shader.cpp), with SETEMIT's three values passed in
void gs_native_emit(void *ctx, unsigned vid, unsigned prim, unsigned wind) {
    ShaderUnit &u = *(ShaderUnit *)ctx;
    static u32 sampled;
    // Parallel emitters have private buffers and must not update this shared
    // sampled timing accumulator. Their whole job is timed on the GPU thread.
    const bool timed = cpu_timing_enabled() && u.emitter && u.emitter->emit_prim == gs_emit_prim && (sampled++ & 15) == 0;
    const double t0 = timed ? now_ms() : 0;
    if (Emitter *e = u.emitter) {
        e->vertex_id = vid;
        e->prim_emit = prim;
        e->winding = wind;
        if (vid < 3) {
            u32 oi = 0;
            for (u32 reg = 0; reg < 16; reg++)
                if (e->output_mask & (1u << reg)) e->buf[vid][oi++] = u.r[REG_OUT + u.out_bank + reg];
            if (e->emit_prim == gs_emit_prim) {  // the draw's own emitter: straight to the assembler
                map_vertex(gsp.map, e->buf[vid], gs_mapped[vid]);
                gs_mapped_ok |= 1u << vid;
                if (prim) {
                    for (u32 i = 0; i < 3; i++)
                        if (!(gs_mapped_ok >> i & 1)) {
                            map_vertex(gsp.map, e->buf[i], gs_mapped[i]);
                            gs_mapped_ok |= 1u << i;
                        }
                    if (wind) g.pa.winding = true;
                    pa_submit3(gs_mapped[0], gs_mapped[1], gs_mapped[2]);
                    if (cpu_timing_enabled()) vtx_cpu.geometry_prims++;
                }
            } else if (prim && e->emit_prim) {
                e->emit_prim(e);
            }
        }
    }
    u.out_bank ^= 16;
    if (timed) vtx_cpu.geometry_emit_ms += (now_ms() - t0) * 16;
}

void gs_run() {
    const ShaderProgram *p = shader_get_program(g.gs);
    shader_copy_uniforms(g.gs_unit, g.gs);
    const u32 entry = g.regs[R::GS + R::SH_ENTRY] & 0xffff;
    const gs_native *fn = gs_native_find(p, g.gs, entry);
    ShaderUnit &u = g.gs_unit;
    const double t0 = cpu_timing_enabled() ? now_ms() : 0;
    if (!fn || !fn->fn((float (*)[4])u.r, &u.out_bank, (unsigned char *)u.cond, (const unsigned char *)g.gs.b, (const unsigned char (*)[4])g.gs.i, gs_native_emit, &u)) {
        gs_mapped_ok = 0;
        shader_run(p, u, g.gs, entry);
    }
    if (t0 != 0) vtx_cpu.geometry_gs_ms += now_ms() - t0;
    g.gs.b[15] = true;
}

// ---- a draw's geometry shader runs, shared between threads
// Each run of a program that reads only what it wrote itself (gs_native::independent) can be made on any thread: the runs are dealt out in
// chunks, each thread with a register file and an emitter of its own that keeps the primitives, and the primitives then go to the assembler
// in the order one thread would have made them. Dark Moon's rain is 590 runs and 3500 triangles a frame, 13 ms of a console's GPU thread
// even as native code (2026-11-14); core 0's worker takes half.
struct GsPrim {
    OutVertex v[3];
    bool winding;
};
struct GsParEmitter {
    Emitter e;  // first: emit_prim gets a pointer to it
    std::vector<GsPrim> *sink;
};
void gs_par_emit_prim(Emitter *e) {
    auto *pe = (GsParEmitter *)e;
    pe->sink->emplace_back();
    GsPrim &p = pe->sink->back();
    for (u32 i = 0; i < 3; i++) map_vertex(gsp.map, e->buf[i], p.v[i]);
    p.winding = e->winding;
}

void gs_submit_vertex(const V4 *in);
// vs_out: n vertices' shaded outputs, 16 registers apiece. True if it took them all (false: nothing done, the usual way runs them)
bool gs_run_shared(const V4 *vs_out, u32 n) {
    if (!g_gs_shared || gsp.mode != 2 || !gsp.vs_out_num || gsp.cur != gsp.begin || gsp.end > 96 || gsp.end <= gsp.begin) return false;
    const u32 slots = gsp.end - gsp.begin, per = slots / gsp.vs_out_num;
    if (!per || per * gsp.vs_out_num != slots || n < per) return false;
    const ShaderProgram *p = shader_get_program(g.gs);
    const gs_native *t = gs_native_find(p, g.gs, g.regs[R::GS + R::SH_ENTRY] & 0xffff);
    if (!t || !t->independent || (g.gs_emitter.output_mask & ~t->outmask)) return false;
    static bool reported;
    if (!reported) { reported=true; LOG("[vtx] independent geometry shared across %u workers, %u invocations\n",pool_threads(),n/per); }
    const double started = cpu_timing_enabled() ? now_ms() : 0;
    const u32 runs = n / per;
    constexpr u32 kRuns = 16;
    const u32 chunks = (runs + kRuns - 1) / kRuns;
    static std::vector<std::vector<GsPrim>> made;
    static std::vector<ShaderUnit> punits;
    static std::vector<GsParEmitter> pemit;
    if (made.size() < chunks) made.resize(chunks);
    if (punits.size() < pool_threads()) {
        punits.resize(pool_threads());
        pemit.resize(pool_threads());
    }
    static std::vector<u8> fresh;  // per thread: its register file has this draw's uniforms
    fresh.assign(pool_threads(), 0);
    std::atomic<bool> declined{false};
    const u32 vs_out_num = gsp.vs_out_num, begin = gsp.begin;
    parallel_for(chunks, [&](u32 c, u32 tid) {
        ShaderUnit &u = punits[tid];
        GsParEmitter &pe = pemit[tid];
        if (!fresh[tid]) {
            fresh[tid] = 1;
            memset(&u, 0, sizeof u);
            shader_copy_uniforms(u, g.gs);
            u.r[REG_ONE] = V4{{1, 1, 1, 1}};
            memset(&pe.e, 0, sizeof pe.e);
            pe.e.output_mask = g.gs_emitter.output_mask;
            pe.e.emit_prim = gs_par_emit_prim;
            u.emitter = &pe.e;
        }
        std::vector<GsPrim> &out = made[c];
        out.clear();
        pe.sink = &out;
        for (u32 r = c * kRuns, e = std::min(runs, r + kRuns); r < e; r++) {
            for (u32 v = 0; v < per; v++)
                for (u32 k = 0; k < vs_out_num; k++) u.r[REG_UNI + begin + v * vs_out_num + k] = vs_out[(size_t)(r * per + v) * 16 + k];
            if (!t->fn((float (*)[4])u.r, &u.out_bank, (unsigned char *)u.cond, (const unsigned char *)g.gs.b, (const unsigned char (*)[4])g.gs.i, gs_native_emit, &u)) {
                declined = true;
                return;
            }
        }
    });
    if (declined) return false;  // its bools say another path: nothing has reached the assembler yet
    for (u32 c = 0; c < chunks; c++)
        for (const GsPrim &pr : made[c]) {
            if (cpu_timing_enabled()) vtx_cpu.geometry_prims++;
            if (pr.winding) g.pa.winding = true;
            for (u32 i = 0; i < 3; i++) pa_submit(pr.v[i]);
        }
    // Serial submission leaves the last complete primitive's inputs in the
    // shared GS uniforms. Later draws and checkpoints must see the same data.
    for (u32 v = 0; v < per; v++)
        for (u32 k = 0; k < vs_out_num; k++)
            g.gs.f[begin + v * vs_out_num + k] = vs_out[(size_t)((runs - 1) * per + v) * 16 + k];
    g.gs.b[15] = true;
    for (u32 i = runs * per; i < n; i++) gs_submit_vertex(vs_out + (size_t)i * 16);  // the start of a primitive the next draw goes on with
    if (started) vtx_cpu.geometry_gs_ms += now_ms() - started;
    return true;
}

void gs_submit_index(u32 val) {
    g.gs.f[0] = V4{{(float)val, (float)val, (float)val, (float)val}};
    gsp.cur = 1;
    gsp.main_num = g.regs[R::GS_VAR_MAIN_NUM] + 1;
    gsp.total_num = val;
    gsp.need_index = false;
}

void gs_submit_vertex(const V4 *in) {
    switch (gsp.mode) {
    case 0:
        for (u32 i = 0; i < gsp.vs_out_num && gsp.cur < 16; i++) gsp.buffer[gsp.cur++] = in[i];
        if (gsp.cur >= gsp.end) {
            gsp.cur = 0;
            load_inputs(g.gs_unit, R::GS, gsp.buffer);
            gs_run();
        }
        break;
    case 1:
        if (gsp.main_num) {
            for (u32 i = 0; i < gsp.vs_out_num && gsp.cur < 96; i++) g.gs.f[gsp.cur++] = in[i];
            gsp.main_num--;
        } else if (gsp.cur < 96) {
            g.gs.f[gsp.cur++] = in[0];
        }
        if (--gsp.total_num == 0) {
            gsp.need_index = true;
            gs_run();
        }
        break;
    default:
        for (u32 i = 0; i < gsp.vs_out_num && gsp.cur < 96; i++) g.gs.f[gsp.cur++] = in[i];
        if (gsp.cur >= gsp.end) {
            gsp.cur = gsp.begin;
            gs_run();
        }
        break;
    }
}

// ---------------------------------------------------------------- batched vertex shading
std::vector<ShaderUnit> units;
std::vector<u64> unit_draw;
u64 draw_counter = 0;
std::vector<u32> idx_list, uniq, slot_of;
std::vector<u32> stamp;
u32 stamp_cur = 0;
std::vector<OutVertex> outv;
std::vector<SV> outsv;
std::vector<u32> outcode;

ShaderUnit &unit_for(u32 tid) {
    if (unit_draw[tid] != draw_counter) {
        shader_unit_init(units[tid], g.vs);
        unit_draw[tid] = draw_counter;
    }
    return units[tid];
}
}  // namespace

void pa_reconfigure(u32 topology) {
    pa_reset();
    g.pa.topology = topology;
}
void pa_reset() {
    g.pa.index = 0;
    g.pa.strip_ready = false;
    g.pa.winding = false;
}

void vtx_reset_immediate() {
    g.imm_attr = 0;
    g.imm_reset_gs = true;
    g.imm_n = 0;
}

u64 vtx_immediate_cpu_runs;
static void immediate_cpu_vertex(const V4 *inputs) {
    vtx_finish_jobs();
    cur_ds = draw_state();
    static ShaderUnit u;
    shader_unit_init(u, g.vs);
    load_inputs(u, R::VS, inputs);
    ++vtx_immediate_cpu_runs;
    shader_run(shader_get_program(g.vs), u, g.vs, g.regs[R::VS + R::SH_ENTRY] & 0xffff);
    V4 buf[16];
    gather_outputs(u, g.regs[R::VS + R::SH_OUTMASK] & 0xffff, buf);
    if (g.imm_reset_gs) {
        gs_reconfigure();
        g.imm_reset_gs = false;
    }
    if (gsp.active) {
        gs_submit_vertex(buf);
    } else {
        OutMap m;
        setup_outmap(m);
        OutVertex v;
        map_vertex(m, buf, v);
        pa_submit(v);
    }
}

namespace {
struct FallbackHotspot {u64 key=0,vertices=0,tasks=0,draws=0;u32 entry=0;GpuFallbackWhy why=GPUF_MISSING_VS;double task_ms=0,max_task_ms=0;};
std::array<FallbackHotspot,64> fallback_hotspots{};
u32 fallback_hotspot_count=0,fallback_hotspot_dropped=0;
void note_fallback_hotspot(u64 key,u32 entry,GpuFallbackWhy why,u32 vertices,double ms, bool geometry_draw = false) {
    u32 i=0;
    for(;i<fallback_hotspot_count;++i)if(fallback_hotspots[i].key==key&&fallback_hotspots[i].entry==entry&&fallback_hotspots[i].why==why)break;
    if(i==fallback_hotspot_count){
        if(i==fallback_hotspots.size()){++fallback_hotspot_dropped;return;}
        ++fallback_hotspot_count;fallback_hotspots[i]={};fallback_hotspots[i].key=key;fallback_hotspots[i].entry=entry;fallback_hotspots[i].why=why;
    }
    auto &h=fallback_hotspots[i];h.vertices+=vertices;h.draws += geometry_draw;h.tasks += !geometry_draw;h.task_ms+=ms;h.max_task_ms=std::max(h.max_task_ms,ms);
}
#ifdef __WIIU__
struct GeometryFallbackTimer {
    u64 key;
    u32 entry, vertices;
    GpuFallbackWhy why;
    double start;

    ~GeometryFallbackTimer() {
        if (start != 0)
            note_fallback_hotspot(key, entry, why, vertices, now_ms() - start, true);
    }
};
#endif
}
void vtx_report_hotspots() {
    std::sort(fallback_hotspots.begin(),fallback_hotspots.begin()+fallback_hotspot_count,[](const auto &a,const auto &b){return a.task_ms>b.task_ms;});
    for(u32 i=0;i<std::min<u32>(fallback_hotspot_count,6);++i){const auto &h=fallback_hotspots[i];
        if (h.draws) {
            char line[256];
            snprintf(line, sizeof line, "[geometry-hot] key %016llx entry %u reason %u vertices %llu draws %llu elapsed-ms %.3f max-draw-ms %.3f\n",
                     (unsigned long long)h.key, h.entry, (u32)h.why,
                     (unsigned long long)h.vertices, (unsigned long long)h.draws, h.task_ms, h.max_task_ms);
            LOG("%s", line);
#ifdef __WIIU__
            wiiu::gfx_shader_profile(line);
#endif
            continue;
        }
        LOG("[fallback-hot] key %016llx entry %u reason %u vertices %llu tasks %llu summed-task-ms %.2f max-task-ms %.2f\n",(unsigned long long)h.key,h.entry,(u32)h.why,(unsigned long long)h.vertices,(unsigned long long)h.tasks,h.task_ms,h.max_task_ms);
    }
    if(fallback_hotspot_dropped)LOG("[fallback-hot] bounded report omitted %u task samples\n",fallback_hotspot_dropped);
    fallback_hotspot_count=fallback_hotspot_dropped=0;
}

#ifdef __WIIU__
namespace {
V4 immediate_inputs[96][16];
u32 immediate_count;
}
#endif

void vtx_flush_immediate() {
#ifdef __WIIU__
    const u32 count = immediate_count;
    if (!count) return;
    immediate_count = 0;
    vtx_finish_jobs();  // older CPU jobs precede the native draw
    cur_ds = draw_state();
    if (g.imm_reset_gs) {
        gs_reconfigure();
        g.imm_reset_gs = false;
    }
    u32 done = 0;
    const u32 whole = count / 3 * 3;
    if (whole && !cur_ds->skip && !cur_ds->shadow_mode && !cur_ds->gas && cur_ds->rt.color_addr &&
        pptr(cur_ds->rt.color_addr) && !(cur_ds->rt.color_fmt & 0x80)) {
        Gx2Draw d{};
        d.num_attr = 16;  // the whole immediate latch, including attributes not sent by this vertex
        d.in_maxi = g.regs[R::VS + R::SH_INPUT_CFG] & 0xf;
        d.in_map = (u64)g.regs[R::VS + R::SH_PERM_LO] | (u64)g.regs[R::VS + R::SH_PERM_HI] << 32;
        d.topology = g.pa.topology;
        d.count = whole;
        d.prog = shader_get_program(g.vs);
        d.entry = g.regs[R::VS + R::SH_ENTRY] & 0xffff;
        d.ds = cur_ds;
        OutMap om;
        setup_outmap(om);
        u32 out_reg[16], nout = 0;
        const u32 mask = g.regs[R::VS + R::SH_OUTMASK] & 0xffff;
        for (u32 r = 0; r < 16; r++) if (mask & (1u << r)) out_reg[nout++] = r;
        for (u32 i = 0; i < 24; i++) {
            const s32 s = om.slot_src[i];
            d.slot_src[i] = s >= 0 && (u32)(s >> 2) < nout ? (s8)(out_reg[s >> 2] * 4 + (s & 3)) : -1;
        }
        const bool flip = g.pa.topology == 3 && g.pa.winding;
        if (flip) std::swap(immediate_inputs[0], immediate_inputs[1]);
        const bool taken = gx2_draw(d, immediate_inputs[0]);
        if (flip) std::swap(immediate_inputs[0], immediate_inputs[1]);
        if (taken) {
            done = whole;
            if (g.pa.topology == 3) g.pa.winding = false;
        }
    }
    // A continuation needs shaded outputs from the old state, before the pending register write.
    for (u32 i = done; i < count; i++) immediate_cpu_vertex(immediate_inputs[i]);
#endif
}

void vtx_immediate_vertex() {
#ifdef __WIIU__
    const bool gs_active = g.imm_reset_gs ? (g.regs[R::GS_MISC] & 3) == 2 : gsp.active;
    if (!gs_active && (g.pa.topology == 0 || g.pa.topology == 3) && g.pa.index == 0 && !g.pa.strip_ready) {
        memcpy(immediate_inputs[immediate_count++], g.imm_vertex, sizeof g.imm_vertex);
        if (immediate_count == 96) vtx_flush_immediate();
        return;
    }
#endif
    immediate_cpu_vertex(g.imm_vertex);
}


// ---------------------------------------------------------------- deferred draws
// Draws without a geometry shader are recorded as jobs (with a snapshot of everything the vertex
// stage needs) and processed in parallel when the batch is flushed: vertex shading in chunks of
// vertices, triangle setup in chunks of triangles, then binning in submission order.
namespace {
struct DrawJob {
    const DrawState *ds;
    Loader L;
    OutMap m;
    const ShaderProgram *prog;
    u32 entry, outmask, in_maxi;
    u64 fallback_key;
    GpuFallbackWhy fallback_why;
    u64 in_map;
    V4 f[96];
    bool b[16];
    u8 iu[4][4];
    V4 defaults[16];  // fixed vertex attributes at draw time
    std::vector<u32> uniq;   // unique vertex ids to shade
    std::vector<u32> tris;   // slot triples
    std::vector<OutVertex> outv;
    std::vector<SV> outsv;
    std::vector<u32> outcode;
    s32 pa_buf[2];           // slots that remain buffered in the primitive assembler (-1 none)
};
std::vector<std::unique_ptr<DrawJob>> jobs;
u32 njobs = 0;
u32 pending_indices = 0;

struct Task {
    u32 job, begin, end;
    TriSink out;
    double shade_ms=0;
};
std::vector<Task> shade_tasks, setup_tasks;

std::vector<ShaderUnit> junits;
std::vector<const DrawJob *> junit_job;

ShaderUnit &unit_for_job(u32 tid, const DrawJob &j) {
    if (junit_job[tid] != &j) {
        // fresh unit per draw (as before deferral): unwritten registers read as zero
        ShaderUnit &u = junits[tid];
        memset(&u, 0, sizeof(u));
        memcpy(&u.r[REG_UNI], j.f, sizeof(j.f));
        u.r[REG_ONE] = V4{{1, 1, 1, 1}};
        junit_job[tid] = &j;
    }
    return junits[tid];
}

std::vector<ShaderUnit4 *> junits4;

void shade_range(DrawJob &j, u32 begin, u32 end, u32 tid) {
    const bool fresh = junit_job[tid] != &j;
    ShaderUnit &u = unit_for_job(tid, j);
    V4 in[16], buf[16];
    u32 k = begin;
    if (g_cpu_vs_simd.load(std::memory_order_relaxed) && shader_program_simd(j.prog)) {
        ShaderUnit4 &u4 = *junits4[tid];
        if (fresh) shader_unit4_reset(&u4);
        u32 inmask = 0;
        for (u32 a = 0; a <= j.in_maxi; a++) inmask |= 1u << ((j.in_map >> (4 * a)) & 0xf);
        V4 in4[4][16], out4[4][16];
        for (; k + 4 <= end; k += 4) {
            for (u32 l = 0; l < 4; l++) {
                load_vertex(j.L, j.uniq[k + l], in, j.defaults);
                for (u32 a = 0; a <= j.in_maxi; a++) in4[l][(j.in_map >> (4 * a)) & 0xf] = in[a];
            }
            if (!shader_run4(j.prog, u4, j.f, j.b, j.iu, j.entry, in4, inmask, out4, j.outmask)) {
                // lanes diverged: scalar interpreter for these four vertices
                if (g_trace) LOG("gpu trace: simd fallback (prog %p)\n", (const void *)j.prog);
                for (u32 l = 0; l < 4; l++) {
                    for (u32 r = 0; r < 16; r++)
                        if (inmask & (1u << r)) u.r[REG_IN + r] = in4[l][r];
                    shader_run(j.prog, u, j.b, j.iu, j.entry);
                    for (u32 r = 0; r < 16; r++) out4[l][r] = u.r[REG_OUT + r];
                }
            }
            for (u32 l = 0; l < 4; l++) {
                u32 o = 0;
                for (u32 r = 0; r < 16; r++)
                    if (j.outmask & (1u << r)) buf[o++] = out4[l][r];
                map_vertex(j.m, buf, j.outv[k + l]);
                if (!metal_active()) raster_prepare_vertex(*j.ds, j.outv[k + l], j.outsv[k + l], j.outcode[k + l]);
            }
        }
    }
    for (; k < end; k++) {
        load_vertex(j.L, j.uniq[k], in, j.defaults);
        for (u32 a = 0; a <= j.in_maxi; a++) u.r[REG_IN + ((j.in_map >> (4 * a)) & 0xf)] = in[a];
        shader_run(j.prog, u, j.b, j.iu, j.entry);
        gather_outputs(u, j.outmask, buf);
        map_vertex(j.m, buf, j.outv[k]);
        if (!metal_active()) raster_prepare_vertex(*j.ds, j.outv[k], j.outsv[k], j.outcode[k]);
    }
}

void setup_range(DrawJob &j, u32 begin, u32 end, TriSink &out) {
    raster_set_sink(&out);
    const u32 *t = j.tris.data();
    for (u32 k = begin; k < end; k++) {
        const u32 a = t[3 * k], b = t[3 * k + 1], c = t[3 * k + 2];
        if (j.outcode[a] | j.outcode[b] | j.outcode[c])
            raster_triangle(j.ds, j.outv[a], j.outv[b], j.outv[c]);
        else
            raster_triangle_sv(j.ds, j.outsv[a], j.outsv[b], j.outsv[c]);
    }
    raster_set_sink(nullptr);
}
}  // namespace

bool vtx_jobs_pending() { return njobs != 0; }

void vtx_finish_jobs() {
    if (!njobs) return;
    if (junits.empty()) {
        junits.resize(pool_threads());
        junit_job.assign(pool_threads(), nullptr);
        for (auto &u : junits) memset(&u, 0, sizeof(u));
        for (u32 t = 0; t < pool_threads(); t++) junits4.push_back(shader_unit4_new());
    }
    for (auto &p : junit_job) p = nullptr;
    if (g_trace) LOG("gpu trace: finish %u jobs, %u indices\n", njobs, pending_indices);
#ifdef __WIIU__
    VtxCpuTimer timed{VCPU_NO_SHADER};  // there, only draws without a compiled vertex shader become jobs
#endif
    double t0 = g_stats ? now_ms() : 0;
    // vertex shading
    constexpr u32 VCHUNK = 64, TCHUNK = 96;
    shade_tasks.clear();
    for (u32 ji = 0; ji < njobs; ji++) {
        DrawJob &j = *jobs[ji];
        const u32 nu = (u32)j.uniq.size();
        j.outv.resize(nu);
        j.outsv.resize(nu);
        j.outcode.resize(nu);
        for (u32 b = 0; b < nu; b += VCHUNK) shade_tasks.push_back({ji, b, std::min(nu, b + VCHUNK), {}});
    }
    const bool collect_hotspots=cpu_timing_enabled();
    parallel_for((u32)shade_tasks.size(), [&](u32 i, u32 tid) {
        Task &t = shade_tasks[i];
        const double started=collect_hotspots ? now_ms() : 0;
        shade_range(*jobs[t.job], t.begin, t.end, tid);
        t.shade_ms=collect_hotspots ? now_ms()-started : 0;
    });
    if(collect_hotspots)for(const auto &task:shade_tasks) {
        if (task.shade_ms>0) {
            const DrawJob &job=*jobs[task.job];
            note_fallback_hotspot(job.fallback_key,job.entry,job.fallback_why,task.end-task.begin,task.shade_ms);
        }
    }
    double t1 = g_stats ? now_ms() : 0;
    if (metal_active()) {
        // the Metal backend clips and sets up triangles itself: hand it the shaded vertices
        MBatch &mb = raster_mbatch();
        for (u32 ji = 0; ji < njobs; ji++) {
            const DrawJob &j = *jobs[ji];
            const u32 base = (u32)mb.cverts.size(), first = (u32)mb.idx.size();
            mb.cverts.insert(mb.cverts.end(), j.outv.begin(), j.outv.end());
            for (u32 t : j.tris) mb.idx.push_back((base + t) | MIDX_CPU);
            mb.add_seg(j.ds, first);
        }
        const DrawJob &last = *jobs[njobs - 1];
        for (u32 k = 0; k < 2; k++)
            if (last.pa_buf[k] >= 0) g.pa.buf[k] = last.outv[last.pa_buf[k]];
        njobs = 0;
        pending_indices = 0;
        if (g_stats) g_t_shade += now_ms() - t0;
        return;
    }
    // triangle setup
    u32 ntasks = 0;
    for (u32 ji = 0; ji < njobs; ji++) {
        const u32 nt = (u32)jobs[ji]->tris.size() / 3;
        for (u32 b = 0; b < nt; b += TCHUNK) {
            if (ntasks >= setup_tasks.size()) setup_tasks.emplace_back();
            Task &t = setup_tasks[ntasks++];
            t.job = ji;
            t.begin = b;
            t.end = std::min(nt, b + TCHUNK);
            t.out.clear();
        }
    }
    parallel_for(ntasks, [&](u32 i, u32) {
        Task &t = setup_tasks[i];
        setup_range(*jobs[t.job], t.begin, t.end, t.out);
    });
    // bin in submission order
    for (u32 i = 0; i < ntasks; i++) raster_append(setup_tasks[i].out);
    // vertices left in the primitive assembler by the last draw
    const DrawJob &last = *jobs[njobs - 1];
    for (u32 k = 0; k < 2; k++)
        if (last.pa_buf[k] >= 0) g.pa.buf[k] = last.outv[last.pa_buf[k]];
    njobs = 0;
    pending_indices = 0;
    if (g_stats) {
        double t2 = now_ms();
        g_t_shade += t1 - t0;
        g_t_setup += t2 - t1;
    }
}


// ---------------------------------------------------------------- Metal vertex shading
namespace {
bool gpu_vs = false;  // vertex programs run as Metal compute kernels (GPU_CPU_VS=1: on the CPU)
u64 st_gpu_draws = 0, st_cpu_draws = 0;

// Shades a draw's vertices with the program's compute kernel: copies the vertex arrays it reads and
// appends the draw to the Metal batch. False if the kernel is not ready (the CPU shades the draw).
bool gpu_draw(const Loader &L, const ShaderProgram *prog, u32 entry, u32 outmask, bool indexed, u32 n) {
    const void *kernel = metal_vs_kernel(prog, entry, g.vs);
    if (!kernel) return false;
    vtx_finish_jobs();  // CPU-shaded draws queued before this one go first
    MBatch &mb = raster_mbatch();
    const u32 *regs = g.regs;
    // unique vertices
    const u32 vids_off = (u32)mb.vids.size();
    std::vector<u32> &slots = idx_list;
    u32 minv = ~0u, maxv = 0;
    if (indexed) {
        if (++stamp_cur == 0) {
            std::fill(stamp.begin(), stamp.end(), 0);
            stamp_cur = 1;
        }
        for (u32 i = 0; i < n; i++) {
            const u32 v = idx_list[i] & 0xffff;
            if (stamp[v] != stamp_cur) {
                stamp[v] = stamp_cur;
                slot_of[v] = (u32)mb.vids.size() - vids_off;
                mb.vids.push_back(v);
                minv = std::min(minv, v);
                maxv = std::max(maxv, v);
            }
            slots[i] = slot_of[v];
        }
    } else {
        for (u32 i = 0; i < n; i++) {
            mb.vids.push_back(idx_list[i]);
            slots[i] = i;
        }
        minv = n ? idx_list[0] : 0;
        maxv = n ? idx_list[n - 1] : 0;
    }
    const u32 nverts = (u32)mb.vids.size() - vids_off;
    if (!nverts) return true;
    mb.jobs.emplace_back();
    GpuVsJob &job = mb.jobs.back();
    job.kernel = kernel;
    job.vids_off = vids_off;
    VsParamsG &P = job.p;
    memcpy(P.f, g.vs.f, sizeof(P.f));
    memcpy(P.defaults, g.default_attr, sizeof(P.defaults));
    // vertex arrays: the byte ranges the draw reads, merged where attributes interleave
    struct Range { u32 start, end, attr; };
    Range rs[16];
    u32 nr = 0;
    for (u32 i = 0; i < 16; i++) {
        VsAttrG &A = P.attr[i];
        A = VsAttrG{0, 0, 0, 0};
        if (i >= L.num) continue;
        const LoaderAttr &la = L.a[i];
        if (la.is_default) {
            A.elems = 5;
            continue;
        }
        if (la.elems == 0) continue;
        const u32 es = la.fmt == 3 ? 4 : la.fmt == 2 ? 2 : 1;
        const u32 start = L.base + la.offset + la.stride * minv;
        const u32 end = L.base + la.offset + la.stride * maxv + es * la.elems;
        if (!pptr(start) || !pptr(end - 1) || pptr(end - 1) - pptr(start) != end - 1 - start) continue;
        A.stride = la.stride;
        A.fmt = la.fmt;
        A.elems = la.elems;
        rs[nr++] = {start, end, i};
    }
    std::sort(rs, rs + nr, [](const Range &a, const Range &b) { return a.start < b.start; });
    for (u32 i = 0; i < nr;) {
        u32 j = i + 1, end = rs[i].end;
        while (j < nr && rs[j].start <= end + 64) end = std::max(end, rs[j++].end);
        const u32 at = (u32)mb.vdata.size();
        mb.vdata.resize(at + ((end - rs[i].start + 3) & ~3u));
        memcpy(&mb.vdata[at], pptr(rs[i].start), end - rs[i].start);
        for (u32 k = i; k < j; k++) {
            const LoaderAttr &la = L.a[rs[k].attr];
            P.attr[rs[k].attr].offset = (s32)(at + (rs[k].start - rs[i].start)) - (s32)(la.stride * minv);
        }
        i = j;
    }
    // input registers, output slots, integer and boolean uniforms
    for (auto &r : P.reg_attr) r = -1;
    const u32 in_maxi = regs[R::VS + R::SH_INPUT_CFG] & 0xf;
    const u64 in_map = (u64)regs[R::VS + R::SH_PERM_LO] | ((u64)regs[R::VS + R::SH_PERM_HI] << 32);
    for (u32 a = 0; a <= in_maxi; a++) P.reg_attr[(in_map >> (4 * a)) & 0xf] = a < L.num ? (s32)a : -1;
    OutMap m;
    setup_outmap(m);
    u32 out_reg[16], nout = 0;
    for (u32 r = 0; r < 16; r++)
        if (outmask & (1u << r)) out_reg[nout++] = r;
    for (u32 i = 0; i < 24; i++) {
        const s32 s = m.slot_src[i];
        P.slot_src[i] = s >= 0 && (u32)(s >> 2) < nout ? (s32)(out_reg[s >> 2] * 4 + (s & 3)) : -1;
    }
    for (u32 k = 0; k < 4; k++)
        for (u32 c = 0; c < 4; c++) P.iu[k][c] = g.vs.i[k][c];
    P.b = 0;
    for (u32 k = 0; k < 16; k++) P.b |= (u32)g.vs.b[k] << k;
    P.nverts = nverts;
    P.out_base = mb.gpu_verts;
    P.first = 0;
    mb.gpu_verts += nverts;
    // primitive assembly on slots
    PrimAssembler &pa = g.pa;
    const u32 first = (u32)mb.idx.size(), ob = P.out_base;
    u32 bi[2] = {0, 0}, index = 0;
    bool ready = false;
    if (pa.topology == 1 || pa.topology == 2) {
        const bool strip = pa.topology == 1;
        for (u32 i = 0; i < n; i++) {
            const u32 v = slots[i];
            if (ready) mb.idx.insert(mb.idx.end(), {ob + bi[0], ob + bi[1], ob + v});
            bi[index] = v;
            ready |= index == 1;
            index = strip ? !index : 1;
        }
    } else {
        const u32 nt = (n / 3) * 3;
        for (u32 i = 0; i < nt; i++) mb.idx.push_back(ob + slots[i]);
        for (u32 i = nt; i < n; i++) bi[index++] = slots[i];
    }
    mb.add_seg(cur_ds, first);
    // vertices carried over to a following draw: shade those on the CPU
    pa.index = index;
    pa.strip_ready = ready;
    for (u32 k = 0; k < 2; k++) {
        const bool keep = (pa.topology == 1 || pa.topology == 2) ? (ready || k < index) : k < index;
        if (!keep) continue;
        ShaderUnit &u = unit_for(0);
        V4 in[16], buf[16];
        load_vertex(L, mb.vids[vids_off + bi[k]], in);
        load_inputs(u, R::VS, in);
        shader_run(prog, u, g.vs, entry);
        gather_outputs(u, outmask, buf);
        map_vertex(m, buf, pa.buf[k]);
    }
    if (g_stats) st_gpu_draws++;
    return true;
}
}  // namespace

void vtx_draw(bool indexed) {
    cur_ds = draw_state();
    if (units.empty()) {
        gpu_vs = metal_active() && !getenv("GPU_CPU_VS");
        units.resize(pool_threads());
        unit_draw.assign(pool_threads(), ~0ull);
        stamp.assign(65536, 0);
        slot_of.resize(65536);
    }
    draw_counter++;
    const u32 *regs = g.regs;
    Loader L;
    setup_loader(L);
    u32 n = regs[R::NUM_VERTICES];
    if (n > (1u << 20)) {
        LOG("gpu: draw with %u vertices ignored\n", n);
        return;
    }
    const u32 entry = regs[R::VS + R::SH_ENTRY] & 0xffff;
    const u32 outmask = regs[R::VS + R::SH_OUTMASK] & 0xffff;
    const ShaderProgram *prog = shader_get_program(g.vs);
    gs_reconfigure();

    // vertex ids
    const auto fill_ids = [&]() -> bool {
        idx_list.resize(n);
        if (indexed) {
            const u32 ia = regs[R::INDEX_ARRAY];
            const u8 *ip = pptr(L.base + (ia & 0x0fffffff));
            if (!ip) return false;
            if (ia >> 31) {
                for (u32 i = 0; i < n; i++) {
                    u16 v;
                    memcpy(&v, ip + 2 * i, 2);
                    idx_list[i] = le16(v);
                }
            } else {
                for (u32 i = 0; i < n; i++) idx_list[i] = ip[i];
            }
        } else {
            const u32 off = regs[R::VERTEX_OFFSET];
            for (u32 i = 0; i < n; i++) idx_list[i] = i + off;
        }
        return true;
    };
#ifdef __WIIU__
    // the GX2 path below reads the indices itself
    const bool gx2_path = !gsp.active && !cur_ds->skip && g.pa.index == 0 && !g.pa.strip_ready;
    if (!gx2_path && !fill_ids()) return;
#else
    if (!fill_ids()) return;
#endif

#ifdef __WIIU__
    auto fill_gx2_draw = [&](Gx2Draw &d) {
        d.base = L.base;
        d.num_attr = L.num;
        for (u32 i = 0; i < 16; i++) {
            d.attr[i].offset = L.a[i].offset;
            d.attr[i].stride = L.a[i].stride;
            d.attr[i].fmt = L.a[i].fmt;
            d.attr[i].elems = L.a[i].elems;
            d.attr[i].is_default = L.a[i].is_default;
        }
        d.in_maxi = regs[R::VS + R::SH_INPUT_CFG] & 0xf;
        d.in_map = (u64)regs[R::VS + R::SH_PERM_LO] | ((u64)regs[R::VS + R::SH_PERM_HI] << 32);
        d.topology = g.pa.topology;
        d.indexed = indexed;
        d.count = n;
        d.index_addr = indexed ? L.base + (regs[R::INDEX_ARRAY] & 0x0fffffff) : 0;
        d.index_u16 = indexed && (regs[R::INDEX_ARRAY] >> 31);
        d.first = indexed ? 0 : regs[R::VERTEX_OFFSET];
        d.prog = prog;
        d.entry = entry;
        d.ds = cur_ds;
    };
#endif
    if (gsp.active) {
#ifdef RECOMP_VS_LOG
        {
            extern void vs_log(const ShaderProgram *, u32, const ShaderSetup &, const s8 *);
            extern void fs_log(const DrawState &);
            s8 slots[24];
            memset(slots, kOutlineSlot, sizeof slots);
            vs_log(prog, entry, g.vs, slots);
            fs_log(*cur_ds);
        }
#endif
#ifdef __WIIU__
        // Level-5's outlines take about 25 us a vertex here, far too slow: on the GPU they're the mesh itself, pushed out the same way behind the model
        u32 color_reg, thick_reg;
        if (gsp.mode == 0 && gsp.end == 3 && outmask == 7 && indexed && !g.gs.b[0] && (regs[R::GS + R::SH_PERM_LO] & 0xfff) == 0x210 &&
            shader_outline_gs(shader_get_program(g.gs), &color_reg, &thick_reg)) {
            Gx2Draw d;
            fill_gx2_draw(d);
            memset(d.slot_src, kOutlineSlot, sizeof d.slot_src);
            d.outline_color = g.gs.f[color_reg].v;
            d.outline_thick = g.gs.f[thick_reg].v;
            d.outline_scale_w = g.gs.b[1];
            if (gx2_draw(d)) return;
        }
        // A geometry shader that makes each vertex a few triangles (Mario Kart 7's particles): the vertex shader and it run on the GPU, a
        // corner a vertex (gen_gsx_glsl), the CPU only reading the vertices' inputs. So does one that takes a primitive's vertices in its
        // float uniforms (fixed-primitive mode: Luigi's Mansion 2's rain), for draws of whole primitives. One whose runs read bool 15 (set
        // after the first) stays here, as does a draw whose pair no build made yet (in the miss list for the next one).
        u64 geometry_key = 0;
        GpuFallbackWhy geometry_reason = GPUF_LIMIT;
        const bool point = gsp.mode == 0 && gsp.end <= gsp.vs_out_num && gsp.end <= (u32)__builtin_popcount(outmask);
        const u32 run_vertices = gsp.mode >= 2 ? (gsp.end - gsp.begin) / gsp.vs_out_num : 0;
        const bool fixed = run_vertices >= 1 && run_vertices <= 4 && gsp.end <= 96 && n % run_vertices == 0 && gsp.vs_out_num <= (u32)__builtin_popcount(outmask);
        if ((point || fixed) && g.pa.index == 0 && (g.pa.topology == 0 || g.pa.topology == 3)) {
            const ShaderProgram *gp = shader_get_program(g.gs);
            const u32 gentry = regs[R::GS + R::SH_ENTRY] & 0xffff;
            u64 id;
            u32 bools, loops;
            shader_entry_info(gp, gentry, &id, &bools, &loops);
            Gx2Draw d;
            fill_gx2_draw(d);
            // the geometry shader's outputs are numbered among those its mask enables
            u32 out_reg[16], nout = 0;
            for (u32 r = 0; r < 16; r++)
                if ((g.gs_emitter.output_mask >> r) & 1) out_reg[nout++] = r;
            for (u32 i = 0; i < 24; i++) {
                const s32 s = gsp.map.slot_src[i];
                d.slot_src[i] = s >= 0 && (u32)(s >> 2) < nout ? (s8)(out_reg[s >> 2] * 4 + (s & 3)) : -1;
            }
            d.gs = gp;
            d.gs_entry = gentry;
            d.vs_outmask = outmask;
            d.gs_in = point ? gsp.end : kGsxPrim | run_vertices | gsp.begin << 8 | gsp.vs_out_num << 16;
            d.gs_perm = (u64)regs[R::GS + R::SH_PERM_LO] | ((u64)regs[R::GS + R::SH_PERM_HI] << 32);
            if (!((bools >> 15) & 1)) {
                geometry_reason = GPUF_MISSING_GS;
            }
            if (geometry_reason == GPUF_MISSING_GS && gx2_gsx_ready(d, geometry_key)) {
                static std::vector<V4> points;
                const u32 maxi = regs[R::VS + R::SH_INPUT_CFG] & 0xf;
                points.resize((size_t)(maxi + 1) * n);
                V4 in[16];
                for (u32 i = 0; i < n; i++) {
                    load_vertex(L, idx_list[i], in);
                    for (u32 a = 0; a <= maxi; a++) points[(size_t)a * n + i] = in[a];
                }
                d.points = points.data();
                if (gx2_draw(d)) {
                    g.gs.b[15] = true;  // as its runs here would have left it
                    return;
                }
                geometry_reason = gpu_fallback_why;
            }
        }
#endif
        // geometry shader path: sequential (GS state persists between invocations)
#ifdef __WIIU__
        g_cpu_route[0]++;
        g_cpu_route[1] += n;
#endif
        vtx_finish_jobs();
        VtxCpuTimer timed{VCPU_GEOMETRY};
#ifdef __WIIU__
        GeometryFallbackTimer geometry_timing{geometry_key, regs[R::GS + R::SH_ENTRY] & 0xffff, n,
            geometry_reason, geometry_key || cpu_timing_enabled() ? now_ms() : 0};
#endif
        gs_mapped_ok = 0;  // the output map may be another draw's
        vtx_cpu.draws[VCPU_GEOMETRY]++;
        vtx_cpu.verts[VCPU_GEOMETRY] += n;
#ifdef __WIIU__
        {
            static std::vector<const ShaderProgram *> logged;
            const ShaderProgram *gp = shader_get_program(g.gs);
            if (std::find(logged.begin(), logged.end(), gp) == logged.end() && logged.size() < 64) {
                logged.push_back(gp);
                gx2_note_gs(g.regs[R::GS + R::SH_ENTRY] & 0xffff, g.gs);
                LOG("[vtx] geometry shader %p (entry %u, mode %u) shaded on the CPU, %u vertices in its first draw\n", (const void *)gp,
                    g.regs[R::GS + R::SH_ENTRY] & 0xffff, gsp.mode, n);
                if (kMeasure) {  // its code and swizzles, to see what it does (for running it some other way)
                    char line[8 * 9 + 32];
                    for (u32 w = 0; w < g.gs.code_size; w += 8) {
                        int k = snprintf(line, sizeof line, "[gscode] %03x", w);
                        for (u32 j = w; j < w + 8 && j < g.gs.code_size; j++) k += snprintf(line + k, sizeof line - k, " %08x", g.gs.code[j]);
                        LOG("%s\n", line);
                    }
                    for (u32 w = 0; w < g.gs.swizzle_size; w += 8) {
                        int k = snprintf(line, sizeof line, "[gsswz] %03x", w);
                        for (u32 j = w; j < w + 8 && j < g.gs.swizzle_size; j++) k += snprintf(line + k, sizeof line - k, " %08x", g.gs.swizzle[j]);
                        LOG("%s\n", line);
                    }
                    u32 bools = 0;
                    for (u32 j = 0; j < 16; j++) bools |= (u32)g.gs.b[j] << j;
                    LOG("[gsconf] mode %u vs_out_num %u begin %u end %u outmask %04x bools %04x\n", gsp.mode, gsp.vs_out_num, gsp.begin, gsp.end,
                        g.gs_emitter.output_mask, bools);
                }
            }
        }
#endif
        if (gsp.mode != 1) {
            // The vertex shader's work is each vertex's own: shaded first, in parallel where there are threads to share it (on a Wii U, one on
            // core 0, which the profile finds idle most of the time), then the geometry shader takes them in order. Luigi's Mansion: Dark Moon's
            // rain is drawn this way, 1600 vertices a frame, and took 30 ms of each frame on the GPU thread alone (2026-11-13).
            static std::vector<V4> vs_out;
            if (vs_out.size() < (size_t)n * 16) vs_out.resize((size_t)n * 16);
            const double t0 = cpu_timing_enabled() ? now_ms() : 0;
            constexpr u32 kChunk = 64;
            parallel_for((n + kChunk - 1) / kChunk, [&](u32 c, u32 tid) {
                ShaderUnit &u = unit_for(tid);
                V4 in[16];
                for (u32 i = c * kChunk, e = std::min(n, i + kChunk); i < e; i++) {
                    load_vertex(L, idx_list[i], in);
                    load_inputs(u, R::VS, in);
                    shader_run(prog, u, g.vs, entry);
                    gather_outputs(u, outmask, &vs_out[(size_t)i * 16]);
                }
            });
            if (t0 != 0) vtx_cpu.geometry_vs_ms += now_ms() - t0;
            if (!gs_run_shared(vs_out.data(), n))
                for (u32 i = 0; i < n; i++) gs_submit_vertex(&vs_out[(size_t)i * 16]);
            return;
        }
        ShaderUnit &u = unit_for(0);
        V4 in[16], buf[16];
        for (u32 i = 0; i < n; i++) {
            const u32 v = idx_list[i];
            if (gsp.mode == 1 && gsp.need_index && indexed) {
                gs_submit_index(v);
                continue;
            }
            load_vertex(L, v, in);
            load_inputs(u, R::VS, in);
            shader_run(prog, u, g.vs, entry);
            gather_outputs(u, outmask, buf);
            gs_submit_vertex(buf);
        }
        return;
    }
    if (g_trace)
        LOG("gpu trace:   skip=%d rt %08x %ux%u fmt %x depth %08x needshade %d cw %d at %d/%d gas %d vp %.1f %.1f\n",
            (int)cur_ds->skip, cur_ds->rt.color_addr, cur_ds->rt.w, cur_ds->rt.h, cur_ds->rt.color_fmt,
            cur_ds->rt.depth_addr, (int)cur_ds->need_shade, (int)cur_ds->color_write, (int)cur_ds->alpha_test,
            cur_ds->alpha_func, (int)cur_ds->gas, cur_ds->vp_hw, cur_ds->vp_hh);
    if (cur_ds->skip) return;

    PrimAssembler &pa = g.pa;
    if (pa.index != 0 || pa.strip_ready) {
        // primitive continues from a previous draw: shade now and use the generic assembler
#ifdef __WIIU__
        g_cpu_route[2]++;
        g_cpu_route[3] += n;
#endif
        vtx_finish_jobs();
        VtxCpuTimer timed{VCPU_CONTINUED};
        vtx_cpu.draws[VCPU_CONTINUED]++;
        vtx_cpu.verts[VCPU_CONTINUED] += n;
        ShaderUnit &u = unit_for(0);
        OutMap m;
        setup_outmap(m);
        V4 in[16], buf[16];
        OutVertex v;
        for (u32 i = 0; i < n; i++) {
            load_vertex(L, idx_list[i], in);
            load_inputs(u, R::VS, in);
            shader_run(prog, u, g.vs, entry);
            gather_outputs(u, outmask, buf);
            map_vertex(m, buf, v);
            pa_submit(v);
        }
        return;
    }

#ifdef __WIIU__
    {
        OutMap om;
        setup_outmap(om);
        Gx2Draw d;
        fill_gx2_draw(d);
        // output registers are numbered among those the mask enables
        u32 out_reg[16], nout = 0;
        for (u32 r = 0; r < 16; r++)
            if (outmask & (1u << r)) out_reg[nout++] = r;
        for (u32 i = 0; i < 24; i++) {
            const s32 s = om.slot_src[i];
            d.slot_src[i] = s >= 0 && (u32)(s >> 2) < nout ? (s8)(out_reg[s >> 2] * 4 + (s & 3)) : -1;
        }
        if (gx2_draw(d)) return;
        ++gpu_fallback_draws[gpu_fallback_why];
        vtx_cpu.draws[VCPU_NO_SHADER]++;
        vtx_cpu.verts[VCPU_NO_SHADER] += n;
        if (!fill_ids()) return;
    }
#endif
#ifdef RECOMP_VS_LOG
    {
        extern void vs_log(const ShaderProgram *, u32, const ShaderSetup &, const s8 *);
        extern void fs_log(const DrawState &);
        OutMap om;
        setup_outmap(om);
        u32 out_reg[16], nout = 0;
        for (u32 r = 0; r < 16; r++)
            if (outmask & (1u << r)) out_reg[nout++] = r;
        s8 slots[24];
        for (u32 i = 0; i < 24; i++) {
            const s32 s = om.slot_src[i];
            slots[i] = s >= 0 && (u32)(s >> 2) < nout ? (s8)(out_reg[s >> 2] * 4 + (s & 3)) : -1;
        }
        vs_log(prog, entry, g.vs, slots);
        fs_log(*cur_ds);
    }
#ifndef __WIIU__
    // RECOMP_NO_DRAW: only the last two seconds of every minute are drawn, for a run after what a game draws with: the software renderer is nearly all of the time, and games get
    // much further without it. The end of the minute, so that a shot every 3600 frames (or a multiple) comes after two seconds of drawing, not of nothing.
    static const bool no_draw = getenv("RECOMP_NO_DRAW");
    if (no_draw && g_frame % 3600 < 3480) return;
#endif
#endif
    if (gpu_vs && gpu_draw(L, prog, entry, outmask, indexed, n)) return;

    // record a deferred job
    if (njobs == jobs.size()) jobs.push_back(std::make_unique<DrawJob>());
    DrawJob &j = *jobs[njobs++];
    j.ds = cur_ds;
    j.L = L;
    setup_outmap(j.m);
    j.prog = prog;
    j.entry = entry;
    j.fallback_key=gpu_fallback_key;j.fallback_why=gpu_fallback_why;
    j.outmask = outmask;
    j.in_maxi = regs[R::VS + R::SH_INPUT_CFG] & 0xf;
    j.in_map = (u64)regs[R::VS + R::SH_PERM_LO] | ((u64)regs[R::VS + R::SH_PERM_HI] << 32);
    memcpy(j.f, g.vs.f, sizeof(j.f));
    memcpy(j.b, g.vs.b, sizeof(j.b));
    memcpy(j.iu, g.vs.i, sizeof(j.iu));
    memcpy(j.defaults, g.default_attr, sizeof(j.defaults));
    // unique vertices; idx_list[i] becomes the slot of vertex i
    j.uniq.clear();
    std::vector<u32> &slots = idx_list;
    if (indexed) {
        if (++stamp_cur == 0) {
            std::fill(stamp.begin(), stamp.end(), 0);
            stamp_cur = 1;
        }
        for (u32 i = 0; i < n; i++) {
            const u32 v = idx_list[i] & 0xffff;
            if (stamp[v] != stamp_cur) {
                stamp[v] = stamp_cur;
                slot_of[v] = (u32)j.uniq.size();
                j.uniq.push_back(v);
            }
            slots[i] = slot_of[v];
        }
    } else {
        j.uniq.resize(n);
        for (u32 i = 0; i < n; i++) {
            j.uniq[i] = idx_list[i];
            slots[i] = i;
        }
    }
    // primitive assembly on slots
    j.tris.clear();
    u32 bi[2] = {0, 0};
    u32 index = 0;
    bool ready = false;
    if (pa.topology == 1 || pa.topology == 2) {
        const bool strip = pa.topology == 1;
        for (u32 i = 0; i < n; i++) {
            const u32 v = slots[i];
            if (ready) j.tris.insert(j.tris.end(), {bi[0], bi[1], v});
            bi[index] = v;
            ready |= index == 1;
            index = strip ? !index : 1;
        }
    } else {
        u32 i = 0;
        j.tris.assign(slots.begin(), slots.begin() + (n / 3) * 3);
        i = (n / 3) * 3;
        for (; i < n; i++) bi[index++] = slots[i];
    }
    // vertices carried over to following draws (filled in when the job is processed)
    pa.index = index;
    pa.strip_ready = ready;
    for (u32 k = 0; k < 2; k++) {
        const bool keep = (pa.topology == 1 || pa.topology == 2) ? (ready || k < index) : k < index;
        j.pa_buf[k] = keep ? (s32)bi[k] : -1;
    }
    pending_indices += n;
    if (njobs >= 1024 || pending_indices >= (1u << 18)) vtx_finish_jobs();
}


}  // namespace gpu
