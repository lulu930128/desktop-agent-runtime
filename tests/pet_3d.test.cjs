const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createAvatarPicker } = require("../pet-electron/src/main-process/avatar-picker");
const { inspectGlb } = require("../pet-electron/renderer/src/avatar3d/glb.ts");
const { model } = require("./pet_3d_assets.cjs");

function inspect(data, kind = "glb") {
  return inspectGlb(Uint8Array.from(data).buffer, kind);
}

test("self-contained GLB and both VRM variants are accepted before loading", () => {
  assert.deepEqual(inspect(model({ texture: true })), { vrm: false });
  for (const vrm of [0, 1]) assert.deepEqual(inspect(model({ vrm }), "vrm"), { vrm: true });
  assert.throws(() => inspect(model(), "vrm"));
});

test("foreign resources, malformed binary sections, cycles and oversized allocations are rejected", () => {
  for (const edit of [
    doc => { doc.buffers[0].uri = "file:///tmp/asset"; },
    doc => { doc.images[0].uri = "https://example.invalid/model.png"; },
    doc => { doc.images[0].uri = "blob:opaque"; },
    doc => { doc.materials[0].extensions.test = { uri: "data:text/plain,x" }; },
    doc => { doc.images[0].bufferView = 12345; },
    doc => { doc.nodes[0].children = [0]; },
    doc => { doc.bufferViews[0].byteLength = 1e12; },
    doc => { doc.accessors[0].count = 1e9; },
    doc => { doc.asset.version = "1.0"; },
    doc => { doc.nodes[0].extensions = { EXT_mesh_gpu_instancing: {} }; }
  ]) assert.throws(() => inspect(model({ texture: true, edit })));
  const broken = model();
  broken[0] = 0;
  assert.throws(() => inspect(broken));
  assert.throws(() => inspect(model().subarray(0, 27)));
});

function fixture() {
  const directory = fs.mkdtempSync(path.join(process.env.PROJECT_TEST_TEMP, "avatar-case-"));
  const sent = [], warnings = [];
  let selected = "";
  const picker = role => createAvatarPicker({
    directory: path.join(directory, role, "avatars"), send: avatar => sent.push(avatar),
    warn: code => warnings.push(code), chooseFile: async () => selected
  });
  const write = (name, bytes) => {
    selected = path.join(directory, name);
    fs.writeFileSync(selected, bytes);
    return selected;
  };
  return {
    picker, write, warnings, sent, directory,
    async choose(p, label) {
      const row = p.menu().find(v => v.label?.includes(label));
      assert.ok(row?.enabled);
      const count = sent.length + warnings.length;
      row.click();
      for (let i = 0; i < 100 && count === sent.length + warnings.length; i++) {
        await new Promise(resolve => setTimeout(resolve, 5));
      }
      assert.ok(count < sent.length + warnings.length);
      return sent.at(-1);
    }
  };
}

test("the native picker isolates actors, saves only validated assets and binds one-use bytes", async () => {
  const f = fixture();
  const p = f.picker("a");
  assert.equal(p.bootstrap(), null);
  const data = model({ vrm: 1 });
  const file = f.write("role.vrm", data);
  const request = await f.choose(p, "匯入");
  assert.deepEqual(Object.keys(request).sort(), ["kind", "ticket"]);
  assert.equal(request.kind, "vrm");
  assert.equal(await p.bytes("unissued"), null);
  assert.equal(await f.picker("b").bytes(request.ticket), null);
  assert.deepEqual(await p.bytes(request.ticket), data);
  assert.equal(await p.bytes(request.ticket), null);
  assert.equal(f.picker("a").bootstrap(), null);
  await p.finish(request.ticket, true);
  assert.equal(p.status().kind, "vrm");
  assert.equal(p.status().persisted, true);
  fs.unlinkSync(file);
  const reloaded = f.picker("a");
  const next = reloaded.bootstrap();
  assert.notEqual(next.ticket, request.ticket);
  assert.deepEqual(await reloaded.bytes(next.ticket), data);
  await reloaded.finish(next.ticket, true);
  assert.equal(reloaded.status().kind, "vrm");
  assert.equal(f.picker("b").bootstrap(), null);
  const reset = await f.choose(p, "Live2D");
  await p.finish(reset.ticket, true);
  assert.equal(f.picker("a").bootstrap(), null);
  assert.ok(f.picker("a").menu().some(m => m.label === "role.vrm"));
});

test("a rejected render, stale receipt, malformed file and modified cache never become new defaults", async () => {
  const f = fixture();
  const p = f.picker("a");
  const ok = await f.choose(p, "3D 預覽");
  await p.finish(ok.ticket, true);
  f.write("bad.vrm", Buffer.alloc(64));
  await f.choose(p, "匯入");
  assert.equal(f.warnings.pop(), "file");
  const data = model();
  f.write("demo.glb", data);
  const old = await f.choose(p, "匯入");
  const current = await f.choose(p, "匯入");
  await p.finish(old.ticket, true);
  assert.equal(await p.bytes(old.ticket), null);
  await p.bytes(current.ticket);
  await p.finish(current.ticket, false);
  assert.equal(f.warnings.pop(), "render");
  assert.equal(f.picker("a").bootstrap().kind, "demo");
  const good = await f.choose(p, "匯入");
  await p.bytes(good.ticket);
  await p.finish(good.ticket, true);
  const dir = path.join(f.directory, "a", "avatars");
  const cached = fs.readdirSync(dir).find(v => v.endsWith(".glb"));
  fs.writeFileSync(path.join(dir, cached), model({ vrm: 1 }));
  const reloaded = f.picker("a");
  const next = reloaded.bootstrap();
  assert.equal(await reloaded.bytes(next.ticket), null);
  await reloaded.finish(next.ticket, false);
  assert.equal(reloaded.status().kind, "live2d");
  assert.equal(reloaded.status().problem, "render");
});

test("malformed catalog paths cannot authorize filesystem reads", () => {
  const f = fixture();
  const dir = path.join(f.directory, "a", "avatars");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "catalog.json"), JSON.stringify({
    selected: "../private.glb", models: [{ name: "private.glb", key: "../private.glb" }]
  }));
  const p = f.picker("a");
  assert.equal(p.bootstrap(), null);
  assert.equal(p.status().problem, "catalog");
  assert.equal(p.menu().some(m => m.label === "private.glb"), false);
});
