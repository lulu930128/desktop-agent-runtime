// Real workspace and owner bridge modules, fake timers and an isolated Qt transport.
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const ts=require("../pet-electron/node_modules/typescript");

class Element {
  constructor(text="",cls=""){this.textContent=text; this.className=cls;this.children=[];this.classList={toggle(){}};}
  setAttribute(){}
  contains(item){return this.children.includes(item);}
  append(...items){this.children.push(...items);}
}

function harness() {
  const node=(_,text,cls)=>new Element(text,cls);
  const button=(text,onclick,cls)=>Object.assign(new Element(text,cls),{onclick});
  const header=new Element(), timers=new Map(), intervals=new Map(), listeners={};
  const calls=[], views=[];
  let id=0;
  const runtime={require:()=>({button,node,modes:{},panels:{}}),
    crypto:{randomUUID:()=>String(++id)},clearTimeout:key=>timers.delete(key),
    MutationObserver:class{observe(){}},
    window:{setInterval:(fn,ms)=>intervals.set(ms,fn),setTimeout:(fn,ms)=>{
      if(ms===100) timers.set(++id,fn); return id;}},
    document:{body:new Element(),querySelector:()=>header,addEventListener(){}}};
  function load(name) {
    const file=path.join(__dirname,"../devtools/original-git-web-host-20261010/frontend/src",name+".ts");
    const source=ts.transpileModule(fs.readFileSync(file,"utf8"),{
      compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}});
    const context={exports:{},...runtime};
    vm.runInNewContext(source.outputText,context);
    return context.exports;
  }
  const t={workspaceRequest:"",identity:{actor:"k",history:"h",client:"1",revision:1,context:"test"},
    on:(key,fn)=>(listeners[key]??=[]).push(fn),
    notify:(key,val)=>(listeners[key]||[]).forEach(fn=>fn(val)),
    call:async(method,payload)=>{
      if(method==="sendText")return {ok:true,request:"new"};
      const {op,args}=payload;
      calls.push({op,...args});
      if(op==="voice")return h.voice(args);
      if(op==="get")return h.page(args);
      if(op==="receipt")return h.receipt(args);
      return {ok:true,data:{}};
    }};
  const bridge=load("owner-bridge").makeOwnerBridge(t);
  bridge.onWorkspaceHistory(v=>views.push(v));
  load("workspace").installWorkspace(t);
  const h={t,bridge,views,calls,
    older:header.children[0].children.find(c=>c.className==="ws-older"),
    voice:({actor})=>({ok:true,data:{current:{actor,history:"h"}}}),
    page:({actor})=>page(actor,"replace","r",1,[1]),
    tick:ms=>intervals.get(ms)(),
    change:()=>{t.identity={...t.identity,actor:"y",revision:2};t.workspaceRequest="";
      t.notify("onIdentityChange",t.identity);},
    flush:async()=>{assert.equal(timers.size,1); const fn=timers.values().next().value;timers.clear();await fn();}};
  return h;
}
const row=(actor,request,state="finished")=>({actor,history:"h",request,state,tools:[{name:"tool-"+request}]});
const page=(actor,mode,revision,total,ids,receipts=[],before=null)=>({ok:true,data:{
  actor,history:"h",project:"",mode,revision,total,before,receipts,timeline:ids.map(id=>({message_id:String(id),content:"same"}))}});
function deferred(){
  let resolve;
  return {promise:new Promise(r=>{resolve=r;}),finish:resolve};
}

test("append racing prepend preserves cursor, equal rows and exact old tool receipts",async()=>{
  const h=harness();
  const pages=[page("k","replace","a",4,[3,4],[row("k","two")],3),
    page("k","append","b",6,[5,6],[row("k","three")]),
    page("k","prepend","b",6,[1,2],[row("k","three"),row("k","one")])];
  h.page=()=>pages.shift();
  await h.flush();
  assert.equal(h.older.hidden,false);
  h.older.onclick();
  await h.flush();await h.flush();
  assert.deepEqual(h.calls.filter(c=>c.op==="get").map(c=>[c.page,c.revision,c.before]),
    [[60,undefined,undefined],[60,"a",3],[60,"b",3]]);
  assert.equal(h.older.hidden,true);
  const latest=h.views.at(-1);
  assert.equal(latest.timeline.map(r=>r.message_id).join(),"1,2,3,4,5,6");
  assert.equal(latest.receipts.map(r=>r.tools[0].name).join(),"tool-three,tool-two,tool-one");
  h.page=()=>page("k","unchanged","b",6,[]);
  h.t.notify("onHistoryReadState",{state:"ready"});await h.flush();
  assert.equal(h.views.at(-1).timeline.length,6);
});

test("reconnect and delayed prepend cannot publish another actor's history",async()=>{
  const h=harness(), old=deferred();
  h.page=({actor,before})=>actor==="y"?page("y","replace","new",1,[9]):
    before?old.promise:page("k","replace","a",4,[3,4],[],3);
  await h.flush();h.older.onclick();const delay=h.flush();h.change();
  old.finish(page("k","prepend","a",4,[1,2]));await delay;await h.flush();
  assert.equal(h.views.map(v=>v.actor).join(),"k,y");
  assert.equal(h.views.at(-1).timeline.length,1);
  assert.equal(h.calls.filter(c=>c.op==="get").at(-1).before,undefined);
});

test("exact pending receipt, temporary outage, terminal revision, bridge accepts next send",async()=>{
  const h=harness();
  h.page=()=>page("k","replace","a",1,[1],[row("k","r","pending")]);
  await h.flush();
  assert.equal((await h.bridge.sendText("wait",[])).ok,false);
  h.receipt=()=>({ok:false,error:"WORKSPACE_UNCONFIRMED"});
  h.tick(900);await h.flush();
  assert.equal(h.t.workspaceRequest,"r");
  h.page=()=>page("k","unchanged","a",1,[]);
  h.tick(900);await h.flush();
  const before=h.calls.length;
  h.receipt=()=>({ok:true,data:row("k","r","pending")});
  h.tick(900);await h.flush();
  assert.deepEqual(h.calls.slice(before),[{op:"receipt",actor:"k",history:"h",request:"r"}]);
  h.receipt=()=>({ok:true,data:row("k","r")});
  h.page=()=>page("k","append","b",2,[2],[row("k","r")]);
  h.tick(900);await h.flush();
  assert.equal(h.t.workspaceRequest,"");
  assert.equal(h.views.at(-1).timeline.length,2);
  assert.equal((await h.bridge.sendText("next",[])).ok,true);
  assert.equal(h.t.workspaceRequest,"new");
});

test("oversize pages reduce size without changing the anchor",async()=>{
  const h=harness();
  h.page=({page:size})=>size>15 ? {ok:false,error:"WORKSPACE_RESPONSE_TOO_LARGE"}:
    page("k","replace","r",1,[1]);
  await h.flush();
  assert.deepEqual(h.calls.filter(c=>c.op==="get").map(c=>c.page),[60,30,15]);
  assert.equal(h.views.length,1);
});

test("terminal receipt releases pending and repairs failed then unchanged page",async()=>{
  const h=harness();
  h.page=()=>page("k","replace","a",1,[1],[row("k","r","pending")]);
  await h.flush();
  h.receipt=()=>({ok:true,data:row("k","r")});
  h.page=()=>({ok:false,error:"WORKSPACE_UNCONFIRMED"});
  h.tick(900);await h.flush();
  assert.equal(h.t.workspaceRequest,"");
  assert.equal(h.views.at(-1).receipts[0].state,"finished");
  h.page=({revision})=>revision?page("k","unchanged","a",1,[]):
    page("k","replace","b",2,[1,2],[row("k","r")]);
  h.tick(900);await h.flush();
  assert.equal(h.views.at(-1).timeline.length,2);
  assert.equal((await h.bridge.sendText("next",[])).ok,true);
});

test("UNKNOWN checks fresh page rather than stale pending; no automatic send",async()=>{
  const h=harness();
  h.page=()=>page("k","replace","a",1,[1],[row("k","r","pending")]);
  await h.flush();
  h.receipt=()=>({ok:false,error:"UNKNOWN"});
  h.page=({revision})=>{assert.equal(revision,undefined);return page("k","replace","b",2,[1,2],[row("k","r")]);};
  h.tick(900);await h.flush();
  assert.equal(h.views.at(-1).receipts[0].state,"finished");
  assert.equal(h.t.workspaceRequest,"");
  assert.equal(h.calls.filter(c=>c.op==="receipt").length,1);
});

test("lost focus reply reads current first, keeps pin and retries only if undelivered",async()=>{
  for(const delivered of [false,true]){
    const h=harness(), pinned={actor:"y",history:"fixed"};
    let current=null;
    h.voice=({actor,history,action})=>{
      if(action==="focus"){
        if(delivered)current={actor,history};
        return {ok:false,error:"timeout",unknownResult:true};
      }
      return {ok:true,data:{current,pinned,focus:pinned}};
    };
    await h.flush();
    assert.deepEqual(h.calls.filter(c=>c.op==="voice").map(c=>c.action),["status","focus","status"]);
    h.tick(4000);await h.flush();
    assert.equal(h.calls.filter(c=>c.action==="focus").length,delivered?1:2);
    assert.equal(h.calls.filter(c=>c.action==="unpin").length,0);
  }
});

test("a stale focus response cannot overwrite the newer selection",async()=>{
  const h=harness(), delayed=deferred(), called=deferred();
  h.voice=({actor,action})=>{
    if(action==="status")return {ok:true,data:{current:null}};
    if(actor==="k"){called.finish();return delayed.promise;}
    return {ok:true,data:{current:{actor,history:"h"}}};
  };
  const inflight=h.flush();
  await called.promise;h.change();
  delayed.finish({ok:true,data:{current:{actor:"k",history:"h"}}});
  await inflight;await h.flush();
  assert.deepEqual(h.calls.filter(c=>c.action==="focus").map(c=>c.actor),["k","y"]);
});
