const path = require("path");
const fs = require("fs");
const {
  app,
  BrowserWindow,
  desktopCapturer,
  screen,
  session
} = require("electron");
const { protocol, net, dialog } = require('electron');
const { createAvatarPicker } = require("./main-process/avatar-picker");
const { nativeCatalog, normalizePresentation, registerModelProtocol } = require('./main-process/local-model');
const { repairPlacement } = require('./main-process/pet-visibility');
const { withTimeout, petCapability } = require('./main-process/pet-status');
protocol.registerSchemesAsPrivileged([{ scheme: 'kuro-model', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }]);
const { cloneDefaultState, saveState } = require("./state");
const { startControlServer: createControlServer } = require("./main-process/control-server");
const { createPetContextMenu } = require("./main-process/menus");
const { createPetLogger } = require("./main-process/pet-logger");
const {
  resolvePetDisplayContext,
  resolvePetLayout,
  resolveZoomAwarePetHostSize
} = require("./main-process/pet-layout");
const {
  hostContainsBounds,
  normalizeHostBounds,
  normalizeScreenBounds,
  resolveHostResizeAction,
  resolvePetHostBounds,
  shouldFreezePetHostRelocation
} = require("./main-process/pet-host-envelope");
const {
  advancePetTransformState,
  applyPetTransformRequest,
  createPetTransformState,
  isCurrentTransformRevision
} = require("./main-process/pet-transform-state");
const { resolvePetMousePolicy } = require("./main-process/pet-mouse-policy");
const { resolvePetWindowPolicy } = require("./main-process/pet-window-policy");
const { validAppearancePatch, readAppearance } = require("./main-process/pet-appearance");
const {
  canMutateFixedPetShell,
  readNativeContentBounds,
  reconcileFixedPetShell,
  resolveFixedDesktopShellBounds
} = require("./main-process/pet-fixed-shell");

const APP_NAME = "Kuro Pet Electron";
const APP_USER_MODEL_ID = "kuro.desktop-agent";
const CONTROL_SERVICE = "kuro-pet-control";
const CONTROL_PROTOCOL_VERSION = 1;
const APP_STARTED_AT = new Date().toISOString();
const APP_INSTANCE_ID = process.env.KURO_PET_INSTANCE_ID || `${process.pid}-${Date.now().toString(36)}`;
const TEMP_MAX_RENDER_PERFORMANCE = false;
const CONTROL_HOST = process.env.KURO_PET_CONTROL_HOST || "127.0.0.1";
const CONTROL_PORT = Number(process.env.KURO_PET_CONTROL_PORT || "23567");
const PET_CURSOR_POLL_MS = 50;
const PET_CURSOR_HEARTBEAT_MS = 750;
const PET_INTERACTION_LEASE_TIMEOUT_MS = 1800;
const PET_ANCHOR_SAVE_DELAY_MS = 240;
const PET_HOST_SHRINK_DELAY_MS = 360;
const PET_FIXED_DESKTOP_SHELL = process.env.KURO_PET_FIXED_DESKTOP_SHELL !== "0";
const PET_HOST_MODE = PET_FIXED_DESKTOP_SHELL
  ? "fixed-desktop-shell-v1"
  : "model-bounds-follow-v6";
const PET_INTERACTION_ZOOM_IDLE_MS = 180;
const PET_INTERACTION_FREEZE_HOST =
  !PET_FIXED_DESKTOP_SHELL &&
  process.env.KURO_PET_INTERACTION_FREEZE_HOST === "1";

if (TEMP_MAX_RENDER_PERFORMANCE) {
  app.commandLine.appendSwitch("disable-frame-rate-limit");
  app.commandLine.appendSwitch("disable-background-timer-throttling");
  app.commandLine.appendSwitch("disable-renderer-backgrounding");
  app.commandLine.appendSwitch("disable-backgrounding-occluded-windows");
}

const projectRoot = path.resolve(__dirname, "..");
const repoRoot = path.resolve(projectRoot, "..");
const bootInputs = require("./main-process/boot-inputs").bootInputs(repoRoot);
const rendererEntry = path.join(projectRoot, "renderer-dist", "index.html");
const iconPath = path.join(projectRoot, "src", "assets", "favicon.ico");
const MIN_PET_ZOOM_SCALE = 0.2;
const MAX_PET_ZOOM_SCALE = 8;
const MIN_PET_WINDOW_WIDTH = 280;
const MIN_PET_WINDOW_HEIGHT = 420;

const petLog = createPetLogger(app);

app.setName(APP_NAME);
if (process.platform === "win32") {
  app.setAppUserModelId(APP_USER_MODEL_ID);
}

const { actorUrl, readBindings, startFleet } = require("./main-process/pet-fleet");
let fleet = null;
let controlServer = null;
let cursorTimer = null;

// Cursor coordinates are global DIPs. Sample once per fleet at the existing
// tracking rate, keeping heartbeat and hover decisions local to each actor.
function syncCursorTimer() {
  let active = false;
  fleet?.each(pet => { active ||= pet.tracking(); });
  if (!active) {
    clearInterval(cursorTimer);
    cursorTimer = null;
  } else if (!cursorTimer) {
    cursorTimer = setInterval(() => {
      const point = screen.getCursorScreenPoint();
      fleet.each(pet => { if (pet.tracking()) pet.broadcastPetCursorPoint(point); });
    }, PET_CURSOR_POLL_MS);
    cursorTimer.unref?.();
  }
}

function makePet(binding, statePath, appState, playback) {
const presentationInstance = require("node:crypto").randomUUID();
const backendUrl = value => actorUrl(value || "ws://127.0.0.1:23456/client-ws", binding.id);
let localPresentation = binding.presentation;
let modelRequestedAt = Date.now();
let runtimeCapabilities = { pet: { state: 'loading', responsive: false } };
let latestPetCapabilityInspector = null;
let latestPetCapabilityObservedAt = 0;
let capabilityRefreshPending = false;
let petPlacementRecoveryReason = 'startup';

async function refreshRuntimeCapabilities() {
  if (capabilityRefreshPending) return;
  capabilityRefreshPending = true;
  try {
    const inspector = await withTimeout(readLive2DInspectorSnapshot(), 600, null);
    latestPetCapabilityInspector = inspector;
    latestPetCapabilityObservedAt = Date.now();
    runtimeCapabilities = { pet: petCapability(inspector, localPresentation,
      Date.now() - modelRequestedAt, getAllDisplays(), readNativeContentBounds(mainWindow), isPetNativeWindowVisible()) };
  } finally { capabilityRefreshPending = false; }
}

let mainWindow = null;
const avatars = binding.id ? createAvatarPicker({
  directory: path.join(path.dirname(statePath), "avatars"),
  send: avatar => broadcast("pet-command", { type: "avatar-select", avatar }),
  chooseFile: async () => {
    const choice = await dialog.showOpenDialog(mainWindow, {
      title: "選擇這位角色的本機模型",
      filters: [{ name: "單檔 3D 模型", extensions: ["glb", "vrm"] }],
      properties: ["openFile", "dontAddToRecent"]
    });
    return choice.canceled ? null : choice.filePaths[0];
  },
  warn: reason => {
    petLog("avatar-unavailable", { reason });
    if (!mainWindow || mainWindow.isDestroyed() || appIsQuitting) return;
    const messages = {
      module: "找不到 3D 渲染模組。請安裝桌寵渲染相依套件並重新建置桌寵。",
      gpu: "無法建立或維持 WebGL 2 畫面。請檢查圖形加速或顯示驅動程式，桌寵將嘗試保留可用的外觀。",
      live2d: "這位角色的 Live2D 模型還沒準備好。請檢查本機角色模型，再從外觀選單重試。",
      format: "3D 檔案無法解析或沒有可見網格。請使用完整內嵌貼圖、未壓縮的 GLB 2.0 或 VRM 模型。",
      file: "請選擇 96 MiB 以內的本機 GLB 或 VRM 單檔。模型和貼圖需包在同一個檔案裡。",
      render: "模型載入失敗。請檢查檔案、內嵌貼圖與 WebGL 2 支援，或從外觀選單換回 Live2D。",
      save: "目前外觀只套用到這次開啟的視窗。下次啟動將使用上次成功儲存的外觀。"
    };
    void dialog.showMessageBox(mainWindow, {
      type: "warning", title: "桌寵外觀", message: messages[reason] || messages.render, buttons: ["知道了"]
    }).catch(() => {});
  }
}) : null;
let hoveredComponents = new Map();
let componentHoverLeaseAt = new Map();
let activeWindowDrag = null;
let lastPetMousePolicy = null;
let lastPetWindowPolicy = null;
let petWindowLayerRefreshGeneration = 0;
let petWindowLayerRepairScheduled = false;
let tracking = false;
let rendererUnavailable = false;
let petInteractionLeaseTimer = null;
let lastPetCursorPoint = null;
let petAnchorSaveTimer = null;
let petHostShrinkTimer = null;
let pendingPetHostShrinkBounds = null;
let currentPetHostBounds = null;
let currentFixedPetShellBounds = null;
let fixedPetShellReconciliation = { state: "unknown", actualBounds: null, fallbackAttempted: false };
let pendingFixedPetShellTopology = false;
let fixedPetShellBoundsWriteCount = 0;
let fixedPetShellBoundsRejectedCount = 0;
let lastFixedPetShellBoundsWriteReason = null;
let lastFixedPetShellBoundsRejectedReason = null;
let latestPetModelScreenBounds = null;
let latestPlacementBounds = null;
let latestPetEnvelopeRevision = 0;
let petTransformState = null;
let petInteractionZoomTimer = null;
let pendingInteractionHostBounds = null;
let petHostRelocationSuppressedCount = 0;
let petHostRelocationAppliedCount = 0;
let lastPetHostRelocationSuppressedReason = null;
let lastPetHostRelocationAppliedReason = null;
let petInteractionState = {
  dragActive: false,
  zoomActive: false,
  lastZoomRequestAt: null
};
let live2dPreviewCaptureInFlight = null;
let latestFrontendState = {
  wsConnected: false,
  aiState: "idle",
  wsUrl: backendUrl(process.env.KURO_BACKEND_WS_URL),
  baseUrl: process.env.KURO_BACKEND_BASE_URL || "",
  confName: "",
  confUid: "",
  currentOutfitId: "normal",
  currentOutfitParameterId: "Param10",
  currentOutfitParameterIndex: null,
  currentOutfitValue: 0,
  currentExpressionId: "neutral",
  currentExpressionLabel: "一般",
  micEnabled: false,
  micPaused: false,
  cameraEnabled: false,
  screenEnabled: false,
  live2dInspectorOverlayEnabled: false
};
let appIsQuitting = false;
let menuOpen = false;
let nextPeerLook = 0;
const { windowEdges, surface } = require("./main-process/vrm-space");
function vrmAvailable() {
  return avatars?.status().kind === "vrm" && !avatars.status().pending && !appIsQuitting &&
    !appState.hidden && !appState.petGameMode && appState.petOpacity > 0 &&
    isPetNativeWindowVisible() && !isPetInteractionActive() && !live2dPreviewCaptureInFlight;
}
let vrmBusy = false;
function sampleSpace(manual = false, placement = false) {
    if (!placement && vrmBusy && avatars?.status().kind === "vrm") return null;
    if (!fleet || binding.firstPlacement) return null;
    if (manual) {
      if (!vrmAvailable()) return null;
    } else if (!appState.petExplore || !availableForGesture() ||
        latestFrontendState.currentExpressionId !== "neutral") return null;
    const { anchor, revision } = ensurePetTransformState();
    const display = screen.getDisplayNearestPoint({ x: Math.round(anchor.x), y: Math.round(anchor.y) });
    const peers = [];
    fleet.each(pet => {
      const peer = pet.visibleBounds();
      if (peer && peer.id !== binding.id) peers.push(peer.bounds);
    });
    return { anchor, revision, area: display.workArea, peers, cursor: screen.getCursorScreenPoint(),
      bounds: avatars?.status().kind === "vrm" ? latestPlacementBounds : latestPetModelScreenBounds };
}
let vrmRoute = false;
const exploration = require("./main-process/pet-exploration").createExploration({
  sample: sampleSpace,
  travel: enabled => {
    if (!vrmRoute && avatars?.status().kind !== "vrm") return;
    vrmRoute = enabled;
    broadcast("pet-command", {type:"vrm-travel", enabled});
  },
  move: (x, y) => commitPetTransformValues({ anchor: { x, y } },
    { deferSave: true, exploring: true }).revision
});

function availableForGesture() {
  return !appIsQuitting && !menuOpen && !appState.hidden && !appState.petGameMode &&
    appState.petIdle && appState.petOpacity > 0 && isPetNativeWindowVisible() &&
    latestFrontendState.wsConnected && latestFrontendState.aiState === "idle" &&
    !isPetInteractionActive() && !componentHoverLeaseAt.size && !live2dPreviewCaptureInFlight &&
    !avatars?.status().pending && (canPerform() || avatars?.status().kind === "vrm");
}

function observeSpeaker(sourceId, x) {
  if (sourceId === binding.id || !availableForGesture() || !latestPetModelScreenBounds ||
      Date.now() < nextPeerLook) return;
  const delta = x - ensurePetTransformState().anchor.x;
  if (Math.abs(delta) < 25) return;
  nextPeerLook = Date.now() + 120_000;
  broadcast("pet-command", { type: "peer-speaking", direction: Math.sign(delta) });
}

function normalizePetZoomScale(value) {
  const zoomScale = Number(value);
  if (!Number.isFinite(zoomScale)) {
    return 1;
  }
  return Math.max(MIN_PET_ZOOM_SCALE, Math.min(MAX_PET_ZOOM_SCALE, zoomScale));
}

function saveCurrentState() {
  if (!statePath) {
    return;
  }
  saveState(statePath, appState);
}

function schedulePetAnchorSave() {
  if (petAnchorSaveTimer) {
    clearTimeout(petAnchorSaveTimer);
  }
  petAnchorSaveTimer = setTimeout(() => {
    petAnchorSaveTimer = null;
    saveCurrentState();
  }, PET_ANCHOR_SAVE_DELAY_MS);
  petAnchorSaveTimer.unref?.();
}

function flushPetAnchorSave() {
  if (petAnchorSaveTimer) {
    clearTimeout(petAnchorSaveTimer);
    petAnchorSaveTimer = null;
  }
  saveCurrentState();
}

function setBoundsForCurrentMode() {
  saveCurrentState();
}

function getWindowBoundsForMode(mode) {
  return appState.boundsByMode.pet;
}


function arrangePet(restore = false, prior = null) {
  if (isPetInteractionActive()) return { ok: false, error: "pet-interaction-active" };
  const current = ensurePetTransformState();
  let next;
  if (restore) {
    next = appState.previousPlacement;
    if (!next) return { ok: false, error: "no-previous-placement" };
    delete appState.previousPlacement;
  } else {
    const peers = (prior || fleet.summary()).filter(row => row.agentId !== binding.id && row.visible && row.placement);
    const reference = peers[0]?.placement;
    const display = reference
      ? screen.getDisplayMatching({ x: Math.round(reference.left), y: Math.round(reference.top),
          width: Math.round(reference.width), height: Math.round(reference.height) })
      : screen.getPrimaryDisplay();
    const { placement, samePlacement } = require("./main-process/companion-placement");
    next = placement(latestPlacementBounds, current, display.workArea, peers.map(row => row.placement),
      { minZoomScale: MIN_PET_ZOOM_SCALE, maxZoomScale: MAX_PET_ZOOM_SCALE });
    if (!next) return { ok: false, error: "no-placement-available" };
    // Repeating the command in the same geometry must retain the undo target.
    if (samePlacement(current, next, latestPlacementBounds)) {
      return { ok: true, revision: current.revision, unchanged: true };
    }
    appState.previousPlacement = { anchor: { ...current.anchor }, zoomScale: current.zoomScale };
  }
  binding.firstPlacement = false;
  commitPetTransformValues(next, { broadcast: true });
  return { ok: true, revision: ensurePetTransformState().revision };
}

function resetPetBoundsToDefault() {
  const defaults = cloneDefaultState().boundsByMode.pet;
  const primaryArea = screen.getPrimaryDisplay().workArea;

  appState.boundsByMode.pet = {
    x: primaryArea.x + defaults.x,
    y: primaryArea.y + defaults.y,
    width: defaults.width,
    height: defaults.height
  };
  const defaultAnchor = getDefaultPetAnchor();
  resetPetHostEnvelope(defaultAnchor);
  // Qt can recover a side-on or animated-away model without a pointer hit.
  broadcast("pet-command", { type: "avatar-home" });
  setPetAnchor(defaultAnchor.x, defaultAnchor.y);
  showPetWindow();
  return { ...ensurePetTransformState().anchor };
}

function getAllDisplays() {
  return screen.getAllDisplays().sort((a, b) => a.bounds.x - b.bounds.x || a.bounds.y - b.bounds.y);
}

function rebuildFixedPetShellBounds() {
  currentFixedPetShellBounds = resolveFixedDesktopShellBounds(getAllDisplays());
  return { ...currentFixedPetShellBounds };
}

function getFixedPetShellBounds() {
  return currentFixedPetShellBounds
    ? { ...currentFixedPetShellBounds }
    : resolveFixedDesktopShellBounds(getAllDisplays());
}

function isPetNativeWindowVisible() {
  try {
    return Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() && !mainWindow.isMinimized());
  } catch {
    return false;
  }
}

function observePetCapability() {
  const inspector = Date.now() - latestPetCapabilityObservedAt <= 6000
    && latestPetCapabilityInspector?.transformRevision === petTransformState?.revision
    ? latestPetCapabilityInspector : null;
  return petCapability(inspector, localPresentation, Date.now() - modelRequestedAt,
    getAllDisplays(), readNativeContentBounds(mainWindow), isPetNativeWindowVisible());
}

function reconcilePetNativeShell(reason) {
  if (!PET_FIXED_DESKTOP_SHELL || !mainWindow || mainWindow.isDestroyed()) return;
  if (isPetInteractionActive()) {
    pendingFixedPetShellTopology = true;
    return;
  }
  pendingFixedPetShellTopology = false;
  rebuildFixedPetShellBounds();
  fixedPetShellReconciliation = reconcileFixedPetShell({
    window: mainWindow,
    displays: getAllDisplays(),
    anchor: ensurePetTransformState().anchor,
    reason,
    applyBounds: applyMainWindowBounds
  });
  petLog("fixed-pet-shell-readback", { reason, ...fixedPetShellReconciliation });
  broadcastPetHostState();
}

function flushPendingFixedPetShellTopology() {
  if (pendingFixedPetShellTopology && !isPetInteractionActive()) {
    reconcilePetNativeShell("display-topology");
  }
}

function getPetHostSizingMode() {
  if (PET_FIXED_DESKTOP_SHELL) {
    return "compact-render-surface";
  }
  return latestPetModelScreenBounds ? "model-bounds" : "bootstrap-fallback";
}

function getVirtualWorkAreaBounds() {
  const displays = getAllDisplays();
  if (!displays.length) {
    return { x: 0, y: 0, width: 1280, height: 720 };
  }

  const areas = displays.map((display) => display.workArea);
  const left = Math.min(...areas.map((area) => area.x));
  const top = Math.min(...areas.map((area) => area.y));
  const right = Math.max(...areas.map((area) => area.x + area.width));
  const bottom = Math.max(...areas.map((area) => area.y + area.height));

  return {
    x: left,
    y: top,
    width: Math.max(1, right - left),
    height: Math.max(1, bottom - top)
  };
}

function getPetHostBounds() {
  if (PET_FIXED_DESKTOP_SHELL) {
    return readNativeContentBounds(mainWindow);
  }
  if (!currentPetHostBounds) {
    currentPetHostBounds = { ...getFallbackPetLayout().hostBounds };
  }
  return { ...currentPetHostBounds };
}

function applyMainWindowBounds(bounds, reason) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return false;
  }
  const normalized = normalizeHostBounds(bounds);
  if (!normalized) {
    return false;
  }
  if (
    PET_FIXED_DESKTOP_SHELL &&
    appState.mode === "pet" &&
    !canMutateFixedPetShell(reason)
  ) {
    fixedPetShellBoundsRejectedCount += 1;
    lastFixedPetShellBoundsRejectedReason = String(reason || "unspecified");
    petLog("fixed-pet-shell-bounds-rejected", {
      reason: lastFixedPetShellBoundsRejectedReason,
      requestedBounds: normalized
    });
    return false;
  }

  const current = mainWindow.getBounds();
  const unchanged =
    current.x === normalized.x &&
    current.y === normalized.y &&
    current.width === normalized.width &&
    current.height === normalized.height;
  if (!unchanged) {
    mainWindow.setBounds(normalized, false);
  }
  if (PET_FIXED_DESKTOP_SHELL && appState.mode === "pet") {
    const actual = mainWindow.getBounds();
    const changed = actual.x !== current.x || actual.y !== current.y
      || actual.width !== current.width || actual.height !== current.height;
    fixedPetShellBoundsWriteCount += changed ? 1 : 0;
    lastFixedPetShellBoundsWriteReason = String(reason || "unspecified");
  }
  return !unchanged;
}

function getDefaultPetAnchorRequest() {
  const defaults = cloneDefaultState().boundsByMode.pet;
  const primaryArea = screen.getPrimaryDisplay().workArea;
  return {
    x: primaryArea.x + defaults.x + defaults.width / 2,
    y: primaryArea.y + primaryArea.height - 24
  };
}

function getFallbackPetLayout(point = null) {
  return resolvePetLayout(
    point || appState.petAnchor || getDefaultPetAnchorRequest(),
    getAllDisplays(),
    resolveZoomAwarePetHostSize(appState.petZoomScale)
  );
}

function getDefaultPetAnchor() {
  return getFallbackPetLayout(getDefaultPetAnchorRequest()).anchor;
}

function ensurePetAnchor() {
  if (petTransformState) {
    return { ...petTransformState.anchor };
  }
  const fallback = getDefaultPetAnchorRequest();
  const anchor = {
    x: Number.isFinite(Number(appState.petAnchor?.x))
      ? Number(appState.petAnchor.x)
      : fallback.x,
    y: Number.isFinite(Number(appState.petAnchor?.y))
      ? Number(appState.petAnchor.y)
      : fallback.y
  };
  appState.petAnchor = anchor;
  return { ...anchor };
}

function ensurePetTransformState() {
  if (!petTransformState) {
    petTransformState = createPetTransformState(
      {
        revision: 1,
        anchor: ensurePetAnchor(),
        zoomScale: appState.petZoomScale
      },
      {
        minZoomScale: MIN_PET_ZOOM_SCALE,
        maxZoomScale: MAX_PET_ZOOM_SCALE
      }
    );
  }
  appState.petAnchor = { ...petTransformState.anchor };
  appState.petZoomScale = petTransformState.zoomScale;
  return {
    revision: petTransformState.revision,
    anchor: { ...petTransformState.anchor },
    zoomScale: petTransformState.zoomScale
  };
}

function buildPetTransformStatePayload(sourceRequestId = null) {
  const transform = ensurePetTransformState();
  return {
    type: "pet-transform-set",
    transformRevision: transform.revision,
    petAnchor: { ...transform.anchor },
    zoomScale: transform.zoomScale,
    sourceRequestId:
      Number.isSafeInteger(Number(sourceRequestId)) && Number(sourceRequestId) >= 0
        ? Number(sourceRequestId)
        : null
  };
}

function broadcastPetTransformState(sourceRequestId = null) {
  broadcast("pet-command", buildPetTransformStatePayload(sourceRequestId));
}

function acceptPetTransformState(nextState, options = {}) {
  if (!options.exploring && (appState.petExplore || vrmRoute)) exploration.interrupt(true);
  petTransformState = createPetTransformState(
    nextState,
    {
      minZoomScale: MIN_PET_ZOOM_SCALE,
      maxZoomScale: MAX_PET_ZOOM_SCALE
    }
  );
  appState.petAnchor = { ...petTransformState.anchor };
  appState.petZoomScale = petTransformState.zoomScale;
  if (options.deferSave === true) {
    schedulePetAnchorSave();
  } else {
    flushPetAnchorSave();
  }
  clearPetHostShrinkTimer();
  latestPetModelScreenBounds = latestPlacementBounds = null;
  latestPetEnvelopeRevision = 0;
  if (options.broadcast !== false) {
    broadcastPetTransformState(options.sourceRequestId);
  }
  return ensurePetTransformState();
}

function commitPetTransformValues(nextValues, options = {}) {
  const result = advancePetTransformState(
    ensurePetTransformState(),
    nextValues,
    {
      minZoomScale: MIN_PET_ZOOM_SCALE,
      maxZoomScale: MAX_PET_ZOOM_SCALE
    }
  );
  if (!result.changed) {
    if (options.broadcast === true) {
      broadcastPetTransformState(options.sourceRequestId);
    }
    return ensurePetTransformState();
  }
  return acceptPetTransformState(result.state, options);
}

function buildPetHostStatePayload(type = "pet-host-set") {
  const transform = ensurePetTransformState();
  const anchor = transform.anchor;
  const displayContext = resolvePetDisplayContext(anchor, getAllDisplays());
  return {
    type,
    transformRevision: transform.revision,
    petHostMode: PET_HOST_MODE,
    petHostSizing: getPetHostSizingMode(),
    petFixedDesktopShell: PET_FIXED_DESKTOP_SHELL,
    petShellBounds: PET_FIXED_DESKTOP_SHELL ? getPetHostBounds() : null,
    petHostBounds: getPetHostBounds(),
    petModelScreenBounds: latestPetModelScreenBounds
      ? { ...latestPetModelScreenBounds }
      : null,
    petDisplayId: displayContext.displayId,
    petDisplayScaleFactor: displayContext.scaleFactor,
    petWorkArea: displayContext.workArea
  };
}

function broadcastPetHostState(type = "pet-host-set") {
  broadcast("pet-command", buildPetHostStatePayload(type));
}

function setPetAnchor(x, y, options = {}) {
  const currentAnchor = ensurePetTransformState().anchor;
  const requestedAnchor = {
    x: Number.isFinite(Number(x)) ? Number(x) : currentAnchor.x,
    y: Number.isFinite(Number(y)) ? Number(y) : currentAnchor.y
  };
  return commitPetTransformValues(
    { anchor: requestedAnchor },
    {
      deferSave: options.deferSave === true,
      broadcast: options.broadcast !== false,
      sourceRequestId: options.sourceRequestId
    }
  ).anchor;
}

function clearPetHostShrinkTimer() {
  if (petHostShrinkTimer) {
    clearTimeout(petHostShrinkTimer);
    petHostShrinkTimer = null;
  }
  pendingPetHostShrinkBounds = null;
}

function isPetInteractionActive() {
  return petInteractionState.dragActive || petInteractionState.zoomActive;
}

function shouldFreezeCurrentPetHostRelocation() {
  return shouldFreezePetHostRelocation({
    enabled: PET_INTERACTION_FREEZE_HOST,
    mode: appState.mode,
    dragActive: petInteractionState.dragActive,
    zoomActive: petInteractionState.zoomActive
  });
}

function setPetDragInteractionActive(active) {
  petInteractionState.dragActive = Boolean(active);
  flushPendingFixedPetShellTopology();
}

function markPetZoomInteractionActive() {
  petInteractionState.zoomActive = true;
  petInteractionState.lastZoomRequestAt = Date.now();
  if (petInteractionZoomTimer) {
    clearTimeout(petInteractionZoomTimer);
  }
  petInteractionZoomTimer = setTimeout(() => {
    petInteractionZoomTimer = null;
    petInteractionState.zoomActive = false;
    flushPendingFixedPetShellTopology();
  }, PET_INTERACTION_ZOOM_IDLE_MS);
  petInteractionZoomTimer.unref?.();
}

function clearPetInteractionTimer() {
  if (petInteractionZoomTimer) {
    clearTimeout(petInteractionZoomTimer);
    petInteractionZoomTimer = null;
  }
  petInteractionState.zoomActive = false;
}

function suppressPetHostRelocation(bounds, reason) {
  pendingInteractionHostBounds = { ...bounds };
  petHostRelocationSuppressedCount += 1;
  lastPetHostRelocationSuppressedReason = String(reason || "model-envelope");
}

function applyPetHostBounds(bounds, reason = "model-envelope") {
  const normalized = normalizeHostBounds(bounds);
  if (!normalized) {
    return false;
  }

  if (PET_FIXED_DESKTOP_SHELL) {
    fixedPetShellBoundsRejectedCount += 1;
    lastFixedPetShellBoundsRejectedReason = String(reason || "model-envelope");
    return false;
  }

  if (shouldFreezeCurrentPetHostRelocation()) {
    suppressPetHostRelocation(normalized, reason);
    return false;
  }

  const current = currentPetHostBounds;
  const unchanged =
    current &&
    current.x === normalized.x &&
    current.y === normalized.y &&
    current.width === normalized.width &&
    current.height === normalized.height;
  currentPetHostBounds = normalized;
  if (unchanged) {
    pendingInteractionHostBounds = null;
    return false;
  }

  if (mainWindow && !mainWindow.isDestroyed() && appState.mode === "pet") {
    applyMainWindowBounds(normalized, reason);
    petHostRelocationAppliedCount += 1;
    lastPetHostRelocationAppliedReason = String(reason || "model-envelope");
  }
  pendingInteractionHostBounds = null;
  broadcastPetHostState("pet-host-set");
  return true;
}

function resetPetHostEnvelope(anchor = null) {
  clearPetHostShrinkTimer();
  latestPetModelScreenBounds = latestPlacementBounds = null;
  latestPetEnvelopeRevision = 0;
  pendingInteractionHostBounds = null;
  if (PET_FIXED_DESKTOP_SHELL) {
    currentPetHostBounds = getFixedPetShellBounds();
    broadcastPetHostState("pet-host-set");
    return;
  }
  const fallbackBounds = getFallbackPetLayout(anchor || ensurePetAnchor()).hostBounds;
  currentPetHostBounds = null;
  applyPetHostBounds(fallbackBounds, "envelope-reset");
}

function handlePetModelEnvelope(payload) {
  const transform = ensurePetTransformState();
  if (!isCurrentTransformRevision(transform, Number(payload?.transformRevision))) {
    return false;
  }

  const modelScreenBounds = normalizeScreenBounds(payload?.modelScreenBounds);
  const desiredHostBounds = resolvePetHostBounds(modelScreenBounds, {
    minWidth: MIN_PET_WINDOW_WIDTH,
    minHeight: MIN_PET_WINDOW_HEIGHT
  });
  if (!modelScreenBounds || !desiredHostBounds) {
    return false;
  }

  latestPetModelScreenBounds = modelScreenBounds;
  vrmBusy = payload.vrmBusy === true;
  // Animation bounds drive clipping. Use the projected neutral pose for layout.
  latestPlacementBounds = normalizeScreenBounds(payload?.placementScreenBounds) || modelScreenBounds;
  if (binding.firstPlacement && fleet) {
    // Never auto-adjust a restored or user-positioned character. Wait for an
    // earlier sibling's first bounds so fresh windows don't start stacked.
    if (transform.revision !== 1 || isPetInteractionActive()) binding.firstPlacement = false;
    else {
      const rows = fleet.summary();
      const prior = rows.slice(0, rows.findIndex(row => row.agentId === binding.id));
      if (prior.every(row => row.placement && !row.placing || row.capability?.state === "unavailable") ||
          Date.now()-modelRequestedAt > 5000) {
        binding.firstPlacement = false;
        const arranged = arrangePet(false, prior);
        if (arranged.ok && !arranged.unchanged) return true;
      }
    }
  }
  // Envelope heartbeats are observations, not permission to move the pet.
  // Recover once after startup/topology changes, before any user positioning.
  if (!PET_FIXED_DESKTOP_SHELL && petPlacementRecoveryReason && !isPetInteractionActive()) {
    const reason = petPlacementRecoveryReason;
    petPlacementRecoveryReason = '';
    const repaired = repairPlacement(transform.anchor, getAllDisplays(), modelScreenBounds);
    if (Math.abs(repaired.x - transform.anchor.x) > 2 || Math.abs(repaired.y - transform.anchor.y) > 2) {
      commitPetTransformValues({ anchor: repaired }, { broadcast: true });
      petLog('pet-position-recovered', { reason });
      return true;
    }
  }
  latestPetEnvelopeRevision = transform.revision;
  if (PET_FIXED_DESKTOP_SHELL) {
    clearPetHostShrinkTimer();
    pendingInteractionHostBounds = null;
    return true;
  }
  const action = resolveHostResizeAction(currentPetHostBounds, desiredHostBounds);

  if (
    shouldFreezeCurrentPetHostRelocation() &&
    (action === "apply" || action === "shrink")
  ) {
    clearPetHostShrinkTimer();
    suppressPetHostRelocation(desiredHostBounds, `interaction-${action}`);
    return true;
  }

  if (action === "apply") {
    clearPetHostShrinkTimer();
    return applyPetHostBounds(desiredHostBounds, "envelope-expanded");
  }

  if (action === "shrink") {
    pendingPetHostShrinkBounds = desiredHostBounds;
    if (!petHostShrinkTimer) {
      petHostShrinkTimer = setTimeout(() => {
        petHostShrinkTimer = null;
        const pendingBounds = pendingPetHostShrinkBounds;
        pendingPetHostShrinkBounds = null;
        if (pendingBounds) {
          applyPetHostBounds(pendingBounds, "envelope-shrunk");
        }
      }, PET_HOST_SHRINK_DELAY_MS);
      petHostShrinkTimer.unref?.();
    }
    return true;
  }

  clearPetHostShrinkTimer();
  return true;
}

function findDisplayForBounds(bounds) {
  const point = {
    x: bounds.x + Math.round(bounds.width / 2),
    y: bounds.y + Math.round(bounds.height / 2)
  };
  return screen.getDisplayNearestPoint(point);
}

function clampBoundsToDisplay(bounds, display) {
  const area = display.workArea;
  const width = Math.min(bounds.width, area.width);
  const height = Math.min(bounds.height, area.height);

  return {
    x: Math.min(Math.max(bounds.x, area.x), area.x + area.width - width),
    y: Math.min(Math.max(bounds.y, area.y), area.y + area.height - height),
    width,
    height
  };
}

function clampBoundsToVirtualDesktopWithOverflow(bounds, visibleMargin = 120) {
  const area = getVirtualWorkAreaBounds();
  const width = Math.max(1, Math.round(bounds.width));
  const height = Math.max(1, Math.round(bounds.height));
  const minVisibleX = Math.max(64, Math.min(visibleMargin, width));
  const minVisibleY = Math.max(64, Math.min(visibleMargin, height));

  return {
    x: Math.min(
      Math.max(bounds.x, area.x - width + minVisibleX),
      area.x + area.width - minVisibleX
    ),
    y: Math.min(
      Math.max(bounds.y, area.y - height + minVisibleY),
      area.y + area.height - minVisibleY
    ),
    width,
    height
  };
}


function resolveTargetBoundsForMode() {
  ensurePetAnchor();
  return PET_FIXED_DESKTOP_SHELL ? getFixedPetShellBounds() : getPetHostBounds();
}

function applyIgnoreMouseState() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }

  const now = Date.now();
  const interactiveHover = Array.from(hoveredComponents.entries()).some(
    ([componentName, hovered]) => {
      if (!hovered) return false;
      if (!PET_FIXED_DESKTOP_SHELL || appState.mode !== "pet") return true;
      const leaseAt = componentHoverLeaseAt.get(componentName) || 0;
      return now - leaseAt <= PET_INTERACTION_LEASE_TIMEOUT_MS;
    }
  );
  lastPetMousePolicy = resolvePetMousePolicy({
    mode: appState.mode,
    petGameMode: appState.petGameMode,
    forceIgnoreMouse: appState.forceIgnoreMouse,
    interactiveHover: interactiveHover && appState.petOpacity !== 0
  });
  mainWindow.setIgnoreMouseEvents(lastPetMousePolicy.ignoreMouseEvents, {
    forward: lastPetMousePolicy.forwardMouseMoves
  });
}

function updateComponentHoverLease(componentName, hovered) {
  const normalizedName = String(componentName || "").trim();
  if (!normalizedName || (hovered && !tracking)) return;
  hoveredComponents.set(normalizedName, Boolean(hovered));
  if (hovered) {
    componentHoverLeaseAt.set(normalizedName, Date.now());
    startPetInteractionLeaseWatchdog();
  } else {
    componentHoverLeaseAt.delete(normalizedName);
    if (!componentHoverLeaseAt.size) stopPetInteractionLeaseWatchdog();
  }
}

function failClosedPetInteraction(reason) {
  const hadInteractiveState = Array.from(hoveredComponents.values()).some(Boolean);
  clearPetInteractionState();
  if (hadInteractiveState) {
    petLog("pet-interaction-fail-closed", { reason });
  }
  applyIgnoreMouseState();
  flushPendingFixedPetShellTopology();
}

function startPetInteractionLeaseWatchdog() {
  if (petInteractionLeaseTimer || !PET_FIXED_DESKTOP_SHELL || appState.mode !== "pet" ||
      !componentHoverLeaseAt.size) return;
  const oldest = Math.min(...componentHoverLeaseAt.values());
  const delay = oldest + PET_INTERACTION_LEASE_TIMEOUT_MS + 1 - Date.now();
  if (delay <= 0) return failClosedPetInteraction("interaction-lease-expired");
  petInteractionLeaseTimer = setTimeout(() => {
    petInteractionLeaseTimer = null;
    startPetInteractionLeaseWatchdog();
  }, delay);
  petInteractionLeaseTimer.unref?.();
}

function stopPetInteractionLeaseWatchdog() {
  if (petInteractionLeaseTimer) {
    clearTimeout(petInteractionLeaseTimer);
    petInteractionLeaseTimer = null;
  }
}

function clearPetInteractionState() {
  stopPetInteractionLeaseWatchdog();
  activeWindowDrag = null;
  hoveredComponents.clear();
  componentHoverLeaseAt.clear();
  petInteractionState.dragActive = false;
}

function setForceIgnoreMouse(enabled) {
  appState.forceIgnoreMouse = Boolean(enabled);
  clearPetInteractionState();
  saveCurrentState();
  applyIgnoreMouseState();
  broadcast("force-ignore-mouse-changed", appState.forceIgnoreMouse);
  return appState.forceIgnoreMouse;
}

function applyPetWindowLayerPolicy({ reason = "unspecified", moveTop = false } = {}) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    lastPetWindowPolicy = null;
    return null;
  }

  const policy = resolvePetWindowPolicy(appState);

  // Focusability can mutate native window styles on Windows. Apply it before
  // asserting the topmost band so the final operation owns the z-order.
  if (mainWindow.isFocusable() !== policy.focusable) {
    mainWindow.setFocusable(policy.focusable);
  }
  mainWindow.setAlwaysOnTop(policy.alwaysOnTop, policy.alwaysOnTopLevel);
  mainWindow.setVisibleOnAllWorkspaces(policy.visibleOnAllWorkspaces, {
    visibleOnFullScreen: policy.visibleOnFullScreen
  });
  mainWindow.setSkipTaskbar(policy.skipTaskbar);

  if (moveTop && policy.moveTopOnShow && mainWindow.isVisible()) {
    mainWindow.moveTop();
  }

  lastPetWindowPolicy = {
    mode: policy.mode,
    expectedAlwaysOnTop: policy.alwaysOnTop,
    actualAlwaysOnTop: mainWindow.isAlwaysOnTop(),
    expectedFocusable: policy.focusable,
    actualFocusable: mainWindow.isFocusable(),
    visible: mainWindow.isVisible(),
    reason
  };

  if (
    lastPetWindowPolicy.actualAlwaysOnTop !== lastPetWindowPolicy.expectedAlwaysOnTop ||
    lastPetWindowPolicy.actualFocusable !== lastPetWindowPolicy.expectedFocusable
  ) {
    petLog("pet-window-layer-policy-mismatch", lastPetWindowPolicy);
  }

  return lastPetWindowPolicy;
}

function schedulePetWindowLayerRefresh(reason, { moveTop = false } = {}) {
  const generation = ++petWindowLayerRefreshGeneration;
  const refresh = () => {
    if (generation !== petWindowLayerRefreshGeneration) {
      return;
    }
    applyPetWindowLayerPolicy({ reason, moveTop });
  };

  refresh();
  setTimeout(refresh, 0);
  setTimeout(refresh, 250);
  setTimeout(refresh, 1000);
}

function setPetGameMode(enabled) {
  appState.petGameMode = Boolean(enabled);
  clearPetInteractionState();
  saveCurrentState();
  petWindowLayerRefreshGeneration += 1;
  applyPetWindowLayerPolicy({ reason: "game-mode" });
  syncPetActivity();
  applyIgnoreMouseState();
  return appState.petGameMode;
}

function togglePetGameMode() {
  return setPetGameMode(!appState.petGameMode);
}

function hidePetWindow() {
  appState.hidden = true;
  mainWindow?.hide();
  saveCurrentState();
}

function showPetWindow({ focus = true } = {}) {
  if (appState.hidden) {
    appState.hidden = false;
    saveCurrentState();
  }
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }

  if (appState.mode === "pet") {
    const alreadyVisible = isPetNativeWindowVisible();
    mainWindow.showInactive();
    if (alreadyVisible) schedulePetWindowLayerRefresh("show-pet-window", { moveTop: true });
    return;
  }

  applyPetWindowLayerPolicy({ reason: "show-window" });
  mainWindow.show();
  if (focus) {
    mainWindow.focus();
  }
}

function setAppearance(payload) {
  if (!binding.id || localPresentation?.confUid !== binding.id || payload.agentId !== binding.id ||
      payload.expectedPresentation !== presentationInstance || payload.expectedInstanceId !== APP_INSTANCE_ID) {
    return { ok: false, error: "PET_IDENTITY_MISMATCH" };
  }
  if (!validAppearancePatch(payload)) return { ok: false, error: "invalid-appearance" };
  if (!mainWindow || mainWindow.isDestroyed()) return { ok: false, error: "pet-window-unavailable" };
  const geometry = ["scale", "x", "y"].some(key => Object.hasOwn(payload, key));
  if (geometry && isPetInteractionActive()) return { ok: false, error: "pet-interaction-active" };

  const previous = ensurePetTransformState();
  const { petOpacity, petAlwaysOnTop } = appState;
  function applyNative(opacity, top) {
    if (payload.opacity !== undefined) {
      appState.petOpacity = opacity;
      mainWindow.setOpacity(opacity / 100);
      syncPetActivity();
      applyIgnoreMouseState();
    }
    if (payload.alwaysOnTop !== undefined) {
      appState.petAlwaysOnTop = top;
      applyPetWindowLayerPolicy({ reason: "set-appearance" });
    }
  }
  try {
    applyNative(payload.opacity, payload.alwaysOnTop);
    // Absolute zoom keeps the anchor fixed. Publish one revision only after the
    // actor's combined window and geometry state has been saved.
    if (geometry) {
      commitPetTransformValues({
        anchor: { x: payload.x ?? previous.anchor.x, y: payload.y ?? previous.anchor.y },
        zoomScale: payload.scale === undefined ? previous.zoomScale : payload.scale / 100
      }, { broadcast: false });
    }
    if (petTransformState.revision === previous.revision) flushPetAnchorSave();
  } catch (error) {
    petTransformState = previous;
    ensurePetTransformState();
    applyNative(petOpacity, petAlwaysOnTop);
    petLog("pet-appearance-failed", error.name);
    return { ok: false, error: "pet-appearance-failed" };
  }
  if (geometry) {
    binding.firstPlacement = false;
    petPlacementRecoveryReason = "";
    broadcastPetTransformState();
  }
  return { ok: true, revision: petTransformState.revision };
}

function setPetWindowZoom(zoomScale) {
  return setPetModelZoom(zoomScale);
}

function setPetModelZoom(zoomScale, options = {}) {
  const current = ensurePetTransformState();
  const nextZoomScale = normalizePetZoomScale(zoomScale);
  const pivotScreenPoint =
    Number.isFinite(Number(options.pivotScreenPoint?.x)) &&
    Number.isFinite(Number(options.pivotScreenPoint?.y))
      ? {
          x: Number(options.pivotScreenPoint.x),
          y: Number(options.pivotScreenPoint.y)
        }
      : screen.getCursorScreenPoint();
  const scaleFactor = nextZoomScale / current.zoomScale;
  const result = applyPetTransformRequest(
    current,
    { kind: "zoom", scaleFactor, pivotScreenPoint },
    {
      minZoomScale: MIN_PET_ZOOM_SCALE,
      maxZoomScale: MAX_PET_ZOOM_SCALE
    }
  );
  if (result.changed) {
    acceptPetTransformState(result.state, {
      deferSave: options.deferSave === true,
      broadcast: options.broadcast !== false,
      sourceRequestId: options.sourceRequestId
    });
  } else if (options.broadcast === true) {
    broadcastPetTransformState(options.sourceRequestId);
  }
  return result.accepted;
}

function handlePetTransformRequest(payload) {
  const current = ensurePetTransformState();
  const kind = String(payload?.kind || "").trim().toLowerCase();
  const request = { kind };
  if (kind === "zoom") {
    markPetZoomInteractionActive();
    request.scaleFactor = Number(payload?.scaleFactor);
    request.pivotScreenPoint =
      Number.isFinite(Number(payload?.pivotScreenPoint?.x)) &&
      Number.isFinite(Number(payload?.pivotScreenPoint?.y))
        ? {
            x: Number(payload.pivotScreenPoint.x),
            y: Number(payload.pivotScreenPoint.y)
          }
        : screen.getCursorScreenPoint();
  } else if (kind === "anchor") {
    request.requestedAnchor = payload?.requestedAnchor;
  }

  const result = applyPetTransformRequest(current, request, {
    minZoomScale: MIN_PET_ZOOM_SCALE,
    maxZoomScale: MAX_PET_ZOOM_SCALE
  });
  if (!result.accepted) {
    return false;
  }
  petPlacementRecoveryReason = '';
  if (result.changed) {
    acceptPetTransformState(result.state, {
      deferSave: true,
      broadcast: true,
      sourceRequestId: payload?.requestId
    });
  } else {
    broadcastPetTransformState(payload?.requestId);
  }
  return true;
}

function adjustPetWindowScale(scaleRatio) {
  const ratio = Number.isFinite(scaleRatio) ? Number(scaleRatio) : 1;
  if (ratio <= 0) {
    return false;
  }

  return setPetModelZoom(normalizePetZoomScale(appState.petZoomScale) * ratio);
}


function updateFrontendState(patch = {}) {
  const beganSpeaking = patch.aiState === "speaking" && latestFrontendState.aiState !== "speaking";
  latestFrontendState = {
    ...latestFrontendState,
    ...(patch || {})
  };
  if (beganSpeaking && latestFrontendState.wsConnected && isPetNativeWindowVisible() &&
      !appState.hidden && !appState.petGameMode && appState.petOpacity > 0 && latestPetModelScreenBounds) {
    const x = ensurePetTransformState().anchor.x;
    fleet?.each(pet => pet.observeSpeaker(binding.id, x));
  }
}

function broadcast(channel, payload) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }
  mainWindow.webContents.send(channel, payload);
}

function broadcastPetCursorPoint(point) {
  const now = Date.now();
  const unchanged =
    lastPetCursorPoint &&
    lastPetCursorPoint.x === point.x &&
    lastPetCursorPoint.y === point.y;
  if (unchanged && now - lastPetCursorPoint.sentAt < PET_CURSOR_HEARTBEAT_MS) {
    return;
  }

  if (avatars?.status().kind === "vrm") {
    broadcast("pet-command", {type:"vrm-paused",enabled:!vrmAvailable() || menuOpen,suspended:false});
  }
  lastPetCursorPoint = { x: point.x, y: point.y, sentAt: now };
  broadcast("pet-command", {
    type: "pet-pointer-set",
    screenPoint: { x: point.x, y: point.y }
  });
}

function syncPetActivity(force = false) {
  const active = !appIsQuitting && !rendererUnavailable && appState.mode === "pet" &&
    !appState.hidden && !appState.petGameMode && appState.petOpacity > 0 && isPetNativeWindowVisible();
  if (!force && tracking === active) return;
  tracking = active;
  lastPetCursorPoint = null;
  syncCursorTimer();
  if (!active) {
    failClosedPetInteraction("pet-suspended");
    if (appIsQuitting || rendererUnavailable) return;
  }
  if (!active || avatars?.status().kind !== "vrm") {
    broadcast("pet-command", {type:"vrm-paused",enabled:!active,suspended:!active});
  }
  if (active) broadcastPetCursorPoint(screen.getCursorScreenPoint());
}

async function executeRenderer(code) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return null;
  }
  try {
    return await mainWindow.webContents.executeJavaScript(code, true);
  } catch (error) {
    petLog("execute-renderer-failed", error);
    return null;
  }
}

async function readRendererStatus(includeAppearance = false) {
  const state = await executeRenderer(`(() => {
    if (!window.__kuroPetRendererState) return null;
    let transform = null;
    try {
      const view = ${includeAppearance === true} && window.__kuroLive2DInspector?.getSnapshot();
      if (view) {
        const {ready, modelUrl, transformRevision, zoomScale, anchorScreenPoint} = view;
        transform = {ready, modelUrl, transformRevision, zoomScale, anchorScreenPoint};
      }
    } catch { /* Inspector availability must not affect playback status. */ }
    return {...window.__kuroPetRendererState, playback:window.__kuroPetPlayback?.(), transform};
  })()`);
  if (!state || typeof state !== "object") return { available: false };
  // Status is pet-local. Never expose conversation text or history identifiers.
  const keys = ["wsConnected", "aiState", "confName", "baseUrl", "wsUrl", "currentOutfitId",
    "currentOutfitParameterId", "currentOutfitParameterIndex", "currentOutfitValue",
    "currentExpressionId", "currentExpressionLabel", "micEnabled", "micPaused",
    "cameraEnabled", "screenEnabled", "live2dInspectorOverlayEnabled"];
  return { available: true, petGameMode: appState.petGameMode, playback: await playback.reconcile(state.playback, binding.id),
    transform: state.transform,
    ...Object.fromEntries(keys.filter(key => key in state).map(key => [key, state[key]])) };
}

async function readLive2DInspectorSnapshot() {
  return (
    (await executeRenderer(`(() => {
      if (window.__kuroLive2DInspector && typeof window.__kuroLive2DInspector.getSnapshot === "function") {
        return window.__kuroLive2DInspector.getSnapshot();
      }
      return null;
    })();`)) || null
  );
}

async function captureLive2DPreview(options = {}) {
  if (live2dPreviewCaptureInFlight) {
    return live2dPreviewCaptureInFlight;
  }
  live2dPreviewCaptureInFlight = captureLive2DPreviewImpl(options);
  try {
    return await live2dPreviewCaptureInFlight;
  } finally {
    live2dPreviewCaptureInFlight = null;
  }
}

async function captureLive2DPreviewImpl(options = {}) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return null;
  }
  try {
    const dataUrl = await executeRenderer(`((options) => {
      if (window.__kuroLive2DPreview && typeof window.__kuroLive2DPreview.capture === "function") {
        return Promise.race([
          window.__kuroLive2DPreview.capture(options),
          new Promise((resolve) => setTimeout(() => resolve(null), 4200))
        ]);
      }
      return null;
    })(${JSON.stringify(options || {})});`);
    const pngPrefix = "data:image/png;base64,";
    if (typeof dataUrl === "string" && dataUrl.startsWith(pngPrefix)) {
      return Buffer.from(dataUrl.slice(pngPrefix.length), "base64");
    }

    await executeRenderer(`new Promise((resolve) => {
      requestAnimationFrame(() => requestAnimationFrame(() => resolve(true)));
    });`);
    const image = await mainWindow.webContents.capturePage();
    if (!image || image.isEmpty()) {
      return null;
    }
    return image.toPNG();
  } catch (error) {
    petLog("live2d-preview-capture-failed", error);
    return null;
  }
}

async function applyRendererBackendConfig(baseUrl, wsUrl, reload = true) {
  wsUrl = backendUrl(wsUrl);
  const result = await executeRenderer(`window.__kuroPetApplyBackendConfig?.(${JSON.stringify(baseUrl)}, ${JSON.stringify(wsUrl)}, ${JSON.stringify(reload)})`);
  if (!result) return { ok: false, error: "renderer-unavailable" };
  updateFrontendState({ baseUrl, wsUrl });
  return { ok: true };
}


async function setFrontendInputEnabled(kind, enabled) {
  const normalizedKind = String(kind || "").trim();
  if (!["microphone", "camera", "screen"].includes(normalizedKind)) {
    return { ok: false, error: "unsupported-input-kind" };
  }
  const result = await executeRenderer(`((kind, enabled) => {
    if (typeof window.__kuroPetSetInputEnabled !== "function") {
      return { ok: false, error: "frontend-input-bridge-missing" };
    }
    return window.__kuroPetSetInputEnabled(kind, enabled);
  })(${JSON.stringify(normalizedKind)}, ${JSON.stringify(Boolean(enabled))});`);
  return result && typeof result === "object" ? result : { ok: false, error: "renderer-unavailable" };
}

async function controlFrontendMicrophone(action) {
  const normalizedAction = String(action || "").trim().toLowerCase();
  if (!["start", "pause", "resume", "submit", "cancel"].includes(normalizedAction)) {
    return { ok: false, error: "unsupported-microphone-action" };
  }
  const result = await executeRenderer(`((action) => {
    if (typeof window.__kuroPetControlMicrophone !== "function") {
      return { ok: false, error: "frontend-microphone-bridge-missing" };
    }
    return window.__kuroPetControlMicrophone(action);
  })(${JSON.stringify(normalizedAction)});`);
  return result && typeof result === "object" ? result : { ok: false, error: "renderer-unavailable" };
}


async function handleControlAction(action, payload = {}) {
  switch (action) {
    case "set-playback":
    case "preview-voice":
    case "preview-controls":
    case "stop-preview":
      if (payload.expectedInstanceId !== APP_INSTANCE_ID) return { ok: false, error: "PET_IDENTITY_MISMATCH" };
      if ((action === "preview-voice" || action === "preview-controls") && localPresentation?.confUid !== payload.confUid)
        return { ok: false, error: "preview-unavailable" };
      return playback.command(action, { ...payload, agentId: binding.id });
    case "mic-toggle":
      return { ...(await setFrontendInputEnabled("microphone", Boolean(payload.enabled))), action };
    case "mic-start":
      return { ...(await controlFrontendMicrophone("start")), action };
    case "mic-pause":
      return { ...(await controlFrontendMicrophone("pause")), action };
    case "mic-resume":
      return { ...(await controlFrontendMicrophone("resume")), action };
    case "mic-submit":
      return { ...(await controlFrontendMicrophone("submit")), action };
    case "mic-cancel":
      return { ...(await controlFrontendMicrophone("cancel")), action };
    case "stop-playback":
      broadcast("pet-command", { type: "stop-playback" });
      return { ok: true, route: "ipc", action };
    case "set-outfit": {
      if (avatars && avatars.status().kind !== "live2d") return { ok: false, error: "outfit-unsupported" };
      const outfitId = String(payload.outfitId || "normal");
      if (binding.controls) {
        if (!Object.hasOwn(binding.controls.outfits, outfitId)) return { ok: false, error: "outfit-unsupported" };
        payload = binding.controls.outfits[outfitId];
      }
      const rawParameterId = String(payload.parameterId || "Param10");
      const parameterId = rawParameterId === "\u5e3dT" ? "Param10" : rawParameterId;
      const parameterIndex = parameterId === "Param10"
        ? null
        : Number.isInteger(payload.parameterIndex) && payload.parameterIndex >= 0
          ? payload.parameterIndex
          : null;
      const value = Math.max(0, Math.min(1, Number(payload.value) || 0));
      appState.outfit = { outfitId, parameterId, parameterIndex, value };
      saveCurrentState();
      latestFrontendState.currentOutfitId = outfitId;
      latestFrontendState.currentOutfitParameterId = parameterId;
      latestFrontendState.currentOutfitParameterIndex = parameterIndex;
      latestFrontendState.currentOutfitValue = value;
      broadcast("pet-command", {
        type: "outfit-set",
        outfitId,
        parameterId,
        parameterIndex,
        value
      });
      return { ok: true, route: "ipc", action };
    }
    case "set-expression": {
      const expressionId = String(payload.expressionId || "neutral");
      if (binding.controls) {
        if (!Object.hasOwn(binding.controls.expressions, expressionId)) return { ok: false, error: "expression-unsupported" };
        const preset = binding.controls.expressions[expressionId];
        payload = { expressionLabel: preset.label, parameters: preset.parameters };
      }
      const expressionLabel = String(payload.expressionLabel || expressionId);
      const parameters = {};
      if (payload.parameters && typeof payload.parameters === "object") {
        for (const [key, value] of Object.entries(payload.parameters)) {
          const parameterId = String(key || "").trim();
          const numberValue = Number(value);
          if (!parameterId || !Number.isFinite(numberValue)) {
            continue;
          }
          parameters[parameterId] = Math.max(-1, Math.min(1, numberValue));
        }
      }
      appState.expression = { expressionId, expressionLabel, parameters };
      saveCurrentState();
      latestFrontendState.currentExpressionId = expressionId;
      latestFrontendState.currentExpressionLabel = expressionLabel;
      broadcast("pet-command", {
        type: "expression-set",
        expressionId,
        expressionLabel,
        parameters
      });
      return { ok: true, route: "ipc", action };
    }
    case "play-motion": {
      const group = String(payload.group || "Idle");
      const motionIndex = Number.isInteger(payload.motionIndex) && payload.motionIndex >= 0
        ? payload.motionIndex
        : null;
      const priority = Number.isInteger(payload.priority)
        ? payload.priority
        : undefined;
      broadcast("pet-command", {
        type: "motion-play",
        group,
        motionIndex,
        priority
      });
      return { ok: true, route: "ipc", action };
    }
    case "set-live2d-inspector":
    case "set-live2d-debug-overlay": {
      const enabled = Boolean(payload.enabled);
      updateFrontendState({ live2dInspectorOverlayEnabled: enabled });
      broadcast("pet-command", {
        type: "live2d-inspector-set",
        enabled
      });
      return {
        ok: true,
        route: "ipc",
        action,
        live2dInspectorOverlayEnabled: enabled
      };
    }
    case "toggle-live2d-inspector":
    case "toggle-live2d-debug-overlay": {
      const enabled = !Boolean(latestFrontendState.live2dInspectorOverlayEnabled);
      updateFrontendState({ live2dInspectorOverlayEnabled: enabled });
      broadcast("pet-command", {
        type: "live2d-inspector-set",
        enabled
      });
      return {
        ok: true,
        route: "ipc",
        action,
        live2dInspectorOverlayEnabled: enabled
      };
    }
    case "toggle-camera":
      return { ...(await setFrontendInputEnabled("camera", Boolean(payload.enabled))), action };
    case "toggle-screen":
      return { ...(await setFrontendInputEnabled("screen", Boolean(payload.enabled))), action };
    case "reload-frontend":
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.reloadIgnoringCache();
      }
      return { ok: true, action };
    case "set-presentation": {
      const next = normalizePresentation(path.join(repoRoot, "Open-LLM-VTuber"), payload.presentation);
      if (!next) return { ok: false, error: "invalid-presentation" };
      if (binding.id && (next.confUid !== binding.id || next.modelUrl !== binding.presentation.modelUrl))
        return { ok: false, error: "presentation-binding-mismatch" };
      if (JSON.stringify(next) !== JSON.stringify(localPresentation)) {
        localPresentation = next;
        modelRequestedAt = Date.now();
        broadcast("pet-command", { type: "local-model-set", presentation: next });
      }
      return { ok: true, action };
    }
    case "capture-input":
      return await executeRenderer("window.__kuroPetCaptureInput?.()") || { ok: false, error: "renderer-unavailable" };
    case "hide-pet":
      hidePetWindow();
      return { ok: true, action };
    case "show-pet":
      if (mainWindow && !mainWindow.isDestroyed()) {
        showPetWindow();
      }
      return { ok: true, action };
    case "move-next-display":
      moveWindowToNextDisplay();
      return { ok: true, action };
    case "set-appearance":
      return setAppearance(payload);
    case "arrange-pet":
    case "restore-placement":
      return arrangePet(action === "restore-placement");
    case "reset-pet-position":
      return { ok: true, action, petAnchor: resetPetBoundsToDefault() };
    case "set-game-mode":
      return {
        ok: true,
        action,
        petGameMode: setPetGameMode(Boolean(payload.enabled))
      };
    case "set-force-ignore-mouse":
      return {
        ok: true,
        action,
        forceIgnoreMouse: setForceIgnoreMouse(Boolean(payload.enabled))
      };
    case "toggle-game-mode":
      return {
        ok: true,
        action,
        petGameMode: togglePetGameMode()
      };
    default:
      return { ok: false, error: `Unknown action: ${action}` };
  }
}

function applyPetWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  appState.mode = "pet";
  clearPetInteractionState();
  ensurePetAnchor();
  mainWindow.setResizable(false);
  mainWindow.setMinimumSize(1, 1);
  applyMainWindowBounds(resolveTargetBoundsForMode(), "pet-layout");
  if (mainWindow.getOpacity() !== appState.petOpacity / 100) mainWindow.setOpacity(appState.petOpacity / 100);
  applyPetWindowLayerPolicy({ reason: "apply-pet-window" });
  broadcastPetHostState("pet-host-set");
  broadcastPetTransformState();
  saveCurrentState();
  applyIgnoreMouseState();
}

function refreshLayoutForDisplayTopology(reason = "display-metrics-changed") {
  if (appState.petExplore) exploration.interrupt(true);
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }

  if (PET_FIXED_DESKTOP_SHELL && appState.mode === "pet") {
    reconcilePetNativeShell("display-topology");
    return;
  }
  const targetBounds = resolveTargetBoundsForMode(appState.mode);
  applyMainWindowBounds(
    targetBounds,
    appState.mode === "pet" ? "display-topology" : "window-topology"
  );

  if (appState.mode === "pet") {
    petPlacementRecoveryReason = reason;
    broadcastPetHostState("pet-host-set");
    saveCurrentState();
  } else {
    setBoundsForCurrentMode(targetBounds);
  }


  petLog("display-topology-refresh", {
    reason,
    mode: appState.mode,
    targetBounds,
    petAnchor: appState.petAnchor
  });
}

function moveWindowToNextDisplay() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }

  const displays = getAllDisplays();
  if (displays.length < 2) {
    return;
  }

  if (appState.mode === "pet") {
    const currentAnchor = ensurePetAnchor();
    const currentDisplay = screen.getDisplayNearestPoint(currentAnchor);
    const currentIndex = displays.findIndex((item) => item.id === currentDisplay.id);
    const nextDisplay = displays[(currentIndex + 1) % displays.length];
    const currentArea = currentDisplay.workArea;
    const nextArea = nextDisplay.workArea;
    const ratioX = currentArea.width > 0
      ? (currentAnchor.x - currentArea.x) / currentArea.width
      : 0.5;
    const ratioY = currentArea.height > 0
      ? (currentAnchor.y - currentArea.y) / currentArea.height
      : 0.5;

    setPetAnchor(
      nextArea.x + nextArea.width * Math.min(Math.max(ratioX, 0), 1),
      nextArea.y + nextArea.height * Math.min(Math.max(ratioY, 0), 1)
    );
    return;
  }

  const currentDisplay = findDisplayForBounds(mainWindow.getBounds());
  const currentIndex = displays.findIndex((item) => item.id === currentDisplay.id);
  const nextDisplay = displays[(currentIndex + 1) % displays.length];
  const currentBounds = mainWindow.getBounds();

  const offsetX = currentBounds.x - currentDisplay.workArea.x;
  const offsetY = currentBounds.y - currentDisplay.workArea.y;
  const nextBounds = clampBoundsToDisplay(
    {
      x: nextDisplay.workArea.x + offsetX,
      y: nextDisplay.workArea.y + offsetY,
      width: currentBounds.width,
      height: currentBounds.height
    },
    nextDisplay
  );

  applyMainWindowBounds(nextBounds, "window-next-display");
  setBoundsForCurrentMode(nextBounds);
}

function showMainWindow() {
  if (!mainWindow) {
    return;
  }
  showPetWindow();
}

function toggleForceIgnoreMouse() {
  return setForceIgnoreMouse(!appState.forceIgnoreMouse);
}


function reloadMainWindow() {
  modelRequestedAt = Date.now();
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.reloadIgnoringCache();
}

function getMenuState() {
  return { forceIgnoreMouse: appState.forceIgnoreMouse, petGameMode: appState.petGameMode,
    native: localPresentation && avatars?.status().kind === 'live2d'
      ? nativeCatalog(path.join(repoRoot, 'Open-LLM-VTuber'), localPresentation.modelUrl) : [],
    vrm: avatars?.status().kind === "vrm", canPerform: canPerform(), petEffects: appState.petEffects, petIdle: appState.petIdle,
    petExplore: appState.petExplore };
}

function canPerform() {
  return /\/(kuro|yumi)\//i.test(localPresentation?.modelUrl || "") &&
    (!avatars || avatars.status().kind === "live2d");
}

function togglePerformance(key, type) {
  appState[key] = !appState[key];
  saveCurrentState();
  broadcast("pet-command", { type, enabled: appState[key] });
}

let vrmCommand = 0;
async function vrmAction(group) {
  if (!vrmAvailable()) return;
  const command = ++vrmCommand;
  if (group === "travel") { exploration.once(); return; }
  if (group === "floor" || group === "windowSeat") {
    const seat = group === "windowSeat";
    const revision = ensurePetTransformState().revision;
    const windows = seat ? await windowEdges(screen, repoRoot) : [];
    const state = sampleSpace(true, true);
    if (!state || command !== vrmCommand || revision !== state.revision) return;
    const target = surface(state, windows, seat);
    if (!target) { petLog("vrm-no-clear-surface", {seat}); return; }
    commitPetTransformValues({anchor:{x:target.x,y:target.y}},{deferSave:true});
    group = seat ? "sit" : "idle";
  }
  if (group === "idle") exploration.interrupt(true);
  broadcast("pet-command",{type:"motion-play",group});
}

function getMenuActions() {
  return {
    vrmAction: group => void vrmAction(group).catch(()=>petLog("vrm-action-failed",{})),
    toggleIdle: () => togglePerformance("petIdle", "pet-idle"),
    toggleEffects: () => togglePerformance("petEffects", "pet-effects"),
    native: id => broadcast("pet-command", { type: "pet-native", id }),
    preview: beat => broadcast("pet-command", { type: "pet-preview", beat }),
    toggleExplore: () => {
      appState.petExplore = !appState.petExplore;
      saveCurrentState();
      exploration.configure(appState.petExplore);
    },
    avatars: avatars?.menu(),
    showPet: showMainWindow,
    toggleIgnoreMouse: toggleForceIgnoreMouse,
    toggleGameMode: togglePetGameMode,
    interruptOutput: () => {
      handleControlAction("stop-playback").catch((error) => petLog("menu-interrupt-failed", error));
    },
    moveNextDisplay: moveWindowToNextDisplay,
    resetPosition: resetPetBoundsToDefault,
    arrange: () => arrangePet(),
    undoPlacement: appState.previousPlacement ? () => arrangePet(true) : null,
    reloadFrontend: reloadMainWindow,
    hidePet: hidePetWindow
  };
}


function showPetContextMenu() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }

  menuOpen = true;
  createPetContextMenu(getMenuState(), getMenuActions()).popup({
    window: mainWindow, callback: () => { menuOpen = false; }
  });
}

function getShellStatus(inspector = Date.now() - latestPetCapabilityObservedAt <= 6000
  ? latestPetCapabilityInspector : null) {
  // Only fleet summaries use the last bounded probe. A targeted read needs a fresh observation.
  return {
      agentId: binding.id || localPresentation?.confUid || "",
      presentationInstance,
      avatar: avatars?.status(),
      appearance: readAppearance(mainWindow,
        { agentId: binding.id, presentationInstance, instanceId: APP_INSTANCE_ID },
        appState.petAlwaysOnTop, petTransformState?.revision,
        inspector?.modelUrl === localPresentation?.modelUrl ? inspector : null),
      canRestorePlacement: Boolean(appState.previousPlacement),
      petPlacementBounds: latestPlacementBounds,
      placing: Boolean(binding.firstPlacement),
      capabilities: { pet: observePetCapability() },
      service: CONTROL_SERVICE,
      protocolVersion: CONTROL_PROTOCOL_VERSION,
      pid: process.pid,
      instanceId: APP_INSTANCE_ID,
      sourceRoot: repoRoot,
      bootInputs,
      startedAt: APP_STARTED_AT,
      mode: appState.mode,
      forceIgnoreMouse: appState.forceIgnoreMouse,
      petGameMode: appState.petGameMode,
      petMousePolicy: lastPetMousePolicy,
      petWindowPolicy:
        mainWindow && !mainWindow.isDestroyed()
          ? {
              ...lastPetWindowPolicy,
              actualAlwaysOnTop: mainWindow.isAlwaysOnTop(),
              actualFocusable: mainWindow.isFocusable(),
              visible: mainWindow.isVisible()
            }
          : null,
      petSpanAllDisplays: appState.petSpanAllDisplays,
      petHostMode: PET_HOST_MODE,
      petHostSizing: getPetHostSizingMode(),
      petFixedDesktopShell: PET_FIXED_DESKTOP_SHELL,
      petFixedShellBounds: PET_FIXED_DESKTOP_SHELL ? getFixedPetShellBounds() : null,
      petFixedShellReconciliation: { ...fixedPetShellReconciliation },
      petFixedShellBoundsWriteCount: fixedPetShellBoundsWriteCount,
      petFixedShellBoundsRejectedCount: fixedPetShellBoundsRejectedCount,
      petLastFixedShellBoundsWriteReason: lastFixedPetShellBoundsWriteReason,
      petLastFixedShellBoundsRejectedReason: lastFixedPetShellBoundsRejectedReason,
      petInteractionFreezeHost: PET_INTERACTION_FREEZE_HOST,
      petInteractionFreezeMode: "hold-pending",
      petInteractionActive: isPetInteractionActive(),
      petDragActive: petInteractionState.dragActive,
      petZoomActive: petInteractionState.zoomActive,
      petLastZoomRequestAt: petInteractionState.lastZoomRequestAt,
      petPendingInteractionHostBounds: pendingInteractionHostBounds
        ? { ...pendingInteractionHostBounds }
        : null,
      petHostRelocationSuppressedCount,
      petHostRelocationAppliedCount,
      petLastHostRelocationSuppressedReason: lastPetHostRelocationSuppressedReason,
      petLastHostRelocationAppliedReason: lastPetHostRelocationAppliedReason,
      petTransformRevision: petTransformState?.revision ?? null,
      petEnvelopeTransformRevision: latestPetEnvelopeRevision || null,
      petZoomScale: petTransformState?.zoomScale ?? null,
      petHostBounds: getPetHostBounds(),
      petModelScreenBounds: latestPetModelScreenBounds
        ? { ...latestPetModelScreenBounds }
        : null,
      petModelEnvelopeContained: !PET_FIXED_DESKTOP_SHELL && latestPetModelScreenBounds
        ? hostContainsBounds(
            getPetHostBounds(),
            {
              x: latestPetModelScreenBounds.left,
              y: latestPetModelScreenBounds.top,
              width: latestPetModelScreenBounds.width,
              height: latestPetModelScreenBounds.height
            }
          )
        : null,
      petModelEnvelopeContainedByNativeShell:
        PET_FIXED_DESKTOP_SHELL && latestPetModelScreenBounds
          ? hostContainsBounds(
              readNativeContentBounds(mainWindow),
              {
                x: latestPetModelScreenBounds.left,
                y: latestPetModelScreenBounds.top,
                width: latestPetModelScreenBounds.width,
                height: latestPetModelScreenBounds.height
              }
            )
          : null,
      petAnchor: petTransformState ? { ...petTransformState.anchor } : null,
      bounds: mainWindow && !mainWindow.isDestroyed() ? mainWindow.getBounds() : null,
      nativeWindowBounds:
        mainWindow && !mainWindow.isDestroyed() ? mainWindow.getBounds() : null,
      nativeContentBounds: readNativeContentBounds(mainWindow),
  };
}

function createWindow() {
  const bounds = resolveTargetBoundsForMode(appState.mode);
  const entryPath = rendererEntry;
  const rendererBuildAvailable = fs.existsSync(entryPath);

  mainWindow = new BrowserWindow({
    // Keep WS_EX_TOOLWINDOW even when mouse interaction clears WS_EX_TRANSPARENT.
    // Otherwise Chromium can count the whole desktop shell as an opaque occluder.
    ...(process.platform === "win32" && appState.mode === "pet" ? { type: "toolbar" } : {}),
    x: bounds.x,
    y: bounds.y,
    width: bounds.width,
    height: bounds.height,
    minWidth: MIN_PET_WINDOW_WIDTH,
    minHeight: MIN_PET_WINDOW_HEIGHT,
    transparent: true,
    backgroundColor: "#00000000",
    frame: false,
    show: false,
    resizable: false,
    skipTaskbar: true,
    focusable: false,
    alwaysOnTop: resolvePetWindowPolicy(appState).alwaysOnTop,
    opacity: (appState.petOpacity ?? 100) / 100,
    fullscreenable: false,
    title: APP_NAME,
    icon: iconPath,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false
    }
  });

  petLog("Creating window", {
    entryPath,
    rendererBuildAvailable,
    mode: appState.mode,
    bounds,
    petSpanAllDisplays: appState.petSpanAllDisplays,
    petHostMode: PET_HOST_MODE,
    petAnchor: ensurePetAnchor(),
    backendBaseUrl: process.env.KURO_BACKEND_BASE_URL || null,
    backendWsUrl: process.env.KURO_BACKEND_WS_URL || null
  });

  registerIpc(mainWindow.webContents.ipc, avatars);
  mainWindow.setMenuBarVisibility(false);
  applyPetWindow();
  reconcilePetNativeShell("startup");
  mainWindow.on("show", () => {
    syncPetActivity();
    schedulePetWindowLayerRefresh("pet-window-show-event", { moveTop: appState.mode === "pet" });
  });
  mainWindow.on("hide", () => syncPetActivity());
  mainWindow.on("minimize", () => syncPetActivity());
  mainWindow.on("restore", () => {
    syncPetActivity();
    schedulePetWindowLayerRefresh("pet-window-restore-event", { moveTop: appState.mode === "pet" });
  });
  mainWindow.on("always-on-top-changed", (_event, isAlwaysOnTop) => {
    if (!resolvePetWindowPolicy(appState).alwaysOnTop || isAlwaysOnTop || petWindowLayerRepairScheduled) {
      return;
    }
    petWindowLayerRepairScheduled = true;
    setTimeout(() => {
      petWindowLayerRepairScheduled = false;
      if (isPetNativeWindowVisible() && resolvePetWindowPolicy(appState).alwaysOnTop) {
        schedulePetWindowLayerRefresh("always-on-top-lost", { moveTop: true });
      }
    }, 0);
  });

  mainWindow.on("move", () => {
    if (PET_FIXED_DESKTOP_SHELL && mainWindow && !mainWindow.isDestroyed()) {
      broadcastPetHostState();
    }
    if (
      mainWindow &&
      !mainWindow.isDestroyed() &&
      !(PET_FIXED_DESKTOP_SHELL && appState.mode === "pet")
    ) {
      setBoundsForCurrentMode(mainWindow.getBounds());
    }
  });

  mainWindow.on("resize", () => {
    if (PET_FIXED_DESKTOP_SHELL && mainWindow && !mainWindow.isDestroyed()) {
      broadcastPetHostState();
    }
    if (
      mainWindow &&
      !mainWindow.isDestroyed() &&
      !(PET_FIXED_DESKTOP_SHELL && appState.mode === "pet")
    ) {
      setBoundsForCurrentMode(mainWindow.getBounds());
    }
  });

  mainWindow.on("close", (event) => {
    if (appIsQuitting || !mainWindow || mainWindow.isDestroyed()) {
      return;
    }
    event.preventDefault();
    hidePetWindow();
    petLog("pet-window-hidden", { reason: "close-request" });
  });

  mainWindow.on("closed", () => {
    clearPetInteractionState();
    lastPetMousePolicy = null;
    lastPetWindowPolicy = null;
    petWindowLayerRefreshGeneration += 1;
    petWindowLayerRepairScheduled = false;
    mainWindow = null;
    syncPetActivity();
  });

  mainWindow.on("maximize", () => broadcast("window-maximized-change", true));
  mainWindow.on("unmaximize", () => broadcast("window-maximized-change", false));
  mainWindow.on("enter-full-screen", () => broadcast("window-fullscreen-change", true));
  mainWindow.on("leave-full-screen", () => broadcast("window-fullscreen-change", false));

  mainWindow.webContents.on("did-finish-load", () => {
    petLog("did-finish-load");
    rendererUnavailable = false;
    syncPetActivity(true);
    mainWindow.webContents
      .executeJavaScript(
        `JSON.stringify({
          href: location.href,
          readyState: document.readyState,
          hasApi: !!window.api,
          hasElectron: !!window.electron,
          wsUrl: window.localStorage.getItem("wsUrl"),
          baseUrl: window.localStorage.getItem("baseUrl")
        })`,
        true
      )
      .then((result) => petLog("renderer-diagnostics", result))
      .catch((error) => petLog("renderer-diagnostics-failed", error));

    appState.mode = "pet";
    applyPetWindow();
    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        if (!appState.hidden) showPetWindow({ focus: false });
      }
    }, 180);
  });

  mainWindow.webContents.on("did-fail-load", (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
    petLog("did-fail-load", { errorCode, errorDescription, validatedURL });
    if (isMainFrame === false) return;
    rendererUnavailable = true;
    syncPetActivity();
    if (!rendererBuildAvailable) {
      mainWindow.loadURL(
        `data:text/html;charset=utf-8,${encodeURIComponent(
          "<!doctype html><title>Kuro Pet</title><body style=\"margin:0;background:transparent;color:white;font:14px sans-serif\">Renderer build missing. Run npm run build:renderer.</body>"
        )}`
      ).catch((error) => petLog("Failed to load renderer missing page", error));
      setTimeout(() => {
        if (mainWindow && !mainWindow.isDestroyed()) {
          if (!appState.hidden) showPetWindow({ focus: false });
        }
      }, 180);
    }
  });

  mainWindow.webContents.on("console-message", (_event, level, message, line, sourceId) => {
    if (level >= 2) petLog("renderer-console", { level, line, actor: binding.id });
  });

  mainWindow.webContents.on(
    "did-fail-provisional-load",
    (_event, errorCode, errorDescription, validatedURL) => {
      petLog("did-fail-provisional-load", { errorCode, errorDescription, validatedURL });
    }
  );

  mainWindow.webContents.on("render-process-gone", (_event, details) => {
    petLog("render-process-gone", details);
    rendererUnavailable = true;
    syncPetActivity();
  });

  mainWindow.webContents.on("unresponsive", () => {
    petLog("renderer-unresponsive");
    rendererUnavailable = true;
    syncPetActivity();
  });
  mainWindow.webContents.on("responsive", () => {
    rendererUnavailable = false;
    syncPetActivity(true);
  });

  mainWindow.webContents.on("before-input-event", (_event, input) => {
    if (input.type !== "keyDown") {
      return;
    }

    if (input.key === "F10") {
      toggleForceIgnoreMouse();
    }

    if (input.key === "F11") {
      moveWindowToNextDisplay();
    }
  });

  mainWindow.loadFile(entryPath).catch((error) => {
    petLog("Failed to load renderer entry", error);
  });
}

function registerIpc(ipcMain, avatars = null) {
  // registerIpc receives this actor's webContents.ipc, never the global IPC bus.
  if (avatars) {
    ipcMain.handle("avatar-bytes", (event, ticket) =>
      event.senderFrame === mainWindow.webContents.mainFrame ? avatars.bytes(ticket) : null);
    ipcMain.on("avatar-lost", event => {
      if (event.senderFrame === mainWindow.webContents.mainFrame) avatars.lost();
    });
    ipcMain.on("avatar-result", (event, ticket, ok, reason) => {
      if (event.senderFrame === mainWindow.webContents.mainFrame) void avatars.finish(ticket, ok, reason);
    });
  }
  ipcMain.on("get-bootstrap-config", (event) => {
    const transform = ensurePetTransformState();
    event.returnValue = {
      baseUrl: process.env.KURO_BACKEND_BASE_URL || "http://127.0.0.1:23456",
      presentation: localPresentation,
      avatar: avatars && event.senderFrame === mainWindow.webContents.mainFrame ? avatars.bootstrap() : null,
      playback: playback.bootstrap(),
      wsUrl: backendUrl(process.env.KURO_BACKEND_WS_URL),
      zoomScale: transform.zoomScale,
      petTransformRevision: transform.revision,
      petHostMode: PET_HOST_MODE,
      petFixedDesktopShell: PET_FIXED_DESKTOP_SHELL,
      petShellBounds: PET_FIXED_DESKTOP_SHELL ? getPetHostBounds() : null,
      petHostBounds: getPetHostBounds(),
      petAnchor: transform.anchor,
      cursorScreenPoint: screen.getCursorScreenPoint(),
      petEffects: appState.petEffects,
      petIdle: appState.petIdle,
      outfit: appState.outfit,
      expression: appState.expression
    };
  });

  ipcMain.on("pet-frontend-state", (_event, payload) => {
    if (!payload || typeof payload !== "object") {
      return;
    }
    updateFrontendState(payload);
  });

  ipcMain.on("pet-model-envelope", (_event, payload) => {
    handlePetModelEnvelope(payload);
  });

  ipcMain.on("pet-transform-request", (_event, payload) => {
    handlePetTransformRequest(payload);
  });


  ipcMain.on("toggle-force-ignore-mouse", () => {
    toggleForceIgnoreMouse();
  });

  ipcMain.on("set-ignore-mouse-event", (_event, ignore) => {
    updateComponentHoverLease("live2d-hit-test", !ignore);
    applyIgnoreMouseState();
  });

  ipcMain.on("window-close", () => {
    mainWindow?.close();
  });


  ipcMain.on("show-context-menu", () => {
    showPetContextMenu();
  });

  ipcMain.on("update-component-hover", (_event, componentName, hovered) => {
    if (typeof componentName !== "string" || !componentName) {
      return;
    }
    updateComponentHoverLease(componentName, Boolean(hovered));
    applyIgnoreMouseState();
  });

  ipcMain.on("start-window-drag", (_event, payload) => {
    if (!mainWindow || mainWindow.isDestroyed()) {
      return;
    }

    if (appState.mode === "pet") {
      if (hoveredComponents.get("live2d-model")) {
        setPetDragInteractionActive(true);
      }
      return;
    }

    if (!hoveredComponents.get("live2d-model")) {
      return;
    }

    const screenX = Number(payload?.screenX);
    const screenY = Number(payload?.screenY);
    if (!Number.isFinite(screenX) || !Number.isFinite(screenY)) {
      return;
    }

    activeWindowDrag = {
      startCursor: { x: screenX, y: screenY },
      startBounds: mainWindow.getBounds()
    };

    updateComponentHoverLease("pet-window-drag", true);
    applyIgnoreMouseState();
  });

  ipcMain.on("update-window-drag", (_event, payload) => {
    if (!mainWindow || mainWindow.isDestroyed() || !activeWindowDrag) {
      return;
    }

    if (appState.mode === "pet") {
      return;
    }

    const screenX = Number(payload?.screenX);
    const screenY = Number(payload?.screenY);
    if (!Number.isFinite(screenX) || !Number.isFinite(screenY)) {
      return;
    }

    const deltaX = screenX - activeWindowDrag.startCursor.x;
    const deltaY = screenY - activeWindowDrag.startCursor.y;
    const startBounds = activeWindowDrag.startBounds;

    const nextBounds = clampBoundsToVirtualDesktopWithOverflow({
      x: startBounds.x + deltaX,
      y: startBounds.y + deltaY,
      width: startBounds.width,
      height: startBounds.height
    });

    applyMainWindowBounds(nextBounds, "window-drag");
    setBoundsForCurrentMode(nextBounds);
  });

  ipcMain.on("adjust-pet-window-scale", (_event, payload) => {
    adjustPetWindowScale(Number(payload?.scaleRatio));
  });

  ipcMain.on("set-pet-window-zoom", (_event, payload) => {
    setPetWindowZoom(Number(payload?.zoomScale));
  });

  ipcMain.on("set-pet-model-zoom", (_event, payload) => {
    setPetModelZoom(Number(payload?.zoomScale), {
      pivotScreenPoint: payload?.pivotScreenPoint,
      deferSave: true
    });
  });

  ipcMain.on("set-pet-anchor", (_event, payload) => {
    handlePetTransformRequest({
      kind: "anchor",
      requestedAnchor: { x: Number(payload?.x), y: Number(payload?.y) },
      requestId: payload?.requestId
    });
  });

  ipcMain.on("end-window-drag", () => {
    activeWindowDrag = null;
    setPetDragInteractionActive(false);
    flushPetAnchorSave();
    updateComponentHoverLease("pet-window-drag", false);
    applyIgnoreMouseState();
  });

  ipcMain.handle("get-screen-capture", async (event) => {
    const win = BrowserWindow.fromWebContents(event.sender) || mainWindow;
    const bounds = win ? win.getBounds() : getWindowBoundsForMode(appState.mode);
    const currentDisplay =
      appState.mode === "pet"
        ? screen.getDisplayNearestPoint(ensurePetAnchor())
        : findDisplayForBounds(bounds);
    const sources = await desktopCapturer.getSources({
      types: ["screen"],
      thumbnailSize: { width: 0, height: 0 }
    });

    const exactMatch = sources.find((source) => {
      if (source.display_id && Number(source.display_id) === currentDisplay.id) {
        return true;
      }
      return false;
    });

    return (exactMatch || sources[0] || {}).id || "";
  });
}

    latestFrontendState.currentOutfitId = appState.outfit.outfitId;
    latestFrontendState.currentOutfitParameterId = appState.outfit.parameterId;
    latestFrontendState.currentOutfitParameterIndex = appState.outfit.parameterIndex;
    latestFrontendState.currentOutfitValue = appState.outfit.value;
    latestFrontendState.currentExpressionId = appState.expression.expressionId;
    latestFrontendState.currentExpressionLabel = appState.expression.expressionLabel;
    appState.mode = "pet";
    appState.petSpanAllDisplays = false;
    appState.petZoomScale = normalizePetZoomScale(appState.petZoomScale);
    ensurePetAnchor();
    petTransformState = createPetTransformState(
      {
        revision: 1,
        anchor: appState.petAnchor,
        zoomScale: appState.petZoomScale
      },
      {
        minZoomScale: MIN_PET_ZOOM_SCALE,
        maxZoomScale: MAX_PET_ZOOM_SCALE
      }
    );
    saveCurrentState();
    createWindow();
    void refreshRuntimeCapabilities();
    const capabilityTimer = setInterval(() => { void refreshRuntimeCapabilities(); }, 5000);
    capabilityTimer.unref();
    if (appState.petExplore) exploration.configure(true, false);

    return {
      tracking: () => tracking,
      broadcastPetCursorPoint,
      observeSpeaker,
      visibleBounds: () => isPetNativeWindowVisible() && !appState.hidden
        ? { id: binding.id, bounds: latestPetModelScreenBounds } : null,
      readRendererStatus, readLive2DInspectorSnapshot, captureLive2DPreview, getShellStatus,
      handleControlAction, applyRendererBackendConfig, refreshLayoutForDisplayTopology,
      show: showPetWindow,
      play: command => executeRenderer('window.__kuroPetPlayback?.(' + JSON.stringify(command) + ')'),
      setSavedVolume: next => { appState.playback = next; },
      shutdown() {
        appIsQuitting = true;
        exploration.configure(false);
        flushPetAnchorSave();
        clearPetHostShrinkTimer();
        clearPetInteractionTimer();
        clearInterval(capabilityTimer);
        syncPetActivity();
        stopPetInteractionLeaseWatchdog();
      }
    };
}

function createWindows() {
  const bindings = readBindings(process.env, path.join(repoRoot, "Open-LLM-VTuber"), petLog);
  const previewPath = voice => path.join(repoRoot, "local_state", "voice-preview", voice + ".wav");
  fleet = startFleet({
    bindings, makePet, directory: app.getPath("userData"), area: screen.getPrimaryDisplay().workArea,
    hasSample: voice => fs.existsSync(previewPath(voice)),
    sample: voice => fs.readFileSync(previewPath(voice)).toString("base64"),
    log: petLog
  });
  syncCursorTimer();
  controlServer = createControlServer({
    host: CONTROL_HOST, port: CONTROL_PORT, resolveAgent: fleet.resolve, agentSummary: fleet.summary, log: petLog
  });
}

const singleInstanceLock = app.requestSingleInstanceLock();
if (!singleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => fleet?.each(pet => pet.show()));
  app.whenReady().then(() => {
    session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback) => {
      callback(permission === "media" || permission === "display-capture");
    });
    registerModelProtocol(protocol, net, path.join(repoRoot, 'Open-LLM-VTuber'));
    createWindows();
    for (const event of ["display-added", "display-removed", "display-metrics-changed"]) {
      screen.on(event, () => fleet.each(pet => pet.refreshLayoutForDisplayTopology(event)));
    }
  });
  app.on("activate", () => fleet?.each(pet => pet.show()));
  app.on("window-all-closed", () => petLog("all-windows-closed", { petOnly: true }));
  app.on("before-quit", () => {
    controlServer?.close();
    fleet?.each(pet => pet.shutdown());
  });
}
