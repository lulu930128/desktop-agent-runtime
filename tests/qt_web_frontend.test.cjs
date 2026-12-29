const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('../pet-electron/node_modules/typescript');
const root = path.resolve(__dirname, '../devtools/original-git-web-host-20261010/frontend');
const cache = new Map();
function load(name) {
  const file = path.resolve(root, 'src', name.endsWith('.ts') ? name : name+'.ts');
  if (cache.has(file)) return cache.get(file);
  const output = ts.transpileModule(fs.readFileSync(file, 'utf8'), {compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
  const module = {exports:{}}; cache.set(file,module.exports);
  new Function('require','module','exports',output)((request)=>load(path.relative(path.join(root,'src'),path.resolve(path.dirname(file),request))),module,module.exports);
  return module.exports;
}

test('voice form preserves sparse settings, explicitly resets and discards stale actor drafts', async t=>{
  class Node {
    constructor(){ this.dataset={}; this.children=[]; this.validity={valid:true}; }
    setAttribute(){}
    appendChild(n){ this.children.push(n); n.isConnected=true; }
    contains(n){ return this.children.includes(n); }
    replaceChildren(){ this.children=[]; }
    get valueAsNumber(){ return Number(this.value); }
    find(key){ return this.name===key || this.dataset.voiceAction===key ? this :
      this.children.map(n=>n.find(key)).find(Boolean); }
  }
  class Select extends Node {}
  class Input extends Node {}
  const content=new Node();
  const before={document:global.document,HTMLInputElement:global.HTMLInputElement,HTMLSelectElement:global.HTMLSelectElement};
  t.after(()=>Object.assign(global,before));
  global.HTMLInputElement=Input; global.HTMLSelectElement=Select;
  global.document={createElement:tag=>tag==='input'?new Input():tag==='select'?new Select():new Node(),
    querySelector:sel=>sel==='.settings-content'?content:{textContent:'語音與感知'}};
  const calls=[];
  let actor='kuro_01', change;
  const project=load('voice-controls').installVoiceControls({
    on:(name,handler)=>{change=handler;},
    call:async(method,data)=>{
      calls.push({method,data});
      const voice=actor==='kuro_01'?'kuro':'yuki';
      const fields={speed_factor:{minimum:.6,maximum:1.65,type:'number'},seed:{minimum:-1,maximum:4294967295,type:'integer'}};
      return {ok:true,actor,voice,legacySpeed:1.2,settings:method==='getVoiceControls'?null:data.settings,
        revision:'a'.repeat(64),persisted:true,
        receipt:{identity:{voice,reference:{id:voice}},effective:{speed_factor:1.2},sources:{}},
        capabilities:{fields,presets:{practice:{}},reference:voice,defaults:{speed_factor:1},fixed:{},unsupported:{pitch:'unsupported'}}};
    }
  });
  const tick=()=>new Promise(r=>setImmediate(r));
  const edit=(name,value)=>{const n=content.find(name);n.value=value;n.oninput();};
  const click=async name=>{const n=content.find(name);assert.equal(n.disabled,false);n.onclick();await tick();};
  project(); await tick(); project();
  assert.equal(calls.length,1);
  assert.equal(content.find('save').disabled,true);
  assert.equal(content.find('speed_factor').value,'');
  assert.equal(content.find('seed').step,'1');
  edit('seed','42'); edit('preset','practice');
  await click('resolve');
  assert.deepEqual(calls.at(-1).data,{actor,expectedRevision:'a'.repeat(64),settings:{preset:'practice',seed:42}});
  edit('speed_factor','1.05');
  await click('save');
  assert.deepEqual(calls.at(-1).data.settings,{preset:'practice',speed_factor:1.05,seed:42});
  assert.equal(content.find('save').disabled,true);
  await click('reset'); await click('save');
  assert.deepEqual(calls.at(-1).data.settings,{});
  await click('legacy'); await click('save');
  assert.equal(calls.at(-1).data.settings,null);
  edit('seed','321'); actor='yumi_01'; change(); await tick();
  assert.equal(content.find('seed').value,'');
  assert.equal(content.find('save').disabled,true);
  assert.equal(calls.at(-1).method,'getVoiceControls');
});
test('Core priority order including normal/calendar survives candidate presentation', () => {
  const model = load('canonical-model');
  const data={snapshot:{today:{items:[
    {id:'first',text:'first',source:'calendar',level:'normal'},
    {id:'second',text:'second',source:'study',level:'watch'},
    {id:'third',text:'third',source:'mail',level:'urgent'}]}}};
  assert.deepEqual(model.priorityItems(data).map(v=>v.id),['first','second','third']);
  assert.deepEqual(model.priorityItems(data).map(v=>v.level),['normal','watch','urgent']);
  assert.equal(model.sourceCount(data,'calendar'),1);
  assert.deepEqual(load('work-panel/model').priorityItems(data).map(v=>v.id),['third','second']);
});
test('Core top five is display truncation, never reranking or deduplication', () => {
  const items=Array.from({length:7},(_,i)=>({id:String(i),text:'same',source:'study',level:'normal'}));
  assert.deepEqual(load('canonical-model').priorityItems({snapshot:{today:{items}}}).map(v=>v.id),['0','1','2','3','4']);
});
test('candidate Vite resolver actually replaces only original main model import', async () => {
  const {default:config}=await import(require('node:url').pathToFileURL(path.join(root,'vite.owner.config.mjs')));
  const plugin=config.plugins[0];
  assert.equal(plugin.resolveId('./model',path.join(root,'src/work-panel/main.ts')).replaceAll('\\','/'),path.join(root,'src/canonical-model.ts').replaceAll('\\','/'));
  assert.equal(plugin.resolveId('./work-panel/model',path.join(root,'src/canonical-model.ts')),undefined);
});
test('IME Enter never submits; regular and Shift Enter remain original behavior', () => {
  const {isImeSubmit}=load('owner-presentation');
  assert.equal(isImeSubmit({key:'Enter',isComposing:true,keyCode:13},false),true);
  assert.equal(isImeSubmit({key:'Enter',isComposing:false,keyCode:229},false),true);
  assert.equal(isImeSubmit({key:'Enter',isComposing:false,keyCode:13},true),true);
  assert.equal(isImeSubmit({key:'Enter',isComposing:false,keyCode:13},false),false);
});

test('W7 resize uses CSS viewport bounds for all edges/corners and rejects maximized/invalid geometry', () => {
  const {windowResizeEdge: edge}=load('owner-presentation');
  for (const [x,y,want] of [[0,50,'left'],[99,50,'right'],[50,0,'top'],[50,99,'bottom'],
    [0,0,'top-left'],[99,0,'top-right'],[0,99,'bottom-left'],[99,99,'bottom-right']]) {
    assert.equal(edge(x,y,100,100,false),want);
    assert.equal(edge(x,y,100,100,true),null);
  }
  for(const [x,y,w,h] of [[6,6,100,100],[93,93,100,100],[-1,0,100,100],[100,0,100,100],[0,100,100,100],[NaN,0,100,100],[0,0,Infinity,100],[0,0,0,100]])
    assert.equal(edge(x,y,w,h,false),null);
});

test('W7 trusted header presses, double-click, controls and rail share exactly one transport', async () => {
  const previous={document:global.document,window:global.window,Element:global.Element};
  const listeners={}, events={}, calls=[];
  class Target {
    constructor(kind) { this.kind=kind; }
    closest(selector) {
      if(selector==='.chrome') return this.kind==='header' ? this : null;
      if(selector==='.rail') return this.kind==='rail' ? this : null;
      return selector.includes(this.kind) && !['header','rail','content'].includes(this.kind) ? this : null;
    }
  }
  global.Element=Target;
  global.document={documentElement:{style:{},dataset:{}},addEventListener:(name,fn)=>listeners[name]=fn};
  global.window={innerWidth:1000,innerHeight:700,addEventListener:(name,fn)=>listeners[name]=fn};
  const transport={on:(name,fn)=>events[name]=fn,call:async(method,payload)=>{
    calls.push([method,payload]); return {ok:true,maximized:false,doubleClickInterval:400,startDragDistance:10};
  }};
  try {
    load('owner-presentation').installWindowGestures(transport);
    await Promise.resolve(); calls.length=0;
    const press=(kind='header',patch={})=>{
      const event={isTrusted:true,pointerType:'mouse',isPrimary:true,button:0,buttons:1,target:new Target(kind),
        clientX:500,clientY:25,screenX:600,screenY:100,timeStamp:1000,
        preventDefault(){this.prevented=true;},stopImmediatePropagation(){this.stopped=true;},...patch};
      listeners.pointerdown(event);return event;
    };
    const first=press(); assert.ok(first.prevented && first.stopped);
    press('header',{timeStamp:1200});
    assert.deepEqual(calls.map(x=>x[0]),['startWindowMove','toggleMaximizeWindow']);
    calls.length=0;
    for(const kind of ['button','input','textarea','select','a','label','[contenteditable]','.privacy-indicators','.window-actions','rail','content'])
      assert.equal(press(kind).prevented,undefined);
    for(const patch of [{isTrusted:false},{button:2},{buttons:3},{pointerType:'touch'},{isPrimary:false},{ctrlKey:true}]) press('header',patch);
    assert.equal(calls.length,0);
    press('button',{clientX:0}); assert.equal(calls.length,0);
    press('content',{clientX:0,clientY:0});
    assert.deepEqual(calls,[['startWindowResize',{edge:'top-left'}]]);
    calls.length=0; events.onWindowState({maximized:true});
    press('content',{clientX:0}); assert.equal(calls.length,0);
    press(); listeners.blur(); press('header',{timeStamp:1200});
    assert.deepEqual(calls.map(x=>x[0]),['startWindowMove','startWindowMove']);
  } finally {Object.assign(global,previous);}
});

test('presentation preferences cannot store arbitrary content or survive a new view', () => {
  const {presentationPreferences, installPresentationPreferences}=load('owner-preferences');
  const store=presentationPreferences();
  store.setItem('kuro.work-panel.mode','settings');
  assert.equal(store.getItem('kuro.work-panel.mode'),'settings');
  for (const [key,value] of [['token','private'],['kuro.work-panel.mode','private content'],['__proto__','x']])
    assert.throws(()=>store.setItem(key,value));
  assert.equal(presentationPreferences().length,0);
  const target={};installPresentationPreferences(target);
  for (const key of ['sessionStorage','indexedDB','caches']) assert.throws(()=>target[key],/unavailable/);
  assert.throws(()=>Object.defineProperty(target,'localStorage',{value:{}}));
});

test('all original preferences work while secret/token/PII inputs are refused', () => {
  const {presentationPreferences}=load('owner-preferences');const store=presentationPreferences();
  const values={mode:['chat','today','settings'],source:load('work-panel/model').SOURCE_ORDER.filter(x=>x!=='calendar'),
    'settings-section':['assistant','conversation','perception','tools','pet','diagnostics'],compact:['true','false'],'reduce-motion':['true','false']};
  for (const [name,choices] of Object.entries(values)) for (const value of choices) {
    store.setItem('kuro.work-panel.'+name,value);assert.equal(store.getItem('kuro.work-panel.'+name),value);
  }
  for (const key of [...Object.keys(values).map(k=>'kuro.work-panel.'+k),'secret','token','history','memory','email','authorization'])
    for (const content of ['SYNTHETIC_SECRET_CANARY','Bearer SYNTHETIC_TOKEN','private@example.invalid','SYNTHETIC private message'])
      assert.throws(()=>store.setItem(key,content),e=>e.name==='SecurityError');
  assert.equal(store.length,5);
  const bootstrap=fs.readFileSync(path.join(root,'src/owner-bootstrap.ts'),'utf8');
  assert.ok(bootstrap.indexOf('installPresentationPreferences(window)')<bootstrap.indexOf('await import("./work-panel/main")'));
  const main=fs.readFileSync(path.join(root,'src/work-panel/main.ts'),'utf8');
  const keys=[...new Set([...main.matchAll(/localStorage\.(?:getItem|setItem)\("([^"]+)"/g)].map(m=>m[1]))].sort();
  assert.deepEqual(keys,Object.keys(values).map(k=>'kuro.work-panel.'+k).sort());
  for (const name of ['owner-bootstrap.ts','owner-bridge.ts','owner-presentation.ts','canonical-model.ts'])
    assert.doesNotMatch(fs.readFileSync(path.join(root,'src',name),'utf8'),/localStorage\.(?:setItem|getItem)|QSettings/);
});

function harness(timeout=100) {
  const sent=[]; let response, event;
  const t = new (load('owner-bridge').OwnerTransport)({submit(raw){sent.push(JSON.parse(raw));},response:{connect(cb){response=cb;}},event:{connect(cb){event=cb;}}},timeout);
  const identity={client:'c',actor:'a',history:'h',context:'x',revision:0};
  function reply(result, extra={}) {const req=sent.at(-1); response(JSON.stringify({contract:'kuro.qt.work.v1',id:req.id,expected:req.expected,identity,result,...extra}));}
  return {t,sent,reply,identity,event:value=>event(JSON.stringify(value))};
}

function pinnedBundle() {
  const repo=path.resolve(__dirname,'..');
  const release=fs.readFileSync(path.join(repo,'kuro_launcher/qt_web_release.py'),'utf8');
  const fingerprint=release.match(/fingerprint='([a-f0-9]{64})'/)[1];
  const manifestSha=release.match(/manifest_sha256='([a-f0-9]{64})'/)[1];
  const bundle=path.join(repo,'assets/qt-owner',fingerprint);
  return {bundle,fingerprint,manifestSha};
}

function stagedBundle() {
  const base=fs.realpathSync(process.env.PROJECT_TEST_TEMP);
  const report=JSON.parse(fs.readFileSync(path.join(base,'report.json'),'utf8'));
  assert.equal(report.status,'STAGING_VERIFIED');
  assert.equal(report.productionAdoption,false);
  assert.match(report.fingerprint,/^[a-f0-9]{64}$/);
  const bundle=path.join(base,'assets','qt-owner',report.fingerprint);
  assert.equal(fs.realpathSync(report.directory),bundle);
  return {bundle,fingerprint:report.fingerprint,manifestSha:report.manifestSha256};
}

const staging=process.env.KURO_TEST_STAGED_OWNER==='1';
test((staging?'isolated staged':'source-pinned')+' bundle includes the current banner-removing owner adapter and two-row layout', () => {
  const {createHash}=require('node:crypto');
  const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
  const {bundle,fingerprint,manifestSha}=staging?stagedBundle():pinnedBundle();
  const manifestBytes=fs.readFileSync(path.join(bundle,'candidate-manifest.json'));
  assert.equal(sha(manifestBytes),manifestSha);
  const record=JSON.parse(fs.readFileSync(path.join(bundle,'owner-build.json'),'utf8'));
  assert.equal(record.fingerprint,fingerprint);
  assert.equal(record.manifestSha256,manifestSha);
  for (const name of ['src/owner-presentation.ts','src/voice-controls.ts','src/owner-presentation.css','src/owner-bootstrap.ts','src/calendar-month.ts','src/calendar-panel.ts','work-panel-calendar.patch','work-panel-history.patch']) {
    assert.equal(sha(fs.readFileSync(path.join(root,name))),record.lineage.sources[name],name);
  }
  const assets=Object.entries(JSON.parse(manifestBytes).files).map(([name,digest])=>{
    const bytes=fs.readFileSync(path.join(bundle,name));
    assert.equal(sha(bytes),digest,name);
    return {name,text:bytes.toString('utf8')};
  });
  const js=assets.filter(a=>a.name.endsWith('.js')).map(a=>a.text).join('\n');
  const css=assets.filter(a=>a.name.endsWith('.css')).map(a=>a.text).join('\n');
  assert.ok(/for\((?:const|let) (\w+) of document\.querySelectorAll\(["'`]\[data-runtime-status\]["'`]\)\)\1\.remove\(\)/.test(js),'Built adapter removes banner nodes');
  assert.match(css,/#app \.workspace\{grid-template-rows:var\(--chrome-height\) minmax\(0,\s*1fr\)\}/);
  assert.match(css,/#app \.workspace>\.stage\{grid-row:2\}/);
  // Original renderer stays immutable; DOM behavior is exercised by the Qt fixture.
  assert.match(fs.readFileSync(path.join(root,'src/work-panel/main.ts'),'utf8'),/data-runtime-status/);
});

test('throwing state listener cannot orphan the already accepted owner reply', async () => {
  const h=harness(5);const hello=h.t.hello();h.reply({ok:true});await hello;
  h.t.on('onState',()=>{throw new TypeError('SYNTHETIC listener');});
  const pending=h.t.call('getState');
  assert.throws(()=>h.reply({ok:true}),TypeError); // Error is still observable, never swallowed.
  const result=await Promise.race([pending,new Promise(resolve=>setTimeout(()=>resolve({orphaned:true}),30))]);
  assert.equal(result.orphaned,undefined);
  assert.equal(result.ok,true);
  assert.equal(h.sent.length,2); // No retry.
});
test('bootstrap handshake precedes every owner method; no fallback', async () => {
  const h=harness();
  assert.equal((await h.t.call('getState')).error,'owner_not_ready');
  const p=h.t.hello();h.reply({ok:true});await p;
  const bridge=load('owner-bridge').makeOwnerBridge(h.t);
  const result=bridge.schedule('materialize',{through:'2026-10-11'});
  assert.deepEqual(h.sent.at(-1).payload,{action:'materialize',payload:{through:'2026-10-11'}});
  h.reply({ok:false,error:'materialize_owned_by_core_scheduler'});
  assert.equal((await result).ok,false);
});
test('every WorkPanelBridge method is explicitly bound', () => {
  const declared=fs.readFileSync(path.join(root,'src/work-panel/types.ts'),'utf8').split('export interface WorkPanelBridge {')[1].split('\n}')[0];
  const names=Array.from(declared.matchAll(/^  (\w+)\(/gm),m=>m[1]);
  const bridge=load('owner-bridge').makeOwnerBridge({call(){},on(){}});
  // The pinned original WorkPanelBridge is extended by HistoryBridge in the owner.
  assert.deepEqual(Object.keys(bridge).sort(),[...names,'historyProjects','onWorkspaceHistory','readAloud'].sort());
  for (const method of ['onWorkspaceHistory','readAloud']) assert.equal(typeof bridge[method], 'function');
  assert.equal(typeof bridge.historyProjects, 'function');
});

test('notification writes require advertised Core contract and a fresh revision', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  const bridge=load('owner-bridge').makeOwnerBridge(h.t);
  const command={action:'dismiss',id:'fixture',confirmed:true};
  assert.equal((await bridge.schedule('notification-action',command)).ok,false);
  assert.equal(h.sent.length,1);
  const read=bridge.schedule('notifications');
  h.reply({ok:true,consumerWriteContract:'kuro.core.notification-command.v1',items:[{id:'fixture',revision:'a'.repeat(64)}]});await read;
  const write=bridge.schedule('notification-action',command);
  assert.equal(h.sent.at(-1).payload.payload.expectedRevision,'a'.repeat(64));
  assert.ok(h.sent.at(-1).payload.payload.idempotencyKey);
  h.reply({ok:false,unknownResult:true,retry:false});await write;
  const count=h.sent.length;
  assert.equal((await bridge.schedule('notification-action',command)).ok,false);
  assert.equal(h.sent.length,count);
});
test('timeout returns unknown without retransmission', async () => {
  const h=harness(5);const hello=h.t.hello();h.reply({ok:true});await hello;
  const result=await h.t.call('sendText',{text:'SYNTHETIC',attachments:[]});
  assert.equal(result.unknownResult,true);assert.equal(h.sent.length,2);
});
test('stale mutation response retains backend unknown-result semantics', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  const pending=h.t.call('sendText',{text:'SYNTHETIC',attachments:[]});
  h.reply({ok:false,error:'context_changed_during_operation',unknownResult:true,retry:false},
    {identity:{...h.identity,context:'new',revision:1}});
  const result=await pending;
  assert.equal(result.error,'stale_context');assert.equal(result.unknownResult,true);assert.equal(result.retry,false);
});
test('polled Today failure retains same-scope data with a transport-stale marker', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  const seen=[];h.t.on('onData',v=>seen.push(v));
  h.event({contract:'kuro.qt.work.v1',identity:h.identity,name:'onData',value:{ok:true,canonical:{generatedAt:'SYNTHETIC'}}});
  h.event({contract:'kuro.qt.work.v1',identity:h.identity,name:'onData',value:{ok:false,error:'offline'}});
  assert.equal(seen.at(-1).transportStale,true);assert.equal(seen.at(-1).ok,false);
  assert.equal(seen.at(-1).canonical.generatedAt,'SYNTHETIC');
  h.event({contract:'kuro.qt.work.v1',identity:{...h.identity,context:'new',revision:1},name:'onData',value:{ok:false,error:'offline'}});
  assert.equal(seen.at(-1).canonical,undefined);
});
test('old responses cannot overwrite a newer event identity', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  const request=h.t.call('getData');
  h.event({contract:'kuro.qt.work.v1',name:'onChatState',identity:{...h.identity,actor:'new',revision:1},value:{}});
  h.reply({ok:true});assert.equal((await request).error,'stale_response');assert.equal(h.t.identity.actor,'new');
});
test('callback unsubscribe and malformed events are bounded', async () => {
  const h=harness();let calls=0;const stop=h.t.on('onState',()=>calls++);
  const e={contract:'kuro.qt.work.v1',name:'onState',identity:h.identity,value:{ok:true}};
  h.event(e);stop();h.event(e);h.event({...e,identity:{}});assert.equal(calls,1);
});

test('Today failure preserves same-context stale evidence but never another context cache', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  let request=h.t.call('getData');h.reply({ok:true,canonical:{fixture:'SYNTHETIC'}});await request;
  request=h.t.call('getData');h.reply({ok:false,error:'offline'});
  assert.equal((await request).transportStale,true);
  const changed={...h.identity,actor:'new',revision:1};
  h.event({contract:'kuro.qt.work.v1',name:'onChatState',identity:changed,value:{}});
  request=h.t.call('getData');h.reply({ok:false,error:'offline'},{identity:changed});
  assert.equal((await request).canonical,undefined);
});

test('notification review expires when owner context changes', async () => {
  const h=harness();const hello=h.t.hello();h.reply({ok:true});await hello;
  const bridge=load('owner-bridge').makeOwnerBridge(h.t);
  const read=bridge.schedule('notifications');
  h.reply({ok:true,consumerWriteContract:'kuro.core.notification-command.v1',items:[{id:'fixture',revision:'a'.repeat(64)}]});await read;
  h.event({contract:'kuro.qt.work.v1',name:'onChatState',identity:{...h.identity,context:'new',revision:1},value:{}});
  const count=h.sent.length;
  const result=await bridge.schedule('notification-action',{action:'dismiss',id:'fixture'});
  assert.equal(result.ok,false);assert.equal(h.sent.length,count);
});

test('G1 original Pet hints reduce to canonical IDs and never grant extra controls', async () => {
  const calls=[];
  const bridge=load('owner-bridge').makeOwnerBridge({call:async(...args)=>{calls.push(args);return {ok:true};},on(){}});
  await bridge.control('set-outfit',{outfitId:'hoodie',parameterId:'Param10',value:1});
  await bridge.control('set-expression',{expressionId:'neutral',expressionLabel:'SYNTHETIC',parameters:{arbitrary:999}});
  assert.deepEqual(calls,[['control',{action:'set-outfit',payload:{outfitId:'hoodie'}}],['control',{action:'set-expression',payload:{expressionId:'neutral'}}]]);
  for(const payload of [{outfitId:'hoodie',value:0},{outfitId:'hoodie',parameterId:'other'},{outfitId:'normal',unexpected:true}])
    assert.equal((await bridge.control('set-outfit',payload)).ok,false);
  assert.equal(calls.length,2);
});

test('G1 frontend attachment limits agree with native caps before submitting', async () => {
  const {attachmentError}=load('owner-bridge');
  const item={kind:'text',mime_type:'text/plain',size:1,data:'data:text/plain;base64,QQ=='};
  assert.equal(attachmentError([item]),null);
  assert.equal(attachmentError(Array(7).fill(item)),'attachments_limit');
  assert.equal(attachmentError([{...item,size:4*1024*1024+1}]),'attachment_size');
  assert.equal(attachmentError(Array(3).fill({...item,size:3*1024*1024})),'attachments_total_limit');
  assert.ok(attachmentError([{...item,mime_type:'application/zip'}]));
  const calls=[];
  const bridge=load('owner-bridge').makeOwnerBridge({call:async(...args)=>calls.push(args),on(){}});
  assert.equal((await bridge.sendText('SYNTHETIC',[{...item,size:NaN}])).ok,false);
  assert.equal(calls.length,0);
});

test('Today distinguishes unknown counts, disabled observations and dated items', () => {
  const {visibleCount, sourceNote} = load('today-sources');
  const model = load('canonical-model');
  const jp = {sourceId:'japanese_study',evidenceCount:40,itemCount:39,returnedCount:39,staleItemCount:20,
    availability:'partial',connection:'connected',freshness:'current',limitations:['bounded_page_may_be_partial']};
  const en = {sourceId:'english_study',evidenceCount:0,availability:'partial',freshness:'unknown',
    connection:'connected',limitations:['source_observed_at_missing']};
  const mail = {sourceId:'mail',evidenceCount:null,availability:'auth_required',connection:'disconnected'};
  const omi = {sourceId:'omi',enabled:false,executionAvailable:false};
  const data = {ok:true,canonical:{complete:false,sourceOverview:[jp,en,mail,omi]}};
  assert.equal(visibleCount(en,0),'0');
  assert.equal(visibleCount(mail,0),'—');
  assert.equal(visibleCount(omi,0),'—');
  assert.equal(visibleCount(jp,39),'39');
  assert.match(sourceNote(data,'japanese_study'),/40.*39.*20.*過期.*還有其他項目/);
  assert.match(sourceNote(data,'english_study'),/沒有待辦.*未提供觀察時間/);
  assert.match(sourceNote(data,'mail'),/需要授權/);
  assert.match(sourceNote(data,'all'),/Gmail.*需要授權.*20 筆資料已過期/);
  assert.match(sourceNote({...data,transportStale:true},'english_study'),/讀取失敗/);
  assert.match(sourceNote(data,'omi'),/停用/);
  const item={text:'sample',source:'japanese_study',summary:'sample detail',meta:'source_stale',stale:true};
  const [view]=model.todayItems({snapshot:{today:{items:[item]}}});
  assert.match(view.meta,/資料已過期.*sample detail/);
  assert.doesNotMatch(view.meta,/source_stale/);
});
