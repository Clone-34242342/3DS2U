# Wii U saves and Data Management

This records the console behavior observed while adding independent saves for 3DS2U. The latest hardware tests used USA System Settings title `0005001010047100`, version `0x00C5` (197), on Aroma. The distinction between ACP enumeration and the cards displayed by the System Settings application is important.

## Observed behavior

| Check | Shared Shaders | Configs |
| --- | --- | --- |
| Save title ID | `000500003DF3C703` | `000500003DF3C704` |
| ACP list on NAND | Returned at index 11 | Returned at index 12 |
| Direct ACP metadata lookup in System Settings | Success, expected English name | Success, expected English name |
| Direct ACP directory lookup in System Settings | Success, one common directory | Success, one common directory |
| Native screen with original order | Visible | Absent in the captured System Memory end page |
| Native screen after swapping those two returned IDs | Absent | Visible |

The read-only trace recorded 27 IDs from `ACPGetSaveDataTitleIdList`. The application itself made 12 metadata lookups and 12 directory lookups in the captured pass. It did both for Shared Shaders and neither for Configs. A diagnostic that exchanged only the two IDs in the returned array caused the hardware to do both lookups for Configs instead. The operator confirmed Configs took the card and Shared Shaders disappeared. The experiment did not change any save directory or title ID on disk. The SD card was restored to the read-only diagnostic afterward.

The A/B test establishes that two colliding entries contend for the same presentation record. A later reproduction in the actual System Settings UI in Cemu showed the same symptom with just three test IDs in the family `000500003DF3C7xx` and no installed software for any of them. The menu showed one card. Moving only the Configs fixture from `000500003DF3C704` to `000500003DF3C800`, with its name, product code, icon and save files unchanged, made both cards visible after reopening the volume. Therefore the hardware's observed count of 12 was not a global limit. The UI groups same-family save IDs in the tested cases. Moving IDs earlier in the ACP list is a diagnostic only.

The Builder and runtime now reserve `000500003DF3C800` for Configs and keep Shared Shaders at `000500003DF3C703`. A new install feeds separate families to the native merger. Existing installations prefer the owned managed `3df3c704` config as the migration source, retain it as a backup, and switch their active path only after verifying and flushing the copy to `3df3c800`. Older base WUP manifests remain valid during an update, and updates carry the new standalone-save metadata.

## System Settings executable review

Inspect a locally dumped `set.rpx` and its code, content, and meta directories. Keep Nintendo executables, assets, and console dumps out of the repository. The addresses below are the USA v197 RPX virtual addresses. Resolve again for another build. Trust relocation symbols over branch encodings in the file when a branch is relocated.

| RPX address | Observation |
| --- | --- |
| `0x021a2c8c` | Save ID list wrapper. Requests capacity 3,000 and copies the returned count to its caller on success. |
| `0x021a2cb0` | Relocation to `ACPGetSaveDataTitleIdList`. |
| `0x021aae14`, `0x021aae34` | Calls that wrapper for MLC device 3 and USB device 4. |
| `0x021a2774` | Relocation to `MCP_TitleListByDevice`. System Settings collects installed software separately. |
| `0x021a5af0` | Relocation to `ACPGetTitleSaveDirEx`. The wrapper passes a capacity of 36 directory records. |
| `0x021a5b1c`, `0x021a5b30` | Relocations to `ACPGetTitleSaveMetaXml` and `ACPGetTitleMetaXmlByDevice`. |
| `0x021ac720` | Metadata work is scheduled in a six-member array. For the row classification compared to 5, this worker calls the save metadata API. The other path calls the installed title metadata API. |
| Near `0x021ac000` | Directory lookup is also scheduled through a six-member array. This is a work batch size. It does not make the overall title capacity six. |

On the hardware test, FTP showed 13 directories in the NAND `usr/save/00050000` tree. Eleven ordinary title saves preceded the two 3DS2U entries. Only ten of those eleven title IDs also had installed software on NAND. The remaining ordinary save, `000500001010EC00`, had its software on USB. System Settings requested details for those eleven and one 3DS2U entry. That leaves both a per-volume inventory bound and an orphan/software association rule as possibilities. The 27 raw ACP records are not necessarily 27 stand-alone cards in this view.

The 3,000-ID request and the 36-directory request apply to different buffers. The six-item job arrays are a third limit. None can be used as proof of a 12-title limit. To locate the cutoff, follow the merger of the MCP and ACP inventories into the visible row collection. Compare the input count, the constructed record count, and the displayed page count in one hardware trace. Record the normal call path separately from diagnostic comparisons that call the same ACP APIs on their own.

Use the [RPX inspection helper](inspect_rpx.py) against a local dump:

```sh
python3 tools/wiiu_diagnostics/inspect_rpx.py set.rpx inflate set-inflated.elf
powerpc-eabi-readelf -Wr set-inflated.elf
python3 tools/wiiu_diagnostics/inspect_rpx.py set.rpx code 0x021a2c80 0x180 list-wrapper.bin
powerpc-eabi-objdump -D -b binary -m powerpc:common -EB \
  --adjust-vma=0x021a2c80 list-wrapper.bin
```

For inspection, decompress RPX sections marked with ELF section flag `0x08000000`. Compressed sections have a four-byte big-endian uncompressed size followed by zlib data. Rebuild the section offsets and sizes for `powerpc-eabi-readelf -Wr`. To disassemble a narrow range independently of RPX container support in binutils, extract the executable bytes for that range and use `powerpc-eabi-objdump -D -b binary -m powerpc:common -EB --adjust-vma=<range-start>`. Label inferred functions by their observed role until a call site or relocation confirms it.

## Filesystem layout

| Data | Current or historical path |
| --- | --- |
| A running WUP title's account save | `/vol/save/<persistent-id>` |
| A running WUP title's shared save | `/vol/save/common` |
| Native Configs save on NAND | `/vol/storage_mlc01/usr/save/00050000/3df3c800` |
| Prior Configs save used by the first hardware test | `/vol/storage_mlc01/usr/save/00050000/3df3c704` |
| Native save for title `000500003DF3C703` on NAND | `/vol/storage_mlc01/usr/save/00050000/3df3c703` |
| Native shared payload | `user/common/` under the native save root |
| Save metadata | `meta/meta.xml`, `meta/iconTex.tga`, `meta/saveinfo.xml` under the same root |
| Legacy internal 3DS2U configuration | `/vol/storage_mlc01/usr/3DS2U configs` |
| Current legacy internal shader library | `/vol/storage_mlc01/usr/3DS2U shaders` |
| SD staging and overrides | `/vol/external01/3DS2U` |

For shared saves the observed `saveinfo.xml` common record uses persistent ID `00000000`. The visible hardware probe used a 4 MiB common quota and appeared as 4,608 KB in the System Memory screen. The title ID belongs to its Wii U save. It is independent of the ID of the 3DS game or 3DS HOME currently running.

The SD card is the staging path. Nintendo's Data Management exposes native volumes. Keeping the shader library on SD should preserve the user's storage preference.

## Registration and quotas

- A loose Cemu save directory with metadata and a marker was sufficient for the emulated ACP list, metadata and directory calls. Cemu did not verify a native quota in that test. Native Wii U visibility required a separate hardware experiment.
- The first hardware probe made a native common quota, wrote its files, and then stopped. The console log later identified `FSAFlushQuota` returning `-196639` in the old test flow. That build never reached publication. The visible shader test entry was established by uploading the missing `meta.xml` into its verified disposable save root.
- The updated HOME build created Configs on hardware, published its metadata through the runtime, and logged a successful NAND flush. Its migrated `config.json` and `multiplayer-room.txt` matched their originals byte for byte. The later native comparison independently returned the expected name and one common directory. This verifies registration and readable data, even when the visible list leaves the card out.
- Create and verify the quota at the final save path. Flush managed storage and publish discoverable metadata last. Avoid replacing an unrelated title's save root. Check controlled ownership markers before adopting a partial or prior migration, repeat safely after interruption, and preserve originals until verification succeeds.
- The existing per-game quota code in `port/wiiu/quota_growth.cpp` operates in the running WUP's save context. It journals metadata changes, checks title and save metadata against mounted capacity and preserves existing data while requesting a native increase. It is not a demonstrated way to grow a cross-title orphan save.
- Data Management numbers may reflect reserved quotas and system overhead. A nominal 4 MiB quota is insufficient for the current NAND shader library. Its nine Builder blobs alone contained 67,432,140 bytes in the hardware inventory. The Shared Shaders card still represents the disposable test container, not that live library.
- Measure the existing library before planning a migration. Check actual quota capacity, validate blob hashes and manifests at the destination, preserve source until promotion and handle the configured NAND, USB or SD preference. A larger temporary quota is not proof of dynamic growth.
- The candidate NAND migration requires owned managed metadata, an actual quota and an active NAND preference. It budgets the source bytes plus metadata and staging overhead, verifies selections and destination blobs, flushes NAND and then publishes a migration marker. The loose source remains available for recovery. Host tests with emulated quota and flush results passed the undersized, USB preference, failed flush, successful retry and restart-selection cases. This candidate does not resize quotas and has not been deployed to hardware.
- The console's visible shader save was later confirmed to have the historical probe marker and no current ownership marker. The newer HOME candidate promotes that marker only after checking for installed title conflicts and confirming the real common quota. It leaves the live shader library in place when the destination is too small. The current recovery inventory would require 86,307,406 bytes (83 MiB rounded up) under the candidate's copy budget.
- The subsequent real Wii U launch of the ownership test logged six installed WUP games, confirmed adoption of `3df3c703`, loaded the existing NAND config and reported that the managed shader quota was too small. HOME submitted its first GPU frame and kept the original shader library active. This exercises the preservation path with the live data.
- When verifying an install, inspect the installed title's content and the managed save's metadata separately. On the test Wii U, the USB HOME content contained both asset directories `3df3c703` and `3df3c800`, but the latter save was absent from NAND. The legacy and prior managed copies of both console and network settings still matched byte-for-byte. Installed assets prove the new package reached USB. The new save path, verified settings and visible Data Management card must be checked after launch.
- The later Storage Recovery WUP was confirmed installed on USB by comparing the complete installed RPX SHA-256 to the local build. The new Configs metadata was still absent. An installer archive entry only establishes that the installer processed the package. A matching RPX establishes which binary is on disk. Neither records what happened when HOME booted.
- The version-zero Registration Diagnostics WUP is staged in `AI sent install` with the same HOME title ID. A subsequent FTP read still matched the Storage Recovery RPX (`15056a15…`); the staged diagnostic RPX is `b45f13b4…`. The new Configs metadata path still returned file not found. Keep attributing logs to the earlier binary until the installed RPX matches the diagnostic one.
- After installing and launching Registration Diagnostics on hardware, HOME logged build `2026-12-08 01:01 paired_home`, publication of `3df3c800` with a successful NAND flush, and use of the managed Configs path. FTP confirmed both native metadata files contained their distinct title IDs and expected display names. The new copy of `config.json` and `multiplayer-room.txt` matched the prior managed copy byte-for-byte. This establishes publication and migration. Both cards still need direct verification in real Data Management.
- The console operator subsequently confirmed both cards were visible together in System Memory on real hardware. This verifies the distinct-ID fix. The visible shader card still needs to be connected to the live library through a verified migration.
- The later Managed Storage Candidate full WUP retained HOME's existing `000500003D008F02` ID and version zero. Both managed metadata IDs and icon sizes were verified before packing. A binary update round trip for that HOME ID was rejected by Builder's legacy title-ID check before writing an update. Keep using the full package for this installed HOME identity. The existing update tests cover managed metadata on supported normalized game IDs.
- The candidate booted from its unpacked title folder in an isolated Cemu profile and drew its first frame. Both managed registrations deferred because Cemu did not report native quota flags. A separate normalized game update packed successfully with both managed metadata pairs, the expected update ID and base links for bulk content.
- A later FTP session confirmed both the durable Configs migration marker and its destination ownership marker. All 12 paths from the shader recovery manifest still had their recorded sizes at the loose NAND source, and the managed shader quota still contained only its disposable marker. The recovery copy has verified hashes. The later live hash pass could not start because FTP stopped responding, so the size check is evidence of source presence only.
- The WUT header exposes `FSAMakeQuota` for creation and no standalone quota-resize call. The existing per-title growth code uses `SAVECheckSaveDirRequiredUpdate` and `SAVEUpdateSaveDir` in the running title context. Test any proposed cross-title resize in an isolated quota with a known marker, checking the reported capacity and marker after flush and reopen before trying it on existing shader data.
- The old loose probe `/usr/3DS2U-shader-save-probe-3df3c703` had only its disposable marker and three metadata files. After verifying all four against a local recovery copy, it was moved to `/usr/.3ds2u-retired-shader-save-probe-3df3c703`. This path is outside `/usr/save` and separate from both the live shader library and the visible test quota. Keep the recovery manifest with the copied files.

## Reproducing the checks

1. Use an isolated emulator MLC or a backup-backed test console. Record source and destination title IDs, volume and version. Keep the user's settings and shader data out of diagnostic logging.
2. Check save tree, actual quota and metadata consistency. Compare the working and candidate records before touching files. Preserve metadata and content backups.
3. Capture independently `ACPGetSaveDataTitleIdList`, `ACPGetTitleSaveMetaXml`, and `ACPGetTitleSaveDirEx` from System Settings. Separate lists, natural detail calls and controlled comparison calls. Log the position as well as presence.
4. Capture the final GamePad page. A successful API lookup establishes readable metadata, not a visible card. Inspect the entire list after a clean Settings launch. Test both NAND and USB where applicable.
5. Verify that Configs and Shared Shaders appear together with all baseline visible saves. Verify any destructive action only on a disposable save. A position swap is a diagnostic control and must be disabled for production.
6. Reopen, reboot, and retest. Confirm the actual runtime paths and contents after each operation. Existing network and SD overrides must keep their precedence. An interrupted migration must not delete or silently replace the active source.

## Cemu startup investigation

Use the extracted title directory with `--game <title-directory>`. The loose RPX launch can take a synthetic title ID, and the immediate `--title-id` launch failed to resolve the extracted Settings title in the isolated profile. The directory launch identified it as `0005001010047100`, US v197.

The four font files from system data title `0005001B10042400` removed placeholder-font warnings. They did not resolve the startup assertion. File-access tracing then found these missing dependencies in order:

- `0005001B10056000/content/FFLResMiddleLG.dat`, the Mii resource explicitly opened before the first assertion. The test profile also received `FFLResHighLG.dat`.
- `0005001B10050000/content/00/<language>/DeviceEula.msbt`, requested for US English, French, Spanish and Portuguese even with the UI set to English.
- `0005001B10052000/content/00/US/country.bin` and `49.bin`, the country table and selected US record.

The files were copied from the test Wii U into the isolated MLC. After those additions, the previously observed SEAD assertions stopped. Cemu then crashed during the software keyboard startup path, after `SWKBD: OSDynLoad_Acquire()`, with the nearest Settings return addresses at `0x021b8ed4` and `0x021ba370`. At `0x021b891c` the debugger confirmed that the first indirect keyboard call uses a null target with version argument 3. The name-to-pointer sequence in the RPX and emulator export table identify that call as `SwkbdSetVersion__3RplFi`. Skipping this null call once in the isolated guest confirmed a second crash, with closest Settings return address `0x0218c6f0`. A version-only stub does not bring up the UI. The native `swkbd.rpl` from the test Wii U's SLC system title under `1000400a/code` worked when placed in the isolated profile's `data/Cemu/cafeLibs` folder with the matching `0005001B1004F000/content/00/swkbd/swkbd.pack` in its MLC. The standard launch then reached the real System Settings and Data Management screens. Keep the emulator artifacts private and use the real-hardware screen to verify display behavior.

## Evidence needed for a release fix

Keep 3DS2U save IDs in distinct title families. Avoid modifying the returned title array in production. A correct change must make both managed saves visible while preserving the baseline shown title IDs and every existing operation on those IDs. Before raising any apparent limit, verify the allocations, queue sizes, and all writers that consume it. The two six-member worker arrays cannot be enlarged by changing a loop bound alone.

If it turns out that native Data Management applies a special path for saves with installed software, a test title owner with a genuine matching WUP on the same device is a possible alternative. Confirm the distinction in an isolated test before installing extra titles on a user's console. Successful appearance of an installed owner's card is a separate result from proving that two standalone save containers both appear.

## Preparing screen and progressive presentation

This is a separate change from save registration. The metadata and directory workers already use small batches. On the test Wii U the ACP list returned at 00:01:37.087, and natural detail requests completed over the following five seconds. That is enough to investigate progressive display but does not establish when each model is ready to render or accept input.

On US v197, the save-screen wait-animation resource name `SaveBtnWait` has code references near `0x020e2f12`, `0x020e31f6`, and `0x020e335e`. They lead into animation registration and update calls. Treat them as starting points for tracing. Hiding the graphic alone would not prove that the title model gets populated early or that input is safe.

The worker disassembly gives more precise trace points for comparing completion against display on this revision:

| RPX address | Observation |
| --- | --- |
| `0x021ac0a8` | Directory lookup has returned. The worker checks the result and only marks a successful row for a positive returned directory count. Trace the result and count together. |
| `0x021ac7f4`, `0x021ac810` | Metadata lookup has returned on the save-only and installed-software paths respectively. Cover both call sites. |
| `0x021ac804`, `0x021ac820` | The metadata job's byte at offset `0x0c` is written as failure or success. These are worker results. Their blocks do not insert UI rows. |
| `0x021ac838` | The metadata batch advances its state after the loop. A successful individual job and the end of its batch are separate events. |

A useful trace must follow the consumer of these results and correlate it with the active volume and view. Using the ACP return as a native insertion hook would skip that consumer. A preview based on worker results needs its own read-only presentation and stale-result handling.

The direct callers at `0x021ab394` and `0x021ab354` invoke the metadata and directory workers from separate wrappers. Track the same row at `0x0219fa1c`, where the directory result is polled, and `0x0219fa44`, where a positive result can advance its classification to 5 and copy its title ID into the row. A negative result follows a separate branch which clears the ID. The metadata polling loop near `0x0219f960` separately accumulates a batch-wide condition before storing state 2 at `0x0219f9b8`. These are candidates for Cemu breakpoints to measure the gap between a completed row and the batch transition.

List static callers without disassembling the whole binary using `python3 tools/wiiu_diagnostics/inspect_rpx.py set.rpx calls 0x0219f9d0`. The command follows direct relative branch-and-link instructions in executable sections. Indirect calls and targets supplied by relocations need separate tracing.

A Cemu GamePad capture of Back → System Memory on US v197 showed both distinct-ID cards behind the fading Preparing panel in the same 250 ms sample. Both remained visible after the fade. During the fully opaque samples no card was visible. This establishes the baseline for a presentation change. The capture cannot establish whether individual row commits were separated by less than the sampling interval or how early the visible actions accept input.

With 20 synthetic saves added to the isolated Cemu profile, Python debugger breakpoints after selecting System Memory recorded 22 metadata results and 22 positive directory transitions. Each fired in groups of 6, 6, 6 and 4. The first six positive directory transitions finished before the next group's metadata worker ran. Breakpoint pauses distort timing, but the sequence confirms that some rows reach the positive directory transition while later groups are still pending. The state-2 write at `0x0219f9b8` fired for each group member, so it cannot serve as the end-of-inventory signal. The volume-picker transition should delimit the preview and reset its contents for each System Memory or USB selection. Only System Memory was exercised in this Cemu run.

A second Python trace matched all 22 titles by name. At the successful metadata result, read the job's row pointer from `[r29]` and take the row's low title word from offset `0x14`, clearing the variation byte for this fixture. The ACP metadata buffer is `[r23] + r25` and its English label starts at offset `0x58c`. At the positive directory transition the row is in `r29`; words `r6:r7` are directory values, not the title ID. Match on the native row identity within the selected volume so a metadata title ID variant can still map to its normalized row. The two save-wait animation calls at `0x020e3214` and `0x020e3270` did not execute during the tested System Memory transition. The visible Preparing dialog requires a separate rendering trace.

The English message archive has nine occurrences of “Preparing”. The Data Management scene's entry is `SceneMessage.sarc → SetScene/SetDialogDataManage.msbt → @T00_PG28`. Its `@T00_PG56` entry is a different Preparing message with a USB disconnect warning. A presentation change must preserve that warning. The candidate `DTextLoad` layout in `Common/Package/Set2.pack` contains `T_TextBox` and `L_LoadingIcon`, consistent with the observed dialog. The pack stores each layout inside a Yaz0-compressed SARC containing another SARC. `DTextLoadBtn` adds a button, and `DPictTextLoad` adds picture content. Confirm the active layout instance and its pane draw path before altering visibility. Those generic layouts can be shared by other dialogs.

In the isolated Cemu profile, disabling panes in all three candidate child layouts removed the text and spinner from the observed panel. The opaque white background still covered the list until the native transition finished. This experiment identifies a child presentation layer and leaves the parent modal and list publication unresolved. The original pack was restored byte-for-byte on disk. Do not ship the generic asset edit.

A separate `DialogBase`-only probe removed the white box. The 22-entry capture still showed a dimmed, empty list area before the cards appeared together. The layout contains `W_Shadow`, `P_Base`, and a separate `N_Contents` parent. The next presentation test should suppress only the background panes of the active volume-loading dialog so that the text can remain. Early row publication and read-only scroll or selection require their own hook. The on-disk archive was restored again after the test.

A host-side Python prototype over the isolated Cemu GamePad window displayed all 22 names from debugger events. It appended each row after matching its metadata and positive directory result, exposed a read-only scrollable list, then handed the display back to Cemu. The two worker contexts used different row objects, so the prototype joined on the normalized fixture title ID instead of pointer equality. It used the fixture count to end the test. A plugin must use the actual selected-volume lifecycle, including cancellation and completion, and render on the console.

The native update path also runs during Preparing. At the US v197 call site `0x021a5118`, the Python debugger observed the native list counter at `[r30]` advance through 6, 12 and 18. The transition call at `0x021a51fc` followed when that counter was still 18. The 22-entry fixture is rendered afterward, so neither this transition nor the interim counter is an all-rows-ready gate. Trace the consumer after the transition, and keep existing copy and delete readiness checks separate from the earlier card refresh.

An isolated Cemu probe temporarily reduced the range arguments at `0x021a4b80` and `0x021a4bac` from 12 and 18 to 1. The native cards still appeared as a group after the dimmed interval, and several entries had placeholder icons in the captured interval. Restore both instructions after this probe. The experiment rules out simply reducing those wait ranges as an implementation of progressive card publication. Early card binding needs to retain per-row icon readiness and refresh when remaining fields become available.

The System Memory selection calls the dialog routine at `0x020de28c` from `0x02148720` with dialog number 28. A Cemu-only test that skipped the call removed the overlay, but Cemu crashed before the handoff to the card view. This call must be preserved in a display-only implementation. Restarted the isolated profile and verified the original executable instruction and layout archive.

The first System Memory selection after the subsequent isolated Cemu restart also reached all 22 named directory results, with native refresh counts 6, 12 and 18. In that debugger run the first directory result was about 2.88 seconds after opening the dialog and the last was about 3.34 seconds after opening it. Use these as event ordering, not as undisturbed load-time measurements. Only the first debugger connection was active. A second client timed out while the first continued logging.

This Cemu build cannot validate the USB volume picker end to end. Its `nn_spm` storage-list implementation returns no USB devices, and the current ACP save-list and save-directory routines use the MLC path. Keep USB verification as its own hardware test until the emulator provides separately routed USB storage.

The volume-opening scene starts countdown slot 4 at `0x02148730`. The timer is initialized to 80 by `0x021e7f6c` and decremented once per update at `0x021f570c`. In Cemu, changing only that instantiated slot from 80 to 8 after the call advanced the first positive directory result and the native card-window-ready event by about 1.2 seconds. The dialog-open call, directory readiness and native refresh still ran. The timer constructor also serves unrelated dialogs, so scope any permanent change to this call site and leave the other callers alone. This removes a fixed delay before the list opens. It does not establish real Wii U storage latency or progressive browsing during the remaining reads.

The Cemu trace tool accepts `--opening-frames 8` to reproduce the timer-only test. The separate Aroma Fast Open candidate implements the same clamp from the frame swap hook, guarded by the US v197 title and instruction signatures, dialog type 7, message 28 and System Memory device 0. Installing the WPS is opt-in. The hardware hook has been compiled and still needs runtime verification. It does not change native row publication, dimming or input readiness. Keep this speed-up independent of the progressive UX so hardware measurements can isolate the fixed countdown from storage and sorting time.

For caching, the Cemu filesystem trace has successful `FSOpenFile` calls for all 22 save icons under the real save tree. The metadata calls and direct icon reads are separate paths. An initial cache of names and icon bytes can avoid rereading display assets on repeat visits, while live enumeration remains responsible for membership and operations. Store the exact backing title ID and selected volume identity with each display asset. The normalized row key alone can alias native title variants. Reconcile additions as they become ready and only remove stale entries after a successful full inventory scan. Keep copy, move, delete, free-space and size calculations on the live path.

The compiled Fast Open WPS was loaded in the isolated Cemu build with a narrowly allowed `gx2::GX2SwapScanBuffers` replacement. The hook logged 79 → 8 on System Memory openings and the passive debugger recovered all 22 named rows through Test Save 20. This validates the compiled countdown hook in the emulator. It does not exercise Aroma on hardware, persistent caching, or browsing a partial list.

On the subsequent real USB trace, the 21-ID list returned 1.805 seconds after the USB mount message. The first directory result arrived at +3.758 seconds and the last at +16.188 seconds, a 12.430-second spread. All 21 had metadata and directory results. These are observed completion times with diagnostics active. They show that per-entry work dominates this capture, but do not split metadata I/O, icon I/O, scheduling and UI work into exclusive timings. The trace did not record when the completed screen first became visible.

In Cemu, compare the same synthetic inventory before and after a candidate. Trace final model insertion against the metadata and directory completions. Draw only committed rows, preserve title-ID selection when new rows are added, and keep copy/delete disabled until the complete inventory and quota are available. Confirm that cancel and volume changes discard results from the old view. No loading-screen patch has been validated or installed on hardware.

The native post-transition refresh at `0x021a5360` reads the current row count through `r29`. The guarded trace observed it start with 18 rows and grow to 22 roughly 115 ms later in the Cemu fixture. Both managed entries were in the first batch. The displayed page can therefore receive additional rows after the transition. The next experiment should expose that native page while the early batches arrive, with the storage-action readiness checks still in place.

The US v197 state update at `0x021a51b4–0x021a51fc` requires both low bits of `[r31 + 0x03c1b228]` before advancing to the native card window. In the 22-save Cemu trace those bits were 0, 1 and 1 at the six-, twelve- and eighteen-row refreshes, then 3 at the transition. The card window received the remaining four rows afterward. The exact meanings of both bits remain unverified. A display experiment should leave the bits and native state transition intact until their other consumers have been identified.

The optional `--trace-widgets` trace observed both native refresh helpers at `0x021a48f4` and `0x021a4a04` immediately after the first six rows. The latter was also called through `0x021a4d48` after the card window reached 22 rows. The helper at `0x021a4388` is used both before the first row and after the first refresh. These call orders locate live display work before the transition. They do not establish which specific pane or input binding each helper controls.

Both inventory states call the same widget routines in the same order. The early loop calls `0x021a4b24` and `0x021a4e24` at `0x021a5118` and `0x021a5120`. The later loop calls them at `0x021a5360` and `0x021a5368`. The v0.3 plugin reports the native count and readiness during Preparing. A separate 100 ms GamePad capture shows the first page of six cards and the next-page arrow appear together as Preparing starts fading. These observations narrow the display investigation to the list's presentation or scene state. Recalling the same widget refresh routine alone would repeat work already done.

A one-shot Cemu experiment at `0x021a5124` redirected the update to the normal state-change call at `0x021a51f0` with six rows and readiness 1. It used a debugger register write and wrote neither the executable nor the readiness flags. The native card view opened and displayed both managed entries with their names and icons. The post-run screenshot also contained the Delete control, so this experiment alone does not establish protected browsing during loading. Before packaging an early handoff, identify and verify storage-action gating, confirm all 22 entries arrive, and test back and reentry.

The guarded Cemu-only `--early-handoff` option reproduces that single redirect on the disposable fixture. On repeat, the post-transition refresh advanced through 6, 12, 18 and 22 rows, confirming the later batches still reach the native window. This verifies the row count for this fixture. Input gating, scrolling during Preparing and interrupted scans still require separate tests.

The finished Cemu list enters a separate selection screen when its top-left Delete control is tapped. Tapping a synthetic save there marks it and exposes the separate top-right Delete control. The experiment stopped at selection and never confirmed the operation. A production progressive view must inhibit entry into selection mode and independently keep confirmation unavailable before the full scan completes. Hiding the top-left control alone would leave its controller shortcut unverified.

Tracing the parent scene dispatcher observed a transition via `0x0214968c` while exercising the top-left control. That path tests `0x02128954`, calls the same setup routine `0x0214812c` with mode 2 and passes message 49. The adjacent path tests `0x02107e34`, checks the available destination count, passes mode 1 and message 48. These are targeted candidates for separately tracing selection-mode entry and blocking it on an incomplete scan. Their controller bindings and the final confirmation path still need independent tests.

An isolated Cemu test intercepted the result immediately before its comparison at `0x02149644`. Returning zero for a positive result blocked a tap on the Delete selection control. Tapping the right arrow in the same run still paged from Test Save 01–04 to Test Save 05–10. This establishes a touch selection gate independent of paging. The experiment forced the gate for a completed fixture, so it did not validate the incomplete-scan lifetime, the copy/move branch, or the confirmation path.

The early-handoff harness now monitors the expected count from the native update's subtraction at `0x021a5030` and keeps both selection entry probes armed until the count matches that target and readiness is 3. In repeated 22-save runs it stayed armed at counts 6, 12 and 18 and released at 22. Taps sent during the short partial window did not reach the positive selection branch, so the test established the release conditions but did not capture a blocked partial-scan tap. This harness stays Cemu-only until the validity of the expected count and action gating are verified on other storage and error paths.

Two expanded Cemu runs used 98 entries. Readiness reached 3 at 24 rows, while the expected count remained 98 for the entire scan. The guard released only when all 98 reached the native refresh. The observations establish that readiness 3 is insufficient by itself. Taps attempted during these runs did not trigger either guarded selection branch. The 76 added fixtures were moved out of the emulator save tree after the tests.

The December 8 hardware USB capture returned 21 title IDs 1.805 seconds after mount. The first and last save-directory responses arrived 3.758 and 16.188 seconds after mount. The 12.430-second interval measures the spread between completed directory requests. It includes other concurrent work and cannot be assigned specifically to icon reads. Measure time to first visible row, first accepted scroll, and final row count separately. Verify that copy, move and delete retain their original readiness checks throughout.

The standalone `Data_Management_Fast_Open.wps` was uploaded to `aroma-debug/plugins` and read back byte-for-byte. This build only clamps the System Memory countdown. A reboot into that profile and a fresh System Memory visit with the recorder running are required to verify that the hardware hook fires. Compare the native list and its final row count against the same volume without the plugin.

The v0.3 hardware launch identified System Settings v197 and declined to activate the hook because its live code signature check failed. A full read of the console's `set.rpx` matched the Cemu fixture byte-for-byte (SHA-256 `552e971553ccb0f043546e97ae4b5855be794ce432842a24c54e1e0c470d2a5d`). All six guarded instruction values match the offline executable. That rules out different RPX contents. The remaining check is how the console maps or exposes the code at the hook. The v0.4 plugin was uploaded and verified in aroma-debug only. It logs the addresses and safely read values for the failing checks. Neither profile contained the old trace plugin in the subsequent directory listing.

The v0.5 hardware run logged zero from all six guarded code reads both at startup and at the first frame, roughly 1.8 seconds later, and left the timer untouched. The current read helper returns zero for an address rejected by `OSIsAddressValid`, so these logs do not establish that the mapped instruction values were zero. Cemu's implementation tests its emulator address map and need not have the same behavior as retail Cafe OS. Diagnose address validation or module mapping before changing the expected signatures or applying runtime writes.

The v0.6 diagnostic logs `OSIsAddressValid` and `OSEffectiveToPhysical` separately when a signature fails. It was uploaded and read back from aroma-debug. No v0.6 startup event had been recorded at the time of this check.

In a later v0.6 hardware run both checks returned zero at every guarded address, at startup and on the first frame. The timer remained untouched. The v0.7 build also logs the caller address of the frame hook and a known plugin function address to provide controls for those checks. FTP confirmed v0.7 was the sole Data Management plugin in aroma-debug and the SD's default profile was aroma-debug. The most recent USB scan log did not report v0.7 startup.

A subsequent v0.7 hardware run reported a readable frame-hook caller at `0x0e28bfc4` while all six fixed Cemu addresses were unreadable. The matching candidate RPX return site is `0x0228bfc4`. v0.8 derives a tentative offset from that anchor, verifies its instruction sequence and all six independent signatures, and resolves the three data pointers from verified relocated load instructions. The timer can change only if those checks pass. The uploaded plugin is still limited to the System Memory timer, and the USB retail scan remains unchanged.
