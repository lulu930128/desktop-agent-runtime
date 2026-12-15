const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {mergeState,loadState,saveState} = require('../pet-electron/src/state');

test('old shell state defaults to 50, zero and restore survive reopening', t => {
  assert.deepEqual(mergeState({}).playback,{volume:50,restore:50});
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'pet-volume-'));
  const file=path.join(folder,'state.json');
  t.after(()=>{fs.unlinkSync(file);fs.rmdirSync(folder);});
  saveState(file,{playback:{volume:0,restore:73},petGameMode:true});
  assert.deepEqual(loadState(file).playback,{volume:0,restore:73});
  assert.equal(loadState(file).petGameMode,true);
  assert.deepEqual(mergeState({playback:{volume:false,restore:0}}).playback,{volume:50,restore:50});
});

const {createPlayback}=require('../pet-electron/src/main-process/playback');
const initial={volume:50,restore:50};
test('central draft requires matched actor, voice, revision and bounded mono WAV without static fallback', async()=>{
  const sent=[];
  const owner=createPlayback(initial,()=>assert.fail('must not persist'), async payload=>{
    sent.push(payload);
    return {...initial,revision:0,preview:'playing',confUid:payload.confUid};
  },()=>assert.fail('legacy sample must not be used'),new Map([['peer','yuki']]),()=>false);
  const wav=Buffer.alloc(44+32000*2*15);
  wav.write('RIFF'); wav.writeUInt32LE(wav.length-8,4); wav.write('WAVEfmt ',8);
  wav.writeUInt32LE(16,16); wav.writeUInt16LE(1,20); wav.writeUInt16LE(1,22);
  wav.writeUInt32LE(32000,24); wav.writeUInt32LE(64000,28); wav.writeUInt16LE(2,32);
  wav.writeUInt16LE(16,34); wav.write('data',36); wav.writeUInt32LE(wav.length-44,40);
  const data={revision:0,agentId:'peer',confUid:'peer',voice:'yuki',audio:wav.toString('base64')};
  for(const change of [{revision:1},{agentId:'other'},{voice:'kuro'},{audio:'bad'},{audio:'a'.repeat(1900001)}])
    assert.equal((await owner.command('preview-controls',{...data,...change})).ok,false);
  assert.equal(sent.length,0);
  assert.ok(JSON.stringify(data).length<2*1024*1024);
  assert.equal((await owner.command('preview-controls',data)).ok,true);
  assert.deepEqual(sent,[{action:'preview-voice',revision:0,agentId:'peer',confUid:'peer',audio:data.audio}]);
});
const set=(revision,volume,commit=true)=>({revision,volume,restore:volume || 73,commit});
for(const lost of ['command','reply']){
  test('readback reconciles lost '+lost+' without silently saving',async()=>{
    const writes=[];
    let actual={...initial,revision:0}, calls=0;
    const owner=createPlayback(initial,v=>writes.push(v),async msg=>{
      calls++;
      if(calls===1 && lost==='command')return null;
      actual={...msg,audioVolume:msg.volume/100};
      return calls===1?null:actual;
    });
    assert.equal((await owner.command('set-playback',set(0,0))).ok,false);
    const read=await owner.reconcile(actual);
    assert.equal(calls,lost==='command'?2:1);
    assert.equal(read.applied,true); assert.equal(read.persisted,false);
    assert.equal(read.volume,0);assert.equal(writes.length,0);
    assert.equal((await owner.command('set-playback',set(0,88))).error,'stale-playback');
    assert.equal((await owner.command('set-playback',set(read.revision,0))).playback.persisted,true);
    assert.deepEqual(writes,[{volume:0,restore:73}]);
    assert.deepEqual(owner.bootstrap(),{volume:0,restore:73,revision:2});
  });
}
test('only committed gain persists, failed disk write is recoverable, wrong voice rejected',async()=>{
  const writes=[];
  const owner=createPlayback(initial,v=>{if(!writes.length){writes.push(null);throw Error('disk')}writes.push(v)},async msg=>msg,()=>{throw Error('absent')});
  assert.equal((await owner.command('set-playback',set(0,66,false))).playback.persisted,false);
  assert.equal(writes.length,0);
  assert.equal((await owner.command('set-playback',set(1,70))).error,'playback-save-failed');
  assert.equal(owner.status(owner.bootstrap()).persisted,false);
  assert.equal((await owner.command('set-playback',set(2,70))).playback.persisted,true);
  for(const voice of ['kuro','yuki'])
    assert.equal((await owner.command('preview-voice',{revision:3,voice,confUid:'yumi_01'})).error,'preview-unavailable');
});
const ts=require('../pet-electron/node_modules/typescript');
function source(file){
  const code=ts.transpileModule(fs.readFileSync(file+'.ts','utf8'),{compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,ignoreDeprecations:'6.0'
  }}).outputText;
  const exports={};
  Function('exports','require',code)(exports,id=>source(path.resolve(path.dirname(file),id)));
  return exports;
}
const root=path.resolve(__dirname,'../pet-electron/renderer/src');
const {BackendClient}=source(root+'/backend/backend-client');
const {bindPetCommands}=source(root+'/commands/pet-command-router');
function setup(){
  const audio=[],sent=[],state={confUid:'kuro_01'};
  global.WebSocket={OPEN:1};
  global.window={atob,setTimeout:(f,t)=>{const id=setTimeout(f,t);id.unref();return id},clearTimeout,
    kuroPetElectron:{onCommand:f=>f}};
  global.Audio=class extends EventTarget{
    constructor(src){super();this.src=src;audio.push(this)}
    play(){this.started=this.volume;if(window.fail==='throw')throw Error();return window.fail?Promise.reject(Error()):Promise.resolve()}
    pause(){this.paused=true}
    removeAttribute(){} load(){}
    fire(event){this.dispatchEvent(new Event(event))}
  };
  const renderer={loadModel(){}};
  const c=new BackendClient({},renderer,v=>Object.assign(state,v));
  c.socket={readyState:1,send:v=>sent.push(JSON.parse(v))};
  c.beginSpeechLipSync=c.stopSpeechLipSync=c.scheduleSpeechLipSyncFrame=()=>{};
  const route=bindPetCommands({client:c,renderer});
  const select=confUid=>route({type:'local-model-set',presentation:{confUid,modelUrl:'kuro-model://local/'+confUid,scaleWidth:1}});
  select('kuro_01');
  return {audio,sent,state,c,select};
}
test('speech pose follows playing events, actor, stop and stale callbacks',()=>{
  const {audio,c,select}=setup();
  const cues=[];
  c.renderer.setSpeechEmotion=value=>cues.push(value);
  const packet={type:'audio',request_id:'a',actor:'kuro_01',audio:'AA==',segment_id:1,emotion:'joy'};
  c.handleMessage(packet);
  c.handleMessage({...packet,segment_id:2,emotion:'sadness'});
  assert.deepEqual(cues,[]);
  audio[0].fire('playing');
  assert.deepEqual(cues,['joy']);
  audio[0].fire('ended');
  audio[1].fire('playing');
  audio[0].fire('playing');
  assert.deepEqual(cues,['joy',null,'sadness']);
  select('yumi_01');
  audio[1].fire('playing');
  assert.equal(cues.at(-1),null);
  c.handleMessage({type:'control',text:'conversation-chain-start',request_id:'b'});
  c.handleMessage({...packet,request_id:'b'});
  assert.equal(audio.length,2,'foreign audio is never queued');
  assert.equal(cues.at(-1),null);
  c.handleMessage({...packet,actor:'yumi_01',request_id:'b'});
  audio[2].fire('playing');
  assert.equal(cues.at(-1),'joy');
  audio[2].fire('error');
  assert.equal(cues.at(-1),null);
});
test('local-model-set alone switches preview on existing socket, no conversation ACK',()=>{
  const {audio,sent,state,c,select}=setup(),socket=c.socket;
  c.setPlaybackVolume(37,1);
  assert.equal(c.previewVoice('kuro_01','AA=='),null);
  assert.equal(c.playbackStatusView().preview,'starting');
  assert.equal(audio[0].started,.37);
  audio[0].fire('playing');
  assert.equal(c.playbackStatusView().preview,'playing');
  assert.equal(c.previewVoice('kuro_01','AA=='),'preview-busy');
  c.setPlaybackVolume(0,2);
  assert.equal(audio[0].volume,0);
  select('yumi_01');
  assert.equal(socket,c.socket);assert.equal(state.confUid,'kuro_01');
  assert.equal(audio[0].paused,true);
  assert.equal(c.playbackStatusView().confUid,'yumi_01');
  assert.equal(c.previewVoice('kuro_01','AA=='),'preview-unavailable');
  assert.equal(c.previewVoice('yumi_01','AQ=='),null);
  audio[0].fire('ended');assert.equal(c.playbackStatusView().preview,'starting');
  c.stopPreview();assert.equal(audio[1].paused,true);
  select('kuro_01');assert.equal(c.previewVoice('kuro_01','AA=='),null);
  audio[2].fire('ended');assert.equal(c.playbackStatusView().preview,'ended');
  assert.deepEqual(sent,[]);
});
test('sync and async preview failures reported, no mixed audio',async()=>{
  const {audio,c,sent}=setup();
  window.fail='throw';
  assert.equal(c.previewVoice('kuro_01','AA=='),'preview-unavailable');
  assert.equal(c.playbackStatusView().preview,'failed');
  window.fail='reject';c.previewVoice('kuro_01','AA==');await Promise.resolve();
  assert.equal(c.playbackStatusView().preview,'failed');
  window.fail=false;c.previewVoice('kuro_01','AA==');
  c.playAudioPayload('AA==',1);
  assert.equal(audio[2].paused,true);
  assert.equal(c.previewVoice('kuro_01','AA=='),'preview-busy');
  assert.deepEqual(sent,[]);
});
test('bootstrap before first segment, live mute and next segment preserve receipt sequence',async()=>{
  const {audio,c,sent}=setup();
  c.setPlaybackVolume(84,5);c.playbackRequestId='fixture';
  c.playAudioPayload('AA==',1);c.playAudioPayload('AA==',2);c.markBackendSynthComplete();
  assert.equal(audio[0].started,.84);
  audio[0].fire('playing');
  c.setPlaybackVolume(0,6);c.setPlaybackVolume(55,5);
  assert.equal(audio[0].volume,0);
  audio[0].fire('ended');
  assert.equal(audio[1].started,0);
  audio[1].fire('playing');audio[1].fire('ended');
  await new Promise(r=>setTimeout(r,80));
  assert.deepEqual(sent.slice(0,4).map(x=>[x.segment_id,x.phase]),[[1,'playing'],[1,'ended'],[2,'playing'],[2,'ended']]);
  assert.equal(sent.length,5);assert.equal(sent[4].status,'completed');
  assert.deepEqual(sent[4].ended_segments,[1,2]);
});

test('preview capability follows the configured renderer and available local asset',async()=>{
  const calls=[];
  const current={...initial,revision:0,confUid:'extra',preview:'idle'};
  let present=false;
  const owner=createPlayback(initial,()=>{},async cmd=>{
    calls.push(cmd.confUid);
    return {...current,preview:'playing'};
  },voice=>{assert.equal(voice,'extra_voice');return 'fixture';},
  new Map([['extra','extra_voice'],['text_only','']]),voice=>present&&voice==='extra_voice');
  assert.equal(owner.status(current).previewAvailable,false);
  present=true;
  assert.equal(owner.status(current).previewAvailable,true);
  for (const confUid of ['not_listed','text_only','kuro_01'])
    assert.equal(owner.status({...current,confUid}).previewAvailable,false);
  const command={confUid:'extra',agentId:'extra',revision:0,voice:'extra_voice'};
  assert.equal((await owner.command('preview-voice',command)).ok,true);
  assert.equal((await owner.command('preview-voice',{...command,agentId:'text_only'})).ok,false);
  assert.deepEqual(calls,['extra']);
});
