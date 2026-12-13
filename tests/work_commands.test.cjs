const assert = require('node:assert/strict');
const {test} = require('node:test');
const {setImmediate: tick} = require('node:timers/promises');
const ts = require('../pet-electron/node_modules/typescript');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,
  '../devtools/original-git-web-host-20261010/frontend/src/work-commands.ts'), 'utf8');
const js = ts.transpileModule(source, {compilerOptions:{target:ts.ScriptTarget.ES2022,
  module:ts.ModuleKind.CommonJS}}).outputText;
const lib = {};
new Function('exports','crypto',js)(lib,require('node:crypto'));
const create = () => ({mode:'group', topic:'first', actors:['a','b']});
const unknown = {ok:false,unknownResult:true};
const missing = {ok:true,found:false};
const accepted = {ok:true,found:true,receipt:{ok:true,job:'saved'}};

function setup(...answers) {
  const calls=[];
  const commands=new lib.WorkCommands(async(action,body)=>{
    calls.push({action,body});
    return answers.shift();
  },()=>{});
  return {calls,commands};
}

test('timeout, late successful commit, receipt lookup and no second post',async()=>{
  for (const signal of [unknown,{ok:false,error:'read_timeout'},{ok:false,error:'stale_context'}]) {
    const {calls,commands}=setup(signal,accepted);
    const result=await commands.issue('create',create());
    assert.deepEqual(result,accepted.receipt);
    assert.deepEqual(calls.map(r=>r.action),['create','receipt']);
    assert.equal(calls[1].body.operation,calls[0].body.operation);
    assert.deepEqual(commands.outstanding,[]);
  }
});
test('offline and pending receipts remain unresolved while another role works',async()=>{
  const {commands,calls}=setup(unknown,unknown,{ok:true}, {ok:true,found:true,receipt:{ok:true,pending:true}}, accepted);
  const first=commands.issue('create',create());
  await tick();
  assert.equal(commands.outstanding[0].phase,'offline');
  const op=commands.outstanding[0].operation;
  assert.equal(commands.issue('create',create()),first);
  assert.equal((await commands.issue('pauseAgent',{actor:'b',paused:true})).ok,true);
  await commands.check(op,true);
  assert.equal(commands.outstanding[0].phase,'pending');
  await commands.check(op,true);
  assert.equal((await first).job,'saved');
  assert.deepEqual(calls.map(r=>r.action),['create','receipt','pauseAgent','receipt','receipt']);
});
test('explicit retry must confirm a miss and reuse the full immutable operation',async()=>{
  const {commands,calls}=setup(unknown,missing,missing,{ok:true,job:'retried'});
  const args=create();
  const waiting=commands.issue('create',args);
  args.actors.pop();
  await tick();
  assert.equal(commands.outstanding[0].phase,'missing');
  const id=calls[0].body.operation;
  await Promise.all([commands.check(id,true),commands.check(id,true)]);
  assert.equal((await waiting).job,'retried');
  assert.deepEqual(calls.map(r=>r.action),['create','receipt','receipt','create']);
  assert.deepEqual(calls[3],calls[0]);
  assert.deepEqual(calls[3].body.actors,['a','b']);
});
test('a late receipt supersedes an explicit retry and terminal failure is returned',async()=>{
  const {commands,calls}=setup(unknown,missing,{ok:true,found:true,receipt:{ok:false,error:'restart_result_unknown'}});
  const waiting=commands.issue('restartAgent',{actor:'a'});
  await tick();
  await commands.check(calls[0].body.operation,true);
  assert.deepEqual(await waiting,{ok:false,error:'restart_result_unknown'});
  assert.deepEqual(calls.map(r=>r.action),['restartAgent','receipt','receipt']);
});
