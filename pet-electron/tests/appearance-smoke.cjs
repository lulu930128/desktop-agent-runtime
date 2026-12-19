// Run with the project's Electron and a disposable --user-data-dir. Real hidden
// windows, preload, IPC, fleet and control server. No backend, models or audio.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createRequire } = require("node:module");
const { once } = require("node:events");
const { app, BrowserWindow, screen } = require("electron");
const { loadState, saveState } = require("../src/state");
const { startFleet } = require("../src/main-process/pet-fleet");
const { startControlServer } = require("../src/main-process/control-server");

const directory = fs.mkdtempSync(path.join(app.getPath("temp"), "pet-appearance-test-"));
app.setPath("userData", directory);
const page = path.join(directory, "fixture.html");
fs.writeFileSync(page, `<!doctype html><script>
const cfg = window.kuroPetElectron.getInitialConfig();
window.__kuroPetRendererState = {};
window.__kuroPetPlayback = () => ({...cfg.playback, confUid:cfg.presentation.confUid});
const view = {ready:true, modelUrl:cfg.presentation.modelUrl, transformRevision:cfg.petTransformRevision,
  zoomScale:cfg.zoomScale, anchorScreenPoint:cfg.petAnchor};
window.__kuroLive2DInspector = {getSnapshot:()=>view};
window.kuroPetElectron.onCommand(p => {
  if (p.type === "pet-transform-set" && !window.hold)
    Object.assign(view, {transformRevision:p.transformRevision, zoomScale:p.zoomScale, anchorScreenPoint:p.petAnchor});
});
</script>`);

async function fixture() {
  const windows = [], loads = [];
  function HiddenWindow(options) {
    const win = new BrowserWindow({ ...options, show: false });
    win.webContents.on("console-message", (_, level, message) => { if (level === 3) console.error(message); });
    windows.push(win);
    win.showInactive = () => assert.fail("unexpected show");
    win.loadFile = () => {
      const loaded = BrowserWindow.prototype.loadFile.call(win, page);
      loads.push(loaded);
      return loaded;
    };
    return win;
  }
  // Load the actual per-window owner without starting the application singleton.
  const entry = path.resolve(__dirname, "../src/main.js");
  const realRequire = createRequire(entry);
  const makePet = vm.compileFunction(fs.readFileSync(entry, "utf8") + "\nreturn makePet;",
    ["require", "__dirname", "process"], { filename: entry })(name => {
    if (name === "electron") return { BrowserWindow: HiddenWindow, screen,
      protocol: { registerSchemesAsPrivileged() {} },
      app: { setName() {}, setAppUserModelId() {}, requestSingleInstanceLock: () => false, quit() {} } };
    if (name === "./main-process/boot-inputs") return { bootInputs: () => ({}) };
    if (name === "./main-process/pet-logger") return { createPetLogger: () => (event, data) => {
      if (event.includes("failed")) console.error(event, data);
    } };
    return realRequire(name);
  }, path.dirname(entry), { platform: process.platform, pid: process.pid, env: { KURO_PET_INSTANCE_ID: "fixture" } });
  const bindings = ["alpha", "beta"].map(id => ({ id, revision: "1234567890abcdef", voice: id,
    presentation: { confUid: id, modelUrl: "kuro-model://local/" + id } }));
  const log = (event, info) => { if (event.endsWith("error") || event.endsWith("unavailable")) throw Error(event + JSON.stringify(info)); };
  const fleet = startFleet({ bindings, directory, makePet, log, area: screen.getPrimaryDisplay().workArea });
  assert.equal(windows.length, 2);
  await Promise.all(loads);
  const server = startControlServer({ host: "127.0.0.1", port: 0, resolveAgent: fleet.resolve, agentSummary: fleet.summary, log });
  await once(server, "listening");
  const url = "http://127.0.0.1:" + server.address().port;
  const status = async (actor = "beta") => (await fetch(url + "/status?agent_id=" + actor)).json();
  const before = await status();
  const post = async patch => (await fetch(url + "/command", { method: "POST", body: JSON.stringify({
    action: "set-appearance", agentId: before.agentId, expectedPresentation: before.presentationInstance,
    expectedInstanceId: before.instanceId, ...patch }) })).json();
  return { windows, status, post, before, async close() {
    await new Promise(resolve => { server.close(resolve); server.closeAllConnections(); });
    fleet.each(pet => pet.shutdown());
    for (const win of windows) { assert.equal(win.isVisible(), false); win.destroy(); }
  } };
}

async function run() {
  const file = id => path.join(directory, "pets", id, "1234567890abcdef.json");
  for (const id of ["alpha", "beta"]) saveState(file(id), {
    hidden: true, petAnchor: { x: 101, y: 202 }, petGameMode: true, forceIgnoreMouse: true,
    previousPlacement: { anchor: { x: 10, y: 20 }, zoomScale: 1.5 }
  });
  const first = await fixture();
  const { before, status, post, windows } = first;
  const other = await status("alpha");
  const saved = fs.readFileSync(file("alpha"));
  assert.equal(before.appearance.scale, 100);
  assert.equal(before.appearance.x, 101);
  assert.equal("transform" in before.renderer, false);
  const evaluate = code => windows[1].webContents.executeJavaScript(code);
  await evaluate("window.kuroPetElectron.updateComponentHover('live2d-model', true); window.kuroPetElectron.startWindowDrag(0,0)");
  assert.equal((await post({ x: 50, opacity: 20 })).result.error, "pet-interaction-active");
  await evaluate("window.kuroPetElectron.endWindowDrag()");
  assert.equal((await post({ agentId: "alpha", opacity: 0 })).ok, false);
  assert.equal((await post({ x: 5, scale: 0, opacity: 0 })).ok, false);
  const blocked = file("beta") + "." + process.pid + ".tmp";
  fs.mkdirSync(blocked);
  assert.equal((await post({ x: 50, opacity: 20, alwaysOnTop: false })).ok, false);
  fs.rmdirSync(blocked);
  assert.deepEqual((await status()).appearance, before.appearance);
  const patch = { opacity: 70.5, alwaysOnTop: false, x: -320, y: 540, scale: 115 };
  const result = await post(patch);
  assert.equal(result.ok, true);
  const expected = { ...before.appearance, ...patch, requestedAlwaysOnTop: false };
  assert.deepEqual(result.actual.appearance, expected);
  windows[1].emit("restore");
  const read = await status();
  assert.deepEqual(read.appearance, expected);
  assert.deepEqual(read.agents.find(row => row.agentId === "beta").appearance, expected);
  assert.equal(read.petTransformRevision, before.petTransformRevision + 1);
  assert.equal(read.petFixedShellBoundsWriteCount, before.petFixedShellBoundsWriteCount);
  assert.equal(read.petMousePolicy.mode, "game-passthrough");
  assert.equal(read.forceIgnoreMouse, true);
  assert.deepEqual(read.renderer.playback, before.renderer.playback);
  assert.deepEqual((await status("alpha")).appearance, other.appearance);
  assert.deepEqual(fs.readFileSync(file("alpha")), saved);
  assert.equal((await post({ opacity: 0 })).actual.appearance.opacity, 0);
  assert.equal((await post({ y: 0 })).actual.appearance.x, -320);
  assert.equal((await status()).appearance.opacity, 0);
  await evaluate("window.hold = true");
  assert.equal((await post({ scale: 175 })).actual.appearance.scale, null);
  await evaluate("window.hold = false");
  assert.equal((await post({ scale: 115 })).actual.appearance.scale, 115);
  await evaluate("view.modelUrl = 'kuro-model://local/alpha'");
  assert.equal((await status()).appearance.x, null);
  await first.close();
  const second = await fixture();
  assert.notEqual(second.before.presentationInstance, before.presentationInstance);
  assert.equal((await second.post({ expectedPresentation: before.presentationInstance, x: 0 })).ok, false);
  assert.deepEqual(second.before.appearance, { ...expected, opacity: 0, y: 0,
    presentationInstance: second.before.presentationInstance });
  assert.deepEqual(loadState(file("beta")).previousPlacement, { anchor: { x: 10, y: 20 }, zoomScale: 1.5 });
  await second.post({ action: "set-game-mode", enabled: false });
  await second.post({ action: "set-force-ignore-mouse", enabled: false });
  await second.windows[1].webContents.executeJavaScript("window.kuroPetElectron.updateComponentHover('live2d-model', true)");
  assert.equal((await second.status()).petMousePolicy.ignoreMouseEvents, true);
  assert.equal((await second.post({ alwaysOnTop: true, opacity: 100 })).actual.appearance.alwaysOnTop, true);
  assert.equal((await second.status()).petMousePolicy.mode, "model-interactive");
  await second.close();
  console.log("PASS hidden Electron appearance, isolation, stale readback and restore");
}

app.on("window-all-closed", () => {});
setTimeout(() => app.exit(2), 20000).unref();
app.whenReady().then(run).then(() => app.exit(0), error => { console.error(error); app.exit(1); });
