const { DEFAULT_TRANSFORM_OPTIONS } = require("./pet-transform-state");

const envelope = new Set(["action", "agentId", "expectedPresentation", "expectedInstanceId"]);
const validators = {
  opacity: value => Number.isFinite(value) && value >= 0 && value <= 100,
  scale: value => Number.isFinite(value) && value >= DEFAULT_TRANSFORM_OPTIONS.minZoomScale * 100 &&
    value <= DEFAULT_TRANSFORM_OPTIONS.maxZoomScale * 100,
  alwaysOnTop: value => typeof value === "boolean",
  x: Number.isSafeInteger,
  y: Number.isSafeInteger
};

function validAppearancePatch(payload) {
  const keys = Object.keys(payload).filter(key => !envelope.has(key));
  return keys.length > 0 && keys.every(key => Object.hasOwn(validators, key) && validators[key](payload[key]));
}

// Undo binary floating point noise from the ratio conversion, including 1.15 * 100.
function percent(ratio) {
  return Number((ratio * 100).toFixed(10));
}

function readAppearance(window, identity, requestedAlwaysOnTop, revision, inspector) {
  if (!window || window.isDestroyed() || !identity.agentId) return null;
  const current = inspector?.ready === true && inspector.transformRevision === revision &&
    Number.isFinite(inspector.zoomScale) && Number.isFinite(inspector.anchorScreenPoint?.x) &&
    Number.isFinite(inspector.anchorScreenPoint?.y);
  const opacity = window.getOpacity();
  return {
    ...identity, scope: "actor",
    opacity: Number.isFinite(opacity) ? percent(opacity) : null,
    alwaysOnTop: window.isAlwaysOnTop(), requestedAlwaysOnTop,
    scale: current ? percent(inspector.zoomScale) : null,
    x: current ? inspector.anchorScreenPoint.x : null,
    y: current ? inspector.anchorScreenPoint.y : null
  };
}

module.exports = { validAppearancePatch, readAppearance };
