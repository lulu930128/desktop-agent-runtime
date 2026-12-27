import type { AvatarSelection } from "../env";
import type { AvatarStage } from "../avatar3d/stage";
import { CubismFramework, Option } from "@framework/live2dcubismframework";
import { CubismMatrix44 } from "@framework/math/cubismmatrix44";
import { CubismWebGLOffscreenManager } from "@framework/rendering/cubismoffscreenmanager";
import * as LAppDefine from "./lappdefine";
import { LAppModel } from "./lappmodel";
import { PetEffects } from "./pet-effects";
import { kuroContact } from "./kuro-idle";
import { LAppPal } from "./lapppal";
import { LAppSubdelegate } from "./lappsubdelegate";
import {
  Live2DDebugOverlay,
  type Live2DInspectorSnapshot
} from "./live2d-inspector";
import { Live2DHitTester } from "./live2d-hit-tester";
import {
  modelPointToNormalized,
  resolveModelInteractionProfile
} from "./model-interaction-profile";
import {
  resolveModelScreenBounds,
  resolveStablePlacementTranslation,
  resolveViewportInvariantTargetHeight,
  type ModelScreenBounds
} from "./model-screen-geometry";
import { resolveAuthoritativePetTransform } from "../interaction/pet-transform-revision";
import {
  containsScreenPoint,
  getActualCanvasViewportBounds,
  screenPointToViewportPoint,
  type CanvasViewportBounds,
  type ScreenPoint
} from "../geometry/pet-viewport-geometry";

type ModelDescriptor = {
  modelUrl: string;
  sizeHint: number;
};

type DrawableBounds = {
  left: number;
  right: number;
  top: number;
  bottom: number;
};

type ScreenBounds = CanvasViewportBounds;

export type PetModelEnvelopeUpdate = {
  transformRevision: number;
  modelScreenBounds: ModelScreenBounds;
  placementScreenBounds: ModelScreenBounds;
  vrmBusy?: boolean;
};

type AnchorDragState = {
  startScreenX: number;
  startScreenY: number;
  startAnchorX: number;
  startAnchorY: number;
};

export type DragFinishReason =
  | "pointerup"
  | "pointercancel"
  | "lostpointercapture"
  | "blur"
  | "dispose";

type DragTelemetry = {
  sessionId: number;
  startedAt: number | null;
  startTransformRevision: number | null;
  lastFinishReason: DragFinishReason | null;
  lostPointerCaptureCount: number;
  pointerCancelCount: number;
};

const ACTIVE_RENDER_FPS = 60;
const IDLE_RENDER_FPS = 30;
const HIDDEN_RENDER_FPS = 2;
const FRAME_INTERVAL_TOLERANCE_MS = 0.5;
const MIN_MODEL_ZOOM_SCALE = 0.2;
const MAX_MODEL_ZOOM_SCALE = 8;
const MODEL_ENVELOPE_REPORT_THRESHOLD_DIP = 0.75;
const MODEL_ENVELOPE_REPORT_INTERVAL_MS = 16;
const MODEL_ENVELOPE_HEARTBEAT_MS = 1000;
const DYNAMIC_VISUAL_BOUNDS_INTERVAL_MS = 50;

export type OutfitParameterState = {
  parameterId: string | null;
  parameterIndex: number | null;
  value: number;
};

let cubismInitialized = false;

function ensureCubismReady() {
  if (cubismInitialized) {
    return;
  }

  const option = new Option();
  option.logFunction = LAppPal.printMessage;
  option.loggingLevel = LAppDefine.CubismLoggingLevel;

  CubismFramework.startUp(option);
  CubismFramework.initialize();
  cubismInitialized = true;
}

function splitModelUrl(modelUrl: string): { modelDir: string; fileName: string } {
  const lastSlash = modelUrl.lastIndexOf("/");
  if (lastSlash < 0) {
    return {
      modelDir: "",
      fileName: modelUrl
    };
  }

  return {
    modelDir: modelUrl.slice(0, lastSlash + 1),
    fileName: modelUrl.slice(lastSlash + 1)
  };
}

function clampDragPoint(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  return Math.min(1, Math.max(-1, value));
}

export class PetLive2DRenderer {
  private readonly canvas: HTMLCanvasElement;
  private readonly rendererBuild: string;
  // One actor owns the transform, input and frame clock across both surfaces.
  // The second WebGL context is created only when a second format is selected.
  private subdelegate: LAppSubdelegate | null = null;
  private avatar: AvatarStage | null = null;
  public vrmWalking = false;
  public vrmPaused = false;
  private suspended = false;
  private interruptedUntil = 0;

  public setSuspended(value: boolean): void {
    if (this.suspended === value) return;
    this.suspended = value;
    if (!value) {
      this.lastRenderedAtMs = 0;
      this.bumpActivity(600);
    }
  }

  // A stop receipt may be the last event of the turn. Release the pose
  // without publishing a fictitious backend transition or running a timer.
  private get activity(): string {
    return this.aiState === "interrupted" && performance.now() >= this.interruptedUntil
      ? "idle" : this.aiState;
  }
  public motionText(text: string) {
    if (this.idleEnabled && !this.vrmPaused) this.avatar?.hear(text);
  }
  private selection = 0;
  private speechEmotion: string | null = null;
  private lipSync = 0;
  public effectsEnabled = true;
  public idleEnabled = true;
  private effects?: PetEffects;
  private lastDrag?: { x: number; y: number; at: number };
  private dragImpulse = 0;
  private readonly hitTester: Live2DHitTester;
  private readonly debugOverlay: Live2DDebugOverlay;
  private model: LAppModel | null;
  private modelDescriptor: ModelDescriptor | null;
  private rafId: number | null;
  private disposed: boolean;
  private lastRenderedAtMs: number;
  private renderSampleStartedAtMs: number;
  private renderedFramesInSample: number;
  private measuredRenderFps: number;
  private zoomScale: number;
  private outfitParameterId: string | null;
  private outfitParameterIndex: number | null;
  private outfitValue: number;
  private expressionId: string | null;
  private expressionParameters: Record<string, number>;
  private aiState: string;
  private pointerActive: boolean;
  private forceActiveUntilMs: number;
  private stablePlacementBounds: DrawableBounds | null;
  private dynamicVisualBounds: DrawableBounds | null;
  private dynamicVisualBoundsMeasuredAtMs: number;
  private lastResizeWidth: number;
  private lastResizeHeight: number;
  private lastResizeDpr: number;
  private expectedHostBounds: ScreenBounds;
  private anchorScreenPoint: ScreenPoint;
  private transformRevision: number;
  private anchorDrag: AnchorDragState | null;
  private dragTelemetry: DragTelemetry;
  private latestProjectionMatrix: CubismMatrix44 | null;
  private latestModelMatrix: CubismMatrix44 | null;
  private latestModelBounds: DrawableBounds | null;
  private latestModelScreenBounds: ModelScreenBounds | null;
  private lastReportedModelScreenBounds: ModelScreenBounds | null;
  private lastModelEnvelopeReportedAtMs: number;
  private modelEnvelopeListener: ((update: PetModelEnvelopeUpdate) => void) | null;
  private beforeFrameListener: (() => void) | null;

  public constructor(canvas: HTMLCanvasElement, rendererBuild = "unknown", private deferLive2D = false) {
    this.canvas = canvas;
    this.rendererBuild = String(rendererBuild || "unknown");

    this.hitTester = new Live2DHitTester();
    this.debugOverlay = new Live2DDebugOverlay(canvas);
    this.model = null;
    this.modelDescriptor = null;
    this.rafId = null;
    this.disposed = false;
    this.lastRenderedAtMs = 0;
    this.renderSampleStartedAtMs = 0;
    this.renderedFramesInSample = 0;
    this.measuredRenderFps = 0;
    this.zoomScale = 1.0;
    this.outfitParameterId = null;
    this.outfitParameterIndex = null;
    this.outfitValue = 0;
    this.expressionId = null;
    this.expressionParameters = {};
    this.aiState = "idle";
    this.pointerActive = false;
    this.forceActiveUntilMs = 0;
    this.stablePlacementBounds = null;
    this.dynamicVisualBounds = null;
    this.dynamicVisualBoundsMeasuredAtMs = 0;
    this.lastResizeWidth = -1;
    this.lastResizeHeight = -1;
    this.lastResizeDpr = -1;
    this.expectedHostBounds = {
      x: 0,
      y: 0,
      width: Math.max(1, window.innerWidth || canvas.clientWidth || 1),
      height: Math.max(1, window.innerHeight || canvas.clientHeight || 1)
    };
    this.anchorScreenPoint = {
      x: this.expectedHostBounds.x + this.expectedHostBounds.width / 2,
      y: this.expectedHostBounds.y + this.expectedHostBounds.height / 2
    };
    this.transformRevision = 0;
    this.anchorDrag = null;
    this.dragTelemetry = {
      sessionId: 0,
      startedAt: null,
      startTransformRevision: null,
      lastFinishReason: null,
      lostPointerCaptureCount: 0,
      pointerCancelCount: 0
    };
    this.latestProjectionMatrix = null;
    this.latestModelMatrix = null;
    this.latestModelBounds = null;
    this.latestModelScreenBounds = null;
    this.lastReportedModelScreenBounds = null;
    this.lastModelEnvelopeReportedAtMs = 0;
    this.modelEnvelopeListener = null;
    this.beforeFrameListener = null;
    this.renderFrame = this.renderFrame.bind(this);
    this.start();
  }

  public async selectAvatar(choice: AvatarSelection): Promise<void> {
    const revision = ++this.selection;
    let candidate: AvatarStage | null = null;
    let reason = choice.kind === "live2d" ? "live2d" : "module";
    try {
      if (choice.kind === "live2d") {
        this.resumeLive2D();
        // Keep the current avatar responsive until the local Cubism model is ready.
        const deadline = performance.now() + 20000;
        while (!this.getReadyModel() && performance.now() < deadline) {
          if (this.disposed || this.selection !== revision) return;
          await new Promise(resolve => window.setTimeout(resolve, 60));
        }
        if (this.disposed || this.selection !== revision) return;
        if (!this.getReadyModel()) {
          // Discard a failed fetch/setup before a later explicit retry. The
          // currently active 3D canvas remains mounted throughout.
          if (this.avatar) this.releaseCurrentModel();
          throw new Error("live2d-unavailable");
        }
      } else {
        const { AvatarStage } = await import("../avatar3d/stage");
        if (this.disposed || this.selection !== revision) return;
        reason = "file";
        const bytes = choice.kind === "demo" ? null : await window.kuroPetElectron.getAvatarBytes(choice.ticket);
        if (choice.kind !== "demo" && !bytes) throw new Error("avatar-file");
        if (this.disposed || this.selection !== revision) return;
        reason = "format";
        candidate = await AvatarStage.prepare(choice.kind, bytes);
        reason = "render";
      }
      if (this.disposed || this.selection !== revision) return;
      const previous = this.avatar;
      if (candidate) {
        const view = getActualCanvasViewportBounds(this.canvas);
        if (!view) throw new Error("avatar-viewport");
        this.frame3D(candidate, performance.now(), view);
        this.canvas.insertAdjacentElement("afterend", candidate.canvas);
      }
      this.avatar = candidate;
      candidate = null;
      this.canvas.style.opacity = this.avatar ? "0" : "";
      this.lastReportedModelScreenBounds = this.latestModelScreenBounds = null;
      this.lastModelEnvelopeReportedAtMs = 0;
      this.bumpActivity(1200);
      previous?.dispose();
      window.kuroPetElectron.reportAvatarResult(choice.ticket, true);
    } catch (error) {
      if (this.disposed || this.selection !== revision) return;
      if (error instanceof Error && error.message === "avatar-gpu") reason = "gpu";
      window.kuroPetElectron.reportAvatarResult(choice.ticket, false, reason);
      if (!this.avatar) this.resumeLive2D();
    } finally {
      candidate?.dispose();
    }
  }

  private resumeLive2D() {
    this.deferLive2D = false;
    const model = this.modelDescriptor;
    if (!this.model && model) this.loadModel(model.modelUrl, model.sizeHint);
    else this.syncPerformance();
  }

  private syncPerformance() {
    if (!this.model) return;
    this.model.setExternalLipSyncValue(this.lipSync);
    if (!this.automaticExpressionEnabled()) return;
    this.model.performance.setActivity(this.activity);
    if (this.speechEmotion) this.model.performance.setEmotion(this.speechEmotion);
  }

  private frame3D(stage: AvatarStage, time: number, viewport: CanvasViewportBounds) {
    const display = window.screen as Screen & { availLeft?: number; availTop?: number };
    const workArea = display?.availLeft != null && display.availTop != null
      ? { x: display.availLeft, y: display.availTop, width: display.availWidth, height: display.availHeight }
      : undefined;
    return stage.frame({
      workArea,
      time, viewport, anchor: this.anchorScreenPoint, zoom: this.zoomScale,
      expression: this.expressionId || "neutral", speech: this.speechEmotion,
      activity: this.activity, lip: this.lipSync,
      automatic: this.idleEnabled && !this.suspended && !this.vrmPaused && !this.anchorDrag && !document.hidden,
      walking: this.vrmWalking && !this.anchorDrag
    });
  }

  public loadModel(modelUrl: string, scaleWidth: number): void {
    const normalizedScale = Number.isFinite(scaleWidth) && scaleWidth > 0 ? scaleWidth : 1.8;
    console.info("[pet-renderer] PetLive2DRenderer.loadModel()", {
      modelUrl,
      scaleWidth: normalizedScale
    });
    this.releaseCurrentModel();

    const descriptor: ModelDescriptor = {
      modelUrl,
      sizeHint: normalizedScale
    };
    this.modelDescriptor = descriptor;
    if (this.deferLive2D) return;
    if (!this.subdelegate) {
      ensureCubismReady();
      const delegate = new LAppSubdelegate(this.canvas);
      if (!delegate.initialize()) throw new Error("Unable to initialize Live2D WebGL context.");
      this.subdelegate = delegate;
    }
    this.stablePlacementBounds = null;
    this.dynamicVisualBounds = null;
    this.dynamicVisualBoundsMeasuredAtMs = 0;
    this.bumpActivity(1800);

    const { modelDir, fileName } = splitModelUrl(modelUrl);
    const nextModel = new LAppModel();
    nextModel.setSubdelegate(this.subdelegate);
    this.model = nextModel;
    if (this.outfitParameterId || this.outfitParameterIndex !== null) {
      nextModel.setExternalParameterTarget(
        this.outfitParameterId || "",
        this.outfitValue,
        0.85,
        this.outfitParameterIndex
      );
    }
    for (const [parameterId, value] of Object.entries(this.expressionParameters)) {
      nextModel.setExternalParameterTarget(parameterId, value, 0.35);
    }
    if (this.expressionId) {
      nextModel.setExpression(this.expressionId);
    }
    this.subdelegate.getTextureManager().releaseTextures();
    console.info("[pet-renderer] Loading model assets", { modelDir, fileName });
    nextModel.loadAssets(modelDir, fileName);
    this.syncPerformance();
  }

  public resize(): void {
    this.lastResizeWidth = -1;
    this.lastResizeHeight = -1;
    this.lastResizeDpr = -1;
    this.resizeIfNeeded();
    this.bumpActivity(600);
  }

  public setExpectedHostBounds(bounds?: Partial<ScreenBounds> | null): void {
    if (!bounds || typeof bounds !== "object") {
      return;
    }

    const nextBounds = {
      x: Number.isFinite(Number(bounds.x))
        ? Number(bounds.x)
        : this.expectedHostBounds.x,
      y: Number.isFinite(Number(bounds.y))
        ? Number(bounds.y)
        : this.expectedHostBounds.y,
      width: Number.isFinite(Number(bounds.width))
        ? Math.max(1, Number(bounds.width))
        : this.expectedHostBounds.width,
      height: Number.isFinite(Number(bounds.height))
        ? Math.max(1, Number(bounds.height))
        : this.expectedHostBounds.height
    };

    this.expectedHostBounds = nextBounds;
    this.bumpActivity(500);
  }

  public setAnchorScreenPoint(x: number, y: number): void {
    if (!Number.isFinite(x) || !Number.isFinite(y)) {
      return;
    }

    this.anchorScreenPoint = {
      x,
      y
    };
    this.bumpActivity(500);
  }

  public getAnchorScreenPoint(): ScreenPoint {
    return {
      x: this.anchorScreenPoint.x,
      y: this.anchorScreenPoint.y
    };
  }

  public beginAnchorDrag(screenX: number, screenY: number): void {
    this.lastDrag = {x:screenX,y:screenY,at:performance.now()};
    this.dragImpulse = 0;
    this.dragTelemetry.sessionId += 1;
    this.dragTelemetry.startedAt = Date.now();
    this.dragTelemetry.startTransformRevision = this.transformRevision;
    this.anchorDrag = {
      startScreenX: screenX,
      startScreenY: screenY,
      startAnchorX: this.anchorScreenPoint.x,
      startAnchorY: this.anchorScreenPoint.y
    };
    this.bumpActivity(700);
  }

  public updateAnchorDrag(screenX: number, screenY: number): ScreenPoint {
    if (!this.anchorDrag) {
      this.beginAnchorDrag(screenX, screenY);
    }

    const last = this.lastDrag;
    if (last && this.model?.kuroIdle && !this.avatar) {
      const at = performance.now();
      const dt = Math.max(8, at - last.at);
      const dx = screenX - last.x;
      const velocity = Math.hypot(dx, screenY - last.y) / dt;
      const impulse = Math.min(1, velocity / 2.4) * (Math.sign(dx) || Math.sign(this.dragImpulse) || 1);
      this.dragImpulse = Math.abs(impulse) > Math.abs(this.dragImpulse) ? impulse : this.dragImpulse * Math.exp(-dt/420);
      this.lastDrag = {x:screenX,y:screenY,at};
    }
    const drag = this.anchorDrag;
    if (!drag) {
      return this.getAnchorScreenPoint();
    }

    this.bumpActivity(500);
    return {
      x: drag.startAnchorX + (screenX - drag.startScreenX),
      y: drag.startAnchorY + (screenY - drag.startScreenY)
    };
  }

  public endAnchorDrag(reason: DragFinishReason = "pointerup"): void {
    if (!this.anchorDrag) {
      return;
    }
    if (reason === "pointerup" && this.lastDrag && !this.avatar && this.idleEnabled) {
      const force = this.dragImpulse * Math.exp(-(performance.now() - this.lastDrag.at)/420);
      this.model?.kuroIdle?.landed(force);
    }
    this.lastDrag = undefined;
    this.dragTelemetry.lastFinishReason = reason;
    if (reason === "lostpointercapture") {
      this.dragTelemetry.lostPointerCaptureCount += 1;
    } else if (reason === "pointercancel") {
      this.dragTelemetry.pointerCancelCount += 1;
    }
    this.anchorDrag = null;
    this.bumpActivity(300);
  }

  public setZoomScale(nextZoomScale: number): number {
    if (!Number.isFinite(nextZoomScale)) {
      return this.zoomScale;
    }

    this.zoomScale = Math.min(
      MAX_MODEL_ZOOM_SCALE,
      Math.max(MIN_MODEL_ZOOM_SCALE, nextZoomScale)
    );
    this.bumpActivity(800);
    return this.zoomScale;
  }

  public getZoomScale(): number {
    return this.zoomScale;
  }

  public getTransformRevision(): number {
    return this.transformRevision;
  }

  public applyAuthoritativeTransform(transform: {
    revision: number;
    anchor: ScreenPoint;
    zoomScale: number;
  }): boolean {
    const resolution = resolveAuthoritativePetTransform(
      {
        revision: this.transformRevision,
        anchor: this.getAnchorScreenPoint(),
        zoomScale: this.zoomScale
      },
      transform
    );
    if (!resolution.accepted) {
      return false;
    }

    this.transformRevision = resolution.state.revision;
    this.setAnchorScreenPoint(
      resolution.state.anchor.x,
      resolution.state.anchor.y
    );
    this.setZoomScale(resolution.state.zoomScale);
    this.lastReportedModelScreenBounds = null;
    return true;
  }

  public setModelEnvelopeListener(
    listener: ((update: PetModelEnvelopeUpdate) => void) | null
  ): void {
    this.modelEnvelopeListener = typeof listener === "function" ? listener : null;
    this.lastReportedModelScreenBounds = null;
    this.lastModelEnvelopeReportedAtMs = 0;
  }

  public setBeforeFrameListener(listener: (() => void) | null): void {
    this.beforeFrameListener = typeof listener === "function" ? listener : null;
  }

  public setInspectorOverlayEnabled(enabled: boolean): boolean {
    this.debugOverlay.setEnabled(Boolean(enabled));
    this.bumpActivity(this.debugOverlay.isEnabled() ? 1200 : 200);
    return this.debugOverlay.isEnabled();
  }

  public isInspectorOverlayEnabled(): boolean {
    return this.debugOverlay.isEnabled();
  }

  public getInspectorSnapshot(
    readyModel: LAppModel | null = this.getReadyModel(),
    modelBounds: DrawableBounds | null | undefined = undefined,
    frameViewportBounds: CanvasViewportBounds | null | undefined = undefined
  ): Live2DInspectorSnapshot {
    const rect = this.canvas.getBoundingClientRect();
    const actualViewportBounds =
      frameViewportBounds === undefined
        ? getActualCanvasViewportBounds(this.canvas)
        : frameViewportBounds;
    const avatar = this.avatar?.snapshot();
    if (avatar) readyModel = null;
    const renderedCanvas = this.avatar?.canvas || this.canvas;
    const resolvedBounds =
      modelBounds === undefined && readyModel
        ? this.dynamicVisualBounds || this.measureDrawableBounds(readyModel)
        : modelBounds;
    const interactionProfile = resolvedBounds
      ? resolveModelInteractionProfile(this.modelDescriptor?.modelUrl || "")
      : null;

    return {
      ready: avatar ? Boolean(this.latestModelScreenBounds) : Boolean(readyModel),
      avatar,
      rendererBuild: this.rendererBuild,
      transformRevision: this.transformRevision,
      overlayEnabled: this.debugOverlay.isEnabled(),
      modelUrl: this.modelDescriptor?.modelUrl || "",
      zoomScale: this.zoomScale,
      // Compatibility alias for older inspector consumers. Rendering geometry
      // never reads this expected value.
      hostBounds: { ...this.expectedHostBounds },
      expectedHostBounds: { ...this.expectedHostBounds },
      actualViewportBounds: actualViewportBounds
        ? { ...actualViewportBounds }
        : null,
      viewportOriginError: actualViewportBounds
        ? {
            x:
              actualViewportBounds.x -
              (this.expectedHostBounds.x + rect.left),
            y:
              actualViewportBounds.y -
              (this.expectedHostBounds.y + rect.top)
          }
        : null,
      anchorScreenPoint: { ...this.anchorScreenPoint },
      canvas: {
        width: renderedCanvas.width,
        height: renderedCanvas.height,
        clientWidth: Math.max(0, rect.width || this.canvas.clientWidth || 0),
        clientHeight: Math.max(0, rect.height || this.canvas.clientHeight || 0),
        devicePixelRatio: window.devicePixelRatio || 1
      },
      renderPerformance: {
        targetFps: this.getTargetFps(),
        measuredFps: Number(this.measuredRenderFps.toFixed(1))
      },
      modelBounds: resolvedBounds || null,
      stablePlacementBounds: !avatar && this.stablePlacementBounds
        ? { ...this.stablePlacementBounds }
        : null,
      dynamicVisualBounds: resolvedBounds ? { ...resolvedBounds } : null,
      modelScreenBounds: this.latestModelScreenBounds
        ? { ...this.latestModelScreenBounds }
        : null,
      hitTestMode: avatar ? "rendered-alpha" : readyModel
        ? readyModel.hasConfiguredHitAreas()
          ? "configured-hit-areas"
          : "drawable-mesh"
        : "none",
      interactionProfile: interactionProfile
        ? {
            id: interactionProfile.id,
            active: false,
            ellipses: []
          }
        : null,
      drag: {
        active: Boolean(this.anchorDrag),
        sessionId: this.dragTelemetry.sessionId,
        startedAt: this.dragTelemetry.startedAt,
        startTransformRevision: this.dragTelemetry.startTransformRevision,
        lastFinishReason: this.dragTelemetry.lastFinishReason,
        lostPointerCaptureCount: this.dragTelemetry.lostPointerCaptureCount,
        pointerCancelCount: this.dragTelemetry.pointerCancelCount
      },
      model: readyModel?.getInspectorModelSnapshot() || null
    };
  }

  private automaticExpressionEnabled(): boolean {
    return (!this.expressionId || this.expressionId === "neutral") &&
      !Object.keys(this.expressionParameters).length;
  }

  public setSpeechEmotion(emotion: string | null, requestId?: string): void {
    this.speechEmotion = emotion;
    if (!this.automaticExpressionEnabled()) return;
    this.model?.performance.setEmotion(emotion, performance.now(), requestId);
    this.bumpActivity(750);
  }

  public setLipSyncValue(value: number): void {
    this.lipSync = value;
    this.model?.setExternalLipSyncValue(value);
    if (Number(value) > 0.02) {
      this.bumpActivity(260);
    }
  }

  public setActivityState(aiState: string): void {
    const normalized = String(aiState || "idle").trim().toLowerCase() || "idle";
    if (this.aiState === normalized) {
      return;
    }
    this.aiState = normalized;
    // A stop immediately followed by the next turn may fall between frames.
    if (normalized === "interrupted" || normalized === "offline" || normalized === "connecting") {
      this.avatar?.interrupt();
    }
    if (normalized === "interrupted") this.interruptedUntil = performance.now() + 360;
    if (normalized === "offline" || normalized === "connecting") this.workActivity("idle");
    if (this.automaticExpressionEnabled()) this.model?.performance.setActivity(normalized);
    this.bumpActivity(
      normalized === "speaking" || normalized === "listening" ? 1200 : 600
    );
  }

  public setPointerActive(active: boolean): void {
    this.pointerActive = Boolean(active);
    if (this.pointerActive) {
      this.bumpActivity(1200);
    }
  }

  public setOutfitParameter(
    parameterId: string,
    value: number,
    parameterIndex: number | null = null,
    durationSeconds = 0.85
  ): void {
    const normalizedParameterId = String(parameterId || "").trim();
    const normalizedParameterIndex =
      Number.isInteger(parameterIndex) && parameterIndex !== null && parameterIndex >= 0
        ? parameterIndex
        : null;
    if (!normalizedParameterId && normalizedParameterIndex === null) {
      return;
    }

    this.outfitParameterId = normalizedParameterId;
    this.outfitParameterIndex = normalizedParameterIndex;
    this.outfitValue = Math.min(1, Math.max(0, Number(value) || 0));
    this.model?.setExternalParameterTarget(
      this.outfitParameterId,
      this.outfitValue,
      durationSeconds,
      this.outfitParameterIndex
    );
    this.bumpActivity(900);
  }

  public getOutfitParameterState(): OutfitParameterState {
    return {
      parameterId: this.outfitParameterId,
      parameterIndex: this.outfitParameterIndex,
      value: this.outfitValue
    };
  }

  public async capturePreviewDataUrl(
    outfit?: Partial<OutfitParameterState> | null
  ): Promise<string | null> {
    if (this.avatar || !this.getReadyModel()) {
      return null;
    }

    const previous = this.getOutfitParameterState();
    const hasPreviewOutfit = Boolean(
      outfit &&
        (String(outfit.parameterId || "").trim() ||
          (Number.isInteger(outfit.parameterIndex) && outfit.parameterIndex !== null))
    );

    if (hasPreviewOutfit && outfit) {
      this.setOutfitParameter(
        String(outfit.parameterId || previous.parameterId || ""),
        Number.isFinite(Number(outfit.value)) ? Number(outfit.value) : previous.value,
        Number.isInteger(outfit.parameterIndex) && outfit.parameterIndex !== null
          ? outfit.parameterIndex
          : previous.parameterIndex,
        0
      );
      await this.waitAnimationFrames(2);
    } else {
      this.bumpActivity(400);
      await this.waitAnimationFrames(2);
    }

    let dataUrl = "";
    try {
      dataUrl = this.captureCroppedCanvasDataUrl() || this.canvas.toDataURL("image/png");
    } catch (error) {
      console.warn("[pet-renderer] Live2D preview capture failed", error);
      dataUrl = "";
    }

    if (hasPreviewOutfit) {
      this.setOutfitParameter(
        previous.parameterId || "",
        previous.value,
        previous.parameterIndex,
        0
      );
      await this.waitAnimationFrames(2);
    }

    return dataUrl || null;
  }

  private captureCroppedCanvasDataUrl(): string | null {
    const sourceWidth = Math.max(1, this.canvas.width || 0);
    const sourceHeight = Math.max(1, this.canvas.height || 0);
    const scratch = document.createElement("canvas");
    scratch.width = sourceWidth;
    scratch.height = sourceHeight;
    const scratchContext = scratch.getContext("2d", { willReadFrequently: true });
    if (!scratchContext) {
      return null;
    }

    scratchContext.clearRect(0, 0, sourceWidth, sourceHeight);
    scratchContext.drawImage(this.canvas, 0, 0, sourceWidth, sourceHeight);

    const imageData = scratchContext.getImageData(0, 0, sourceWidth, sourceHeight);
    const data = imageData.data;
    const alphaThreshold = 8;
    let minX = sourceWidth;
    let minY = sourceHeight;
    let maxX = -1;
    let maxY = -1;

    for (let y = 0; y < sourceHeight; y += 1) {
      const rowOffset = y * sourceWidth * 4;
      for (let x = 0; x < sourceWidth; x += 1) {
        if (data[rowOffset + x * 4 + 3] <= alphaThreshold) {
          continue;
        }
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }

    if (maxX < minX || maxY < minY) {
      return null;
    }

    const padding = Math.max(24, Math.round(32 * (window.devicePixelRatio || 1)));
    const cropX = Math.max(0, minX - padding);
    const cropY = Math.max(0, minY - padding);
    const cropRight = Math.min(sourceWidth, maxX + padding + 1);
    const cropBottom = Math.min(sourceHeight, maxY + padding + 1);
    const cropWidth = Math.max(1, cropRight - cropX);
    const cropHeight = Math.max(1, cropBottom - cropY);

    const output = document.createElement("canvas");
    output.width = cropWidth;
    output.height = cropHeight;
    const outputContext = output.getContext("2d");
    if (!outputContext) {
      return null;
    }
    outputContext.clearRect(0, 0, cropWidth, cropHeight);
    outputContext.drawImage(
      scratch,
      cropX,
      cropY,
      cropWidth,
      cropHeight,
      0,
      0,
      cropWidth,
      cropHeight
    );
    return output.toDataURL("image/png");
  }

  public setExpressionParameters(parameters: Record<string, number>): void {
    this.model?.performance.reset();
    const nextParameters: Record<string, number> = {};

    for (const [parameterId, value] of Object.entries(parameters || {})) {
      const normalizedParameterId = String(parameterId || "").trim();
      const numericValue = Number(value);
      if (!normalizedParameterId || !Number.isFinite(numericValue)) {
        continue;
      }
      nextParameters[normalizedParameterId] = Math.min(1, Math.max(-1, numericValue));
    }

    for (const parameterId of Object.keys(this.expressionParameters)) {
      if (!(parameterId in nextParameters)) {
        this.model?.releaseExpressionParameter(parameterId);
      }
    }

    this.expressionParameters = nextParameters;
    this.syncPerformance();
    for (const [parameterId, value] of Object.entries(nextParameters)) {
      this.model?.setExternalParameterTarget(parameterId, value, 0.35);
    }
    this.bumpActivity(900);
  }

  public setExpressionId(expressionId: string): void {
    this.model?.performance.reset();
    const normalizedExpressionId = String(expressionId || "").trim();
    if (!normalizedExpressionId) {
      return;
    }

    this.expressionId = normalizedExpressionId;
    this.model?.setExpression(normalizedExpressionId);
    this.syncPerformance();
    this.bumpActivity(900);
  }

  public playMotion(
    group: string,
    motionIndex: number | null = null,
    priority = LAppDefine.PriorityNormal
  ): void {
    const normalizedGroup = String(group || "").trim();
    if (this.avatar) {
      this.avatar.gesture(normalizedGroup, motionIndex);
      this.bumpActivity(1200);
      return;
    }
    if (!this.model || !normalizedGroup) {
      return;
    }

    if (Number.isInteger(motionIndex) && motionIndex !== null && motionIndex >= 0) {
      this.model.startMotion(normalizedGroup, motionIndex, priority);
    } else {
      this.model.startRandomMotion(normalizedGroup, priority);
    }
    this.bumpActivity(1200);
  }

  public resetAvatarView(): void {
    this.avatar?.home();
    this.bumpActivity(600);
  }

  public orbitAvatar(delta: number): boolean {
    if (!this.avatar || !Number.isFinite(delta) || !delta) return false;
    this.avatar.orbit(delta);
    this.bumpActivity(600);
    return true;
  }

  public workActivity(activity: string) {
    if (!this.avatar) this.model?.kuroIdle?.life?.activity(activity);
  }

  public peerSpeaking(direction: number) {
    if (this.activity !== "idle" || !this.idleEnabled || this.suspended || this.speechEmotion) return;
    if (this.avatar) this.avatar.peerSpeaking(direction);
    else this.model?.kuroIdle?.life?.peer(direction);
  }

  public previewNative(id: string) {
    if (this.avatar || !this.model || this.activity !== "idle" || !this.automaticExpressionEnabled()) return;
    if (this.model.native.play(id)) this.model.kuroIdle?.prepareNativePreview();
  }

  public previewBeat(beat: string) {
    if (!this.avatar && this.activity === "idle" && this.automaticExpressionEnabled())
      this.model?.kuroIdle?.life?.preview(beat);
  }

  public contactAt(x: number, y: number) {
    const idle = this.model?.kuroIdle;
    if (this.avatar || !idle?.enabled || this.activity !== "idle" ||
        this.speechEmotion || !this.automaticExpressionEnabled()) return null;
    const contact = kuroContact(x, y, this.latestModelScreenBounds, idle.life?.role === "kuro" && this.outfitValue > .5);
    return contact && { ...contact, idle };
  }

  public trackAvatarPointer(screenX: number, screenY: number): void {
    if (this.avatar) this.avatar.look(screenX, screenY, this.anchorScreenPoint);
    else this.model?.kuroIdle?.pointer(screenX, screenY, this.latestModelScreenBounds);
  }

  public setPointerScreenPoint(screenX: number, screenY: number): void {
    if (this.avatar) return this.trackAvatarPointer(screenX, screenY);
    if (
      !this.model ||
      this.disposed ||
      !Number.isFinite(screenX) ||
      !Number.isFinite(screenY) ||
      !this.latestProjectionMatrix ||
      !this.latestModelMatrix ||
      !this.latestModelBounds
    ) {
      return;
    }

    const actualViewport = getActualCanvasViewportBounds(this.canvas);
    const canvasPoint = actualViewport
      ? screenPointToViewportPoint({ x: screenX, y: screenY }, actualViewport)
      : null;
    if (!actualViewport || !canvasPoint) {
      return;
    }

    const deviceX = (canvasPoint.x / actualViewport.width) * 2 - 1;
    const deviceY = 1 - (canvasPoint.y / actualViewport.height) * 2;
    const viewPoint = {
      x: this.latestProjectionMatrix.invertTransformX(deviceX),
      y: this.latestProjectionMatrix.invertTransformY(deviceY)
    };
    const modelPoint = {
      x: this.latestModelMatrix.invertTransformX(viewPoint.x),
      y: this.latestModelMatrix.invertTransformY(viewPoint.y)
    };
    const normalized = modelPointToNormalized(modelPoint, this.latestModelBounds);
    if (!normalized) {
      return;
    }

    const profile = resolveModelInteractionProfile(this.modelDescriptor?.modelUrl || "");
    const lookX = clampDragPoint(
      (normalized.x - profile.faceOrigin.x) / profile.lookRange.x
    );
    const lookY = clampDragPoint(
      (normalized.y - profile.faceOrigin.y) / profile.lookRange.y
    );
    this.model.setDragging(lookX, lookY);
    this.bumpActivity(120);
  }

  public resetDragPoint(): void {
    this.model?.setDragging(0, 0);
    this.bumpActivity(300);
  }

  public hitTestCanvasPoint(clientX: number, clientY: number): boolean {
    if (this.disposed) {
      return false;
    }

    if (this.avatar) {
      const rect = this.canvas.getBoundingClientRect();
      const view = getActualCanvasViewportBounds(this.canvas);
      return Boolean(view && this.avatar.hit(clientX - rect.left, clientY - rect.top, view));
    }
    const readyModel = this.getReadyModel();
    if (!readyModel) {
      return false;
    }

    return this.hitTester.hitTestCanvasPoint(
      this.canvas,
      readyModel,
      clientX,
      clientY
    ).hit;
  }

  public hitTestScreenPoint(screenX: number, screenY: number): boolean {
    if (!Number.isFinite(screenX) || !Number.isFinite(screenY)) {
      return false;
    }
    const actualViewport = getActualCanvasViewportBounds(this.canvas);
    const screenPoint = { x: screenX, y: screenY };
    if (!actualViewport || !containsScreenPoint(actualViewport, screenPoint)) {
      return false;
    }
    const viewportPoint = screenPointToViewportPoint(screenPoint, actualViewport);
    if (!viewportPoint) {
      return false;
    }
    if (this.avatar) return this.avatar.hit(viewportPoint.x, viewportPoint.y, actualViewport);
    return this.hitTester.hitTestViewportPoint(
      this.canvas,
      this.getReadyModel(),
      viewportPoint.x,
      viewportPoint.y
    ).hit;
  }

  public dispose(): void {
    this.effects?.dispose();
    this.disposed = true;
    this.beforeFrameListener = null;
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.releaseCurrentModel();
    this.avatar?.dispose();
    this.avatar = null;
    this.subdelegate?.release();
    this.debugOverlay.dispose();
  }

  private start(): void {
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
    }
    this.rafId = window.requestAnimationFrame(this.renderFrame);
  }

  private releaseCurrentModel(): void {
    if (!this.model) {
      return;
    }

    try {
      this.model.release();
    } catch (error) {
      console.warn("[pet-renderer] Failed to release current model", error);
    }

    this.model = null;
    this.stablePlacementBounds = null;
    this.dynamicVisualBounds = null;
    this.dynamicVisualBoundsMeasuredAtMs = 0;
    this.hitTester.clear();
    this.latestProjectionMatrix = null;
    this.latestModelMatrix = null;
    this.latestModelBounds = null;
    this.latestModelScreenBounds = null;
    this.lastReportedModelScreenBounds = null;
  }

  private getReadyModel(): LAppModel | null {
    return this.model && !this.subdelegate?.getGlManager().getGl().isContextLost() &&
      typeof this.model.isReadyToRender === "function" &&
      this.model.isReadyToRender()
      ? this.model
      : null;
  }

  private bumpActivity(durationMs: number): void {
    this.forceActiveUntilMs = Math.max(
      this.forceActiveUntilMs,
      performance.now() + Math.max(0, durationMs)
    );
  }

  private waitAnimationFrames(frameCount: number, timeoutMs = 900): Promise<void> {
    const targetCount = Math.max(1, Math.round(frameCount));
    return new Promise((resolve) => {
      let resolved = false;
      const finish = () => {
        if (resolved) {
          return;
        }
        resolved = true;
        window.clearTimeout(timerId);
        resolve();
      };
      const timerId = window.setTimeout(finish, Math.max(80, timeoutMs));
      let remaining = targetCount;
      const tick = () => {
        if (resolved) {
          return;
        }
        remaining -= 1;
        if (remaining <= 0) {
          finish();
          return;
        }
        window.requestAnimationFrame(tick);
      };
      window.requestAnimationFrame(tick);
    });
  }

  private getTargetFps(): number {
    if (this.suspended || document.hidden) return HIDDEN_RENDER_FPS;
    if (this.debugOverlay.isEnabled()) {
      return ACTIVE_RENDER_FPS;
    }

    const now = performance.now();
    if (this.pointerActive || this.avatar?.moving || now < this.forceActiveUntilMs) {
      return ACTIVE_RENDER_FPS;
    }

    // setActivityState already accelerates the attack of a new pose.
    if (this.aiState === "speaking") return ACTIVE_RENDER_FPS;
    return IDLE_RENDER_FPS;
  }

  private scheduleNextFrame(): void {
    if (this.disposed || this.rafId !== null) {
      return;
    }
    this.rafId = window.requestAnimationFrame(this.renderFrame);
  }

  private shouldRenderFrame(frameTimeMs: number): boolean {
    const targetFps = this.getTargetFps();
    const targetIntervalMs = 1000 / targetFps;
    if (this.lastRenderedAtMs <= 0) {
      this.lastRenderedAtMs = frameTimeMs;
      return true;
    }

    const elapsedMs = frameTimeMs - this.lastRenderedAtMs;
    if (elapsedMs + FRAME_INTERVAL_TOLERANCE_MS < targetIntervalMs) {
      return false;
    }

    // An early tick accepted within tolerance must advance the frame clock
    // too. Modulo of the raw elapsed time would charge that frame twice.
    this.lastRenderedAtMs += Math.floor((elapsedMs + FRAME_INTERVAL_TOLERANCE_MS) / targetIntervalMs) * targetIntervalMs;
    return true;
  }

  private recordRenderedFrame(frameTimeMs: number): void {
    if (this.renderSampleStartedAtMs <= 0) {
      this.renderSampleStartedAtMs = frameTimeMs;
      this.renderedFramesInSample = 1;
      return;
    }

    this.renderedFramesInSample += 1;
    const sampleDurationMs = frameTimeMs - this.renderSampleStartedAtMs;
    if (sampleDurationMs < 1000) {
      return;
    }

    this.measuredRenderFps =
      ((this.renderedFramesInSample - 1) * 1000) / sampleDurationMs;
    this.renderSampleStartedAtMs = frameTimeMs;
    this.renderedFramesInSample = 1;
  }

  private resizeIfNeeded(): void {
    const rect = this.canvas.getBoundingClientRect();
    const width = Math.max(0, Math.round(rect.width));
    const height = Math.max(0, Math.round(rect.height));
    const dpr = window.devicePixelRatio || 1;

    if (
      width === this.lastResizeWidth &&
      height === this.lastResizeHeight &&
      Math.abs(dpr - this.lastResizeDpr) < 0.001
    ) {
      return;
    }

    this.lastResizeWidth = width;
    this.lastResizeHeight = height;
    this.lastResizeDpr = dpr;
    this.subdelegate?.resize();
  }

  private getDynamicVisualBounds(
    readyModel: LAppModel,
    frameTimeMs: number
  ): DrawableBounds | null {
    if (
      this.dynamicVisualBounds &&
      frameTimeMs - this.dynamicVisualBoundsMeasuredAtMs <
        DYNAMIC_VISUAL_BOUNDS_INTERVAL_MS
    ) {
      return this.dynamicVisualBounds;
    }

    const measuredBounds = this.measureDrawableBounds(readyModel);
    this.dynamicVisualBounds = measuredBounds ? { ...measuredBounds } : null;
    this.dynamicVisualBoundsMeasuredAtMs = frameTimeMs;
    if (!this.stablePlacementBounds && measuredBounds) {
      this.stablePlacementBounds = { ...measuredBounds };
    }
    return this.dynamicVisualBounds;
  }

  private measureDrawableBounds(readyModel: LAppModel): DrawableBounds | null {
    const cubismModel = readyModel.getModel();
    if (!cubismModel) {
      return null;
    }

    let left = Number.POSITIVE_INFINITY;
    let right = Number.NEGATIVE_INFINITY;
    let top = Number.POSITIVE_INFINITY;
    let bottom = Number.NEGATIVE_INFINITY;
    let hasVisibleVertex = false;
    const drawableCount = cubismModel.getDrawableCount();

    for (let drawableIndex = 0; drawableIndex < drawableCount; drawableIndex += 1) {
      if (
        cubismModel.getDrawableOpacity(drawableIndex) <= 0.001 ||
        !cubismModel.getDrawableDynamicFlagIsVisible(drawableIndex)
      ) {
        continue;
      }

      const vertexCount = cubismModel.getDrawableVertexCount(drawableIndex);
      const vertices = cubismModel.getDrawableVertices(drawableIndex);
      for (let vertexIndex = 0; vertexIndex < vertexCount; vertexIndex += 1) {
        const x = vertices[vertexIndex * 2];
        const y = vertices[vertexIndex * 2 + 1];
        if (!Number.isFinite(x) || !Number.isFinite(y)) {
          continue;
        }

        left = Math.min(left, x);
        right = Math.max(right, x);
        top = Math.min(top, y);
        bottom = Math.max(bottom, y);
        hasVisibleVertex = true;
      }
    }

    if (!hasVisibleVertex) {
      return null;
    }

    return { left, right, top, bottom };
  }

  private getAnchorViewPoint(
    projection: CubismMatrix44,
    actualViewport: CanvasViewportBounds
  ): ScreenPoint | null {
    const anchorViewportPoint = screenPointToViewportPoint(
      this.anchorScreenPoint,
      actualViewport
    );
    if (!anchorViewportPoint) {
      return null;
    }

    const deviceX = (anchorViewportPoint.x / actualViewport.width) * 2 - 1;
    const deviceY = 1 - (anchorViewportPoint.y / actualViewport.height) * 2;
    return {
      x: projection.invertTransformX(deviceX),
      y: projection.invertTransformY(deviceY)
    };
  }

  private resolveCurrentModelScreenBounds(
    projection: CubismMatrix44,
    matrix: CubismMatrix44,
    modelBounds: DrawableBounds,
    actualViewport: CanvasViewportBounds
  ): ModelScreenBounds | null {
    return resolveModelScreenBounds(
      modelBounds,
      {
        scaleX: matrix.getScaleX(),
        scaleY: matrix.getScaleY(),
        translateX: matrix.getTranslateX(),
        translateY: matrix.getTranslateY()
      },
      {
        scaleX: projection.getScaleX(),
        scaleY: projection.getScaleY(),
        translateX: projection.getTranslateX(),
        translateY: projection.getTranslateY()
      },
      actualViewport
    );
  }

  private lastVrmBusy = false;
  private maybeReportModelEnvelope(
    modelScreenBounds: ModelScreenBounds,
    placement: () => ModelScreenBounds | null,
    frameTimeMs: number
  ): void {
    if (!this.modelEnvelopeListener) {
      return;
    }

    const previous = this.lastReportedModelScreenBounds;
    const vrmBusy = this.avatar?.canTravel === false;
    const materiallyChanged =
      !previous || vrmBusy !== this.lastVrmBusy ||
      Math.abs(previous.left - modelScreenBounds.left) >= MODEL_ENVELOPE_REPORT_THRESHOLD_DIP ||
      Math.abs(previous.top - modelScreenBounds.top) >= MODEL_ENVELOPE_REPORT_THRESHOLD_DIP ||
      Math.abs(previous.right - modelScreenBounds.right) >= MODEL_ENVELOPE_REPORT_THRESHOLD_DIP ||
      Math.abs(previous.bottom - modelScreenBounds.bottom) >= MODEL_ENVELOPE_REPORT_THRESHOLD_DIP;
    const elapsedMs = frameTimeMs - this.lastModelEnvelopeReportedAtMs;
    if (
      (!materiallyChanged && elapsedMs < MODEL_ENVELOPE_HEARTBEAT_MS) ||
      (materiallyChanged && elapsedMs < MODEL_ENVELOPE_REPORT_INTERVAL_MS)
    ) {
      return;
    }

    this.lastVrmBusy = vrmBusy;
    this.lastReportedModelScreenBounds = { ...modelScreenBounds };
    this.lastModelEnvelopeReportedAtMs = frameTimeMs;
    this.modelEnvelopeListener({
      transformRevision: this.transformRevision,
      modelScreenBounds: { ...modelScreenBounds },
      vrmBusy,
      placementScreenBounds: placement() || { ...modelScreenBounds }
    });
  }

  private renderFrame(frameTimeMs: number): void {
    this.rafId = null;
    if (this.disposed) {
      return;
    }
    if (!this.shouldRenderFrame(frameTimeMs)) {
      this.scheduleNextFrame();
      return;
    }
    this.beforeFrameListener?.();
    this.recordRenderedFrame(frameTimeMs);
    if (this.avatar || !this.effectsEnabled || !this.getReadyModel()?.kuroIdle) this.effects?.update(null, null);

    if (this.avatar) {
      try {
        const view = getActualCanvasViewportBounds(this.canvas);
        if (view) {
          const frame = this.frame3D(this.avatar, frameTimeMs, view);
          this.latestModelScreenBounds = frame.visual;
          this.maybeReportModelEnvelope(frame.visual, () => frame.placement, frameTimeMs);
          if (this.debugOverlay.isEnabled()) this.debugOverlay.render(this.getInspectorSnapshot(), null);
        }
      } catch {
        this.avatar.dispose();
        this.avatar = null;
        this.canvas.style.opacity = "";
        this.lastReportedModelScreenBounds = this.latestModelScreenBounds = null;
        window.kuroPetElectron.reportAvatarLost();
        this.resumeLive2D();
      }
      this.scheduleNextFrame();
      return;
    }
    if (!this.subdelegate) {
      this.scheduleNextFrame();
      return;
    }
    LAppPal.updateTime();
    this.resizeIfNeeded();

    const gl = this.subdelegate.getGlManager().getGl();
    if (gl.isContextLost()) {
      console.warn("[pet-renderer] WebGL context lost; waiting for recovery.");
      this.scheduleNextFrame();
      return;
    }

    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.clearDepth(1.0);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    const readyModel = this.getReadyModel();

    if (readyModel?.getModel()) {
      CubismWebGLOffscreenManager.getInstance().beginFrameProcess(gl);
      const projection = new CubismMatrix44();
      const { width, height } = this.canvas;
      const actualViewportBounds = getActualCanvasViewportBounds(this.canvas);

      if (width > 0 && height > 0) {
        if (width < height) {
          projection.scale(1.0, width / height);
        } else {
          projection.scale(height / width, 1.0);
        }
      }

      if (!this.stablePlacementBounds) {
        const initialBounds = this.measureDrawableBounds(readyModel);
        if (initialBounds) {
          this.stablePlacementBounds = { ...initialBounds };
        }
      }

      const activity = this.activity;
      const automatic = !this.suspended && !this.speechEmotion && !this.pointerActive &&
        !this.anchorDrag && this.automaticExpressionEnabled();
      if (readyModel.kuroIdle) {
        if (readyModel.kuroIdle.life) readyModel.kuroIdle.life.automatic = this.idleEnabled;
        readyModel.kuroIdle.attention = automatic ? activity : "";
      }
      readyModel.update(activity === "idle" && automatic);

      let modelBounds: DrawableBounds | null = null;
      const matrix = readyModel.getModelMatrix();
      if (matrix && this.modelDescriptor) {
        matrix.loadIdentity();

        const anchorViewPoint = actualViewportBounds
          ? this.getAnchorViewPoint(projection, actualViewportBounds) || { x: 0, y: 0 }
          : { x: 0, y: 0 };
        const baseTargetHeight = Math.min(
          2.8,
          Math.max(0.85, this.modelDescriptor.sizeHint * 1.9)
        );
        // Model visual size is owned only by zoom. The viewport contributes
        // the view-unit-to-DIP conversion, so resizing the BrowserWindow does
        // not feed back into the character's on-screen scale.
        const targetHeight = actualViewportBounds
          ? resolveViewportInvariantTargetHeight(
              baseTargetHeight,
              this.zoomScale,
              actualViewportBounds.width,
              actualViewportBounds.height
            )
          : null;

        if (targetHeight) {
          matrix.setHeight(targetHeight);
        }

        modelBounds = this.getDynamicVisualBounds(readyModel, frameTimeMs);
        const placementBounds = this.stablePlacementBounds || modelBounds;
        const placementTranslation = placementBounds
          ? resolveStablePlacementTranslation(
              placementBounds,
              anchorViewPoint,
              matrix.getScaleX(),
              matrix.getScaleY()
            )
          : null;
        if (placementTranslation) {
          // Placement is permanently based on the model's first stable visible
          // pose. Motion/expression/outfit bounds may resize the transparent
          // host, but cannot redefine the character's feet or horizontal centre.
          matrix.translate(placementTranslation.x, placementTranslation.y);
        } else {
          matrix.centerX(anchorViewPoint.x);
          matrix.bottom(anchorViewPoint.y);
        }
      }

      if (matrix) {
        this.latestProjectionMatrix = projection.clone();
        this.latestModelMatrix = matrix.clone();
        this.latestModelBounds = modelBounds ? { ...modelBounds } : null;
        this.latestModelScreenBounds = modelBounds && actualViewportBounds
          ? this.resolveCurrentModelScreenBounds(
              projection,
              matrix,
              modelBounds,
              actualViewportBounds
            )
          : null;
        if (this.latestModelScreenBounds) {
          this.maybeReportModelEnvelope(this.latestModelScreenBounds, () =>
            this.stablePlacementBounds && actualViewportBounds
              ? this.resolveCurrentModelScreenBounds(projection, matrix, this.stablePlacementBounds, actualViewportBounds)
              : null, frameTimeMs);
        }
        this.hitTester.updateFrame(
          projection,
          readyModel.hasConfiguredHitAreas()
        );
      } else {
        this.hitTester.clear();
      }
      const overlayEnabled = this.debugOverlay.isEnabled();
      const overlayProjection = overlayEnabled ? new CubismMatrix44() : null;
      if (overlayProjection) {
        overlayProjection.setMatrix(projection.getArray());
      }
      const overlaySnapshot = overlayEnabled
        ? this.getInspectorSnapshot(
            readyModel,
            modelBounds,
            actualViewportBounds
          )
        : null;
      readyModel.draw(projection);
      if (readyModel.kuroIdle && this.effectsEnabled) {
        this.effects ??= new PetEffects(this.canvas);
        this.effects.update(readyModel.kuroIdle.effect(), this.latestModelScreenBounds);
      }

      CubismWebGLOffscreenManager.getInstance().endFrameProcess(gl);
      CubismWebGLOffscreenManager
        .getInstance()
        .releaseStaleRenderTextures(gl);

      if (overlaySnapshot && overlayProjection && matrix) {
        this.debugOverlay.render(overlaySnapshot, {
          projection: overlayProjection,
          modelMatrix: matrix
        });
      }
    } else {
      this.hitTester.clear();
      this.latestProjectionMatrix = null;
      this.latestModelMatrix = null;
      this.latestModelBounds = null;
      this.latestModelScreenBounds = null;
      if (this.debugOverlay.isEnabled()) {
        this.debugOverlay.render(this.getInspectorSnapshot(null, null), null);
      }
    }
    this.scheduleNextFrame();
  }
}
