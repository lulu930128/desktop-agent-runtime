const { app, BrowserWindow, protocol, net } = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const { registerModelProtocol } = require("../pet-electron/src/main-process/local-model");
const run = process.env.PROJECT_TEST_TEMP;
app.commandLine.appendSwitch("disable-background-timer-throttling");
app.commandLine.appendSwitch("disable-renderer-backgrounding");
if (!run || path.dirname(path.resolve(run)) !== path.resolve(__dirname, "../temp")) throw Error("Use ProjectTestTemp");
protocol.registerSchemesAsPrivileged([{scheme:"kuro-model",privileges:{standard:true,secure:true,supportFetchAPI:true,corsEnabled:true}}]);
const dist = path.join(run,"renderer-dist");
const page = path.join(dist,"index.html");
const fixture = `<script>
// Reproduce the visible pet's frame budget in this hidden test window.
Object.defineProperty(document,"hidden",{get:()=>false});
window.requestAnimationFrame = fn=>setTimeout(()=>fn(performance.now()),16);
window.cancelAnimationFrame = clearTimeout;
window.moves=[]; window.handlers=[];
window.kuroPetElectron = new Proxy({
  getInitialConfig:()=>({baseUrl:"",wsUrl:"ws://fixture",petAnchor:{x:window.screenX+450,y:window.screenY+910},
    petHostBounds:{x:window.screenX,y:window.screenY,width:900,height:960},
    zoomScale:.61, outfit:{outfitId:"hoodie",parameterId:"Param10",value:1},
    presentation:{modelUrl:"kuro-model://local/kuro/"+encodeURIComponent("小黑01.model3.json"),scaleWidth:1.2,confUid:"kuro_01",confName:"test"}}),
  requestPetTransform:v=>moves.push(v.kind),
  startWindowDrag:()=>moves.push("start"), endWindowDrag:()=>moves.push("end"),
  onCommand:handler=>{handlers.push(handler);return ()=>{}}
},{get:(obj,key)=>obj[key]||(()=>{})});
window.WebSocket=class extends EventTarget {
  constructor(){super();window.mockSocket=this;setTimeout(()=>this.dispatchEvent(new Event("open")),5)}
  send(){} close(){}
};
</script>`;
async function exercise() {
  const sleep = ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const snapshot = ()=>window.__kuroLive2DInspector?.getSnapshot();
  for(let n=0;n<180 && (!snapshot()?.modelScreenBounds || snapshot()?.model?.idleBeat!=="quiet");n++) await sleep(75);
  const canvas=document.querySelector("canvas");
  if(!snapshot()?.model?.idleBeat) throw Error("Model unavailable");
  const events=[];
  const captures={};
  async function save(zone) {
    const image=await window.__kuroLive2DPreview.capture({outfitId:"hoodie"});
    if (!image?.startsWith("data:image/png;base64,")) throw Error("Preview unavailable");
    captures[zone]=image.split(",")[1];
  }
  function point(u,v) {
    const b=snapshot().modelScreenBounds;
    return {x:Math.round(b.left+u*b.width),y:Math.round(b.top+v*b.height)};
  }
  function fire(type,p) {
    canvas.dispatchEvent(new PointerEvent(type,{bubbles:true,button:0,pointerId:1,screenX:p.x,screenY:p.y,
      clientX:p.x-window.screenX,clientY:p.y-window.screenY}));
  }
  function check(expected) {
    const got=snapshot().model.idleBeat;
    if(got!==expected) throw Error("Expected "+expected+", got "+got+"; "+JSON.stringify([snapshot().modelScreenBounds,snapshot().renderPerformance,moves]));
    events.push(got);
  }
  await sleep(850);
  for(const [u,v,zone] of [[.5,.105,"pat"],[.35,.195,"cheek"],[.5,.19,"nose"],[.5,.306,"collar"],[.8,.47,"sleeve"],[.32,.08,"ear"],[.39,.69,"notice"]]){
    const p=point(u,v);
    fire("pointerdown",p);fire("pointerup",p);
    await sleep(270);check(zone);
    if (["cheek","ear","pat"].includes(zone)) await save(zone);
  }
  const p=point(.5,.11);
  fire("pointerdown",p);await sleep(430);check("stroke");
  fire("pointermove",{x:p.x+45,y:p.y});await sleep(360);check("stroke");
  await save("stroke");
  fire("pointerup",{x:p.x+45,y:p.y});
  if(moves.length) throw Error("Touch moved pet");
  for(let n=0;n<110 && snapshot().model.idleBeat==="stroke";n++) await sleep(60);
  check("quiet");
  fire("pointerdown",p);fire("pointermove",{x:p.x+22,y:p.y});
  await sleep(100);fire("pointerup",{x:p.x+22,y:p.y});
  if(moves.join(",")!=="start,anchor,end") throw Error("Drag: "+moves);
  for(let n=0;n<50 && snapshot().model.idleBeat==="paused";n++) await sleep(50);
  const corner=point(.005,.005);
  fire("pointerdown",corner);fire("pointerup",corner);
  if(moves.length!==3 || snapshot().model.idleBeat==="ear") throw Error("Transparent hit");
  fire("pointerdown",p);
  fire("pointercancel",p);
  await sleep(420);
  if(snapshot().model.idleBeat==="stroke" || moves.length!==3) throw Error("Cancel did not clear hold "+moves.join(","));
  const expression=(expressionId,parameters)=>handlers.forEach(fn=>fn({type:"expression-set",expressionId,parameters}));
  expression("shy",{ParamCheek:.8});
  await sleep(600);
  check("paused");
  expression("neutral",{});
  await sleep(1050);
  const face=point(.36,.19);
  fire("pointerdown",face); fire("pointerup",face);
  await sleep(640);
  check("cheek");
  if(snapshot().model.parameters.find(p=>p.id==="ParamCheek").value<.1) throw Error("Blush blocked after manual expression");
  return {events,moves,captures};
}
async function showLife(actor) {
  const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const model=()=>window.__kuroLive2DInspector?.getSnapshot()?.model;
  for(let n=0;n<180 && !model()?.life;n++) await sleep(75);
  if (!model()?.life) throw Error("No life data for "+actor);
  const send=data=>handlers.forEach(fn=>fn(data));
  const activity=(activity,id=actor)=>mockSocket.dispatchEvent(new MessageEvent("message",
    {data:JSON.stringify({type:"pet-activity",actor:id,activity})}));
  const beats=[];
  async function verify(beat,effect,ms=220) {
    await sleep(ms);
    const symbol=document.querySelector(".pet-effects[data-effect] svg")?.parentElement?.dataset.effect;
    if(model().idleBeat!==beat || (effect && symbol!==effect))
      throw Error(actor+" expected "+beat+" "+effect+" got "+model().idleBeat+" "+symbol);
    beats.push(beat);
  }
  if (actor==="yumi_01") {
    for (let i=0; i<150 && model().native?.active!=="motion:tear"; i++) await sleep(85);
    if (model().native.active!=="motion:tear" || model().loadedExpressionCount!==17 ||
        model().loadedMotionCount!==2) throw Error("Original idle or sidecar inventory unavailable");
    if (model().parameters.find(p=>p.id==="Paramtear").value!==0) throw Error("Idle forced tears");
  } else await sleep(2750);
  send({type:"peer-speaking",direction:-1});
  await verify("peer","light");
  if (actor==="yumi_01" && model().native.active!=="motion:wave") throw Error("Missing wave");
  activity("reading","foreign");
  if(model().life.work) throw Error("Foreign work");
  activity("reading");
  for(let n=0;n<100 && model().idleBeat==="peer";n++) await sleep(60);
  await verify("study","paper");
  activity("experiment-failure");
  await verify("puzzled","question");
  activity("writing");
  await verify("puzzled","question");
  activity("idle");
  for(const beat of ["peek","doze","wake","bright","ponder","bored","dream","sleep","hum"]) {
    send({type:"pet-preview",beat});
    await verify(beat,beat==="hum"?"notes":beat==="sleep"?"sleep":null,beat==="hum"?720:220);
  }
  const svg=document.querySelector(".pet-effects svg");
  if (!svg.getBoundingClientRect().width || Number(getComputedStyle(svg).opacity)<.5)
    throw Error("Invisible effect for "+actor);
  return beats;
}

async function sampleNative(id) {
  const send=payload=>handlers.forEach(fn=>fn(payload));
  send({type:"pet-native",id});
  await new Promise(resolve=>setTimeout(resolve,id.startsWith("motion:")?1500:700));
  const model=window.__kuroLive2DInspector.getSnapshot().model;
  return Object.fromEntries(model.parameters.map(p=>[p.id,p.value]));
}

async function verifyNative(contents) {
  const expDir=path.resolve(__dirname,"../Open-LLM-VTuber/live2d-models/yumi/exp");
  const effects=fs.readdirSync(expDir).filter(f=>f.endsWith(".exp3.json")).sort().map(file=>{
    const {Parameters}=JSON.parse(fs.readFileSync(path.join(expDir,file),"utf8").replace(/^\uFEFF/,""));
    return {id:"exp:"+file.slice(0,-".exp3.json".length),targets:Parameters.map(p=>p.Id)};
  });
  if(effects.length<17) throw Error("Missing Yuki expression assets");
  for(const target of ["ParamCheekpuff","ParamMouthpucker","ParamJawOpen","ParamBrowXR",
    "ParamBrowXL","ParamBrowAngleL","ParamBrowAngleR"]) {
    effects.push({id:"param:"+target,targets:[target]});
  }
  effects.push({id:"motion:wave",targets:["ParamarmupL"]},{id:"motion:tear",targets:["Paramanime2"]});
  const records=[];
  const failed=[];
  const sample=id=>contents.executeJavaScript("("+sampleNative.toString()+")("+JSON.stringify(id)+")");
  for(const {id,targets} of [...effects,{id:"",targets:[]}]) {
    const values=await sample(id);
    const image="yumi-native-"+String(records.length+1).padStart(2,"0")+".png";
    const frame=await contents.capturePage();
    if(frame.isEmpty()) throw Error("No rendered frame for "+id);
    fs.writeFileSync(path.join(run,image),frame.toPNG());
    const mismatch=id ? targets.filter(k=>!(values[k]>.5)) :
      effects.flatMap(effect=>effect.targets).filter(k=>!(Math.abs(values[k])<.1));
    if(mismatch.length) failed.push({id:id||"reset",values:mismatch.map(k=>[k,values[k]])});
    records.push({id:id||"reset",image,targets,values});
  }
  fs.writeFileSync(path.join(run,"yumi-native.json"),JSON.stringify(records,null,2));
  if(failed.length) throw Error("Yuki parameter mismatch "+JSON.stringify(failed));
  await contents.executeJavaScript(`(async()=>{
    const send=data=>handlers.forEach(fn=>fn(data));
    const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
    const read=()=>window.__kuroLive2DInspector.getSnapshot().model.native.active;
    send({type:"pet-native",id:"exp:拿话筒"});
    await sleep(300);
    if (!read()) throw Error("Missing prop");
    send({type:"expression-set",expressionId:"shy",parameters:{Paramsmileshy:.4}});
    await sleep(400);
    if (read()) throw Error("Manual face did not cancel prop");
    send({type:"expression-set",expressionId:"neutral",parameters:{}});
  })()`);
  console.log("Yuki native previews:",effects.length,"and reset verified");
}

app.whenReady().then(async()=>{
  registerModelProtocol(protocol,net,path.resolve(__dirname,"../Open-LLM-VTuber"));
  fs.writeFileSync(page,fs.readFileSync(page,"utf8").replace("<head>","<head>"+fixture));
  const win=new BrowserWindow({show:false,width:900,height:960,frame:false,webPreferences:{backgroundThrottling:false,offscreen:true}});
  win.webContents.setFrameRate(30);
  win.webContents.on("paint",()=>{});
  win.webContents.on("console-message",(_,level,message)=>{if(level>=2)console.log(message.slice(0,180))});
  await win.loadFile(page);
  const {events,moves,captures}=await win.webContents.executeJavaScript("("+exercise.toString()+")()");
  for(const name of ["cheek","ear","pat","stroke"]) {
    fs.writeFileSync(path.join(run,name+".png"),Buffer.from(captures[name],"base64"));
  }
  console.log(JSON.stringify({events,moves}));
  for (const role of ["kuro","yumi"]) {
    if (role==="yumi") {
      const second=path.join(dist,"second.html");
      const source=fs.readFileSync(page,"utf8");
      fs.writeFileSync(second,source.replace('"kuro-model://local/kuro/"+encodeURIComponent("小黑01.model3.json")',
        '"kuro-model://local/yumi/yumi.model3.json"').replace("kuro_01","yumi_01"));
      await win.loadFile(second);
    }
    const result=await win.webContents.executeJavaScript("("+showLife.toString()+")('"+role+"_01')");
    const frame=await win.webContents.capturePage();
    fs.writeFileSync(path.join(run,role+"-life.png"),frame.toPNG());
    console.log(role,JSON.stringify(result));
    if(role==="yumi") await verifyNative(win.webContents);
  }
  app.exit(0);
}).catch(e=>{console.error(e.message);app.exit(1)});
