const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const vm = require("node:vm");
const ts = require("../pet-electron/node_modules/typescript");
const { placement, samePlacement } = require("../pet-electron/src/main-process/companion-placement");
const { actorState, bindControls, actorUrl, startFleet } = require("../pet-electron/src/main-process/pet-fleet");
const { cloneDefaultState, mergeState, saveState } = require("../pet-electron/src/state");

const limits = {minZoomScale:.2, maxZoomScale:8};
const bounds = {left:-100, right:100, top:200, bottom:700,width:200,height:500};
const transform = Object.freeze({anchor:Object.freeze({x:0,y:700}),zoomScale:1});
const area = {x:-1200,y:-100,width:1200,height:850};
const occupied = {left:-550,right:-250,top:128,bottom:628};

test("fit only the requested actor, on a negative-origin display, without overlapping earlier siblings", () => {
  const result = placement(bounds,transform,area,[occupied],limits);
  assert.equal(result.zoomScale,1);
  assert.equal(result.anchor.y,occupied.bottom);
  assert.ok(result.anchor.x+100 < occupied.left || result.anchor.x-100 > occupied.right);
  const taken = {left:result.anchor.x-100,right:result.anchor.x+100,top:128,bottom:628};
  const third = placement(bounds,transform,area,[occupied,taken],limits);
  for (const peer of [occupied,taken]) {
    assert.ok(third.anchor.x+100 < peer.left || third.anchor.x-100 > peer.right);
  }
  assert.ok(third.anchor.x >= area.x+100 && third.anchor.x <= -100);
});

test("respect visible height of a cropped companion and refuse a screen without space", () => {
  const peer = {...occupied,bottom:1800};
  const result = placement(bounds,transform,area,[peer],limits);
  assert.equal(result.zoomScale,(750-128)/500);
  assert.equal(result.anchor.y,726);
  assert.equal(placement(bounds,transform,area,[{...peer,left:-1200,right:0}],limits),null);
  assert.equal(placement({...bounds,width:NaN},transform,area,[],limits),null);
});

test("projected frame rounding keeps undo history, actual moves are persisted per model", () => {
  assert.ok(samePlacement(transform,{...transform,zoomScale:1.002},bounds));
  assert.ok(!samePlacement(transform,{...transform,zoomScale:1.1},bounds));
  const state=mergeState({previousPlacement:transform});
  assert.deepEqual(state.previousPlacement, transform);
  assert.ok(!mergeState({previousPlacement:{zoomScale:1,anchor:{x:null,y:0}}}).previousPlacement);
  assert.equal(new URL(actorUrl("ws://127.0.0.1/client-ws?x=123","a_3")).searchParams.get("agent_id"),"a_3");
});

test("reload resolves parameters from the actor's model and discards foreign controls", () => {
  const state=cloneDefaultState();
  state.outfit={outfitId:"hoodie",parameterId:"Param10",value:1};
  state.expression={expressionId:"happy",parameters:{Param6:1}};
  const binding={controls:{outfits:{normal:{}},expressions:{happy:{label:"Smile",parameters:{Smile:1}}}}};
  bindControls(binding,state);
  assert.deepEqual(state.expression.parameters,{Smile:1});
  assert.equal(state.outfit.outfitId,"normal");
  assert.equal(state.outfit.parameterId,"");
  state.expression.expressionId="unknown";
  bindControls(binding,state);
  assert.equal(state.expression.expressionId,"neutral");
  assert.deepEqual(state.expression.parameters,{});
});

test("adopt the former primary position only once; restored actors never auto-arrange", t => {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),"kuro-placement-"));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const prior={petZoomScale:1.63,petAnchor:{x:-227,y:1150}};
  saveState(path.join(dir,"pet-shell-state.json"),prior);
  const bindings=["first","second","third"].map(id=>({id,revision:"1234567890abcdef",voice:id}));
  const create=()=>startFleet({bindings, directory:dir, area, sample:()=>null,
    log:name=>assert.fail(name),
    makePet(binding,file,state) {
      saveState(file,state);
      return {state, automatic:binding.firstPlacement};
    }});
  const fleet=create();
  assert.deepEqual(fleet.resolve("first").state.petAnchor,prior.petAnchor);
  assert.equal(fleet.resolve("second").state.petZoomScale,1);
  assert.ok(!fleet.resolve("first").automatic && fleet.resolve("second").automatic);
  const reloaded=create();
  for (const binding of bindings) assert.ok(!reloaded.resolve(binding.id).automatic);
  const alternate=actorState(dir,{...bindings[0],revision:"fedcba0987654321"},0,3,area);
  assert.equal(alternate.state.petZoomScale,1);
  assert.notDeepEqual(alternate.state.petAnchor,prior.petAnchor);
});

test("the host zoom of one is authoritative even when file renderers share legacy storage", () => {
  const source=fs.readFileSync(path.join(__dirname,"../pet-electron/renderer/src/model-zoom.ts"),"utf8");
  const env={exports:{},localStorage:{getItem(){throw new Error("cross-window read");}}};
  vm.runInNewContext(ts.transpile(source,{module:ts.ModuleKind.CommonJS}),env);
  for (const input of [1,1.63,.85]) assert.equal(env.exports.resolveInitialZoomScale(input),input);
  for (const input of [undefined,0,-1,"invalid"]) assert.equal(env.exports.resolveInitialZoomScale(input),1);
});
