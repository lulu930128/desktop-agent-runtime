import {
  CapsuleGeometry, CircleGeometry, Color, ExtrudeGeometry, Group, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, Shape, SphereGeometry, TorusGeometry
} from "three";
import type { AvatarPose } from "./rig";

// Procedural calibration companion. Every surface lives in the same 3D scene,
// including the visor, lit face, articulated arms, spinning ring and brass studs.
export function orbitalRobot() {
  const model = new Group();
  const shell = new MeshStandardMaterial({ color: 0xf5f7ef, metalness: .18, roughness: .29 });
  const joint = new MeshStandardMaterial({ color: 0x28394a, metalness: .52, roughness: .39 });
  const glass = new MeshStandardMaterial({ color: 0x0c2331, metalness: .32, roughness: .18 });
  const brass = new MeshStandardMaterial({ color: 0xf7ac58, roughness: .3, metalness: .42 });
  const teal = new MeshStandardMaterial({ color: 0x129997, metalness: .24, roughness: .35 });
  const light = new MeshBasicMaterial({ color: 0x94fff4 });
  const blush = new MeshBasicMaterial({ color: 0xff927d });
  const white = new MeshBasicMaterial({ color: 0xf0fffe });
  const sphere = new SphereGeometry(1, 40, 24);
  const place = <T extends Group | Mesh>(parent: Group, item: T, x = 0, y = 0, z = 0) => {
    parent.add(item);
    item.position.set(x, y, z);
    return item;
  };
  const oval = (parent: Group, material: MeshStandardMaterial | MeshBasicMaterial, x: number, y: number,
                z: number, width: number, height: number, depth: number) => {
    const part = place(parent, new Mesh(sphere, material), x, y, z);
    part.scale.set(width, height, depth);
    return part;
  };
  const hoop = (parent: Group, material: MeshStandardMaterial | MeshBasicMaterial,
                radius: number, width: number, y: number) => {
    const part = place(parent, new Mesh(new TorusGeometry(radius, width, 12, 72), material), 0, y, 0);
    part.rotation.x = Math.PI / 2;
    return part;
  };
  const star = new Shape();
  star.moveTo(0, .115);
  star.quadraticCurveTo(.016, .018, .095, 0);
  star.quadraticCurveTo(.016, -.018, 0, -.115);
  star.quadraticCurveTo(-.016, -.018, -.095, 0);
  star.quadraticCurveTo(-.016, .018, 0, .115);
  const spark = new ExtrudeGeometry(star, {
    depth: .025, bevelEnabled: true, bevelSegments: 3, bevelSize: .01, bevelThickness: .008
  });

  const body = place(model, new Group(), 0, .73);
  const head = place(body, new Group(), 0, .88);
  oval(head, shell, 0, 0, 0, .85, .69, .66);
  oval(head, teal, 0, -.03, .265, .816, .603, .465);
  oval(head, glass, 0, -.041, .32, .782, .566, .47);

  const rotor = place(head, new Group(), 0, .78, 0);
  rotor.rotation.z = -.14;
  rotor.rotation.x = .14;
  hoop(rotor, brass, .48, .027, 0);
  const orbit = place(rotor, new Group());
  const charm = place(orbit, new Mesh(spark, brass), .48, 0, 0);
  oval(orbit, light, -.48, 0, 0, .042, .042, .042);

  oval(body, joint, 0, .245, 0, .319, .19, .314);
  oval(body, shell, 0, 0, 0, .446, .442, .415);
  hoop(body, teal, .357, .044, .25);
  hoop(body, brass, .33, .021, -.297);
  oval(body, teal, 0, -.042, .387, .179, .179, .068);
  place(body, new Mesh(spark, light), 0, -.044, .452);

  const mouth = oval(head, light, 0, -.192, .782, .075, .023, .013);
  mouth.rotation.x = .21;
  const sides = [-1, 1].map(direction => {
    const ear = place(head, new Group(), .788 * direction, -.02);
    ear.rotation.y = direction * 1.15;
    oval(ear, joint, 0, 0, 0, .24, .295, .14);
    oval(ear, teal, 0, 0, .064, .226, .263, .133);
    oval(ear, shell, 0, 0, .123, .176, .212, .101);
    place(ear, new Mesh(new CircleGeometry(.089, 24), brass), 0, 0, .226);

    const eye = place(head, new Group(), direction * .277, .045, .764);
    eye.rotation.y = direction * .23;
    oval(eye, light, 0, 0, 0, .064, .145, .027);
    oval(eye, white, -.009, .043, .023, .03, .067, .01);
    const cheek = oval(head, blush, direction * .411, -.121, .722, .083, .028, .014);
    cheek.rotation.y = direction * .32;
    const arm = place(body, new Group(), direction * .409, .125);
    oval(arm, joint, 0, -.05, 0, .124, .133, .13);
    oval(arm, shell, 0, -.249, .009, .155, .232, .17);
    const cuff = hoop(arm, teal, .151, .024, -.344);
    cuff.position.z = .011;
    oval(arm, joint, 0, -.449, .025, .123, .101, .119);
    for (let finger = -1; finger <= 1; finger++) {
      const tip = place(arm, new Mesh(new CapsuleGeometry(.035, .073, 6, 8), joint),
        finger * .069, -.523 + Math.abs(finger) * .018, .052);
      tip.rotation.x = -.23;
    }
    const foot = place(body, new Group(), direction * .232, -.375);
    oval(foot, joint, 0, 0, 0, .104, .125, .112);
    oval(foot, teal, 0, -.168, .061, .195, .137, .254);
    oval(foot, shell, 0, -.12, .056, .194, .151, .252);
    return { direction, arm, foot, eye, cheek };
  });

  const colors: Record<string, Color> = {
    happy: new Color(0xffde7e), sad: new Color(0x8abfff), angry: new Color(0xff7951),
    surprised: new Color(0xd5b7ff), relaxed: new Color(0xc6ff9d), neutral: new Color(0x94fff4)
  };
  return {
    model,
    update(pose: AvatarPose) {
      const { time, blink, jaw, lookX, lookY, emotion, activity, gesture } = pose;
      const breath = Math.sin(time * 2.4);
      body.position.y = .73 + .04 * breath;
      body.rotation.set(.055 + .023 * breath, -.12 + .13 * lookX + .04 * Math.sin(time * .82), .028 * breath);
      head.rotation.set(-lookY * .2 - .065 * jaw, lookX * .35,
        (activity === "thinking" ? -.2 : .035 * Math.cos(time * 1.68)) + .076 * gesture);
      orbit.rotation.y = time * 1.19;
      charm.rotation.y = -orbit.rotation.y;
      rotor.position.y = .81 + .029 * Math.cos(time * 2.55);
      light.color.lerp(colors[emotion] || colors.neutral, .126);
      mouth.scale.y = .016 + .091 * jaw + (emotion === "surprised" ? .041 : 0);
      mouth.scale.x = .086 - .036 * jaw + (emotion === "happy" ? .026 : 0);
      for (const { direction: side, arm, foot, eye, cheek } of sides) {
        eye.scale.y = Math.max(.075, 1 - blink) * (emotion === "happy" ? .69 : 1);
        eye.rotation.z = side * (emotion === "angry" ? .4 : emotion === "sad" ? -.32 : 0);
        cheek.visible = emotion !== "angry" && emotion !== "sad";
        arm.rotation.z = side * (.48 + .11 * Math.sin(time * 2 + side) + (side > 0 ? gesture * 1.81 : 0));
        arm.rotation.x = -.18 + .19 * Math.cos(time * 2 + side);
        foot.rotation.z = side * (.21 - .09 * breath);
        foot.rotation.x = .12 * Math.cos(time * 1.6 + side);
      }
    }
  };
}
