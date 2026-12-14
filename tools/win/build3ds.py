#!/usr/bin/env python3
"""Builds the 3DS-to-Wii-U ports on Windows, with no WSL. Run with Windows Python from anywhere:

    build3ds.py code <game>            runtime, game code and link: the RPX and game.nm
    build3ds.py shaders <game>         the shader pack
    build3ds.py title <game>           the title folder, for Cemu and the WUP packer
    build3ds.py all <game>             those three
    build3ds.py pack <game> <otp.bin>  the WUP folder, in dist/
    build3ds.py gen <game>             the game's ARM code to C again
    build3ds.py trial <game> [frames]  the game on this PC, headless: finds code static analysis missed and logs the shaders used. See --help for its options.

Options: --jobs N (default 4), --force, --extra-flags "...", --only a.cpp,b.cpp (recompile only these runtime files), --opt -O1, --out <folder> (keep a test build apart).

Compiles run at below-normal priority, as many as --jobs, and none starts while the PC is short of free memory, so the PC stays usable.
Objects go in build_win/. Outputs stay where the title scripts and tools/console_watch.py expect them: build/ for Tomodachi, build_mario/<game>/,
build_layton/<game>/. Needs tools/win/install_toolchain.sh run once, C:\\msys64 with mingw-w64-x86_64-gcc and LLVM in C:\\Program Files\\LLVM for the trial and the shader generator.
Game and runtime objects came out byte-identical to the ones WSL's copy of the same compiler made.
"""
import argparse
import ctypes
import functools
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # loaded by path (pipeline.py), so its own folder isn't on the path
import objcache  # noqa: E402


def short_sdk_root(path):
    """GCC expands its own header paths through bin/../lib/...; use an existing shorter Windows name when available."""
    if os.name == 'nt':
        try:
            short = ctypes.windll.kernel32.GetShortPathNameW
            short.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
            short.restype = ctypes.c_uint32
            size = short(path, None, 0)
            if size:
                buf = ctypes.create_unicode_buffer(size)
                used = short(path, buf, size)
                if 0 < used < size:
                    candidate = buf.value.replace('\\', '/')
                    if len(candidate) < len(path) and os.path.samefile(path, candidate):
                        return candidate
        except (AttributeError, OSError, ValueError):
            pass
    return path


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).replace('\\', '/')
WORK = ROOT + '/build_win'
RT = ROOT + '/third_party/3dsrecomp/runtime'
PORT = ROOT + '/port'
WINDOWS = os.name == 'nt'
EXE = '.exe' if WINDOWS else ''
DKP = short_sdk_root(os.environ.get('THREEDII_DEVKITPRO') or os.environ.get('DEVKITPRO') or
                     ('C:/devkitPro/opt/devkitpro' if WINDOWS else '/opt/devkitpro'))  # the standalone builder brings its own copy
BIN = DKP + '/devkitPPC/bin/powerpc-eabi-'
WUT = DKP + '/wut'
FFL_TRIAL = os.environ.get('THREEDII_FFL_TEST', '').replace('\\', '/')
LLVM = 'C:/Program Files/LLVM/bin/'
MINGW = 'C:/msys64/mingw64'
GLSLC = os.environ.get('THREEDII_GLSLC') or ROOT + '/third_party/cafeglsl/glslcompiler' + EXE  # v0.2.0: every shader a build ships comes from it, so its programs are the ones consoles have drawn with (tools/win/build_cafeglsl.ps1)
# v1.0.0-rc1 as a library for the console (port/wiiu/shader_compile.cpp): a later version with another code generator, whose programs differ from
# 0.2's (port/wiiu/latte_program.h puts right what a real GPU may not take). Once installed, run tools/win/patch_cafeglsl_traps.py: Cemu stops at its traps
CAFEGLSL_PPC = os.environ.get('THREEDII_CAFEGLSL_PPC') or ROOT + '/third_party/cafeglsl_ppc/cafeglsl-1.0.0-rc1-wiiu-ppc'
HOST_CXX = ([LLVM + 'clang++.exe', '--target=x86_64-w64-mingw32', '--sysroot=' + MINGW, '-fuse-ld=lld']
            if WINDOWS else [shutil.which(os.environ.get('CXX') or 'clang++') or os.environ.get('CXX') or 'clang++'])
CRO_BASE = '0x1C000000'  # the slots CRO modules' code gets (tools/recomp/cro.py), in the part of the address space the Wii U port leaves free
FRAGMENT_VARIANTS = 2000  # how many lit-state combinations a game may get compiled ahead (prepare_logs): more and the build and the shader file grow too big
BELOW_NORMAL = 0x4000
MIN_FREE_MB = 2500

os.environ['DEVKITPRO'] = DKP
os.environ['DEVKITPPC'] = DKP + '/devkitPPC'
os.environ['PATH'] = os.pathsep.join((DKP + '/devkitPPC/bin', DKP + '/tools/bin', os.environ['PATH']))
# The tools a build runs pick the fragment states to compile ahead in the order Python's sets hand them over (tools/tev_to_log.py), and a
# new hash seed on every run made every build from the source pick others: 4511, 4517 and 4480 states for NSMB2 from the same logs. The
# standalone app's Python has its seed fixed at 0, so with the same here a build from the source makes the list the app makes.
# shortcut: the picks still ride on the seed; order them by content there once every game's list may change at the same time.
os.environ['PYTHONHASHSEED'] = '0'
# A game is built without what only measures it: the clock reads behind the log's five-second lines, those lines, and the network console
# (rt.h's kMeasure). THREEDII_MEASURE in the environment builds with them, for the checks in Cemu (check_ports.py --measure): the runtime
# and the game then have folders of their own (rt_measure, build_measure/), so the two kinds never mix, and nothing built that way is
# packed for a console.
MEASURE = bool(os.environ.get('THREEDII_MEASURE'))
# THREEDII_MEASURE=console: packed all the same, for profiling a game on a console over the network (tools/console_watch.py, "test profile");
# asked for by name only (tools/win/builder_measuring.bat). Slower than a normal build: not for playing.
MEASURE_CONSOLE = os.environ.get('THREEDII_MEASURE') == 'console'


class MemoryStatus(ctypes.Structure):
    _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong), ('total', ctypes.c_ulonglong), ('avail', ctypes.c_ulonglong),
                ('total_page', ctypes.c_ulonglong), ('avail_page', ctypes.c_ulonglong), ('total_virtual', ctypes.c_ulonglong),
                ('avail_virtual', ctypes.c_ulonglong), ('avail_extended', ctypes.c_ulonglong)]


def free_mb():
    if not WINDOWS:
        if sys.platform == 'linux':
            with open('/proc/meminfo', encoding='ascii') as info:
                for line in info:
                    if line.startswith('MemAvailable:'):
                        return int(line.split()[1]) // 1024
        return MIN_FREE_MB
    m = MemoryStatus()
    m.length = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail >> 20


def run(argv, **kw):
    return subprocess.run(argv, creationflags=BELOW_NORMAL if WINDOWS else 0, **kw)


context = threading.local()  # what a thread's output belongs to (pipeline.py makes shaders alongside the code); run_jobs' workers take their caller's


def run_jobs(jobs, n, what, timeout=None, fallback=None):
    """jobs: (label, step, cwd or None, called on success or None). A step is a command, or a function that runs the step itself and returns its
    CompletedProcess (cached_compile). Returns the labels that failed. Waits for free memory before starting each, unless nothing else is running.
    A command taking longer than timeout seconds is run again with the fallback flags added."""
    if not jobs:
        return []
    lock = threading.Lock()
    state = {'running': 0, 'done': 0}
    failed = []
    t0 = time.time()
    tag = getattr(context, 'tag', None)

    def one(job):
        context.tag = tag
        label, step, cwd, after = job
        while True:
            with lock:
                if state['running'] == 0 or free_mb() > MIN_FREE_MB:
                    state['running'] += 1
                    break
            time.sleep(2)
        if callable(step):
            r = step()
        else:
            try:
                r = run(step, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', timeout=timeout)
            except subprocess.TimeoutExpired:
                print(f'  {label}: over {timeout} s, trying {" ".join(fallback)}', flush=True)
                r = run(step + fallback, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        with lock:
            state['running'] -= 1
            state['done'] += 1
            if r.returncode:
                failed.append(label)
                print(f'=== {label}')
                for line in [x for x in r.stdout.splitlines() if re.search(r'error|Error|undefined', x)][:8] or r.stdout.splitlines()[:8]:
                    print(line[:190])
            elif state['done'] % max(1, len(jobs) // 10) == 0:
                print(f'  {what}: {state["done"]} of {len(jobs)}, {time.time() - t0:.0f} s', flush=True)
        if not r.returncode and after:
            after(r)

    with ThreadPoolExecutor(n) as pool:
        list(pool.map(one, jobs))
    print(f'{what}: {len(jobs)} in {time.time() - t0:.0f} s' + (f', {len(failed)} failed' if failed else ''), flush=True)
    return failed


def read_deps(path):
    if not os.path.exists(path):
        return None
    text = open(path, errors='replace').read().replace('\\\n', ' ')
    text = text.split(':', 2)[-1] if text[1:2] == ':' else text.split(': ', 1)[-1]
    return [d.replace('\\ ', ' ') for d in re.findall(r'(?:\\ |\S)+', text)]


def stale(obj, src, argv, force):
    """Whether to compile: asked to, or no object, or its command changed, or the source or any header it read is newer."""
    if force or not os.path.exists(obj):
        return True
    cmd = obj + '.cmd'
    if not os.path.exists(cmd) or open(cmd).read() != ' '.join(argv):
        return True
    when = os.path.getmtime(obj)
    deps = read_deps(obj + '.d')
    if deps is None:
        return os.path.getmtime(src) > when
    return any(not os.path.exists(d) or os.path.getmtime(d) > when for d in deps + [src])


def obj_cache():
    """compiled objects by what went into them (objcache.py), beside the work folder so a new builder engine keeps them"""
    return os.environ.get('THREEDII_OBJCACHE') or os.path.join(os.path.dirname(WORK), 'objcache')


def cached_compile(src, obj, argv, timeout, fallback, hits, force=False):
    """compiles src unless an object made from the same preprocessed code with the same flags is in the cache (not when forced)"""
    began = time.time()
    k = objcache.key(argv, src, obj + '.d')
    if k and not force and objcache.fetch(obj_cache(), k, obj):
        hits.append(src)
        return subprocess.CompletedProcess(argv, 0, '')
    cmd = argv + ['-c', src, '-o', obj, '-MMD', '-MF', obj + '.d']
    slow = False
    try:
        r = run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired:
        print(f'  {os.path.basename(src)}: over {timeout} s, trying {" ".join(fallback)}', flush=True)
        r = run(cmd + fallback, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        slow = True  # made with other flags than the key says
    # kept only if nothing it read changed while it compiled: other sessions edit runtime headers during builds, and an object of the new code
    # under the old code's key would come back whenever the old code did (ccache's rule)
    if not r.returncode and k and not slow and all(os.path.exists(d) and os.path.getmtime(d) < began for d in (read_deps(obj + '.d') or []) + [src]):
        objcache.store(obj_cache(), k, obj)
    return r


def compile_all(items, n, what, force=False, timeout=None, fallback=None):
    """items: (label, source, object, argv without the output or dependency file)"""
    jobs, hits = [], []
    for label, src, obj, argv in items:
        if stale(obj, src, argv, force):
            def remember(r, obj=obj, argv=argv):
                open(obj + '.cmd', 'w').write(' '.join(argv))
            jobs.append((label, lambda src=src, obj=obj, argv=argv: cached_compile(src, obj, argv, timeout, fallback or [], hits, force), None, remember))
    print(f'{what}: {len(items) - len(jobs)} of {len(items)} up to date', flush=True)
    if run_jobs(jobs, n, what, timeout, fallback):
        sys.exit(f'{what}: compile errors above')
    if hits:  # worded so pipeline.py's progress reader ("<what>: N of M") doesn't take it for progress
        print(f'{what}: the cache of compiled code had {len(hits)} of them', flush=True)
    if jobs:
        objcache.trim(obj_cache())


def mobiclip_sites(game_dir):
    """Offset-table jumps (`sub rB, pc, #n` ... `add pc, rX, rB`) in the game's code. Mobiclip's hand-written video decoder is made of them
    (168 in Mario Kart 7, the Laytons and Paper Jam): it keeps values in any register across its own calls, which only code generated
    without --abi follows. Mario Kart 7's menu videos stopped the game otherwise."""
    with open(os.path.join(game_dir, 'exheader.bin'), 'rb') as f:
        size = struct.unpack_from('<I', f.read(0x40), 0x18)[0]
    with open(os.path.join(game_dir, 'code.bin'), 'rb') as f:
        code = f.read(size)
    words = struct.unpack_from('<%dI' % (len(code) // 4), code)
    sites = []  # the address of each
    for i, w in enumerate(words):
        if w >> 28 != 0xE or (w & 0x0FEF0000) != 0x024F0000:  # sub/add rB, pc, #n
            continue
        rb = (w >> 12) & 15
        for x in words[i + 1:i + 16]:
            if (x & 0xFFF0FFF0) == 0xE080F000 and rb in ((x >> 16) & 15, x & 15):  # add pc, rX, rB
                sites.append(0x100000 + 4 * i)
                break
            if (x >> 26) & 3 == 0 and (x >> 12) & 15 == rb:  # rB written again first
                break
    return sites


def coroutine_switches(game_dir):
    """Calls to setjmp followed within a few instructions by a call to longjmp: a switch to another stack, as script tasks built on them do
    (Ace Attorney Trilogy, 2026-11-09). The longjmp lands in a frame the recompiled code has already left, and only code with a resume point
    at every return site (not --abi) can go on from there. An error handler's setjmp has no longjmp next to it (Metroid's), and stays --abi."""
    with open(os.path.join(game_dir, 'exheader.bin'), 'rb') as f:
        size = struct.unpack_from('<I', f.read(0x40), 0x18)[0]
    with open(os.path.join(game_dir, 'code.bin'), 'rb') as f:
        code = f.read(size)
    words = struct.unpack_from('<%dI' % (len(code) // 4), code)
    base = 0x100000  # where the code is loaded

    def call_target(i):
        """the function a bl at word i calls, or None"""
        w = words[i]
        if (w & 0x0F000000) != 0x0B000000 or w >> 28 == 0xF:
            return None
        off = (w & 0xFFFFFF) << 2
        to = base + i * 4 + 8 + (off - 0x4000000 if off & 0x2000000 else off)
        return to if base <= to < base + len(code) else None

    def stores_lr(w):  # stmia r0 or r0!, {..., lr}
        return w >> 28 == 0xE and (w & 0x0FFF0000) in (0x08A00000, 0x08800000) and w & 1 << 14

    @functools.cache
    def is_setjmp(a):
        """r0's buffer gets lr, and sp, in the function's first three instructions"""
        head = words[(a - base) // 4:(a - base) // 4 + 3]
        return len(head) == 3 and stores_lr(head[0]) and any(w in (0xE480D004, 0xE580D000)  # str sp, [r0], #4 or str sp, [r0]
                                                            or (stores_lr(w) and w & 1 << 13) for w in head)  # or sp in the stm

    @functools.cache
    def is_longjmp(a):
        """sp and lr come back from memory, then bx lr, in the function's first 20 instructions"""
        body = words[(a - base) // 4:(a - base) // 4 + 20]
        return (any((w & 0xFFFFFFF0) == 0xE1A0D000 for w in body)  # mov sp, rN
                and 0xE12FFF1E in body  # bx lr
                and any((w >> 25) & 7 == 4 and w & 1 << 20 and w & 1 << 14 for w in body))  # ldm {..., lr}

    switches = 0
    for i in range(len(words)):
        t = call_target(i)
        if t is not None and is_setjmp(t) and any((u := call_target(j)) is not None and is_longjmp(u) for j in range(i + 1, min(i + 17, len(words)))):
            switches += 1
    return switches


DECODER_MARGIN = 64 << 10


class Game:
    """How a game builds. Every game follows the same recipe: what differs comes from the game itself (its code, its program id) or from what
    earlier runs of it learned (functions.txt, shader logs)."""
    def __init__(self, name, game_dir=None, *, allow_session_states=True, save_states=False):
        self.name = name
        self.dir = (game_dir or f'{ROOT}/games/{name}').replace('\\', '/')
        # where the build goes: the folders the first ports were built in, which tools/check_ports.py and tools/ship_card.py look in
        self.out = f'{ROOT}/build' if name == 'tomodachi' else f'{ROOT}/build_layton/{name}' if name.startswith('layton_') else f'{ROOT}/build_mario/{name}'
        if MEASURE:  # never where the games for a console are built and packed
            self.out = f'{ROOT}/build_measure/{name}'
        self.rpx, self.nm, self.shaders = f'{self.out}/{name}.rpx', f'{self.out}/game.nm', f'{self.out}/shaders'
        self.asset_geometry = None
        self.extra_functions = f'{self.dir}/functions.txt'  # what runs of the game found that static analysis missed
        # what the 3dsrecomp project's own runs of this game learned: its functions and the render states it uses
        with open(f'{self.dir}/info.json', encoding='utf-8') as f:
            program = json.load(f)["program_id"].lower()
        upstream = f'{ROOT}/third_party/3dsrecomp/games/{program}'
        self.upstream_functions = f'{upstream}/functions.txt' if os.path.isfile(f'{upstream}/functions.txt') else None
        self.pipelines = f'{upstream}/pipelines.bin' if os.path.isfile(f'{upstream}/pipelines.bin') else None
        # Hand-written code that keeps values in any register across its own calls (Mobiclip's video decoder) runs right only when every register
        # goes through memory at calls: safe mode. gcc -O2 turns that C into code Cemu's recompiler runs wrong (a compare reused across a jump), so -O1.
        decoder = mobiclip_sites(self.dir)
        safe = len(decoder) >= 8 or coroutine_switches(self.dir) > 0
        # These executables unwind to translated return sites. Mario Maker's
        # setjmp and longjmp are in separate functions, so the proximity scan
        # above does not identify the startup path.
        safe_code_hashes = {
            'g_acve': '496841ca1bdd506e82652392d34978f367a1f8a5407d589e6fbd5cc3ef16938c',
            'g_ajhe': '5c107329883fbe0a2738ff0b200506fe8be6b2a236308f8fdff48c51cc6f8fd5',
        }
        if self.name in safe_code_hashes:
            with open(self.dir + '/code.bin', 'rb') as code:
                safe |= hashlib.sha256(code.read()).hexdigest() == safe_code_hashes[self.name]
        self.gen, self.mode, self.opt = ('gen_safe', 'safe', ['-O1']) if safe else ('gen_abi', 'abi', [])
        # Session checkpoints require an explicit experimental build.
        # Keep a conventional-compiler escape hatch for compatibility testing.
        if save_states or (allow_session_states and os.environ.get('THREEDII_SESSION_STATES', '0') != '0'):
            self.gen, self.mode, self.opt = 'gen_resumable', 'resumable', ['-O1']
        self.gen_dir = f'{self.dir}/{self.gen}'
        self.safe_ranges = []  # with mode 'abi': address ranges generated the safe way (mixed)
        self.verified_entries = ()
        # This BAGE executable's two locale conversion tables store their
        # Thumb callbacks as signed offsets from each table field. Absolute
        # pointer discovery misses them: startup and name conversion then
        # dispatch to code that was never generated. Keep both directions of
        # both tables, and only for the executable whose tables were checked.
        if self.name in ('g_bage', 'g_bage_v1040'):
            with open(self.dir + '/code.bin', 'rb') as code:
                if hashlib.sha256(code.read()).hexdigest() in (
                    '618a0a5463aab8532d6732f6dd58ebd132f3c4f60232414677b3ed5c61f99fed',
                    'f67534af3a71220851cf28d53ab73d40d7965e012e292d9be444ce5a43c24967',
                ):
                    self.verified_entries = (0x00101559, 0x0010160d, 0x001016c5, 0x001017a9)
        # This ASRE base executable's sort routine splits around ARM calls that
        # retain live registers across generated entry points.
        if self.mode == 'abi' and self.name == 'g_asre':
            with open(self.dir + '/code.bin', 'rb') as code:
                if hashlib.sha256(code.read()).hexdigest() == '7c820d33c3b4aa8dddc479bc2fd48b92994f1701dad011470a31bb69acdbe7f5':
                    self.safe_ranges = [(0x0013d500, 0x0013e800), (0x00278de4, 0x002791f0)]
                    self.verified_entries = (0x0013df38, 0x0013e790, 0x00279134)
                    self.opt = ['-O1']
        # the decoder's sites span 65 KB of each game that has it; the margin takes in the rest of its library
        self.decoder_range = (decoder[0] - DECODER_MARGIN, decoder[-1] + DECODER_MARGIN) if len(decoder) >= 8 else None

    def mixed(self):
        """Trial (--mixed): a game whose only reason for safe mode is the video decoder gets the fast code everywhere else, and the safe
        way for the decoder's address range alone. The decoder is about 2% of such a game's code. Not the default until it has run on a
        console: Mario Kart 7, the Laytons and Paper Jam build this way. A game that has gets "mixed" in builder/compat.json, and the builder
        builds it so (Ocarina of Time 3D: its safe-mode build fogged everything brown in Cemu)."""
        if self.mode == 'safe' and self.decoder_range and not coroutine_switches(self.dir):
            self.gen, self.mode, self.opt, self.safe_ranges = 'gen_mixed', 'abi', [], [self.decoder_range]
            self.gen_dir = f'{self.dir}/{self.gen}'


# ---------------------------------------------------------------- recompiling the game's ARM code to C
def recompiler_sources():
    return glob.glob(f'{ROOT}/third_party/3dsrecomp/tools/recomp/*.py')


def functions_list(g):
    """The recompiler's --extra: the entries this game's runs found, and the 3dsrecomp project's runs of it if it has any.
    A merged list is written only when it changes, so its date says when the entries did."""
    lists = [p for p in (g.extra_functions, g.upstream_functions) if p and os.path.isfile(p) and os.path.getsize(p)]
    if len(lists) == 1 and not g.verified_entries:
        return lists[0]
    merged = f'{WORK}/functions_{g.name}.txt'
    text = ''.join(open(p, encoding='utf-8').read().strip() + '\n' for p in lists)
    text += ''.join(f'0x{entry:08x}\n' for entry in g.verified_entries)
    if not os.path.isfile(merged) or open(merged, encoding='utf-8').read() != text:
        os.makedirs(WORK, exist_ok=True)
        with open(merged, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    return merged


def need_gen(g, gen_dir=None):
    """Regenerate when the recompiler, code or CRO inputs change."""
    table = f'{gen_dir or g.gen_dir}/table.c'
    if not os.path.exists(table):
        return True
    t = os.path.getmtime(table)
    # The directory mtime also catches a removed optional RomFS.
    inputs = [functions_list(g), __file__, ROOT + '/tools/win/gen_lf.py', g.dir, f'{g.dir}/code.bin', f'{g.dir}/info.json']
    inputs += [f for name in ('romfs.bin', 'update_romfs.bin') if os.path.isfile(f := f'{g.dir}/{name}')]
    return any(os.path.getmtime(f) > t for f in recompiler_sources() + inputs)


def game_env(g):
    return dict(os.environ, RECOMP_CRO_BASE=CRO_BASE)


def do_gen(g, args, gen_dir=None, abi=None):
    argv = [sys.executable, ROOT + '/tools/win/gen_lf.py', g.dir, gen_dir or g.gen_dir, '--extra', functions_list(g)]
    if g.mode == 'resumable':
        if abi:
            raise ValueError('resumable code cannot be generated with ABI mode')
        argv.append('--resumable')
    elif g.mode == 'abi' if abi is None else abi:
        argv.append('--abi')
        argv += [f'--safe-range={lo:x}-{hi:x}' for lo, hi in getattr(g, 'safe_ranges', [])]
    r = run(argv, cwd=ROOT + '/third_party/3dsrecomp', env=game_env(g), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    for line in r.stdout.splitlines():
        if re.search(r'instructions:|^functions|undefined instructions|Error|Traceback', line):
            print(line[:140])
    if r.returncode:
        sys.exit(r.stdout[-2000:])


# ---------------------------------------------------------------- the Wii U build
def link_setup():
    """wut's linker files adjusted for very large code. The C runtime's .init and .fini are pieces of one function that fall through into each
    other. With wut's script they land in .text with their callees at the far end of it, and ld --relax then places branch stubs in the
    fall-through path. Keeping them, and crtbegin's and crtend's code, together at the start of .text means no far branch is needed there."""
    d = WORK + '/rpx'
    check_cache_dir(d)
    os.makedirs(d, exist_ok=True)
    s = open(WUT + '/share/wut.ld').read()
    init, fini = '      KEEP (*(SORT_NONE(.init)))\n', '      KEEP (*(SORT_NONE(.fini)))\n'
    assert init in s and fini in s
    s = s.replace(fini, '').replace(init, init + fini + '      *crtbegin*.o(.text .text.*)\n      *crtend*.o(.text .text.*)\n')
    open(d + '/rpx.ld', 'w', newline='\n').write(s)
    spec = open(WUT + '/share/wut.specs').read()
    assert '-T %:getenv(DEVKITPRO /wut/share/wut.ld)' in spec
    open(d + '/rpx.specs', 'w', newline='\n').write(spec.replace('-T %:getenv(DEVKITPRO /wut/share/wut.ld)', '-T rpx/rpx.ld'))


def runtime_flags(extra):
    return ['-std=c++20', '-O2', '-g0', '-w', '-mcpu=750', '-meabi', '-mhard-float', '-ffunction-sections', '-fno-strict-aliasing', '-fno-exceptions', '-fno-if-conversion',
            '-fno-if-conversion2', '-D__WIIU__', '-D__WUT__', '-DESPRESSO', f'-I{ROOT}/third_party/3ds-link/include', f'-I{PORT}/wiiu', f'-I{PORT}', f'-I{RT}', f'-I{RT}/audio', f'-I{RT}/gpu', f'-I{RT}/services',
            f'-I{CAFEGLSL_PPC}/include', f'-I{ROOT}/toolchain/network_ppc/include', '-DCURL_STATICLIB',
            '-isystem', f'{WUT}/include', '-include', f'{PORT}/wiiu/shim.h'] + (['-DRECOMP_MEASURE'] if MEASURE else []) + extra


def obj_name(src):
    return '_project_' + os.path.relpath(src, ROOT).replace('\\', '/').replace('/', '_') + '.o'


def runtime_sources(host=False):
    skip = {'frontend.cpp', 'main.cpp', 'host_sdl.cpp', 'watch.cpp'}
    if not host:
        skip.add('profile.cpp')
    folders = [RT, RT + '/services', RT + '/gpu', RT + '/audio']
    folders += [PORT + '/pc', PORT + '/pc/win'] if host else [PORT + '/wiiu']
    sources = [s.replace('\\', '/') for folder in folders for s in sorted(glob.glob(folder + '/*.cpp')) if os.path.basename(s) not in skip]
    if not host:
        sources += sorted(glob.glob(ROOT + '/third_party/3ds-link/src/*.cpp'))
        sources += sorted(glob.glob(ROOT + '/third_party/3ds-link/src/*.c'))
        sources += [s for s in sorted(glob.glob(ROOT + '/third_party/3ds-link/enet/*.c'))
                    if os.path.basename(s) in {'callbacks.c', 'compress.c', 'host.c', 'list.c', 'packet.c', 'peer.c', 'protocol.c', 'wiiu.c'}]
    return sources


def build_runtime(g, args):
    """the runtime every game links: one build of it serves them all"""
    obj_dir = f'{WORK}/rt_measure' if MEASURE else f'{WORK}/rt_std'
    if g.mode == 'resumable': obj_dir += '_resumable'
    if '-DRECOMP_CLASSIC_MENU' in shlex.split(args.extra_flags or ''):
        obj_dir += '_classic_menu'
    if FFL_TRIAL:
        obj_dir += '_ffl'
    check_cache_dir(obj_dir)
    os.makedirs(obj_dir, exist_ok=True)
    sources = runtime_sources()
    items = []
    extra = shlex.split(args.extra_flags or '')
    if g.mode == 'resumable' and '-DRECOMP_RESUMABLE' not in extra: extra.append('-DRECOMP_RESUMABLE')
    only = set((args.only or '').replace(' ', '').split(',')) - {''}
    if FFL_TRIAL:
        program = f'{obj_dir}/mii_face_program.inc'
        vert, frag = (f'{PORT}/wiiu/mii_face.{stage}' for stage in ('vert', 'frag'))
        if not os.path.isfile(program) or any(os.path.getmtime(src) > os.path.getmtime(program) for src in (vert, frag, GLSLC)):
            gsh = f'{obj_dir}/mii_face.gsh'
            r = run([GLSLC, '-vs', vert, '-ps', frag, '-o', gsh], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if r.returncode:
                sys.exit('Mii face shader failed: ' + r.stdout[-1000:])
            check_registers(gsh)
            with open(gsh, 'rb') as compiled, open(program, 'w', encoding='ascii', newline='\n') as f:
                f.write('alignas(64) constexpr unsigned char mii_face_program[] = {\n')
                code = compiled.read()
                for i in range(0, len(code), 24):
                    f.write('    ' + ', '.join(map(str, code[i:i+24])) + ',\n')
                f.write('};\n')
    for s in sources:
        base = os.path.basename(s)
        name = base
        flags = runtime_flags(extra)
        if base == 'launcher_shader_store.cpp' and any(flag in extra for flag in ('-DRECOMP_MODULES', '-DRECOMP_SD_SHADERS')):
            builder_path = ROOT + '/builder'
            sys.path.insert(0, builder_path)
            try:
                import wup_update
                contract = wup_update.shader_contract(ROOT)
            finally:
                sys.path.remove(builder_path)
            flags += [f'-DCONVERTER_SHADER_CONTRACT="{contract}"']
        if base == 'apt_mii_qr.cpp':
            flags += [f'-I{ROOT}/toolchain/aac_ppc/include']
        if FFL_TRIAL and base in ('gx2_backend.cpp', 'mii_face.cpp'):
            flags += ['-DRECOMP_FFL_TRIAL']
            if base == 'mii_face.cpp':
                flags += ['-DRIO_DEBUG', '-DFFL_NO_FS', '-DFFL_NO_DATABASE_FILE', '-fshort-wchar',
                          f'-I{FFL_TRIAL}/testing/ffl/include', f'-I{FFL_TRIAL}/testing/rio/include', f'-I{obj_dir}']
        real = s  # (mic_wiiu.cpp loads mic.rpl when a game first asks for the mic, so no game imports it: importing it hung a big build before main)
        obj = f'{obj_dir}/{obj_name(s)}'
        if only and base not in only and os.path.exists(obj):
            continue
        compiler = BIN + 'g++' + EXE
        if s.endswith('.c'):
            compiler = BIN + 'gcc' + EXE
            flags = [f for f in flags if f != '-std=c++20'] + ['-std=gnu11', '-DHAS_FCNTL=1', '-DHAS_SOCKLEN_T=1']
        items.append((name, real, obj, [compiler] + flags))
    compile_all(items, args.jobs, 'runtime', args.force)
    return obj_dir


# -O2, not -Os: Cemu's recompiler runs some code of either wrong: -Os stops Luigi's Mansion 2 at its start, -O2 Super Mario 3D Land, and such a
# game's checks run in its interpreter. -Os was only ever measured in Cemu, at NSMB2's 60 fps either way, for code 15% smaller; on a console
# neither is measured.
# No frame pointer and no position-independent code, which are this compiler's defaults, said so.
GAME_OPT = ['-O2', '-fomit-frame-pointer', '-fno-pic']
# the other half of THREEDII_OS_ONLY (build_game_code), for finding which files a game's trouble at -Os is in
GAME_OPT_OS = ['-Os', '-fomit-frame-pointer', '-fno-pic']


def game_flags(g, opt=None):
    return [BIN + 'gcc' + EXE] + (shlex.split(opt) if opt else g.opt or GAME_OPT) + ['-mcpu=750', '-meabi', '-mhard-float', '-ffp-contract=off', '-fno-math-errno',
                                                                                    '-fno-strict-aliasing', '-std=gnu11', '-w', f'-I{PORT}', f'-I{RT}', f'-I{g.gen_dir}']


def generate_native_geometry(g, obj_dir):
    # The geometry shaders this game's runs met on the CPU (.gsl files in its shader logs) as C, which the runtime runs instead of its
    # interpreter (vertex.cpp: gs_native_find): the game's own code, made here from the user's logs, never shared.
    # Code-only exports need this too: shader-pack discovery may never run.
    # Extract declared geometry programs before linking, so a fresh install
    # need not interpret them until a hardware log is imported and rebuilt.
    discovered = run([sys.executable, ROOT + '/tools/dvlb_to_log.py', g.dir, '--geometry-only'],
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    print(discovered.stdout.strip(), flush=True)
    if discovered.returncode:
        sys.exit('geometry asset discovery failed')
    # Use captured geometry and the current dump's discovered programs when no GPU program matches the draw.
    # The asset log may belong to a previous build unless discovery ran on this Game instance.
    gsl = sorted(f for f in glob.glob(g.dir + '/shader_logs/*.gsl') if os.path.basename(f) != 'dvlb.gsl')
    if g.asset_geometry and os.path.getsize(g.asset_geometry):
        gsl.append(g.asset_geometry)
    from_gsx = f'{obj_dir}/from_gsx.gsl'
    if os.path.exists(from_gsx):
        os.remove(from_gsx)
    logs = sorted(glob.glob(g.dir + '/shader_logs/*.bin'))
    if logs:
        r = run([sys.executable, ROOT + '/tools/gsx_to_gsl.py', from_gsx] + logs, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        print(r.stdout.strip(), flush=True)
        if r.returncode:
            sys.exit('gsx_to_gsl failed')
        if os.path.exists(from_gsx):
            gsl.append(from_gsx)
    if gsl:
        made = f'{obj_dir}/gs_native.c'
        tmp = made + '.new'
        r = run([sys.executable, ROOT + '/tools/pica_to_c.py', tmp] + gsl, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        print(r.stdout.strip(), flush=True)
        if r.returncode:
            sys.exit('pica_to_c failed')
        if os.path.exists(made) and open(made, 'rb').read() == open(tmp, 'rb').read():
            os.remove(tmp)
        else:
            os.replace(tmp, made)
        return made
    return None


def build_game_code(g, args):
    obj_dir = f'{WORK}/ppc_{g.name}'
    check_cache_dir(obj_dir)
    os.makedirs(obj_dir, exist_ok=True)
    flags = game_flags(g, args.opt)
    # Debugging: THREEDII_OS_ONLY=lo-hi builds the files lo to hi-1 (in name order) at -Os and the rest at -O2, to find which a game's -Os trouble is in
    split = os.environ.get('THREEDII_OS_ONLY')
    if split:
        lo, hi = map(int, split.split('-'))
        flag_os, flag_o2 = game_flags(g, ' '.join(GAME_OPT_OS)), game_flags(g, ' '.join(GAME_OPT))
    items = []
    for i, c in enumerate(sorted(glob.glob(g.gen_dir + '/*.c'))):
        c = c.replace('\\', '/')
        n = os.path.basename(c)[:-2]
        items.append((n, c, f'{obj_dir}/{n}.o', (flag_os if lo <= i < hi else flag_o2) if split else flags))
    native_geometry = generate_native_geometry(g, obj_dir)
    if native_geometry:
        items.append(('gs_native', native_geometry, f'{obj_dir}/gs_native.o', game_flags(g, '-O2')))
    # a new generation can come in fewer files: the old ones' objects would be linked too, defining their functions twice
    prune_generated_objects(obj_dir, items)
    compile_all(items, args.jobs, 'game code', False)
    return obj_dir


def build_code(g, args):
    if getattr(args, 'module_runtime', False):
        link_setup()
        link_game(g, build_runtime(g, args), None, getattr(args, 'link_flags', None))
        return
    if need_gen(g):
        print('recompiling the game to C')
        do_gen(g, args)
    link_setup()
    rt = build_runtime(g, args)
    code = build_game_code(g, args)
    # Game-code compilation may take minutes while runtime fixes are edited.
    # Recheck dependencies before linking so the executable includes those fixes.
    rt = build_runtime(g, args)
    link_game(g, rt, code, getattr(args, 'link_flags', None))


def build_game_module(g, args):
    """Compile a replacement module bearing the converted program's ID."""
    if need_gen(g):
        do_gen(g, args)
    link_setup()
    program = int(json.load(open(g.dir + '/info.json', encoding='utf-8'))['program_id'], 16)
    work = g.out + '/module-objects'
    os.makedirs(work, exist_ok=True)
    optimization = shlex.split(args.opt) if args.opt else ['-O1']
    flags = [BIN + 'gcc' + EXE, '-std=gnu11', *optimization, '-w', '-DESPRESSO', '-mcpu=750',
             '-meabi', '-mhard-float', '-fno-math-errno', '-ffp-contract=off', '-fno-strict-aliasing',
             f'-I{WUT}/include', f'-I{PORT}', f'-I{PORT}/wiiu', f'-I{RT}', '-DRECOMP_GAME_MODULE',
             f'-DCONVERTER_PROGRAM_ID=0x{program:016x}ull']
    if os.environ.get('THREEDII_VRAM_WRITE_PROBE') == '1':
        flags.append('-DRECOMP_VRAM_PROBE')
        if os.environ.get('THREEDII_LINEAR_WRITE_PROBE') == '1':
            flags.append('-DRECOMP_LINEAR_WRITE_PROBE')
    if os.environ.get('THREEDII_DSP_READ_PROBE') == '1':
        flags.append('-DRECOMP_DSP_READ_PROBE')
    sources = sorted(glob.glob(g.gen_dir + '/*.c')) + [
        PORT + '/wiiu/converted_module_entry.c', PORT + '/wiiu/converted_module_exports.S']
    items = [(os.path.basename(source), source, work + '/' + os.path.basename(source) + '.o', flags)
             for source in sources]
    native_geometry = generate_native_geometry(g, work)
    if native_geometry:
        items.append(('gs_native', native_geometry, work + '/gs_native.o', [*flags, '-O2']))
    compile_all(items, args.jobs, 'game module', False)
    elf, module = work + '/module.elf', g.out + '/module.rpl'
    response = work + '/module-link.rsp'
    # Large games exceed CreateProcess's command-line limit with one argument
    # per object. GCC expands this file itself and passes it on to the linker.
    with open(response, 'w', encoding='utf-8', newline='\n') as stream:
        for _, _, obj, _ in items:
            path = obj.replace('\\', '/') if WINDOWS else obj
            quoted = path.replace('\\', '\\\\').replace('"', '\\"')
            stream.write(f'"{quoted}"\n')
    targets = [
        (flags[0], [f'-specs={WUT}/share/wut.specs', '-mcpu=750', '-meabi', '-mhard-float',
                    '-nostdlib', '-Wl,-e,rpl_entry', f'@{response}',
                    *(['-lm'] if native_geometry else []), '-lgcc', '-o', elf]),
        ('elf2rpl' + EXE, ['--rpl', elf, module]),
    ]
    for tool, argv in targets:
        result = run([tool, *argv], cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     text=True, errors='replace')
        if result.returncode:
            sys.exit(f'Game module build failed in {tool}:\n{result.stdout[-1800:]}')
    return module


def validate_native_gs_symbols(symbols, required):
    """A weak lookup must use the same C name as the optional generated table."""
    names = {}
    for line in symbols.splitlines():
        fields = line.split()
        if len(fields) >= 2:
            name, kind = fields[-1], fields[-2]
            if 'gs_native_count' in name or 'gs_native_table' in name:
                if name not in ('gs_native_count', 'gs_native_table'):
                    raise ValueError('Native geometry shader table has namespace-mangled linkage: ' + name)
                names[name] = kind
    if required and any(names.get(name) not in ('R', 'D') for name in ('gs_native_count', 'gs_native_table')):
        raise ValueError('Generated geometry shaders are missing from the linked executable')


def link_game(g, rt, code, link_flags=None):
    check_cache_dir(WORK + '/link')
    os.makedirs(WORK + '/link', exist_ok=True)
    os.makedirs(g.out, exist_ok=True)
    def rel(p):  # the standalone builder can have its work folder on another drive than its tools: then there's no relative path
        try:
            return os.path.relpath(p, WORK).replace('\\', '/')
        except ValueError:
            return p.replace('\\', '/')
    # the decoder behind the DSP's AAC pipe, in every game: a game that streams AAC is silent without it, and one that doesn't only pays its size
    a = ROOT + '/toolchain/aac_ppc'
    o = f'{WORK}/link/aac_ffmpeg.o'
    r = run([BIN + 'g++' + EXE, '-mcpu=750', '-meabi', '-mhard-float', '-O2', '-std=c++20', '-D__WIIU__', f'-I{a}/include', '-c', PORT + '/aac/aac_ffmpeg.cpp', '-o', o])
    if r.returncode:
        sys.exit('aac_ffmpeg did not compile')
    aac = [rel(o), rel(a + '/lib/libavcodec.a'), rel(a + '/lib/libavutil.a')]
    objects = [f'{rt}/{obj_name(s)}' for s in runtime_sources()]
    rsp = f'{WORK}/link/{g.name}.rsp'
    # the runtime goes first, so that its calls into the C library stay near
    open(rsp, 'w', newline='\n').write('\n'.join(rel(o) for o in objects))
    code_rsp = f'{WORK}/link/{g.name}_code.rsp'
    if code is not None:
        code_objects = [f'{code}/{os.path.basename(c)[:-2]}.o' for c in sorted(glob.glob(g.gen_dir + '/*.c'))]
        if os.path.isfile(code + '/gs_native.c') and os.path.isfile(code + '/gs_native.o'):
            code_objects.append(code + '/gs_native.o')
        open(code_rsp, 'w', newline='\n').write('\n'.join(rel(o) for o in code_objects))
    elf = f'link/{g.name}.elf'
    if os.path.exists(f'{WORK}/{elf}'):
        os.remove(f'{WORK}/{elf}')
    t0 = time.time()
    # Identify the engine used for this link, including source builds with local graphics changes.
    with open(f'{PORT}/wiiu/gx2_backend.cpp', 'rb') as renderer:
        renderer_hash = hashlib.file_digest(renderer, 'sha256').hexdigest()
    print(f'Runtime engine: {ROOT}; GX2 source SHA-256: {renderer_hash}', flush=True)
    # a stamp the game logs at its start ([loader] build ...), so a console run says which build it is: an update title's or the base's
    stamp_c = f'{WORK}/link/stamp.c'
    open(stamp_c, 'w', newline='\n').write(f'const char g_build_stamp[] = "{time.strftime("%Y-%m-%d %H:%M")} {g.name}";\n')
    if run([BIN + 'gcc' + EXE, '-mcpu=750', '-meabi', '-mhard-float', '-c', stamp_c, '-o', f'{WORK}/link/stamp.o']).returncode:
        sys.exit('the build stamp did not compile')
    extra = [rel(f'{WORK}/link/stamp.o')] + shlex.split(link_flags or '')
    # relative paths: a space in the project's path would break the specs file's -T
    # every file call goes to port/wiiu/fsa_direct.cpp first, the C library's too
    wraps = ['-Wl,--wrap=' + f for f in ('FSAOpenFileEx', 'FSACloseFile', 'FSAReadFile', 'FSAWriteFile', 'FSASetPosFile', 'FSAGetStatFile', 'FSAGetStat', 'FSAFlushFile', 'FSATruncateFile',
                                         'FSARemove', 'FSAMakeDir', 'FSARename', 'FSAOpenDir', 'FSAReadDir', 'FSARewindDir', 'FSACloseDir')]
    argv = [BIN + 'g++' + EXE, '-mcpu=750', '-meabi', '-mhard-float', '-specs=rpx/rpx.specs', '-Wl,--relax', '-Wl,--no-warn-rwx-segments', f'@link/{g.name}.rsp'] + wraps + aac + extra
    argv += ['-Wl,--start-group']
    if FFL_TRIAL:
        argv += [rel(f'{FFL_TRIAL}/lib3dii_ffl_narrow.a'), rel(f'{DKP}/portlibs/ppc/lib/libz.a')]
    argv += [f'-L{WUT}/lib', f'-L{CAFEGLSL_PPC}/lib', f'-L{ROOT}/toolchain/network_ppc/lib', '-lcurl', '-lmbedtls', '-lmbedx509', '-lmbedcrypto', '-lbrotlidec', '-lbrotlicommon', '-lz', '-lcafeglsl', '-lwut', '-lstdc++', '-lm', '-lc', '-lsysbase', '-lgcc', '-Wl,--end-group']
    if code is not None:
        argv.append(f'@link/{g.name}_code.rsp')
    argv += ['-o', elf]
    r = run(argv, cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    errors = sorted({re.sub(r'^.*ld(\.exe)?: ', '', x) for x in r.stdout.splitlines() if re.search(r'undefined reference|error|multiple definition|truncated', x)})
    for e in errors[:30]:
        print(e[:170])
    if not os.path.exists(f'{WORK}/{elf}'):
        sys.exit('link failed:\n' + r.stdout[-1500:])
    print(f'linked in {time.time() - t0:.0f} s')
    out = g.rpx
    with open(g.nm, 'wb') as f:
        run([BIN + 'nm' + EXE, '-n', elf], cwd=WORK, stdout=f)
    with open(g.nm, encoding='utf-8', errors='replace') as f:
        validate_native_gs_symbols(f.read(), code is not None and os.path.isfile(code + '/gs_native.o'))
    r = run(['elf2rpl' + EXE, elf, os.path.relpath(out, WORK).replace('\\', '/')], cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    if r.returncode:
        sys.exit('elf2rpl failed:\n' + r.stdout[-1000:])
    size = run([BIN + 'size' + EXE, elf], cwd=WORK, capture_output=True, text=True).stdout.splitlines()[-1][:70]
    heads = run([BIN + 'objdump' + EXE, '-h', elf], cwd=WORK, capture_output=True, text=True).stdout
    print(size)
    # the last build known to boot on the console imported coreinit gx2 proc_ui sndcore2 sysapp vpad: anything else here is a suspect if a build hangs at its splash
    print('imports:', ' '.join(sorted(set(re.findall(r'\.fimport_([A-Za-z0-9_]+)', heads)))))
    os.remove(f'{WORK}/{elf}')
    print(f'{out}: {os.path.getsize(out)} bytes')


# ---------------------------------------------------------------- shaders
def build_shadergen(args):
    """The generator, for this PC, from the same sources as the other OS's build. It writes the GLSL and the index; compile_shaders does the rest."""
    check_cache_dir(WORK + '/shadergen')
    if os.environ.get('THREEDII_SHADERGEN'):  # the standalone builder ships it built, as it has no host compiler
        os.makedirs(WORK + '/shadergen', exist_ok=True)  # build_shaders keeps a file there
        return os.environ['THREEDII_SHADERGEN']
    d = WORK + '/shadergen'
    os.makedirs(d, exist_ok=True)
    flags = HOST_CXX + ['-std=c++20', '-O1', '-w', '-DTHREEDII_COMBINED_SHADERGEN', f'-I{PORT}/wiiu', *([f'-I{PORT}/pc/win'] if WINDOWS else []), f'-I{PORT}/pc', f'-I{RT}', f'-I{RT}/gpu', '-include', f'{PORT}/pc/shim.h']
    sources = [ROOT + '/tools/fallbackgen.cpp', ROOT + '/tools/shadergen_main.cpp', ROOT + '/tools/shadergen_lists.cpp', PORT + '/wiiu/shadergen.cpp', PORT + '/wiiu/shaderkeys.cpp', RT + '/gpu/shader.cpp', ROOT + '/tools/win/shadergen_stubs.cpp']
    items = [(os.path.basename(s), s, f'{d}/{os.path.basename(s)}.o', flags) for s in sources]
    compile_all(items, args.jobs, 'shader generator')
    exe = d + '/shadergen' + EXE
    objs = [i[2] for i in items]
    if not os.path.exists(exe) or any(os.path.getmtime(o) > os.path.getmtime(exe) for o in objs):
        r = run(HOST_CXX + (['-static'] if WINDOWS else []) + [*objs, '-lpthread', '-o', exe], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        if r.returncode:
            sys.exit('shadergen did not link:\n' + r.stdout[-1500:])
    return exe


GFD_HEADER, BLOCK_HEADER = 32, 32
VS_HEAD, VS_PROG, PS_HEAD, PS_PROG, GFD_END = 3, 5, 6, 7, 1


def gfd_blocks(data):
    if data[:4] != b'Gfx2':
        raise ValueError('not a GFD file')
    p = struct.unpack('>I', data[4:8])[0]
    if p != GFD_HEADER:
        raise ValueError('invalid GFD header size')
    while p + BLOCK_HEADER <= len(data) and data[p:p + 4] == b'BLK{':
        head, _, _, kind, size = struct.unpack('>5I', data[p + 4:p + 24])
        if head < BLOCK_HEADER or p + head + size > len(data):
            raise ValueError('invalid GFD block size')
        yield kind, data[p:p + head], data[p + head:p + head + size]
        p += head + size


def merge_gfd(paths, out):
    """Many small .gsh files into one, shader order kept. Windows can't take thousands of file names on one command line. Each block has a running id and a per-shader index."""
    first = open(paths[0], 'rb').read()
    res = [first[:GFD_HEADER]]
    block_id = 0
    counts = {VS_HEAD: 0, PS_HEAD: 0}
    end = None
    index = {VS_HEAD: 0, VS_PROG: 0, PS_HEAD: 0, PS_PROG: 0}
    for path in paths:
        for kind, head, body in gfd_blocks(open(path, 'rb').read()):
            if kind == GFD_END:
                end = (head, body)
                continue
            if kind not in index:
                raise ValueError(f'unexpected block type {kind} in {path}')
            res.append(head[:24] + struct.pack('>II', block_id, index[kind]) + head[32:] + body)
            block_id += 1
            index[kind] += 1
            if kind in counts:
                counts[kind] += 1
    if end is None:
        raise ValueError('no end block')
    res.append(end[0][:24] + struct.pack('>II', block_id, 0) + end[0][32:] + end[1])
    open(out, 'wb').write(b''.join(res))
    return counts


def check_registers(path, droppable=frozenset()):
    """Validate ordinary GPRs; runtime reserves the pack's VS maximum from the shared248-register pool before drawing."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('gsh_rules', ROOT + '/tools/gsh_rules.py')
    rules = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rules)
    listed = os.path.join(os.path.dirname(path), 'glsl', 'list.txt')
    names = open(listed).read().split() if os.path.isfile(listed) else []
    source = {'vertex': [n for n in names if n.endswith('.vert')], 'pixel': [n for n in names if n.endswith('.frag')]}
    counts, maxima = {'vertex': 0, 'pixel': 0}, {'vertex': 0, 'pixel': 0}
    broken, dropped = [], set()
    try:
        programs = list(rules.programs(open(path, 'rb').read()))
    except ValueError as error:
        sys.exit(f'{path}: {error}')
    for kind, registers, words in programs:
        index = counts[kind]; counts[kind] += 1
        filename = source[kind][index] if index < len(source[kind]) else path
        label = f'{kind} program {index} ({filename}, declared {registers})'
        bad = list(rules.check(words, registers))
        if not registers and bad:
            bad.insert(0, 'zero-register metadata')
        elif registers > 124:
            bad.insert(0, f'requires {registers} ordinary registers; supported maximum is124')
        if kind == 'vertex' and bad and index in droppable:
            dropped.add(index)
        else:
            maxima[kind] = max(maxima[kind], registers)
            broken += [f'{label}: {what}' for what in bad]
    if not any(counts.values()):
        sys.exit(f'{path}: empty shader pack')
    if broken:
        sys.exit('invalid shader programs (tools/gsh_rules.py):\n   ' + '\n   '.join(broken[:20]))
    vs, ps = maxima['vertex'], maxima['pixel']
    allocation = max(48, vs)
    print(f'registers: vertex programs require up to {vs}/124, pixel up to {ps}/124; runtime partition VS {allocation}, PS {248-allocation}')
    if dropped:
        idx = os.path.join(os.path.dirname(path), 'shaders.idx')
        d = bytearray(open(idx, 'rb').read())
        num_ps, num_vs = struct.unpack_from('>II', d, 8)
        at = 32 + 16 * num_ps
        kept = [d[p:p + 16] for p in range(at, at + 16 * num_vs, 16) if struct.unpack_from('>I', d, p + 8)[0] not in dropped]
        struct.pack_into('>I', d, 12, len(kept))
        open(idx, 'wb').write(bytes(d[:at]) + b''.join(kept))
        print(f'{len(dropped)} geometry shader draws left to the CPU: their programs failed GPU validation')


def cached_shader_valid(path, kinds):
    try:
        with open(path, 'rb') as stream:
            data = stream.read()
        blocks = list(gfd_blocks(data))
        return (tuple(kind for kind, _, _ in blocks) == (*kinds, GFD_END)
                and sum(len(head) + len(body) for _, head, body in blocks) == len(data) - GFD_HEADER)
    except (OSError, ValueError, struct.error):
        return False


def shader_cache_inventory(glsl):
    """Key compiled programs by compiler, stage, and exact generated GLSL."""
    compiler_digest = hashlib.sha256()
    dependencies = sorted(glob.glob(os.path.join(os.path.dirname(GLSLC), '*.dll')))
    for filename in [GLSLC, *dependencies]:
        with open(filename, 'rb') as tool:
            compiler_digest.update(hashlib.file_digest(tool, 'sha256').digest())
    tool_id = compiler_digest.digest()
    with open(glsl + '/list.txt', encoding='utf-8') as listing:
        names = listing.read().split()
    inventory = {'format': 1, 'compiler': tool_id.hex(), 'vertex': [], 'pixel': []}
    for extension, flag, stage in (('.vert', b'-vs', 'vertex'), ('.frag', b'-ps', 'pixel')):
        for name in names:
            if name.endswith(extension):
                with open(os.path.join(glsl, name), 'rb') as source:
                    inventory[stage].append(hashlib.sha256(tool_id + flag + source.read()).hexdigest())
    return inventory


def write_shader_inventory(out, inventory=None):
    inventory = inventory or shader_cache_inventory(out + '/glsl')
    with open(out + '/shaders.gsh', 'rb') as pack:
        inventory['pack_sha256'] = hashlib.file_digest(pack, 'sha256').hexdigest()
    with open(out + '/shader-inventory.json', 'w', encoding='utf-8') as stream:
        json.dump(inventory, stream, separators=(',', ':'))
        stream.write('\n')


shader_inventory_sources = None


def inventory_matches(record, compiler, wanted):
    if not isinstance(record, dict) or record.get('format') != 1 or record.get('compiler') != compiler:
        return False
    if not re.fullmatch(r'[0-9a-f]{64}', str(record.get('pack_sha256', ''))):
        return False
    keys = []
    for stage in ('vertex', 'pixel'):
        entries = record.get(stage)
        if not isinstance(entries, list) or not all(key is None or (isinstance(key, str) and re.fullmatch(r'[0-9a-f]{64}', key)) for key in entries):
            return False
        keys.extend(entries)
    return not wanted.isdisjoint(keys)


def reuse_shader_programs(pack, record, missing):
    data = open(pack, 'rb').read()
    if hashlib.sha256(data).hexdigest() != record['pack_sha256']:
        raise ValueError('shader inventory does not match its pack')
    blocks = list(gfd_blocks(data))
    if not blocks or blocks[-1][0] != GFD_END:
        raise ValueError('shader pack is incomplete')
    end = b''.join(blocks[-1][1:])
    reused = 0
    pending = []
    for stage, kinds in (('vertex', (VS_HEAD, VS_PROG)), ('pixel', (PS_HEAD, PS_PROG))):
        section = [[head + body for kind, head, body in blocks if kind == target] for target in kinds]
        keys = record[stage]
        if any(len(parts) != len(keys) for parts in section):
            raise ValueError('shader inventory has the wrong program count')
        pending.extend((key, kinds, head, program) for key, head, program in zip(keys, *section))
    for key, kinds, head, program in pending:
        if key not in missing or missing[key][3] != kinds:
            continue
        path = missing[key][0]
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as stream:
            staging = stream.name
            stream.write(data[:GFD_HEADER] + head + program + end)
        try:
            os.replace(staging, path)
        finally:
            if os.path.exists(staging):
                os.remove(staging)
        del missing[key]
        reused += 1
    return reused


def compile_shaders(out, jobs):
    """out/glsl/list.txt, from shadergen, names every shader in order. All GLSL here declares its uniforms in blocks, and the renderer keeps the GPU in block mode."""
    glsl = out + '/glsl'
    names = open(glsl + '/list.txt').read().split()
    vs = [n for n in names if n.endswith('.vert')]
    ps = [n for n in names if n.endswith('.frag')]
    tmp = out + '/batches'
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    cache = os.path.join(obj_cache(), 'shader-gfd-v1')
    os.makedirs(cache, exist_ok=True)
    lookups = {}
    order, batches, outputs = [], [], []
    missing = {}
    inventory = shader_cache_inventory(glsl)
    for (flag, files), keys in zip((('-vs', vs), ('-ps', ps)), (inventory['vertex'], inventory['pixel'])):
        kinds = (VS_HEAD, VS_PROG) if flag == '-vs' else (PS_HEAD, PS_PROG)
        for name, key in zip(files, keys):
            path = os.path.join(cache, key + '.gsh')
            order.append(path)
            if path not in lookups:
                lookups[path] = cached_shader_valid(path, kinds)
                if not lookups[path]:
                    missing[path] = (flag, name, kinds)
    if missing and shader_inventory_sources:
        remaining = {os.path.basename(path)[:-4]: (path, flag, name, kinds)
                     for path, (flag, name, kinds) in missing.items()}
        for pack, record in shader_inventory_sources(inventory['compiler'], remaining.keys()):
            try:
                count = reuse_shader_programs(pack, record, remaining)
                if count:
                    print(f'Reused {count} compiled shaders from the Wii U SD inventory', flush=True)
            except (OSError, ValueError, struct.error) as error:
                print(f'Skipping unreadable shader inventory pack: {error}', flush=True)
            if not remaining:
                break
        missing = {path: (flag, name, kinds) for path, flag, name, kinds in remaining.values()}
    for flag in ('-vs', '-ps'):
        pending = [(path, name, kinds) for path, (stage, name, kinds) in missing.items() if stage == flag]
        for i in range(0, len(pending), 100):
            batch = pending[i:i + 100]
            path = f'{tmp}/{len(batches):05}.gsh'
            argv = [GLSLC, *(arg for _, name, _ in batch for arg in (flag, name)), '-o', path]
            batches.append((os.path.basename(path), argv, glsl, None))
            outputs.append((path, batch))
    print(f'shader cache: {len(order)} requests, {len(missing)} unique compiles', flush=True)
    if batches:
        failed = run_jobs(batches, jobs, 'shaders')
        if failed:
            sys.exit('shader compiler failed on ' + ', '.join(failed))
    for path, batch in outputs:
        with open(path, 'rb') as compiled:
            data = compiled.read()
        blocks = list(gfd_blocks(data))
        kinds = batch[0][2]
        programs = [[head + body for kind, head, body in blocks if kind == stage] for stage in kinds]
        if any(len(items) != len(batch) for items in programs) or not blocks or blocks[-1][0] != GFD_END:
            sys.exit(f'{path}: compiler output does not match the requested shaders')
        end = b''.join(blocks[-1][1:])
        for (dest, _, _), head, body in zip(batch, *programs):
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as shader:
                staging = shader.name
                shader.write(data[:GFD_HEADER] + head + body + end)
            try:
                os.replace(staging, dest)
            finally:
                if os.path.exists(staging):
                    os.remove(staging)
    counts = merge_gfd(order, out + '/shaders.gsh')
    if counts != {VS_HEAD: len(vs), PS_HEAD: len(ps)}:
        sys.exit(f'expected {len(vs)} vertex and {len(ps)} pixel shaders, the compiler made {counts}')
    shutil.rmtree(tmp)
    gsx = glsl + '/gsx.txt'  # shadergen: which vertex shaders draw a geometry shader's output
    check_registers(out + '/shaders.gsh', {int(x) for x in open(gsx).read().split()} if os.path.exists(gsx) else frozenset())
    write_shader_inventory(out, inventory)
    print(f'shaders.gsh: {os.path.getsize(out + "/shaders.gsh") >> 10} KB, {len(vs)} vertex and {len(ps)} pixel shaders')


def prepare_vertex_logs(g, shadergen):
    """The game's logs with the last PC run's, and every vertex program in its data (dvlb_to_log.py: dvlb.bin). shadergen: the generator, which
    also finds the vertex programs in the game's command lists."""
    logs = g.dir + '/shader_logs'
    os.makedirs(logs, exist_ok=True)
    sys.path.insert(0, ROOT + '/tools')
    import observation_catalog
    inventory = observation_catalog.validate(ROOT)
    if not getattr(g, 'skip_catalog', False):
        observation_catalog.stage_own(ROOT, getattr(g, 'observation_slug', g.name), logs)
    print(f'Shader observation inventory: {len(inventory["files"])} files verified', flush=True)
    run_dir = f'{WORK}/run_{g.name}'
    for f in ('vs_log.bin', 'fs_log.bin'):
        if os.path.exists(f'{run_dir}/{f}'):
            shutil.copyfile(f'{run_dir}/{f}', f'{logs}/{f}')
    r = run([sys.executable, ROOT + '/tools/dvlb_to_log.py', g.dir, '--lists', shadergen, '--materials', logs + '/materials.raw'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    print(r.stdout[-300:].strip())
    if r.returncode:
        sys.exit('dvlb_to_log failed')
    g.asset_geometry = logs + '/dvlb.gsl'
    sys.path.insert(0, ROOT + '/builder')
    import shaderlogs
    made, left = shaderlogs.restore(logs)
    if made or left:
        print(f'vertex records from portable observations: {made}, {left} incompatible with this dump', flush=True)


def prepare_logs(g, shadergen):
    """What other runs recorded: fragment shaders depend on render state, not on the game, so what another game logged may save this one a fallback in scenes no run reached.
    The vertex part first (prepare_vertex_logs)."""
    prepare_vertex_logs(g, shadergen)
    logs = g.dir + '/shader_logs'
    materials = logs + '/materials.raw'
    try:
        r = run([sys.executable, ROOT + '/tools/tev_to_log.py', g.dir, '--materials', materials],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    finally:
        if os.path.isfile(materials):
            os.remove(materials)
    print(r.stdout[-300:].strip())
    if r.returncode:
        sys.exit('tev_to_log failed')
    import importlib.util
    spec = importlib.util.spec_from_file_location('fs_variants', ROOT + '/tools/fs_variants.py')
    fsv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fsv)
    # (a finished game's confirmed.bin holds an earlier build's guesses, not what runs met: builder/shaderlogs.py)
    own_logs = [f for f in glob.glob(logs + '/*.bin') if not os.path.basename(f).startswith('other_')
                and not os.path.basename(f).startswith('preserved_')
                and os.path.basename(f) not in ('dvlb.bin', 'variants.bin', 'confirmed.bin', 'neighborhood_fs.bin')]
    own = {k for f in own_logs for k in fsv.keys(f)}
    near = []  # the logs of games whose states this one shares: an engine's
    import observation_catalog
    catalog_games = str(observation_catalog.directory(ROOT) / 'games').replace('\\', '/')
    shared = glob.glob(ROOT + '/games/*/')
    if not getattr(g, 'skip_catalog', False):
        shared += glob.glob(catalog_games + '/*/')
    for other in sorted(shared):
        other = other.rstrip('/\\').replace('\\', '/')
        name = os.path.basename(other)
        from_catalog = other.startswith(catalog_games + '/')
        if from_catalog and name == getattr(g, 'observation_slug', g.name):
            continue  # already staged as this game's own preserved/observed inputs
        if other == g.dir or name == getattr(g, 'twin', None):  # (a cold build's own folder: builder/pipeline.py --cold)
            continue
        # fs_log.bin and the *_fs.bin files hold fragment states alone; the other_ ones are that game's own copies (taking them nested the names without
        # end), and its models are its own
        theirs = [f for f in glob.glob(f'{other}/shader_logs/*.bin') if (os.path.basename(f) == 'fs_log.bin' or f.endswith('_fs.bin'))
                  and not os.path.basename(f).startswith(('other_', 'preserved_')) and os.path.basename(f) not in ('models_fs.bin', 'neighborhood_fs.bin')]
        copied = []
        for f in theirs:
            source_name = ('catalog_' if from_catalog else '') + name
            to = f'{logs}/other_{source_name}.bin' if os.path.basename(f) == 'fs_log.bin' else f'{logs}/other_{source_name}_{os.path.basename(f)}'
            shutil.copyfile(f, to)
            copied.append(to)
        states = {k for f in theirs for k in fsv.keys(f)}
        if states and len(states & own) >= 0.05 * len(states):  # 7% and more within an engine, 3% and less across them (the nine, 2026-11)
            near += copied
    # combinations of the lit parts runs met, made from this game's states and its engine's: another engine's parts only multiply them
    sys.path.insert(0, ROOT + '/tools')
    import fragment_neighborhood
    fragment_neighborhood.write(logs, [f for f in own_logs if os.path.basename(f) != 'models_fs.bin'])
    r = run([sys.executable, ROOT + '/tools/fs_variants.py', logs + '/variants.bin', '--max', str(FRAGMENT_VARIANTS)] + own_logs + near,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    print(r.stdout[-300:].strip())
    if r.returncode:
        sys.exit('fs_variants failed')


def build_shaders(g, args):
    if not os.path.isfile(GLSLC):
        if WINDOWS:
            sys.exit('No shader compiler yet: run tools/win/build_cafeglsl.ps1 once.')
        sys.exit('Set THREEDII_GLSLC to the native CafeGLSL compiler executable.')
    exe = build_shadergen(args)
    prepare_logs(g, exe)
    os.makedirs(g.shaders, exist_ok=True)
    discovery = g.dir + '/shader_logs/fragment-discovery-report.json'
    if os.path.isfile(discovery): shutil.copyfile(discovery, g.shaders + '/fragment-discovery-report.json')
    empty = WORK + '/shadergen/no_pipelines.bin'
    open(empty, 'wb').close()
    sys.path.insert(0, ROOT + '/tools')
    import observed_fragments
    import shader_coverage
    import shader_diagnostics

    def generate_shaders(env):
        diagnostic_file = g.shaders + '/shader-diagnostics.tsv'
        if os.path.exists(diagnostic_file):
            os.remove(diagnostic_file)
        r = run([exe, g.pipelines or empty, g.dir + '/shader_logs', g.shaders, '-'],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        print(r.stdout[-600:].strip())
        shader_diagnostics.write_report(g.shaders, g.name)
        if r.returncode:
            sys.exit('shadergen failed')
        observed_fragments.inject(ROOT, g.dir + '/shader_logs', g.shaders)
        shader_coverage.check(g.dir + '/shader_logs', g.shaders, g.pipelines)

    generate_shaders(os.environ.copy())
    try:
        compile_shaders(g.shaders, args.jobs)
    except SystemExit:
        with open(g.shaders + '/geometry-translation.tsv', encoding='utf-8') as report:
            if not any(line.rstrip().endswith('\tpredicted_generated') for line in report):
                raise
        print('Shader pack compilation failed with predicted geometry. Retrying with captured variants.', flush=True)
        generate_shaders(dict(os.environ, THREEDII_GEOMETRY_NEIGHBORS='0'))
        compile_shaders(g.shaders, args.jobs)
    shader_coverage.write_geometry_report(g.shaders, g.dir + '/shader_logs/runtime-geometry-profile.log')
    from pathlib import Path
    import production_fallbacks
    production_fallbacks.integrate(Path(g.shaders), Path(exe), Path(WORK), args.jobs)
    shutil.rmtree(g.shaders + '/glsl', ignore_errors=True)  # compiled into shaders.gsh; nothing reads the GLSL after


# ---------------------------------------------------------------- the PC trial: the game on this PC, headless, with the software renderer. It finds code static analysis missed and logs the shaders used.
def host_runtime(args):
    obj_dir = WORK + '/pc_rt'
    check_cache_dir(obj_dir)
    os.makedirs(obj_dir, exist_ok=True)
    flags = HOST_CXX + ['-std=c++20', '-O1', '-g', '-w', '-DRECOMP_VS_LOG', '-DRECOMP_MEASURE', '-D_FILE_OFFSET_BITS=64', f'-I{PORT}/pc/win', f'-I{PORT}/wiiu', f'-I{PORT}/pc', f'-I{RT}', f'-I{RT}/audio', f'-I{RT}/gpu',
                        f'-I{RT}/services', '-include', f'{PORT}/pc/shim.h', '-DRECOMP_GAME="tomodachi"', f'-DRECOMP_SOURCE_DIR="{ROOT}/third_party/3dsrecomp"'] + shlex.split(args.extra_flags or '')
    sources = runtime_sources(host=True)
    compile_all([(os.path.basename(s), s, f'{obj_dir}/{obj_name(s)}', flags) for s in sources], args.jobs, 'PC runtime', args.force)
    return obj_dir


def host_game_flags(gen_dir):
    return [LLVM + 'clang.exe', '--target=x86_64-w64-mingw32', '--sysroot=' + MINGW, '-O1', '-w', '-ffp-contract=off', '-fno-strict-aliasing', '-std=gnu11', f'-I{RT}', f'-I{gen_dir}']


def check_cache_dir(directory):
    """Generated caches cannot traverse aliases or overwrite files shared with another location."""
    root = os.path.normcase(os.path.realpath(WORK))
    target = os.path.normcase(os.path.realpath(directory))
    if os.path.commonpath((root, target)) != root:
        raise ValueError('The generated cache must stay inside its work folder.')
    path = os.path.abspath(directory)
    while True:
        if os.path.lexists(path):
            info = os.lstat(path)
            if os.path.islink(path) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('The generated cache must not traverse reparse paths.')
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    if os.path.isdir(directory):
        with os.scandir(directory) as entries:
            for entry in entries:
                info = os.lstat(entry.path)  # DirEntry.stat reports no link count on Windows.
                if entry.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400 or (entry.is_file(follow_symlinks=False) and info.st_nlink > 1):
                    raise ValueError('The generated cache must not contain shared or reparse files.')


def prune_generated_objects(obj_dir, items):
    """A smaller generation must not link obsolete chunks; leave unrelated files alone."""
    check_cache_dir(obj_dir)
    wanted = {n for n, *_ in items}
    removed = False
    for path in glob.glob(obj_dir + '/*.o*'):
        name = os.path.basename(path)
        match = re.fullmatch(r'(code_[0-9]+|table|gs_native)\.o(?:\.d)?', name)
        if match and match[1] not in wanted:
            os.remove(path)
            removed = True
    return removed


def host_build(g, args):
    gen_dir = f'{g.dir}/{args.gen or "gen_safe"}'
    abi = gen_dir.endswith('gen_abi')
    if need_gen(g, gen_dir):
        print('recompiling the game to C')
        do_gen(g, args, gen_dir, abi)
    rt = host_runtime(args)
    obj_dir = f'{WORK}/pc_{g.name}_{os.path.basename(gen_dir)}'
    check_cache_dir(obj_dir)
    os.makedirs(obj_dir, exist_ok=True)
    flags = host_game_flags(gen_dir)
    items = []
    for c in sorted(glob.glob(gen_dir + '/*.c')):
        c = c.replace('\\', '/')
        n = os.path.basename(c)[:-2]
        items.append((n, c, f'{obj_dir}/{n}.o', flags))
    # clang 23's optimiser never finishes on the odd generated file (Miracle Mask's code_040: over 15 minutes at -O1, 2 s at -O0), and this build is only the reference
    pruned = prune_generated_objects(obj_dir, items)
    compile_all(items, args.jobs, 'game code for the PC', timeout=240, fallback=['-O0'])
    exe = f'{obj_dir}/{g.name}.exe'
    objs = [f'{rt}/{obj_name(s)}' for s in runtime_sources(host=True)] + [item[2] for item in items]
    rsp = f'{obj_dir}/link.rsp'
    link_inputs = '\n'.join('"' + o.replace('\\', '/') + '"' for o in objs)
    previous = None
    if os.path.exists(rsp):
        with open(rsp) as old:
            previous = old.read()
    if pruned or previous != link_inputs or not os.path.exists(exe) or any(os.path.getmtime(o) > os.path.getmtime(exe) for o in objs):
        t0 = time.time()
        pending_rsp = f'{obj_dir}/link.pending.rsp'
        open(pending_rsp, 'w', newline='\n').write(link_inputs)
        # A trial DLL reaches existing guest code through rt_dispatch, avoiding the Windows export limit on large games.
        names = run([LLVM + 'llvm-nm.exe', '-g', *glob.glob(obj_dir + '/table.o')], capture_output=True, text=True).stdout
        defined = set(re.findall(r'^[0-9a-f]+ [A-TV-Z] (\S+)$', names, re.M))
        helpers = re.findall(r'\b(rt_\w+|g_mem|guest_\w+)\b', open(RT + '/cpu.h').read())
        open(f'{obj_dir}/exports.def', 'w', newline='\n').write('EXPORTS\n' + '\n'.join(sorted(set(helpers) | (defined & {'guest_entries', 'guest_entry_count'}))) + '\n')
        r = run(HOST_CXX + ['-static', f'@{pending_rsp}', f'{obj_dir}/exports.def', '-lpthread', '-lwinmm', '-lgdi32', f'-Wl,--out-implib,{obj_dir}/game.dll.a', '-o', exe],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        if r.returncode:
            found = sorted({x for x in r.stdout.splitlines() if 'undefined symbol' in x or 'error' in x})
            sys.exit('the PC build did not link:\n' + '\n'.join(x[:170] for x in found[:40]))
        os.replace(pending_rsp, rsp)
        print(f'linked in {time.time() - t0:.0f} s: {os.path.getsize(exe) >> 20} MB')
    return exe, gen_dir, obj_dir


def do_lazy(g, address, run_dir, gen_dir, obj_dir):
    """Code the static analysis missed, found while running: into a DLL, with what it needs from the game coming from the running program."""
    os.makedirs(run_dir + '/lazy', exist_ok=True)
    base = f'{run_dir}/lazy/lazy_{address}'
    r = run([sys.executable, ROOT + '/tools/win/gen_lf.py', g.dir, gen_dir, '--lazy', address, '--lazy-out', base + '.c'], cwd=ROOT + '/third_party/3dsrecomp', env=game_env(g),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    if r.returncode:
        sys.exit(r.stdout[-800:])
    flags = host_game_flags(gen_dir) + ['-fuse-ld=lld', '-shared', base + '.c', f'{obj_dir}/game.dll.a', '-o', base + '.dll']
    r = run(flags, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    if r.returncode:
        sys.exit(r.stdout[-800:])


def trial(g, args):
    exe, gen_dir, obj_dir = host_build(g, args)
    if args.build_only:
        return
    run_dir = f'{WORK}/run_{g.name}' + (f'_{args.run}' if args.run else '')
    os.makedirs(run_dir, exist_ok=True)
    for d in ('shots',) if args.keep_save else ('save', 'shots'):
        shutil.rmtree(f'{run_dir}/{d}', ignore_errors=True)
    if args.save_from:
        shutil.copytree(args.save_from, f'{run_dir}/save')
    frames = int(args.frames or 3600)
    shots = args.shot_every or 300
    env = game_env(g)
    env.update(RECOMP_AUTOPLAY=str(args.autoplay), RECOMP_NOAUDIO='1', RECOMP_FRAMES=str(frames), RECOMP_SHOT_EVERY=str(shots), RECOMP_SHOT_DIR=run_dir + '/shots', GPU_THREADS=str(args.gpu_threads))
    if args.seed:
        env['RECOMP_SEED'] = str(args.seed)
    if args.speed:
        env['RECOMP_PCSPEED'] = str(args.speed)
    for item in args.env or []:
        k, v = item.split('=', 1)
        env[k] = v
    env['THREEDII_TRIAL_WORK'] = WORK
    with open(run_dir + '/lazy.cmd', 'w', newline='\r\n') as f:
        f.write(f'@"{sys.executable}" "{ROOT}/tools/win/build3ds.py" lazy {g.name} %1 --gen "{os.path.basename(gen_dir)}"' + (f' --run {args.run}' if args.run else '') + '\n')
    print(f'running {frames} frames, autoplay {args.autoplay}', flush=True)
    code = 'timed out'
    with open(run_dir + '/run.log', 'wb') as log:
        p = subprocess.Popen([exe, g.dir], cwd=run_dir, env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=BELOW_NORMAL)
        try:
            code = p.wait(timeout=args.seconds or frames * 100 // (args.speed or 100) // 60 + 40)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
    text = open(run_dir + '/run.log', errors='replace').read().splitlines()
    print('exit', code)
    for line in [x for x in text if not re.search(r'\[thread |frame |ControlMemory|recompiling missing', x)][-(args.log_lines or 16):]:
        print(line[:170])
    frames_seen = [x for x in text if ' frame ' in x]
    if frames_seen:
        print(frames_seen[-1][:110])
    missing = f'{run_dir}/save/missing_functions.txt'
    if os.path.exists(missing) and 'RECOMP_TEST_LAZY' not in env:
        have = set(open(g.extra_functions).read().split()) if os.path.exists(g.extra_functions) else set()
        new = {x for x in open(missing).read().split() if not re.match(r'0x00000[0-9a-f]*$', x)}
        if not new <= have:
            open(g.extra_functions, 'w', newline='\n').write('\n'.join(sorted(have | new)) + '\n')
        print(f'functions found at run time so far: {len(have | new)}')
    if glob.glob(run_dir + '/shots/top*.ppm'):
        os.makedirs(g.dir + '/shots', exist_ok=True)
        sheet = f'{g.dir}/shots/sheet{"_" + args.run if args.run else ""}.png'
        r = run([sys.executable, ROOT + '/tools/trial_sheet.py', 'shots', sheet, '8'], cwd=run_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors='replace')
        if r.returncode:
            print('no contact sheet:', r.stderr.strip()[-300:])
        else:
            print('pictures:', sheet)
    return code


# ---------------------------------------------------------------- title and WUP
def known_game(name):
    """a tested game's identity on the Wii U (title id, Menu name, product code, WUP folder), from builder/compat.json, the one list of them"""
    import json
    with open(ROOT + '/builder/compat.json', encoding='utf-8') as f:
        for entry in json.load(f).values():
            if isinstance(entry, dict) and entry.get('slug') == name:
                return entry
    sys.exit(f"{name} isn't in builder/compat.json")


def build_title(g, args):
    import importlib.util
    spec = importlib.util.spec_from_file_location('make_game_title', ROOT + '/tools/make_game_title.py')
    titles = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(titles)
    info = known_game(g.name)
    titles.make_title(g.out + '/title', g.dir, g.rpx, g.shaders, info['title_id'], info['name'], info['product'])


def pack(g, otp):
    if MEASURE and not MEASURE_CONSOLE:
        sys.exit('THREEDII_MEASURE is set: that build measures itself and is for Cemu only. Build the game again without it, then pack.')
    title = g.out + '/title'
    target = f'{ROOT}/dist/{known_game(g.name)["folder"]}'  # as tools/ship_card.py names them
    r = subprocess.run([sys.executable, ROOT + '/tools/pack_game_wup.py', otp, title, target], cwd=ROOT)
    if r.returncode:
        sys.exit('packing failed')


def main():
    global WORK
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('command', choices=['code', 'shaders', 'title', 'all', 'pack', 'gen', 'trial', 'lazy'])
    ap.add_argument('game')
    ap.add_argument('otp', nargs='?', help="pack: your otp.bin. trial: frames, default 3600. lazy (the trial's own use): an address")
    ap.add_argument('--gen', help='trial: which generated code, gen_safe (default) or gen_abi')
    ap.add_argument('--mixed', action='store_true', help='trial: fast code with only the video decoder in safe mode, for a game that has one')
    ap.add_argument('--link-flags', help='code: more flags for the link, like -Wl,--section-ordering-file=<file> to place chosen functions together')
    ap.add_argument('--autoplay', type=int, default=2, help='trial: 1 presses A and taps, 2 also wanders, 3 walks about')
    ap.add_argument('--seed', type=int)
    ap.add_argument('--speed', type=int, help='trial: percent. 200 gets further in the same time')
    ap.add_argument('--gpu-threads', type=int, default=4, help='trial: threads for the software renderer')
    ap.add_argument('--run', help='trial: a name of its own, so copies can run side by side')
    ap.add_argument('--save-from', help='trial: start from a copy of this save folder')
    ap.add_argument('--keep-save', action='store_true', help='trial: go on from the save the last run of this name left (tools/win/play_pc.py)')
    ap.add_argument('--env', action='append', help='trial: more settings, as NAME=value')
    ap.add_argument('--shot-every', type=int)
    ap.add_argument('--seconds', type=int, help='trial: stop after this long anyway')
    ap.add_argument('--log-lines', type=int)
    ap.add_argument('--build-only', action='store_true', help='trial: build it and stop')
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--extra-flags')
    ap.add_argument('--only')
    ap.add_argument('--opt')
    ap.add_argument('--out', help='put the RPX, game.nm and shaders here instead, to keep a test build apart')
    ap.add_argument('--prepared-game', help='code: reuse the extracted game directory from a Builder run with --keep')
    ap.add_argument('--work-dir', help='code: reuse the Builder run’s build_win_builder directory')
    args = ap.parse_args()
    if (args.prepared_game or args.work_dir) and args.command != 'code':
        ap.error('--prepared-game and --work-dir apply only to code')
    if args.work_dir:
        WORK = os.path.abspath(args.work_dir).replace('\\', '/')
    prepared = os.path.abspath(args.prepared_game).replace('\\', '/') if args.prepared_game else None
    if prepared and os.path.basename(prepared) != args.game:
        ap.error('--prepared-game must match the game name')
    if prepared and not all(os.path.isfile(prepared + '/' + name) for name in ('code.bin', 'exheader.bin', 'functions.txt')):
        ap.error('--prepared-game needs code.bin, exheader.bin and functions.txt from a completed build')
    if args.command == 'lazy' and os.environ.get('THREEDII_TRIAL_WORK') == WORK:
        # The running trial holds the workspace lock for its lazy callback.
        return dispatch(args, prepared)
    try:
        with objcache.workspace_lock(ROOT, WORK):
            return dispatch(args, prepared)
    except (OSError, ValueError) as e:
        sys.exit(str(e))


def dispatch(args, prepared=None):
    if not prepared and not os.path.isdir(f'{ROOT}/games/{args.game}'):
        sys.exit(f'no games/{args.game}')
    if not os.path.exists(BIN + 'gcc' + EXE):
        sys.exit('no toolchain: run tools/win/install_toolchain.sh once')
    g = Game(args.game, prepared)
    if prepared and re.search(r'_v\d+$', g.name):
        g.upstream_functions = None  # the prepared update supplies its own entry list
    if args.mixed:
        g.mixed()
    if args.out:
        g.out = args.out.replace('\\', '/')
        g.rpx, g.nm, g.shaders = f'{g.out}/{g.name}.rpx', f'{g.out}/game.nm', f'{g.out}/shaders'
    if args.command == 'gen':
        do_gen(g, args)
    if args.command in ('code', 'all'):
        build_code(g, args)
    if args.command in ('shaders', 'all'):
        build_shaders(g, args)
    if args.command in ('title', 'all'):
        build_title(g, args)
    if args.command == 'pack':
        pack(g, args.otp or sys.exit('pack needs the path to your otp.bin'))
    if args.command == 'trial':
        args.frames = args.otp
        trial(g, args)
    if args.command == 'lazy':
        gen_dir = f'{g.dir}/{args.gen or "gen_safe"}'
        do_lazy(g, args.otp, f'{WORK}/run_{g.name}' + (f'_{args.run}' if args.run else ''), gen_dir, f'{WORK}/pc_{g.name}_{os.path.basename(gen_dir)}')


if __name__ == '__main__':
    main()
