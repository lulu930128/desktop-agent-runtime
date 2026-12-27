const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {createRequire} = require("node:module");
const {compileFunction} = require("node:vm");
const path = require("node:path");
const ts = require("../pet-electron/node_modules/typescript");
const {Object3D, Vector3} = require("../pet-electron/renderer/node_modules/three");
const actions = require("../pet-electron/src/vrm-actions.json");

function load(file) {
  const root = path.resolve(__dirname,"../pet-electron/renderer/src/avatar3d",file+".ts");
  const src = ts.transpileModule(readFileSync(root,"utf8"), { compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true
  }}).outputText;
  const local = createRequire(root);
  const out = {};
  compileFunction(src,["require","exports"],{filename:root})(
    key => key.startsWith("./") ? load(key) : local(key),out);
  return out;
}
const {Performance} = load("performance");
test("VRM parks the thinking pose for preparation and never replays interrupted speech", () => {
  const { Director } = load("director");
  const d = new Director(() => 0);
  const tick = activity => d.advance(.05, {activity, emotion:"neutral", hour:12, automatic:true}).upper;
  assert.equal(tick("thinking").id, "ponder");
  for (let i = 0; i < 8; i++) tick("thinking");
  d.hear("hello");
  const attack = tick("preparing");
  assert.ok(attack.fade > 0 && attack.fade < 1);
  for (let i = 0; i < 5; i++) tick("preparing");
  assert.equal(tick("preparing"), undefined);
  assert.equal(tick("speaking").id, "wave");
  d.hear("sorry");
  const release = tick("interrupted");
  assert.equal(release.id, "wave");
  assert.ok(release.fade < 1);
  for (let i = 0; i < 6; i++) tick("interrupted");
  assert.equal(tick("idle"), undefined);
  assert.equal(tick("listening").id, "listen");
  d.hear("sorry");
  d.interrupt(); // No render between stop and the next turn.
  for (let i = 0; i < 6; i++) tick("thinking");
  assert.notEqual(d.snapshot().upper, "bow");
  const explicit = new Director();
  explicit.play("wave");
  assert.equal(explicit.advance(.05, {activity:"interrupted",emotion:"neutral",automatic:true}).upper.fade, undefined);
});
function mannequin(scale=1, fingers=true) {
  const bones = {}, weights = {};
  function add(id,parent,x,y,z=0) {
    const b = bones[id] = new Object3D();
    b.position.set(x*scale,y*scale,z*scale);
    if (parent) bones[parent].add(b);
  }
  add("hips",null,0,1);
  add("spine","hips",0,.14);
  add("chest","spine",0,.17);
  add("head","chest",0,.27);
  for (const [name,s] of [["left",1],["right",-1]]) {
    add(name+"UpperLeg","hips",.1*s,-.065);
    add(name+"LowerLeg",name+"UpperLeg",0,-.443,.025);
    add(name+"Foot",name+"LowerLeg",0,-.405,-.025);
    add(name+"UpperArm","chest",.17*s,.11);
    add(name+"LowerArm",name+"UpperArm",.25*s,0);
    add(name+"Hand",name+"LowerArm",.22*s,0);
    if (fingers) for (const digit of ["Index","Middle","Ring","Little"]) {
      add(name+digit+"Proximal",name+"Hand",s*.065,0);
    }
  }
  const motion = new Performance({
    humanoid: {getNormalizedBoneNode:key=>bones[key] || null},
    expressionManager: { getExpression:()=>true, setValue:(id,w)=>{weights[id]=w;} }
  });
  function frame(sample, yaw=0) {
    bones.chest.rotation.set(0,0,0);
    bones.head.rotation.set(0,0,0);
    motion.update({time:1,delta:1/60,gesture:0,activity:"idle",emotion:"neutral",automatic:false,sample,yaw});
    bones.hips.updateMatrixWorld(true);
  }
  return {bones,weights,motion,frame};
}

test("each menu action produces finite joint transforms with and without fingers",()=>{
  assert.equal(new Set(actions.map(a=>a.id)).size, actions.length);
  for (const scale of [.62,1.34]) {
    const {frame,bones} = mannequin(scale,scale>1);
    for (const clip of actions) {
      for (let i=0;i<=40;i++) {
        const pose={id:clip.id,phase:i/40};
        frame(clip.layer === "upper" ? {base:{id:"idle",phase:0},upper:pose} : {base:pose});
        for (const node of Object.values(bones)) {
          assert.ok(node.matrixWorld.elements.every(Number.isFinite),clip.id);
          assert.ok(Math.abs(node.quaternion.length()-1)<1e-5,clip.id);
        }
      }
    }
  }
});

test("local walks stay planted through the stride and return to the exact anchor from three camera angles",()=>{
  for (const id of ["stroll","dash"]) for (const yaw of [0,Math.PI/2,Math.PI*1.85]) {
    const {frame,bones,motion}=mannequin();
    const start=bones.hips.position.clone(), axis=new Vector3(Math.cos(yaw),0,-Math.sin(yaw));
    let peak=0, slip=0, count=0;
    for (let i=0;i<=240;i++) {
      frame({base:{id,phase:i/240}},yaw);
      const travel=bones.hips.position.clone().sub(start).dot(axis);
      peak=Math.max(peak,travel);
      slip=Math.max(slip,motion.info().footError);
      count+=motion.info().planted;
    }
    assert.ok(peak>.55,id);
    assert.ok(count>150,id);
    assert.ok(slip<.01,id+" error "+slip);
    assert.ok(bones.hips.position.distanceTo(start)<1e-6);
    assert.ok(bones.hips.quaternion.angleTo(new Object3D().quaternion)<1e-6);
  }
});

test("pointing leaves the index extended, corrective shapes and finger curls release",()=>{
  const {frame,bones,weights,motion}=mannequin();
  const pose=id=>frame({base:{id:"idle",phase:.5},upper:{id,phase:.5}});
  pose("pointRight");
  assert.ok(bones.leftRingProximal.rotation.y>.3);
  assert.equal(bones.leftIndexProximal.rotation.y,0);
  assert.equal(bones.rightRingProximal.rotation.y,0);
  pose("wave");
  assert.ok(weights.greetFold>.5);
  pose("yawn");
  assert.ok(motion.details.mouth>.5);
  frame({base:{id:"idle",phase:.5}});
  assert.equal(motion.details.mouth,0);
  assert.ok(Object.values(weights).every(v=>v===0));
  assert.equal(bones.leftRingProximal.rotation.y,0);
});

test("idle -> seat -> sleep -> wake -> stand -> walk + wave -> idle",()=>{
  const {motion,frame}=mannequin();
  const advance=n=>{for(let i=0;i<n*60;i++)frame();};
  assert.equal(motion.canTravel,true);
  assert.ok(motion.play("躺下"));
  advance(4);
  assert.equal(motion.info().base,"sleep");
  assert.equal(motion.info().closed,1);
  assert.equal(motion.canTravel,false);
  motion.play("走路");
  advance(.1);
  assert.equal(motion.info().base,"wake");
  advance(3.6);
  assert.equal(motion.info().base,"stroll");
  motion.play("揮手");
  advance(.5);
  assert.equal(motion.info().upper,"wave");
  advance(5);
  assert.equal(motion.canTravel,true);
  assert.equal(motion.active,false);
});

test("turning points both feet with the hips and a wave clears shoulder height",()=>{
  const {bones,frame}=mannequin();
  const pos=bone=>bone.getWorldPosition(new Vector3());
  for (const phase of [.25,.5,.75]) {
    frame({base:{id:"spin",phase},upper:{id:"wave",phase:.5}});
    const forward=bones.hips.getWorldDirection(new Vector3());
    for (const foot of [bones.leftFoot,bones.rightFoot]) {
      assert.ok(foot.getWorldDirection(new Vector3()).dot(forward)>.93);
    }
    assert.ok(pos(bones.leftHand).y > pos(bones.leftUpperArm).y+.06);
  }
});

test("automatic cues respect idle preference and release without snapping",()=>{
  const {Director}=load("director");
  const d=new Director(()=>0);
  const step=automatic=>d.advance(.05,{activity:"idle",emotion:"neutral",hour:12,automatic});
  d.hear("こんにちは");
  assert.equal(step(false).upper,undefined);
  assert.equal(step(true).upper,undefined);
  d.hear("謝謝");
  assert.equal(step(true).upper.id,"thanks");
  for(let i=0;i<18;i++)step(true);
  const blend=step(false).upper;
  assert.ok(blend.fade>0 && blend.fade<1);
  for(let i=0;i<5;i++)step(false);
  assert.equal(d.snapshot().upper,null);
  assert.ok(d.play("sleep"));
  for(let i=0;i<90;i++)step(false);
  assert.equal(d.snapshot().base,"sleep");
  assert.ok(d.play("wave"));
  assert.equal(step(false).base.id,"wake");
  for(let i=0;i<46;i++)step(false);
  assert.equal(d.snapshot().upper,"wave");
});
