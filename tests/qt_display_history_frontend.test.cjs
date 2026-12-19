const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {spawnSync, execFileSync} = require('node:child_process');
const ts = require('../pet-electron/node_modules/typescript');
const root = path.resolve(__dirname, '..');
const frontend = path.join(root, 'devtools/original-git-web-host-20261010/frontend/src');
const source = require(path.join(frontend, '../work-panel-history.cjs')).historySource();
function pinnedSource() {
  const release = fs.readFileSync(path.join(root, 'kuro_launcher/qt_web_release.py'), 'utf8');
  const fingerprint = release.match(/fingerprint='([a-f0-9]+)'/)[1];
  const record = JSON.parse(fs.readFileSync(path.join(root, 'assets/qt-owner', fingerprint, 'owner-build.json'), 'utf8'));
  const original = execFileSync('git', ['show', record.lineage.originalCommit + ':pet-electron/renderer/src/work-panel/main.ts'], {cwd: root});
  assert.equal(crypto.createHash('sha256').update(original).digest('hex'), record.lineage.sources['src/work-panel/main.ts']);
  return original.toString('utf8');
}
function panelClass(input = source) {
  function load(name) {
    const code = ts.transpileModule(fs.readFileSync(path.join(frontend, name + '.ts'), 'utf8'),
      {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020}}).outputText;
    const m = {exports: {}};
    new Function('require', 'module', 'exports', code)(r => load(path.join(path.dirname(name), r)), m, m.exports);
    return m.exports;
  }
  const code = ts.transpileModule(input.replace('new KuroWorkPanel();', 'module.exports = KuroWorkPanel;'),
    {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020}}).outputText;
  const m = {exports: {}};
  const bridge = {getProfile: async () => ({ok:false}), getTools: async () => ({ok:false}),
    getMemories: async () => ({ok:false})};
  new Function('require', 'module', 'exports', 'window', 'document', code)(
    r => r.endsWith('.css') || r === './schedule' ? {} : load('work-panel/model'), m, m.exports,
    {kuroWorkPanel: bridge}, {querySelector: () => ({})});
  return {Panel: m.exports, bridge};
}
function harness(input) {
  const {Panel, bridge} = panelClass(input);
  const panel = Object.create(Panel.prototype);
  Object.assign(panel, {history: {ok: true, messages: []}, chat: {}, runtime: {}, mode: 'chat',
    renderChrome() {}, updateChatHeader() {}, renderChatTranscript() {}, updateComposerState() {},
    updateSensorControls() {}, renderHistoryDrawer() {}, scheduleHistoryRefresh() {}});
  return {panel, bridge};
}
function frames() {
  const result = spawnSync(path.join(root, 'envs/kuro-llm310/python.exe'), ['-B', 'tests/test_qt_display_stream.py', '--export'],
    {cwd: root, encoding: 'utf8', env: {...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8',
      PYTHONPATH: [root, path.join(root, 'tests')].join(path.delimiter)}});
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

test('current signed lineage identifies the original merge method being reproduced', () => {
  assert.ok(pinnedSource().includes('private mergedChatMessages()'));
});

test('real adapter live to asynchronous history refresh retains one complete AI row', async () => {
  const data = frames();
  const {panel, bridge} = harness();
  panel.chat = data[0].chat;
  let rows = panel.mergedChatMessages();
  const complete = data[2].history.messages.at(-1).content;
  assert.equal(rows.at(-1).content, complete.trim());
  panel.onChatState(data[1].chat);
  let resolve;
  bridge.getHistories = () => new Promise(done => {resolve = done;});
  const refresh = panel.refreshHistory();
  assert.equal(panel.mergedChatMessages().filter(r => ['ai', 'assistant'].includes(r.role)).length, 1);
  resolve(data[2].history);
  await refresh;
  panel.onChatState(data[2].chat);
  rows = panel.mergedChatMessages();
  assert.equal(rows.length, 2);
  assert.equal(rows.at(-1).content, complete);
  panel.onChatState(data[3].chat);
  panel.history = data[3].history;
  assert.deepEqual(panel.mergedChatMessages(), []);
});

test('identical user and AI in separate active turns are distinct before history returns', async () => {
  const {panel, bridge} = harness();
  const first = [{role: 'human', content: 'もう一度'}, {role: 'ai', content: '同じ回答。\n- 一覧'}];
  panel.chat = {aiState: 'idle', currentHistoryUid: 'h', latestUserText: 'もう一度', latestAssistantText: first[1].content};
  panel.history = {ok: true, current_history_uid: 'h', messages: first};
  panel.onChatState({aiState: 'thinking', latestAssistantText: ''});
  panel.onChatState({aiState: 'thinking', latestAssistantText: first[1].content});
  assert.equal(panel.mergedChatMessages().length, 4);
  panel.onChatState({aiState: 'idle'});
  assert.equal(panel.mergedChatMessages().length, 4);
  bridge.getHistories = async () => ({ok: true, current_history_uid: 'h', messages: [...first, ...first]});
  await panel.refreshHistory();
  assert.deepEqual(panel.mergedChatMessages(), [...first, ...first]);
});

test('stale async history cannot replace a later history selection or reconnect', async () => {
  const {panel, bridge} = harness();
  panel.chat = {aiState: 'idle', currentHistoryUid: 'old', wsConnected: true};
  let resolve;
  bridge.getHistories = () => new Promise(done => {resolve = done;});
  const read = panel.refreshHistory();
  panel.onChatState({currentHistoryUid: 'new', latestUserText: '', latestAssistantText: ''});
  panel.history = {ok: true, current_history_uid: 'new', messages: [{role: 'ai', content: '新對話'}]};
  resolve({ok: true, current_history_uid: 'old', messages: [{role: 'ai', content: '舊對話'}]});
  await read;
  assert.equal(panel.mergedChatMessages()[0].content, '新對話');
});

test('adapter-only fixes the pinned renderer duplication without changing its signed source', async () => {
  const data = frames();
  const {panel, bridge} = harness(pinnedSource());
  panel.chat = data[1].chat;
  const live = panel.mergedChatMessages();
  bridge.getHistories = async () => data[2].history;
  await panel.refreshHistory();
  const persisted = panel.mergedChatMessages();
  assert.equal(live.length, 2);
  assert.equal(persisted.length, 2);
  assert.equal(live.at(-1).content, persisted.at(-1).content.trim());
});

test('newer history read wins and an old failed read cannot erase it', async () => {
  const {panel, bridge} = harness();
  const pending = [];
  bridge.getHistories = () => new Promise((resolve, reject) => pending.push({resolve, reject}));
  const old = panel.refreshHistory();
  const fresh = panel.refreshHistory();
  pending[1].resolve({ok: true, messages: [{role: 'ai', content: '新快照'}]});
  await fresh;
  pending[0].reject(new Error('old failure'));
  await old;
  assert.equal(panel.history.messages[0].content, '新快照');
  assert.equal(panel.history.ok, true);
});

test('same-history reconnect identity fences pending reads and clears old live text', async () => {
  const {panel, bridge} = harness();
  panel.chat = {aiState: 'idle', currentHistoryUid: 'h', wsConnected: true, identity: {context: 'old'}};
  let resolve;
  bridge.getHistories = () => new Promise(done => {resolve = done;});
  const read = panel.refreshHistory();
  panel.onChatState({identity: {context: 'new'}, latestUserText: '', latestAssistantText: ''});
  resolve({ok: true, messages: [{role: 'ai', content: '舊連線'}]});
  await read;
  assert.deepEqual(panel.mergedChatMessages(), []);
});

test('back-to-back repeated turns survive before any completed history read', () => {
  const {panel} = harness();
  panel.chat = {aiState: 'idle', currentHistoryUid: 'h'};
  for (let i = 1; i <= 3; i++) {
    panel.onChatState({aiState: 'idle', latestUserText: '同一句'});
    panel.onChatState({aiState: 'thinking', latestAssistantText: ''});
    panel.onChatState({aiState: 'thinking', latestAssistantText: '同一回答\n'});
    panel.onChatState({aiState: 'idle'});
    assert.equal(panel.mergedChatMessages().length, 2 * i);
  }
});

test('rolling history and a same-turn partial snapshot retain exactly one live AI', () => {
  const {panel} = harness();
  const old = Array.from({length: 120}, (_, i) => ({role: i % 2 ? 'ai' : 'human', content: String(i), timestamp: String(i)}));
  panel.history = {ok: true, messages: old};
  panel.chat = {aiState: 'idle', latestUserText: '新問題'};
  panel.onChatState({aiState: 'thinking', latestAssistantText: ''});
  panel.onChatState({latestAssistantText: '完整\n回答'});
  panel.history = {ok: true, messages: [...old.slice(2), {role: 'human', content: '新問題'}, {role: 'ai', content: '完整'}]};
  const rows = panel.mergedChatMessages();
  assert.equal(rows.length, 120);
  assert.equal(rows.at(-1).content, '完整\n回答');
  assert.equal(rows.filter(r => r.role === 'ai' && r.content.startsWith('完整')).length, 1);
});

test('direct history payload B clears completed live turn A and fences its pending refresh', async () => {
  const {panel, bridge} = harness();
  panel.chat = {aiState: 'idle', currentHistoryUid: 'A'};
  panel.onChatState({aiState: 'thinking', latestUserText: 'A 問題', latestAssistantText: ''});
  panel.onChatState({latestAssistantText: 'A 回答\n- 細節'});
  panel.onChatState({aiState: 'idle'});
  assert.equal(panel.mergedChatMessages().length, 2);
  let resolve;
  bridge.getHistories = () => new Promise(done => {resolve = done;});
  const oldRead = panel.refreshHistory();
  const b = [{role: 'human', content: 'B 問題'}, {role: 'ai', content: 'B 回答'}];
  panel.applyHistoryPayload({ok: true, current_history_uid: 'B', messages: b});
  assert.deepEqual(panel.mergedChatMessages(), b);
  resolve({ok: true, current_history_uid: 'A', messages: [{role: 'ai', content: 'A 延遲快照'}]});
  await oldRead;
  assert.equal(panel.chat.currentHistoryUid, 'B');
  assert.deepEqual(panel.mergedChatMessages(), b);
});

test('agent focus isolates drafts, files, context and two live transcripts', async () => {
  const {panel} = harness();
  const file = {name:'private.jpg',kind:'image'};
  Object.assign(panel, {
    chat:{confUid:'a', aiState:'thinking'}, attachments:[file], draft:'private A', drafts:new Map(),
    draftOwner:'a', focusGeneration:0, contextItem:{title:'A'}, setHistoryOpen(){},
    renderActiveView(){}, readOwner(){}, history:{messages:[{role:'human',content:'private A'}]}
  });
  panel.onChatState({confUid:'b', aiState:'thinking', latestUserText:'B', latestAssistantText:'BR'});
  assert.deepEqual(panel.mergedChatMessages().map(r => r.content), ['B','BR']);
  assert.deepEqual([panel.draft,panel.attachments,panel.contextItem], ['',[],null]);
  panel.draft = 'private B';
  panel.onChatState({confUid:'a', aiState:'speaking', latestUserText:'A', latestAssistantText:'AR'});
  assert.deepEqual(panel.mergedChatMessages().map(r => r.content), ['A','AR']);
  assert.deepEqual([panel.draft,panel.attachments,panel.contextItem], ['private A',[file],{title:'A'}]);
  panel.onChatState({confUid:'b', aiState:'idle', latestUserText:'B', latestAssistantText:'BR2'});
  assert.equal(panel.draft,'private B');
  assert.deepEqual(panel.attachments,[]);
});

test('same actor history drafts and attachments follow the selected conversation', () => {
  const {panel} = harness();
  Object.assign(panel,{chat:{confUid:'a',currentHistoryUid:'h1',aiState:'idle'},draft:'one',
    attachments:[{name:'A'}],contextItem:null,drafts:new Map(),draftOwner:panel.draftKey('a','h1'),
    focusGeneration:0,setHistoryOpen(){},renderActiveView(){},readOwner(){}});
  panel.onChatState({confUid:'a',currentHistoryUid:'h2',aiState:'idle'});
  assert.deepEqual([panel.draft,panel.attachments],['',[]]);
  panel.draft='two';
  panel.onChatState({confUid:'a',currentHistoryUid:'h1',aiState:'idle'});
  assert.deepEqual([panel.draft,panel.attachments],['one',[{name:'A'}]]);
  panel.onChatState({confUid:'a',currentHistoryUid:'h2',aiState:'idle'});
  assert.equal(panel.draft,'two');
});

test('a multi-file read remains bound to its initiating agent after focus changes', async () => {
  const {panel} = harness();
  const original = globalThis.FileReader;
  const a = [];
  const readers = [];
  Object.assign(panel, {attachments:a, renderAttachments(){},setComposerNotice(){}});
  globalThis.FileReader = class {
    readAsDataURL(file) { this.result = 'data:,' + file.name; readers.push(this); }
  };
  try {
    const reading = panel.addFiles(['one','two'].map(name => ({name:name+'.txt',type:'text/plain',size:2})));
    panel.attachments = [];
    readers[0].onload();
    await Promise.resolve();
    readers[1].onload();
    await reading;
    assert.deepEqual(a.map(row=>row.name), ['one.txt','two.txt']);
    assert.deepEqual(panel.attachments, []);
  } finally { globalThis.FileReader = original; }
});

test('busy agent reselected after persistence joins its live row on turn identity', () => {
  const {panel} = harness();
  const previous = {turn_id:'first', role:'human', content:'一樣的問題'};
  const active = {turn_id:'second', role:'human', content:'一樣的問題'};
  const prior = {turn_id:'first', role:'ai', content:'先前答覆'};
  const event = {role:'event', content:'工作進行中'};
  panel.chat = {aiState:'thinking', turnId:'second', latestUserText:active.content, latestAssistantText:'第二份答覆'};
  panel.liveTurn = {base:[], user:active.content, assistant:'第二份答覆'};
  panel.history = {ok:true, messages:[previous, prior, active, event]};
  assert.deepEqual(panel.mergedChatMessages(), [previous, prior, active, event, {role:'assistant',content:'第二份答覆'}]);
  panel.history.messages.push({turn_id:'second',role:'ai',content:'第二份'});
  assert.equal(panel.mergedChatMessages().at(-1).content, '第二份答覆');
  assert.equal(panel.mergedChatMessages().length,5);
  panel.chat.aiState='idle';
  assert.equal(panel.mergedChatMessages().at(-1).content, '第二份');
});

test('another agent keeps its own memory list when an old read settles or fails', async () => {
  for (const outcome of ['error','stale','rejected']) {
    const {panel,bridge} = harness();
    Object.assign(panel, {
      chat:{confUid:'first'}, attachments:[], draft:'', drafts:new Map(), draftOwner:'first',
      focusGeneration:0, memoryReadGeneration:0, setHistoryOpen(){}, populateChatControls(){}
    });
    let finish, reject;
    bridge.getMemories = () => new Promise((done,fail) => {finish=done; reject=fail;});
    const previous = panel.refreshMemories();
    panel.changeOwner('second');
    const current = {ok:true, memories:[{id:'second'}]};
    bridge.getMemories = async () => current;
    bridge.getTools = bridge.getProfile = async () => ({ok:true});
    await panel.readOwner();
    if (outcome === 'error') finish({ok:false,error:'stale_context'});
    if (outcome === 'stale') finish({ok:true, memories:[{id:'earlier'}]});
    if (outcome === 'rejected') reject(new Error('closed'));
    await previous;
    assert.deepEqual(panel.memories, current, outcome);
  }
});

test('a delayed profile read cannot overwrite a newer memory revision on the same actor', async () => {
  const {panel,bridge} = harness();
  Object.assign(panel,{focusGeneration:0, memoryReadGeneration:0, populateChatControls(){}});
  let release;
  bridge.getMemories = async () => ({ok:true, memories:[{id:'a', revision:1}]});
  bridge.getProfile = () => new Promise(done => {release=done;});
  bridge.getTools = async () => ({ok:true});
  const before = panel.readOwner();
  const updated = {ok:true, memories:[{id:'a', revision:2}]};
  bridge.getMemories = async () => updated;
  await panel.refreshMemories();
  release({ok:true});
  await before;
  assert.deepEqual(panel.memories,updated);
});

test('first attached desktop client refreshes the profile without a manual role switch', () => {
  const {panel}=harness();
  let refreshed=0;
  Object.assign(panel,{
    chat:{confUid:'a',wsConnected:false,identity:{actor:'a',client:'',context:''}},
    profile:{ok:true,characters:[]}, history:{messages:[]}, focusGeneration:0, draftOwner:'a',
    drafts:new Map(), draft:'saved', renderActiveView(){}, readOwner(){refreshed++}
  });
  const ready={confUid:'a',wsConnected:true,identity:{actor:'a',client:'live',context:'ctx'}};
  panel.onChatState(ready);
  assert.equal(refreshed,1);
  panel.onChatState({...ready,identity:{...ready.identity,history:'other'}});
  assert.equal(refreshed,1);
  panel.onChatState({...ready,identity:{...ready.identity,context:'reloaded'}});
  assert.equal(refreshed,2);
  assert.equal(panel.draft,'saved');
});
