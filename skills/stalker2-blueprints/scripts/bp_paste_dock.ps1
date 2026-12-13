<#
.SYNOPSIS
  Always-On-Top Native Windows Blueprint Paste Dock for STALKER 2 Zone Kit (UE 5.5.4).
.DESCRIPTION
  Blueprint copy-paste delivery UX for stalker2-blueprints:
  - Pure compiled C# WinForms UI & event handlers (zero PowerShell ScriptBlock delegates in WinForms ->
    immune to PowerShell PipelineStoppedException / re-entrant RunspaceBase errors and JIT dialogs!)
  - Always-on-top dark WinForms floating window sitting cleanly beside Zone Kit
  - Native STA WinForms clipboard with automatic retry (Clipboard.SetDataObject(..., true, 10, 50))
  - Digest diffing against pasted.json (auto-marks unchanged items as Skip unless -All)
  - Color-coded clear mode badges (CTRL+A / FUNCTION / MARQUEE), <=4 human steps, optional SVG Cut Map launcher
  - Live 127.0.0.1:18777 Zone Kit Editor Bridge "Open BP" button (reads S2_BRIDGE_TOKEN_FILE or %LOCALAPPDATA%\Stalker2\Saved\s2_editor_bridge.token)
  - Built-in -SelfTest mode to verify rendering, manifest load, button clicks, and STA clipboard round-trip
.EXAMPLE
  powershell.exe -NoProfile -ExecutionPolicy Bypass -Sta -File bp_paste_dock.ps1 -Manifest .\paste_manifest.json
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Manifest,
    [switch]$All,
    [string]$SdkRoot = "",
    [switch]$SelfTest
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

# Ensure STA apartment for WinForms Clipboard API
if ([System.Threading.Thread]::CurrentThread.ApartmentState -ne [System.Threading.ApartmentState]::STA) {
    $relaunch = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Sta", "-File", $PSCommandPath, "-Manifest", $Manifest)
    if ($All) { $relaunch += "-All" }
    if ($SdkRoot) { $relaunch += @("-SdkRoot", $SdkRoot) }
    if ($SelfTest) {
        $relaunch += "-SelfTest"
        & powershell.exe @relaunch
        exit $LASTEXITCODE
    }
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList $relaunch
    exit 0
}

# Resolve manifest, pasted.json, and SDK root in PowerShell before entering pure C# WinForms
$manifestPath = (Resolve-Path -LiteralPath $Manifest).Path
$baseDir = Split-Path -Parent $manifestPath
$manifestObj = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json

$pastedMap = @{}
$pastedPath = Join-Path $baseDir "pasted.json"
if (Test-Path -LiteralPath $pastedPath) {
    try {
        $pastedObj = Get-Content -LiteralPath $pastedPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($prop in $pastedObj.PSObject.Properties) {
            $pastedMap[$prop.Name] = $prop.Value
        }
    } catch {}
}

function Resolve-SdkRoot {
    param([string]$Hint, [string]$ManifestSdk, [string]$StartDir)
    $candidates = @()
    if ($Hint) { $candidates += $Hint }
    if ($ManifestSdk) { $candidates += $ManifestSdk }
    $cur = $StartDir
    for ($i = 0; $i -lt 8; $i++) {
        if (-not $cur) { break }
        $candidates += $cur
        $parent = Split-Path -Parent $cur
        if ($parent -eq $cur) { break }
        $cur = $parent
    }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path -LiteralPath (Join-Path $c "Stalker2\Stalker2.uproject"))) {
            return $c
        }
    }
    return ""
}

$manifestSdk = if ($manifestObj.PSObject.Properties["sdk_root"]) { [string]$manifestObj.sdk_root } else { "" }
$resolvedSdk = Resolve-SdkRoot -Hint $SdkRoot -ManifestSdk $manifestSdk -StartDir $baseDir

$dockTitle = if ($manifestObj.PSObject.Properties["title"] -and $manifestObj.title) { [string]$manifestObj.title } else { "STALKER 2 Blueprint Paste Dock" }
$closeEditor = if ($manifestObj.PSObject.Properties["close_editor_when_done"]) { [bool]$manifestObj.close_editor_when_done } else { $true }

$csharpCode = @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

namespace S2PasteDock {
    internal static class NativeDpi {
        [DllImport("user32.dll")]
        internal static extern bool SetProcessDPIAware();
    }

    public sealed class DockItem {
        public int Index;
        public string Id;
        public string Blueprint;
        public string AssetPath;
        public string GraphTab;
        public string ClearMode;
        public string ClearHint;
        public string WiresHint;
        public string ExpectedCompile;
        public int Nodes;
        public string FileFull;
        public string CutMapFull;
        public string Digest;
        public bool Changed;
        public string[] Steps;
    }

    public sealed class DockForm : Form {
        private readonly List<DockItem> _items;
        private readonly string _sdkRoot;
        private readonly bool _selfTest;

        private readonly Color _cBg = Color.FromArgb(24, 26, 32);
        private readonly Color _cHeader = Color.FromArgb(31, 34, 42);
        private readonly Color _cCard = Color.FromArgb(36, 40, 50);
        private readonly Color _cCardDone = Color.FromArgb(30, 44, 38);
        private readonly Color _cCardSkip = Color.FromArgb(30, 32, 38);
        private readonly Color _cBorder = Color.FromArgb(56, 62, 76);
        private readonly Color _cText = Color.FromArgb(236, 240, 246);
        private readonly Color _cMuted = Color.FromArgb(156, 166, 184);
        private readonly Color _cPrimary = Color.FromArgb(37, 99, 235);
        private readonly Color _cGreen = Color.FromArgb(22, 163, 74);
        private readonly Color _cBlue = Color.FromArgb(14, 116, 144);
        private readonly Color _cAmber = Color.FromArgb(180, 83, 9);
        private readonly Color _cBtnSec = Color.FromArgb(52, 58, 72);
        private readonly Color _cOkText = Color.FromArgb(134, 239, 172);
        private readonly Color _cWarnText = Color.FromArgb(252, 211, 77);
        private readonly Color _cErrText = Color.FromArgb(248, 113, 113);

        private readonly Label _lblProg;
        private readonly Label _lblStatus;
        private readonly Button _btnBridge;
        private readonly CheckBox _chkPin;

        private readonly List<Button> _openButtons = new List<Button>();
        private readonly List<CheckBox> _checkBoxes = new List<CheckBox>();
        private readonly List<Button> _copyButtons = new List<Button>();
        private readonly int _activeTotal;

        private bool _bridgeOnline;
        public string SelfTestJson = "{\"ok\":false,\"detail\":\"did not run\"}";
        public bool SelfTestOk = false;

        public DockForm(string title, bool closeEditorWhenDone, string sdkRoot, List<DockItem> items, bool selfTest) {
            _sdkRoot = sdkRoot ?? "";
            _items = items ?? new List<DockItem>();
            _selfTest = selfTest;

            foreach (var it in _items) {
                if (it.Changed) _activeTotal++;
            }

            var fontTitle = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            var fontCard = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            var fontBody = new Font("Segoe UI", 8.5f, FontStyle.Regular);
            var fontBadge = new Font("Segoe UI", 7.8f, FontStyle.Bold);
            var fontBtn = new Font("Segoe UI", 8.8f, FontStyle.Bold);

            Text = title;
            TopMost = true;
            BackColor = _cBg;
            ForeColor = _cText;
            StartPosition = FormStartPosition.Manual;
            MinimumSize = new Size(560, 320);

            var workArea = Screen.PrimaryScreen.WorkingArea;
            int dockW = 640;
            int targetH = Math.Min((int)(workArea.Height * 0.82), Math.Max(360, 175 + (_items.Count * 168)));
            Size = new Size(dockW, targetH);
            Location = new Point(workArea.Right - dockW - 18, workArea.Top + 28);

            // Header
            var header = new Panel {
                Dock = DockStyle.Top,
                Height = 76,
                BackColor = _cHeader,
                Padding = new Padding(12, 8, 12, 8)
            };
            Controls.Add(header);

            header.Controls.Add(new Label {
                Text = title,
                Font = fontTitle,
                ForeColor = _cText,
                AutoSize = true,
                Location = new Point(12, 8)
            });

            _lblProg = new Label {
                Font = fontBody,
                ForeColor = _cMuted,
                AutoSize = true,
                Location = new Point(12, 30)
            };
            header.Controls.Add(_lblProg);

            string closeHint = closeEditorWhenDone
                ? "When finished: Compile -> Ctrl+Shift+S -> Close Zone Kit -> reply 'done'"
                : "When finished: Compile -> Ctrl+Shift+S -> Keep Zone Kit open -> reply 'done'";
            header.Controls.Add(new Label {
                Text = closeHint,
                Font = fontBadge,
                ForeColor = Color.FromArgb(147, 197, 253),
                AutoSize = true,
                Location = new Point(12, 51)
            });

            _chkPin = new CheckBox {
                Text = "Always on top",
                Checked = true,
                Font = fontBody,
                ForeColor = _cText,
                AutoSize = true,
                Anchor = AnchorStyles.Top | AnchorStyles.Right,
                Location = new Point(dockW - 122, 8)
            };
            _chkPin.CheckedChanged += (s, e) => {
                try { TopMost = _chkPin.Checked; } catch (Exception ex) { SetStatus("Pin error: " + ex.Message, _cErrText); }
            };
            header.Controls.Add(_chkPin);

            _btnBridge = new Button {
                FlatStyle = FlatStyle.Flat,
                Font = fontBadge,
                Size = new Size(138, 24),
                Anchor = AnchorStyles.Top | AnchorStyles.Right,
                Location = new Point(dockW - 152, 35)
            };
            _btnBridge.FlatAppearance.BorderColor = _cBorder;
            _btnBridge.Click += (s, e) => {
                try {
                    UpdateBridgeState();
                    if (_bridgeOnline) {
                        SetStatus("Editor Bridge :18777 is ONLINE. 'Open BP' buttons are live.", _cOkText);
                    } else {
                        SetStatus("Editor Bridge :18777 is offline (open Zone Kit GUI to enable 'Open BP').", _cMuted);
                    }
                } catch (Exception ex) {
                    SetStatus("Bridge check error: " + ex.Message, _cErrText);
                }
            };
            header.Controls.Add(_btnBridge);

            // Footer
            var footer = new Panel {
                Dock = DockStyle.Bottom,
                Height = 42,
                BackColor = _cHeader
            };
            Controls.Add(footer);

            _lblStatus = new Label {
                Text = "Ready. Click 'Copy Nodes' on step 1, then paste in Zone Kit (Ctrl+V).",
                Font = fontBody,
                ForeColor = _cMuted,
                AutoEllipsis = true,
                Location = new Point(12, 12),
                Size = new Size(dockW - 118, 20),
                Anchor = AnchorStyles.Left | AnchorStyles.Right
            };
            footer.Controls.Add(_lblStatus);

            var btnClose = new Button {
                Text = "Close",
                FlatStyle = FlatStyle.Flat,
                BackColor = _cBtnSec,
                ForeColor = _cText,
                Font = fontBody,
                Size = new Size(76, 26),
                Anchor = AnchorStyles.Right,
                Location = new Point(dockW - 94, 8)
            };
            btnClose.FlatAppearance.BorderColor = _cBorder;
            btnClose.Click += (s, e) => Close();
            footer.Controls.Add(btnClose);

            // Scrollable cards panel
            var scroll = new Panel {
                Dock = DockStyle.Fill,
                AutoScroll = true,
                BackColor = _cBg,
                Padding = new Padding(12, 10, 12, 10)
            };
            Controls.Add(scroll);
            scroll.BringToFront();

            // Order changed first, then unchanged
            var ordered = new List<DockItem>();
            foreach (var it in _items) if (it.Changed) ordered.Add(it);
            foreach (var it in _items) if (!it.Changed) ordered.Add(it);

            int yCursor = 10;
            int cardW = dockW - 46;

            foreach (var row in ordered) {
                var r = row;
                string[] stepLines = (r.Steps != null && r.Steps.Length > 0)
                    ? r.Steps
                    : new[] { r.ClearHint ?? "Press Ctrl+A, then Delete" };

                int wrappedLines = 0;
                foreach (var sl in stepLines) {
                    int len = string.IsNullOrEmpty(sl) ? 1 : sl.Length;
                    wrappedLines += Math.Max(1, (int)Math.Ceiling(len / 72.0));
                }
                int stepsHeight = Math.Max(36, (wrappedLines * 18) + 10);
                int cardH = 92 + stepsHeight;

                var card = new Panel {
                    Location = new Point(10, yCursor),
                    Size = new Size(cardW, cardH),
                    BackColor = r.Changed ? _cCard : _cCardSkip,
                    BorderStyle = BorderStyle.FixedSingle,
                    Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
                };

                var chk = new CheckBox {
                    Location = new Point(10, 11),
                    Size = new Size(20, 20),
                    Enabled = r.Changed
                };
                if (r.Changed) {
                    _checkBoxes.Add(chk);
                    chk.CheckedChanged += (s, e) => {
                        card.BackColor = chk.Checked ? _cCardDone : _cCard;
                        UpdateProgressText();
                    };
                }
                card.Controls.Add(chk);

                var badge = new Label {
                    Font = fontBadge,
                    ForeColor = Color.White,
                    TextAlign = ContentAlignment.MiddleCenter,
                    Location = new Point(34, 10),
                    Size = new Size(78, 20)
                };
                if (!r.Changed) {
                    badge.Text = "UNCHANGED";
                    badge.BackColor = _cBtnSec;
                    badge.ForeColor = _cMuted;
                } else if (string.Equals(r.ClearMode, "FUNCTION_BODY", StringComparison.OrdinalIgnoreCase)) {
                    badge.Text = "FUNCTION";
                    badge.BackColor = _cBlue;
                } else if (string.Equals(r.ClearMode, "MARQUEE", StringComparison.OrdinalIgnoreCase)) {
                    badge.Text = "MARQUEE";
                    badge.BackColor = _cAmber;
                } else {
                    badge.Text = "CTRL+A";
                    badge.BackColor = _cGreen;
                }
                card.Controls.Add(badge);

                card.Controls.Add(new Label {
                    Text = string.Format("{0}. {1}  [{2}]", r.Index, r.Blueprint, r.GraphTab),
                    Font = fontCard,
                    ForeColor = r.Changed ? _cText : _cMuted,
                    AutoSize = true,
                    Location = new Point(120, 11)
                });

                string nodeStr = r.Nodes > 0 ? (r.Nodes + " objs | ") : "";
                card.Controls.Add(new Label {
                    Text = string.Format("{0}{1} | Compile: {2}", nodeStr, r.WiresHint, r.ExpectedCompile),
                    Font = fontBody,
                    ForeColor = _cMuted,
                    AutoSize = true,
                    Location = new Point(34, 34)
                });

                int btnX = 34;
                var btnCopy = new Button {
                    Text = r.Changed ? "Copy Nodes" : "Copy Anyway",
                    FlatStyle = FlatStyle.Flat,
                    BackColor = r.Changed ? _cPrimary : _cBtnSec,
                    ForeColor = Color.White,
                    Font = fontBtn,
                    Size = new Size(124, 28),
                    Location = new Point(btnX, 55),
                    Tag = r
                };
                btnCopy.FlatAppearance.BorderSize = 0;
                btnCopy.Click += (s, e) => {
                    try {
                        if (string.IsNullOrEmpty(r.FileFull) || !File.Exists(r.FileFull)) {
                            SetStatus("ERROR: Missing T3D file " + r.FileFull, _cErrText);
                            return;
                        }
                        string payload = File.ReadAllText(r.FileFull, Encoding.UTF8);
                        Clipboard.SetDataObject(payload, true, 10, 50);
                        btnCopy.Text = "Copied \u2713";
                        btnCopy.BackColor = _cGreen;
                        if (chk.Enabled) chk.Checked = true;
                        SetStatus(string.Format("Copied {0} [{1}] ({2:N0} chars) -> switch to Zone Kit & press Ctrl+V.", r.Blueprint, r.GraphTab, payload.Length), _cOkText);
                    } catch (Exception ex) {
                        SetStatus("Clipboard copy failed: " + ex.Message, _cErrText);
                    }
                };
                card.Controls.Add(btnCopy);
                _copyButtons.Add(btnCopy);
                btnX += 132;

                if (!string.IsNullOrEmpty(r.AssetPath)) {
                    var btnOpen = new Button {
                        Text = "Open BP",
                        FlatStyle = FlatStyle.Flat,
                        BackColor = _cBtnSec,
                        ForeColor = _cText,
                        Font = fontBody,
                        Size = new Size(86, 28),
                        Location = new Point(btnX, 55)
                    };
                    btnOpen.FlatAppearance.BorderColor = _cBorder;
                    btnOpen.Click += (s, e) => {
                        try {
                            if (!TestBridgeOnline()) {
                                UpdateBridgeState();
                                Clipboard.SetDataObject(r.AssetPath, true, 10, 50);
                                SetStatus("Bridge offline; copied asset path '" + r.AssetPath + "' for Content Browser search.", _cWarnText);
                                return;
                            }
                            UpdateBridgeState();
                            string msg;
                            bool ok = OpenAssetInEditor(r.AssetPath, out msg);
                            SetStatus(msg, ok ? _cOkText : _cErrText);
                        } catch (Exception ex) {
                            SetStatus("Open BP failed: " + ex.Message, _cErrText);
                        }
                    };
                    card.Controls.Add(btnOpen);
                    _openButtons.Add(btnOpen);
                    btnX += 94;
                }

                if (!string.IsNullOrEmpty(r.CutMapFull) && File.Exists(r.CutMapFull)) {
                    var btnMap = new Button {
                        Text = "Cut Map",
                        FlatStyle = FlatStyle.Flat,
                        BackColor = Color.FromArgb(72, 46, 22),
                        ForeColor = Color.FromArgb(253, 224, 71),
                        Font = fontBody,
                        Size = new Size(82, 28),
                        Location = new Point(btnX, 55)
                    };
                    btnMap.FlatAppearance.BorderColor = _cAmber;
                    btnMap.Click += (s, e) => {
                        try {
                            Process.Start(new ProcessStartInfo(r.CutMapFull) { UseShellExecute = true });
                            SetStatus("Opened SVG Cut Map: " + Path.GetFileName(r.CutMapFull), Color.FromArgb(253, 224, 71));
                        } catch (Exception ex) {
                            SetStatus("Could not open Cut Map: " + ex.Message, _cErrText);
                        }
                    };
                    card.Controls.Add(btnMap);
                    btnX += 90;
                }

                card.Controls.Add(new Label {
                    Text = string.Join(Environment.NewLine, stepLines),
                    Font = fontBody,
                    ForeColor = r.Changed ? Color.FromArgb(209, 216, 228) : _cMuted,
                    Location = new Point(34, 88),
                    Size = new Size(cardW - 48, stepsHeight),
                    Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
                });

                scroll.Controls.Add(card);
                yCursor += cardH + 10;
            }

            UpdateBridgeState();
            UpdateProgressText();

            if (_selfTest) {
                var timer = new Timer { Interval = 350 };
                timer.Tick += (s, e) => {
                    timer.Stop();
                    RunSelfTest();
                    Close();
                };
                Shown += (s, e) => timer.Start();
            }
        }

        private void SetStatus(string text, Color color) {
            _lblStatus.Text = text;
            _lblStatus.ForeColor = color;
        }

        private void UpdateProgressText() {
            int done = 0;
            foreach (var cb in _checkBoxes) {
                if (cb.Checked) done++;
            }
            _lblProg.Text = string.Format("Progress: {0} / {1} changed target(s) pasted  (Total in manifest: {2})", done, _activeTotal, _items.Count);
        }

        private int GetBridgePort() {
            string raw = Environment.GetEnvironmentVariable("S2_BRIDGE_PORT") ?? "";
            int p;
            if (int.TryParse(raw.Trim(), out p) && p > 0 && p <= 65535) return p;
            return 18777;
        }

        private string GetBridgeToken() {
            string envTok = Environment.GetEnvironmentVariable("S2_BRIDGE_TOKEN_FILE") ?? "";
            var candidates = new List<string>();
            if (!string.IsNullOrEmpty(envTok)) candidates.Add(envTok);
            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(localApp)) {
                candidates.Add(Path.Combine(localApp, @"Stalker2\Saved\s2_editor_bridge.token"));
            }
            foreach (var tokFile in candidates) {
                if (File.Exists(tokFile)) {
                    string val = File.ReadAllText(tokFile, Encoding.UTF8).Trim();
                    if (!string.IsNullOrEmpty(val)) return val;
                }
            }
            return "";
        }

        private bool TestBridgeOnline() {
            try {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + GetBridgePort() + "/ping");
                req.Method = "GET";
                req.Timeout = 350;
                req.ReadWriteTimeout = 350;
                req.Proxy = null;
                using (var resp = req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream())) {
                    string body = sr.ReadToEnd();
                    return body.Contains("\"online\"");
                }
            } catch {
                return false;
            }
        }

        private bool OpenAssetInEditor(string assetPath, out string message) {
            string tok = GetBridgeToken();
            if (string.IsNullOrEmpty(tok)) {
                message = "No editor bridge token found (start editor_bridge.start_bridge() in Zone Kit first).";
                return false;
            }
            try {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + GetBridgePort() + "/");
                req.Method = "POST";
                req.ContentType = "application/json";
                req.Timeout = 5000;
                req.Proxy = null;
                req.Headers.Add("X-S2-Bridge-Token", tok);
                req.Headers.Add("Authorization", "Bearer " + tok);
                var ser = new JavaScriptSerializer();
                string json = ser.Serialize(new Dictionary<string, object> {
                    { "action", "open_asset_editor" },
                    { "asset", assetPath },
                    { "timeout", 15 }
                });
                byte[] bytes = Encoding.UTF8.GetBytes(json);
                req.ContentLength = bytes.Length;
                using (var st = req.GetRequestStream()) st.Write(bytes, 0, bytes.Length);
                using (var resp = req.GetResponse())
                using (var sr = new StreamReader(resp.GetResponseStream())) {
                    sr.ReadToEnd();
                }
                message = "Opened in Zone Kit: " + assetPath;
                return true;
            } catch (Exception ex) {
                message = "Bridge call failed: " + ex.Message;
                return false;
            }
        }

        private void UpdateBridgeState() {
            _bridgeOnline = TestBridgeOnline();
            if (_bridgeOnline) {
                _btnBridge.Text = "Bridge :18777 ON";
                _btnBridge.BackColor = _cGreen;
                _btnBridge.ForeColor = Color.White;
            } else {
                _btnBridge.Text = "Bridge :18777 OFF";
                _btnBridge.BackColor = _cBtnSec;
                _btnBridge.ForeColor = _cMuted;
            }
            foreach (var ob in _openButtons) {
                if (_bridgeOnline) {
                    ob.BackColor = Color.FromArgb(49, 76, 118);
                    ob.ForeColor = _cText;
                } else {
                    ob.BackColor = _cBtnSec;
                    ob.ForeColor = _cMuted;
                }
            }
        }

        private void RunSelfTest() {
            var ser = new JavaScriptSerializer();
            try {
                string origClip = "";
                try { if (Clipboard.ContainsText()) origClip = Clipboard.GetText(); } catch {}

                if (_copyButtons.Count < 1) throw new Exception("No Copy buttons rendered.");
                _btnBridge.PerformClick();
                var firstBtn = _copyButtons[0];
                var row = (DockItem)firstBtn.Tag;
                string expected = File.ReadAllText(row.FileFull, Encoding.UTF8);
                firstBtn.PerformClick();
                string actual = Clipboard.GetText();

                if (!string.IsNullOrEmpty(origClip)) {
                    try { Clipboard.SetDataObject(origClip, true, 5, 40); } catch {}
                }
                if (actual != expected) {
                    throw new Exception(string.Format("Clipboard mismatch: expected {0} chars, got {1}.", expected.Length, actual.Length));
                }
                if (!TopMost) throw new Exception("Form TopMost was not enabled.");

                SelfTestOk = true;
                SelfTestJson = ser.Serialize(new Dictionary<string, object> {
                    { "ok", true },
                    { "cards", _items.Count },
                    { "topMost", TopMost },
                    { "size", Width + "x" + Height },
                    { "copiedLen", actual.Length },
                    { "bridgeOn", _bridgeOnline },
                    { "runtime", "pure_csharp_winforms" }
                });
            } catch (Exception ex) {
                SelfTestOk = false;
                SelfTestJson = ser.Serialize(new Dictionary<string, object> {
                    { "ok", false },
                    { "detail", ex.Message }
                });
            }
        }

        public static DockForm RunApp(string title, bool closeEditorWhenDone, string sdkRoot, List<DockItem> items, bool selfTest) {
            try { NativeDpi.SetProcessDPIAware(); } catch {}
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            DockForm form = null;
            Application.ThreadException += (s, e) => {
                try {
                    if (form != null && !form.IsDisposed) {
                        form.SetStatus("UI warning: " + e.Exception.Message, Color.FromArgb(248, 113, 113));
                    }
                } catch {}
            };
            form = new DockForm(title, closeEditorWhenDone, sdkRoot, items, selfTest);
            Application.Run(form);
            return form;
        }
    }
}
'@

Add-Type -TypeDefinition $csharpCode -ReferencedAssemblies @(
    "System.Windows.Forms",
    "System.Drawing",
    "System.Web.Extensions"
)

# Build typed List<DockItem> for C# WinForms
$dockItems = New-Object 'System.Collections.Generic.List[S2PasteDock.DockItem]'
$idx = 0
foreach ($it in @($manifestObj.items)) {
    $idx++
    $id = if ($it.PSObject.Properties["id"] -and $it.id) { [string]$it.id } else { "item_$idx" }
    $fileRel = [string]$it.file
    $fileFull = Join-Path $baseDir $fileRel
    $digest = if ($it.PSObject.Properties["digest"] -and $it.digest) { [string]$it.digest } else { "" }
    $oldDigest = ""
    if ($pastedMap.ContainsKey($id)) {
        $oldEntry = $pastedMap[$id]
        if ($oldEntry -is [string]) { $oldDigest = $oldEntry }
        elseif ($oldEntry -and $oldEntry.PSObject.Properties["digest"]) { $oldDigest = [string]$oldEntry.digest }
    }
    $changed = $All.IsPresent -or (-not $digest) -or ($digest -ne $oldDigest)
    $cutMapRel = if ($it.PSObject.Properties["cut_map"] -and $it.cut_map) { [string]$it.cut_map } else { "" }
    $cutMapFull = if ($cutMapRel) { Join-Path $baseDir $cutMapRel } else { "" }
    $stepsList = New-Object 'System.Collections.Generic.List[string]'
    if ($it.PSObject.Properties["steps"] -and $it.steps) {
        foreach ($st in @($it.steps)) { [void]$stepsList.Add([string]$st) }
    }

    $di = New-Object S2PasteDock.DockItem
    $di.Index           = $idx
    $di.Id              = $id
    $di.Blueprint       = if ($it.PSObject.Properties["blueprint"]) { [string]$it.blueprint } else { $id }
    $di.AssetPath       = if ($it.PSObject.Properties["asset_path"]) { [string]$it.asset_path } else { "" }
    $di.GraphTab        = if ($it.PSObject.Properties["graph_tab"] -and $it.graph_tab) { [string]$it.graph_tab } else { "EventGraph" }
    $di.ClearMode       = if ($it.PSObject.Properties["clear_mode"] -and $it.clear_mode) { ([string]$it.clear_mode).ToUpper() } else { "CTRL_A" }
    $di.ClearHint       = if ($it.PSObject.Properties["clear_hint"]) { [string]$it.clear_hint } else { "Press Ctrl+A, then Delete" }
    $di.WiresHint       = if ($it.PSObject.Properties["wires_hint"]) { [string]$it.wires_hint } else { "0 wires" }
    $di.ExpectedCompile = if ($it.PSObject.Properties["expected_compile"]) { [string]$it.expected_compile } else { "0 errors, 0 warnings" }
    $di.Nodes           = if ($it.PSObject.Properties["nodes"]) { [int]$it.nodes } else { 0 }
    $di.FileFull        = $fileFull
    $di.CutMapFull      = $cutMapFull
    $di.Digest          = $digest
    $di.Changed         = $changed
    $di.Steps           = $stepsList.ToArray()
    [void]$dockItems.Add($di)
}

$form = [S2PasteDock.DockForm]::RunApp($dockTitle, $closeEditor, $resolvedSdk, $dockItems, $SelfTest.IsPresent)

if ($SelfTest) {
    Write-Output "SELFTEST_RESULT=$($form.SelfTestJson)"
    if (-not $form.SelfTestOk) { exit 1 }
    exit 0
}
