// Hidden Electron on an isolated profile. Real preload, IPC, menu handlers,
// WebGL, presentation renderer and audio clock. No live model or backend.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createRequire } = require("node:module");
const { app, BrowserWindow, nativeImage, screen, session } = require("electron");
const { model } = require("./pet_3d_assets.cjs");
const { saveState } = require("../pet-electron/src/state");
const { createAvatarPicker } = require("../pet-electron/src/main-process/avatar-picker");
const { startFleet } = require("../pet-electron/src/main-process/pet-fleet");

const root = process.env.PROJECT_TEST_TEMP;
if (!root || path.dirname(path.resolve(root)) !== path.resolve(__dirname, "../temp")) throw Error("Use ProjectTestTemp");
const directory = fs.mkdtempSync(path.join(root, "3d-profile-"));
app.setPath("userData", directory);
app.setPath("sessionData", directory);
app.commandLine.appendSwitch("mute-audio");
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
app.commandLine.appendSwitch("disable-gpu-shader-disk-cache");
app.commandLine.appendSwitch("disable-background-timer-throttling");
app.commandLine.appendSwitch("disable-renderer-backgrounding");

const sleep = delay => new Promise(resolve => setTimeout(resolve, delay));
async function until(predicate, label, timeout = 20000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const value = await predicate();
    if (value) return value;
    await sleep(40);
  }
  throw Error("Timeout: " + label);
}

function tone() {
  const n = 48000;
  const bytes = Buffer.alloc(44 + n * 2);
  bytes.write("RIFF"); bytes.writeUInt32LE(bytes.length - 8, 4);
  bytes.write("WAVEfmt ", 8); bytes.writeUInt32LE(16, 16);
  bytes.writeUInt16LE(1, 20); bytes.writeUInt16LE(1, 22);
  bytes.writeUInt32LE(16000, 24); bytes.writeUInt32LE(32000, 28);
  bytes.writeUInt16LE(2, 32); bytes.writeUInt16LE(16, 34);
  bytes.write("data", 36); bytes.writeUInt32LE(n * 2, 40);
  for (let i = 0; i < n; i++) bytes.writeInt16LE(Math.round((i % 12400 < 3600 ? 0 : 12000) * Math.sin(.087 * i)), 44 + i * 2);
  return bytes.toString("base64");
}

const blocked = [], warnings = [], errors = [];
let win, menu, selectedFile, fleet, cursor;
let motionMenu;
const evaluate = js => win.webContents.executeJavaScript(js, true);
const snapshot = () => evaluate("window.__kuroLive2DInspector?.getSnapshot()");
const stage = async () => (await snapshot())?.avatar;
const send = message => win.webContents.send("pet-command", message);
const graphics = [], captures = [];

function identifyStage() {
  // Query the model's existing context. No extra canvas, device name, vendor
  // string, device ID or driver version is sent back from the renderer.
  const gl = document.querySelector(".avatar-stage")?.getContext("webgl2");
  if (!gl || gl.isContextLost()) return null;
  const debug = gl.getExtension("WEBGL_debug_renderer_info");
  const renderer = debug ? String(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL)) : "";
  const adapter = /swiftshader/i.test(renderer) ? "swiftshader"
    : /software|llvmpipe|softpipe|warp|basic render driver/i.test(renderer) ? "software"
    : /nvidia|geforce|quadro|intel|radeon|\bamd\b|apple|adreno|mali/i.test(renderer) ? "hardware" : "unknown";
  const backend = /direct3d11|d3d11/i.test(renderer) ? "D3D11"
    : /direct3d12|d3d12/i.test(renderer) ? "D3D12"
    : /vulkan/i.test(renderer) ? "Vulkan"
    : /metal/i.test(renderer) ? "Metal"
    : /opengl/i.test(renderer) ? "OpenGL" : "unknown";
  return { adapter, backend, alpha: gl.getContextAttributes().alpha,
    webgl2: gl instanceof WebGL2RenderingContext };
}

async function probeStage(asset) {
  const context = await evaluate("(" + identifyStage.toString() + ")()");
  assert.ok(context?.webgl2 && context.alpha, "expected a live transparent WebGL 2 canvas");
  const feature = app.getGPUFeatureStatus().webgl2 || "unknown";
  // A GPU feature flag by itself does not prove hardware rendering. Conversely
  // the app can allow hardware while this particular context uses SwiftShader.
  const observed = context.adapter === "hardware" && !feature.startsWith("enabled")
    ? "unknown" : context.adapter;
  graphics.push({ asset, ...context, feature, observed });
}

function saveGraphics() {
  const requested = app.commandLine.getSwitchValue("use-angle") === "swiftshader"
    ? "forced-software" : "desktop-default";
  const modes = new Set(graphics.map(item => item.observed));
  const observed = modes.size === 1 ? graphics[0].observed : "mixed";
  const summary = { requested, observed, samples: graphics, captures, hidden: !win.isVisible(),
    muted: win.webContents.isAudioMuted(), attemptedExternalRequests: blocked.length,
    unexpectedRendererErrors: errors.length, expectedFormatRejections: warnings.length };
  fs.writeFileSync(path.join(root, "graphics.json"), JSON.stringify(summary, null, 2) + "\n");
  console.log("Graphics:", requested, observed);
}

async function open() {
  const page = path.join(root, "renderer-dist", "fixture.html");
  const source = fs.readFileSync(path.join(root, "renderer-dist", "index.html"), "utf8");
  fs.writeFileSync(page, source.replace("<head>", '<head><script>window.WebSocket=class extends EventTarget{ static OPEN=1; readyState=1; constructor(){super();window.socket=this;setTimeout(()=>this.dispatchEvent(new Event("open")),10)}send(){} close(){} };</script>'));
  session.defaultSession.webRequest.onBeforeRequest((details, reply) => {
    const allowed = /^(file|data|blob):/.test(details.url);
    if (!allowed) blocked.push(details.url.slice(0, 65));
    reply({ cancel: !allowed });
  });
  const directoryFor = id => path.join(directory, "pets", id);
  const id = "synthetic";
  const revision = "1234567890abcdef";
  const area = screen.getPrimaryDisplay().workArea;
  const anchor = { x: area.x + Math.round(area.width / 2), y: area.y + area.height - 30 };
  saveState(path.join(directoryFor(id), revision + ".json"), {
    hidden: true, petAnchor: anchor, petZoomScale: .77, forceIgnoreMouse: false
  });
  let request = null;
  const picker = createAvatarPicker({
    directory: path.join(directoryFor(id), "avatars"), send: value => { request = value; },
    warn: () => assert.fail("unexpected picker warning")
  });
  picker.menu().find(m => m.label?.includes("3D 預覽")).click();
  await picker.finish(request.ticket, true);
  const loads = [];
  function HiddenWindow(options) {
    win = new BrowserWindow({ ...options, show: false, alwaysOnTop: false });
    win.webContents.setAudioMuted(true);
    win.webContents.on("console-message", (_, level, message) => {
      if (level >= 2) console.log("[web]", level, message.slice(0, 240));
      if (level === 3) errors.push(message.slice(0, 120));
    });
    win.show = () => assert.fail("unexpected visible window");
    win.showInactive = () => {}; // Reset commands ask to show the actor. Always keep the fixture hidden.
    win.loadFile = () => {
      const loaded = BrowserWindow.prototype.loadFile.call(win, page);
      loads.push(loaded);
      return loaded;
    };
    return win;
  }
  const entry = path.resolve(__dirname, "../pet-electron/src/main.js");
  const actual = createRequire(entry);
  const makePet = vm.compileFunction(fs.readFileSync(entry, "utf8") + "\nreturn makePet;",
    ["require", "__dirname", "process"], { filename: entry })(name => {
    if (name === "electron") return {
      BrowserWindow: HiddenWindow,
      screen: new Proxy(screen, { get: (target, key) => key === "getCursorScreenPoint" ?
        () => cursor || ({ x: anchor.x, y: anchor.y - 360 }) : target[key] }),
      protocol: { registerSchemesAsPrivileged() {} },
      dialog: {
        showOpenDialog: async () => ({ filePaths: [selectedFile] }),
        showMessageBox: async (_, payload) => { warnings.push(payload.message); }
      },
      app: { setName() {}, setAppUserModelId() {}, requestSingleInstanceLock: () => false, quit() {} }
    };
    if (name === "./main-process/boot-inputs") return { bootInputs: () => ({}) };
    if (name === "./main-process/pet-logger") return { createPetLogger: () => (event, data) => {
      if (event === "avatar-unavailable" || event.includes("failed")) console.log(event, data);
    } };
    if (name === "./main-process/menus") return {
      createPetContextMenu(state, actions) {
        const built = actual(name).createPetContextMenu(state, actions);
        motionMenu = built.items.find(m => m.label === "VRM 動作")?.submenu;
        return { popup() { menu = built.items.find(m => m.label === "桌寵外觀")?.submenu; } };
      }
    };
    return actual(name);
  }, path.dirname(entry), { platform: process.platform, pid: process.pid, env: { KURO_PET_INSTANCE_ID: "3d-fixture" } });
  const bindings = [{ id, revision, voice: id, presentation: {
    confUid: id, confName: "fixture", modelUrl: "kuro-model://local/" + id, scaleWidth: 1.2
  } }];
  fleet = startFleet({ bindings, directory, makePet, log: (event, info) => { throw Error(event + JSON.stringify(info)); }, area });
  await Promise.all(loads);
  return fleet.resolve(id);
}

async function choose(label) {
  menu = null;
  await evaluate("window.kuroPetElectron.showContextMenu()");
  await until(() => menu, "native menu");
  const item = menu.items.find(m => m.label.includes(label));
  assert.ok(item?.enabled, label);
  item.click();
}

async function importModel(name, data) {
  selectedFile = path.join(directory, name);
  fs.writeFileSync(selectedFile, data);
  await choose("匯入");
}

async function capture(name) {
  // A file can be saved before the first post-placement frame reaches the
  // visible part of the fixed render surface. PNG byte length cannot tell
  // an all-transparent frame from actual geometry.
  let waitingForFrame = 0, emptyFrames = 0;
  await until(async () => {
    const frame = await evaluate('(()=>{const s=window.__kuroLive2DInspector.getSnapshot();return s.ready && s.modelScreenBounds ? document.querySelector(".avatar-stage").toDataURL("image/png") : null})()');
    if (!frame) { waitingForFrame++; return false; }
    const png = Buffer.from(frame.split(",")[1], "base64");
    const rgba = nativeImage.createFromBuffer(png).toBitmap();
    let visible = 0, transparent = 0;
    for (let i = 3; i < rgba.length; i += 4) {
      if (rgba[i] >= 20) visible++;
      if (rgba[i] === 0) transparent++;
    }
    if (visible < 64) { emptyFrames++; return false; }
    assert.ok(transparent > 64, "expected a transparent area");
    captures.push({ name, visible, transparent, waitingForFrame, emptyFrames });
    fs.writeFileSync(path.join(root, name + ".png"), png);
    return true;
  }, name + " visible pixels", 8000);
}

async function run() {
  const pet = await open();
  const status = () => pet.getShellStatus().avatar;
  await until(async () => (await snapshot())?.ready && status().kind === "demo", "initial demo");
  assert.ok(!win.isVisible() && win.webContents.isAudioMuted());
  // Exercise presentation pacing without showing the native window.
  send({type:"vrm-paused", enabled:true, suspended:true});
  await until(async () => (await snapshot()).renderPerformance.targetFps === 2, "hidden budget");
  send({type:"vrm-paused", enabled:false, suspended:false});
  await until(async () => (await snapshot()).renderPerformance.targetFps === 60, "resume");
  const first = await snapshot();
  assert.equal(first.hitTestMode, "rendered-alpha");
  assert.equal(first.avatar.kind, "demo");
  assert.ok(first.modelScreenBounds?.height > 100);
  assert.equal(first.model, null);
  assert.equal(first.renderSurface.enabled, true);
  await probeStage("orbital-robot");
  await capture("orbital-robot");
  console.log("demo", first.avatar, first.modelScreenBounds);
  const anchor = first.anchorScreenPoint;
  cursor = { x: anchor.x + 600, y: anchor.y - 850 };
  send({ type: "pet-pointer-set", screenPoint: cursor });
  await until(async () => (await stage())?.lookX > .12, "gaze");
  cursor = null;
  send({ type: "expression-set", expressionId: "angry" });
  await until(async () => (await stage())?.emotion === "angry", "manual expression");
  send({ type: "motion-play", group: "Wave" });
  await until(async () => (await stage())?.gesture > .25, "motion");
  await capture("robot-gesture");
  send({ type: "expression-set", expressionId: "neutral" });
  await until(async () => (await stage())?.emotion === "neutral", "neutral");
  const result = await evaluate("window.__kuroPetPlayback(" + JSON.stringify({
    action: "preview-voice", confUid: "synthetic", emotion: "joy", revision: 0, audio: tone()
  }) + ")");
  assert.equal(result.error, undefined);
  await until(async () => {
    const state = await stage();
    return state?.emotion === "happy" && state.jaw > .04;
  }, "muted preview -> expression + speech envelope", 6500);
  await evaluate('window.__kuroPetPlayback({action:"stop-preview"})');
  await until(async () => (await stage())?.jaw < .025, "jaw release");
  const nextAnchor = { x: anchor.x + 35, y: anchor.y - 20 };
  const shell = pet.getShellStatus(first);
  const patch = { agentId: "synthetic", expectedInstanceId: shell.instanceId,
    expectedPresentation: shell.presentationInstance, scale: 55, x: nextAnchor.x, y: nextAnchor.y };
  assert.equal((await pet.handleControlAction("set-appearance", { ...patch, agentId: "other" })).ok, false);
  const receipt = await pet.handleControlAction("set-appearance", patch);
  assert.equal(receipt.ok, true);
  assert.ok(receipt.revision > first.transformRevision);
  await until(async () => {
    const current = await snapshot();
    return current.anchorScreenPoint.x === nextAnchor.x &&
      current.modelScreenBounds?.height < first.modelScreenBounds.height * .8;
  }, "transform applies at stable anchor");
  const after = await snapshot();
  assert.equal(after.zoomScale, .55);
  assert.equal(pet.getShellStatus(after).appearance.scale, 55);
  assert.equal(pet.getShellStatus(after).appearance.x, nextAnchor.x);
  assert.equal(pet.getShellStatus(after).appearance.y, nextAnchor.y);
  assert.equal(pet.getShellStatus(after).avatar.kind, "demo");
  send({ type: "pet-transform-set", transformRevision: first.transformRevision, petAnchor: anchor, zoomScale: 1 });
  await sleep(180);
  assert.equal((await snapshot()).anchorScreenPoint.x, nextAnchor.x);
  const hit = await evaluate('(()=>{ const canvas=document.querySelector("#live2d-canvas"); const b=window.__kuroLive2DInspector.getSnapshot().modelScreenBounds; const point=(x,y)=>{const e=new PointerEvent("pointerdown",{clientX:x-screenX,clientY:y-screenY,screenX:x,screenY:y,button:0,bubbles:true,cancelable:true}); canvas.dispatchEvent(e); window.dispatchEvent(new PointerEvent("pointerup",{bubbles:true}));return e.defaultPrevented;};return [point(b.left-28,b.top-28), point((b.left+b.right)/2,b.top+b.height*.34)]})()');
  assert.deepEqual(hit, [false, true]);
  const zoomBeforeOrbit = (await snapshot()).zoomScale;
  const orbit = direction => evaluate('(()=>{const b=window.__kuroLive2DInspector.getSnapshot().modelScreenBounds;const e=new WheelEvent("wheel",{clientX:(b.left+b.right)/2-screenX,clientY:b.top+b.height*.34-screenY,shiftKey:true,deltaY:'+direction+',bubbles:true,cancelable:true});document.querySelector("#live2d-canvas").dispatchEvent(e);return e.defaultPrevented;})()');
  assert.equal(await orbit(1), true);
  await until(async () => (await stage())?.heading === 15, "orbit");
  assert.equal((await snapshot()).zoomScale, zoomBeforeOrbit);
  await capture("orbit");
  assert.equal((await pet.handleControlAction("reset-pet-position", {})).ok, true);
  await until(async () => (await stage())?.heading === 0, "Qt can recover a view without hitting the model");
  await pet.handleControlAction("hide-pet", {});
  assert.equal(win.isVisible(), false);
  console.log("gaze, gesture, speech, zoom, revision, alpha hit, orbit ok");

  await importModel("test.glb", model({ texture: true }));
  await until(() => status().kind === "glb" && status().persisted, "textured GLB");
  const glb = await stage();
  assert.equal(glb.features.clips, 2);
  assert.ok(glb.features.lips && glb.features.blink && glb.features.expressions);
  await probeStage("textured-glb");
  await capture("glb");
  send({ type: "motion-play", group: "Wave", motionIndex: 0 });
  await until(async () => (await stage())?.gesture > .15, "clip");
  const initial = await snapshot();
  await importModel("bad.glb", model({ edit: doc => { doc.buffers[0].uri = "https://example.invalid/model.bin"; } }));
  await until(() => warnings.length, "invalid model failure");
  assert.equal(status().kind, "glb");
  assert.ok((await snapshot()).ready);
  assert.equal((await snapshot()).transformRevision, initial.transformRevision);
  assert.equal(warnings.length, 1);
  assert.equal(status().problem, "format");
  await importModel("too-transparent.glb", model({ edit: doc => {
    const mat = doc.materials[0];
    mat.doubleSided = false;
    mat.alphaMode = "BLEND";
    mat.pbrMetallicRoughness.baseColorFactor[3] = .06;
  } }));
  await until(() => warnings.length === 2, "ungrabbable model rejected");
  assert.equal(status().kind, "glb");
  assert.equal(status().problem, "format");
  assert.ok((await snapshot()).ready);
  for (const version of [0, 1]) {
    await importModel("test" + version + ".vrm", model({ vrm: version }));
    await until(() => status().kind === "vrm" && status().persisted && !status().problem, "VRM " + version);
    await until(async () => {
      await evaluate("window.kuroPetElectron.showContextMenu()");
      await sleep(80);
      return menu.items.some(m => m.label === "test" + version + ".vrm" && m.checked);
    }, "VRM menu");
    const info = await stage();
    assert.ok(info.features.lips && info.features.expressions && info.features.blink);
    const catalog = require("../pet-electron/src/vrm-actions.json");
    const labels = motionMenu.items.flatMap(m => m.submenu?.items.map(item => item.label) || []);
    assert.deepEqual(labels, catalog.map(action => action.label));
    assert.equal(info.features.clips, catalog.length);
    const initial = (await snapshot()).anchorScreenPoint;
    for (const group of ["stroll","wave"]) {
      send({type:"motion-play", group});
      await until(async () => {
        const m = (await stage())?.motion;
        return m?.base === "stroll" && (group !== "wave" || m.upper === "wave");
      }, "layered VRM " + group);
    }
    assert.deepEqual((await snapshot()).anchorScreenPoint, initial);
    send({type:"avatar-home"});
    await until(async () => (await stage())?.motion?.base === "idle", "VRM reset");
    await probeStage("vrm-" + version);
    await capture("vrm-" + version);
    send({type:"vrm-paused", enabled:false, suspended:false});
    send({type:"peer-speaking", direction:-1});
    await until(async () => (await stage()).lookX < -.14, "peer glance");
    const receive = data => evaluate("socket.dispatchEvent(new MessageEvent('message',{data:" +
      JSON.stringify(JSON.stringify({...data, actor:"synthetic", request_id:"vrm"+version})) + "}))");
    await receive({type:"control", text:"conversation-chain-start"});
    await until(async () => (await stage()).lookX > .16, "VRM thinking gaze");
    await receive({type:"audio", audio:tone(), emotion:"joy", segment_id:1});
    await until(async () => {
      const p = await stage();
      return p.jaw > .04 && p.emotion === "happy";
    }, "VRM audio");
    await receive({type:"control", text:"interrupt"});
    await until(async () => {
      const p = await stage();
      return p.jaw < .025 && p.emotion === "neutral" && !p.motion.upper;
    }, "VRM stop and release");
    console.log("VRM", version, info);
  }
  // Restart the renderer from the copied asset after its source is gone.
  fs.unlinkSync(selectedFile);
  const restored = new Promise(resolve => win.webContents.once("did-finish-load", resolve));
  win.webContents.reloadIgnoringCache();
  await restored;
  await until(async () => (await snapshot())?.ready && status().kind === "vrm", "imported VRM reload");
  await probeStage("vrm-reloaded");
  assert.ok((await stage()).features.lips);
  assert.equal(status().persisted, true);
  await choose("3D 預覽");
  await until(() => status().kind === "demo" && status().persisted, "switch back to demo");
  assert.equal(await evaluate('document.querySelectorAll(".avatar-stage").length'), 1);
  assert.equal(warnings.length, 2);
  assert.deepEqual(blocked, []);
  assert.deepEqual(errors, []);
  assert.equal(win.isVisible(), false);
  const reloaded = new Promise(resolve => win.webContents.once("did-finish-load", resolve));
  win.webContents.reloadIgnoringCache();
  await reloaded;
  await until(async () => (await snapshot())?.ready && status().kind === "demo", "renderer reload");
  assert.equal((await snapshot()).zoomScale, .55);
  assert.equal(status().persisted, true);
  assert.equal(warnings.length, 2);
  assert.equal((await pet.handleControlAction("set-outfit", { outfitId: "normal" })).error, "outfit-unsupported");
  await probeStage("demo-reloaded");
  assert.deepEqual(blocked, []);
  assert.deepEqual(errors, []);
  assert.ok(!win.isVisible() && win.webContents.isAudioMuted());
  saveGraphics();
  console.log("PASS: native menu, WebGL 2, actors, synthetic GLB/VRM, private offline import, playback, interaction");
}

const timer = setTimeout(() => { console.error("smoke timeout"); app.exit(1); }, 90000);
app.whenReady().then(run).then(() => close(0), async error => {
  console.error(error.stack, { warnings, blocked, errors });
  if (win && !win.isDestroyed()) {
    const info = await snapshot().catch(() => null);
    console.log("last snapshot", info?.avatar, info?.modelScreenBounds, info?.ready);
  }
  close(1);
});
function close(code) {
  clearTimeout(timer);
  fleet?.each(pet => pet.shutdown());
  if (win && !win.isDestroyed()) win.destroy();
  app.exit(code);
}
