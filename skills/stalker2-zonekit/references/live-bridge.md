# Live editor bridge (opt-in)

## Contents
- Why and when to use it
- Security and safety model
- Starting and stopping the bridge
- Built-in structured actions
- Optional zero-dependency MCP server (editor_bridge_mcp.mjs)
- Running local Python scripts (--bridge)
- Limits and traps

## Why and when to use it
Cold-launching headless editor Python with `scripts/sdk_run.py <script.py>` parses gamedata files and takes minutes per run. When the Zone Kit GUI editor (`Stalker2ModEditor`) is already open for asset inspection or iteration, `scripts/editor_bridge.py` provides an opt-in localhost HTTP listener (`127.0.0.1:18777`) that dispatches Python tasks on the editor's Slate main thread without restarting the editor.

It does NOT start automatically with the pack, runs nothing while the editor is closed, and leaves `scripts/sdk_run.py` headless by default unless you pass `--bridge`, `--bridge-action`, or `--bridge-status`.

## Security and safety model
- **Manual per-sitting start (no auto-start):** Nothing binds a port unless the user explicitly calls `editor_bridge.start_bridge()` inside the Zone Kit Output Log for that sitting; call `editor_bridge.stop_bridge()` when finished so no listener stays open while idle.
- **Loopback only:** Refuses non-loopback hosts (`127.0.0.1` / `localhost` only; port overridable with `S2_BRIDGE_PORT`).
- **Fail-closed per-boot bearer token:** Writes a random 48-hex bearer token (`%LOCALAPPDATA%/Stalker2/Saved/s2_editor_bridge.token`, overridable via `S2_BRIDGE_TOKEN_FILE`), strips inherited NTFS ACEs via `icacls /inheritance:r /grant:r <DOMAIN>\<USER>:F` (`NT AUTHORITY\SYSTEM` and `BUILTIN\Administrators` keep access alongside the current user, while other local users do not), validates `X-S2-Bridge-Token` in constant time, rejects POST requests with HTTP `403` if no non-empty token is active (including after a module reload), and deletes the file on `stop_bridge()`.
- **Commandlet / cook auto-skip:** `is_commandlet_or_unattended()` returns True whenever `-run=`, `-unattended`, or `-nullrhi` is present, so background cooks or headless `sdk_run.py` runs never bind a port.
- **Single-mod write lock:** All built-in write actions (`set_mi_params`, `set_mpc_params`, `set_bp_cdo`, `duplicate_asset`, `fill_datatable_csv`, `create_blueprint_actor`, `add_bp_variable`) reject writes when the bridge is started without `mod='<ModName>'` (or `S2_BRIDGE_MOD`). When set, writes are restricted strictly to `/<ModName>/...` packages (case-insensitive root match; `/Game/`, `/Engine/`, and other mods are refused).
- **Single-slot main-thread queue & built-in action budgets:** Validates JSON and `timeout` (`HTTP 400`) before queueing, rejects overlapping requests with HTTP `429`, and returns HTTP `504` on timeout. A timeout skips unstarted queued tasks, while an already-started task keeps running on the editor main thread until finished. Load/save limits (`max_loads` default 25 / cap 50, `max_saves` default 5 / cap 10) are counted explicitly inside built-in asset actions; `run_script` is not limited by these counters.
- **Arbitrary code execution disabled by default (local `script_root` only):** `run_script` is locked out until explicitly started with BOTH `allow_run_script=True` and `script_root=r"<local folder>"` (no environment-variable toggle). It rejects UNC/network paths (`\\...`, `//...`, remote drives) and any script outside `script_root`. When enabled, any local process holding the token can execute `.py` scripts under `script_root` inside the editor process, with the script directory prepended to `sys.path`. Leave it off when structured read/edit actions suffice.

## Starting and stopping the bridge
Inside the open Zone Kit editor's **Output Log** (switch the prompt from `Cmd` to `Python`), add the skill `scripts/` folder once and start the bridge for the current sitting. Pass `mod='<YourMod>'` (or set `S2_BRIDGE_MOD`) only if you want built-in write actions enabled for that single mod:

```python
import sys
sys.path.append(r"<path to stalker2-zonekit/scripts>")
import editor_bridge
editor_bridge.start_bridge()                  # read-only + scan_mod
editor_bridge.start_bridge(mod="MyMod")       # allow built-in write actions under /MyMod/
```

To allow `--bridge <script.py>` script execution limited to one local folder for this sitting:

```python
editor_bridge.start_bridge(mod="MyMod", allow_run_script=True, script_root=r"<local folder>")
```

When done for the session, stop the listener and delete the bearer token file:

```python
editor_bridge.stop_bridge()
```

Do not put `start_bridge()` in startup scripts (`init_unreal.py`): keeping the listener off except while actively dispatching tasks avoids leaving a local port open across idle sessions.

## Built-in structured actions
Check whether the bridge is online from any terminal:

```sh
python scripts/sdk_run.py --bridge-status
```

Run built-in structured actions via `--bridge-action <name> [--payload <json|@file.json>]`:

| Action | Payload keys | What it does |
|---|---|---|
| `get_selected` | none | Returns package path, object name and class of selected Content Browser assets |
| `scan_mod` | `mod` | Runs `scan_paths_synchronous(['/<mod>/'], True)` on a mod's Asset Registry path |
| `list_assets` | `path` (default `/Game/`), `recursive`, `limit` (cap 500) | Lists asset package paths under a content path |
| `audit_cross_mod_refs` | optional `assets` list (defaults to selection) | Checks hard package dependencies for foreign `/<OtherMod>/` references |
| `inspect_material_instance` | `asset` | Reads Parent plus overridden scalar, vector and texture parameters |
| `set_mi_params` | `asset`, `scalars`, `vectors`, `save` (bool) | Updates scalar/vector overrides inside the active `mod=` package root (`/Mod/...` only) and reads back values |
| `inspect_mpc` / `set_mpc_params` | `asset`, `scalars`, `vectors`, `save` | Reads or updates Material Parameter Collection defaults (writes locked to `mod=`) |
| `inspect_bp_cdo` / `set_bp_cdo` | `asset`, `properties`, `save` | Reads or updates Blueprint Class Default Object properties (writes locked to `mod=`) |
| `get_dirty_packages` | none | Lists unsaved content packages in the open editor |
| `find_referencers` | `asset`, `limit` | Lists hard and soft Asset Registry referencers of a package |
| `open_asset_editor` / `sync_content_browser` | `asset` or `assets` | Opens an asset editor tab or syncs the Content Browser to the target asset(s) |
| `duplicate_asset` | `source`, `dest`, `save` (default `false`) | Duplicates an asset into `/<mod>/...` (refuses existing destination; writes locked to `mod=`) |
| `fill_datatable_csv` | `asset`, `csv`, `save` (default `false`) | Replaces all rows of a mod DataTable from a CSV string (writes locked to `mod=`) |
| `create_blueprint_actor` | `package_path`, `asset_name`, `parent_class`, `compile`, `save` (default `false`) | Creates a new Blueprint asset inside `/<mod>/...` (refuses existing asset) |
| `add_bp_variable` | `asset`, `name`, `type`, `container` (`none`/`array`/`set`), `default`, `compile`, `save` (default `false`) | Adds a typed Blueprint member variable (`float`/`double` map to UE 5.5 `real` double), checks compiled CDO for existing property name, and optionally sets CDO default (requires `compile=true`) |

PowerShell quoting mangles nested JSON quotes: save payloads to a temporary JSON file and pass `--payload @payload.json`.

## Optional zero-dependency MCP server (editor_bridge_mcp.mjs)
AI clients that support MCP (Antigravity, Claude Code, Codex, Cursor) can connect directly to the opt-in bridge without invoking `sdk_run.py` per call using `scripts/editor_bridge_mcp.mjs` (pure Node.js stdlib, no `npm install`):

```json
{
  "mcpServers": {
    "s2-zonekit-bridge": {
      "command": "node",
      "args": ["<path to stalker2-zonekit/scripts/editor_bridge_mcp.mjs>"]
    }
  }
}
```

It exposes one tool (`s2_zonekit_bridge`), connects only to `127.0.0.1:<S2_BRIDGE_PORT|18777>`, reads `%LOCALAPPDATA%/Stalker2/Saved/s2_editor_bridge.token` (or `S2_BRIDGE_TOKEN_FILE`), caps responses at 120 lines / 8 KB, and never exposes `run_script`. Smoke test offline with `node scripts/editor_bridge_mcp.mjs --self-test`.

## Running local Python scripts (--bridge)
When started with `allow_run_script=True` and `script_root=r"<local folder>"`, any bearer-token holder can run `.py` scripts inside that folder in the editor process:

```sh
python scripts/sdk_run.py --bridge my_task.py [arg1 arg2 ...]
```

This forwards `S2_*` environment variables, prepends the script's directory to `sys.path` during execution (so modules beside the script can shadow imports while running), captures `stdout`/`stderr`, and runs via `runpy.run_path(..., run_name="__main__")` with no load/save budget limit. Scripts outside `script_root` and UNC/network paths are rejected.

## Limits and traps
- Exposes only what Unreal Editor Python exposes: Blueprint graphs and Niagara internals still cannot be authored through Python.
- Never run `scripts/sdk_cook_mod.py` while the GUI editor is open, whether the bridge is running or not: the editor locks cook caches. Close the editor first.
- All built-in write actions reject writes when started without `mod='<ModName>'` / `S2_BRIDGE_MOD`, validate a strict package path regex before loading, verify the loaded object's outermost package before editing or saving, and default to `save=False` (opt-in).
- `set_mpc_params` validates all keys and numeric values up front and fails without modifying the asset if any parameter is unknown or invalid. `set_bp_cdo` checks all property names up front and restores previously updated keys best-effort if a later write fails (UE's `ScopedEditorTransaction` does not roll back on Python exceptions).
- `add_bp_variable` checks `cdo.get_editor_property(name)` before adding, which catches existing compiled properties; uncompiled variables added earlier in the same session with `compile=False` are not on the CDO yet.
- `duplicate_asset` succeeded on `/Game/` sources (Texture, Blueprint, DataAsset, MPC) during live testing on UE `5.5.4` Zone Kit (`Stalker2ModEditor-Win64-Shipping.exe`), though the `stalker2-blueprints` skill notes some setups/assets may still require headless duplication.
- Load/save limits (`max_loads`, `max_saves`) are counted inside built-in asset actions (including `load_class`/`load_object` calls); `run_script` is not limited by them.
- Leaving `allow_run_script=True` enabled grants full local editor-process Python execution (scoped to `script_root`) to any bearer-token holder; keep it disabled when structured actions suffice.
- Verification status: core bridge actions (`--bridge-status`, `get_selected`, `scan_mod`, `list_assets`, `inspect_material_instance`, `audit_cross_mod_refs`, `set_mi_params`, `run_script`, HTTP `400`/`403`/`404`/`413`/`429`/`504`, `stop_bridge()`) were verified live on Zone Kit `2.1.5` (`Stalker2ModEditor-Win64-Shipping.exe`, UE `5.5.4-0+UE5`). Of the 12 added actions, 11 (`get_dirty_packages`, `inspect_mpc`, `set_mpc_params`, `inspect_bp_cdo`, `set_bp_cdo`, `find_referencers`, `open_asset_editor`, `sync_content_browser`, `duplicate_asset`, `create_blueprint_actor`, `add_bp_variable`) plus `editor_bridge_mcp.mjs` stdio JSON-RPC were verified live against `Stalker2ModEditor-Win64-Shipping.exe` (UE `5.5.4`), including default `save=False`, overwrite/invalid-path/string-`assets` refusals, `add_bp_variable` (`float`/`vector`/`array`/`object` + case-insensitive CDO collision block), `set_mpc_params` unknown-key refusal, and `set_bp_cdo` type-mismatch restore. `fill_datatable_csv` is untested in the live kit (mock-checked only).
