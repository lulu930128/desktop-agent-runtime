// Exercise the production owner with tiny substitutes for Cubism and WebGL.
// The hidden Electron scenario covers real 3D rendering separately.
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("../pet-electron/node_modules/typescript");

const entry = path.resolve(__dirname, "../pet-electron/renderer/src/live2d/pet-live2d-renderer.ts");
const compile = text => ts.transpileModule(text, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
}).outputText;
const source = compile(fs.readFileSync(entry, "utf8"));

function fixture(id, defer, code = source) {
  const receipts = [], loads = [], releases = [];
  const canvas = { style: {}, insertAdjacentElement() {} };
  let ready = true;
  let contextLost = false;
  let now = 0;
  const three = {
    prepare: async kind => ({
      canvas: {}, frame: () => ({ visual: {}, placement: {} }),
      snapshot: () => ({ kind }), dispose() { releases.push(kind); }
    })
  };
  class Model {
    performance = { setActivity() {}, reset() {} };
    setSubdelegate() {}
    setExternalLipSyncValue() {}
    setExternalParameterTarget() {}
    setExpression() {}
    isReadyToRender() { return ready; }
    loadAssets(root, name) { loads.push(root + name); }
    release() { releases.push(id); }
  }
  const dependencies = {
    "@framework/live2dcubismframework": { CubismFramework: { startUp() {}, initialize() {} }, Option: class {} },
    "./lappmodel": { LAppModel: Model },
    "./lapppal": { LAppPal: { printMessage() {} } },
    "./lappsubdelegate": { LAppSubdelegate: class {
      initialize() { return true; }
      getTextureManager() { return { releaseTextures() {} }; }
      getGlManager() { return { getGl: () => ({ isContextLost: () => contextLost }) }; }
      release() {}
    } },
    "./live2d-hit-tester": { Live2DHitTester: class { clear() {} } },
    "./live2d-inspector": { Live2DDebugOverlay: class { dispose() {} isEnabled() { return false; } } },
    "../geometry/pet-viewport-geometry": {
      getActualCanvasViewportBounds: () => ({ x: 0, y: 0, width: 640, height: 920 })
    },
    "../avatar3d/stage": { AvatarStage: three }
  };
  const exports = {};
  vm.runInNewContext(code, {
    document: { hidden: false },
    require: name => dependencies[name] || {}, exports, Error, console: { info() {}, warn() {} },
    performance: { now: () => now },
    window: {
      requestAnimationFrame() { return 1; }, cancelAnimationFrame() {},
      setTimeout(fn) { now += 10001; fn(); },
      kuroPetElectron: {
        reportAvatarResult: (ticket, ok, problem) => receipts.push([ticket, ok, problem]),
        getAvatarBytes: async () => new Uint8Array(12)
      }
    }
  }, { filename: entry });
  const renderer = new exports.PetLive2DRenderer(canvas, "fixture", defer);
  const url = "kuro-model://local/" + id + "/face.model3.json";
  renderer.loadModel(url, 1.25);
  return { renderer, url, loads, receipts, releases, canvas, three, setTime: value => { now = value; },
    setReady: value => { ready = value; }, setLost: value => { contextLost = value; } };
}

function drawCounts(code) {
  const counts = {};
  for (const state of ["idle", "thinking", "listening", "interrupted", "connecting", "preparing", "speaking", "suspended"]) {
    const { renderer, setTime } = fixture("clock", false, code);
    setTime(3000);
    renderer.setActivityState(state === "suspended" ? "speaking" : state);
    if (state === "suspended") renderer.setSuspended?.(true);
    let draws = 0;
    for (let frame = 0; frame < 3600; ++frame) {
      const now = 3000 + Math.round(frame * 1000 / 60 * 10) / 10;
      setTime(now);
      if (renderer.shouldRenderFrame(now)) draws++;
    }
    counts[state] = draws;
    renderer.setSuspended?.(false);
    renderer.setActivityState("speaking");
    assert.equal(renderer.getTargetFps(), 60);
    renderer.dispose();
  }
  return counts;
}

test("60 Hz presentation budget preserves immediate response and releases sustained states", () => {
  const counts = drawCounts(source);
  if (process.env.PI_COMPARE_FRAMES === "1") {
    const old = require("node:child_process").execFileSync("git",
      ["show", "56134237:pet-electron/renderer/src/live2d/pet-live2d-renderer.ts"],
      { cwd: path.resolve(__dirname, ".."), encoding: "utf8" });
    const before = drawCounts(compile(old));
    console.log("baseline draws per 60s", before);
    for (const state of ["idle", "thinking", "listening", "interrupted", "connecting", "suspended"]) {
      assert.ok(counts[state] < before[state]);
    }
    assert.equal(counts.speaking, before.speaking);
  }
  console.log("draws per 60s", counts);
  assert.equal(counts.speaking, 3600);
  assert.ok(counts.suspended <= 121);
  assert.ok(counts.idle >= 1799 && counts.idle <= 1801);
  for (const state of ["thinking", "listening", "interrupted", "connecting", "preparing"]) {
    assert.ok(counts[state] >= counts.idle && counts[state] <= counts.idle + 40, state);
  }
});

test("stop pose settles but keeps the receipt, and an immediate new turn wins", () => {
  const { renderer, setTime } = fixture("stop", false);
  renderer.setActivityState("interrupted");
  setTime(200);
  assert.equal(renderer.activity, "interrupted");
  setTime(500);
  renderer.setActivityState("interrupted");
  assert.equal(renderer.activity, "idle");
  assert.equal(renderer.aiState, "interrupted");
  renderer.setActivityState("speaking");
  renderer.setActivityState("interrupted");
  renderer.setActivityState("thinking");
  setTime(2000);
  assert.equal(renderer.activity, "thinking");
  renderer.dispose();
});

test("each actor returns to its own Live2D descriptor after a 3D-first boot", async () => {
  for (const id of ["left", "right"]) {
    const f = fixture(id, true);
    assert.deepEqual(f.loads, []);
    await f.renderer.selectAvatar({ ticket: "start", kind: "demo" });
    assert.equal(f.canvas.style.opacity, "0");
    assert.deepEqual(f.loads, []);
    await f.renderer.selectAvatar({ ticket: "restore", kind: "live2d" });
    assert.deepEqual(f.loads, [f.url]);
    assert.deepEqual(f.receipts, [["start", true, undefined], ["restore", true, undefined]]);
    assert.deepEqual(f.releases, ["demo"]);
    assert.equal(f.canvas.style.opacity, "");
    f.renderer.dispose();
    assert.deepEqual(f.releases, ["demo", id]);
  }
});

test("failed 2D reload and lost contexts preserve 3D until a fresh same-actor load is ready", async () => {
  const f = fixture("solo", false);
  assert.deepEqual(f.loads, [f.url]);
  await f.renderer.selectAvatar({ ticket: "one", kind: "glb" });
  f.setReady(false);
  await f.renderer.selectAvatar({ ticket: "wait", kind: "live2d" });
  assert.deepEqual(f.receipts.at(-1), ["wait", false, "live2d"]);
  assert.equal(f.canvas.style.opacity, "0");
  assert.deepEqual(f.releases, ["solo"]);
  f.setReady(true);
  f.setLost(true);
  await f.renderer.selectAvatar({ ticket: "lost", kind: "live2d" });
  assert.deepEqual(f.receipts.at(-1), ["lost", false, "live2d"]);
  assert.equal(f.canvas.style.opacity, "0");
  f.setLost(false);
  await f.renderer.selectAvatar({ ticket: "back", kind: "live2d" });
  assert.equal(f.canvas.style.opacity, "");
  assert.deepEqual(f.loads, [f.url, f.url, f.url]);
  assert.deepEqual(f.releases, ["solo", "solo", "glb"]);
  f.renderer.dispose();
});

test("failed 3D boot reports graphics error and retains the current actor's Live2D", async () => {
  const f = fixture("safe", true);
  f.three.prepare = async () => { throw new Error("avatar-gpu"); };
  await f.renderer.selectAvatar({ ticket: "gpu", kind: "vrm" });
  assert.deepEqual(f.receipts, [["gpu", false, "gpu"]]);
  assert.deepEqual(f.loads, [f.url]);
  assert.notEqual(f.canvas.style.opacity, "0");
  f.renderer.dispose();
});

test("an older asynchronous model cannot displace a more recent native selection", async () => {
  const f = fixture("owner", false);
  const pending = Promise.withResolvers(), started = Promise.withResolvers();
  const prepare = f.three.prepare;
  f.three.prepare = async kind => {
    if (kind === "vrm") { started.resolve(); await pending.promise; }
    return prepare(kind);
  };
  const old = f.renderer.selectAvatar({ ticket: "old", kind: "vrm" });
  await started.promise;
  await f.renderer.selectAvatar({ ticket: "new", kind: "demo" });
  pending.resolve();
  await old;
  assert.deepEqual(f.receipts, [["new", true, undefined]]);
  assert.deepEqual(f.releases, ["vrm"]);
  f.renderer.dispose();
  assert.deepEqual(f.releases, ["vrm", "owner", "demo"]);
});
