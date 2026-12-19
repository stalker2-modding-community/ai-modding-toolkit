# Changelog

## Unreleased
- stalker2-zonekit: expanded opt-in `scripts/editor_bridge.py` with 12 generic single-mod-locked UE 5.5 actions (MPC,
  Blueprint CDO/create/add_bp_variable with case-insensitive duplicate guard, DataTable CSV, duplicate_asset, dirty
  packages, referencers, open/sync GUI) and added zero-dependency stdio MCP client `scripts/editor_bridge_mcp.mjs`
  (loopback-only, `run_script` blocked); documented in `references/live-bridge.md` and `SECURITY.md`.
- stalker2-blueprints: added UE 5.5.4 T3D, widget, and headless prep notes to `references/kit-proven.md`,
  `references/runtime-input.md`, and `references/paste.md` (`IsInViewport()` on canvas children, zero-shift
  `RenderTransform.Translation` placement, `widget_tree`/`root_widget` lookup, 3-arg `add_member_variable`, Windows
  `newline=""` when writing strings with embedded `\r\n`, defensive `-Sta` for MTA hosts/`pwsh`, Blueprint Function
  paste rules, `CustomEvent` `NodeGuid` preservation, and creating interface events via Implement Event instead of
  pasting `K2Node_Event`).
- stalker2-cfg, stalker2-zonekit, stalker2-testing: `cfg_verify.mjs` flags top-level `{bpatch}` roots placed inside
  `ModGameData/` (fails Zone Kit cook / `GSCCookMod` with `EnsureNoEntryChildNotExist`); added UE 5.5.4 headless
  `AssetImportTask` PNG import, `MaterialEditingLibrary` pin names, Custom HLSL shared samplers and
  `CurveLinearColorAtlas` row-center V formula, and Borderless HDR10 capture / settle notes in `references/commands.md`.
- stalker2-zonekit, stalker2-cfg: link to PulledP0rk's Zone-Kit Wiki as outside reading, with how to read it and its
  limits; credited in CREDITS.md. Nothing from it is copied into the pack.
- stalker2-voiceover: references/generation.md covers generating voice takes on a local GPU with Higgs Audio v3 (setup,
  reference clips, tagging rules, translations, a spec for a local review site); added `scripts/higgs_lines.py` and
  `scripts/analyze_take.py`.
- stalker2-blueprints: references/kit-proven.md, Blueprint and kit facts proven in game while building a mod settings
  menu (paste defaults that vanish, action nodes that look pure, the save-game hook, input, menus and widgets, headless
  kit edits, checking a paste).
- stalker2-cfg, stalker2-crashes, stalker2-gamedata, stalker2-paks: field reports from modders, each marked "not tested
  by this pack": relative refurls from a mod's `GameLite/GameData/` failing in the Zone Kit's play-in-editor while the
  packaged mod works, many "missing child" errors from one unresolved reference (and the empty-SID item generator case),
  another mod's ModGameData not patchable through a folder (a same-path pak as an untested option), named list entries
  (ignored by `DialogActions`), file naming for patch order, a Zone Kit ValueMin / ValueMax error with two negative
  values, the null access violation shared by the missing-SID spawn crash and the refkey-to-bpatch crash, and Zone Kit
  mods installed outside `~mods` losing their ModGameData. The "Failed to append ParserNode" log warnings are noted as
  mostly noise (seen in this pack's logs), with the case where they are not.
- installer: added `--exclude <names or numbers>` for `--install`, added the `zonekit` preset, and kept groups, presets and
  token estimates working when `install.py` runs directly from a source checkout without a prebuilt `catalog.json`.
- stalker2-zonekit: `scripts/niagara_constants.py` reads a Niagara system's module constants straight from the uncooked
  `.uasset`, with the kit closed, adding legacy pre-1012 tag support (verified on UE5 `1008` and `1013`; `1009..1011` share the
  same legacy tag layout in code and are untested on real assets). references/niagara.md separates that route from the
  clipboard route (links, dynamic inputs, expression text).
- shared/s2paths.py: `_detect_kit()` walks parent directories of the script path and working directory for
  `Stalker2/Stalker2.uproject` before reading Epic launcher manifests.
- stalker2-zonekit: `scripts/sdk_code_patch.py --list` prints stored `ScalarParameter` names, defaults and counts;
  `scripts/mat_uasset_tree.py` adds `MaterialAttributesInput` walking; `scripts/sdk_cook_mod.py --pack-cfg` opts in to
  packing `.cfg`/`.cfg_patch*` files into a companion `_Cfg[_N_P].pak` via repak (or cleaning up a stale one).
- stalker2-zonekit: added pure-stdlib `scripts/uasset_scan.py` (binary `.uasset` header/class/foreign-root & `.cfg*` folder scan),
  `scripts/uasset_summary.py` (staged `uasset-dump` digest for Material Instances, Curves and Materials) and `scripts/sdk_validate_mod.py`
  (pre-cook `.uplugin`, `Content/` hygiene and cross-mod reference validator).
- stalker2-curves: `scripts/decode_curves.py` adds `--check` (flags cubic keys with non-zero tangents) and `--diff <vanilla> <mod>`.
- stalker2-mod-setup: added `scripts/mod_guardrail.py` and `init_mod_repo.py --with-hook` for opt-in pre-commit checks
  (blocks secrets, nested `Content/Content/`, and dev dirs in `Content/`; warns on user paths in logs/notes and unknown `Content/` files).
- stalker2-zonekit: added opt-in localhost HTTP editor bridge (`scripts/editor_bridge.py`, `sdk_run.py --bridge*`,
  `references/live-bridge.md`) with fail-closed bearer token auth, single-mod write lock, local `script_root` scope, and
  `tools/build_pack.py` `http.server`/`socketserver` scan coverage.

## 1.0.0 (2026-11-15)
First public release, under the MIT license. 20 skills for STALKER 2 modding, an interactive installer, and an install
routine any AI agent can follow. Merges the Stalker 2 modding harness by Noah Semus, including the documents and tools sdwvit
wrote for it. Stamped for game 2.1 (Steam build 26123434) with Zone Kit 2.1.0.
