#!/usr/bin/env python3
"""Compile the production vertex cache and list boundary with host GPU stubs."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True


def function(text, signature):
    start = text.index(signature)
    body = text.index('{', start)
    depth = 1
    end = body + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--backend', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--bench', action='store_true')
    args = parser.parse_args()
    root = args.root.resolve()
    sys.path.insert(0, str(root / 'tools/win'))
    import build3ds
    out = args.out or Path(build3ds.WORK) / 'selftest/vertex_cache'
    out.mkdir(parents=True, exist_ok=True)
    source = (args.backend or root / 'port/wiiu/gx2_backend.cpp').read_text()
    cache_start = source.find('std::atomic<bool> adaptive_vertex_cache')
    if cache_start < 0:
        cache_start = source.index('struct VtxEntry {')
    cache = source[cache_start:source.index('// A target the game draws at twice')]
    if 'std::atomic<bool> adaptive_vertex_cache' in cache:
        cache = '#define VTX_ADAPTIVE_CACHE\n' + cache
    # The cache tests supply their own fill functions. The production copy
    # routines use PowerPC assembly and are compiled in the Wii U build.
    if 'std::atomic<u32> vertex_copy_mode' in cache:
        start = cache.index('std::atomic<u32> vertex_copy_mode')
        end = cache.index('// A buffer holding what fill makes', start)
        cache = cache[:start] + cache[end:]
    hash_source = (root / 'third_party/3dsrecomp/runtime/gpu/gpu.cpp').read_text()
    production = function(hash_source, 'u64 hash_bytes(').replace('u64 hash_bytes(', 'u64 production_hash_bytes(', 1)
    if not args.backend or 'const float *constant_vertex(' in source:
        production += '\n#define CONSTANT_VERTEX_REUSE\n'
        production += source[source.index('float *ring_constant;'):source.index('void ring_next_segment()')]
        production += function(source, 'const float *constant_vertex(')
    production += '\n' + cache + '\n' + function(source, 'void gx2_finish_list()').replace(
        '    const bool defer = darkmoon_defer_readback.load(std::memory_order_relaxed) && has_darkmoon_profile();',
        '    constexpr bool defer = false;')
    if 'vtx_cache.try_emplace' in cache:
        production = '#define VTX_REUSE_ADMISSION\n' + production
    if 'u32 vtx_list;' in cache:
        production = '#define VTX_LIST_GENERATION\n' + production
    (out / 'vertex_cache_production.inc').write_text(production)
    exe = out / 'test_vertex_cache.exe'
    subprocess.run(build3ds.HOST_CXX + ['-std=c++20', '-O2', '-Wall', '-Wextra', '-static', '-I' + str(out),
                   str(Path(__file__).with_suffix('.cpp')), '-lpthread', '-o', str(exe)], check=True)
    return subprocess.run([str(exe)] + (['--bench'] if args.bench else [])).returncode


if __name__ == '__main__':
    raise SystemExit(main())
