# 3DS2U fork regression audit

Baseline: `d9f0de8` on December 8, 2026. This inventory compares the fork’s current source with original commits, both parents of relevant merges, and recorded hardware tests. An ancestor commit establishes provenance. A current code path or a passing test establishes stronger evidence that the behavior survived. Hardware results apply to the recorded build and scene.

## Luigi’s Mansion: Dark Moon / Luigi’s Mansion 2

| Behavior | Provenance and evidence | Status in the current fork |
| --- | --- | --- |
| DSP startup and display transfers | PR #7 (`cf89098`), followed by the target sizing and stale-buffer changes in `237b0f3` and `cfbc529`. PR #6’s runtime and Wii U work landed as `64f3a44` and `31725e9`. | All five commits are ancestors. Current GX2 code still includes the on-demand shader pack loader and title render profile. A fresh-build hardware replay through the intro, E. Gadd’s DS, and the first mansion scene is needed to verify the complete behavior. |
| Vertex worker and first-use shader cost | `d74f859` and the [Dark Moon hardware notes](DARK_MOON_SHADER_DISCOVERY.md). Parking idle vertex workers reduced the two recorded shader compilation stalls from 9,214 / 3,875 ms to 919 / 1,167 ms. The later fresh-cache comparison recorded 154 versus 31 pixel compilations, with differing replay lengths. | The shader compiler, GPU runtime, and native geometry paths remain in the fork. The local replay artifacts are useful baselines. Exact shader coverage and pacing depend on the generated pack and must be checked with a clean shader store. |
| Lab frame rate and quality modes | The hardware notes record a stationary lighting off/on/off run at 20.8 / 25.2 / 20.7 FPS and a separate lower-scale capped run at 29.6–29.7 presentations/s. PR #6’s squash omitted its original title-specific 30 FPS hold, `-O2` override, and `DARKMOON.md`. | The fork now has its own Balanced/Sharp/Fast policy in `darkmoon_policy.h` and applies it from GX2. Persistent mode selections and equivalent visual quality under the latest runtime still need a hardware replay. The recorded lab runs are specific to their settings and scene. |

A December 8 clean US asset build used the tracked observations without any private learned shader logs. The resulting index mapped opening vertex keys `a0fe8d2b588dce55` and `ee4b6f52ab594d90` to slots 49 and 51. The tagged-material and compiler queue tests passed. Builder explicitly skipped the historical 167-entry generated fragment catalog because its generator fingerprint no longer matches. None of those 167 exact historical keys appeared in the new index, although all 5,721 supplied fragment states passed the current exact-or-canonical coverage check. This establishes a catalog compatibility gap, not 167 confirmed runtime misses. Regenerate from the corresponding observed states with the current generator, or collect a fresh hardware replay to identify gaps. Relabeling old GLSL with a new fingerprint does not validate it.

The existing US playtest entry reports the E. Gadd freeze improved and remaining cutscene frame drops. The European entry records slowdowns and a sometimes-black GamePad map. Keep separate US and European checkpoints and compare the cold and warmed opening, lab, mansion entrance, GamePad map, and cutscene audio.

## Ever Oasis

| Behavior | Provenance and evidence | Status in the current fork |
| --- | --- | --- |
| Blur, depth and dialogue stencil | `ddb4720` and the [Ever Oasis hardware notes](EVER_OASIS.md). The measured packed depth matched the reference after the viewport correction. The tester confirmed the purple dialogue rectangle disappeared when stencil-capable sampleable depth replaced the intermediate float-only format. | The title-scoped GX2 sampleable depth and GPU depth-copy paths are present for `00040000001A4800`. Verify the three original scenes on hardware, including dialogue because the earlier post-fix evidence was the tester’s observation. |
| Garden 20 FPS to 29.9–30.0 FPS | Same commit. False PICA IF-stack overflow in the shader generator forced 15 CPU fallback draws and about 13,062 vertices per presented frame in the slow capture. The fix compiled missing key `a3d510a38f5b7082`. The follow-up used 480p and did not lower resolution further. | The generator fixture remains. A newly built pack must contain that lookup and reach the GPU in the Garden on the latest runtime. An old pack or a failed import can regress this behavior even with the source correction present. |

Record the runtime commit, shader generator contract, pack fingerprint, import device, actual lookup hits, and presentation interval together. On December 8, the rebuilt index mapped the Garden key to vertex slot 11 and matched the December 7 index byte for byte (SHA-256 `479e5ca91eb27b05914861a580ed57b9044384904638bb36b87051dd0fd5c004`). The controller-shortcut runtime and this shader pack were packaged as a v1 native update after checking the USB base marker. The package ID was verified locally. Installation and Garden replay remain pending. The existing Garden result does not establish a whole-game frame rate.

## Integration review

| Integration | Finding | Current disposition |
| --- | --- | --- |
| PR #54, `b4046eb` | Incoming commits `68bb512` and `4b7fab0` supplied a launch-time Wii U update requirement reset. The merge discarded its startup call, writer and declaration while retaining the table helper. | Confirmed loss on the published baseline. The original path covered marked native 1D bases and matched updates after launch. It could not rescue a title blocked before startup. A local restoration candidate was compiled and held out of the branch for review and hardware validation. |
| PR #54, `b4046eb` | Restored ZL+ZR as a default menu shortcut. Current Builder rejects it as a configured pair, while the runtime still accepts it as its default. | Confirmed loss on the published baseline. The fork restores left-stick-only by default and continues to accept other valid custom chords. The overlay checks and a native Wii U build passed. |
| PR #54, `b4046eb` | Resumable execution and save states were kept as experimental opt-in, with `THREEDII_SESSION_STATES` default changed from 1 to 0. | Deliberate policy change. Check current frontend/menu combinations and loading older state files before deciding whether to restore the earlier default. |
| PR #54, `b4046eb` | Removed the old desktop-locale-to-game-language default and the Builder’s repair of existing missing or blank room directory URLs. | Current language selection has a Console default mode. Current runtime supplies the room-directory default when empty. These are behavioral changes, with replacement paths to test before bringing the old implementations back. |
| PR #54 and subsequent work | RomFS read-ahead and course music worker, per-console multiplayer identity, safe mixed indirect calls and save-state initialization show up in the current fork despite differences in the historical merge. | Retained or reinstated in current code. Verify with the original race-transition, room and checkpoint scenarios before attributing a recurrence to the merge. |
| PR #112, `90ac09e` | Brings in upstream Virtual Console menu work. The merge has no manual remerge delta. | No manual conflict resolution identified there. Its imported behavior still needs comparison with the fork’s default menu policy. |
| Creeper Boy integration, `f820e0c` | Reconciled the keyboard row with the fork’s HOME row and altered the overlay row layout. | Both rows were present in the merge result. The latest branch has subsequent keyboard/storage work. Treat current software keyboard, submenu focus, and HOME handoff as a coupled regression test. |
| 2.0 baseline, `684567f` | Large integration that contains the Dark Moon investigation document and predates PR #54. | Checked the named game fixes and their surviving code paths. The rest of the baseline needs behavior-by-behavior comparisons, especially for changes that existed only in deployed RPX or shader files. |

For an individual disputed fix, compare `git show --remerge-diff <merge>` with `git diff <merge>^2 <merge> -- <paths>` and inspect the code now executed by Builder and the runtime. Merge statistics include conflict markers and unrelated upstream additions, so they do not count lost features.

## Other prior fixes tracked for regression tests

| Area | Current evidence and replay |
| --- | --- |
| Pokémon X forest performance | The [vertex-cache notes](POKEMON_X_VERTEX_CACHE.md) record a repeated 20 → 29.7 → 20 → 29.9 FPS comparison. The current Wii U backend still applies the title-specific cache bypass. Repeat the stationary and B + diagonal routes separately. The battle-floor workaround and leaf-shadow flicker require separate visual checks. |
| Mario Kart 7 race hitches | `29b5ebe` and the current RomFS service contain read-ahead and course-music workers. A preset or a build missing the per-file hint can behave differently even with those workers present. Compare the same track and final-lap transition, with normal and final-lap audio assets, against a run with profiling enabled. |
| Mario Maker 3DS writes and HOME handoff | `0181b15` records the file-error fix and `9f114ae` the HOME handoff work. The user confirmed that Mario Maker launched from HOME and got past the bird screen. Use the same installed USB title, create/save a course, restart via HOME, and reopen it. |
| Multiplayer identity and scheduling | `049c75d` and `11ced0c` record the identity and worker-priority changes. The room service still calls `cfg_console_id()`. Recheck distinct identities on two Wii Us and a Cemu-hosted replay at 250 ms, with game-level traffic measured after joining. |
| Managed save storage | `d9f0de8` adds the managed-save work. The user saw both native entries, and Configs migrated byte-for-byte in the observed test. Check clean installs, interrupted moves, and boots without SD separately. Fast Open remains experimental and has no verified hardware speedup. |

## Source-to-package findings

- **Mario Kart 7 streaming is a confirmed packaging gap.** Commit `29b5ebe` added the runtime workers and a standalone hint generator. Both survived PR #54. The Builder has no call to the generator in this baseline. Its ordinary output consequently does not generate the course ranges or enable the optional per-file reader. The manually staged hardware test supplied those inputs. The follow-up Builder change enables the same hints for full US Mario Kart 7 builds. The staged RomFS fixture produced 39 regions and 38 stream pairs. A subsequent native-update test against an older base manifest generated all 39 hints, linked the installed RomFS, and rejected a changed image. Existing US installations can receive the hint payload without a full reinstall, pending hardware confirmation. A full Builder install and real Wii U race are still pending. Close the gap by generating hints against the exact packaged RomFS, then verify the startup reports indexed tracks and the tested race queues both normal and final-lap music. See [the streaming architecture notes](../../ARCHITECTURE.md#optional-wii-u-romfs-streaming-hints).
- **The Wii U room priority survived.** The incoming PR #54 revision, the merge result, and the current fork all set the room worker to priority 14 when its existing priority is lower. The same three versions enable early delivery of eligible frames for the tested MH4U title. Preserve both behaviors and look for the priority line in hardware logs.
- **PR #54 selected a different vertex cache implementation.** It kept the upstream first-use streaming path and retained hit/miss counters, replacing the incoming hash-on-hit branch. The current fork preserves that choice and also retains the Pokémon X cache bypass. Keep this as a matched performance comparison before changing either cache policy.
- **PR #16 merged without a manual conflict delta.** Its incoming commit `92040a8` adds compressed CRO loading and preserves static-only CRS metadata. This establishes the source integration. A current Mario Party package boot is a separate check.

## Checks on this baseline

- The PICA IF-stack regression passed. False and ELSE paths consume no IF slot, and a genuine ninth push remains rejected.
- The native geometry conditional suite passed, comparing 46,000 primitive runs with zero differences. The Dark Moon policy assertions also passed.
- The mixed indirect call and checkpoint transaction tests passed. They cover host logic and do not validate launch, presentation, or persistence on hardware.
- The baseline surface-retirement harness lacked a stub for `wiiu::menu_open()`. After restoring that coverage, the test passes both retention while the menu is open and 10,000 full-overwrite cycles. This is a host test, not a diagnosis of any hardware crash.
- The saved-base hashes matched the six native titles on USB. Their original shader contracts differ from the current contract, so Builder refused binary-only updates. The installed 3DS HOME uses a legacy 3D title ID outside the normal native update path. The seven-title batch was set aside during this audit and nothing was installed.

## Follow-through

1. Review confirmed losses first and decide which to restore. Keep the version reset isolated from unrelated firmware state and prove it on a disposable title before distributing it.
2. Reproduce the Dark Moon and Ever Oasis hardware checkpoints with a fresh Builder output and real Wii U, then repeat with an already populated shader store.
3. Keep a compact record for each validated fix with the commit, exact build options, shader fingerprint, checkpoint, expected result, and whether it ships in Builder or only in a local candidate. Preserve logs and measurements without committing game binaries, keys, or saves.
