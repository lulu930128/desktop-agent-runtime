import { Object3D, Quaternion, Vector3 } from "three";

const worldQ = (b: Object3D) => b.getWorldQuaternion(new Quaternion());
export const position = (b: Object3D) => b.getWorldPosition(new Vector3());
export function orient(bone: Object3D, world: Quaternion) {
  bone.quaternion.copy(worldQ(bone.parent!).invert().multiply(world));
  bone.updateWorldMatrix(false, false);
}

function aim(bone: Object3D, child: Object3D, goal: Vector3) {
  const origin = position(bone);
  const a = position(child).sub(origin), b = goal.clone().sub(origin);
  if (a.lengthSq() < 1e-12 || b.lengthSq() < 1e-12) return;
  orient(bone, new Quaternion().setFromUnitVectors(a.normalize(), b.normalize()).multiply(worldQ(bone)));
}

// Analytic two-link solve. Clamp to the reachable annulus, never stretch a limb.
export function solve(root: Object3D, mid: Object3D, tip: Object3D, target: Vector3, pole: Vector3, weight = 1) {
  const start = position(root), elbow = position(mid);
  const a = elbow.distanceTo(start), b = position(tip).distanceTo(elbow);
  const axis = target.clone().sub(start);
  if (Math.min(a, b, axis.length(), weight) < 1e-7) return;
  const dist = Math.min(a+b-1e-7, Math.max(axis.length(), Math.abs(a-b)+1e-7));
  axis.normalize();
  const projected = (dist*dist+a*a-b*b)/(2*dist);
  const bend = pole.clone().addScaledVector(axis, -pole.dot(axis));
  if (bend.lengthSq() < 1e-10) {
    bend.crossVectors(axis, Math.abs(axis.x) < .8 ? new Vector3(1,0,0) : new Vector3(0,1,0));
  }
  const goal = start.clone().addScaledVector(axis, projected)
    .addScaledVector(bend.normalize(), Math.sqrt(Math.max(0, a*a-projected*projected)));
  const q = root.quaternion.clone(), r = mid.quaternion.clone();
  aim(root, mid, goal);
  aim(mid, tip, start.addScaledVector(axis, dist));
  if (weight < 1) {
    root.quaternion.slerp(q, 1-weight);
    mid.quaternion.slerp(r, 1-weight);
  }
}
