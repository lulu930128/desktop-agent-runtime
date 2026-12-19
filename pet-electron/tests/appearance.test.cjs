const test = require("node:test");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const { mergeState } = require("../src/state");
const { startControlServer } = require("../src/main-process/control-server");
const { resolvePetWindowPolicy } = require("../src/main-process/pet-window-policy");
const { readAppearance, validAppearancePatch } = require("../src/main-process/pet-appearance");

const identity = { agentId: "beta", presentationInstance: "window-b", instanceId: "process" };
const command = { action: "set-appearance", agentId: "beta",
  expectedPresentation: "window-b", expectedInstanceId: "process" };

test("only explicit, finite, in-range fields are accepted, including zero and false", () => {
  for (const patch of [{ opacity: 0 }, { opacity: 100, scale: 20 }, { alwaysOnTop: false },
    { scale: 800 }, { x: -1000 }, { y: 0 }, { scale: 112.5, opacity: 37.5 }]) {
    assert.equal(validAppearancePatch({ ...command, ...patch }), true);
  }
  for (const patch of [{}, { opacity: -1 }, { opacity: 101 }, { opacity: NaN }, { scale: Infinity },
    { scale: 19.9 }, { scale: 801 }, { scale: "100" }, { alwaysOnTop: 1 }, { alwaysOnTop: "false" },
    { x: 0.5 }, { y: null }, { x: Number.MAX_SAFE_INTEGER + 1 }, { x: 1, enabled: true },
    { opacity: false }, { y: 1, constructor: {} }]) {
    assert.equal(validAppearancePatch({ ...command, ...patch }), false);
  }
});

test("legacy and corrupt state default safely, and restore never raises a non-topmost Pet", () => {
  for (const input of [{}, { petOpacity: 200, petAlwaysOnTop: "false" }, { petOpacity: null }]) {
    const state = mergeState(input);
    assert.equal(state.petOpacity, 100);
    assert.equal(resolvePetWindowPolicy(state).alwaysOnTop, true);
  }
  const state = mergeState({ petOpacity: 0, petAlwaysOnTop: false, petGameMode: true });
  assert.equal(state.petOpacity, 0);
  assert.equal(state.petGameMode, true);
  const policy = resolvePetWindowPolicy(state);
  assert.equal(policy.alwaysOnTop, false);
  assert.equal(policy.moveTopOnShow, false);
  assert.equal(policy.focusable, false);
  assert.equal(policy.skipTaskbar, true);
});

test("native values override intent and stale or absent transforms stay unknown", () => {
  const win = { isDestroyed: () => false, isAlwaysOnTop: () => false, getOpacity: () => 0.575 };
  const view = { ready: true, transformRevision: 4, zoomScale: 1.15, anchorScreenPoint: { x: -20, y: 42.5 } };
  const read = snapshot => readAppearance(win, identity, true, 4, snapshot);
  assert.deepEqual(read(view), { ...identity, scope: "actor", opacity: 57.5, alwaysOnTop: false,
    requestedAlwaysOnTop: true, scale: 115, x: -20, y: 42.5 });
  for (const snapshot of [null, { ...view, ready: false }, { ...view, transformRevision: 3 }]) {
    const { scale, x, y, opacity } = read(snapshot);
    assert.deepEqual([scale, x, y, opacity], [null, null, null, 57.5]);
  }
  assert.equal(readAppearance(win, { agentId: "" }, true, 4, view), null);
  assert.equal(readAppearance(null, identity, true, 4, view), null);
});

test("loopback rejects stale, omitted or conflicting targets before dispatch", async t => {
  const calls = [];
  const pet = {
    getShellStatus: () => ({ ...identity, appearance: { ...identity, opacity: 41 } }),
    readRendererStatus: () => ({ available: true }),
    handleControlAction: async (...args) => { calls.push(args); return { ok: true }; }
  };
  const server = startControlServer({ host: "127.0.0.1", port: 0, log() {},
    resolveAgent: id => id === "missing" ? undefined : pet });
  await once(server, "listening");
  t.after(() => server.close());
  const post = async (patch, query = "") => (await fetch(
    "http://127.0.0.1:" + server.address().port + "/command" + query,
    { method: "POST", body: JSON.stringify({ ...command, opacity: 60, ...patch }) })).json();
  for (const key of ["agentId", "expectedInstanceId", "expectedPresentation"]) {
    for (const value of [undefined, "", "stale", null]) assert.equal((await post({ [key]: value })).ok, false);
  }
  assert.equal((await post({ agentId: "missing" })).ok, false);
  assert.equal((await post({}, "?agent_id=alpha")).ok, false);
  assert.equal(calls.length, 0);
  assert.equal((await post({})).actual.appearance.opacity, 41);
  assert.equal(calls.length, 1);
});
