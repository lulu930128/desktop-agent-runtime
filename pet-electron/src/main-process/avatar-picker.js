// Per-BrowserWindow, bound to the launcher's actor. Only the native menu can
// select a file. The renderer gets one-use bytes, never a filename or a root.
const fs = require("node:fs");
const path = require("node:path");
const { createHash, randomUUID } = require("node:crypto");

const MAX_BYTES = 96 * 1024 * 1024;
const diskKey = /^[a-f0-9]{64}\.(glb|vrm)$/;
const checksum = bytes => createHash("sha256").update(bytes).digest("hex");
const isChoice = key => ["live2d", "demo"].includes(key) || diskKey.test(key);
const safeLabel = value => typeof value === "string" && value.length > 0 && value.length <= 96 &&
  !/[\x00-\x1F<>:\/\\&\u202a-\u202e\u2066-\u2069]/u.test(value);

function readCatalog(directory) {
  const empty = { selected: "live2d", models: [] };
  try {
    const root = localPath(directory);
    if (path.relative(root, fs.realpathSync(root))) throw new Error();
    const file = path.join(root, "catalog.json");
    const stat = fs.lstatSync(file);
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > 1024 * 1024) throw new Error();
    const { selected, models } = JSON.parse(fs.readFileSync(file, "utf8"));
    if (typeof selected !== "string" || !isChoice(selected) || !Array.isArray(models) ||
        models.some(m => typeof m?.key !== "string" || !diskKey.test(m.key) || !safeLabel(m.name)) ||
        (diskKey.test(selected) && !models.some(m => m.key === selected))) throw new Error();
    return { selected, models: models.map(({ key, name }) => ({ key, name })) };
  } catch (err) {
    if (err?.code === "ENOENT") return empty;
    return { ...empty, problem: "catalog" };
  }
}

function localPath(file) {
  if (typeof file !== "string" || !path.isAbsolute(file) || /^[\\/]{2}/.test(file) ||
      (process.platform === "win32" && !/^[A-Za-z]:\\[^:]+$/.test(file))) throw new Error();
  return path.resolve(file);
}

async function loadModel(file) {
  const target = localPath(file);
  const stat = await fs.promises.lstat(target);
  if (!stat.isFile() || stat.nlink !== 1 || stat.size > MAX_BYTES || stat.size < 28 ||
      path.relative(target, await fs.promises.realpath(target))) throw new Error();
  const handle = await fs.promises.open(target, "r");
  try {
    const info = await handle.stat();
    if (!info.isFile() || info.dev !== stat.dev || info.ino !== stat.ino || info.size !== stat.size) throw new Error();
    const bytes = Buffer.alloc(stat.size);
    const { bytesRead } = await handle.read(bytes, 0, bytes.length, 0);
    if (bytesRead !== stat.size || bytes.readUInt32LE(0) !== 0x46546c67 ||
        bytes.readUInt32LE(4) !== 2 || bytes.readUInt32LE(8) !== bytesRead) throw new Error();
    return bytes;
  } finally {
    await handle.close();
  }
}

async function imported(file) {
  const ext = path.extname(file).toLowerCase();
  if (ext !== ".vrm" && ext !== ".glb") throw new Error();
  const bytes = await loadModel(file);
  const key = checksum(bytes) + ext;
  const label = path.basename(file);
  return { key, name: safeLabel(label) ? label : key.slice(0, 10) + ext, bytes };
}

async function commit(directory, catalog, choice) {
  if (catalog.problem) throw new Error();
  const root = localPath(directory);
  await fs.promises.mkdir(root, { recursive: true });
  if (path.relative(root, await fs.promises.realpath(root))) throw new Error();
  const { key, name, bytes } = choice;
  const next = { selected: key, models: catalog.models };
  if (bytes) {
    const file = path.join(root, key);
    try {
      await fs.promises.writeFile(file, bytes, { flag: "wx" });
    } catch (error) {
      if (error.code !== "EEXIST" || !(await loadModel(file)).equals(bytes)) throw new Error();
    }
    next.models = [{ key, name }, ...next.models.filter(m => m.key !== key)];
  }
  const dest = path.join(root, "catalog.json");
  const tmp = dest + "." + randomUUID();
  const content = JSON.stringify(next);
  if (Buffer.byteLength(content) > 1024 * 1024) throw new Error();
  await fs.promises.writeFile(tmp, content, { flag: "wx" });
  await fs.promises.rename(tmp, dest);
  return next;
}

function createAvatarPicker({ directory, send, warn, chooseFile }) {
  let catalog = readCatalog(directory);
  let active = "live2d";
  let pending = null;
  let busy = false;
  let problem = catalog.problem || "";

  function stage(choice, boot = false) {
    pending = { choice, boot, ticket: randomUUID(), read: false };
    return { kind: diskKey.test(choice.key) ? choice.key.slice(-3) : choice.key, ticket: pending.ticket };
  }

  function bootstrap() {
    // A reload during import invalidates the old renderer's receipt.
    pending = null;
    active = "live2d";
    return catalog.selected !== active ? stage({ key: catalog.selected }, true) : null;
  }

  async function select(key) {
    if (busy || (key !== "import" && (!isChoice(key) ||
        (diskKey.test(key) && !catalog.models.some(m => m.key === key))))) return;
    busy = true;
    try {
      let choice = { key };
      if (key === "import") {
        const file = await chooseFile();
        if (!file) return;
        choice = await imported(file);
      }
      send(stage(choice));
    } catch {
      problem = "file";
      warn(problem);
    } finally {
      busy = false;
    }
  }

  async function bytes(ticket) {
    const request = pending;
    if (!request || request.ticket !== ticket || request.read || !diskKey.test(request.choice.key)) return null;
    request.read = true;
    try {
      const { key, bytes } = request.choice;
      const data = bytes || await loadModel(path.join(directory, key));
      if (request !== pending || checksum(data) !== key.slice(0, 64)) return null;
      return data;
    } catch {
      return null;
    }
  }

  async function finish(ticket, ok, reason) {
    if (!pending || pending.ticket !== ticket) return;
    const { choice, boot, read } = pending;
    pending = null;
    if (ok !== true || (diskKey.test(choice.key) && !read)) {
      problem = ["module", "gpu", "file", "format", "live2d"].includes(reason) ? reason : "render";
      warn(problem);
      return;
    }
    active = choice.key;
    problem = catalog.problem || "";
    if (boot || (active === catalog.selected && !choice.bytes)) return;
    busy = true;
    try {
      catalog = await commit(directory, catalog, choice);
      problem = "";
    } catch {
      problem = "save";
      warn(problem);
    } finally {
      busy = false;
    }
  }

  function menu() {
    const option = (key, label) => ({
      type: "radio", checked: active === key, label, enabled: !busy,
      click: () => { void select(key); }
    });
    return [
      option("live2d", "角色原有外觀 · Live2D"),
      option("demo", "星環機器人 · 3D 預覽"),
      ...catalog.models.map(({ key, name }) => option(key,
        catalog.models.some(other => other.key !== key && other.name === name) ? name + " · " + key.slice(0, 6) : name)),
      { type: "separator" },
      { label: "匯入本機 3D 模型…", enabled: !busy, click: () => { void select("import"); } },
      ...(active !== "live2d" ? [{ label: "Shift ＋ 滾輪旋轉視角", enabled: false }] : []),
      ...(pending ? [{ label: "正在載入模型…", enabled: false }] : []),
      ...(problem ? [{ label: "上次載入或儲存未完成", enabled: false }] : [])
    ];
  }

  const status = () => ({
    kind: diskKey.test(active) ? active.slice(-3) : active,
    pending: Boolean(pending), persisted: active === catalog.selected && !catalog.problem, problem
  });
  function lost() {
    active = "live2d";
    problem = "gpu";
    warn(problem);
  }
  return { bootstrap, bytes, finish, menu, status, lost };
}

module.exports = { createAvatarPicker };
