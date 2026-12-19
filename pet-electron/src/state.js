const fs = require("fs");
const path = require("path");

const DEFAULT_STATE = {
  mode: "pet",
  hidden: false,
  playback: { volume: 50, restore: 50 },
  forceIgnoreMouse: false,
  petSpanAllDisplays: false,
  petOpacity: 100,
  petAlwaysOnTop: true,
  petZoomScale: 1,
  petAnchor: null,
  petGameMode: false,
  petEffects: true,
  petIdle: true,
  petExplore: false,
  outfit: {
    outfitId: "normal",
    parameterId: "Param10",
    parameterIndex: null,
    value: 0
  },
  expression: {
    expressionId: "neutral",
    expressionLabel: "一般",
    parameters: {}
  },
  boundsByMode: {
    pet: {
      x: 96,
      y: 96,
      width: 500,
      height: 760
    }
  }
};

function cloneDefaultState() {
  return JSON.parse(JSON.stringify(DEFAULT_STATE));
}

function mergeState(candidate) {
  const next = cloneDefaultState();

  if (!candidate || typeof candidate !== "object") {
    return next;
  }


  next.hidden = candidate.hidden === true;
  next.petEffects = candidate.petEffects !== false;
  next.petIdle = candidate.petIdle !== false;
  next.petExplore = candidate.petExplore === true;
  if (typeof candidate.forceIgnoreMouse === "boolean") {
    next.forceIgnoreMouse = candidate.forceIgnoreMouse;
  }

  if (typeof candidate.petSpanAllDisplays === "boolean") {
    next.petSpanAllDisplays = candidate.petSpanAllDisplays;
  }

  if (typeof candidate.petGameMode === "boolean") {
    next.petGameMode = candidate.petGameMode;
  }

  if (Number.isFinite(candidate.petOpacity) && candidate.petOpacity >= 0 && candidate.petOpacity <= 100) {
    next.petOpacity = candidate.petOpacity;
  }
  if (typeof candidate.petAlwaysOnTop === "boolean") {
    next.petAlwaysOnTop = candidate.petAlwaysOnTop;
  }

  if (Number.isFinite(candidate.petZoomScale)) {
    next.petZoomScale = Math.max(0.2, Math.min(8, Number(candidate.petZoomScale)));
  }

  if (candidate.petAnchor && typeof candidate.petAnchor === "object") {
    const x = Number(candidate.petAnchor.x);
    const y = Number(candidate.petAnchor.y);
    if (Number.isFinite(x) && Number.isFinite(y)) {
      next.petAnchor = {
        x,
        y
      };
    }
  }



  if (candidate.outfit && typeof candidate.outfit === "object") {
    const outfit = candidate.outfit;
    const parameterId = String(outfit.parameterId || "Param10");
    const normalizedParameterId = parameterId === "\u5e3dT" ? "Param10" : parameterId;
    next.outfit = {
      outfitId: String(outfit.outfitId || "normal"),
      parameterId: normalizedParameterId,
      parameterIndex:
        normalizedParameterId === "Param10"
          ? null
          : Number.isInteger(outfit.parameterIndex) && outfit.parameterIndex >= 0
            ? outfit.parameterIndex
            : null,
      value: Number.isFinite(Number(outfit.value))
        ? Math.max(0, Math.min(1, Number(outfit.value)))
        : 0
    };
  }

  if (candidate.expression && typeof candidate.expression === "object") {
    const expression = candidate.expression;
    const parameters = {};
    if (expression.parameters && typeof expression.parameters === "object") {
      for (const [key, value] of Object.entries(expression.parameters)) {
        const parameterId = String(key || "").trim();
        const numberValue = Number(value);
        if (!parameterId || !Number.isFinite(numberValue)) {
          continue;
        }
        parameters[parameterId] = Math.max(-1, Math.min(1, numberValue));
      }
    }
    next.expression = {
      expressionId: String(expression.expressionId || "neutral"),
      expressionLabel: String(expression.expressionLabel || "一般"),
      parameters
    };
  }

  if (candidate.boundsByMode && typeof candidate.boundsByMode === "object") {
    for (const mode of ["pet"]) {
      const bounds = candidate.boundsByMode[mode];
      if (!bounds || typeof bounds !== "object") {
        continue;
      }

      const current = next.boundsByMode[mode];
      next.boundsByMode[mode] = {
        x: Number.isFinite(bounds.x) ? Math.round(bounds.x) : current.x,
        y: Number.isFinite(bounds.y) ? Math.round(bounds.y) : current.y,
        width: Number.isFinite(bounds.width) ? Math.round(bounds.width) : current.width,
        height: Number.isFinite(bounds.height) ? Math.round(bounds.height) : current.height
      };
    }
  }



  const saved = candidate.previousPlacement;
  if (saved && Number.isFinite(saved.anchor?.x) && Number.isFinite(saved.anchor?.y) &&
      Number.isFinite(saved.zoomScale) && saved.zoomScale > 0) {
    next.previousPlacement = { anchor: { x: saved.anchor.x, y: saved.anchor.y }, zoomScale: saved.zoomScale };
  }
  const volume = candidate.playback?.volume;
  const restore = candidate.playback?.restore;
  if (Number.isInteger(volume) && volume >= 0 && volume <= 100) {
    next.playback.volume = volume;
    next.playback.restore = volume > 0 ? volume :
      (Number.isInteger(restore) && restore > 0 && restore <= 100 ? restore : 50);
  }
  return next;
}

function loadState(statePath) {
  try {
    if (!fs.existsSync(statePath)) {
      return cloneDefaultState();
    }

    const raw = fs.readFileSync(statePath, "utf8");
    return mergeState(JSON.parse(raw));
  } catch (error) {
    console.warn("[pet-electron] Failed to load state, using defaults:", error);
    return cloneDefaultState();
  }
}

function saveState(statePath, state) {
  const normalized = mergeState(state);
  fs.mkdirSync(path.dirname(statePath), { recursive: true });
  const temp = statePath + "." + process.pid + ".tmp";
  try {
    fs.writeFileSync(temp, JSON.stringify(normalized, null, 2), "utf8");
    fs.renameSync(temp, statePath);
  } finally {
    if (fs.existsSync(temp)) fs.unlinkSync(temp);
  }
}

module.exports = {
  DEFAULT_STATE,
  cloneDefaultState,
  loadState,
  mergeState,
  saveState
};
