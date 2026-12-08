# Shared runtime, system archives, and shaders

See [Wii U saves and Data Management](tools/wiiu_diagnostics/WII_U_SAVE_DATA_AND_DATA_MANAGEMENT.md) for the hardware traces, save layout, quota findings, and reproduction steps.

This fork starts from 3Dii U upstream commit `90ac09e`. Its existing WUP build links the Wii U runtime with generated game code into one RPX. The title packer also copies 3DS system archives, an extracted shared font, the game's shader index and shader programs, and its optimized fallback pack into each title. Runtime updates currently require new per-title executables.

## Runtime and launcher

Each supported WUP retains its own Wii U Menu icon and bundles a runtime,
factory game module, assets, and required 3DS system archives. These titles
can process the same SD update inbox. The optional 3DS HOME title can
provide a library frontend and additional archives. A shared runtime
upgrade across independently installed titles is still a separate design
problem.

The Converter library namespace is `edc83de4-6e36-4d27-961a-7a42dcaab123`, a UUID generated once for this fork and recorded in preserved-input manifests. The launcher and companion apps use it as a stable family identifier. Game saves are indexed by the original 3DS base program ID and the Wii U account within that namespace. Rebuilds and updates reuse those keys. The UUID does not replace the Wii U title ID, the console identity used for networking, or a per-game ID.

For acceptance, install two module-capable WUPs and initialize their saves.
Queue a replacement binary and shader pack for the second title. Launch the
first title to process the inbox, withhold the SD binary package, and
launch the second title directly from the Wii U Menu. Check that it uses
the saved replacement and shared shaders and that both player saves
survive. Repeat with an interrupted or incompatible update. The Cemu
prototype demonstrated the handoff using the 3DS HOME and Urban Champion
titles. Verify the actual Menu launch and saves on Wii U hardware.

Use an SD catalog as a rebuildable index for the library. Each entry records the original 3DS program ID, the Wii U base title ID, the installation device, and the ExeFS icon reference. Reconcile the catalog with the Wii U title manager’s installed-title list. Use the Converter’s title-ID pattern to narrow the list, then confirm identity with the installed Converter manifest or a matching catalog entry. Index each base title once and associate its update with that entry. Rebuild missing entries when installed metadata is readable. Report an unavailable device separately so unplugging USB does not remove its entries.

Use a small versioned C ABI between game modules and the runtime. Start with a minimal PowerPC RPL that exchanges callbacks and data with the launcher. Verify load, symbol resolution, memory requirements, exit, and switching between two payloads on Aroma hardware. A system RPL being loadable does not establish that a user RPL can load from the intended storage location. If teardown cannot safely reset all guest resources, relaunch the launcher process between games. Bump ABI versions only for incompatible changes. Fixes inside the ABI can ship as one runtime update. Changes to the recompiler's generated game code still require rebuilding modules.

A full WUP built with `--preserve-conversion-inputs` keeps the original base and update program inputs separately in `content/conversion-inputs`. This includes the raw ExeFS payloads and the decompressed ARM code. Its versioned manifest inventories retained and effective files by relative path, size, and SHA-256. Unmodified base and update RomFS images are already in title content. When a RomFS mod is applied, the Builder also retains the pre-mod images. This is the input format for future on-console conversion. Module generation, activation, and rollback are separate from this packaging step.

The PC Builder can export games, replacement native modules, and precompiled shader packs into the same SD inbox, `3ds-converter/inbox/`. Each package declares its kind, the library namespace, the game and input identity, compatibility requirements, and file sizes and hashes. The launcher validates these packages before importing them. Replacement binaries go in the individual game’s save data, in a dedicated module directory beside the player-save directories. Shader updates go in the launcher’s shared shader library. For installed titles, test whether the launcher can import and load modules from each game’s native save area. On homebrew, the equivalent layout uses persistent per-game save directories on SD. The Builder CLI exports shader-only packages with `--output-format launcher-shaders` and `--card` or `--out` pointing to the SD root or a staging root. The exporter publishes the folder after the GX2 shader pack, index, fallback pack, and manifest are present. Shader-only imports update the shared shader library and per-game index without replacing the game module. Native module and shader updates retain the previous usable generation until activation succeeds. Wii U-generated modules and shaders can use the same library formats.

### Writable file precedence

Resolve each file within its own title, archive, and account namespace. For reads from an overlay-enabled namespace, check the matching writable layer first and fall back to the installed file only when there is no override. Route writes to the writable layer and preserve the installed source. Guest NAND writes belong to the system overlay, while replacement game modules belong to the corresponding game's save area. Shared shaders use the launcher shader library.

Expose one persistent guest SD card to all titles in the shared runtime. Map the guest SD root to the `SD3DSCARD` directory at the root of the physical Wii U SD card. A file written by one title remains available when another opens the same guest SD path, subject to guest archive permissions. Keep guest NAND, per-game saves, and the shader library in their own namespaces.

Keep ordinary player saves separate from executable overrides. Only activate a replacement module through the validated update manifest. Where a namespace allows deleting a base file, record the deletion in the overlay so a subsequent read cannot bring the installed copy back. Removing a module update explicitly selects a previous validated generation or the installed module.

Storage preferences live at `3ds-converter/storage.json` on SD. The version 1 record has `launcher`, `system`, and `games` destinations and an `overrides` map keyed by 3DS program ID. Destinations are `nand` or `usb`; an override replaces the game default. The shader library follows its launcher save area and replacement modules follow their game save areas. For staging tests, `python3 builder/launcher_storage.py SD_ROOT --all nand` or `--all usb` selects a destination for everything and clears overrides. Automatic installs should hand verified WUP folders to the existing GX2 installer integration and require the selected USB device to be available before writing. Changing preferences configures future installs; relocation of already installed data requires its own verified transaction.

Bundle required system files with game WUPs by default. Use the HOME Menu’s system files as a fallback for additional assets where cross-title access is available. Explore optional thin Wii U Menu titles only after proving a supported way to pass a game ID to the launcher and verifying that existing saves can be imported safely.

## HOME Menu suspend and resume

The North American HOME Menu dump (`0004003000008F02`) has distinct APT IPC paths for launching a title and waking an existing application. The recompiled ARM code writes the IPC headers below to the thread command buffer before calling SendSyncRequest.

| Header | APT command | Guest instruction address that loads the header |
| --- | --- | --- |
| `00150140` | PrepareToStartApplication | `0012e9b0` |
| `001b00c4` | StartApplication | `00139408` |
| `002e0044` | LeaveHomeMenu | `0011a878` |
| `001c0000` | WakeupApplication | `0011a9fc` |
| `00190040` | PrepareToStartSystemApplet | `0011abcc` |
| `001f0084` | StartSystemApplet | `0011a9ac` |

The current launcher handoff relaunches the Wii U title. Implementing the 3DS HOME behavior requires a resumable guest and APT foreground transitions. Keep one game suspended while HOME is active, preserving guest threads, memory, timers, IPC state, and the graphics state needed to resume. Release reconstructible host graphics caches if memory measurements show pressure. Test resuming the same game at the same point, then opening a different game and confirming that the old session is released after its pending saves finish. Consider a versioned disk checkpoint only if the resident approach exceeds the measured Wii U memory budget.

References: [Nintendo 3DS Operations Manual](https://www.nintendo.com/eu/media/downloads/support_1/nintendo_3ds_14/Nintendo3DS_OperationsManual_UK.pdf#page=20), [3dbrew APT services](https://www.3dbrew.org/wiki/NS_and_APT_Services), [3dbrew memory layout](https://www.3dbrew.org/wiki/Memory_layout).

## System archives

The shared shader store is named **3DS Shared Shaders**. Game WUPs
bundle the system archives they need. A game can also look up an archive
it did not bundle in the HOME Menu's shared data where available.
Keep HOME-specific system files and the HOME layout in its own storage.
Each game's progress remains in its own save.

Label the Builder's shader packs **3DS PC-Generated Shader Data** and the
console's generated cache **Wii U Shader Cache**. Give each its own clear
action. The save editor manages player data only. The updater manages
replacement modules and their manifests.

The North American HOME Menu's **Manual** action first reads the logo from the
manual viewer title `0004003000009202`. Keep the NCCH header's logo region as
well as the applet's executable and RomFS when importing that title. In Cemu,
with the original logo present, HOME sent APT PrepareToStartSystemApplet and
StartSystemApplet for applet `0x115` with a `0x18`-byte argument, then called
ExitProcess. The current StartSystemApplet stub acknowledges the launch
without creating the viewer. To display a game's manual, the runtime must
launch the viewer with that argument, expose the selected game's manual
content separately from its executable RomFS, and return to HOME on exit.


Expose the same guest NAND and SD filesystem to the HOME Menu, games, and system applets. Games should be able to open HOME Menu-created files through the guest archive APIs wherever the 3DS grants access. Keep writes in the shared writable guest state so they follow the title across a runtime restart. Resolve a game’s manual, system applet, or system module request through the active regional system installation, using the calling title’s identity when opening title-specific assets such as manual content. The launch path must return control to the caller when the applet closes. This is a runtime requirement, and applet launch and return remain to be implemented.


Provide an import action for the user's 3DS system files. Validate the archive IDs and format, then store one copy in runtime-managed storage for all games in the launcher. Start with a directory the launcher can access on SD. A single launcher-owned installed data area can be tested if users prefer USB or internal storage. A separate system-files app adds cross-title access and lifecycle requirements, so test that access on hardware before making it a required install. Individual games declare the archives they need. Keep user dumps and console keys outside the repository and releases.

Offer a separate, shared 3DS system installation imported from the user's own NAND dump or system-title CIAs. Preserve the supplied snapshot locally, and index its installed titles by title ID, version, and content hashes. Stage and validate the new snapshot before activating it, keeping the previous usable snapshot for rollback. Extract only the files a service needs at runtime and share those across games. Importing a snapshot and making its files available does not implement the 3DS system services or boot its operating system. Keep console-specific keys, tickets, account data, and saves private. Per-game updates and DLC remain attached to their game, even when their files came from the same import.

As a long-term frontend, run the user's dumped 3DS Home Menu with the services it needs. Present the existing Converter game library through guest title enumeration and icon queries, using each game's ExeFS SMDH metadata. Route a guest game launch request to the same validated title-ID launch path as the Wii U GamePad library. Keep the source NAND snapshot immutable and hold Home Menu runtime state in a writable overlay. The host library remains the source of truth for installed games. Acceptance requires navigating a real dumped Home Menu, displaying icons for two imported games, launching each through the shared runtime, and returning to the menu.

To prepare an SD card for a shared-archive runtime test, run `python3 builder/shared_archives.py EXTRACTED_ROMFS_DIR SD_ROOT/3ds-converter/system-archives --activate`. The importer reuses matching archive blobs across immutable sets and verifies the selected blobs before publishing the index. The Wii U runtime checks for each bundled archive first, then resolves missing archive paths through the shared index. Existing standalone packages continue to bundle their archives. For an isolated hardware test, add `--shared-archive-probe` to a full Builder pipeline command targeting `--card`. It stages a separate Wii U Menu title and the shared SD data. The probe omits bundled archives and the unpacked shared font. The standalone title and its saves remain separate. Verify a title that requests the shared font, then check the same title with the shared index absent to confirm the dependency. Hardware results are pending.

## Shader storage and correctness

Give the launcher one shared shader library in its writable shared save storage, subject to hardware checks for capacity, access, and recovery. Keep the shader library in its own directory with a compact per-game index and separate it from each account's game saves. Every game requests shaders through the same launcher runtime interface. Share common built-ins and exact compiled blobs. Retain each game's vertex, geometry, material, and fallback selection keys. Keep generated cache entries versioned by shader semantics, stage, target, compiler, and binding layout. Reuse byte-identical programs safely and treat broader semantic deduplication as a separate correctness change. Stream the selected programs and keep a bounded resident cache. On the PC, the library installer stores identical pack files by hash. Rollback checks the previous manifest, installed game identity, shader contract, and all three blobs before replacing the active pointer. The module runtime imports staged shader packages before selecting a game and reads the active or previous generation. Builder exports default to the shared SD store. An explicit USB export uses the existing launcher-save backend when that backend is available. The SD store is accessible from independent titles without a launcher install. Packages without a destination use the launcher’s mounted native save, with NAND recognized first and USB as the alternative. This lookup does not mount another title’s save or move the launcher. Verify both destinations and interrupted imports on hardware before enabling this flow by default. Install new indexes and library generations without discarding the previous generation before the new one is usable.

The eight Builder 2.0.2 packages built for the hardware test contained 134,182,344 bytes of fallback packs. Four were byte-identical, with five distinct whole-file hashes overall. Whole-pack deduplication alone would avoid 50,324,568 bytes for those inputs. Per-program deduplication may save more. This measurement covers the fallback packs only.

Start the renderer audit with identical captured draw inputs and a reference output. Record guest registers, vertex inputs and varyings, texture and sampler state, and render-target contents before and after the draw. Verify on GX2 hardware before promoting any correction. Prioritize attribute mapping and shader arithmetic, then clipping, depth/stencil, and blending. Keep an accurate fallback available while compiling specialized shaders. Match images and frame timings for the same scenes with warm and cold caches.

## Review standards

Module-capable game packages use a factory module in title content as a
recovery path if the saved module cannot be staged, loaded, or matched to the
guest program and runtime ABI. Keep the factory and saved staging names
distinct so the dynamic loader can resolve each independently. The Builder
records UTC build dates in the base and replacement manifests. A later base
build can supersede an older saved module after the base boots successfully.
Keep this retirement scoped to the title's replacement files and preserve
player data.

- Make build inputs traceable to a source revision, game dump and update identity, toolchain, ABI, and shader format. Record these in a build manifest.
- Keep runtime, content, and cache updates independently versioned. Validate dependencies before switching to a new generation. Exercise rollback and interrupted writes.
- Require a small regression fixture for a shared defect when existing tests cannot catch it. Record hardware scenes, what was measured, and where coverage remains incomplete.
- Treat visual correctness as the baseline. Measure frame-time percentiles and stalls alongside FPS, memory use, shader coverage, and file size before changing defaults.
- Make standalone WUP and shared-runtime changes reviewable independently. Keep legacy recovery and save migration paths through the transition.

The Shared Storage menu uses one Move shaders row. Left or Right chooses an available destination, and A opens confirmation. A successful move verifies and flushes the copy and persists the selected device as the new default before source cleanup. If neither alternative is available, the row explains that another device is needed.

## Shader storage measurements

The USB Urban Champion factory boot on hardware read its 3,561,988-byte
GSH as a resident pack. The timestamps bracket shader table loading at
1,495 ms. The runtime reported no GSH file seeks during drawing for that
pack. This is a single baseline, without SD update lookup or FTP traffic.

3DS HOME and Urban Champion have six distinct bundled shader files across
their GSH, index and fallback packs. Current whole-file deduplication
would save no bytes across the two titles. Comparing exact GFD shader
header and program payloads within matching stages gives 1,104 common
records (2,253,492 bytes) in the ordinary packs and 567 (13,568,484
bytes) in the fallback packs. These are payload-level overlap estimates
before accounting for indexes, alignment or copies still bundled in WUPs.
The fallback pack is the largest candidate for deduplication.

The current generated shader cache is already scoped to the guest game,
shipped index and shader-generator revision on SD. It retains GLSL
source and queues compilation again on startup. Imported PC packs use
the runtime shader contract plus code and exheader digests. Shared-pack
startup hashes the matching blobs before the renderer reads them, while
the bundled path loads the shader files directly. Startup hashing and
validation costs need to be measured on the same title and lower-level
reuse needs to preserve the original header and program pairing.

The SD option is currently the cross-title store. For native storage,
the runtime uses the running Wii U title's mounted common save and
checks for extracted target content inside that save. It does not open
another installed title's shader save. A native per-game design can
instead let the destination title consume its own matching package
from the same SD inbox. HOME can leave that package queued until the
game is launched.

A full shader generation in the measured builds occupies 19.30 MiB for
HOME and 19.46 MiB for Urban Champion. Native per-game storage would
therefore need quota growth even for one full replacement with the
current 16 MiB initial common quota. Keeping two wholly different
generations takes about 39 MiB before filesystem overhead. The bundled
pack remains installed separately. Those costs favor publishing only
changed shader data or retaining the bundled pack as the native
fallback when there is no room for two imported generations.
