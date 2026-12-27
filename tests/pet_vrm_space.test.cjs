const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {createRequire} = require("node:module");
const {compileFunction} = require("node:vm");
const ts = require("../pet-electron/node_modules/typescript");
const {surface} = require("../pet-electron/src/main-process/vrm-space");
const {createExploration} = require("../pet-electron/src/main-process/pet-exploration");
const path = require.resolve("../pet-electron/renderer/src/avatar3d/director.ts");
const {outputText} = ts.transpileModule(readFileSync(path,"utf8"),{compilerOptions:{
  target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS,esModuleInterop:true
}});
const director = {};
compileFunction(outputText,["require","exports"],{filename:path})(createRequire(path),director);
const {Director,transitions,library} = director;
function space(){
  return {area:{x:-990,y:35,width:990,height:740},anchor:{x:-440,y:610},revision:1,
    bounds:{left:-520,right:-360,top:310,bottom:610},cursor:{x:60,y:500},peers:[]};
}
test("physical work area accounts for docks, negative coordinates, cursor, and peer bounds",()=>{
  const s=space();
  const floor=surface(s,[],false);
  assert.equal(floor.y,769);
  s.cursor={x:floor.x,y:floor.y};
  const alternative=surface(s,[],false);
  assert.ok(Math.abs(alternative.x-floor.x)>110);
  assert.ok(alternative.x-80>=-990+12 && alternative.x+80<=-12);
  s.peers=[null];
  assert.equal(surface(s,[],false),null);
  s.peers=[{left:-980,right:-10,top:200,bottom:770}];
  assert.equal(surface(s,[],false),null);
});
test("only visible window top edges with enough headroom can be occupied",()=>{
  const s=space();
  const edge={x:-700,y:420,width:400,height:260};
  const cover={x:-800,y:40,width:600,height:550};
  assert.equal(surface(s,[cover,edge],true),null);
  assert.equal(surface(s,[edge,cover],true).y,510);
  assert.equal(surface(s,[{...edge,width:70}],true),null);
  assert.equal(surface(s,[],true),null);
});
test("one manual trip works without opting in, aborts on a pointer and releases the gait",()=>{
  const s=space(), travel=[];
  let next,now=0;
  const runner=createExploration({sample:manual=>{assert.ok(manual);return s;},random:()=>0,clock:()=>now,
    schedule:fn=>{next=fn;return 1;},travel:v=>travel.push(v),move:(x,y)=>{
      const dx=x-s.anchor.x;
      s.bounds.left+=dx;s.bounds.right+=dx;s.anchor={x,y};
      return ++s.revision;
    }});
  runner.once();next();now=800;next();
  assert.ok(s.anchor.x<-440);
  s.cursor={x:s.anchor.x,y:s.anchor.y-50};now=1000;next();
  assert.deepEqual(travel,[true,false]);
  const previous=s.anchor.x;
  now=1400;next();assert.equal(s.anchor.x,previous);
});
test("all authored contact states are connected by transitions",()=>{
  const all=new Set([...library.values()].flatMap(a=>[a.from,a.to]));
  for(const a of all)for(const b of all){
    let contact=a;
    for(const id of transitions(a,b)){
      const clip=library.get(id);
      assert.equal(clip.kind,"transition");assert.equal(clip.from,contact);contact=clip.to;
    }
    assert.equal(contact,b);
  }
});
const idle={activity:"idle",emotion:"neutral",automatic:true,hour:14};
function tick(d,seconds,state=idle){
  for(let i=0;i<Math.round(seconds*60);i++)d.advance(1/60,state);
  return d.snapshot();
}
test("dialogue, cooldown, mood and hour guide each actor independently",()=>{
  const d=new Director(()=>0),quiet=new Director(()=>0);
  d.hear("ありがとう！");
  assert.equal(tick(d,.1).upper,"thanks");
  assert.equal(tick(quiet,.1).upper,null);
  tick(d,5); d.hear("謝謝！");
  assert.equal(tick(d,.1).upper,null);
  d.hear("你好");
  assert.equal(tick(d,.1).upper,"wave");
  tick(d,5);d.hear("謝謝！");
  assert.notEqual(tick(d,.1).upper,"thanks");
  assert.equal(tick(new Director(()=>0),.1,{...idle,emotion:"angry"}).upper,"pout");
  assert.equal(tick(new Director(()=>0),7.1,{...idle,hour:2}).upper,"yawn");
  assert.equal(tick(new Director(()=>0),7.1,idle).upper,"hair");
  assert.notEqual(tick(new Director(()=>.3),7.1,idle).upper,"hair");
});
test("manual performance remains available with natural reactions disabled",()=>{
  const d=new Director(()=>0);
  d.hear("你好");
  assert.equal(tick(d,9,{...idle,automatic:false}).upper,null);
  d.play("wave");
  assert.equal(d.canTravel,true);
  assert.equal(tick(d,.5,{...idle,automatic:false}).upper,"wave");
});