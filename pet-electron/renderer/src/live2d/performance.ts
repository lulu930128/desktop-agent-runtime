import type { CubismModel } from "@framework/model/cubismmodel";

const emotions = new Set(["joy", "smirk", "sadness", "anger", "fear", "surprise", "disgust"]);

type Binding = {
  index: number;
  min: number;
  max: number;
  rest: number;
};

type Pose = Map<number, number>;
type Track = [number, number][];
type Axis = Binding & { close: boolean };
type Gesture = { name: string; tracks: Map<Axis, Track> };

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

// Targets are signed fractions of the travel from rest to the model's own limits.
export function compilePoses(profile: unknown, modelFile: string, parameters: Map<string, Binding>) {
  if (!record(profile) || profile.version !== 1 || profile.model !== modelFile ||
      !record(profile.bindings) || !record(profile.expressions)) {
    throw new Error("Invalid performance profile or model mismatch");
  }
  const controls = new Map<string, Binding>();
  for (const [control, id] of Object.entries(profile.bindings)) {
    const binding = typeof id === "string" && parameters.get(id);
    if (!binding) throw new Error("Missing or reserved parameter for " + control);
    controls.set(control, binding);
  }
  const poses = new Map<string, Pose>();
  for (const [emotion, values] of Object.entries(profile.expressions)) {
    if (!emotions.has(emotion) || !record(values)) throw new Error("Invalid expression");
    const pose: Pose = new Map();
    for (const [control, amount] of Object.entries(values)) {
      const binding = controls.get(control);
      if (!binding || pose.has(binding.index) || typeof amount !== "number" ||
          !Number.isFinite(amount) || Math.abs(amount) > 1) {
        throw new Error("Invalid target for " + control);
      }
      const limit = amount < 0 ? binding.min : binding.max;
      pose.set(binding.index, binding.rest + Math.abs(amount) * (limit - binding.rest));
    }
    if (!pose.size) throw new Error("Empty expression");
    poses.set(emotion, pose);
  }
  if (!poses.size) throw new Error("Empty performance profile");
  return poses;
}

export function compileGestures(raw: unknown, parameters: Map<string, Binding>, blink: Set<string>) {
  const cues = new Map<string, Gesture>();
  if (raw === undefined) return cues;
  if (!record(raw) || !record(raw.axes) || !record(raw.cues)) throw new Error("Invalid gestures");
  const axes = new Map<string, Axis>();
  const used = new Set<number>();
  for (const [key, id] of Object.entries(raw.axes)) {
    const axis = typeof id === "string" ? parameters.get(id) : undefined;
    const close = key === "closeLeft" || key === "closeRight";
    if (!axis || used.has(axis.index) || close !== blink.has(String(id)) ||
        (!close && !["yaw", "pitch", "roll", "lookX", "lookY"].includes(key))) {
      throw new Error("Invalid gesture axis " + key);
    }
    used.add(axis.index);
    axes.set(key, { ...axis, close });
  }
  for (const [event, cue] of Object.entries(raw.cues)) {
    if ((!emotions.has(event) && !["neutral", "listening", "thinking"].includes(event)) ||
        !record(cue) || typeof cue.name !== "string" || !cue.name || !record(cue.tracks)) {
      throw new Error("Invalid gesture " + event);
    }
    const tracks = new Map<Axis, Track>();
    for (const [key, points] of Object.entries(cue.tracks)) {
      const axis = axes.get(key);
      if (!axis || !Array.isArray(points) || !points.length) throw new Error("Invalid track " + key);
      let previous = 0;
      const track: Track = [];
      for (const point of points) {
        if (!Array.isArray(point) || point.length !== 2) throw new Error("Invalid keyframe");
        const [ms, amount] = point;
        if (!Number.isFinite(ms) || ms <= previous || !Number.isFinite(amount) ||
            Math.abs(amount) > 1 || (axis.close && amount < 0)) throw new Error("Invalid keyframe range");
        track.push([ms, amount]);
        previous = ms;
      }
      tracks.set(axis, track);
    }
    if (!tracks.size) throw new Error("Empty gesture");
    cues.set(event, { name: cue.name, tracks });
  }
  return cues;
}

function sample(track: Track, elapsed: number): number {
  let start = 0, value = 0;
  for (const [end, target] of track) {
    if (elapsed < end) {
      const t = Math.max(0, elapsed - start) / (end - start);
      return value + (target - value) * t * t * (3 - 2 * t);
    }
    start = end;
    value = target;
  }
  return value;
}

export class ModelPerformance {
  private status: "loading" | "ready" | "missing" | "invalid" = "loading";
  private poses = new Map<string, Pose>();
  private emotion: string | null = null;
  private readonly weights = new Map<number, number>();
  private lastMixMs = 0;
  private readonly targets: Pose = new Map();
  private gestures = new Map<string, Gesture>();
  private activity: string | null = null;
  private cue: string | null = null;
  private started = 0;
  private lastSpeech?: { requestId: string; emotion: string; started: number };
  private readonly offsets = new Map<Axis, number>();
  private readonly residual = new Map<Axis, number>();
  private changed = 0;

  async load(modelUrl: string, model: CubismModel, lips: Set<string>, blink: Set<string>): Promise<void> {
    try {
      const url = new URL(modelUrl);
      const file = decodeURIComponent(url.pathname.split("/").pop()!);
      const parameters = new Map<string, Binding>();
      for (let index = 0; index < model.getParameterCount(); index++) {
        const id = model.getParameterId(index).getString();
        if (!lips.has(id)) {
          parameters.set(id, {
            index, min: model.getParameterMinimumValue(index),
            max: model.getParameterMaximumValue(index), rest: model.getParameterDefaultValue(index)
          });
        }
      }
      const response = await fetch(new URL("performance.json", url), { cache: "no-store" });
      if (response.status === 404) {
        this.status = "missing";
        return;
      }
      if (!response.ok) throw new Error("Profile read failed");
      const profile = await response.json();
      const face = new Map(parameters);
      for (const id of blink) face.delete(id);
      this.poses = compilePoses(profile, file, face);
      for (const id of Object.values(profile.bindings)) parameters.delete(String(id));
      this.gestures = compileGestures(profile.gestures, parameters, blink);
      this.status = "ready";
    } catch (error) {
      this.poses.clear();
      this.status = "invalid";
      console.warn("[pet-renderer] Performance unavailable", error);
    }
  }

  setEmotion(emotion: string | null, now = performance.now(), requestId?: string): void {
    const next = emotion && (emotions.has(emotion) || emotion === "neutral") ? emotion : null;
    if (this.emotion !== next) this.lastMixMs = now;
    this.emotion = next;
    const prior = this.lastSpeech;
    const start = requestId && prior?.requestId === requestId && prior.emotion === next
      ? prior.started : now;
    if (next) this.lastSpeech = requestId ? { requestId, emotion: next, started: start } : undefined;
    this.selectCue(next ?? this.activity, now, start);
  }

  setActivity(state: string, now = performance.now()): void {
    this.activity = state === "thinking" || state === "listening" ? state : null;
    if (!this.emotion) this.selectCue(this.activity, now, now);
  }

  private selectCue(cue: string | null, now: number, start: number): void {
    if (cue === this.cue) return;
    this.cue = cue;
    this.changed = now;
    this.started = start;
    this.residual.clear();
    this.offsets.forEach((amount, axis) => this.residual.set(axis, amount));
  }

  reset(): void {
    this.emotion = null;
    this.activity = this.cue = null;
    this.lastSpeech = undefined;
    this.offsets.clear();
    this.residual.clear();
    this.weights.clear();
    this.targets.clear();
  }

  // Run after natural blink and look, before physics. Never reopen a closing eyelid.
  applyGesture(model: CubismModel, now = performance.now()): void {
    const gesture = this.gestures.get(this.cue ?? "");
    if (!gesture && !this.offsets.size) return;
    const fade = Math.exp(-Math.max(0, now - this.changed) / 105);
    this.offsets.clear();
    if (fade < 0.001) this.residual.clear();
    this.residual.forEach((amount, axis) => this.offsets.set(axis, amount * fade));
    gesture?.tracks.forEach((track, axis) => {
      const target = sample(track, now - this.started);
      const mix = this.residual.has(axis) || this.started < this.changed ? 1 - fade : 1;
      this.offsets.set(axis, (this.offsets.get(axis) ?? 0) + target * mix);
    });
    for (const [axis, amount] of this.offsets) {
      if (Math.abs(amount) < 0.001) {
        this.offsets.delete(axis);
        continue;
      }
      const base = model.getParameterValueByIndex(axis.index);
      const delta = axis.close ? axis.min - base :
        (amount < 0 ? axis.min : axis.max) - axis.rest;
      const value = base + Math.abs(amount) * delta;
      model.setParameterValueByIndex(axis.index, Math.max(axis.min, Math.min(axis.max, value)));
    }
  }

  // Mix over this frame's pose. Never write speech into saved Cubism state.
  apply(model: CubismModel, now = performance.now()): void {
    const pose = this.poses.get(this.emotion ?? "");
    if (!pose && !this.targets.size) return;
    // Cubism clamps the physics delta. Speech follows elapsed time even at low FPS.
    const blend = 1 - Math.exp(-Math.max(0, now - this.lastMixMs) / 90);
    this.lastMixMs = now;
    pose?.forEach((target, index) => {
      const previous = this.targets.get(index) ?? target;
      this.targets.set(index, previous + (target - previous) * blend);
    });
    for (const [index, target] of this.targets) {
      const weight = this.weights.get(index) ?? 0;
      const next = weight + ((pose?.has(index) ? 1 : 0) - weight) * blend;
      if (next < 0.002 && !pose?.has(index)) {
        this.weights.delete(index);
        this.targets.delete(index);
        continue;
      }
      this.weights.set(index, next);
      model.setParameterValueByIndex(index, target, next);
    }
  }

  snapshot() {
    return {
      status: this.status,
      expressions: Array.from(this.poses.keys()),
      emotion: this.poses.has(this.emotion ?? "") || this.gestures.has(this.emotion ?? "") ? this.emotion : null,
      gestures: Array.from(this.gestures.keys()),
      gesture: this.gestures.get(this.cue ?? "")?.name ?? null,
      activeParameters: this.weights.size + this.offsets.size
    };
  }
}
