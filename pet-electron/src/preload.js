const { contextBridge, ipcRenderer } = require("electron");

const DEFAULT_BACKEND_BASE_URL =
  process.env.KURO_BACKEND_BASE_URL || "http://127.0.0.1:23456";
const DEFAULT_BACKEND_WS_URL =
  process.env.KURO_BACKEND_WS_URL || "ws://127.0.0.1:23456/client-ws";

function normalizeConfigValue(value, fallback) {
  const normalized = String(value || "").trim();
  return normalized || fallback;
}

function onPetCommand(listener) {
  if (typeof listener !== "function") {
    return () => undefined;
  }

  const wrapped = (_event, payload) => listener(payload || {});
  ipcRenderer.on("pet-command", wrapped);
  return () => ipcRenderer.removeListener("pet-command", wrapped);
}

let firstConfig;
const bridge = {
  getInitialConfig() {
    if (firstConfig) return firstConfig;
    let bootstrapConfig = null;
    try {
      bootstrapConfig = ipcRenderer.sendSync("get-bootstrap-config");
    } catch (error) {
      console.warn("[pet-electron] Failed to read bootstrap config:", error);
    }

    firstConfig = {
      baseUrl: normalizeConfigValue(DEFAULT_BACKEND_BASE_URL, "http://127.0.0.1:23456"),
      wsUrl: normalizeConfigValue(DEFAULT_BACKEND_WS_URL, "ws://127.0.0.1:23456/client-ws"),
      ...(bootstrapConfig && typeof bootstrapConfig === "object" ? bootstrapConfig : {})
    };
    return firstConfig;
  },
  getAvatarBytes(ticket) {
    return ipcRenderer.invoke("avatar-bytes", ticket);
  },
  reportAvatarLost() {
    ipcRenderer.send("avatar-lost");
  },
  reportAvatarResult(ticket, ok, reason) {
    ipcRenderer.send("avatar-result", ticket, ok === true, reason);
  },
  reportFrontendState(payload) {
    ipcRenderer.send("pet-frontend-state", payload);
  },
  reportPetModelEnvelope(payload) {
    ipcRenderer.send("pet-model-envelope", payload);
  },
  requestPetTransform(payload) {
    ipcRenderer.send("pet-transform-request", payload);
  },
  updateComponentHover(componentName, hovered) {
    ipcRenderer.send("update-component-hover", componentName, Boolean(hovered));
  },
  setIgnoreMouseEvent(ignore) {
    ipcRenderer.send("set-ignore-mouse-event", Boolean(ignore));
  },
  startWindowDrag(screenX, screenY) {
    ipcRenderer.send("start-window-drag", {
      screenX: Number(screenX),
      screenY: Number(screenY)
    });
  },
  updateWindowDrag(screenX, screenY) {
    ipcRenderer.send("update-window-drag", {
      screenX: Number(screenX),
      screenY: Number(screenY)
    });
  },
  setPetWindowZoom(zoomScale) {
    ipcRenderer.send("set-pet-window-zoom", {
      zoomScale: Number(zoomScale)
    });
  },
  setPetModelZoom(zoomScale, pivotScreenPoint = null) {
    ipcRenderer.send("set-pet-model-zoom", {
      zoomScale: Number(zoomScale),
      pivotScreenPoint:
        pivotScreenPoint &&
        Number.isFinite(Number(pivotScreenPoint.x)) &&
        Number.isFinite(Number(pivotScreenPoint.y))
          ? { x: Number(pivotScreenPoint.x), y: Number(pivotScreenPoint.y) }
          : null
    });
  },
  setPetAnchor(x, y) {
    ipcRenderer.send("set-pet-anchor", {
      x: Number(x),
      y: Number(y)
    });
  },
  adjustPetWindowScale(scaleRatio) {
    ipcRenderer.send("adjust-pet-window-scale", {
      scaleRatio: Number(scaleRatio)
    });
  },
  async getScreenCaptureSourceId() {
    return ipcRenderer.invoke("get-screen-capture");
  },
  endWindowDrag() {
    ipcRenderer.send("end-window-drag");
  },
  showContextMenu() {
    ipcRenderer.send("show-context-menu");
  },
  onCommand: onPetCommand
};

contextBridge.exposeInMainWorld("kuroPetElectron", bridge);
contextBridge.exposeInMainWorld("api", {
  startWindowDrag: bridge.startWindowDrag,
  updateWindowDrag: bridge.updateWindowDrag,
  setPetWindowZoom: bridge.setPetWindowZoom,
  setPetModelZoom: bridge.setPetModelZoom,
  setPetAnchor: bridge.setPetAnchor,
  requestPetTransform: bridge.requestPetTransform,
  adjustPetWindowScale: bridge.adjustPetWindowScale,
  getScreenCaptureSourceId: bridge.getScreenCaptureSourceId,
  endWindowDrag: bridge.endWindowDrag,
  updateComponentHover: bridge.updateComponentHover,
  setIgnoreMouseEvent: bridge.setIgnoreMouseEvent,
  showContextMenu: bridge.showContextMenu
});
contextBridge.exposeInMainWorld("electron", {
  process: {
    platform: process.platform
  }
});
