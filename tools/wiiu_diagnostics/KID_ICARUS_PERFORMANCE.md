# Kid Icarus: Uprising diagnostics and observed shaders

Hardware program: `0004000000030100`, prepared input `g_akde`.
Baseline session: `2026-11-21_03-11-14-999045`.

The user's screenshot is a low-FPS marker, not a reported visual defect. Nearby
presentation windows show approximately 17–20 FPS and repeated 250–346 ms gaps.
The complete recorded session initially contained 119 dynamic pixel compilation
completions, with the slowest 317 ms. These observations do not prove compilation
explains the sustained slowdown: only one 43 ms compile appears in the bounded
marker excerpt. Detailed render-phase CPU timing was enabled later in another
scene, which measured ~29.6 FPS, ~181 draws/flip, and only ~0.05 ms of geometry
fallback per flip. Do not substitute that later scene for the slow one.

## Prepared update

The current WUHB's embedded shader index hashes to `dde26df98ab2a138`, matching
the console's `shader_cache_dde26df98ab2a138.bin`. The inputs for this update
come from that exact pair, rather than a nearby build directory with a different
index. Its cache contains 717 pixel records and no vertex records. All 717 are
compiled on the PC and appended; original GFD blocks and index mappings remain
unchanged. Combined shaders occupy 7,975,396 bytes, and the hardware instruction
and register checks pass. This is precompilation of observed states, not a new
claim of corrected artwork or guaranteed 30 FPS in every scene.

The builder's register checker previously rejected a valid pixel-only intermediate
pack merely because it had no vertex stage. It now accepts either nonempty stage
while retaining both register limits and instruction validation. The real 717-
pixel intermediate and the final combined pack passed. Cache/pack unit suites
(three each), twelve recorder tests, and 2,556 ARM copy equivalence cases passed.

The prepared game executable's SHA-256 matches the code embedded in the user's
WUHB. Publish only RPX, shaders, markers and the retained `direct-romfs-source.bin`;
do not replace the bundle, RomFS assets or saves. Preserve release
`kid-current-20261119-sd` for rollback. Upload uses `--no-readback` as requested.

## CPU timing behavior

An opt-in `content/cpu-timing-enable` marker enables render-phase wall-clock
measurements and an automatic renderer report every two seconds, alongside
frame gaps, conversion, storage and audio summaries. Worker elapsed-time
accounting now runs with timing enabled in release builds; the old zero-percent
report did not establish that the worker was idle. These are elapsed durations,
not an exclusive CPU instruction profiler or a measure of physical GPU saturation.

The recorder's existing Capture performance action selects `set diag 2` for ten
seconds: thread wait objects, wake sources, ready delays, kernel-lock acquisition,
SVC/native-service durations and CPU rendering costs. It then returns to level 1;
titles with this marker retain render-phase summaries. `set diag 0` disables the
probes for an overhead comparison; `set diag 1` restores the marker's CPU timing.
Averages can hide rare stalls, so correlate them with maximum frame gaps and
compile/I/O event times in the same session. Skip the first report's initial
counter baseline when calculating rates. GPU pass-stamp intervals can include
command-starvation gaps and must not be treated as exclusive GPU busy time.

Status: executable and matched shader pack built and checked, then uploaded
and activated as `kid-cpu-shaders-20261121-retry` (43,996,820 bytes, size checks
without readback). The first transfer was interrupted before activation. Hardware
performance of this new release remains untested. `set diag 0` also stops automatic renderer reports;
`set diag 1` restores them.

## December 6 hardware shader playtest

The initial diagnostic capture recorded seven missing combined vertex and
geometry states and one fragment state. Several gameplay windows ran at
about 20 FPS with 1,600–2,600 CPU fallback draws per sample. Pixel program
loads in those windows took tens of microseconds. A separate sequence ran
at 22–24 FPS with no CPU fallback draws or fragment misses and had frequent
gaps before presentation. Treat those as distinct performance observations.

Four captured geometry combinations passed GPU translation, compilation,
and register validation. The candidate appended those programs to the
original pack and kept the original pixel index. On Wii U, the candidate
loaded at least two of them, at vertex indices `0x23f` and `0x240`. The
captured gameplay held about 30 FPS with 0–120 CPU fallback draws per
sample, and the player reported an improvement. The gameplay routes were
not frame-identical, so the measurements do not quantify an exact speedup.

A baseline relaunch loaded one generated pixel shader from physical SD and
recompiled it in 10 ms. Cemu also rejected a deliberately truncated
generated cache, rebuilt it, and rendered with the packaged shaders.
Cemu loaded the two selected startup programs in 54 µs using about 9.8 KB
of source shader blocks. The matching warm-up overlay was staged for Wii U.
The Wii U warm-up run reported four startup vertex loads totaling 187 µs,
versus two totaling 50 µs in the geometry-only run. The two selected
programs subsequently appeared in gameplay. Later warm-up samples ranged
from 27.4 to 29.8 FPS. The runs covered different gameplay, so these
samples do not establish a frame-pacing benefit from warm-up.

## Geometry fallback profiling

With CPU timing enabled, `[geometry-hot]` records name the exact combined
shader key where a GPU candidate exists. They count input vertices and draws
and measure elapsed time across CPU vertex shading and geometry processing.
A zero key groups routes without a captured GPU candidate. Reports are
bounded, so totals from the log cover the reported hotspots.

Pass the recorder log with `--runtime-geometry-profile LOG` when building
with the corresponding shader-miss capture. Builder aggregates repeat samples
and orders the captured geometry variants by elapsed time, then by vertices
and draw count. The log supplies rankings, while the miss capture supplies
the programs and their pipeline state.

### Native CPU and frame tracing follow-up

The original capture supplied five distinct geometry programs for native CPU
translation. Four generated native code, including GPU-rejected entries
`0x05` and `0xb6`. The workstation differential harness compared 8,000
invocations and 18,008 emitted primitives against the interpreter with zero
differences. Entry `0x59` requires nested two-way branches and contains a
backward conditional jump, so it stays on the interpreter.

The 24 FPS hardware window showed zero CPU fallback and zero fragment
misses. At frame 164 the 148.8 ms presentation gap included a 138.9 ms
submission gap, with an empty queue at presentation and 0.32 ms spent
presenting. A 22.2 ms uncached RomFS read was reported nearby. This identifies
a gap before GPU submission and leaves the guest-side cause open.

With AV timing enabled, the new `[frame-trace]` rows use the same hardware
clock for guest waits, RomFS reads, GPU submission gaps and presentation gaps.
Run `python tools/wiiu_diagnostics/analyze_frame_timing.py session.log --trace`
on one recorder session to list overlapping events for each delayed
presentation. Reports capture long intervals, including waits that finish
after a slow frame. Overlapping intervals can run on different threads.

### December 7 hardware trace

The recorded route averaged 29.84 presentations per second with ten gaps
over 50 ms and a maximum gap of 87.44 ms. The largest gap contained an
83.08 ms submission gap and a 33.13 ms uncached read at offset
`0x1b21dc60`, the first 256 KiB of `/us/movie/S14.moflex`. Presentation
itself took 0.34 ms. The overlap identifies a bounded preload candidate.
It does not establish how much of the submission gap the read caused.

Entries `0x05` and `0xb6` both ran as native CPU code on real hardware.
The ranking still exposed substantial cumulative fallback work. Entry
`0xb6` led this capture at 257.42 ms across 2,862 draws, followed by
interpreter entry `0x59` at 112.06 ms across 330 draws.

The analyzer's `--warm-ranges` option emits optional RomFS preload hints
from reads that overlap delayed presentations. The Kid Icarus candidate
preloads only the observed 256 KiB range. Test it with the same checkpoint
and inputs. Check the preload line, whether the read becomes a cache hit,
the presentation gap, and matching frames before comparing performance.

Entry `0x59` now has a candidate native CPU translation with the PICA
interpreter's conditional stack, backward jumps and instruction limit.
It stays on the serial CPU path. The captured-program differential run
compared 10,000 invocations and 2,015,911 emitted primitives with zero
differences. A separate synthetic run compared 46,000 invocations.
The PowerPC module links with all five captured geometry programs.
Test this module separately from the RomFS preload to identify which
change affects each timing measurement.

### Twinbellows and later slow presentations

In the December 7 hardware run started at 15:08, frames 22900–24730
averaged 29.81 presentations/s. The two gaps over 50 ms overlapped
20–23 ms between guest submissions, with 2–3 commands still queued
before the next submission. Final presentation took under 0.4 ms in
both cases. The trace had no RomFS read or guest wait overlapping either
gap. A submission interval with queued work does not prove GPU starvation.

A later 2.021 s sample ending at frame 30042 dropped to 23.75
presentations/s, with ten gaps over 50 ms and a maximum of 55.48 ms.
Only submission-gap events overlapped those delayed presentations.
The sample reported no shader compiles and 37.25 ms of native CPU
geometry over 48 presentations. Keep this sample separate from the
S14 movie preload case. For a matched replay, capture when queued
commands are picked up and completed to distinguish queue residence
from time spent processing the lists.
