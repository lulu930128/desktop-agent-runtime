// Run with node --test tests/pi_shell.test.cjs under ProjectTestTemp.
// PI_SHELL_BASE=1 profiles the unchanged PI baseline without switching the checkout.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createRequire } = require("node:module");
const { EventEmitter } = require("node:events");
const { execFileSync } = require("node:child_process");

const root = path.resolve(__dirname, "..");
const filename = path.join(root, "pet-electron/src/main.js");
const fromMain = createRequire(filename);
const base = process.env.PI_SHELL_BASE === "1";
const source = file => base
  ? execFileSync("git", ["show", "56134237:" + path.relative(root, file).replaceAll("\\", "/")], {cwd:root, encoding:"utf8"})
  : fs.readFileSync(file, "utf8");
const area = {x:0,y:0,width:1920,height:1080};
const display = {id:1,workArea:area,bounds:area,scaleFactor:1};

function shell(kind = "vrm") {
  let now = 0, reads = 0, probes = 0;
  const handles = new Set(), windows = [];
  function schedule(fn, ms, repeat = false) {
    const timer = {fn, at:now+ms, repeat:repeat ? ms : 0, unref() {}};
    handles.add(timer);
    return timer;
  }
  async function advance(ms) {
    let callbacks = 0;
    const end = now + ms;
    for (;;) {
      const next = [...handles].sort((a,b) => a.at-b.at)[0];
      if (!next || next.at>end) break;
      now = next.at;
      if (next.repeat) next.at+=next.repeat;
      else handles.delete(next);
      next.fn();
      await new Promise(resolve => setImmediate(resolve));
      callbacks++;
    }
    now = end;
    return callbacks;
  }
  class Window extends EventEmitter {
    constructor(opts) {
      super();
      this.visible = opts.show;
      this.opacity = opts.opacity;
      this.top = opts.alwaysOnTop;
      this.sent = [];
      const ipc = new EventEmitter();
      ipc.handle = () => {};
      this.webContents = Object.assign(new EventEmitter(), {
        ipc, send: (_,value) => this.sent.push(value),
        executeJavaScript: async () => { probes++; return null; }
      });
      windows.push(this);
    }
    async loadFile() {}
    getContentBounds() { return area; }
    getBounds() { return area; }
    setBounds() {}
    setMenuBarVisibility() {}
    setMinimumSize() {}
    setResizable() {}
    isDestroyed() { return false; }
    isFocusable() { return false; }
    getOpacity() { return this.opacity; }
    setOpacity(v) { this.opacity=v; }
    setIgnoreMouseEvents(ignore) { this.ignore=ignore; }
    setAlwaysOnTop(top) { this.top=top; }
    isAlwaysOnTop() { return this.top; }
    setVisibleOnAllWorkspaces(_,opts) { this.full=opts.visibleOnFullScreen; }
    setSkipTaskbar() {}
    isVisible() { return this.visible; }
    isMinimized() { return this.minimized; }
    moveTop() { this.moves = (this.moves || 0) + 1; }
    showInactive() { this.visible=true; this.emit("show"); }
    hide() { this.visible=false; this.emit("hide"); }
  }
  const screen = {
    getPrimaryDisplay:()=>display, getDisplayNearestPoint:()=>display, getAllDisplays:()=>[display],
    getCursorScreenPoint() { reads++; return {x:1,y:1}; }
  };
  const app = {setName(){}, setAppUserModelId(){}, requestSingleInstanceLock:()=>false, quit(){}};
  const policy = {exports:{}};
  vm.runInNewContext(source(fromMain.resolve("./main-process/pet-window-policy")), {module:policy});
  function inject(name) {
    if (name === "electron") return {BrowserWindow:Window,screen,app,protocol:{registerSchemesAsPrivileged(){}}};
    if (name === "./main-process/boot-inputs") return {bootInputs:()=>({})};
    if (name === "./main-process/pet-logger") return {createPetLogger:()=>()=>{}};
    if (name === "./main-process/menus") return {};
    if (name === "./main-process/pet-window-policy") return policy.exports;
    if (name === "./main-process/avatar-picker") return {createAvatarPicker:()=>({status:()=>({kind})})};
    if (name === "./state") return {...fromMain(name), saveState:()=>{}};
    return fromMain(name);
  }
  const context = vm.createContext({
    require:inject, __dirname:path.dirname(filename), process:{platform:"win32",env:{},pid:123},
    Date:class extends Date {static now(){return now;}}, URL, console,
    setTimeout:schedule, setInterval:(fn,ms)=>schedule(fn,ms,true),
    clearTimeout:t=>handles.delete(t), clearInterval:t=>handles.delete(t)
  });
  vm.runInContext(source(filename),context);
  const actors = [];
  context.roster = {each:fn=>actors.forEach(fn)};
  vm.runInContext("fleet = roster",context);
  for (const id of ["first","second"]) {
    const state = fromMain("./state").cloneDefaultState();
    state.petAnchor = {x:800,y:800};
    const actor = context.makePet({id,presentation:{confUid:id}},path.join(root,"temp","unused"),state,{});
    actors.push(actor);
    actor.show();
  }
  return {
    actors,windows,advance,
    async sample(name) {
      await advance(2000);
      reads=probes=0;
      for (const w of windows) w.sent=[];
      const start = process.cpuUsage();
      const callbacks = await advance(60000);
      const cpu = process.cpuUsage(start);
      const stats = {name,callbacks,reads,probes,pointers:windows.map(w=>w.sent.filter(m=>m.type==="pet-pointer-set").length),
        top:windows.map(w=>w.top),cpuUs:cpu.user+cpu.system,rss:process.memoryUsage().rss};
      console.log(JSON.stringify(stats));
      return stats;
    }
  };
}

test("two stationary pets share a cursor sample and sleep when hidden or in game mode", async () => {
  const s = shell();
  const active = await s.sample("active");
  for (const pet of s.actors) await pet.handleControlAction("set-game-mode",{enabled:true});
  const game = await s.sample("game");
  for (const pet of s.actors) {
    await pet.handleControlAction("set-game-mode",{enabled:false});
    await pet.handleControlAction("hide-pet");
  }
  const hidden = await s.sample("hidden");
  for (const pet of s.actors) pet.show();
  const restored = await s.sample("restored");
  for (const pet of s.actors) pet.shutdown();
  if (base) return;
  assert.equal(active.reads,1200);
  assert.deepEqual(active.pointers,[80,80]);
  assert.deepEqual(game.top,[false,false]);
  for (const report of [game,hidden]) {
    assert.equal(report.reads,0);
    assert.deepEqual(report.pointers,[0,0]);
  }
  assert.deepEqual(restored.pointers,active.pointers);
  assert.equal(restored.reads,active.reads);
  assert.deepEqual(restored.top,[true,true]);
  assert.equal(await s.advance(6000),0);
});

if (!base) for (const kind of ["vrm","live2d"]) {
  test(kind + " restores one actor independently after hidden / game / transparent / unavailable", async () => {
    const s = shell(kind);
    const [pet, other] = s.actors;
    const [w] = s.windows;
    const suspend = () => w.sent.findLast(m => m.type === "vrm-paused").suspended;
    const hover = () => w.webContents.ipc.emit("update-component-hover", {}, "live2d-model", true);
    assert.equal(suspend(),false);
    hover();
    assert.equal(w.ignore,false);
    await s.advance(1500);
    hover();
    await s.advance(1799);
    assert.equal(w.ignore,false);
    await s.advance(2);
    assert.equal(w.ignore,true);
    hover();
    await pet.handleControlAction("set-game-mode",{enabled:true});
    const moves = w.moves;
    w.emit("always-on-top-changed", {}, false);
    hover();
    await s.advance(2500);
    assert.equal(w.ignore,true);
    assert.equal(w.top,false);
    assert.equal(w.full,false);
    assert.equal(w.moves,moves);
    assert.equal(suspend(),true);
    assert.equal(other.tracking(),true);
    const {presentationInstance,instanceId} = pet.getShellStatus();
    const appearance = patch => pet.handleControlAction("set-appearance",{
      agentId:"first", expectedInstanceId:instanceId, expectedPresentation:presentationInstance, ...patch
    });
    assert.equal((await appearance({alwaysOnTop:false})).ok,true);
    await pet.handleControlAction("set-game-mode",{enabled:false});
    assert.equal(w.top,false);
    assert.equal(suspend(),false);
    await appearance({opacity:0});
    assert.equal(suspend(),true);
    await appearance({opacity:80});
    assert.equal(suspend(),false);
    w.minimized=true; w.emit("minimize");
    assert.equal(suspend(),true);
    w.minimized=false; w.emit("restore");
    assert.equal(suspend(),false);
    hover();
    w.webContents.emit("unresponsive");
    assert.equal(w.ignore,true);
    assert.equal(pet.tracking(),false);
    w.webContents.emit("responsive");
    assert.equal(pet.tracking(),true);
    await pet.handleControlAction("hide-pet");
    assert.equal(suspend(),true);
    hover();
    assert.equal(w.ignore,true);
    pet.show();
    assert.equal(suspend(),false);
    w.webContents.emit("render-process-gone",{}, {});
    assert.equal(pet.tracking(),false);
    await s.advance(2000);
    for (const p of s.actors) p.shutdown();
    assert.equal(await s.advance(6000),0);
  });
}

