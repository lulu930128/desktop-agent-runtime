import type { Live2DInspectorSnapshot } from "./live2d/live2d-inspector";

export type AvatarSelection = { kind: "live2d" | "glb" | "vrm" | "demo"; ticket: string };

declare global {
  interface Window {
    kuroPetElectron: {
      getAvatarBytes: (ticket: string) => Promise<Uint8Array | null>;
      reportAvatarLost: () => void;
      reportAvatarResult: (ticket: string, ok: boolean, reason?: string) => void;
      getInitialConfig: () => {
        petIdle?: boolean;
        petEffects?: boolean;
        avatar?: AvatarSelection | null;
        baseUrl: string;
        playback?: { volume: number; revision: number };
        presentation?: { modelUrl: string; confUid: string; confName: string; scaleWidth: number } | null;
        wsUrl: string;
        zoomScale: number;
        petTransformRevision?: number;
        petFixedDesktopShell?: boolean;
        petHostMode?: string;
        petShellBounds?: {
          x: number;
          y: number;
          width: number;
          height: number;
        };
        petHostBounds?: {
          x: number;
          y: number;
          width: number;
          height: number;
        };
        petAnchor?: {
          x: number;
          y: number;
        };
        cursorScreenPoint?: {
          x: number;
          y: number;
        };
        outfit?: {
          outfitId?: string;
          parameterId?: string;
          parameterIndex?: number | null;
          value?: number;
        };
        expression?: {
          expressionId?: string;
          expressionLabel?: string;
          parameters?: Record<string, number>;
        };
      };
      reportFrontendState: (payload: Record<string, unknown>) => void;
      reportPetModelEnvelope: (payload: {
        transformRevision: number;
        modelScreenBounds: {
          left: number;
          top: number;
          right: number;
          bottom: number;
          width: number;
          height: number;
        };
      }) => void;
      requestPetTransform: (payload: {
        kind: "zoom" | "anchor";
        requestId: number;
        scaleFactor?: number;
        pivotScreenPoint?: { x: number; y: number };
        requestedAnchor?: { x: number; y: number };
      }) => void;
      updateComponentHover: (componentName: string, hovered: boolean) => void;
      setIgnoreMouseEvent: (ignore: boolean) => void;
      startWindowDrag: (screenX: number, screenY: number) => void;
      updateWindowDrag: (screenX: number, screenY: number) => void;
      setPetWindowZoom: (zoomScale: number) => void;
      setPetModelZoom: (
        zoomScale: number,
        pivotScreenPoint?: { x: number; y: number }
      ) => void;
      setPetAnchor: (x: number, y: number) => void;
      getScreenCaptureSourceId: () => Promise<string>;
      endWindowDrag: () => void;
      showContextMenu: () => void;
      onCommand: (
        listener: (payload: {
          type: string;
          beat?: string;
          id?: string;
          direction?: number;
          avatar?: AvatarSelection;
          presentation?: { modelUrl: string; confUid: string; confName: string; scaleWidth: number };
          enabled?: boolean;
          suspended?: boolean;
          outfitId?: string;
          parameterId?: string;
          parameterIndex?: number | null;
          expressionId?: string;
          expressionLabel?: string;
          parameters?: Record<string, number>;
          group?: string;
          motionIndex?: number | null;
          priority?: number;
          live2dInspectorOverlayEnabled?: boolean;
          transformRevision?: number;
          sourceRequestId?: number | null;
          zoomScale?: number;
          petHostBounds?: {
            x: number;
            y: number;
            width: number;
            height: number;
          };
          petAnchor?: {
            x: number;
            y: number;
          };
          petHostMode?: string;
          screenPoint?: {
            x: number;
            y: number;
          };
          value?: number;
        }) => void
      ) => () => void;
    };
    __kuroPetPlayback?: (command?: {
      action: string; revision: number; volume: number; confUid: string; audio: string; emotion?: string;
    }) => Record<string, unknown>;
    __kuroPetRendererState?: Record<string, unknown>;
    __kuroPetApplyBackendConfig?: (
      baseUrl: string,
      wsUrl: string,
      reconnect?: boolean
    ) => { baseUrl: string; wsUrl: string };
    __kuroPetSetInputEnabled?: (
      kind: string,
      enabled: boolean
    ) => Promise<{ ok: boolean; error?: string }> | { ok: boolean; error?: string };
    __kuroPetCaptureInput?: () => Promise<{ ok: boolean; images: import("./backend/types").BackendImagePayload[] }>;
    __kuroPetControlMicrophone?: (
      action: "start" | "pause" | "resume" | "submit" | "cancel"
    ) => Promise<{
      ok: boolean;
      error?: string;
      micEnabled?: boolean;
      micPaused?: boolean;
      capture?: { format: "pcm16le"; sampleRate: number; data: string };
      images?: import("./backend/types").BackendImagePayload[];
      discarded?: boolean;
      empty?: boolean;
    }>;
    __kuroLive2DInspector?: {
      getSnapshot: () => Live2DInspectorSnapshot;
      setOverlayEnabled: (enabled: boolean) => Live2DInspectorSnapshot;
      toggleOverlay: () => Live2DInspectorSnapshot;
    };
    __kuroLive2DPreview?: {
      capture: (options?: {
        outfitId?: string;
        parameterId?: string;
        parameterIndex?: number | null;
        value?: number;
      }) => Promise<string | null>;
    };
  }
}
