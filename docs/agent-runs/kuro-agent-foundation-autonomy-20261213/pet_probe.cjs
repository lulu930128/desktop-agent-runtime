// Electron harness. No desktop capture, no production userData, no shared IPC.
const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow } = require("electron");
const root = path.resolve(__dirname, "../../..");
const work = fs.realpathSync(process.env.KURO_PROBE_DIR);
if (path.dirname(work) !== path.join(root, ".tmp", "kuro-autonomy") ||
    !/^session-\d+$/.test(path.basename(work))) throw Error("unexpected probe path");
const profile = path.join(work, "pet");
fs.mkdirSync(profile, { recursive: true });
const stateFile = path.join(profile, "pet-shell-state.json");
if (!fs.existsSync(stateFile)) fs.writeFileSync(stateFile, JSON.stringify({
  playback: { volume: 10, restore: 10 },
  ...(process.env.KURO_PROBE_SMALL === "1" ? {petAnchor: {x: 4760, y: 1330}, petZoomScale: .28, forceIgnoreMouse: true}
    : {petAnchor: {x: 450, y: 930}, petZoomScale: .85})
}));
app.setPath("userData", profile);
app.setPath("sessionData", profile);
require(path.join(root, "pet-electron/src/main.js"));
const seen = new Set();
const allowed = new Set(JSON.parse(process.env.KURO_PRESENTATIONS).map(b => b.presentation.confUid));
const check = setInterval(async () => {
  if (fs.existsSync(path.join(work, "close"))) { clearInterval(check); app.quit(); return; }
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isVisible() || seen.has(win.id)) continue;
    const info = await win.webContents.executeJavaScript(
      "window.__kuroLive2DInspector?.getSnapshot()?.ready && window.__kuroPetPlayback?.()?.confUid"
    ).catch(() => null);
    if (!allowed.has(info) || seen.has(win.id)) continue;
    seen.add(win.id);
    fs.appendFileSync(path.join(work, "windows.jsonl"), JSON.stringify({
      actor: info, id: win.id, visible: win.isVisible(), renderer: win.webContents.getOSProcessId()
    }) + "\n");
  }
}, 250);
setTimeout(() => app.quit(), 420000).unref();
