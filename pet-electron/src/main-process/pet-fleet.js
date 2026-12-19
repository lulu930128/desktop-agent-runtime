// One Electron application, one control socket. A BrowserWindow owns a single
// Cubism instance and a single actor for its entire lifetime.
const path = require("node:path");
const fs = require("node:fs");
const { normalizePresentation } = require("./local-model");
const { createPlayback } = require("./playback");
const { loadState, saveState, cloneDefaultState } = require("../state");

function readBindings(env, llmDir, log) {
  if (!env.KURO_PRESENTATIONS) {
    let presentation = null;
    try { presentation = normalizePresentation(llmDir, JSON.parse(env.KURO_PRESENTATION || "null")); }
    catch { log("local-model-bootstrap-failed"); }
    let legacy = {};
    try {
      const voices = JSON.parse(env.KURO_PREVIEW_VOICES || "{}");
      if (voices && typeof voices === "object" && !Array.isArray(voices)) legacy = voices;
    } catch { log("preview-map-unavailable"); }
    return [{ id: "", presentation, revision: "", voice: "", previewVoices: legacy }];
  }
  const rows = JSON.parse(env.KURO_PRESENTATIONS);
  if (!Array.isArray(rows)) throw new Error("Invalid presentation roster");
  const bindings = new Map();
  for (const item of rows) {
    try {
      const presentation = normalizePresentation(llmDir, item.presentation);
      const id = presentation.confUid;
      if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]*$/.test(id) || bindings.has(id) ||
          !/^[a-f0-9]{16}$/.test(item.revision) || !/^[a-zA-Z0-9_-]*$/.test(item.voice)) {
        throw new Error("Invalid actor binding");
      }
      bindings.set(id, { id, presentation, revision: item.revision, voice: item.voice,
        controls: item.controls || { outfits: {}, expressions: {} }, defaultOutfit: item.defaultOutfit });
    } catch { log("actor-presentation-unavailable"); }
  }
  return Array.from(bindings.values());
}

function actorUrl(url, id) {
  if (!id) return url;
  const target = new URL(url);
  target.searchParams.set("client_role", "pet-presentation");
  target.searchParams.set("agent_id", id);
  return target.href;
}

function actorState(directory, binding, index, count, area) {
  const original = path.join(directory, "pet-shell-state.json");
  if (!binding.id) return { file: original, state: loadState(original) };
  const file = path.join(directory, "pets", binding.id, binding.revision + ".json");
  if (fs.existsSync(file)) return { file, state: loadState(file) };
  const state = cloneDefaultState();
  // Carry the pre-roster desktop into its original actor just once. Never
  // inherit another model's outfit or expression on a role/asset change.
  if (index === 0 && !fs.existsSync(path.join(directory, "pets")) && fs.existsSync(original)) {
    return { file, state: loadState(original) };
  }
  state.petAnchor = { x: area.x + Math.round(area.width * (index || count) / (count + 1)),
                      y: area.y + area.height - 24 };
  return { file, state };
}

// The saved control ID is an intent. Resolve parameters from this model's
// current profile on every launch, even if a prior release saved raw values.
function bindControls(binding, state, initial = false) {
  if (!binding.controls) return;
  const { outfits, expressions } = binding.controls;
  const wanted = initial ? binding.defaultOutfit : state.outfit.outfitId;
  const outfitId = Object.hasOwn(outfits, wanted) ? wanted : "normal";
  const outfit = outfits[outfitId];
  state.outfit = { outfitId, parameterIndex: null, parameterId: outfit?.parameterId || "", value: outfit?.value || 0 };
  const saved = state.expression.expressionId;
  const expressionId = Object.hasOwn(expressions, saved) ? saved : "neutral";
  const face = expressions[expressionId];
  state.expression = { expressionId, expressionLabel: face?.label || "一般", parameters: face?.parameters || {} };
}

function startFleet({ bindings, makePet, directory, area, sample, hasSample, log }) {
  const actors = new Map();
  const globalFile = path.join(directory, "pet-shell-state.json");
  const voices = bindings[0]?.id ? new Map(bindings.map(row => [row.id, row.voice]))
    : new Map(Object.entries(bindings[0]?.previewVoices || {}));
  const initial = loadState(globalFile).playback;
  // Volume belongs to the desktop. Preview audio is addressed to its renderer.
  const playback = createPlayback(initial, next => {
    saveState(globalFile, { ...loadState(globalFile), playback: next });
    for (const pet of actors.values()) pet.setSavedVolume(next);
  }, async command => {
    const target = resolve(command.agentId);
    if (!target) return null;
    if (command.action === "set-playback") {
      for (const pet of actors.values()) {
        if (pet !== target) void pet.play(command).catch(() => log("volume-delivery-unavailable"));
      }
    }
    return target.play(command);
  }, sample, voices, hasSample);
  function resolve(id) {
    return id ? actors.get(id) : actors.values().next().value;
  }
  bindings.forEach((binding, index) => {
    try {
      const { file, state } = actorState(directory, binding, index, bindings.length, area);
      const fresh = !fs.existsSync(file) && !(index === 0 && fs.existsSync(globalFile));
      bindControls(binding, state, fresh);
      binding.firstPlacement = Boolean(binding.id && fresh);
      state.playback = { ...initial };
      const pet = makePet(binding, file, state, playback);
      actors.set(binding.id, pet);
    } catch (error) { log("actor-window-unavailable", { id: binding.id, error: error.name }); }
  });
  return {
    resolve,
    summary: (selected) => [...actors].map(([agentId, pet]) => {
      const state = selected?.agentId === agentId ? selected : pet.getShellStatus();
      return { agentId, presentationInstance: state.presentationInstance,
        appearance: state.appearance, avatar: state.avatar,
        visible: !!state.petWindowPolicy?.visible, capability: state.capabilities.pet,
        anchor: state.petAnchor, zoom: state.petZoomScale, bounds: state.petModelScreenBounds,
        placement: state.petPlacementBounds, placing: state.placing };
    }),
    each: callback => actors.forEach(callback)
  };
}

module.exports = { readBindings, actorUrl, actorState, bindControls, startFleet };
