// Windows native z-order/readback on a never-shown window. No model, network,
// recording, account, desktop query, production singleton, or media playback.
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const { createRequire } = require("node:module");
const { once } = require("node:events");
const assert = require("node:assert/strict");
const { app, BrowserWindow } = require("electron");
const root = path.resolve(__dirname, "..");
const temp = fs.realpathSync(process.env.PROJECT_TEST_TEMP);
assert.equal(path.dirname(temp), fs.realpathSync(path.join(root, "temp")));
app.setPath("userData", temp);
app.setPath("sessionData", temp);
app.setAppLogsPath(temp);
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("mute-audio");
app.commandLine.appendSwitch("disable-background-networking");
const filename = path.join(root, "pet-electron/src/main.js");
const fromMain = createRequire(filename);
const baseline = process.env.PI_SHELL_BASE === "1";
function source(file) {
  return baseline ? require("node:child_process").execFileSync("git",
    ["show","56134237:" + path.relative(root,file).replaceAll("\\","/")],
    {windowsHide:true,cwd:root,encoding:"utf8"}) : fs.readFileSync(file,"utf8");
}
const area = {x:0,y:0,width:480,height:480};
const display = {id:1,bounds:area,workArea:area,scaleFactor:1};
let win, cursorReads = 0;

function inject(name) {
  if (name === "electron") return {
    app:{setName(){}, setAppUserModelId(){},requestSingleInstanceLock:()=>false,quit(){}},
    screen:{
      getAllDisplays:()=>[display], getDisplayNearestPoint:()=>display, getPrimaryDisplay:()=>display,
      getCursorScreenPoint(){ cursorReads++; return {x:0,y:0}; }
    },
    protocol:{registerSchemesAsPrivileged(){}},
    BrowserWindow:class extends BrowserWindow {
      constructor(options) {
        assert.equal(options.show,false);
        super({...options, webPreferences:{sandbox:true,contextIsolation:true,offscreen:true}});
        win=this;
        this.webContents.setAudioMuted(true);
        this.on("show", () => assert.fail("window must remain hidden"));
      }
      loadFile() { return this.loadURL("data:text/html,<title>Silent fixture</title>"); }
      showInactive() { assert.fail("no user desktop"); }
    }
  };
  if (name === "./main-process/boot-inputs") return {bootInputs:()=>({})};
  if (name === "./main-process/pet-logger") return {createPetLogger:()=>()=>{}};
  if (baseline && name === "./main-process/pet-window-policy") {
    const policy = {exports:{}};
    vm.runInNewContext(source(fromMain.resolve(name)),{module:policy});
    return policy.exports;
  }
  return fromMain(name);
}

async function run() {
  const context = vm.createContext({require:inject,__dirname:path.dirname(filename),URL,
    process:{platform:process.platform,env:{},pid:process.pid},setInterval,clearInterval,setTimeout,clearTimeout});
  vm.runInContext(source(filename),context);
  const state = fromMain("./state").cloneDefaultState();
  state.hidden = true;
  const actor = context.makePet({id:"",presentation:null},path.join(temp,"actor.json"),state,{});
  await once(win.webContents,"did-finish-load");
  await new Promise(resolve=>setTimeout(resolve,350));
  if (process.env.PI_SHELL_IDLE) {
    cursorReads=0;
    fs.writeFileSync(path.join(temp,"measuring"),String(process.pid));
    await new Promise(resolve=>setTimeout(resolve,6000));
  }
  const observations = [];
  for (const game of [true,false,true,false]) {
    await actor.handleControlAction("set-game-mode",{enabled:game});
    const native = actor.getShellStatus().petWindowPolicy;
    assert.equal(native.actualAlwaysOnTop,baseline || !game);
    assert.equal(native.actualFocusable,false);
    assert.equal(native.visible,false);
    assert.equal(win.webContents.isAudioMuted(),true);
    if (!baseline) assert.equal(actor.tracking(),false);
    observations.push(native.actualAlwaysOnTop);
  }
  if (!baseline) assert.equal(cursorReads,0);
  actor.shutdown();
  const result = {baseline,electron:process.versions.electron,actualAlwaysOnTop:observations,
    visible:win.isVisible(),muted:win.webContents.isAudioMuted(),cursorReads};
  fs.writeFileSync(path.join(temp,"shell-native.json"),JSON.stringify(result));
  win.destroy();
}
const timeout = setTimeout(()=>app.exit(2),15000);
app.whenReady().then(run).then(()=>{clearTimeout(timeout);app.exit(0);}, error=>{
  fs.writeFileSync(path.join(temp,"shell-error.txt"),String(error.stack));
  app.exit(1);
});
