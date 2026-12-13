# Optional Pre-Paste Guard and Paste Dock

Two opt-in helpers live alongside `scripts/paste_pages.ps1` for workflows that want automated pre-paste checks or a
multi-blueprint floating dock. Neither changes the core `bp_graph.py` / `paste_pages.ps1` workflow.

## 1. Pre-paste validator (`scripts/bp_t3d_guard.py`)
Pure Python 3 stdlib, read-only on T3D files and manifests:

```powershell
python scripts/bp_t3d_guard.py --file <paste.txt>
python scripts/bp_t3d_guard.py --manifest <paste_manifest.json> [--strict] [--write-digests]
```

Checks enforced:
- Bidirectional `LinkedTo` symmetry, duplicate `Begin Object Name=` collisions, Windows `\r\r\n` endings, and duplicate
  `K2Node_FunctionEntry` nodes inside `FUNCTION_BODY` pastes.
- Human-copy hygiene in manifests: flags internal UE T3D `_\d+` suffixes (such as `Branch_167`) in user instructions.
- Layout and UE 5.5 trap lint: high exec-output fan-out, long wire spans (`> 1400 px`), backward exec edges, node
  overlaps, oversized boxes/graphs, inline `Array_Add.NewItem` string literals, `IsInViewport`, and `StartsWith`.
- Optional SVG cut-map for partial shared-graph cuts (reads UTF-8 or UTF-16LE BOM `.t3d` exports):
  `python scripts/bp_t3d_guard.py --svg-map <exported.t3d> --cut-y <Y> --out <cut_map.html>`.

## 2. Always-on-top Paste Dock (`scripts/bp_paste_dock.ps1`)
Compiled C# WinForms window launched with `-Sta` so Windows clipboard operations work reliably:

```powershell
Start-Process powershell.exe -WindowStyle Hidden -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-Sta','-File','scripts\bp_paste_dock.ps1','-Manifest','<paste_manifest.json>'
```

Features:
- One row per target Blueprint with `pasted.json` digest diffing (`-All` shows unchanged entries), Clear Mode badge
  (`CTRL_A` / `FUNCTION_BODY` / `MARQUEE`), and retried STA clipboard copy (`Clipboard.SetDataObject`).
- Optional `Open BP` button that pings localhost `127.0.0.1:18777` (or `S2_BRIDGE_PORT`) and reads
  `S2_BRIDGE_TOKEN_FILE` or `%LOCALAPPDATA%\Stalker2\Saved\s2_editor_bridge.token` when `editor_bridge.py` is running.
- Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -Sta -File scripts\bp_paste_dock.ps1 -Manifest <paste_manifest.json> -SelfTest`
  to verify window creation, `TopMost`, and clipboard round-trip.
