// GLSL generation (build time) and the keys that find the compiled shaders (build time and run time).
#pragma once
#include <string>

#include "gpu/pica.h"

namespace gpu {
std::string gen_fs_glsl(const DrawState &ds);
// stages < 0 keeps dynamic stage selection; otherwise the draw must have exactly this many stages.
// max_lights is an upper bound, never a quality setting. Uniform guards preserve the actual light count.
std::string gen_uber_fs(bool lit, u32 texture_mask = 7, int stages = -1, u32 max_lights = 8);
std::string uber_family_key(bool lit, u32 texture_mask, int stages = -1, u32 max_lights = 8);
u64 uber_material_key(const DrawState &ds, u32 max_lights);
std::string gen_uber_material_fs(const DrawState &ds, u32 max_lights);
u64 uber_lighting_material_key(const DrawState &ds, u32 max_lights);
std::string gen_uber_lighting_material_fs(const DrawState &ds, u32 max_lights);
constexpr char kUberKey[] = "uber", kUberLitKey[] = "uber lit";  // their entries in the fragment index, hashed like any key
// open: the bools the shader reads as it runs, where it is to serve every set of them (vs_open_bools)
std::string gen_vs_glsl(const ShaderProgram *p, u32 entry, u32 b, const u8 (*iu)[4], const s8 *slot_src, u32 *inputs, u32 open = 0);
// a vertex shader and the geometry shader after it, a corner a vertex (shadergen.cpp says how); *tris: the triangles a run makes, from a game
// vertex, or from a primitive's vertices in fixed-primitive mode (gs_in with kGsxPrim)
std::string gen_gsx_glsl(const ShaderProgram *vs, u32 vs_entry, u32 vb, const u8 (*viu)[4], const ShaderProgram *gs, u32 gs_entry, u32 gb,
                         const u8 (*giu)[4], u32 vs_outmask, u32 gs_in, u64 gs_perm, const s8 *slot_src, bool turns, u32 *inputs, u32 *tris, const char **rejection = nullptr);
std::string gen_passthrough_vs();
std::string gen_blit_vs();
std::string gen_blit_fs();
std::string gen_depth_copy_fs();
constexpr char kDepthCopyKey[] = "depth copy d24s8";
std::string gen_etc1_fs(bool alpha);                                     // decodes an ETC1 (ETC1A4 with alpha) texture on the GPU: see gx2_backend's gpu_decode
constexpr char kEtc1Key[] = "etc1", kEtc1A4Key[] = "etc1a4";              // their entries in the fragment index
std::string gen_untile_fs(u32 fmt);                                       // the same for a plain format, 0 to 11
std::string untile_key(u32 fmt);                                          // its entry in the fragment index

std::string fs_key(const DrawState &ds);
constexpr u32 FS_KEY_WORDS = 64;
u32 fs_key_words(const DrawState &ds, u32 *w);  // the same key as words, without making a string; returns how many
DrawState fs_normal(const DrawState &ds);
DrawState decode_key(const std::string &k);
u64 fnv64(const void *p, size_t n);
extern u64 shipped_set_id;  // a hash of the shipped shaders.idx (gx2_backend.cpp): the console's own compile cache goes with it
// a combiner reads the procedural texture. shortcut: not lighting's bump or shadow input, which still reads zero there; add it if a game does that
inline bool uses_proctex(const DrawState &ds) {
    for (u32 i = 0; i < ds.tev_count; i++) {
        const TevStageState &t = ds.tev[ds.tev_list[i]];
        for (int k = 0; k < 3; k++)
            if (t.csrc[k] == 6 || t.asrc[k] == 6) return true;
    }
    return false;
}
// A build makes a vertex shader for every set of the bools an entry's flow control reads, while those are no more than this (1,024
// shaders). An entry that reads more (NW4C's material shader reads 14: 16,384 sets) gets the sets a run of the game met, if any, and one
// shader that reads its bools as it runs, each a bit of the uniform block's uInt[0].w. A draw whose own set no build made uses that one.
constexpr u32 kVsBoolsMade = 10;
// the bools such an entry's extra shader leaves open: all that its flow control reads. 0 for an entry whose every set is made.
u32 vs_open_bools(const ShaderProgram *p, u32 entry);
// the key of a vertex shader: the program, its entry point, the uniforms its flow control reads, and its output map. With `open`, of
// the shader that leaves those bools open: they aren't in the key then.
u64 vs_variant_key(const ShaderProgram *p, u32 entry, const bool *b, const s8 *slot_src, u32 open = 0);
// the key of gen_gsx_glsl's shader: both programs, their entries and the bools they read, how the one's outputs become the other's inputs,
// the geometry shader's output map, and the count, first aL and step (gi) of each of its loops that emit. Its index entry's inputs hold
// the triangles a run makes above the input registers' 16 bits.
u64 gsx_variant_key(const ShaderProgram *vs, u32 vs_entry, const bool *vb, const ShaderProgram *gs, u32 gs_entry, const bool *gb, const u8 (*gi)[4],
                    u32 vs_outmask, u32 gs_in, u64 gs_perm, const s8 *slot_src, bool turns);

// the compiled shaders' index, shaders.idx: this header, then the fragment and vertex keys with their indices in shaders.gsh
struct ShaderIndexHeader {
    u32 magic;  // 'SHDX'
    u32 version, num_ps, num_vs;
    u32 passthrough_vs, blit_vs, blit_ps, pad;
};
struct ShaderIndexEntry {
    u32 key_hi, key_lo;
    u32 index, inputs;  // inputs: the input registers a vertex shader reads
};
constexpr u32 kShaderIndexMagic = 0x53484458;
constexpr u32 kShaderIndexVersion = 1;
// Raised whenever gen_fs_glsl or gen_vs_glsl comes to write a state differently. A console's shader cache holds the text the generator of
// the build that wrote it made, and a build with another number here starts that cache over (shader_compile.cpp).
constexpr u32 kShaderGenRevision = 10;
}  // namespace gpu
