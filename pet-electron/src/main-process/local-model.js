const fs = require('fs');
const path = require('path');

function resolveAsset(root, relative) {
  if (!relative || /[\\\x00?#]/.test(relative) || relative.split('/').includes('..')) throw new Error('Invalid model asset');
  const base = fs.realpathSync(root);
  const target = fs.realpathSync(path.resolve(base, relative));
  const inside = path.relative(base, target);
  if (inside.startsWith('..') || path.isAbsolute(inside) || !/\.(json|moc3|png|jpg|jpeg|webp)$/i.test(target)) throw new Error('Model asset outside allowed root');
  return target;
}

function normalizePresentation(openLlmDir, descriptor) {
  if (!descriptor || typeof descriptor.modelPath !== 'string') return null;
  const catalog = JSON.parse(fs.readFileSync(path.join(openLlmDir, 'model_dict.json'), 'utf8').replace(/^\uFEFF/, ''));
  if (!catalog.some(item => item.url === `/live2d-models/${descriptor.modelPath}`)) throw new Error('Model is not registered');
  resolveAsset(path.join(openLlmDir, 'live2d-models'), descriptor.modelPath);
  const scale = Number(descriptor.scaleWidth);
  if (!Number.isFinite(scale) || scale < 0.8 || scale > 4) throw new Error('Invalid model scale');
  return { confUid: String(descriptor.confUid || ''), confName: String(descriptor.confName || ''),
    modelUrl: `kuro-model://local/${descriptor.modelPath.split('/').map(encodeURIComponent).join('/')}`, scaleWidth: scale };
}

const yukiLabels = new Map([
  ['wave', '揮手'], ['tear', '眼淚動畫'], ['蚊香眼', '蚊香眼'], ['眼泪', '眼淚'],
  ['星星眼', '星星眼'], ['舌头伸出', '吐舌頭'], ['猫猫嘴', '貓貓嘴'], ['歪嘴', '歪嘴'],
  ['泪汪汪', '淚汪汪'], ['爱心眼', '愛心眼'], ['黑脸', '黑臉'],
  ['俯身按键', '俯身按鍵'], ['抬手右', '抬右手'], ['抬手左', '抬左手'],
  ['眼罩', '眼罩'], ['短发1', '短髮一'], ['短发2', '短髮二'], ['漂浮小狗', '漂浮小狗'], ['拿话筒', '拿麥克風']
]);
const props = new Set(['眼罩', '短发1', '短发2', '漂浮小狗', '拿话筒']);
const details = [
  ['ParamCheekpuff', '鼓臉頰'], ['ParamMouthpucker', '調整嘴形大小'], ['ParamJawOpen', '張下巴'],
  ['ParamBrowXR', '右眉橫移'], ['ParamBrowXL', '左眉橫移'],
  ['ParamBrowAngleL', '左眉傾斜'], ['ParamBrowAngleR', '右眉傾斜']
];

function nativeCatalog(openLlmDir, modelUrl) {
  try {
    const url = new URL(modelUrl);
    if (url.protocol !== 'kuro-model:' || url.hostname !== 'local') return [];
    const relative = decodeURIComponent(url.pathname.slice(1));
    if (!relative.endsWith('.model3.json') || !relative.includes('/')) return [];
    const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    const registered = read(path.join(openLlmDir, 'model_dict.json'));
    if (!registered.some(item => item.url === '/live2d-models/' + relative)) return [];
    const root = fs.realpathSync(path.join(openLlmDir, 'live2d-models'));
    const model = resolveAsset(root, relative);
    if (path.relative(root, model).split(path.sep).join('/') !== relative) return [];
    const dir = path.dirname(model);
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    // Files in a shared folder cannot be attributed to one character reliably.
    if (entries.filter(entry => /\.model3\.json$/i.test(entry.name)).length !== 1) return [];
    const refs = read(model).FileReferences;
    const canonical = file => path.posix.normalize(file.replaceAll('\\', '/')).toLowerCase();
    const known = new Set([...Object.values(refs.Motions || {}).flat(), ...(refs.Expressions || [])]
      .filter(item => typeof item?.File === 'string').map(item => canonical(item.File)));
    const vtube = path.basename(model, '.model3.json') + '.vtube.json';
    let idle = '';
    if (entries.some(entry => entry.isFile() && entry.name === vtube)) {
      const sidecar = read(resolveAsset(dir, vtube)).FileReferences;
      if (sidecar?.Model && sidecar.Model !== path.basename(model)) return [];
      if (typeof sidecar?.IdleAnimation === 'string') idle = canonical(sidecar.IdleAnimation);
    }
    const yuki = relative === 'yumi/yumi.model3.json';
    const catalog = [];
    const ids = new Set();
    for (const folder of ['motion3', 'motion', 'exp']) {
      if (!entries.some(entry => entry.name === folder && entry.isDirectory())) continue;
      const motion = folder !== 'exp';
      const suffix = motion ? '.motion3.json' : '.exp3.json';
      for (const item of fs.readdirSync(path.join(dir, folder), { withFileTypes: true })) {
        if (!item.isFile() || !item.name.endsWith(suffix)) continue;
        const file = folder + '/' + item.name;
        if (known.has(canonical(file))) continue;
        resolveAsset(dir, file);
        const name = item.name.slice(0, -suffix.length);
        const id = (motion ? 'motion:' : 'exp:') + name;
        if (!name || ids.has(id)) continue;
        ids.add(id);
        const label = yuki ? yukiLabels.get(name) || name : name;
        const group = motion ? '原生動作' : yuki && props.has(name) ? '造型與道具' : '表情';
        const entry = { id, label, group, file };
        if (motion && !refs.Motions?.Idle?.length && (idle === canonical(file) || idle === canonical(item.name))) {
          entry.idle = true;
        }
        catalog.push(entry);
      }
    }
    if (yuki) {
      for (const [key, label] of details) catalog.push({ id: 'param:' + key, label, group: '細部表情' });
    }
    return catalog;
  } catch {
    return [];
  }
}

function registerModelProtocol(protocol, net, openLlmDir) {
  const { pathToFileURL } = require('url');
  protocol.handle('kuro-model', async request => {
    try {
      const url = new URL(request.url);
      if (url.hostname !== 'local' || request.method !== 'GET') return new Response(null, { status: 403 });
      if (url.pathname.endsWith('.model3.json') && url.searchParams.get('petNative') === '1') {
        return Response.json(nativeCatalog(openLlmDir, url));
      }
      const asset = resolveAsset(path.join(openLlmDir, 'live2d-models'), decodeURIComponent(url.pathname).replace(/^\//, ''));
      return net.fetch(pathToFileURL(asset).href);
    } catch {
      return new Response(null, { status: 404 });
    }
  });
}
module.exports = { resolveAsset, normalizePresentation, nativeCatalog, registerModelProtocol };
