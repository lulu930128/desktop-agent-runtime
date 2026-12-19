const { test } = require("node:test");
const assert = require("node:assert/strict");
const { createExploration, stepTarget } = require("../pet-electron/src/main-process/pet-exploration");
const { mergeState } = require("../pet-electron/src/state");

function sample() {
  return {
    anchor: { x: -350, y: 600 }, revision: 1,
    bounds: { left: -450, right: -250, top: 100, bottom: 600 },
    cursor: { x: 800, y: 550 }, peers: [],
    area: { x: -900, y: 0, width: 900, height: 700 }
  };
}

test("movement is opt-in, effects and natural idle preferences are independent", () => {
  const defaults = mergeState({ petExplore: "true" });
  assert.deepEqual([defaults.petExplore, defaults.petIdle, defaults.petEffects], [false, true, true]);
  const changed = mergeState({ petExplore: true, petIdle: false, petEffects: false });
  assert.deepEqual([changed.petExplore, changed.petIdle, changed.petEffects], [true, false, false]);
});

test("only an idle visible sibling reacts to a speaking transition, with position but no content", () => {
  const source = require("node:fs").readFileSync(require.resolve("../pet-electron/src/main.js"), "utf8");
  const actors = [];
  let now = 100;
  const fleet = { each: fn => actors.forEach(fn) };
  function pet(id, x) {
    const messages = [];
    const env = {
      fleet, binding: { id }, isPetNativeWindowVisible: () => true,
      appState: mergeState({}), latestFrontendState: { wsConnected: true, aiState: "idle" },
      nextPeerLook: 0, latestPetModelScreenBounds: {}, ensurePetTransformState: () => ({ anchor: { x } }),
      appIsQuitting: false, menuOpen: false, live2dPreviewCaptureInFlight: null,
      avatars: null, isPetInteractionActive: () => false, componentHoverLeaseAt: new Map(),
      canPerform: () => true, Date: { now: () => now },
      broadcast: (channel, message) => messages.push([channel, { ...message }])
    };
    const funcs = ["updateFrontendState", "availableForGesture", "observeSpeaker"].map(name => {
      const begin = source.indexOf("function " + name + "(");
      assert.ok(begin >= 0);
      return source.slice(begin, source.indexOf("\n}", begin) + 2);
    });
    require("node:vm").runInNewContext(funcs.join("\n"), env);
    actors.push(env);
    return { messages, update: env.updateFrontendState, state: env.appState };
  }
  const left = pet("left", -300), right = pet("right", 200);
  const speak = { aiState: "speaking", latestAssistantText: "private", confName: "role" };
  const idle = { aiState: "idle" };
  left.update(speak);
  left.update(speak);
  left.update(idle);
  left.update(speak);
  assert.deepEqual(right.messages, [["pet-command", { type: "peer-speaking", direction: -1 }]]);
  assert.deepEqual(left.messages, []);
  left.update(idle);
  right.update(speak);
  assert.deepEqual(left.messages, [["pet-command", { type: "peer-speaking", direction: 1 }]]);
  now += 180000;
  left.state.hidden = true;
  right.update(idle);
  right.update(speak);
  left.state.hidden = false;
  left.update({ aiState: "thinking" });
  right.update(idle);
  right.update(speak);
  assert.equal(left.messages.length, 1);
});

test("route selection respects cursor, neighbour clearance, desktop bounds and anchor leash", () => {
  const s = sample();
  const choose = (home = -350) => stepTarget(s, home, () => .75);
  assert.equal(choose(), -287);
  assert.equal(choose(-410), -413);
  s.peers = [{ left: -190, right: -110, top: 10, bottom: 300 }];
  assert.equal(choose(), -413);
  s.cursor = { x: -550, y: 200 };
  assert.equal(choose(), null);
  s.peers = [];
  s.area.width = 680;
  assert.equal(choose(), null);
  s.area.width = 900;
  s.bounds.bottom = 780;
  assert.equal(choose(), null);
});

function rig() {
  const state = sample();
  let task, now = 0;
  const history = [];
  const controller = createExploration({
    clock: () => now, random: () => .5,
    schedule(fn, delay) { task = { fn, delay }; return {}; },
    sample: () => state,
    move(x, y) {
      const dx = x - state.anchor.x;
      state.bounds.left += dx;
      state.bounds.right += dx;
      state.anchor = { x, y };
      history.push(x);
      return ++state.revision;
    }
  });
  const step = () => { now += task.delay; task.fn(); };
  return { controller, state, history, step, delay: () => task?.delay };
}

test("short smooth horizontal motion does not accumulate drift or restart rapidly", () => {
  const r = rig();
  assert.equal(r.delay(), undefined);
  r.controller.configure(true);
  assert.equal(r.delay(), 3000);
  for (let i = 0; i < 5; i++) {
    r.step();
    for (let n = 0; n < 60 && r.delay() === 40; n++) r.step();
    assert.equal(r.delay(), 45 * 60000);
    assert.equal(r.state.anchor.y, 600);
  }
  assert.ok(r.history.length > 100);
  assert.ok(r.history.every((x,i) => Math.abs(x+350) <= 88 && (!i || Math.abs(x-r.history[i-1]) <= 2)));
});

test("manual movement, cursor approach or a new display interrupt in-flight steps", () => {
  for (const interfere of [
    s => { s.anchor.x = 0; s.revision++; },
    s => { s.cursor = {x:-330,y:300}; },
    s => { s.area = {...s.area, x:0}; },
    s => { s.peers = [null]; }
  ]) {
    const r = rig();
    r.controller.configure(true);
    for (let i = 0; i < 15; i++) r.step();
    const count = r.history.length;
    assert.ok(count);
    interfere(r.state);
    r.step();
    assert.equal(r.history.length, count);
    assert.equal(r.delay(), 45 * 60000);
  }
});
