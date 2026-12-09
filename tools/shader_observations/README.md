# Portable shader observations and coverage baselines

This tracked catalog preserves the portable shader inputs previously shipped in
the Windows Builder. Source archives must contain them too; the ignored local
`games/` folder is optional and can contain private dumps.

The initial inventory contains 449 data files. Fragment `.bin` files hold render
state descriptions only. `.vsf` files identify vertex programs by fingerprints;
`.vsr` files describe where to reconstruct programs from the user's own dump.
They contain no captured vertex program words, game assets, keys, saves, network
addresses or raw console logs. The observed-GLSL JSON catalog is subject to its
existing generator-fingerprint check.

`confirmed.bin`, `models_fs.bin`, `variants.bin`, `neighborhood_fs.bin` and
`preserved_*` records include predictions or prior build coverage. They must not
be represented as gameplay observations. In particular, Planet Robobot's
`preserved_fs.bin` retains the union used to audit its older pack and the
November 25 update; it does not claim every state was exercised by Kirby.

## Geometry draw observations

Static discovery finds vertex and geometry programs. Captured draw state can
supply the stage pairing, register mappings, and other state needed to compile
a combined program. Export matching draws from a hardware miss capture with
`python3 builder/shaderlogs.py --export-geometry <dvlb.bin> <capture.bin> <output.vsf>`.
Keep the dump-generated `dvlb.gsl` beside `dvlb.bin`. The export keeps unique
observations with both program fingerprints and reports how many draws it
could not match. Review generated code and GX2 compiler results before adding
an observation to the title catalog and updating the manifest.

Dark Moon's Front Yard rain is one such observation. Builder reconstructs its
geometry draw from the user's dump before compiling a shader pack. When either
program fingerprint is absent, Builder skips the observation and the runtime
can still draw through its CPU geometry path. The Kid Icarus USA catalog
also includes four translated draws reconstructed from a hardware capture. Three other captured draws
still require fallback. One reads temporary registers before the current
invocation writes them. Two end a branch with an emit. Testing relaxed
branch parsing exposed a later unwritten temporary or a triangle whose
other slots were not written in the current invocation. The available draw
records do not establish that each invocation can execute independently.
Builder uses these compatible catalog observations by default, with the
existing exclusions for modified and deliberately cold builds.

When Builder receives a Wii U geometry profile, `geometry-coverage-report.json`
ranks draw keys by measured CPU time, vertices, and draw count. It distinguishes
profiled keys with no captured draw, translator rejections, programs removed
during pack validation, and variants present in the final GX2 index. Use the
same hardware route and sampling window when comparing cost across builds.
With runtime timing enabled, `[geometry-gpu]` records the draw keys actually
submitted to GX2. The report keeps those recorded submissions alongside the
current pack status so a compiled lookup can be distinguished from a draw
that was exercised on the Wii U.

Builder also attempts up to 64 previously unseen one-bit changes
to the boolean uniforms read by successfully translated draws, in hardware
cost order. It preserves the captured input layout and loop uniforms and
reports successful predictions separately from captured draws. If compilation
fails with predictions, Builder retries with captured variants. Set
`THREEDII_GEOMETRY_NEIGHBORS=0` to disable predictions for comparisons. Use fresh Wii U
traces to determine whether any predicted keys are exercised and save time.

## Checks

`observation_catalog.validate(root)` verifies every inventoried file's size and
SHA-256 before shader preparation and before/after Windows engine packaging.
Missing or changed data fails the operation. An intentional catalog update must
review the changed states and update `manifest.json`; do not regenerate the
inventory merely to hide a missing file.

The build stages title-specific records without overwriting private learned
files. Prior predictions are staged under `preserved_` names so they are compiled
but not used as new observations to generate further predictions. Shared
fragment observations are also available to source builds with no local game
directories. Modified-code and deliberately cold builds retain their explicit
learned-data exclusion.

After generation, `shader_coverage.check` checks every supplied fragment state
against the generated index, allowing exact or canonical-equivalent lookups.
It rejects missing mappings, duplicate keys and out-of-range program indices
before CafeGLSL compilation and writes `shader-coverage-report.json`.

Run `python tools/test_observation_catalog.py` and
`python tools/test_shader_coverage.py`. These include an incomplete source-tree
regression and deliberately removed input/mapping tests.

These checks preserve supplied coverage. They cannot prove that an unobserved
runtime state was predicted, or establish visual correctness or performance
throughout a game. Those still require fresh-cache hardware testing.
