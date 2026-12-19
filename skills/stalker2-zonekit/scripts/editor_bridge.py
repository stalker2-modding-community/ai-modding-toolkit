"""Opt-in localhost HTTP listener for the open STALKER 2 Zone Kit editor (127.0.0.1 only).

Starts only when manually launched by the user inside an active Stalker2ModEditor Output Log
session and should be stopped with stop_bridge() when finished. Auto-skips inside
commandlet/unattended runs (-run=Cook, -run=pythonscript, -unattended, -nullrhi). Disabled
when the editor is closed.

Security controls & limits:
  - Binds loopback 127.0.0.1:18777 only (overridable with S2_BRIDGE_PORT).
  - Fail-closed per-boot random bearer token (header X-S2-Bridge-Token); icacls strips
    inherited NTFS ACEs and grants full control to the current user (SYSTEM and
    Administrators keep access; other local users do not). HTTP POST rejects with 403 if the
    token is empty or stale (e.g. after a module reload).
  - Single-mod write lock: all write actions (set_mi_params, set_mpc_params, set_bp_cdo,
    duplicate_asset, fill_datatable_csv, create_blueprint_actor, add_bp_variable) refuse writes
    unless start_bridge(mod="<Mod>") or S2_BRIDGE_MOD names the allowed mod root (other mods
    and /Game/ are refused).
  - Pre-queue payload & finite-timeout validation (HTTP 400 before queueing) and non-queueing
    single-slot Slate dispatch (HTTP 429 when busy, HTTP 504 on timeout; already-started tasks
    keep running on the main thread until finished).
  - Per-task load/save limits (max_loads <= 50, max_saves <= 10) counted inside the built-in
    asset actions. run_script is NOT limited by these load/save budgets.
  - Arbitrary script execution (run_script) stays disabled unless started explicitly with both
    allow_run_script=True and script_root="<local dir>" (no env-var toggle; UNC/network paths
    and scripts outside script_root are refused). Script dir is prepended to sys.path.

Example inside the Zone Kit Output Log (Python):
    import sys; sys.path.append(r"<skill scripts folder>")
    import editor_bridge
    editor_bridge.start_bridge()                  # read-only + scan_mod
    editor_bridge.start_bridge(mod="MyMod")       # allow built-in write actions under /MyMod/
"""
import contextlib
import ctypes
import io
import json
import math
import os
import queue
import re
import runpy
import secrets
import subprocess
import sys
import threading
import traceback

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import unreal
except ImportError:
    unreal = None

DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 18777
MAX_LOAD_CAP = 50
MAX_SAVE_CAP = 10
MOD_NAME_RX = re.compile(r'^[A-Za-z0-9_]+$')
BUILTIN_ROOTS = {'Game', 'Engine', 'Script', 'Temp', 'Memory', 'Transient', 'Niagara', 'ControlRig', 'RigVM'}

_task_queue = queue.Queue(maxsize=1)
_state_lock = threading.Lock()
_task_in_flight = False
_bridge_token = ''
_token_file_in_use = ''
_httpd = None
_server_thread = None
_slate_handle = None
_allow_run_script = False
_allowed_mod = ''
_allowed_script_root = ''
_active_budget = None


def _is_network_path(path):
    raw = str(path or '').strip()
    if not raw:
        return False
    if raw.startswith('\\\\') or raw.startswith('//'):
        return True
    resolved = os.path.realpath(raw)
    if resolved.startswith('\\\\') or resolved.startswith('//'):
        return True
    if os.name == 'nt':
        cleaned = resolved[4:] if resolved.startswith('\\\\?\\') else resolved
        drive, _ = os.path.splitdrive(cleaned)
        if drive:
            try:
                if ctypes.windll.kernel32.GetDriveTypeW(drive + '\\') == 4:  # DRIVE_REMOTE
                    return True
            except Exception:
                pass
    return False


def _ue():
    ue = unreal if unreal is not None else sys.modules.get('unreal')
    if ue is None:
        raise RuntimeError('editor_bridge requires the Zone Kit Unreal Editor Python runtime')
    return ue


def default_token_file():
    override = os.environ.get('S2_BRIDGE_TOKEN_FILE', '').strip()
    if override:
        return os.path.abspath(override)
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'Stalker2', 'Saved', 's2_editor_bridge.token')


def _log(msg, level='info'):
    ue = unreal if unreal is not None else sys.modules.get('unreal')
    if ue is not None:
        fn = getattr(ue, 'log_warning' if level == 'warn' else 'log', None)
        if callable(fn):
            fn(msg)
            return
    print(msg)


def is_commandlet_or_unattended():
    """Return True inside cook/commandlet/unattended runs so startup skips automatic binding."""
    ue = unreal if unreal is not None else sys.modules.get('unreal')
    args_low = ' '.join(sys.argv).lower()
    cmd_low = ''
    if ue is not None:
        sys_lib = getattr(ue, 'SystemLibrary', None)
        if sys_lib is not None:
            try:
                cmd_low = str(sys_lib.get_command_line()).lower()
            except Exception:
                cmd_low = ''
            try:
                if sys_lib.is_unattended():
                    return True
            except Exception:
                pass
    combined = '%s %s' % (args_low, cmd_low)
    return any(flag in combined for flag in ('-run=', '-unattended', '-nullrhi'))


class _BudgetGuard:
    """Explicit per-task load/save counter for built-in bridge actions.

    run_script is not limited by these counters.
    """

    def __init__(self, max_loads=25, max_saves=5):
        self.max_loads = min(max(0, int(max_loads)), MAX_LOAD_CAP)
        self.max_saves = min(max(0, int(max_saves)), MAX_SAVE_CAP)
        self.loads = 0
        self.saves = 0
        self._prev_budget = None

    def record_load(self, count=1):
        self.loads += count
        if self.loads > self.max_loads:
            raise RuntimeError('Asset load budget exceeded (%d/%d)' % (self.loads, self.max_loads))

    def record_save(self, count=1):
        self.saves += count
        if self.saves > self.max_saves:
            raise RuntimeError('Asset save budget exceeded (%d/%d)' % (self.saves, self.max_saves))

    def __enter__(self):
        global _active_budget
        self._prev_budget = _active_budget
        _active_budget = self
        return self

    def __exit__(self, _exc_type, _exc_val, _exc_tb):
        global _active_budget
        _active_budget = self._prev_budget
        self._prev_budget = None


def _lock_token_acl(path):
    """Restrict token file NTFS ACLs on Windows to the active user account."""
    if os.name != 'nt':
        return
    user = os.environ.get('USERNAME', '')
    dom = os.environ.get('USERDOMAIN', '')
    principal = ('%s\\%s' % (dom, user)) if (dom and user) else user
    if not principal:
        return
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.run(
            ['icacls', path, '/inheritance:r', '/grant:r', '%s:F' % principal],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
        )
    except Exception as e:
        _log('[s2_bridge] failed to restrict ACL on %s: %s' % (path, e), level='warn')


_SAFE_PKG_RX = re.compile(r'^/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+(?:\.[A-Za-z0-9_]+)?$')
_SAFE_IDENT_RX = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def _is_safe_package_path(pkg):
    return isinstance(pkg, str) and bool(_SAFE_PKG_RX.match(pkg))


def _is_allowed_mod_package(pkg, allowed_mod):
    if not allowed_mod or not _is_safe_package_path(pkg):
        return False
    return pkg.split('/')[1].lower() == allowed_mod.lower()


def _require_allowed_object(obj, label):
    if not _allowed_mod:
        return {
            'status': 'error',
            'error': 'writes are disabled; restart bridge with start_bridge(mod="<ModName>") or set S2_BRIDGE_MOD',
        }
    outer = obj.get_outermost() if hasattr(obj, 'get_outermost') else None
    outer_name = str(outer.get_name()) if outer is not None and hasattr(outer, 'get_name') else ''
    if not _is_allowed_mod_package(outer_name, _allowed_mod):
        return {
            'status': 'error',
            'error': 'refusing write to loaded object %s outside allowed mod /%s/ (package: %s)' % (
                label, _allowed_mod, outer_name or '<unknown>'
            ),
        }
    return None


def _action_get_selected(_payload):
    ue = _ue()
    selected = ue.EditorUtilityLibrary.get_selected_assets() or []
    items = []
    for asset in selected:
        outer = asset.get_outer()
        pkg = outer.get_name() if outer else ''
        items.append({
            'package': pkg,
            'name': asset.get_name() if hasattr(asset, 'get_name') else str(asset),
            'class': asset.get_class().get_name() if hasattr(asset, 'get_class') else '',
        })
    return {'status': 'ok', 'selected': items}


def _action_scan_mod(payload):
    ue = _ue()
    mod = str(payload.get('mod') or '').strip()
    if not MOD_NAME_RX.match(mod):
        return {'status': 'error', 'error': 'mod must match ^[A-Za-z0-9_]+$'}
    reg = ue.AssetRegistryHelpers.get_asset_registry()
    reg.scan_paths_synchronous(['/%s/' % mod], True)
    return {'status': 'ok', 'scanned': '/%s/' % mod}


def _action_list_assets(payload):
    ue = _ue()
    pkg_path = str(payload.get('path') or '/Game/').strip()
    if not pkg_path.startswith('/'):
        return {'status': 'error', 'error': 'path must start with /'}
    recursive = bool(payload.get('recursive', True))
    limit = min(max(1, int(payload.get('limit', 100))), 500)
    eal = ue.EditorAssetLibrary
    assets = eal.list_assets(pkg_path, recursive=recursive, include_folder=False) or []
    truncated = len(assets) > limit
    return {'status': 'ok', 'path': pkg_path, 'total': len(assets), 'truncated': truncated, 'assets': list(assets[:limit])}


def _action_audit_cross_mod(payload):
    ue = _ue()
    reg = ue.AssetRegistryHelpers.get_asset_registry()
    pkgs = payload.get('assets')
    if not pkgs:
        pkgs = [
            a.get_outer().get_name()
            for a in (ue.EditorUtilityLibrary.get_selected_assets() or [])
            if a.get_outer()
        ]
    opts = ue.AssetRegistryDependencyOptions(
        include_soft_package_references=False,
        include_hard_package_references=True,
        include_searchable_names=False,
        include_soft_management_references=False,
        include_hard_management_references=False,
    )
    findings = []
    for pkg in pkgs:
        parts = str(pkg).strip('/').split('/')
        src_mod = parts[0] if parts else ''
        deps = [str(d) for d in (reg.get_dependencies(pkg, opts) or [])]
        foreign = []
        for dep in deps:
            root = dep.strip('/').split('/')[0] if dep.strip('/') else ''
            if root and root != src_mod and root not in BUILTIN_ROOTS:
                foreign.append(dep)
        findings.append({'package': pkg, 'foreign_deps': foreign})
    return {'status': 'ok', 'findings': findings}


def _action_inspect_mi(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    if not asset_path.startswith('/'):
        return {'status': 'error', 'error': 'asset package path must start with /'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    mi = ue.EditorAssetLibrary.load_asset(asset_path)
    if mi is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    parent = mi.get_editor_property('parent') if hasattr(mi, 'get_editor_property') else None
    scalars = []
    for p in mi.get_editor_property('scalar_parameter_values') or []:
        info = p.get_editor_property('parameter_info')
        scalars.append({'name': str(info.get_editor_property('name')), 'value': float(p.get_editor_property('parameter_value'))})
    vectors = []
    for p in mi.get_editor_property('vector_parameter_values') or []:
        info = p.get_editor_property('parameter_info')
        c = p.get_editor_property('parameter_value')
        vectors.append({'name': str(info.get_editor_property('name')), 'value': [float(c.r), float(c.g), float(c.b), float(c.a)]})
    textures = []
    for p in mi.get_editor_property('texture_parameter_values') or []:
        info = p.get_editor_property('parameter_info')
        tv = p.get_editor_property('parameter_value')
        textures.append({'name': str(info.get_editor_property('name')), 'value': tv.get_path_name() if tv else 'None'})
    return {
        'status': 'ok',
        'asset': asset_path,
        'parent': parent.get_path_name() if parent else 'None',
        'scalars': scalars,
        'vectors': vectors,
        'textures': textures,
    }


def _action_set_mi_params(payload):
    ue = _ue()
    if not _allowed_mod:
        return {
            'status': 'error',
            'error': 'writes are disabled; restart bridge with start_bridge(mod="<ModName>") or set S2_BRIDGE_MOD',
        }
    asset_path = str(payload.get('asset') or '').strip()
    if not _is_allowed_mod_package(asset_path, _allowed_mod):
        return {'status': 'error', 'error': 'refusing write outside allowed mod /%s/: %s' % (_allowed_mod, asset_path)}
    if _active_budget is not None:
        _active_budget.record_load(1)
    mi = ue.EditorAssetLibrary.load_asset(asset_path)
    if mi is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    obj_err = _require_allowed_object(mi, asset_path)
    if obj_err is not None:
        return obj_err
    mel = ue.MaterialEditingLibrary
    updated_scalars = {}
    for k, v in (payload.get('scalars') or {}).items():
        mel.set_material_instance_scalar_parameter_value(mi, str(k), float(v))
        updated_scalars[str(k)] = float(mel.get_material_instance_scalar_parameter_value(mi, str(k)))
    updated_vectors = {}
    for k, rgba in (payload.get('vectors') or {}).items():
        r, g, b, a = [float(x) for x in rgba]
        mel.set_material_instance_vector_parameter_value(mi, str(k), ue.LinearColor(r, g, b, a))
        out_c = mel.get_material_instance_vector_parameter_value(mi, str(k))
        updated_vectors[str(k)] = [float(out_c.r), float(out_c.g), float(out_c.b), float(out_c.a)]
    mel.update_material_instance(mi)
    saved = False
    if payload.get('save'):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(mi))
    return {'status': 'ok', 'asset': asset_path, 'scalars': updated_scalars, 'vectors': updated_vectors, 'saved': saved}


def _action_run_script(payload):
    """Execute a local .py file inside script_root within the live editor (bearer token holders only).

    Prepends the script directory to sys.path while running so local helper imports resolve first.
    """
    if not (_allow_run_script and _allowed_script_root):
        return {
            'status': 'error',
            'error': 'run_script is disabled; start bridge with allow_run_script=True and script_root="<local dir>".',
        }
    raw_script = str(payload.get('script') or '').strip()
    if not raw_script:
        return {'status': 'error', 'error': 'script path is required'}
    if _is_network_path(raw_script):
        return {'status': 'error', 'error': 'refusing network/UNC script path: %s' % raw_script}
    script = os.path.realpath(raw_script)
    try:
        in_root = os.path.commonpath([os.path.normcase(_allowed_script_root), os.path.normcase(script)]) == os.path.normcase(_allowed_script_root)
    except ValueError:
        in_root = False
    if not in_root:
        return {'status': 'error', 'error': 'script %s is outside allowed script_root %s' % (script, _allowed_script_root)}
    if not os.path.isfile(script) or not script.lower().endswith('.py'):
        return {'status': 'error', 'error': 'script must be an existing .py file: %s' % script}
    script_args = [str(a) for a in (payload.get('args') or [])]
    s2_env = {str(k): str(v) for k, v in (payload.get('env') or {}).items() if str(k).startswith('S2_')}

    old_argv = list(sys.argv)
    old_path = list(sys.path)
    old_env = {k: os.environ.get(k) for k in s2_env}
    buf = io.StringIO()
    ue = _ue()
    try:
        for k, v in s2_env.items():
            os.environ[k] = v
        sys.argv = [script] + script_args
        sdir = os.path.dirname(script)
        if sdir not in sys.path:
            sys.path.insert(0, sdir)
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            runpy.run_path(script, init_globals={'unreal': ue}, run_name='__main__')
    except SystemExit as se:
        code = se.code if isinstance(se.code, int) else 1
        if code:
            return {'status': 'error', 'error': 'script exited %s' % code, 'output': buf.getvalue()}
    finally:
        sys.argv = old_argv
        sys.path[:] = old_path
        for k, prev in old_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
    return {'status': 'ok', 'script': script, 'output': buf.getvalue()}


def _require_allowed_write(asset_path):
    if not _allowed_mod:
        return {
            'status': 'error',
            'error': 'writes are disabled; restart bridge with start_bridge(mod="<ModName>") or set S2_BRIDGE_MOD',
        }
    if not _is_allowed_mod_package(asset_path, _allowed_mod):
        return {'status': 'error', 'error': 'refusing write outside allowed mod /%s/: %s' % (_allowed_mod, asset_path)}
    return None


@contextlib.contextmanager
def _tx(label):
    ue = _ue()
    tx_cls = getattr(ue, 'ScopedEditorTransaction', None)
    if tx_cls is not None:
        with tx_cls(label):
            yield
    else:
        yield


def _safe_prop_json(val):
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if hasattr(val, 'r') and hasattr(val, 'g') and hasattr(val, 'b'):
        return [float(val.r), float(val.g), float(val.b), float(getattr(val, 'a', 1.0))]
    if hasattr(val, 'x') and hasattr(val, 'y') and hasattr(val, 'z'):
        return [float(val.x), float(val.y), float(val.z)]
    if hasattr(val, 'pitch') and hasattr(val, 'yaw') and hasattr(val, 'roll'):
        return [float(val.pitch), float(val.yaw), float(val.roll)]
    if hasattr(val, 'get_path_name'):
        return val.get_path_name()
    if isinstance(val, (list, tuple)):
        return [_safe_prop_json(x) for x in val[:50]]
    return str(val)


def _action_inspect_mpc(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    if not asset_path.startswith('/'):
        return {'status': 'error', 'error': 'asset package path must start with /'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    mpc = ue.EditorAssetLibrary.load_asset(asset_path)
    if mpc is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    scalars = [
        {'name': str(p.get_editor_property('parameter_name')), 'default': float(p.get_editor_property('default_value'))}
        for p in (mpc.get_editor_property('scalar_parameters') or [])
    ]
    vectors = []
    for p in (mpc.get_editor_property('vector_parameters') or []):
        c = p.get_editor_property('default_value')
        vectors.append({'name': str(p.get_editor_property('parameter_name')), 'default': [float(c.r), float(c.g), float(c.b), float(c.a)]})
    return {'status': 'ok', 'asset': asset_path, 'scalars': scalars, 'vectors': vectors}


def _normalize_asset_list(payload):
    if 'assets' in payload and payload['assets'] is not None:
        raw = payload['assets']
        if not isinstance(raw, list):
            return None, 'assets must be a list of package paths'
        return raw, None
    if payload.get('asset') is not None and payload.get('asset') != '':
        if not isinstance(payload['asset'], str):
            return None, 'asset must be a package path string'
        return [payload['asset']], None
    return None, 'provide asset or assets list'


def _action_set_mpc_params(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    err = _require_allowed_write(asset_path)
    if err is not None:
        return err
    scalar_req = payload.get('scalars') if payload.get('scalars') is not None else {}
    vector_req = payload.get('vectors') if payload.get('vectors') is not None else {}
    if not isinstance(scalar_req, dict) or not isinstance(vector_req, dict):
        return {'status': 'error', 'error': 'scalars and vectors must be JSON objects'}
    parsed_scalars = {}
    for k, v in scalar_req.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            return {'status': 'error', 'error': 'scalar %r must be a finite number' % (k,)}
        parsed_scalars[str(k)] = float(v)
    parsed_vectors = {}
    for k, rgba in vector_req.items():
        if not isinstance(rgba, (list, tuple)) or len(rgba) != 4:
            return {'status': 'error', 'error': 'vector %r must be a 4-element RGBA list' % (k,)}
        vals = []
        for x in rgba:
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
                return {'status': 'error', 'error': 'vector %r contains a non-finite or non-numeric element' % (k,)}
            vals.append(float(x))
        parsed_vectors[str(k)] = vals
    if _active_budget is not None:
        _active_budget.record_load(1)
    mpc = ue.EditorAssetLibrary.load_asset(asset_path)
    if mpc is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    obj_err = _require_allowed_object(mpc, asset_path)
    if obj_err is not None:
        return obj_err
    params = list(mpc.get_editor_property('scalar_parameters') or [])
    vparams = list(mpc.get_editor_property('vector_parameters') or [])
    known_scalars = {str(p.get_editor_property('parameter_name')) for p in params}
    known_vectors = {str(p.get_editor_property('parameter_name')) for p in vparams}
    unknown_scalars = sorted(set(parsed_scalars) - known_scalars)
    unknown_vectors = sorted(set(parsed_vectors) - known_vectors)
    if unknown_scalars or unknown_vectors:
        return {
            'status': 'error',
            'error': 'unknown MPC parameter(s): scalars=%s vectors=%s' % (unknown_scalars, unknown_vectors),
            'unknown_scalars': unknown_scalars,
            'unknown_vectors': unknown_vectors,
        }
    updated_scalars, updated_vectors = {}, {}
    with _tx('S2 Bridge: Set MPC Params'):
        if parsed_scalars:
            for p in params:
                pname = str(p.get_editor_property('parameter_name'))
                if pname in parsed_scalars:
                    p.set_editor_property('default_value', parsed_scalars[pname])
                    updated_scalars[pname] = float(p.get_editor_property('default_value'))
            mpc.set_editor_property('scalar_parameters', params)
        if parsed_vectors:
            for p in vparams:
                pname = str(p.get_editor_property('parameter_name'))
                if pname in parsed_vectors:
                    r, g, b, a = parsed_vectors[pname]
                    p.set_editor_property('default_value', ue.LinearColor(r, g, b, a))
                    c = p.get_editor_property('default_value')
                    updated_vectors[pname] = [float(c.r), float(c.g), float(c.b), float(c.a)]
            mpc.set_editor_property('vector_parameters', vparams)
    saved = False
    if payload.get('save'):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(mpc))
    return {'status': 'ok', 'asset': asset_path, 'scalars': updated_scalars, 'vectors': updated_vectors, 'saved': saved}


def _action_inspect_bp_cdo(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    if not asset_path.startswith('/'):
        return {'status': 'error', 'error': 'asset package path must start with /'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    bp = ue.EditorAssetLibrary.load_asset(asset_path)
    if bp is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    gen_cls = bp.generated_class() if hasattr(bp, 'generated_class') else None
    if gen_cls is None:
        return {'status': 'error', 'error': 'asset has no generated_class(): %s' % asset_path}
    cdo = ue.get_default_object(gen_cls)
    props = {}
    req_props = payload.get('properties') or []
    if req_props:
        for pname in req_props:
            try:
                props[str(pname)] = _safe_prop_json(cdo.get_editor_property(str(pname)))
            except Exception as e:
                props[str(pname)] = '<error: %s>' % e
    else:
        for name in sorted(dir(cdo)):
            if name.startswith('_') or callable(getattr(cdo, name, None)):
                continue
            if len(props) >= 40:
                break
            try:
                props[name] = _safe_prop_json(cdo.get_editor_property(name))
            except Exception:
                pass
    return {'status': 'ok', 'asset': asset_path, 'class': gen_cls.get_name(), 'properties': props}


def _action_set_bp_cdo(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    err = _require_allowed_write(asset_path)
    if err is not None:
        return err
    patch = payload.get('properties') or {}
    if not isinstance(patch, dict) or not patch:
        return {'status': 'error', 'error': 'non-empty properties object is required'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    bp = ue.EditorAssetLibrary.load_asset(asset_path)
    if bp is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    obj_err = _require_allowed_object(bp, asset_path)
    if obj_err is not None:
        return obj_err
    gen_cls = bp.generated_class() if hasattr(bp, 'generated_class') else None
    if gen_cls is None:
        return {'status': 'error', 'error': 'asset has no generated_class(): %s' % asset_path}
    cdo = ue.get_default_object(gen_cls)
    prev_vals = {}
    unknown = []
    for k in patch:
        ks = str(k)
        try:
            prev_vals[ks] = cdo.get_editor_property(ks)
        except Exception:
            unknown.append(ks)
    if unknown:
        return {'status': 'error', 'error': 'unknown CDO property(s): %s' % ', '.join(sorted(unknown)), 'unknown_properties': sorted(unknown)}
    updated = {}
    applied_keys = []
    try:
        with _tx('S2 Bridge: Set Blueprint CDO'):
            for k, v in patch.items():
                ks = str(k)
                cdo.set_editor_property(ks, v)
                applied_keys.append(ks)
                updated[ks] = _safe_prop_json(cdo.get_editor_property(ks))
    except Exception as exc:
        # ScopedEditorTransaction does not roll back on Python exceptions; restore prior values best-effort.
        for rk in reversed(applied_keys):
            try:
                cdo.set_editor_property(rk, prev_vals[rk])
            except Exception:
                pass
        return {'status': 'error', 'error': 'failed setting CDO property: %s' % exc}
    saved = False
    if payload.get('save'):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(bp))
    return {'status': 'ok', 'asset': asset_path, 'updated': updated, 'saved': saved}


def _action_get_dirty_packages(_payload):
    ue = _ue()
    pkgs = ue.EditorLoadingAndSavingUtils.get_dirty_content_packages() or []
    names = sorted(p.get_name() for p in pkgs if hasattr(p, 'get_name'))
    return {'status': 'ok', 'count': len(names), 'packages': names}


def _action_find_referencers(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    if not asset_path.startswith('/'):
        return {'status': 'error', 'error': 'asset package path must start with /'}
    reg = ue.AssetRegistryHelpers.get_asset_registry()
    hard_opts = ue.AssetRegistryDependencyOptions(
        include_soft_package_references=False,
        include_hard_package_references=True,
        include_searchable_names=False,
        include_soft_management_references=False,
        include_hard_management_references=False,
    )
    soft_opts = ue.AssetRegistryDependencyOptions(
        include_soft_package_references=True,
        include_hard_package_references=False,
        include_searchable_names=False,
        include_soft_management_references=False,
        include_hard_management_references=False,
    )
    limit = min(max(1, int(payload.get('limit', 100))), 500)
    hard = sorted(str(r) for r in (reg.get_referencers(asset_path, hard_opts) or []))
    soft = sorted(str(r) for r in (reg.get_referencers(asset_path, soft_opts) or []))
    return {
        'status': 'ok',
        'asset': asset_path,
        'hard_count': len(hard),
        'soft_count': len(soft),
        'hard_referencers': hard[:limit],
        'soft_referencers': soft[:limit],
    }


def _action_open_asset_editor(payload):
    ue = _ue()
    raw, list_err = _normalize_asset_list(payload)
    if list_err is not None:
        return {'status': 'error', 'error': list_err}
    loaded, missing = [], []
    for p in raw[:10]:
        if _active_budget is not None:
            _active_budget.record_load(1)
        obj = ue.EditorAssetLibrary.load_asset(str(p).strip())
        if obj is not None:
            loaded.append(obj)
        else:
            missing.append(str(p))
    if loaded:
        aes = ue.get_editor_subsystem(ue.AssetEditorSubsystem)
        aes.open_editor_for_assets(loaded)
    return {'status': 'ok' if loaded else 'error', 'opened': [o.get_path_name() for o in loaded], 'missing': missing}


def _action_sync_content_browser(payload):
    ue = _ue()
    raw, list_err = _normalize_asset_list(payload)
    if list_err is not None:
        return {'status': 'error', 'error': list_err}
    paths = [str(p).strip() for p in raw[:50] if isinstance(p, str) and str(p).strip()]
    if not paths:
        return {'status': 'error', 'error': 'provide asset or assets list'}
    ue.EditorAssetLibrary.sync_browser_to_objects(paths)
    return {'status': 'ok', 'synced': paths}


def _action_duplicate_asset(payload):
    ue = _ue()
    src = str(payload.get('source') or '').strip()
    dst = str(payload.get('dest') or '').strip()
    if not _is_safe_package_path(src):
        return {'status': 'error', 'error': 'invalid source package path: %s' % src}
    err = _require_allowed_write(dst)
    if err is not None:
        return err
    dst_pkg = dst.split('.', 1)[0]
    if ue.EditorAssetLibrary.does_asset_exist(dst_pkg):
        return {'status': 'error', 'error': 'destination asset already exists: %s' % dst_pkg}
    if _active_budget is not None:
        _active_budget.record_load(1)
    with _tx('S2 Bridge: Duplicate Asset'):
        dup = ue.EditorAssetLibrary.duplicate_asset(src, dst)
    if dup is None:
        return {'status': 'error', 'error': 'duplicate_asset failed: %s -> %s' % (src, dst)}
    obj_err = _require_allowed_object(dup, dst)
    if obj_err is not None:
        return obj_err
    saved = False
    if payload.get('save', False):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(dup))
    return {'status': 'ok', 'source': src, 'dest': dup.get_path_name(), 'saved': saved}


def _action_fill_datatable_csv(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    err = _require_allowed_write(asset_path)
    if err is not None:
        return err
    csv_text = payload.get('csv')
    if not isinstance(csv_text, str) or not csv_text.strip():
        return {'status': 'error', 'error': 'non-empty csv string is required'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    dt = ue.EditorAssetLibrary.load_asset(asset_path)
    if dt is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    obj_err = _require_allowed_object(dt, asset_path)
    if obj_err is not None:
        return obj_err
    dtfl = ue.DataTableFunctionLibrary
    with _tx('S2 Bridge: Fill DataTable CSV'):
        ok = bool(dtfl.fill_data_table_from_csv_string(dt, csv_text))
    rows = [str(r) for r in (dtfl.get_data_table_row_names(dt) or [])]
    saved = False
    if ok and payload.get('save'):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(dt))
    return {'status': 'ok' if ok else 'error', 'asset': asset_path, 'filled': ok, 'row_count': len(rows), 'rows': rows[:100], 'saved': saved}


def _action_create_blueprint_actor(payload):
    ue = _ue()
    pkg_path = str(payload.get('package_path') or '').strip().rstrip('/')
    asset_name = str(payload.get('asset_name') or '').strip()
    if not asset_name or not _SAFE_IDENT_RX.match(asset_name):
        return {'status': 'error', 'error': 'asset_name must match [A-Za-z_][A-Za-z0-9_]*'}
    target_pkg = '%s/%s' % (pkg_path, asset_name)
    err = _require_allowed_write(target_pkg)
    if err is not None:
        return err
    if ue.EditorAssetLibrary.does_asset_exist(target_pkg):
        return {'status': 'error', 'error': 'asset already exists: %s' % target_pkg}
    parent_spec = str(payload.get('parent_class') or 'Actor').strip()
    parent_cls = getattr(ue, parent_spec, None)
    if parent_cls is None and parent_spec.startswith('/'):
        if not _is_safe_package_path(parent_spec):
            return {'status': 'error', 'error': 'invalid parent_class path: %s' % parent_spec}
        if _active_budget is not None:
            _active_budget.record_load(1)
        if hasattr(ue, 'load_class'):
            try:
                parent_cls = ue.load_class(None, parent_spec)
            except Exception:
                parent_cls = None
        if parent_cls is None and hasattr(ue.EditorAssetLibrary, 'load_blueprint_class'):
            try:
                parent_cls = ue.EditorAssetLibrary.load_blueprint_class(parent_spec)
            except Exception:
                parent_cls = None
    if parent_cls is None:
        return {'status': 'error', 'error': 'unable to resolve parent_class: %s' % parent_spec}
    factory = ue.BlueprintFactory()
    factory.set_editor_property('parent_class', parent_cls)
    at = ue.AssetToolsHelpers.get_asset_tools()
    with _tx('S2 Bridge: Create Blueprint Actor'):
        bp = at.create_asset(asset_name, pkg_path, ue.Blueprint, factory)
    if bp is None:
        return {'status': 'error', 'error': 'create_asset failed for %s' % target_pkg}
    obj_err = _require_allowed_object(bp, target_pkg)
    if obj_err is not None:
        return obj_err
    bel = getattr(ue, 'BlueprintEditorLibrary', None)
    if payload.get('compile', True) and bel and hasattr(bel, 'compile_blueprint'):
        bel.compile_blueprint(bp)
    saved = False
    if payload.get('save', False):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(bp))
    return {'status': 'ok', 'asset': bp.get_path_name(), 'parent_class': parent_spec, 'saved': saved}


def _build_pin_type(ue, type_spec, container='none'):
    spec = str(type_spec or '').strip()
    low = spec.lower()
    bel = ue.BlueprintEditorLibrary
    # In UE 5.5, EdGraphPinType fields are not exposed to Python set_editor_property, and
    # get_basic_type_by_name('float') / ('double') silently fall back to int; pass 'real' (double).
    scalar_map = {
        'bool': 'bool',
        'byte': 'byte',
        'int': 'int',
        'int32': 'int',
        'int64': 'int64',
        'float': 'real',
        'double': 'real',
        'real': 'real',
        'string': 'string',
        'name': 'name',
        'text': 'text',
    }
    if low in scalar_map:
        pin = bel.get_basic_type_by_name(scalar_map[low])
    elif low in ('vector', 'rotator', 'linear_color', 'transform'):
        struct_name = {'vector': 'Vector', 'rotator': 'Rotator', 'linear_color': 'LinearColor', 'transform': 'Transform'}[low]
        if _active_budget is not None:
            _active_budget.record_load(1)
        struct_obj = ue.load_object(None, '/Script/CoreUObject.%s' % struct_name) if hasattr(ue, 'load_object') else None
        if struct_obj is None:
            raise ValueError('unable to load struct type: /Script/CoreUObject.%s' % struct_name)
        pin = bel.get_struct_type(struct_obj)
    elif ':' in spec:
        kind, obj_path = spec.split(':', 1)
        kind_low = kind.strip().lower()
        obj_path = obj_path.strip()
        if not _is_safe_package_path(obj_path):
            raise ValueError('invalid pin sub-category object path: %s' % obj_path)
        if _active_budget is not None:
            _active_budget.record_load(1)
        if kind_low in ('object', 'class'):
            target_obj = ue.load_class(None, obj_path) if hasattr(ue, 'load_class') else None
            if target_obj is None and hasattr(ue, 'load_object'):
                target_obj = ue.load_object(None, obj_path)
            if target_obj is None:
                raise ValueError('unable to load class: %s' % obj_path)
            pin = bel.get_object_reference_type(target_obj) if kind_low == 'object' else bel.get_class_reference_type(target_obj)
        elif kind_low == 'struct':
            target_obj = ue.load_object(None, obj_path) if hasattr(ue, 'load_object') else None
            if target_obj is None:
                raise ValueError('unable to load struct: %s' % obj_path)
            pin = bel.get_struct_type(target_obj)
        else:
            raise ValueError('unsupported pin category prefix: %r (use object:, class:, or struct:)' % (kind_low,))
    else:
        raise ValueError('unsupported variable type: %r' % (type_spec,))

    cont = str(container or 'none').strip().lower()
    if cont == 'none':
        return pin
    if cont == 'array':
        return bel.get_array_type(pin)
    if cont == 'set':
        return bel.get_set_type(pin)
    raise ValueError('unsupported container type: %r (use none, array, or set)' % (container,))


def _action_add_bp_variable(payload):
    ue = _ue()
    asset_path = str(payload.get('asset') or '').strip()
    err = _require_allowed_write(asset_path)
    if err is not None:
        return err
    var_name = str(payload.get('name') or '').strip()
    var_type = str(payload.get('type') or '').strip()
    if not var_name or not var_type:
        return {'status': 'error', 'error': 'both name and type are required'}
    if not _SAFE_IDENT_RX.match(var_name):
        return {'status': 'error', 'error': 'name must match [A-Za-z_][A-Za-z0-9_]*'}
    do_compile = bool(payload.get('compile', True))
    if 'default' in payload and not do_compile:
        return {'status': 'error', 'error': 'compile=True is required when setting default on a newly added variable'}
    if _active_budget is not None:
        _active_budget.record_load(1)
    bp = ue.EditorAssetLibrary.load_asset(asset_path)
    if bp is None:
        return {'status': 'error', 'error': 'asset not found: %s' % asset_path}
    obj_err = _require_allowed_object(bp, asset_path)
    if obj_err is not None:
        return obj_err

    # Check existing compiled CDO property (avoids dir(cdo) snake_case/method false positives;
    # note: uncompiled variables added with compile=False earlier in the session are not on the CDO yet).
    gen_cls = bp.generated_class() if hasattr(bp, 'generated_class') else None
    if gen_cls is not None:
        cdo = ue.get_default_object(gen_cls)
        if cdo is not None:
            try:
                cdo.get_editor_property(var_name)
                return {'status': 'error', 'error': 'property already exists on %s CDO: %s' % (asset_path, var_name)}
            except Exception:
                pass

    pin_type = _build_pin_type(ue, var_type, container=str(payload.get('container') or 'none'))
    bel = ue.BlueprintEditorLibrary
    with _tx('S2 Bridge: Add Blueprint Variable'):
        added = bool(bel.add_member_variable(bp, var_name, pin_type))
        if added and do_compile and hasattr(bel, 'compile_blueprint'):
            bel.compile_blueprint(bp)
        default_applied = None
        if added and 'default' in payload and hasattr(bp, 'generated_class'):
            gen_cls = bp.generated_class()
            if gen_cls is not None:
                cdo = ue.get_default_object(gen_cls)
                cdo.set_editor_property(var_name, payload['default'])
                default_applied = _safe_prop_json(cdo.get_editor_property(var_name))
    saved = False
    if added and payload.get('save'):
        if _active_budget is not None:
            _active_budget.record_save(1)
        saved = bool(ue.EditorAssetLibrary.save_loaded_asset(bp))
    return {'status': 'ok' if added else 'error', 'asset': asset_path, 'name': var_name, 'type': var_type, 'added': added, 'default': default_applied, 'saved': saved}


ACTIONS = {
    'get_selected': _action_get_selected,
    'scan_mod': _action_scan_mod,
    'list_assets': _action_list_assets,
    'audit_cross_mod_refs': _action_audit_cross_mod,
    'inspect_material_instance': _action_inspect_mi,
    'set_mi_params': _action_set_mi_params,
    'inspect_mpc': _action_inspect_mpc,
    'set_mpc_params': _action_set_mpc_params,
    'inspect_bp_cdo': _action_inspect_bp_cdo,
    'set_bp_cdo': _action_set_bp_cdo,
    'get_dirty_packages': _action_get_dirty_packages,
    'find_referencers': _action_find_referencers,
    'open_asset_editor': _action_open_asset_editor,
    'sync_content_browser': _action_sync_content_browser,
    'duplicate_asset': _action_duplicate_asset,
    'fill_datatable_csv': _action_fill_datatable_csv,
    'create_blueprint_actor': _action_create_blueprint_actor,
    'add_bp_variable': _action_add_bp_variable,
    'run_script': _action_run_script,
}


def _execute_on_main_thread(payload):
    action = str(payload.get('action') or '')
    fn = ACTIONS.get(action)
    if fn is None:
        return {'status': 'error', 'error': 'unknown action %r (valid: %s)' % (action, ', '.join(sorted(ACTIONS)))}
    max_loads = int(payload.get('max_loads', 25))
    max_saves = int(payload.get('max_saves', 5))
    try:
        with _BudgetGuard(max_loads=max_loads, max_saves=max_saves) as budget:
            out = fn(payload)
            if isinstance(out, dict):
                out['budget'] = {
                    'loads': budget.loads,
                    'max_loads': budget.max_loads,
                    'saves': budget.saves,
                    'max_saves': budget.max_saves,
                }
            return out
    except Exception as e:
        return {'status': 'error', 'error': str(e), 'traceback': traceback.format_exc()}


def _make_handler(port_bound, expected_token):
    class BridgeHandler(BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            pass

        def _send_json(self, code, obj):
            body = json.dumps(obj).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ('/ping', '/status'):
                with _state_lock:
                    busy = _task_in_flight
                self._send_json(200, {
                    'status': 'online',
                    'busy': busy,
                    'auth_required': True,
                    'token_active': bool(expected_token and _bridge_token),
                    'allowed_mod': _allowed_mod or None,
                    'run_script_enabled': bool(_allow_run_script and _allowed_script_root),
                    'script_root': _allowed_script_root or None,
                    'port': port_bound,
                })
            else:
                self._send_json(404, {'error': 'Not found'})

        def do_POST(self):
            global _task_in_flight
            req_token = self.headers.get('X-S2-Bridge-Token', '')
            if not expected_token or not _bridge_token or not secrets.compare_digest(req_token, expected_token):
                self._send_json(403, {'status': 'forbidden', 'error': 'Invalid, missing, or inactive X-S2-Bridge-Token'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length > 1_048_576:
                    self._send_json(413, {'error': 'Request body too large'})
                    return
                raw = self.rfile.read(length).decode('utf-8') if length > 0 else '{}'
                payload = json.loads(raw)
            except Exception as e:
                self._send_json(400, {'error': 'Invalid JSON: %s' % e})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {'error': 'Request JSON must be an object'})
                return
            raw_timeout = payload.get('timeout', 30.0)
            if isinstance(raw_timeout, bool):
                self._send_json(400, {'error': 'Invalid timeout: boolean is not allowed'})
                return
            try:
                timeout_val = float(raw_timeout)
            except (TypeError, ValueError):
                self._send_json(400, {'error': 'Invalid timeout value: %r' % (raw_timeout,)})
                return
            if not math.isfinite(timeout_val):
                self._send_json(400, {'error': 'Invalid timeout value: must be finite'})
                return
            timeout_s = min(max(1.0, timeout_val), 120.0)

            with _state_lock:
                if _task_in_flight:
                    self._send_json(429, {'status': 'busy', 'error': 'Another task is executing on the editor main thread'})
                    return
                _task_in_flight = True

            res_q = queue.Queue(maxsize=1)
            cancel_ev = threading.Event()
            try:
                _task_queue.put_nowait((payload, res_q, cancel_ev))
            except queue.Full:
                with _state_lock:
                    _task_in_flight = False
                self._send_json(429, {'status': 'busy', 'error': 'Bridge task slot is full'})
                return

            try:
                res = res_q.get(timeout=timeout_s)
                self._send_json(200, res)
            except queue.Empty:
                cancel_ev.set()
                self._send_json(504, {
                    'status': 'timeout',
                    'error': 'Timed out waiting for Slate main-thread result; queued unstarted tasks are skipped, while an already-started task keeps running until finished',
                })

    return BridgeHandler


def _on_slate_tick(_delta_time):
    global _task_in_flight
    try:
        payload, res_q, cancel_ev = _task_queue.get_nowait()
    except queue.Empty:
        return
    try:
        if cancel_ev.is_set():
            with contextlib.suppress(queue.Full):
                res_q.put_nowait({'status': 'cancelled', 'error': 'Caller timed out before main-thread execution'})
            return
        res = _execute_on_main_thread(payload)
        with contextlib.suppress(queue.Full):
            res_q.put_nowait(res)
    finally:
        with _state_lock:
            _task_in_flight = False


def start_bridge(host=DEFAULT_HOST, port=None, force=False, allow_run_script=False, token_file=None, mod=None, script_root=None):
    """Start the opt-in localhost HTTP listener inside an active interactive Zone Kit editor session."""
    global _bridge_token, _token_file_in_use, _httpd, _server_thread, _slate_handle, _allow_run_script, _allowed_mod, _allowed_script_root
    ue = _ue()
    if not force and is_commandlet_or_unattended():
        _log('[s2_bridge] Skipping bridge startup in commandlet/unattended process.')
        return False
    if host not in ('127.0.0.1', 'localhost'):
        raise ValueError('Refusing non-loopback host %r (must be 127.0.0.1)' % host)
    resolved_mod = str(mod if mod is not None else os.environ.get('S2_BRIDGE_MOD', '')).strip()
    if resolved_mod and not MOD_NAME_RX.match(resolved_mod):
        raise ValueError('mod must match ^[A-Za-z0-9_]+$: %r' % resolved_mod)
    resolved_script_root = ''
    if allow_run_script:
        if not script_root or not str(script_root).strip():
            raise ValueError('allow_run_script=True requires script_root pointing to a local directory')
        raw_root = str(script_root).strip()
        if _is_network_path(raw_root):
            raise ValueError('Refusing network/UNC script_root: %r' % script_root)
        resolved_script_root = os.path.realpath(raw_root)
        if not os.path.isdir(resolved_script_root):
            raise ValueError('script_root does not exist or is not a directory: %r' % script_root)
    if _server_thread is not None and _server_thread.is_alive():
        _log('[s2_bridge] Already running on %s (use restart_bridge(...) to change options)' % _httpd.server_address[1])
        return True

    bind_port = int(port if port is not None else os.environ.get('S2_BRIDGE_PORT', DEFAULT_PORT))
    token = secrets.token_hex(24)
    try:
        _httpd = ThreadingHTTPServer((host, bind_port), _make_handler(bind_port, token))
    except OSError as e:
        _log('[s2_bridge] Could not bind %s:%d: %s' % (host, bind_port, e), level='warn')
        return False

    _allowed_mod = resolved_mod
    _allow_run_script = bool(allow_run_script)
    _allowed_script_root = resolved_script_root
    _bridge_token = token
    _token_file_in_use = os.path.abspath(token_file) if token_file else default_token_file()
    try:
        os.makedirs(os.path.dirname(_token_file_in_use), exist_ok=True)
        with open(_token_file_in_use, 'w', encoding='utf-8') as tf:
            tf.write(_bridge_token)
        _lock_token_acl(_token_file_in_use)
    except Exception as e:
        _log('[s2_bridge] Failed writing token file %s: %s' % (_token_file_in_use, e), level='warn')

    _server_thread = threading.Thread(target=_httpd.serve_forever, name='S2_Editor_Bridge', daemon=True)
    _server_thread.start()
    _slate_handle = ue.register_slate_post_tick_callback(_on_slate_tick)
    _log('[s2_bridge] Listening on http://%s:%d (token auth enabled, allowed_mod=%s, run_script=%s, script_root=%s)'
         % (host, bind_port, _allowed_mod or 'none', _allow_run_script, _allowed_script_root or 'none'))
    return True


def stop_bridge():
    """Stop the localhost HTTP listener, unregister Slate tick callback, and remove the token file."""
    global _httpd, _server_thread, _slate_handle, _bridge_token, _token_file_in_use, _allow_run_script, _allowed_mod, _allowed_script_root
    ue = unreal if unreal is not None else sys.modules.get('unreal')
    if _slate_handle is not None and ue is not None:
        try:
            ue.unregister_slate_post_tick_callback(_slate_handle)
        except Exception:
            pass
    _slate_handle = None
    if _httpd is not None:
        try:
            _httpd.shutdown()
            _httpd.server_close()
        except Exception:
            pass
        _httpd = None
    _server_thread = None
    _bridge_token = ''
    _allow_run_script = False
    _allowed_mod = ''
    _allowed_script_root = ''
    if _token_file_in_use and os.path.isfile(_token_file_in_use):
        try:
            os.remove(_token_file_in_use)
        except OSError:
            pass
    _token_file_in_use = ''
    _log('[s2_bridge] Stopped.')


def restart_bridge(**kwargs):
    stop_bridge()
    return start_bridge(**kwargs)


def main(argv):
    if '-h' in argv or '--help' in argv or not argv:
        print(__doc__)
        return 0
    print('Start editor_bridge.start_bridge() from inside the Zone Kit editor Python runtime.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
