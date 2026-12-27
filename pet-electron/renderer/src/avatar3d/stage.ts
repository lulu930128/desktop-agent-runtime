import {
  Box3, DirectionalLight, HemisphereLight, Mesh, OrthographicCamera, Scene, Vector3, WebGLRenderer
} from "three";
import type { CanvasViewportBounds, ScreenPoint } from "../geometry/pet-viewport-geometry";
import type { ModelScreenBounds } from "../live2d/model-screen-geometry";
import { createRig, emotionName, type AvatarKind, type AvatarPose, type AvatarRig } from "./rig";

type Frame = {
  time: number;
  anchor: ScreenPoint;
  viewport: CanvasViewportBounds;
  zoom: number;
  expression: string;
  speech: string | null;
  lip: number;
  activity: string;
  automatic?: boolean;
  walking?: boolean;
  workArea?: CanvasViewportBounds;
  contact?: AvatarPose["contact"];
};

const HIT_ALPHA = 20;
const clamp = (n: number) => Math.max(-1, Math.min(1, n));
const size = (box: Box3) => box.getSize(new Vector3());
const pose = (): AvatarPose => ({
  time: 0, delta: 0, jaw: 0, blink: 0, gesture: 0, lookX: 0, lookY: 0,
  emotion: "neutral", activity: "idle"
});

export class AvatarStage {
  readonly canvas: HTMLCanvasElement;
  private readonly scene = new Scene();
  private readonly camera = new OrthographicCamera();
  private readonly pixel = new Uint8Array(4);
  private readonly rest = new Box3();
  private readonly dynamic = new Box3();
  private readonly state = pose();
  private readonly renderer: WebGLRenderer;
  private time = 0;
  private nextMeasure = 0;
  private gestureAt = -Infinity;
  private target = { x: 0, y: 0 };
  private peer?: { side: number; until: number };
  private failed = false;
  private disposed = false;
  private metersPerDip = 1;
  private height = 0;
  private readonly origin = new Vector3();
  private radius = 1;
  private heading = 0;
  private yaw = 0;
  private bounds: ModelScreenBounds | null = null;
  private vertices = 0;
  private lastX?: number;
  private cursor?: ScreenPoint;
  private lastPlane = 0;
  private readonly sample = new Vector3();

  static async prepare(kind: AvatarKind, bytes: Uint8Array | null) {
    const rig = await createRig(kind, bytes);
    let stage: AvatarStage | null = null;
    try {
      try {
        stage = new AvatarStage(rig);
      } catch {
        throw new Error("avatar-gpu");
      }
      stage.validate();
      return stage;
    } catch (error) {
      if (stage) stage.dispose();
      else rig.dispose();
      throw error;
    }
  }

  private constructor(private readonly rig: AvatarRig) {
    this.canvas = document.createElement("canvas");
    this.canvas.className = "avatar-stage";
    this.canvas.setAttribute("aria-hidden", "true");
    // Alpha picking uses the final composited pixel. It also handles cut-out
    // hair, translucent glasses and skinned vertices without a duplicate rig.
    this.renderer = new WebGLRenderer({
      canvas: this.canvas, alpha: true, antialias: true, preserveDrawingBuffer: true,
      powerPreference: "low-power"
    });
    this.renderer.setClearColor(0, 0);
    this.renderer.debug.onShaderError = () => { this.failed = true; };
    const sky = new HemisphereLight(0xf2fbff, 0xffd5c0, 1.62);
    const key = new DirectionalLight(0xfff3df, 2.22);
    key.position.set(-2.1, 3, 3.2);
    const rim = new DirectionalLight(0x8ee6ff, 2.5);
    rim.position.set(2, 2, -3);
    this.scene.add(sky, key, rim, rig.model);
  }

  private validate() {
    this.rig.model.traverse(object => {
      const mesh = object as Mesh;
      if (mesh.isMesh) {
        this.vertices += mesh.geometry.getAttribute("position")?.count || 0;
        if (this.rig.kind === "vrm") mesh.frustumCulled = false;
      }
    });
    if (!this.vertices || this.vertices > 2_000_000) throw new Error("invalid-avatar-mesh");
    this.rig.update(this.state);
    this.rig.model.updateMatrixWorld(true);
    this.rest.setFromObject(this.rig.model, true);
    this.dynamic.copy(this.rest);
    const extent = size(this.rest);
    const distance = Math.max(extent.x, extent.y, extent.z);
    if (!Number.isFinite(distance) || distance > 1e8 || extent.y < 1e-7 || extent.x < 1e-7) {
      throw new Error("invalid-avatar-bounds");
    }
    this.rest.getCenter(this.origin);
    this.origin.y = this.rest.min.y;
    this.radius = 3 * distance;
    this.camera.near = distance * .001;
    this.camera.far = distance * 12;
    // Validate an actual lit frame, even if the old desktop anchor is offscreen.
    this.project({ x: 0, y: 0, width: 192, height: 192 }, { x: 96, y: 187 }, 182 / 600, 1);
    this.renderer.render(this.scene, this.camera);
    const gl = this.renderer.getContext();
    const pixels = new Uint8Array(192 * 192 * 4);
    gl.readPixels(0, 0, 192, 192, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    if (this.failed || gl.isContextLost()) throw new Error("avatar-gpu");
    // A model needs a usable target for the native context menu.
    if (!pixels.some((n, i) => i % 4 === 3 && n >= HIT_ALPHA)) {
      throw new Error("empty-avatar");
    }
  }

  private project(view: CanvasViewportBounds, anchor: ScreenPoint, zoom: number, dpr: number) {
    const { width, height } = view;
    const ratio = Math.min(dpr, 4096 / width, 4096 / height, Math.sqrt(8_000_000 / (width * height)));
    const w = Math.max(1, Math.round(width * ratio));
    const h = Math.max(1, Math.round(height * ratio));
    if (this.canvas.width !== w || this.canvas.height !== h) this.renderer.setSize(w, h, false);
    // Keep physical on-screen size fixed across surface expansion, shrink and
    // monitor/DPI changes. The rest pose owns the center line and foot plane.
    const extent = size(this.rest);
    // Orbit the camera, never the skeleton or the launcher's screen anchor.
    const idle = this.rig.kind === "glb" && !this.rig.features.clips ?
      .028 * Math.sin(this.state.time * 1.5) - .1 * this.state.lookX : 0;
    this.yaw = this.heading * Math.PI / 180 + idle;
    this.camera.position.set(
      this.origin.x + this.radius * Math.sin(this.yaw),
      this.origin.y,
      this.origin.z + this.radius * Math.cos(this.yaw)
    );
    this.camera.lookAt(this.origin);
    const units = this.metersPerDip = Math.max(extent.x, extent.y, extent.z) / (600 * zoom);
    this.height = extent.y / units;
    this.camera.left = (view.x - anchor.x) * units;
    this.camera.right = this.camera.left + width * units;
    this.camera.top = (anchor.y - view.y) * units;
    this.camera.bottom = this.camera.top - height * units;
    this.camera.updateProjectionMatrix();
  }

  private envelope(box: Box3, anchor: ScreenPoint): ModelScreenBounds {
    const unit = this.metersPerDip;
    const dx = Math.cos(this.yaw), dz = -Math.sin(this.yaw);
    const center = ((box.min.x + box.max.x) / 2 - this.origin.x) * dx +
      ((box.min.z + box.max.z) / 2 - this.origin.z) * dz;
    const width = (Math.abs(dx) * (box.max.x - box.min.x) + Math.abs(dz) * (box.max.z - box.min.z)) / unit;
    const left = anchor.x + center / unit - width / 2;
    const top = anchor.y - (box.max.y - this.origin.y) / unit;
    const height = (box.max.y - box.min.y) / unit;
    return { left, top, right: left + width, bottom: top + height, width, height };
  }

  private measurePose() {
    if (this.vertices <= 64000) {
      this.dynamic.setFromObject(this.rig.model, true);
      return;
    }
    // A full CPU skinning pass can stall audio and input on dense avatars.
    // Sample only posed vertices so a lying avatar can have a low silhouette.
    // Pointer picking still reads the rendered alpha, never this estimate.
    this.dynamic.makeEmpty();
    const step = Math.ceil(this.vertices / 12000);
    this.rig.model.traverseVisible(object => {
      const mesh = object as Mesh;
      if (!mesh.isMesh) return;
      const points = mesh.geometry.getAttribute("position");
      for (let i = 0; i < points.count; i += step) {
        mesh.getVertexPosition(i, this.sample);
        this.dynamic.expandByPoint(this.sample.applyMatrix4(mesh.matrixWorld));
      }
    });
  }

  frame(frame: Frame) {
    const { time, viewport, zoom, anchor, speech, activity, expression, lip } = frame;
    if (this.disposed || this.renderer.getContext().isContextLost()) throw new Error("avatar-context");
    this.project(viewport, anchor, zoom, window.devicePixelRatio || 1);
    const p = this.state;
    p.delta = this.time > 0 ? Math.min(.066, Math.max(0, (time - this.time) / 1000)) : 0;
    this.time = time;
    p.time += p.delta;
    const follow = 1 - Math.exp(-p.delta * 8);
    const thinking = activity === "thinking";
    const focus = activity === "listening" || activity === "preparing" || activity === "speaking";
    const weight = thinking ? .15 : focus ? .35 : 1;
    if (this.peer && (time >= this.peer.until || activity !== "idle" || !frame.automatic || frame.walking)) {
      this.peer = undefined;
    }
    const x = this.peer ? this.peer.side * .62 : this.target.x * weight + (thinking ? .32 : 0);
    const y = this.target.y * weight + (thinking ? .24 : activity === "preparing" ? .1 : 0);
    p.lookX += (x * Math.cos(this.yaw) - p.lookX) * follow;
    p.lookY += (y - p.lookY) * follow;
    p.jaw += (Math.max(0, clamp(lip || 0)) - p.jaw) * (1 - Math.exp(-p.delta * 24));
    p.emotion = emotionName(expression && expression !== "neutral" ? expression : speech || "neutral");
    p.activity = activity;
    const beat = p.time % 8.9;
    const near = Math.min(Math.abs(beat - 2.7), Math.abs(beat - 6.65), Math.abs(beat - 6.98));
    p.blink = Math.max(0, 1 - near / .102);
    const progress = (p.time - this.gestureAt) / 1.25;
    p.gesture = progress >= 0 && progress < 1 ? Math.sin(Math.PI * progress) : 0;
    p.automatic = !!frame.automatic && !frame.walking;
    p.walking = frame.walking;
    p.contact = frame.contact;
    if (!p.contact && this.cursor && this.rig.motion) {
      const dx = (this.cursor.x-anchor.x)*this.metersPerDip;
      const y = (anchor.y-this.cursor.y)*this.metersPerDip+this.origin.y;
      const point = this.rig.motion.contactOnPlane(dx+this.origin.x*Math.cos(this.yaw)-this.origin.z*Math.sin(this.yaw),y,this.yaw);
      if (Math.abs(point.x)<.53 && Math.abs(point.y-.26)<.4 && point.z>0) p.contact = point;
    }
    p.yaw = this.yaw;
    const travel = (anchor.x - (this.lastX ?? anchor.x)) * this.metersPerDip;
    p.shift = frame.walking && Math.abs(travel)<.16*this.height*this.metersPerDip ? travel : 0;
    this.lastX = anchor.x;
    this.rig.update(p);
    // Keep the rest anchor stable. For a reclined rig correct the camera from
    // the skinned support surface rather than moving the host or the springs.
    const bed = this.rig.motion?.lying ?? 0;
    if (time >= this.nextMeasure || (bed > 0 && !this.lastPlane)) {
      this.rig.model.updateMatrixWorld(true);
      this.measurePose();
      const extent = size(this.dynamic);
      if (!Number.isFinite(extent.x + extent.y) || extent.x <= 0 || extent.y <= 0) this.dynamic.copy(this.rest);
      this.nextMeasure = time + (this.moving ? 40 : this.vertices > 64000 ? 180 : 90);
    }
    this.lastPlane = bed > 0 ? this.dynamic.min.y - this.rest.min.y : 0;
    const placement = this.envelope(this.rest, anchor);
    const visual = { x: anchor.x, y: anchor.y + this.lastPlane*Math.min(1,bed*2)/this.metersPerDip };
    const area = frame.workArea;
    if (area && this.rig.motion && (bed || this.moving)) {
      // Only compensate for overflow caused by the animation. A deliberately
      // offscreen rest pose and the saved anchor stay under user control.
      const b = this.envelope(this.dynamic, visual);
      const left = Math.min(area.x, placement.left), right = Math.max(area.x+area.width,placement.right);
      const top = Math.min(area.y, placement.top), bottom = Math.max(area.y+area.height,placement.bottom);
      if (b.width < right-left) visual.x += Math.max(left-b.left, Math.min(0,right-b.right));
      if (b.height < bottom-top) visual.y += Math.max(top-b.top, Math.min(0,bottom-b.bottom));
    }
    const dx = (anchor.x-visual.x)*this.metersPerDip;
    const dy = (visual.y-anchor.y)*this.metersPerDip;
    if (dx || dy) {
      this.camera.left += dx; this.camera.right += dx;
      this.camera.top += dy; this.camera.bottom += dy;
      this.camera.updateProjectionMatrix();
    }
    this.renderer.render(this.scene, this.camera);
    if (this.failed) throw new Error("avatar-shader");
    this.bounds = this.envelope(this.dynamic,visual);
    return { visual: this.bounds, placement };
  }

  hit(x: number, y: number, view: CanvasViewportBounds) {
    if (this.disposed || x < 0 || y < 0 || x >= view.width || y >= view.height) return false;
    const b = this.bounds;
    if (!b || x + view.x < b.left - 54 || x + view.x > b.right + 54 ||
        y + view.y < b.top - 54 || y + view.y > b.bottom + 54) return false;
    const gl = this.renderer.getContext();
    if (gl.isContextLost()) return false;
    gl.readPixels(
      Math.floor(x / view.width * this.canvas.width),
      this.canvas.height - 1 - Math.floor(y / view.height * this.canvas.height),
      1, 1, gl.RGBA, gl.UNSIGNED_BYTE, this.pixel
    );
    return this.pixel[3] >= HIT_ALPHA;
  }

  look(screenX: number, screenY: number, anchor: ScreenPoint) {
    if (!this.height || !Number.isFinite(screenX) || !Number.isFinite(screenY)) return;
    this.cursor = { x:screenX, y:screenY };
    this.target.x = clamp((screenX - anchor.x) / this.height);
    this.target.y = clamp((anchor.y - this.height * .78 - screenY) / this.height);
  }

  home() {
    this.peer = undefined;
    this.heading = 0;
    this.gestureAt = -Infinity;
    this.cursor = undefined;
    this.lastX = undefined;
    this.target = { x: 0, y: 0 };
    this.nextMeasure = 0;
    this.rig.home?.();
  }

  orbit(direction: number) {
    this.heading = (this.heading + Math.sign(direction) * 15 + 360) % 360;
  }

  get canTravel() { return this.rig.motion?.canTravel ?? true; }
  get moving() { return !!this.rig.motion?.active; }

  hear(text: string) { this.rig.motion?.hear(text); }
  interrupt() { this.rig.motion?.interrupt(); }
  peerSpeaking(direction: number) {
    if (Number.isFinite(direction) && direction) {
      this.peer = {side: Math.sign(direction), until: performance.now() + 1200};
    }
  }

  gesture(group: string, index: number | null) {
    if (this.rig.motion?.play(group)) { this.nextMeasure=0; return; }
    this.gestureAt = this.state.time;
    if (!this.rig.motion) this.rig.play?.(group, index);
  }

  snapshot() {
    const p = this.state;
    return {
      motion: this.rig.motion?.info(), kind: this.rig.kind, heading: this.heading, features: { ...this.rig.features }, vertices: this.vertices,
      emotion: p.emotion, jaw: p.jaw, blink: p.blink, lookX: p.lookX, lookY: p.lookY, gesture: p.gesture
    };
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.canvas.remove();
    this.rig.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }
}
