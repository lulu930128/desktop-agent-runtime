const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { nativeCatalog, registerModelProtocol } = require('../pet-electron/src/main-process/local-model');

function fixture() {
  const root = fs.mkdtempSync(path.join(process.env.PROJECT_TEST_TEMP, 'native-'));
  const dir = path.join(root, 'live2d-models');
  const put = (name, data) => {
    const file = path.join(dir, name);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(data));
  };
  const models = ['yumi/yumi.model3.json', 'kuro/小黑01.model3.json'];
  fs.writeFileSync(path.join(root, 'model_dict.json'),
    JSON.stringify(models.map(file => ({ url: '/live2d-models/' + file }))));
  for (const name of models) put(name, { FileReferences: {} });
  put('yumi/yumi.vtube.json', { FileReferences: { Model: 'yumi.model3.json', IdleAnimation: 'tear.motion3.json' } });
  put('yumi/motion3/tear.motion3.json', {});
  put('yumi/motion3/wave.motion3.json', {});
  put('yumi/exp/短发1.exp3.json', {});
  put('yumi/exp/爱心眼.exp3.json', {});
  put('kuro/motion/待機動畫_0.motion3.json', {});
  const [yuki, kuro] = models.map(file => 'kuro-model://local/' + encodeURI(file));
  return { root, put, yuki, kuro };
}

test('per-model native menu and model protocol agree without modifying normal asset loads', async () => {
  const { root, yuki, kuro } = fixture();
  const entries = nativeCatalog(root, yuki);
  assert.deepEqual(entries.filter(item => item.idle).map(item => item.id), ['motion:tear']);
  assert.equal(entries.find(item => item.id === 'motion:wave').file, 'motion3/wave.motion3.json');
  assert.equal(entries.find(item => item.id === 'exp:短发1').group, '造型與道具');
  assert.equal(entries.find(item => item.id === 'exp:爱心眼').label, '愛心眼');
  assert.equal(entries.filter(item => item.id.startsWith('param:') && !item.file).length, 7);
  assert.deepEqual(nativeCatalog(root, kuro), [{
    id: 'motion:待機動畫_0', label: '待機動畫_0', group: '原生動作', file: 'motion/待機動畫_0.motion3.json'
  }]);
  let handle;
  registerModelProtocol({ handle: (_, fn) => { handle = fn; } }, { fetch: url => url }, root);
  const request = (url, method='GET') => handle({ url, method });
  assert.deepEqual(await (await request(yuki + '?petNative=1')).json(), entries);
  assert.match(await request(yuki), /^file:.*yumi\.model3\.json$/);
  assert.equal((await request(yuki + '?petNative=1', 'POST')).status, 403);
});

test('registered motions, expressions and existing Idle take precedence', () => {
  const { root, put, yuki } = fixture();
  put('yumi/yumi.model3.json', { FileReferences: {
    Motions: { Idle: [{ File: './motion3/wave.motion3.json' }] },
    Expressions: [{ Name: 'heart', File: 'exp/爱心眼.exp3.json' }]
  } });
  const catalog = nativeCatalog(root, yuki);
  assert.equal(catalog.filter(item => item.file).length, 2);
  assert.ok(!catalog.some(item => item.idle || ['motion:wave', 'exp:爱心眼'].includes(item.id)));
});

test('ignore unregistered, malformed, foreign and ambiguous models', () => {
  const { root, put, yuki } = fixture();
  for (const url of [yuki.replace('local', 'other'), yuki.replace('kuro-model:', 'https:'),
    yuki.replace('yumi/', 'yumi%2F..%2F'), 'invalid']) assert.deepEqual(nativeCatalog(root, url), []);
  put('yumi/yumi.vtube.json', { FileReferences: { Model: 'someone-else.model3.json' } });
  assert.deepEqual(nativeCatalog(root, yuki), []);
  put('yumi/yumi.vtube.json', { FileReferences: {} });
  put('yumi/unregistered.model3.json', { FileReferences: {} });
  assert.deepEqual(nativeCatalog(root, yuki), []);
  assert.deepEqual(nativeCatalog(root, yuki.replace('yumi.model3', 'unregistered.model3')), []);
});
