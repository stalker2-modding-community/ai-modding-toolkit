#!/usr/bin/env node
/**
 * Zero-dependency stdio MCP server for the STALKER 2 Zone Kit opt-in editor bridge.
 *
 * Talks strictly to loopback http://127.0.0.1:<S2_BRIDGE_PORT|18777> started manually
 * inside Stalker2ModEditor via editor_bridge.start_bridge(). Never starts the bridge,
 * never connects to remote hosts, never touches the running game, and does NOT expose
 * arbitrary run_script execution over MCP.
 *
 * Usage (MCP client config, e.g. Antigravity / Claude Code / Codex):
 *   command: node
 *   args: ["<path to stalker2-zonekit/scripts/editor_bridge_mcp.mjs>"]
 *
 * Smoke test:
 *   node editor_bridge_mcp.mjs --self-test
 */
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import readline from "node:readline";

const MAX_OUT_LINES = 120;
const MAX_OUT_BYTES = 8192;

const ALLOWED_ACTIONS = [
  "ping",
  "get_selected",
  "scan_mod",
  "list_assets",
  "audit_cross_mod_refs",
  "inspect_material_instance",
  "set_mi_params",
  "inspect_mpc",
  "set_mpc_params",
  "inspect_bp_cdo",
  "set_bp_cdo",
  "get_dirty_packages",
  "find_referencers",
  "open_asset_editor",
  "sync_content_browser",
  "duplicate_asset",
  "fill_datatable_csv",
  "create_blueprint_actor",
  "add_bp_variable",
];

function getPort() {
  const raw = Number(process.env.S2_BRIDGE_PORT || 18777);
  return Number.isInteger(raw) && raw > 0 && raw <= 65535 ? raw : 18777;
}

function getTokenPath() {
  const override = (process.env.S2_BRIDGE_TOKEN_FILE || "").trim();
  if (override) return path.resolve(override);
  const base = process.env.LOCALAPPDATA || os.homedir();
  return path.join(base, "Stalker2", "Saved", "s2_editor_bridge.token");
}

function readToken() {
  try {
    const p = getTokenPath();
    if (fs.existsSync(p)) return fs.readFileSync(p, "utf-8").trim();
  } catch {
    // Bridge will reject with HTTP 403 when token is missing.
  }
  return "";
}

function sliceUtf8Safe(text, maxBytes) {
  let out = "";
  let used = 0;
  for (const ch of text) {
    const n = Buffer.byteLength(ch, "utf-8");
    if (used + n > maxBytes) break;
    out += ch;
    used += n;
  }
  return out;
}

function capOutput(text) {
  const raw = String(text ?? "");
  const lines = raw.split(/\r?\n/);
  const bytes = Buffer.byteLength(raw, "utf-8");
  if (lines.length <= MAX_OUT_LINES && bytes <= MAX_OUT_BYTES) return raw;
  const sliced = lines.slice(0, MAX_OUT_LINES).join("\n");
  const capped = sliceUtf8Safe(sliced, MAX_OUT_BYTES);
  let wasJson = false;
  try {
    JSON.parse(raw);
    wasJson = true;
  } catch {
    wasJson = false;
  }
  if (wasJson) {
    return JSON.stringify({
      truncated: true,
      total_lines: lines.length,
      total_bytes: bytes,
      preview: capped,
    });
  }
  return `${capped}\n... [TRUNCATED: showed ${capped.split(/\r?\n/).length}/${lines.length} lines (${(bytes / 1024).toFixed(1)} KB)]`;
}

function httpRequest(method, urlPath, bodyObj, timeoutMs) {
  return new Promise((resolve) => {
    const body = bodyObj ? JSON.stringify(bodyObj) : null;
    const headers = {};
    if (body !== null) {
      headers["Content-Type"] = "application/json";
      headers["Content-Length"] = Buffer.byteLength(body);
      const tok = readToken();
      if (tok) headers["X-S2-Bridge-Token"] = tok;
    }
    const req = http.request(
      {
        hostname: "127.0.0.1",
        port: getPort(),
        path: urlPath,
        method,
        headers,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf-8");
          resolve({ status: res.statusCode || 0, text });
        });
      }
    );
    req.on("timeout", () => {
      req.destroy();
      resolve({ status: 504, text: JSON.stringify({ status: "timeout", error: "Bridge request timed out" }) });
    });
    req.on("error", (err) => {
      resolve({
        status: 0,
        text: JSON.stringify({
          status: "offline",
          error: `Zone Kit editor bridge offline on 127.0.0.1:${getPort()} (${err.message}). Start editor_bridge.start_bridge() inside Stalker2ModEditor first.`,
        }),
      });
    });
    if (body !== null) req.write(body);
    req.end();
  });
}

const TOOLS = [
  {
    name: "s2_zonekit_bridge",
    description:
      "Call the opt-in localhost STALKER 2 Zone Kit editor bridge (127.0.0.1:18777) for live asset inspection and mod-scoped edits while Stalker2ModEditor is open.",
    inputSchema: {
      type: "object",
      properties: {
        action: { type: "string", enum: ALLOWED_ACTIONS },
        payload: {
          type: "object",
          description: "Action arguments (e.g. asset, mod, path, scalars, vectors, properties, name, type, save).",
        },
        timeout: { type: "number", description: "Request timeout in seconds (1-120, default 30)." },
      },
      required: ["action"],
    },
  },
];

function isResponseError(res) {
  if (res.status >= 400 || res.status === 0) return true;
  try {
    const parsed = JSON.parse(res.text);
    if (parsed && (parsed.status === "error" || parsed.status === "offline" || parsed.status === "timeout")) {
      return true;
    }
  } catch {
    // Non-JSON 2xx response
  }
  return false;
}

async function handleToolCall(name, args) {
  if (name !== "s2_zonekit_bridge") {
    return { isError: true, content: [{ type: "text", text: `Unknown tool: ${name}` }] };
  }
  const action = String(args?.action || "").trim();
  if (!ALLOWED_ACTIONS.includes(action)) {
    return { isError: true, content: [{ type: "text", text: `Disallowed or unknown action: ${action}` }] };
  }
  let timeoutS = 30;
  if (args?.timeout !== undefined) {
    if (typeof args.timeout !== "number" || !Number.isFinite(args.timeout) || args.timeout < 1 || args.timeout > 120) {
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify({ status: "error", error: "timeout must be a finite number between 1 and 120" }) }],
      };
    }
    timeoutS = args.timeout;
  }
  if (action === "ping") {
    const res = await httpRequest("GET", "/ping", null, 3000);
    return { isError: isResponseError(res), content: [{ type: "text", text: capOutput(res.text) }] };
  }
  const extra = args?.payload && typeof args.payload === "object" && !Array.isArray(args.payload) ? { ...args.payload } : {};
  const body = { ...extra, action, timeout: timeoutS };
  const res = await httpRequest("POST", "/", body, (timeoutS + 5) * 1000);
  return {
    isError: isResponseError(res),
    content: [{ type: "text", text: capOutput(res.text) }],
  };
}

async function handleMessage(msg) {
  if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0") return null;
  const { id, method, params } = msg;
  if (id === undefined) return null; // notification
  try {
    if (method === "initialize") {
      return {
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: "2024-11-05",
          capabilities: { tools: {} },
          serverInfo: { name: "s2-zonekit-bridge", version: "1.0.0" },
        },
      };
    }
    if (method === "tools/list") {
      return { jsonrpc: "2.0", id, result: { tools: TOOLS } };
    }
    if (method === "tools/call") {
      const out = await handleToolCall(params?.name, params?.arguments || {});
      return { jsonrpc: "2.0", id, result: out };
    }
    if (method === "ping") {
      return { jsonrpc: "2.0", id, result: {} };
    }
    return { jsonrpc: "2.0", id, error: { code: -32601, message: `Method not found: ${method}` } };
  } catch (err) {
    return { jsonrpc: "2.0", id, error: { code: -32603, message: String(err?.message || err) } };
  }
}

async function selfTest() {
  const init = await handleMessage({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} });
  const list = await handleMessage({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} });
  const bad = await handleMessage({
    jsonrpc: "2.0",
    id: 3,
    method: "tools/call",
    params: { name: "s2_zonekit_bridge", arguments: { action: "run_script" } },
  });
  const ok =
    init?.result?.serverInfo?.name === "s2-zonekit-bridge" &&
    Array.isArray(list?.result?.tools) &&
    list.result.tools.length === 1 &&
    bad?.result?.isError === true;
  console.log(JSON.stringify({ ok, tools: list?.result?.tools?.length, actions: ALLOWED_ACTIONS.length, run_script_blocked: bad?.result?.isError }));
  process.exit(ok ? 0 : 1);
}

if (process.argv.includes("--self-test")) {
  selfTest();
} else {
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  let chain = Promise.resolve();
  rl.on("line", (line) => {
    chain = chain
      .then(async () => {
        const trimmed = line.trim();
        if (!trimmed) return;
        let msg;
        try {
          msg = JSON.parse(trimmed);
        } catch {
          return;
        }
        const resp = await handleMessage(msg);
        if (resp) process.stdout.write(JSON.stringify(resp) + "\n");
      })
      .catch(() => {});
  });
}
