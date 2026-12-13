const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const ts = require('../pet-electron/node_modules/typescript');
const source = fs.readFileSync('devtools/original-git-web-host-20261010/frontend/src/owner-presentation.ts','utf8');
const compiled = ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2020,module:ts.ModuleKind.CommonJS}}).outputText;
const loaded = {exports:{}};
new Function('exports','module',compiled)(loaded.exports,loaded);
const {sourceCopy,reasonLabel,saveToolSetting,validToolSettings,toolAccessNotice} = loaded.exports;
const policy = JSON.parse(fs.readFileSync('Open-LLM-VTuber/tool_policy.json','utf8'));
const initial = {ok:true,contract:'kuro.tool-policy-settings.v1',digest:'a'.repeat(64),runtime_adoption:'UNVERIFIED',confirmation_available:false,
  catalog:{toolNames:Object.keys(policy.tools),groups:Object.fromEntries(Object.keys(policy.tools).map(name=>[name.split('::')[0],'測試服務']))},
  tools:Object.entries(policy.tools).map(([name,row])=>({name,label:'測試功能',description:'合成用途',service:name.split('::')[0],serviceLabel:'測試服務',mode:row.mode,enabled:true,allowed:row.mode==='read_only'}))};

test('source overview distinguishes empty limited missing offline auth stale and auto blocked',()=>{
  const base={sourceId:'english_study',enabled:true,availability:'available',connection:'connected',freshness:'current',evidenceCount:0};
  assert.match(sourceCopy(base),/沒有待辦/);
  assert.match(sourceCopy({...base,availability:'partial'}),/仍有限制/);
  assert.match(sourceCopy({...base,availability:'missing',evidenceCount:null}),/不代表零筆/);
  assert.match(sourceCopy({...base,connection:'disconnected'}),/未連線/);
  assert.match(sourceCopy({...base,availability:'auth_required'}),/需要授權/);
  assert.match(sourceCopy({...base,freshness:'stale'}),/已過期/);
  assert.match(sourceCopy({...base,enabled:false}),/已停用/);
  assert.match(sourceCopy({...base,sourceId:'omi',enabled:false,executionAvailable:false}),/不會排程/);
  assert.match(reasonLabel('source_observed_at_missing'),/未提供觀察時間/);
  assert.match(reasonLabel('future_unknown_reason'),/診斷/);
});

test('policy UI writes only boolean plus CAS and verifies GET without adoption claim',async()=>{
  assert.equal(validToolSettings(initial),true);
  const name=initial.tools[0].name;
  const written={...initial,digest:'b'.repeat(64),persisted:true,tools:initial.tools.map(r=>({...r,enabled:r.name!==name}))};
  const calls=[];
  const result=await saveToolSetting({call:async(method,payload)=>{calls.push([method,payload]);return written;}},initial,name,false);
  assert.equal(result.digest,written.digest);
  assert.deepEqual(calls.map(r=>r[0]),['updateToolPolicy','getTools']);
  assert.deepEqual(calls[0][1],{name,enabled:false,expectedDigest:initial.digest});
  assert.equal(validToolSettings({...initial,runtime_adoption:'VERIFIED'}),false);
});

test('policy UI accepts the canonical inventory without a fixed legacy count',()=>{
  assert.equal(initial.tools.length,Object.keys(policy.tools).length);
  assert.ok(Object.keys(initial.catalog.groups).length>=5);
  assert.equal(validToolSettings({...initial,tools:initial.tools.slice(1)}),false);
  assert.equal(validToolSettings({...initial,catalog:{...initial.catalog,groups:{}}}),false);
  const dynamic = Array.from({length:181},(_,i)=>({...initial.tools[0],service:'project-workspace',
    serviceLabel:'專案',name:'project-workspace::tool_'+i,mode:'owner'}));
  assert.equal(validToolSettings({...initial,tools:dynamic,catalog:{toolNames:dynamic.map(r=>r.name),
    groups:{'project-workspace':'專案'}}}),true);
  assert.equal(initial.tools.filter(r=>r.service==='kuro-filesystem').length,1);
  assert.equal(validToolSettings({...initial,tools:[]}),false);
  assert.equal(validToolSettings({...initial,tools:[initial.tools[0],initial.tools[0]]}),false);
  assert.equal(validToolSettings({...initial,tools:Array.from({length:129},(_,i)=>({...initial.tools[0],name:'fixture::'+i}))}),false);
});

test('cancel no retry, stale readback and permission upgrade in reply never look saved',async()=>{
  let calls=0;
  assert.equal((await saveToolSetting({call:async()=>{calls++;return {ok:false,cancelled:true};}},initial,initial.tools[0].name,false)).cancelled,true);
  assert.equal(calls,1);
  const changed={...initial,persisted:true,digest:'b'.repeat(64)};
  assert.equal((await saveToolSetting({call:async method=>method==='updateToolPolicy'?changed:initial},initial,initial.tools[0].name,false)).unknownResult,true);
  const name='kuro-mail::mail.auth_start';
  const bad={...changed,tools:initial.tools.map(r=>r.name===name?{...r,mode:'read_only'}:r)};
  assert.equal((await saveToolSetting({call:async()=>bad},initial,name,true)).unknownResult,true);
});

test('new source preferences are process local and cannot store policy',()=>{
  const code=ts.transpileModule(fs.readFileSync('devtools/original-git-web-host-20261010/frontend/src/owner-preferences.ts','utf8'),
    {compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2020}}).outputText;
  const m={exports:{}};new Function('exports','module',code)(m.exports,m);
  const store=m.exports.presentationPreferences();
  for(const value of ['japanese_study','english_study','omi']) {
    store.setItem('kuro.work-panel.source',value);assert.equal(store.getItem('kuro.work-panel.source'),value);
  }
  assert.throws(()=>store.setItem('tool_policy','enabled'));
});

test('tool settings distinguish adoption, native pairing, dispatch and owner refusal',()=>{
  const {deliveryLabel} = loaded.exports;
  assert.equal(validToolSettings({...initial, confirmation_available:true}),true);
  assert.match(deliveryLabel({reason_code:'confirmation_unavailable'}),/未配對.*未送出/);
  assert.match(deliveryLabel({may_have_executed:false}),/未送出/);
  assert.match(deliveryLabel({may_have_executed:true}),/可能已送出/);
  assert.match(deliveryLabel({result_received:true,outcome:'owner_denied'}),/已收到並拒絕/);
  assert.match(deliveryLabel({outcome:'receipt_replayed',result_received:true}),/未重送/);
});

test('Core OMI cache settings require a scoped read-only consumer and report usage',()=>{
  const {validAssistantSettings,observationSummary}=loaded.exports;
  const settings = {proactiveVoice:false,omi:{enabled:true,intervalMinutes:30,dailyQueryBudget:5}};
  const runtime = {consumer:"kuro-core",executionAvailable:true,access:"read_only",paidLlm:false,providerRefresh:false,
    omi:{requestedEnabled:true,executionAvailable:true,allowed:true,queriesUsedToday:2,reason:"due"},proactiveVoice:{allowed:false}};
  const snapshot={ok:true,contract:'kuro.core.assistant-settings.v1',revision:'a'.repeat(64),persisted:true,settings,runtime};
  assert.equal(validAssistantSettings(snapshot),true);
  assert.match(observationSummary(snapshot),/已用 2 \/ 5/);
  for(const changed of [{paidLlm:true},{providerRefresh:true},{access:"write"},{proactiveVoice:{allowed:true}}]){
    assert.equal(validAssistantSettings({...snapshot,runtime:{...runtime,...changed}}),false);
  }
  assert.equal(validAssistantSettings({...snapshot,settings:{...settings,omi:{...settings.omi,enabled:false}}}),false);
  const row={sourceId:"omi",executionAvailable:true,enabled:true,evidenceCount:1,availability:"partial",
    observation:{noRefreshVerified:true,reason:"daily_budget_reached",breadth:{advance:710,decline:27,unchanged:0}}};
  assert.match(sourceCopy(row),/上漲 710 家.*下跌 27 家.*持平 0 家.*上限/);
  assert.doesNotMatch(sourceCopy(row),/待辦/);
  assert.match(reasonLabel("omi_not_decision_usable"),/不可作為交易決策/);
});

test('tool status describes the current role independently of the shared policy', () => {
  const notice = (state, extra = {}) => toolAccessNotice({
    ...initial, access: { actor: 'third', name: 'Iris', state }, ...extra,
  });
  assert.match(notice('disabled'), /Iris.*未啟用 MCP.*共用政策/);
  assert.match(notice('unselected'), /未選用 MCP/);
  assert.match(notice('unavailable'), /無法讀取/);
  assert.doesNotMatch(notice('unavailable'), /未啟用|配對後/);
  assert.match(notice('ready', {runtime_adoption:'MATCHED',confirmation_available:true}), /Iris.*已配對/);
  assert.doesNotMatch(notice('ready', {inventory_error:'private body'}), /private body/);
});
