const { test } = require("node:test");
const assert = require("node:assert/strict");
const { KuroIdle, kuroContact } = require("../pet-electron/renderer/src/live2d/kuro-idle.ts");
const { PetLife } = require("../pet-electron/renderer/src/live2d/pet-life.ts");

test("waking, consecutive pokes, soothing and role-local familiarity", () => {
  let now = 0;
  const db = new Map();
  const storage = {getItem:key=>db.get(key),setItem:(k,v)=>db.set(k,v)};
  const create = role=>new PetLife(role,()=>0,()=>now,()=>1,storage);
  const {idle,step} = rig();
  const life = idle.life = create("kuro");
  life.preview("sleep");
  step();
  idle.touch("cheek",1);
  assert.equal(idle.effect(),"exclamation");
  for (const zone of ["nose","cheek"]) {
    now += 600;
    idle.touch(zone,1);
  }
  assert.equal(idle.effect(),"irritation");
  idle.touch("stroke",1);
  assert.equal(idle.effect(),"heart");
  assert.equal(life.irritation,0);
  assert.ok(life.warmth>0);
  assert.equal(create("kuro").familiarity,.012);
  assert.equal(create("yumi").familiarity,0);
  assert.equal(db.size,1);
  now += 3600000;
  life.tick();
  assert.ok(life.warmth<.01);
});

test("work heartbeat expires and quiet mode still permits explicit previews", () => {
  let now=0;
  const life=new PetLife("yumi",()=>.999,()=>now,()=>2);
  life.activity("reading");
  assert.equal(life.take(false,true).beat,"study");
  now=10000;
  life.activity("reading");
  now=34000;
  life.tick();
  assert.equal(life.snapshot().work,"study");
  now=61000;
  life.tick();
  assert.equal(life.snapshot().work,null);
  assert.equal(life.take(false,true).beat,"sleep");
  life.automatic=false;
  life.activity("saved");
  life.peer(1);
  assert.equal(life.take(false,true),undefined);
  life.preview("hum");
  assert.equal(life.take(false,true).beat,"hum");
});

function rig() {
  const names = ["AngleX", "AngleY", "AngleZ", "BodyAngleX", "BodyAngleY", "EyeBallX",
    "EyeLOpen", "EyeROpen", "MouthForm", "MouthOpenY", "10", "5", "Cheek", "6"];
  let frame;
  const model = {
    getParameterCount: () => names.length,
    getParameterId: i => ({ getString: () => "Param" + names[i] }),
    getParameterValueByIndex: i => frame[names[i]],
    setParameterValueByIndex: (i,v) => { frame[names[i]] = v; }
  };
  let time = 0;
  const idle = new KuroIdle(() => 0, () => time);
  idle.bind(model);
  idle.enabled = true;
  const step = (dt = 1 / 30) => {
    frame = Object.fromEntries(names.map(k => [k,0]));
    Object.assign(frame, {EyeROpen:1,MouthOpenY:.7,10:1,5:1});
    idle.apply(model, dt);
    frame.BodyAngleX = 2;
    idle.afterPhysics(model);
    return frame;
  };
  return {idle, step, advance: ms => { time += ms; }};
}

test("dialogue attention leads with the eyes and yields to authored poses without touching lips", () => {
  for (const role of ["kuro", "yumi"]) {
    const { idle, step } = rig();
    idle.life = new PetLife(role, () => 0, () => 0, () => 12);
    idle.enabled = false;
    idle.attention = "thinking";
    const first = step(1/60);
    if (role === "kuro") assert.equal(first.EyeBallX, 0); // performance.json owns ponder
    else assert.ok(first.EyeBallX < -.04 && Math.abs(first.AngleX) < 1.1);
    idle.attention = "listening";
    for (let i = 0; i < 30; i++) step();
    assert.equal(Math.round(step().AngleZ), role === "kuro" ? 0 : 5);
    idle.attention = "preparing";
    for (let i = 0; i < 30; i++) step();
    const ready = step();
    assert.ok(ready.AngleY > 2 && ready.AngleZ * (role === "kuro" ? -1 : 1) > 1);
    assert.equal(ready.MouthOpenY, .7);
    idle.attention = "";
    const release = step();
    assert.ok(release.AngleY > 0 && release.AngleY < ready.AngleY);
    for (let i = 0; i < 30; i++) step();
    assert.equal(step().AngleY, 0);
  }
});

test("idle poses release, respect a closed lid and leave speech and costume channels untouched", () => {
  const { idle, step } = rig();
  const beats = new Set();
  let closed = false;
  let shifted = false;
  const sequence = [];
  let previous;
  for (let i=0; i<1800; i++) {
    const f = step();
    beats.add(idle.snapshot());
    if (previous !== idle.snapshot() && idle.snapshot() !== "quiet") sequence.push(idle.snapshot());
    previous = idle.snapshot();
    shifted ||= f.BodyAngleX < 1;
    assert.equal(f.EyeLOpen,0);
    closed ||= f.EyeROpen < .05;
    assert.deepEqual([f.MouthOpenY,f[10],f[5]],[.7,1,1]);
    assert.ok(Math.abs(f.AngleX)<22 && Math.abs(f.BodyAngleX)<7);
    assert.ok(Object.values(f).every(Number.isFinite));
  }
  assert.ok(closed);
  assert.ok(shifted);
  assert.equal(new Set(sequence.slice(0,5)).size,5);
  assert.notEqual(sequence[4],sequence[5]);
  assert.equal(beats.size,6);
});

test("look cooldown uses wall time, needs fresh movement and ends even if movement continues", () => {
  const { idle, step, advance } = rig();
  const box = { left:100, top:100, width:200, height:600 };
  idle.pointer(-900,150,box);
  step();
  assert.equal(idle.snapshot(),"quiet");
  idle.pointer(300,150,box);
  advance(30*60000);
  idle.pointer(300,150,box);
  assert.equal(idle.snapshot(),"quiet");
  idle.pointer(305,150,box);
  const f = step();
  assert.ok(f.EyeBallX > .24 && f.AngleX < 4);
  for (let i=0; i<80; i++) {
    advance(34);
    idle.pointer(300 - i*2,150,box);
    step();
    if (i>65) assert.notEqual(idle.snapshot(),"pointer");
  }
  idle.pointer(110,190,box);
  assert.equal(idle.snapshot(),"quiet");
  advance(30*60000);
  idle.pointer(120,190,box);
  for (let i=0;i<12;i++) step();
  assert.equal(idle.snapshot(),"pointer");
  idle.enabled = false;
  for (let i=0;i<32;i++) step();
  const rest = step();
  assert.ok(Math.abs(rest.AngleX)<.001 && rest.EyeROpen>.999);
  idle.enabled = true;
  step(180);
  assert.equal(idle.snapshot(),"quiet");
});

test("touch regions scale with the model and respect costume", () => {
  const b = { left:-900,top:40,width:240,height:600 };
  const zone = (u,v,hood=true) => kuroContact(b.left+u*b.width,b.top+v*b.height,b,hood)?.zone;
  assert.equal(zone(.26,.06),"ear");
  assert.equal(zone(.26,.06,false),"pat");
  assert.equal(zone(.5,.13),"pat");
  assert.equal(zone(.32,.18),"cheek");
  assert.equal(zone(.51,.21),"nose");
  assert.equal(zone(.5,.31),"collar");
  assert.equal(zone(.77,.46),"sleeve");
  assert.equal(zone(.47,.8),"notice");
  assert.equal(zone(.4,1.1),undefined);
});

test("petting follows hand motion and yields to speech without opening eyes or changing costume", () => {
  const {idle,step} = rig();
  idle.touch("stroke",1);
  idle.stroke(-1);
  for(let i=0;i<20;i++) step();
  const left=step();
  assert.ok(left.AngleZ>6 && left.EyeROpen<.1 && left.Cheek>.35);
  idle.stroke(1);
  for(let i=0;i<20;i++) step();
  assert.ok(step().AngleZ < -6);
  idle.release(false);
  for(let i=0;i<30;i++) step();
  assert.equal(idle.snapshot(),"quiet");
  idle.touch("cheek",-1);
  for(let i=0;i<8;i++) step();
  const f=step();
  assert.ok(f.EyeROpen<.1 && f.EyeLOpen===0);
  assert.deepEqual([f.MouthOpenY,f[10],f[5]],[.7,1,1]);
  idle.enabled=false;
  for(let i=0;i<35;i++) step();
  assert.equal(step().Cheek,0);
  idle.touch("nose",1);
  idle.enabled=true;
  step();
  assert.equal(idle.snapshot(),"quiet");
});
