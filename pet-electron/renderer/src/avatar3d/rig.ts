import {
  AnimationClip, AnimationMixer, Group, LoadingManager, LoopOnce, Mesh, Object3D, Texture,
  type AnimationAction, type Material
} from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils, type VRM } from "@pixiv/three-vrm";
import { Performance, type MotionInput } from "./performance";
import { orbitalRobot } from "./demo";
import { inspectGlb } from "./glb";
import type { AvatarSelection } from "../env";

export type AvatarKind = Exclude<AvatarSelection["kind"], "live2d">;
export type AvatarPose = MotionInput & {
  time: number; delta: number; blink: number; jaw: number; lookX: number; lookY: number;
  gesture: number; activity: string; emotion: string;
};

export type AvatarRig = {
  model: Object3D;
  kind: AvatarKind;
  features: { blink: boolean; lips: boolean; expressions: boolean; clips: number };
  update: (pose: AvatarPose) => void;
  play?: (group: string, index: number | null) => void;
  home?: () => void;
  motion?: Performance;
  dispose: () => void;
};

const cues = ["happy", "sad", "angry", "relaxed", "surprised"];
const aliases = new Map(Object.entries({
  joy: "happy", smirk: "relaxed", sadness: "sad", anger: "angry", surprise: "surprised",
  fear: "surprised", disgust: "angry", smile: "happy"
}));

export function emotionName(name: string) {
  const id = String(name || "").toLowerCase();
  return aliases.get(id) || (cues.includes(id) ? id : "neutral");
}

function disposeModel(model: Object3D) {
  const images = new Set<ImageBitmap>();
  model.traverse(obj => {
    const mesh = obj as Mesh;
    if (!mesh.material) return;
    const materials: Material[] = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const material of materials) {
      for (const value of Object.values(material)) {
        if (value instanceof Texture && value.image?.close) images.add(value.image);
      }
    }
  });
  VRMUtils.deepDispose(model);
  images.forEach(image => image.close());
}

function humanoid(vrm: VRM): AvatarRig {
  VRMUtils.rotateVRM0(vrm);
  const bones = vrm.humanoid;
  const head = bones.getNormalizedBoneNode("head");
  const neck = bones.getNormalizedBoneNode("neck");
  const chest = bones.getNormalizedBoneNode("chest") || bones.getNormalizedBoneNode("spine");
  const manager = vrm.expressionManager;
  const motion = new Performance(vrm);
  const supported = (key: string) => Boolean(manager?.getExpression(key));
  const expressions = cues.filter(supported);
  const blinks = supported("blink") ? ["blink"] : ["blinkLeft", "blinkRight"].filter(supported);
  const lips = supported("aa");
  if (vrm.lookAt) vrm.lookAt.autoUpdate = false;
  let tilt = 0;
  return {
    kind: "vrm", model: vrm.scene,
    features: { blink: blinks.length > 0, lips, expressions: expressions.length > 0, clips: motion.count },
    motion, home: motion.reset, play: motion.play,
    update(input) {
      const { delta, time, lookX, lookY, jaw, blink, emotion, activity, gesture } = input;
      // Animate the normalized humanoid so the rest-pose axes of the source
      // skeleton and the VRM 0.x forward convention stay inside the adapter.
      const breath = Math.sin(time * 2.28);
      const targetTilt = activity === "thinking" ? -.105 : activity === "listening" ? .084 : 0;
      tilt += (targetTilt - tilt) * (1 - Math.exp(-delta * 7));
      if (head) head.rotation.set(-.17 * lookY + .019 * jaw, .26 * lookX, tilt + .014 * breath);
      if (neck) neck.rotation.set(-.055 * lookY, .088 * lookX, .035 * gesture);
      if (chest) chest.rotation.set(.012 * breath, .067 * lookX, .02 * Math.sin(time * 1.35));
      if (vrm.lookAt) {
        vrm.lookAt.yaw = 11 * lookX;
        vrm.lookAt.pitch = -8 * lookY;
      }
      const close = motion.update(input);
      if (manager) {
        for (const cue of expressions) {
          const weight = manager.getValue(cue) || 0;
          const accent = emotion === "neutral" && motion.details.emotion === cue ? motion.details.strength : 0;
          const target = emotion === cue ? .74 : accent;
          manager.setValue(cue, weight + (target - weight) * (1 - Math.exp(-delta * 9)));
        }
        blinks.forEach(key => manager.setValue(key, Math.max(blink, close)));
        if (lips) manager.setValue("aa", activity === "idle" ? Math.max(jaw, motion.details.mouth) : jaw);
      }
      vrm.update(delta);
    },
    dispose() { disposeModel(vrm.scene); }
  };
}

function generic(model: Group, clips: AnimationClip[]): AvatarRig {
  const mixer = new AnimationMixer(model);
  const idle = clips.find(c => /(?:idle|breath|wait)/i.test(c.name));
  const idleAction = idle ? mixer.clipAction(idle).play() : null;
  let current: AnimationAction | null = null;
  const controls: { id: string; values: number[]; index: number }[] = [];
  model.traverse(object => {
    const mesh = object as Mesh;
    if (!mesh.morphTargetDictionary || !mesh.morphTargetInfluences) return;
    for (const [name, index] of Object.entries(mesh.morphTargetDictionary)) {
      const key = name.toLowerCase().replace(/[^a-z]/g, "");
      const id = /^(?:jawopen|mouthopen|aa|visemeaa)$/.test(key) ? "jaw"
        : /^(?:eye)?blink(?:l|r|left|right)?$/.test(key) ? "blink" : emotionName(key);
      if (id !== "neutral") controls.push({ id, values: mesh.morphTargetInfluences, index });
    }
  });

  return {
    model, kind: "glb",
    features: {
      blink: controls.some(c => c.id === "blink"), lips: controls.some(c => c.id === "jaw"),
      expressions: controls.some(c => cues.includes(c.id)), clips: clips.length
    },
    update({ delta, jaw, blink, emotion }) {
      mixer.update(delta);
      if (current && !current.isRunning()) {
        current.stop();
        current = null;
        idleAction?.reset().fadeIn(.18).play();
      }
      for (const { values, index, id } of controls) {
        values[index] = id === "jaw" ? jaw : id === "blink" ? blink : emotion === id ? .78 : 0;
      }
    },
    home() {
      // Restore the visible starting pose when an authored clip has moved
      // the actor outside its frame. Re-selecting the model resumes idle.
      current = null;
      mixer.stopAllAction();
      idleAction?.reset().play();
      if (idleAction) idleAction.paused = true;
      mixer.update(0);
    },
    play(group, index) {
      const matches = clips.filter(c => c.name.toLowerCase().startsWith(group.toLowerCase()));
      const clip = matches[index ?? 0];
      if (!clip || clip === idle) return;
      current?.stop();
      idleAction?.fadeOut(.16);
      current = mixer.clipAction(clip).reset().setLoop(LoopOnce, 1).fadeIn(.16).play();
    },
    dispose() {
      mixer.stopAllAction();
      mixer.uncacheRoot(model);
      disposeModel(model);
    }
  };
}

export async function createRig(kind: AvatarKind, bytes: Uint8Array | null): Promise<AvatarRig> {
  if (kind === "demo") {
    const demo = orbitalRobot();
    return {
      ...demo, kind, features: { blink: true, lips: true, expressions: true, clips: 0 },
      dispose() { disposeModel(demo.model); }
    };
  }
  if (!bytes || !ArrayBuffer.isView(bytes)) throw new Error("avatar-bytes-unavailable");
  const data = bytes.slice().buffer as ArrayBuffer;
  const info = inspectGlb(data, kind);
  let failed = false;
  const manager = new LoadingManager();
  manager.onError = () => { failed = true; };
  const resources = new Set<string>();
  manager.setURLModifier(url => {
    // GLTFLoader materializes embedded images as temporary Blob URLs.
    if (!url.startsWith("blob:")) throw new Error("external-avatar-resource");
    resources.add(url);
    return url;
  });
  const loader = new GLTFLoader(manager);
  if (info.vrm) loader.register(parser => new VRMLoaderPlugin(parser));
  const result = await loader.parseAsync(data, "").finally(() => {
    // Cover texture failures as well as GLTFLoader's successful decode path.
    resources.forEach(resource => URL.revokeObjectURL(resource));
  });
  try {
    if (failed) throw new Error("avatar-texture");
    if (info.vrm && !result.userData.vrm) throw new Error("invalid-humanoid");
    return info.vrm ? humanoid(result.userData.vrm) : generic(result.scene, result.animations);
  } catch (error) {
    disposeModel(result.scene);
    throw error;
  }
}
