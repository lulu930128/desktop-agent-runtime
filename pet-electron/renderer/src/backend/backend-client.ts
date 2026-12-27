import { PetLive2DRenderer } from "../live2d/pet-live2d-renderer";
import { llmVtuberAdapter } from "./adapters/llm-vtuber-adapter";
import { buildSpeechLipSyncEnvelope, downsampleFloat32 } from "./audio-utils";
import {
  mergeTextFragments,
  normalizeText
} from "./text-utils";
import type { BackendProtocolAdapter, KuroBackendEvent } from "./kuro-backend-events";
import type {
  BackendConfig,
  BackendImagePayload,
  MicrophoneControlAction,
  MicrophoneControlResult,
  RendererState,
  SpeechLipSyncEnvelope
} from "./types";

export class BackendClient {
  private presentation: { modelUrl: string; confUid: string; confName: string; scaleWidth: number } | null = null;
  private loadedModelUrl = '';

  public setPresentationModel(value: { modelUrl: string; confUid: string; confName: string; scaleWidth: number } | null): void {
    if (!value || !value.modelUrl.startsWith('kuro-model://local/')) return;
    if (this.presentation && (this.presentation.confUid !== value.confUid || this.presentation.modelUrl !== value.modelUrl)) {
      this.stopPreview();
      if (this.currentAudio || this.audioQueue.length) this.stopPlayback();
    }
    this.presentation = value;
    this.loadPresentationModel(value.modelUrl, value.scaleWidth);
  }

  private loadPresentationModel(url: string, scale: number): void {
    if (url === this.loadedModelUrl) return;
    this.renderer.loadModel(url, scale);
    this.loadedModelUrl = url;
    this.updateState({ currentModelUrl: url });
  }
  private config: BackendConfig;
  private socket: WebSocket | null;
  private renderer: PetLive2DRenderer;
  private protocolAdapter: BackendProtocolAdapter;
  private currentAudio: HTMLAudioElement | null;
  private volume = 50;
  private volumeRevision = 0;
  private previewAudio: HTMLAudioElement | null = null;
  private previewState = "idle";
  private previewTimeout: number | null = null;
  private conversationActive = false;

  public setPlaybackVolume(volume: number, revision: number): void {
    if (!Number.isInteger(volume) || volume < 0 || volume > 100 ||
        !Number.isSafeInteger(revision) || revision < this.volumeRevision) return;
    this.volume = volume;
    this.volumeRevision = revision;
    if (this.currentAudio) this.currentAudio.volume = volume / 100;
    if (this.previewAudio) this.previewAudio.volume = volume / 100;
  }

  public playbackStatusView() {
    return {
      volume: this.volume, revision: this.volumeRevision,
      audioVolume: (this.currentAudio ?? this.previewAudio)?.volume ?? null,
      preview: this.previewState, confUid: this.presentation?.confUid ?? "",
      busy: this.conversationActive || !!this.currentAudio || this.audioQueue.length > 0
    };
  }

  public stopPreview(state = "stopped"): void {
    const audio = this.previewAudio;
    if (!audio) return;
    this.previewAudio = null;
    this.stopSpeechLipSync(true);
    this.renderer.setSpeechEmotion?.(null);
    this.previewState = state;
    if (this.previewTimeout !== null) window.clearTimeout(this.previewTimeout);
    this.previewTimeout = null;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }

  // Samples never enter the conversation queue or its segment/turn receipts.
  public previewVoice(confUid: string, data: string, emotion?: string): string | null {
    if (!confUid || this.presentation?.confUid !== confUid) return "preview-unavailable";
    if (this.playbackStatusView().busy || this.previewAudio) return "preview-busy";
    const audio = new Audio(`data:audio/wav;base64,${data}`);
    this.previewAudio = audio;
    this.previewState = "starting";
    const finish = (state: string) => {
      if (this.previewAudio === audio) this.stopPreview(state);
    };
    audio.addEventListener("playing", () => {
      if (this.previewAudio !== audio) return;
      this.previewState = "playing";
      this.startAudioLipSync(audio, data);
      if (emotion) this.renderer.setSpeechEmotion?.(emotion);
    });
    audio.addEventListener("ended", () => finish("ended"));
    audio.addEventListener("error", () => finish("failed"));
    this.previewTimeout = window.setTimeout(() => finish("failed"), 15000);
    try {
      this.setPlaybackVolume(this.volume, this.volumeRevision);
      void audio.play().catch(() => finish("failed"));
    } catch { finish("failed"); }
    return this.previewAudio === audio ? null : "preview-unavailable";
  }

  private audioQueue: { data: string; segmentId?: number; emotion?: string }[];
  private endedSegments = new Set<number>();
  private stoppedRequest?: string;
  private readonly updateState: (patch: Partial<RendererState>) => void;
  private reconnectTimer: number | null;
  private reconnectAttempt: number;
  private shouldReconnect: boolean;
  private assistantTurnParts: string[];
  private assistantTurnText: string;
  private backendSynthComplete: boolean;
  private playbackCompleteSent: boolean;
  private playbackRequestId: string | undefined;
  private playbackStatus: "completed" | "failed" | "interrupted" = "completed";
  private playbackWatchdog: number | null = null;
  private micStream: MediaStream | null;
  private micAudioContext: AudioContext | null;
  private micSource: MediaStreamAudioSourceNode | null;
  private micProcessor: ScriptProcessorNode | null;
  private micSamples: number[];
  private micPaused: boolean;
  private cameraStream: MediaStream | null;
  private screenStream: MediaStream | null;
  private cameraVideo: HTMLVideoElement | null;
  private screenVideo: HTMLVideoElement | null;
  private speechAudioContext: AudioContext | null;
  private speechAnalyser: AnalyserNode | null;
  private speechSource: MediaElementAudioSourceNode | null;
  private speechData: Uint8Array<ArrayBuffer> | null;
  private speechEnvelope: SpeechLipSyncEnvelope | null;
  private lipSyncAudio: HTMLAudioElement | null = null;
  private lipSyncFrameId: number | null;
  private lipSyncTimerId: number | null;
  private lipSyncLevel: number;
  private speechFallbackStartedAt: number;

  private static presentationWsUrl(wsUrl: string): string {
    const value = String(wsUrl || "").trim();
    if (!value) return "";
    try {
      const url = new URL(value);
      url.searchParams.set("client_role", "pet-presentation");
      return url.toString();
    } catch {
      return value; // connect() reports invalid WebSocket URLs through the existing error path.
    }
  }

  public constructor(
    config: BackendConfig,
    renderer: PetLive2DRenderer,
    updateState: (patch: Partial<RendererState>) => void,
    protocolAdapter: BackendProtocolAdapter = llmVtuberAdapter
  ) {
    this.config = { ...config, wsUrl: BackendClient.presentationWsUrl(config.wsUrl) };
    this.renderer = renderer;
    this.protocolAdapter = protocolAdapter;
    this.socket = null;
    this.currentAudio = null;
    this.audioQueue = [];
    this.updateState = updateState;
    this.reconnectTimer = null;
    this.reconnectAttempt = 0;
    this.shouldReconnect = true;
    this.assistantTurnParts = [];
    this.assistantTurnText = "";
    this.backendSynthComplete = false;
    this.playbackCompleteSent = false;
    this.micStream = null;
    this.micAudioContext = null;
    this.micSource = null;
    this.micProcessor = null;
    this.micSamples = [];
    this.micPaused = false;
    this.cameraStream = null;
    this.screenStream = null;
    this.cameraVideo = null;
    this.screenVideo = null;
    this.speechAudioContext = null;
    this.speechAnalyser = null;
    this.speechSource = null;
    this.speechData = null;
    this.speechEnvelope = null;
    this.lipSyncFrameId = null;
    this.lipSyncTimerId = null;
    this.lipSyncLevel = 0;
    this.speechFallbackStartedAt = 0;
  }

  public connect(): void {
    this.clearReconnectTimer();
    this.conversationActive = false;
    this.stopAudioPlayback(true);
    this.resetPlaybackTurn();
    if (this.socket) {
      this.socket.close();
      this.socket = null;
    }
    this.updateState({
      wsConnected: false,
      aiState: "connecting",
      baseUrl: this.config.baseUrl,
      wsUrl: this.config.wsUrl
    });

    if (!this.config.wsUrl) {
      console.warn("[pet-renderer] Missing WebSocket URL, skipping connection.");
      this.updateState({
        aiState: "offline"
      });
      return;
    }

    console.info("[pet-renderer] Connecting to backend", this.config.wsUrl);

    let socket: WebSocket;
    try {
      socket = new WebSocket(this.config.wsUrl);
    } catch (error) {
      console.warn("[pet-renderer] Failed to create WebSocket", error);
      this.socket = null;
      this.updateState({
        wsConnected: false,
        aiState: "offline"
      });
      this.scheduleReconnect();
      return;
    }

    this.socket = socket;

    socket.addEventListener("open", () => {
      if (this.socket !== socket) {
        return;
      }
      this.reconnectAttempt = 0;
      console.info("[pet-renderer] Backend WebSocket connected");
      socket.send(
        JSON.stringify({ type: "request-init-config" })
      );
      this.updateState({
        wsConnected: true,
        aiState: "idle"
      });
    });

    socket.addEventListener("close", () => {
      if (this.socket !== socket) {
        return;
      }
      this.stopAudioPlayback(true);
      this.conversationActive = false;
      console.warn("[pet-renderer] Backend WebSocket closed");
      this.socket = null;
      this.updateState({
        wsConnected: false,
        aiState: "offline"
      });
      this.scheduleReconnect();
    });

    socket.addEventListener("error", () => {
      if (this.socket !== socket) {
        return;
      }
      console.warn("[pet-renderer] Backend WebSocket error");
      this.updateState({
        wsConnected: false,
        aiState: "offline"
      });
    });

    socket.addEventListener("message", (event) => {
      if (this.socket !== socket) {
        return;
      }
      try {
        const payload = JSON.parse(String(event.data || "{}"));
        this.handleMessage(payload);
      } catch (error) {
        console.warn("[pet-renderer] Failed to parse backend message", error);
      }
    });
  }

  public disconnect(): void {
    this.shouldReconnect = false;
    this.clearReconnectTimer();
    this.stopAudioPlayback(true);
    void this.stopMicrophoneCapture(false);
    this.stopMediaStream(this.cameraStream);
    this.stopMediaStream(this.screenStream);
    this.cameraStream = null;
    this.screenStream = null;
    this.removePreviewVideo(this.cameraVideo);
    this.removePreviewVideo(this.screenVideo);
    this.cameraVideo = null;
    this.screenVideo = null;
    void this.speechAudioContext?.close().catch(() => undefined);
    this.speechAudioContext = null;
    this.updateState({ cameraEnabled: false, screenEnabled: false });
    if (this.socket) {
      this.socket.close();
      this.socket = null;
    }
  }

  public applyConfig(baseUrl: string, wsUrl: string, reconnect = true): BackendConfig {
    this.config = {
      baseUrl: String(baseUrl || "").trim(),
      wsUrl: BackendClient.presentationWsUrl(wsUrl)
    };
    this.shouldReconnect = true;

    this.updateState({
      baseUrl: this.config.baseUrl,
      wsUrl: this.config.wsUrl
    });

    if (reconnect) {
      this.connect();
    }

    return { ...this.config };
  }


  public stopPlayback(): void {
    if (this.previewAudio) { this.stopPreview(); return; }
    this.conversationActive = false;
    this.stopAudioPlayback(true);
    if (this.playbackRequestId) {
      this.playbackStatus = "interrupted";
      this.stoppedRequest = this.playbackRequestId;
      this.sendPlaybackComplete();
    }
    this.updateState({ aiState: "interrupted" });
  }

  public async setMicrophoneEnabled(enabled: boolean): Promise<MicrophoneControlResult> {
    if (enabled) {
      return this.startMicrophoneCapture();
    }
    return await this.stopMicrophoneCapture(true);
  }

  public async controlMicrophone(action: MicrophoneControlAction): Promise<MicrophoneControlResult> {
    if (action === "start") return this.startMicrophoneCapture();
    if (action === "pause") return this.pauseMicrophoneCapture();
    if (action === "resume") return this.resumeMicrophoneCapture();
    if (action === "submit") return this.stopMicrophoneCapture(true);
    if (action === "cancel") return this.stopMicrophoneCapture(false);
    return { ok: false, error: "unsupported-microphone-action" };
  }

  public async setCameraEnabled(enabled: boolean): Promise<{ ok: boolean; error?: string }> {
    if (!enabled) {
      this.stopMediaStream(this.cameraStream);
      this.cameraStream = null;
      this.removePreviewVideo(this.cameraVideo);
      this.cameraVideo = null;
      this.updateState({ cameraEnabled: false });
      return { ok: true };
    }

    try {
      this.cameraStream = await navigator.mediaDevices.getUserMedia({
        video: true,
        audio: false
      });
      this.cameraVideo = await this.createPreviewVideo(this.cameraStream);
      this.updateState({ cameraEnabled: true });
      return { ok: true };
    } catch (error) {
      console.warn("[pet-renderer] Camera capture failed", error);
      this.updateState({ cameraEnabled: false });
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }

  public async setScreenEnabled(enabled: boolean): Promise<{ ok: boolean; error?: string }> {
    if (!enabled) {
      this.stopMediaStream(this.screenStream);
      this.screenStream = null;
      this.removePreviewVideo(this.screenVideo);
      this.screenVideo = null;
      this.updateState({ screenEnabled: false });
      return { ok: true };
    }

    try {
      const sourceId = await window.kuroPetElectron.getScreenCaptureSourceId();
      if (!sourceId) {
        throw new Error("screen-source-missing");
      }
      const constraints = {
        audio: false,
        video: {
          mandatory: {
            chromeMediaSource: "desktop",
            chromeMediaSourceId: sourceId,
            maxFrameRate: 2
          }
        }
      } as unknown as MediaStreamConstraints;
      this.screenStream = await navigator.mediaDevices.getUserMedia(constraints);
      this.screenVideo = await this.createPreviewVideo(this.screenStream);
      this.updateState({ screenEnabled: true });
      return { ok: true };
    } catch (error) {
      console.warn("[pet-renderer] Screen capture failed", error);
      this.updateState({ screenEnabled: false });
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }


  private sendPlaybackComplete(): void {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      return;
    }
    this.socket.send(
      JSON.stringify({ ...(this.protocolAdapter.createPlaybackCompleteMessage() as Record<string, unknown>), request_id: this.playbackRequestId, status: this.playbackStatus, ...(this.endedSegments.size ? { ended_segments: [...this.endedSegments] } : {}) })
    );
  }

  private stopAudioPlayback(clearQueue = false): void {
    this.stopPreview();
    if (this.playbackWatchdog !== null) window.clearTimeout(this.playbackWatchdog);
    this.playbackWatchdog = null;
    if (clearQueue) {
      this.audioQueue = [];
    }

    if (this.currentAudio) {
      this.renderer.setSpeechEmotion?.(null);
      this.currentAudio.pause();
      this.currentAudio.src = "";
      this.currentAudio = null;
    }
    this.stopSpeechLipSync(true);
  }

  private startAudioLipSync(audio: HTMLAudioElement, data: string): void {
    try {
      this.beginSpeechLipSync(audio, buildSpeechLipSyncEnvelope(data));
    } catch {
      console.warn("[pet-renderer] Lip sync unavailable; audio playback continues");
    }
  }

  private beginSpeechLipSync(
    audio: HTMLAudioElement,
    envelope: SpeechLipSyncEnvelope | null
  ): void {
    // Mouth motion follows the WAV envelope and media clock. It must never
    // reroute audible playback through a possibly suspended AudioContext.
    this.stopSpeechLipSync(false);
    this.lipSyncAudio = audio;
    this.speechEnvelope = envelope;
    this.startSpeechLipSyncFallback();
  }

  private startSpeechLipSyncFallback(): void {
    this.speechSource = null;
    this.speechAnalyser = null;
    this.speechData = null;
    this.lipSyncLevel = this.speechEnvelope ? 0 : 0.34;
    this.speechFallbackStartedAt = performance.now();
    this.renderer.setLipSyncValue(this.lipSyncLevel);
    this.scheduleSpeechLipSyncFrame();
  }

  private stopSpeechLipSync(resetMouth: boolean): void {
    this.lipSyncAudio = null;
    if (this.lipSyncFrameId !== null) {
      window.cancelAnimationFrame(this.lipSyncFrameId);
      this.lipSyncFrameId = null;
    }
    if (this.lipSyncTimerId !== null) {
      window.clearTimeout(this.lipSyncTimerId);
      this.lipSyncTimerId = null;
    }

    try {
      this.speechSource?.disconnect();
    } catch {
      // Ignore disconnect failures.
    }

    try {
      this.speechAnalyser?.disconnect();
    } catch {
      // Ignore disconnect failures.
    }

    this.speechSource = null;
    this.speechAnalyser = null;
    this.speechData = null;
    this.speechEnvelope = null;
    this.lipSyncLevel = 0;
    this.speechFallbackStartedAt = 0;

    if (resetMouth) {
      this.renderer.setLipSyncValue(0);
    }
  }

  private scheduleSpeechLipSyncFrame(): void {
    if (this.lipSyncFrameId !== null || this.lipSyncTimerId !== null) {
      return;
    }

    this.lipSyncTimerId = window.setTimeout(() => {
      this.lipSyncTimerId = null;
      this.lipSyncFrameId = window.requestAnimationFrame(() => {
        this.lipSyncFrameId = null;
        this.updateSpeechLipSync();
      });
    }, 33);
  }

  private getSpeechFallbackTarget(): number {
    const elapsed =
      this.lipSyncAudio?.currentTime ||
      Math.max(0, (performance.now() - this.speechFallbackStartedAt) / 1000);
    return Math.min(
      0.92,
      0.34 +
        0.34 * (0.5 + 0.5 * Math.sin(elapsed * 18.5)) +
        0.18 * (0.5 + 0.5 * Math.sin(elapsed * 31.0 + 0.7))
    );
  }

  private getSpeechEnvelopeTarget(): number | null {
    if (!this.lipSyncAudio || !this.speechEnvelope) {
      return null;
    }

    const { values, frameRate, duration } = this.speechEnvelope;
    if (!values.length || frameRate <= 0 || duration <= 0) {
      return null;
    }

    const playbackTime = Math.min(
      duration,
      Math.max(0, this.lipSyncAudio.currentTime || 0)
    );
    const exactIndex = playbackTime * frameRate;
    const lowerIndex = Math.min(values.length - 1, Math.floor(exactIndex));
    const upperIndex = Math.min(values.length - 1, lowerIndex + 1);
    const fraction = exactIndex - lowerIndex;
    const lowerValue = values[lowerIndex] || 0;
    const upperValue = values[upperIndex] || 0;
    return lowerValue + (upperValue - lowerValue) * fraction;
  }

  private updateSpeechLipSync(): void {
    if (!this.lipSyncAudio) {
      this.renderer.setLipSyncValue(0);
      return;
    }

    if (this.lipSyncAudio.ended) {
      this.lipSyncLevel *= 0.55;
      this.renderer.setLipSyncValue(this.lipSyncLevel);
      if (this.lipSyncLevel > 0.01) {
        this.scheduleSpeechLipSyncFrame();
      }
      return;
    }

    let target = this.lipSyncAudio.paused ? 0 : this.getSpeechEnvelopeTarget();

    if (target === null && this.speechAnalyser && this.speechData) {
      this.speechAnalyser.getByteTimeDomainData(this.speechData);
      let sumSquares = 0;
      for (const sample of this.speechData) {
        const centered = (sample - 128) / 128;
        sumSquares += centered * centered;
      }

      const rms = Math.sqrt(sumSquares / this.speechData.length);
      target = Math.min(1, Math.max(0, (rms - 0.006) * 26));
    }

    if (target === null) {
      target = this.lipSyncAudio.paused ? 0 : this.getSpeechFallbackTarget();
    }

    this.lipSyncLevel += (target - this.lipSyncLevel) * 0.58;
    this.renderer.setLipSyncValue(Math.min(1, Math.pow(this.lipSyncLevel, 0.78)));
    this.scheduleSpeechLipSyncFrame();
  }

  private stopMediaStream(stream: MediaStream | null): void {
    if (!stream) {
      return;
    }
    for (const track of stream.getTracks()) {
      try {
        track.stop();
      } catch {
        // Ignore media cleanup failures.
      }
    }
  }

  private removePreviewVideo(video: HTMLVideoElement | null): void {
    if (!video) {
      return;
    }
    video.pause();
    video.srcObject = null;
    video.remove();
  }

  private async createPreviewVideo(stream: MediaStream): Promise<HTMLVideoElement> {
    const video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.autoplay = true;
    video.style.display = "none";
    video.srcObject = stream;
    document.body.appendChild(video);

    await new Promise<void>((resolve) => {
      const done = () => resolve();
      if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
        resolve();
        return;
      }
      video.addEventListener("loadedmetadata", done, { once: true });
      window.setTimeout(done, 1000);
    });

    await video.play().catch(() => undefined);
    return video;
  }

  private captureVideoFrame(
    video: HTMLVideoElement | null,
    source: "camera" | "screen"
  ): BackendImagePayload | null {
    if (!video || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) {
      return null;
    }

    const rawWidth = video.videoWidth || 0;
    const rawHeight = video.videoHeight || 0;
    if (rawWidth <= 0 || rawHeight <= 0) {
      return null;
    }

    const maxEdge = source === "screen" ? 1280 : 768;
    const scale = Math.min(1, maxEdge / Math.max(rawWidth, rawHeight));
    const width = Math.max(1, Math.round(rawWidth * scale));
    const height = Math.max(1, Math.round(rawHeight * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context) {
      return null;
    }
    context.drawImage(video, 0, 0, width, height);
    return {
      source,
      data: canvas.toDataURL("image/jpeg", 0.72),
      mime_type: "image/jpeg"
    };
  }

  private async captureEnabledImages(): Promise<BackendImagePayload[]> {
    const images: BackendImagePayload[] = [];
    const cameraFrame = this.captureVideoFrame(this.cameraVideo, "camera");
    if (cameraFrame) {
      images.push(cameraFrame);
    }
    const screenFrame = this.captureVideoFrame(this.screenVideo, "screen");
    if (screenFrame) {
      images.push(screenFrame);
    }
    return images;
  }


  private async startMicrophoneCapture(): Promise<MicrophoneControlResult> {
    if (this.micStream) {
      if (this.micPaused) {
        return this.resumeMicrophoneCapture();
      }
      this.updateState({ micEnabled: true, micPaused: false });
      return { ok: true, micEnabled: true, micPaused: false };
    }

    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
      this.updateState({ micEnabled: false, micPaused: false });
      return { ok: false, error: "websocket-not-open" };
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true
        },
        video: false
      });
      const AudioContextCtor = window.AudioContext || (window as any).webkitAudioContext;
      const audioContext = new AudioContextCtor();
      const source = audioContext.createMediaStreamSource(stream);
      const processor = audioContext.createScriptProcessor(4096, 1, 1);
      const mute = audioContext.createGain();
      mute.gain.value = 0;

      this.micSamples = [];
      processor.onaudioprocess = (event) => {
        if (this.micPaused) {
          return;
        }
        const channel = event.inputBuffer.getChannelData(0);
        const samples = downsampleFloat32(channel, audioContext.sampleRate, 16000);
        if (this.micSamples.length + samples.length > 16000 * 60) {
          void this.pauseMicrophoneCapture();
          console.warn("[pet-renderer] Microphone limit reached; submit or cancel the capture.");
          return;
        }
        this.micSamples.push(...samples);
      };

      source.connect(processor);
      processor.connect(mute);
      mute.connect(audioContext.destination);

      this.micStream = stream;
      this.micAudioContext = audioContext;
      this.micSource = source;
      this.micProcessor = processor;
      this.micPaused = false;
      this.updateState({ micEnabled: true, micPaused: false, aiState: "listening" });
      return { ok: true, micEnabled: true, micPaused: false };
    } catch (error) {
      console.warn("[pet-renderer] Microphone capture failed", error);
      this.stopMicrophoneNodes();
      this.updateState({ micEnabled: false, micPaused: false });
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }

  private async pauseMicrophoneCapture(): Promise<MicrophoneControlResult> {
    if (!this.micStream || !this.micAudioContext) {
      return { ok: false, error: "microphone-not-active" };
    }
    if (this.micPaused) {
      return { ok: true, micEnabled: true, micPaused: true };
    }
    try {
      await this.micAudioContext.suspend();
      this.micPaused = true;
      this.updateState({ micEnabled: true, micPaused: true, aiState: "listening" });
      return { ok: true, micEnabled: true, micPaused: true };
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }

  private async resumeMicrophoneCapture(): Promise<MicrophoneControlResult> {
    if (!this.micStream || !this.micAudioContext) {
      return { ok: false, error: "microphone-not-active" };
    }
    if (!this.micPaused) {
      return { ok: true, micEnabled: true, micPaused: false };
    }
    try {
      await this.micAudioContext.resume();
      this.micPaused = false;
      this.updateState({ micEnabled: true, micPaused: false, aiState: "listening" });
      return { ok: true, micEnabled: true, micPaused: false };
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
  }

  private stopMicrophoneNodes(): void {
    try {
      this.micProcessor?.disconnect();
    } catch {
      // Ignore disconnect failures.
    }
    try {
      this.micSource?.disconnect();
    } catch {
      // Ignore disconnect failures.
    }
    this.stopMediaStream(this.micStream);
    void this.micAudioContext?.close().catch(() => undefined);
    this.micStream = null;
    this.micAudioContext = null;
    this.micSource = null;
    this.micProcessor = null;
    this.micPaused = false;
  }

  private async stopMicrophoneCapture(submit: boolean): Promise<MicrophoneControlResult> {
    const samples = this.micSamples;
    this.micSamples = [];
    this.stopMicrophoneNodes();
    this.updateState({ micEnabled: false, micPaused: false });
    if (!submit || samples.length === 0) {
      return { ok: true, micEnabled: false, micPaused: false,
        discarded: !submit, empty: submit && samples.length === 0 };
    }
    // Capture only. Qt decides whether to submit to its primary conversation.
    const pcm = new Uint8Array(samples.length * 2);
    const view = new DataView(pcm.buffer);
    samples.forEach((value, i) => view.setInt16(i * 2,
      Math.round(Math.max(-1, Math.min(1, value)) * 32767), true));
    let binary = "";
    for (let i = 0; i < pcm.length; i += 8192) {
      binary += String.fromCharCode(...pcm.subarray(i, i + 8192));
    }
    return { ok: true, micEnabled: false, micPaused: false,
      capture: { format: "pcm16le", sampleRate: 16000, data: btoa(binary) },
      images: await this.captureEnabledImages() };
  }

  public async captureInput(): Promise<{ ok: boolean; images: BackendImagePayload[] }> {
    return { ok: true, images: await this.captureEnabledImages() };
  }

  private resetPlaybackTurn(): void {
    this.playbackRequestId = undefined;
    this.endedSegments.clear();
    this.playbackStatus = "completed";
    this.audioQueue = [];
    this.backendSynthComplete = false;
    this.playbackCompleteSent = false;
  }

  private resetAssistantTurn(): void {
    this.assistantTurnParts = [];
    this.assistantTurnText = "";
  }

  private appendAssistantTextFragment(value: unknown): string {
    const fragment = normalizeText(value);
    if (!fragment) {
      return this.assistantTurnText;
    }

    if (this.assistantTurnText === fragment) {
      return this.assistantTurnText;
    }

    if (this.assistantTurnText && fragment.startsWith(this.assistantTurnText)) {
      this.assistantTurnParts = [fragment];
      this.assistantTurnText = fragment;
      return this.assistantTurnText;
    }

    if (this.assistantTurnText && this.assistantTurnText.includes(fragment)) {
      return this.assistantTurnText;
    }

    const lastPart = this.assistantTurnParts[this.assistantTurnParts.length - 1];
    if (lastPart === fragment) {
      return this.assistantTurnText;
    }

    this.assistantTurnParts.push(fragment);
    this.assistantTurnText = mergeTextFragments(this.assistantTurnParts);
    return this.assistantTurnText;
  }

  private setAssistantText(value: unknown): string {
    const text = normalizeText(value);
    if (!text) {
      return this.assistantTurnText;
    }

    if (text === "Connection established" || text === "Thinking...") {
      return this.assistantTurnText;
    }

    if (!this.assistantTurnText || text.startsWith(this.assistantTurnText)) {
      this.assistantTurnParts = [text];
      this.assistantTurnText = text;
      return this.assistantTurnText;
    }

    if (this.assistantTurnText.includes(text)) {
      return this.assistantTurnText;
    }

    return this.appendAssistantTextFragment(text);
  }

  private playAudioPayload(audioBase64: string | null, segmentId?: number, emotion?: string): void {
    if (!audioBase64) {
      this.maybeNotifyPlaybackComplete();
      return;
    }

    this.stopPreview();
    this.audioQueue.push({data: audioBase64, segmentId, emotion});
    this.playbackCompleteSent = false;
    this.updateState({
      aiState: "speaking"
    });
    this.playNextQueuedAudio();
  }

  private playNextQueuedAudio(): void {
    if (this.currentAudio) {
      return;
    }

    const item = this.audioQueue.shift();
    if (!item) {
      this.maybeNotifyPlaybackComplete();
      return;
    }

    const requestId = this.playbackRequestId;
    const audioBase64 = item.data;
    const audio = new Audio(`data:audio/wav;base64,${audioBase64}`);
    this.currentAudio = audio;
    this.startAudioLipSync(audio, audioBase64);
    this.updateState({ aiState: "speaking" });
    const reportSegment = (phase: "playing" | "ended" | "failed") => {
      if (item.segmentId !== undefined && this.socket?.readyState === WebSocket.OPEN) {
        this.socket.send(JSON.stringify({ type: "audio-play-start", request_id: requestId, segment_id: item.segmentId, phase }));
      }
    };
    let settled = false;
    const finishPlayback = (failed = false) => {
      if (settled || this.currentAudio !== audio || requestId !== this.playbackRequestId) return;
      settled = true;
      if (this.playbackWatchdog !== null) window.clearTimeout(this.playbackWatchdog);
      this.playbackWatchdog = null;
      if (failed) this.playbackStatus = "failed";
      else if (item.segmentId !== undefined) this.endedSegments.add(item.segmentId);
      reportSegment(failed ? "failed" : "ended");
      console.info("[speech-timing] " + JSON.stringify({event: failed ? "electron_failed" : "electron_ended", request_id: requestId, segment_id: item.segmentId}));
      this.currentAudio = null;
      audio.pause();
      this.renderer.setSpeechEmotion?.(null);
      this.stopSpeechLipSync(true);
      this.playNextQueuedAudio();
    };
    let lastTime = -1;
    const armWatchdog = () => {
      if (settled || this.currentAudio !== audio || requestId !== this.playbackRequestId) return;
      if (audio.currentTime === lastTime) return;
      lastTime = audio.currentTime;
      if (this.playbackWatchdog !== null) window.clearTimeout(this.playbackWatchdog);
      this.playbackWatchdog = window.setTimeout(() => finishPlayback(true), 15000);
    };
    audio.addEventListener("ended", () => finishPlayback());
    audio.addEventListener("timeupdate", armWatchdog);
    audio.addEventListener("playing", () => {
      if (settled || this.currentAudio !== audio || requestId !== this.playbackRequestId) return;
      this.renderer.setSpeechEmotion?.(item.emotion ?? null, requestId);
      reportSegment("playing");
      console.info("[speech-timing] " + JSON.stringify({event: "electron_playing", at_ms: Date.now(), request_id: requestId, segment_id: item.segmentId}));
      this.scheduleSpeechLipSyncFrame();
    });
    audio.addEventListener("error", () => finishPlayback(true));
    armWatchdog();
    try {
      this.setPlaybackVolume(this.volume, this.volumeRevision);
      void audio.play().catch(() => finishPlayback(true));
    } catch {
      finishPlayback(true);
    }
  }

  private markBackendSynthComplete(): void {
    this.backendSynthComplete = true;
    this.maybeNotifyPlaybackComplete();
  }

  private maybeNotifyPlaybackComplete(): void {
    if (this.currentAudio || this.audioQueue.length > 0) {
      return;
    }

    this.updateState({
      aiState: "idle"
    });

    if (!this.backendSynthComplete || this.playbackCompleteSent) {
      return;
    }

    this.playbackCompleteSent = true;
    const requestId = this.playbackRequestId;
    window.setTimeout(() => {
      if (requestId !== this.playbackRequestId || this.currentAudio || this.audioQueue.length > 0 || !this.backendSynthComplete || !this.playbackCompleteSent) {
        return;
      }
      this.sendPlaybackComplete();
    }, 50);
  }

  private handleMessage(payload: Record<string, any>): void {
    // Reject a foreign cue before mutating turn state or enqueueing audio.
    if (payload.actor && payload.actor !== this.presentation?.confUid) return;
    if (payload.type === "pet-activity") {
      if (this.presentation?.confUid && payload.actor === this.presentation.confUid &&
          typeof payload.activity === "string") this.renderer.workActivity(payload.activity);
      return;
    }
    if (payload.type === "set-model-and-conf" && this.presentation && payload.conf_uid !== this.presentation.confUid) return;
    if (payload.request_id && payload.request_id === this.stoppedRequest) {
      if (payload.type === "backend-synth-complete") this.sendPlaybackComplete();
      return;
    }
    if (payload.type === "control" && payload.text !== "conversation-chain-start" && payload.request_id &&
        this.playbackRequestId && payload.request_id !== this.playbackRequestId) return;
    if (typeof payload.request_id === "string" && payload.type !== "control") {
      if (this.playbackRequestId && this.playbackRequestId !== payload.request_id) return;
      this.playbackRequestId = payload.request_id;
    }
    const events = this.protocolAdapter.toKuroEvents(payload, {
      baseUrl: this.config.baseUrl
    });

    for (const event of events) {
      this.handleKuroEvent(event);
      if (event.type === "conversation-start") this.playbackRequestId = payload.request_id;
    }
  }

  private handleKuroEvent(event: KuroBackendEvent): void {
    if (event.type === "model-load") {
      console.info("[pet-renderer] Loading model", {
        modelUrl: event.modelUrl,
        scaleWidth: event.scaleWidth
      });
      this.stopPreview();
      const local = this.presentation?.confUid === event.confUid ? this.presentation : null;
      // The Launcher catalog owns presentation assets. A conversation handshake
      // cannot switch the shell back to assets hosted by the LLM service.
      if (local) this.loadPresentationModel(local.modelUrl, local.scaleWidth);
      this.updateState({
        confName: event.confName,
        confUid: event.confUid
      });
    } else if (event.type === "speech-status") {
      this.updateState({ speechStatus: event.status });
    } else if (event.type === "assistant-audio") {
      if (event.speechStatus) this.updateState({ speechStatus: event.speechStatus });
      if (event.displayText) {
        const assistantText = event.appendDisplay
          ? (this.assistantTurnText += event.displayText)
          : this.appendAssistantTextFragment(event.displayText);
        this.updateState({
          latestAssistantText: assistantText,
          aiState: event.audioBase64 ? "speaking" : "idle"
        });
      }
      const matchesActor = !event.actor || event.actor === this.presentation?.confUid;
      if (matchesActor && event.displayText) this.renderer.motionText?.(event.displayText);
      this.playAudioPayload(event.audioBase64, event.segmentId, matchesActor ? event.emotion : undefined);
    } else if (event.type === "synth-complete") {
      this.markBackendSynthComplete();
    } else if (event.type === "conversation-start") {
      this.conversationActive = true;
      this.stopAudioPlayback(true);
      this.resetPlaybackTurn();
      this.resetAssistantTurn();
      this.updateState({ latestAssistantText: "", aiState: "thinking" });
    } else if (event.type === "conversation-end") {
      this.conversationActive = false;
      this.updateState({
        aiState: this.currentAudio || this.audioQueue.length > 0 ? "speaking" : "idle"
      });
    } else if (event.type === "interrupt") {
      this.conversationActive = false;
      this.playbackStatus = "interrupted";
      this.stoppedRequest = this.playbackRequestId;
      this.sendPlaybackComplete();
      this.stopAudioPlayback(true);
      this.resetPlaybackTurn();
      this.updateState({ aiState: "interrupted" });
    } else if (event.type === "audio-play-start") {
      this.updateState({ aiState: "speaking" });
    } else if (event.type === "assistant-text") {
      this.renderer.motionText?.(event.text);
      const text = this.setAssistantText(event.text);
      if (text) {
        this.updateState({ latestAssistantText: text });
      }
    }
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (!this.shouldReconnect) {
      return;
    }
    this.clearReconnectTimer();
    const delayMs = Math.min(8000, 1000 + this.reconnectAttempt * 1000);
    this.reconnectAttempt += 1;
    console.info("[pet-renderer] Scheduling reconnect", {
      attempt: this.reconnectAttempt,
      delayMs
    });
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delayMs);
  }
}
