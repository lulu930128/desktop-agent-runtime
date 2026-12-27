import type { VRM, VRMHumanBoneName } from "@pixiv/three-vrm";
import type { Object3D } from "three";

type Joint = { node: Object3D; gain: number; index: boolean; side: number };
const digits = ["Index","Middle","Ring","Little","Thumb"];
const bends = [.53,.81,.54];
const folds: Record<string, string> = {
  wave: "greetFold", ponder: "pensiveFold", listen: "listenFold", cheer: "delightFold"
};
const emotions: Record<string, string> = {
  wave:"happy", hello:"happy", cheer:"happy", clap:"happy", shy:"relaxed",
  sigh:"sad", surprise:"surprised", pout:"angry", stretch:"relaxed"
};

// All controls are optional. Resolve once and write neutral values on release.
// A manual mood and speech visemes keep precedence over gesture accents.
export class GestureDetails {
  private joints: Joint[] = [];
  private custom: string[];
  emotion = "";
  strength = 0;
  mouth = 0;

  constructor(private vrm: VRM) {
    this.custom = [...Object.values(folds), "blush"].filter(key => vrm.expressionManager?.getExpression(key));
    for (const side of [1,-1]) {
      digits.forEach((digit,i) => {
        const names = digit === "Thumb" ? ["Metacarpal","Proximal","Distal"] : ["Proximal","Intermediate","Distal"];
        names.forEach((part,j) => {
          const name = (side > 0 ? "left" : "right") + digit + part;
          const node = vrm.humanoid.getNormalizedBoneNode(name as VRMHumanBoneName);
          if (node) this.joints.push({ node, side, index: i === 0, gain: side * (.78 + i*.059) * bends[j] });
        });
      });
    }
  }

  apply(id: string, weight: number, phase: number) {
    const pointing = id === "pointLeft" || id === "pointRight";
    const sign = id === "pointLeft" ? -1 : 1;
    let curl = 0;
    switch (id) {
      case "pointLeft": case "pointRight": case "cheer": curl = 1; break;
      case "ponder": case "rub": curl = .74; break;
      case "beckon": curl = .46 - .4 * Math.cos(phase * 6 * Math.PI); break;
      case "shy": case "pout": case "yawn": curl = .35; break;
      case "hair": case "listen": case "reach": curl = .14; break;
    }
    const single = ["ponder","rub","beckon","hair","listen","yawn"].includes(id);
    for (const joint of this.joints) {
      const active = pointing ? joint.side === sign && !joint.index :
        !single || joint.side === 1;
      joint.node.rotation.y = active ? joint.gain * curl * weight : 0;
    }
    this.emotion = emotions[id] || "";
    this.strength = weight * (id === "surprise" ? .8 : .44);
    this.mouth = id === "yawn" ? .62 * weight : 0;
    for (const key of this.custom) {
      const amount = key === folds[id] ? .65 : key === "blush" && id === "shy" ? .5 : 0;
      this.vrm.expressionManager!.setValue(key, amount * weight);
    }
  }
}
