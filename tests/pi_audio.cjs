// Run via tests/pi_audio.ps1. No app windows, real sockets, microphone, model or speaker.
const { app, BrowserWindow } = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const ts = require('../pet-electron/node_modules/typescript');
const root = path.resolve(__dirname, '..');
const temp = process.env.PROJECT_TEST_TEMP;
if (!temp || path.dirname(temp) !== path.join(root, 'temp')) throw Error('ProjectTestTemp required');
const before = process.argv.includes('--before');
const label = before ? 'before' : 'after';
const data = path.join(temp, 'user-' + label);
fs.mkdirSync(data, { recursive: true });
app.setPath('userData', data);
app.setPath('sessionData', data);
app.commandLine.appendSwitch('mute-audio');
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');

function source(name) {
  const filename = 'pet-electron/renderer/src/backend/' + name + '.ts';
  const text = before ? execFileSync('git', ['show', '56134237:' + filename], { cwd: root, encoding: 'utf8' }) :
    fs.readFileSync(path.join(root, filename), 'utf8');
  return ts.transpileModule(text, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
  }}).outputText;
}

async function exercise(modules, phrase) {
  const req = name => {
    const exports = {};
    Function('exports', 'require', modules[name.split('/').pop()])(exports, req);
    return exports;
  };
  const { BackendClient } = req('backend-client');
  const { buildSpeechLipSyncEnvelope } = req('audio-utils');
  const Native = window.Audio;
  window.Audio = class extends Native {
    constructor(src) {
      super();
      this.muted = true;
      this.src = src;
    }
  };
  const now = () => performance.now();
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function wait(check) {
    const deadline = now() + 5000;
    while (!check()) {
      if (now() >= deadline) throw Error('media timeout');
      await delay(5);
    }
  }
  const receipts = [], mouth = [], states = [];
  const client = new BackendClient({ wsUrl: '' }, {
    setLipSyncValue: value => mouth.push({value, time: now()}), loadModel() {}
  }, patch => { if (patch.aiState) states.push(patch.aiState); });
  client.socket = { readyState: 1, send: raw => receipts.push({...JSON.parse(raw), time: now()}) };
  client.setPresentationModel({confUid: 'fixture', modelUrl: 'kuro-model://local/fixture', scaleWidth: 1});
  const send = (request_id, obj) => client.handleMessage({request_id, actor: 'fixture', ...obj});
  const begin = id => send(id, {type: 'control', text: 'conversation-chain-start'});
  const packet = {type: 'audio', audio: phrase, segment_id: 1};
  const end = {type: 'backend-synth-complete'};
  const latencies = [];
  const failures = [];
  const verify = (condition, label) => { if (!condition) failures.push(label); };
  window.preview = msg => {
    if (msg.action === 'preview-voice') {
      const error = client.previewVoice(msg.confUid, msg.audio);
      if (error) return {error};
    } else if (msg.action === 'stop-preview') client.stopPreview();
    return { ...client.playbackStatusView(), receipts: receipts.length };
  };
  for (let i=0; i<6; i++) {
    const id = 'a' + i;
    begin(id);
    const received = now();
    send(id, packet);
    const audio = client.currentAudio;
    const queued = now();
    if (!audio.muted) throw Error('missing media mute');
    verify(states.at(-1) !== 'speaking', 'premature-speaking');
    send(id, { type: 'control', text: 'audio-play-start' });
    verify(states.at(-1) === 'preparing', 'not-preparing');
    await wait(() => receipts.some(x => x.request_id === id && x.phase === 'playing'));
    const playing = receipts.find(x => x.request_id === id && x.phase === 'playing').time;
    verify(states.at(-1) === 'speaking', 'missing-speaking');
    await wait(() => audio.currentTime > 0 && mouth.some(x => x.time >= playing && x.value > 0));
    const motion = mouth.find(x => x.time >= playing && x.value > 0).time;
    audio.dispatchEvent(new Event('playing'));
    verify(receipts.filter(x => x.request_id === id && x.phase === 'playing').length === 1, 'duplicate-playing');
    const interrupt = now();
    if (i % 2) client.stopPlayback();
    else send(id, {type: 'control', text: 'interrupt-signal'});
    const stopped = now();
    verify(audio.paused && mouth.at(-1).value === 0 && states.at(-1) === 'interrupted', 'stop');
    verify(receipts.filter(x => x.request_id === id && x.status === 'interrupted').length === 1, 'stop-ack');
    const b = 'b'+i;
    begin(b);
    const count = receipts.length;
    send(id, end);
    verify(receipts.length === count, 'late-synth-ack');
    latencies.push({commandMs: queued-received, playingMs: playing-received,
      jawMs: motion-playing, stopMs: stopped-interrupt});
  }
  begin('full');
  send('full', packet);
  const audio = client.currentAudio;
  send('full', end);
  await wait(() => receipts.some(x => x.request_id === 'full' && x.status));
  verify(audio.ended && receipts.at(-1).status === 'completed' &&
    receipts.at(-1).ended_segments?.join(',') === '1', 'terminal');
  verify(mouth.at(-1).value === 0, 'mouth-rest');
  send('full', {type:'control', text:'conversation-chain-end'});
  // No microphone access. Simulate an acquired stream and its async pause/resume.
  client.micStream = {getTracks: () => []};
  client.micAudioContext = {suspend: async () => {}, resume: async () => {}, close: async () => {}};
  await client.controlMicrophone('pause');
  verify(states.at(-1) === 'idle', 'paused-listening');
  await client.controlMicrophone('resume');
  verify(states.at(-1) === 'listening', 'resume-listening');
  await client.controlMicrophone('cancel');
  verify(states.at(-1) === 'idle', 'cancel-listening');
  // Constant voiced vowel with no leading or trailing silence.
  const samples = 4800;
  const bytes = new Uint8Array(44 + 2 * samples);
  const view = new DataView(bytes.buffer);
  const put = (i, s) => bytes.set(new TextEncoder().encode(s), i);
  put(0, 'RIFF'); put(8, 'WAVEfmt '); put(36, 'data');
  for (const [i, v] of [[4,bytes.length-8],[16,16],[24,16000],[28,32000],[40,samples*2]])
    view.setUint32(i, v, true);
  for (const [i,v] of [[20,1],[22,1],[32,2],[34,16]]) view.setUint16(i,v,true);
  const peak = () => Math.max(...buildSpeechLipSyncEnvelope(btoa(String.fromCharCode(...bytes))).values);
  verify(peak() === 0, 'silent');
  for (let i=0;i<samples;i++) view.setInt16(44+2*i, Math.sin(i*Math.PI/40)*7000, true);
  const vowelPeak = peak();
  verify(vowelPeak > 0, 'voiced-vowel');
  return { failures, latencies, vowelPeak, duration: audio.duration,
    actual: receipts.filter(x => x.request_id === 'full'), muted: audio.muted };
}

app.whenReady().then(async () => {
  const modules = Object.fromEntries(['backend-client','audio-utils','text-utils','adapters/llm-vtuber-adapter']
    .map(name => [name.split('/').pop(), source(name)]));
  const wav = fs.readFileSync(path.join(temp, 'fixture.wav')).toString('base64');
  const win = new BrowserWindow({ show:false, webPreferences:{backgroundThrottling:false} });
  win.webContents.setAudioMuted(true);
  await win.loadURL('data:text/html,<title>PI audio</title>');
  if (!win.webContents.isAudioMuted()) throw Error('mute not applied');
  const result = await win.webContents.executeJavaScript('(' + exercise + ')(' +
    JSON.stringify(modules) + ',' + JSON.stringify(wav) + ')');
  const { createPlayback } = require('../pet-electron/src/main-process/playback');
  const send = payload => win.webContents.executeJavaScript('window.preview('+JSON.stringify(payload)+')');
  const owner = createPlayback({volume:50,restore:50}, () => {throw Error('no persist')},
    send, null, new Map([['fixture','voice']]));
  const args = {agentId:'fixture',confUid:'fixture',revision:0,voice:'voice',audio:wav};
  const prior = await send({});
  const requested = await owner.command('preview-controls',args);
  const deadline = Date.now() + 5000;
  let observed = await send({});
  while (observed.preview === 'starting' && Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 10));
    observed = await send({});
  }
  const stopped = await owner.command('stop-preview',args);
  result.preview = [requested.playback?.preview, observed.preview, stopped.playback?.preview];
  if (!requested.ok || observed.preview !== 'playing' || !stopped.ok ||
      stopped.playback.preview !== 'stopped' || (await send({})).receipts !== prior.receipts)
    result.failures.push('preview');
  result.electron = process.versions.electron;
  result.sha256 = require('node:crypto').createHash('sha256').update(wav, 'base64').digest('hex');
  fs.writeFileSync(path.join(temp, label+'.json'), JSON.stringify(result, null, 2));
  win.destroy();
  app.exit(before || !result.failures.length ? 0 : 1);
}).catch(e => { console.error(e); app.exit(1); });

