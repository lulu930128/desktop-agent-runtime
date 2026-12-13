const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("../pet-electron/node_modules/typescript");
const source = fs.readFileSync(require.resolve("../pet-electron/renderer/src/live2d/performance.ts"), "utf8");
const api = {};
Function("exports", ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
}).outputText)(api);

const profile = {
  version: 1, model: "test.model3.json", bindings: { smile: "ParamSmile" },
  expressions: { joy: { smile: 0.5 }, sadness: { smile: -0.5 } }
};
const parameters = new Map([["ParamSmile", { index: 0, min: -10, max: 30, rest: 2 }]]);

test("model bindings use real limits and reject invalid or unbound channels", () => {
  const poses = api.compilePoses(profile, profile.model, parameters);
  assert.equal(poses.get("joy").get(0), 16);
  assert.equal(poses.get("sadness").get(0), -4);
  for (const bad of [null, { version: 0 }, { model: "different" }, { bindings: { smile: "ParamMouthOpenY" } },
    { expressions: { joy: { smile: 2 } } }, { expressions: { joy: { smile: NaN } } },
    { expressions: { run: { smile: 1 } } }]) {
    assert.throws(() => api.compilePoses(bad && { ...profile, ...bad }, profile.model, parameters));
  }
});

test("neutral releases the pose to the current animation, reset drops it immediately", () => {
  const controller = new api.ModelPerformance();
  controller.poses = api.compilePoses(profile, profile.model, parameters);
  let value;
  const model = { setParameterValueByIndex(index, target, weight) {
    assert.equal(index, 0);
    value = 3 + (target - 3) * weight;
  }};
  controller.setEmotion("joy", 0);
  controller.apply(model, 50);
  assert.ok(value > 3 && value < 16);
  controller.setEmotion("neutral", 50);
  controller.apply(model, 650);
  assert.equal(controller.snapshot().activeParameters, 0);
  controller.setEmotion("sadness", 650);
  controller.apply(model, 1650);
  assert.ok(value < 0);
  controller.reset();
  assert.equal(controller.snapshot().activeParameters, 0);
});

const kuro = require("../Open-LLM-VTuber/live2d-models/kuro/performance.json");
const blink = new Set(["ParamEyeLOpen", "ParamEyeROpen"]);
const axes = new Map(Object.values(kuro.gestures.axes).map((id, index) => {
  const limit = id.startsWith("ParamAngle") ? 30 : 1;
  return [id, { index, min: blink.has(id) ? 0 : -limit, max: limit, rest: blink.has(id) ? 1 : 0 }];
}));

function rig() {
  const controller = new api.ModelPerformance();
  controller.gestures = api.compileGestures(kuro.gestures, axes, blink);
  function frame(now, base = {}) {
    const values = Array.from(axes, ([id, axis]) => base[id] ?? axis.rest);
    controller.applyGesture({
      getParameterValueByIndex: i => values[i],
      setParameterValueByIndex: (i, v) => { values[i] = v; }
    }, now);
    return Object.fromEntries(Array.from(axes, ([id, axis]) => [id, values[axis.index]]));
  }
  return { controller, frame };
}

test("Kuro drives inputs only, with valid tracks for every speech and activity cue", () => {
  const physics = JSON.parse(fs.readFileSync(require.resolve(
    "../Open-LLM-VTuber/live2d-models/kuro/小黑01.physics3.json"), "utf8"));
  const outputs = new Set(physics.PhysicsSettings.flatMap(s => s.Output.map(o => o.Destination.Id)));
  for (const id of [...axes.keys(), ...Object.values(kuro.bindings)]) {
    assert.ok(!outputs.has(id) && !["ParamMouthOpenY", "Param10", "Param5", "Param9"].includes(id));
  }
  for (const event of ["thinking", "listening", "neutral", ...Object.keys(kuro.expressions)]) {
    const { controller, frame } = rig();
    if (["thinking", "listening"].includes(event)) controller.setActivity(event, 0);
    else controller.setEmotion(event, 0);
    assert.ok(controller.snapshot().gesture);
    assert.notDeepEqual(frame(400), frame(0));
    controller.reset();
    assert.equal(controller.snapshot().activeParameters, 0);
  }
});

test("Kuro preserves blink and look, limits angles, and fades out on interruption", () => {
  const { controller, frame } = rig();
  controller.setActivity("thinking", 0);
  const look = frame(190, { ParamEyeBallX: 0.8 });
  assert.equal(look.ParamEyeBallX, 1);
  assert.ok(look.ParamAngleX > 0 && look.ParamAngleX < 3);
  controller.setActivity("speaking", 200);
  controller.setEmotion("joy", 200, "first");
  const smile = frame(650, { ParamEyeLOpen: 0, ParamEyeROpen: 0.5, ParamAngleY: -28 });
  assert.equal(smile.ParamEyeLOpen, 0);
  assert.ok(Math.abs(smile.ParamEyeROpen - 0.09) < 0.001);
  assert.equal(smile.ParamAngleY, -30);
  controller.setEmotion(null, 650);
  assert.ok(frame(690).ParamAngleY < 0);
  assert.equal(frame(1500).ParamAngleY, 0);
  assert.equal(controller.snapshot().activeParameters, 0);
});

test("one wink per turn even if speech is split, another turn can wink again", () => {
  const { controller, frame } = rig();
  controller.setEmotion("smirk", 0, "a");
  assert.equal(frame(430).ParamEyeLOpen, 0);
  assert.equal(frame(440).ParamEyeROpen, 1);
  frame(1200);
  controller.setEmotion(null, 1210);
  controller.setEmotion("smirk", 1300, "a");
  assert.equal(frame(1730).ParamEyeLOpen, 1);
  controller.setEmotion(null, 1800);
  controller.setEmotion("smirk", 2000, "b");
  assert.equal(frame(2430).ParamEyeLOpen, 0);
});

test("reject invalid tracks, aliases and attempts to reopen eyes", () => {
  const make = (points, id = "ParamEyeLOpen") => api.compileGestures({
    axes: { closeLeft: id }, cues: { joy: { name: "wink", tracks: { closeLeft: points } } }
  }, axes, blink);
  for (const points of [[], [[100, -1]], [[20, 0], [20, 1]], [[10, NaN]], [[-1, 1]], [[50, 2]]]) {
    assert.throws(() => make(points));
  }
  assert.throws(() => make([[100, 1]], "ParamAngleZ"));
  assert.throws(() => make([[100, 1]], "ParamMouthOpenY"));
  assert.equal(api.compileGestures(undefined, axes, blink).size, 0);
});
