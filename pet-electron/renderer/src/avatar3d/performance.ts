import type { VRM, VRMHumanBoneName } from "@pixiv/three-vrm";
import { Object3D, Quaternion, Vector3 } from "three";
import { Director, library, type Sample } from "./director";
import { solve, orient, position } from "./ik";
import type { AvatarPose } from "./rig";
import { GestureDetails } from "./gesture-details";

const pi = Math.PI, tau = 2*pi;
const sat = (x:number) => Math.max(0,Math.min(1,x));
const smooth = (v:number) => { const x=sat(v); return x*x*(3-2*x); };
const ease = (p:number) => smooth(p*4)*smooth((1-p)*4);
const V = (x=0,y=0,z=0) => new Vector3(x,y,z);
const sides = [1,-1];
export type Contact = { x:number; y:number; z:number };
export type MotionInput = {
  automatic?: boolean;
  hour?: number;
  // Screen travel converted to normalized world units on the camera's right axis.
  shift?: number;
  walking?: boolean;
  yaw?: number;
  contact?: Contact;
  sample?: {base: Sample; upper?: Sample};
};

function body({id,phase:p}: Sample) {
  const wave = Math.sin(tau*p), t=smooth(p), e=ease(p);
  let walk=0,run=0,cycle=p,seat=0,bed=0,crouch=0,jump=0,side=0,yaw=0,roll=0,lean=0,rock=0;
  switch (id) {
    case "walkStart": walk=t;cycle=p-1;break;
    case "walk": walk=1;break;
    case "walkStop": walk=1-t;break;
    case "runStart": run=t;cycle=p-1;break;
    case "run": run=1;break;
    case "runStop": run=1-t;break;
    case "sway": side=.052*wave;rock=-.058*wave;break;
    case "stepLeft": case "stepRight": side=(id==="stepLeft"?-1:1)*.095*e;break;
    case "spin": yaw=tau*t;lean=.12*e;side=.042*wave;break;
    case "turn": yaw=1.18*e;rock=.08*e;break;
    case "hop": case "jump": {
      const q=id==="hop" ? (p*2)%1 : p;
      const u=sat((q-.25)/.49);
      jump=4*u*(1-u)*(id==="hop"?.14:.32);
      crouch=(smooth(q/.16)*smooth((.25-q)/.09)+smooth((q-.74)/.08)*smooth((1-q)/.18))*(id==="hop"?.26:.52);
      break;
    }
    case "stamp": side=-.05*e;crouch=.13*e;break;
    case "squat": crouch=t;break;
    case "crouch": crouch=1;rock=.034*wave;break;
    case "rise": crouch=1-t;lean=.24*e;break;
    case "sitDown": seat=t;lean=.23*e;break;
    case "sit": case "swing": seat=1;break;
    case "standUp": seat=1-t;lean=.33*e;break;
    case "lieDown": seat=1;bed=t;break;
    case "sleep": seat=bed=1;break;
    case "roll": seat=bed=1;roll=.95*Math.sin(pi*p)**2;break;
    case "wake": seat=1;bed=1-t;lean=.2*e;break;
  }
  return {walk,run,cycle,seat,bed,crouch,jump,side,yaw,roll,lean,rock};
}

// A local excursion never writes the saved desktop anchor. The planted foot
// holds its last landing point while the other travels to the next one.
function excursion(phase: number, fast: boolean, view: number) {
  const steps = fast ? 12 : 10;
  const axis = V(Math.cos(view),0,-Math.sin(view));
  const distance = (u: number) => (fast ? .82 : .62) * Math.sin(pi*sat(u))**2;
  const heading = Math.atan2(Math.sin(view), Math.cos(view));
  const facing = (u: number) =>
    (heading + 1.29*(1-2*smooth((u-.4)/.2))) * smooth(u/.13)*smooth((1-u)/.13);
  const weight = smooth(phase/.1)*smooth((1-phase)/.1);
  const yaw = (u: number) => new Quaternion().setFromAxisAngle(V(0,1,0),facing(u));
  function footprint(rest: Vector3, root: Vector3, height: number, side: number) {
    const clock = phase*steps;
    const start = 2*Math.floor((clock-(side>0 ? 0 : 1))/2)+(side>0 ? 0 : 1);
    const lerp = smooth(clock-start);
    const from = start <= 1 ? 0 : (start-.5)/steps;
    const to = start >= steps-2 ? 1 : (start+1.5)/steps;
    const point = (u:number) => rest.clone().sub(root).applyQuaternion(yaw(u))
      .add(root).addScaledVector(axis,height*distance(u));
    return {
      target: point(from).lerp(point(to),lerp),
      rotation: yaw(from).slerp(yaw(to),lerp),
      lift: Math.sin(pi*sat(clock-start))**2
    };
  }
  return { weight, cycle: phase*steps/2, offset: axis.clone().multiplyScalar(distance(phase)),
    turn: facing(phase), footprint };
}

export class Performance {
  private get = (id:string) => this.vrm.humanoid.getNormalizedBoneNode(id as VRMHumanBoneName);
  private hips: Object3D;
  private chest: Object3D;
  private rest: Vector3;
  private root: Vector3;
  private legs: ReturnType<Performance["limbs"]>;
  private limbs() { return sides.map(s => {
    const side = s>0?"left":"right";
    const upper=this.get(side+"UpperLeg")!,lower=this.get(side+"LowerLeg")!,foot=this.get(side+"Foot")!;
    const arm=this.get(side+"UpperArm")!,fore=this.get(side+"LowerArm")!,hand=this.get(side+"Hand")!;
    const middle=this.get(side+"MiddleProximal");
    const palm=middle ? position(middle).sub(position(hand)).multiplyScalar(.53) : V();
    return {s,upper,lower,foot,arm,fore,hand,palm,rest:position(foot),knee:position(lower).sub(position(upper)),offset:V()};
  }); }
  private height: number;
  private director = new Director();
  private moving = 0;
  private stride = .25;
  private floor = 0;
  private diagnostics = { closed:0, seatedDrape:0, strideDrape:0, sideRest:0, footError:0, palmError:0, planted:0, contact:false };
  readonly details: GestureDetails;
  constructor(private vrm:VRM) {
    this.details = new GestureDetails(vrm);
    this.hips=this.get("hips")!;
    this.chest=this.get("chest") ?? this.get("spine")!;
    this.rest=this.hips.position.clone();
    this.root=position(this.hips);
    this.legs=this.limbs();
    this.height=Math.max(.01,this.root.y-Math.min(...this.legs.map(l=>l.rest.y))+.12*this.root.y);
  }
  // Project a pointer onto a plane in front of the resting torso.
  contactOnPlane(horizontal:number, vertical:number, yaw:number): Contact {
    const x=(horizontal-this.root.x*Math.cos(yaw)+this.root.z*Math.sin(yaw))/this.height;
    return { x:x*Math.cos(yaw)+.26*Math.sin(yaw), y:(vertical-this.root.y)/this.height,
      z:.26*Math.cos(yaw)-x*Math.sin(yaw) };
  }
  get count() { return library.size; }
  play = (id:string) => this.director.play(id);
  hear = (text:string) => this.director.hear(text);
  interrupt = () => this.director.interrupt();
  reset = () => {
    this.director=new Director();
    this.moving=0;this.stride=.25;
    for(const l of this.legs) l.offset.set(0,0,0);
  };
  info = () => ({...this.director.snapshot(),...this.diagnostics});
  update(input:AvatarPose) {
    const {time,delta,gesture}=input;
    if (!this.get("chest")) this.chest.rotation.set(0,0,0);
    const {base,upper}=input.sample ?? this.director.advance(delta,input);
    const b=body(base), H=this.height, h=this.hips;
    const trip = base.id === "stroll" || base.id === "dash"
      ? excursion(base.phase,base.id === "dash",input.yaw ?? 0) : null;
    if (trip) {
      b.cycle=trip.cycle;
      b.yaw=trip.turn;
      if (base.id === "dash") b.run=trip.weight;
      else b.walk=trip.weight;
    }
    const d=this.diagnostics;
    d.footError=d.palmError=d.planted=0; d.contact=false;
    d.closed=b.bed*(base.id==="wake"?smooth(1-base.phase*3):smooth(b.bed));
    const shift=(input.shift??0)/H;
    // Distance, not the render timer, advances a desktop step. Recover both feet after stopping.
    if(Math.abs(shift)>1e-6) {
      this.moving=1;
      this.stride=(this.stride+Math.abs(shift)/.29)%1;
    } else if(!input.walking) this.moving=Math.max(0,this.moving-delta*3);
    const gait=Math.max(b.walk+b.run,this.moving)*(1-b.seat);
    d.seatedDrape=b.seat*(1-b.bed);
    d.sideRest=b.bed;
    d.strideDrape=(1-b.seat)*Math.max(gait,b.crouch);
    const manager=this.vrm.expressionManager;
    for(const key of ["seatedDrape","strideDrape","sideRest"] as const) {
      if(manager?.getExpression(key)) manager.setValue(key,d[key]);
    }
    const phase=this.moving>0?this.stride:b.cycle;
    const breath=Math.sin(time*2.28);
    const swing=Math.sin(tau*phase);
    const pivot=base.id==="spin" || base.id==="turn";
    const turnWeight=pivot ? ease(base.phase) : 0;
    const up=b.jump-b.crouch*.32-b.seat*(.43+.38*b.bed)-gait*(.048+.018*Math.cos(2*tau*phase))-.045*turnWeight;
    h.position.copy(this.rest).addScaledVector(V(b.side+.023*gait*swing,up, -.13*b.crouch),H);
    if (trip) h.position.addScaledVector(trip.offset,H);
    h.rotation.set(b.roll,b.yaw,pi*.5*b.bed+b.rock,"ZXY");
    this.chest.rotation.x+=b.lean+.39*b.crouch;
    this.chest.rotation.y+=.15*gait*swing;
    const head=this.get("head")!;
    head.rotation.z+=b.bed*.17;
    const reach=upper?.id==="reach" ? input.contact : undefined;
    const face=upper?.id ?? "", p=upper?.phase ?? 0, e=ease(p)*smooth(upper?.fade ?? 1), a=tau*p;
    this.details.apply(face,e,p);
    const nod=Math.sin(a*2)*e;
    switch (face) {
      case "scan":head.rotation.y+=.52*e*Math.sin(a);break;
      case "tilt":head.rotation.z+=.31*e;break;
      case "listen":head.rotation.y+=.26*e;head.rotation.z-=.22*e;break;
      case "ponder":head.rotation.z-=.16*e;head.rotation.x+=.15*e;break;
      case "nod":head.rotation.x+=.24*nod+.12*e;break;
      case "shake":head.rotation.y+=.39*nod;break;
      case "bow":this.chest.rotation.x+=.68*e;head.rotation.x+=.22*e;break;
      case "thanks":this.chest.rotation.x+=.28*e;head.rotation.x+=.18*e;break;
      case "shy":head.rotation.x+=.25*e;head.rotation.y+=.2*nod;break;
      case "surprise":head.rotation.x-=.21*e;this.chest.rotation.x-=.13*e;break;
      case "sigh":this.chest.rotation.x+=.24*e;head.rotation.x+=.24*e;break;
      case "stretch":case "yawn":head.rotation.x-=.32*e;break;
      case "rub": d.closed=Math.max(d.closed,e);break;
    }
    h.updateWorldMatrix(true,true);
    for (const l of this.legs) {
      const {s,upper:thigh,lower,foot,arm,fore,hand}=l;
      const t=(phase+(s<0?.5:0))%1;
      const landing=trip?.footprint(l.rest,this.root,H,s);
      const lift=landing?.lift ?? Math.sin(pi*sat(2*t-1))**2;
      const v=V(Math.cos(input.yaw??0),0,-Math.sin(input.yaw??0));
      if(this.moving) {
        l.offset.addScaledVector(v,-shift);
        if(t>.5 && shift) l.offset.lerp(v.multiplyScalar(.083*Math.sign(shift)),sat(lift*.75));
        l.offset.clampLength(0,.145);
      } else l.offset.set(0,0,0);
      const stamp=base.id==="stamp" && s>0 ? .14*Math.sin(pi*sat((base.phase-.17)*2.1))**2:0;
      const step=base.id.startsWith("step") && Math.sign(b.side)===s ? .08*Math.sin(tau*base.phase)**2:0;
      const target=landing?.target ?? l.rest.clone().addScaledVector(l.offset,H*this.moving);
      const footRotation=landing?.rotation ?? new Quaternion();
      if (pivot) {
        // Alternate support as the body rotates. Rotate the contact frame as
        // well, so a half-turn cannot leave the feet facing backwards.
        const cycle=base.phase*(base.id==="spin" ? 4 : 2)+(s<0 ? .5 : 0);
        const step=cycle-Math.floor(cycle);
        const angle=b.yaw+.32*turnWeight*Math.sin(tau*step);
        footRotation.setFromAxisAngle(V(0,1,0),angle);
        target.sub(this.root).applyQuaternion(footRotation).add(this.root);
        target.y+=.082*H*turnWeight*Math.sin(pi*sat(2*step))**2;
      }
      target.y+=H*(lift*(.083+.068*b.run)*gait+b.jump*1.33+stamp+step);
      if (!trip && !this.moving) target.z-=H*s*(.073+.049*b.run)*swing*gait;
      target.x+=H*b.side*(base.id.startsWith("step")?1:.6);
      const active=Math.max(turnWeight,gait,b.crouch,Math.min(1,b.jump*15),Math.min(1,(stamp+step)*15),Math.min(1,Math.abs(b.side)*16));
      thigh.rotation.set(0,0,0);lower.rotation.set(0,0,0);foot.rotation.set(0,0,0);
      if(active>0 && b.seat===0) {
        const pole=V(.12*s,0,1);
        if (trip || pivot) pole.applyQuaternion(h.quaternion);
        solve(thigh,lower,foot,target,pole,smooth(active*3));
        orient(foot,footRotation);
        foot.rotation.x+=b.jump*.94;
        if(lift<.001 && gait>.98) {
          d.planted++;d.footError=Math.max(d.footError,position(foot).distanceTo(target));
        }
      }
      if(b.seat>0) {
        // Solve against the standing floor throughout the sit. Rotate that
        // support frame with the pelvis as the character curls onto her side.
        const relative=l.rest.clone().sub(this.root);
        relative.x+=(s*.085*H-relative.x)*b.seat;
        relative.y+=.43*H*b.seat;
        relative.z+=(.416*H-relative.z)*b.seat;
        const toe=relative.applyQuaternion(h.quaternion).add(position(h));
        solve(thigh,lower,foot,toe,V(.04*s,0,1).applyQuaternion(h.quaternion),smooth(b.seat*4));
        orient(foot,h.quaternion);
        const kick=base.id==="swing"?.32*s*Math.sin(tau*base.phase):0;
        lower.rotation.x-=kick;
        foot.rotation.x+=kick*.4;
        if(b.bed) {
          const rest=smooth(b.bed);
          thigh.quaternion.slerp(new Quaternion().setFromAxisAngle(V(1),-.39-.1*s),rest);
          // Let the ankles settle together on the lower side of the skirt.
          thigh.rotateZ(-rest*(s>0?.205:.073));
          lower.quaternion.slerp(new Quaternion().setFromAxisAngle(V(1),.62+.1*s),rest);
          foot.quaternion.slerp(new Quaternion().setFromAxisAngle(V(1),.17),rest);
        }
      }
      arm.rotation.set(-.075,0,s*(-1.27+.022*breath+(s>0?.46*gesture:0)+3.25*b.jump+.36*b.crouch));
      fore.rotation.set(0,0,0);hand.rotation.set(0,0,0);
      arm.rotation.x+=s*gait*(trip ? -Math.cos(tau*phase) : -swing)*.46;
      arm.rotation.z+=s*(base.id==="spin"?.99*ease(base.phase):0);
      if(b.seat) {
        arm.rotation.z+=b.bed*(-1.71*s-arm.rotation.z);
        arm.rotation.x-=b.seat*.49;
        fore.rotation.y-=s*b.seat*.73;
      }
      // Build a supported seated hand pose before mixing in a gesture.
      const lap=b.seat*(1-b.bed);
      if(lap>0) {
        const wrist=V(.145*s,.071,.37).multiplyScalar(H).add(position(h));
        solve(arm,fore,hand,wrist,V(s*.72,-1,-.24),smooth(lap));
        const q=hand.quaternion.clone();
        orient(hand,new Quaternion().setFromAxisAngle(V(0,1),-s*2.24));
        hand.quaternion.slerp(q,1-smooth(lap));
      }
      let goal:Vector3|undefined,twist=0,weight=e;
      if (face==="wave"&&s>0 || face==="hello"&&s<0 || face==="bye") {
        const beat=Math.sin(a*(face==="bye"?3:2));
        const shoulder=position(arm).y-position(h).y;
        const reachHeight=shoulder/H+(face==="hello" ? .35 : .205);
        goal=V(s*(.357+.077*beat),reachHeight+.039*beat,.18);
        twist=1.2+.48*beat;
      } else if (face==="stretch" || face==="cheer") {
        goal=V(s*(face==="cheer"?.34:.17),.73+.037*Math.sin(a),.07);twist=1.25;
      } else if (face==="clap" || face==="thanks") {
        goal=V(s*(face==="clap"?.027+.15*Math.sin(a*2)**2:.046),.255,.28);twist=1;
      } else if (face==="pointLeft"&&s<0 || face==="pointRight"&&s>0) {
        goal=V(s*.57,.27,.12);
      } else if (face==="reach"&&s===(reach && reach.x<0?-1:1)) {
        goal=reach?V(reach.x,reach.y,reach.z):V(.255,.24,.34);
        twist=1.32;
      } else if (face==="beckon"&&s>0) {
        goal=V(.26,.35+.08*Math.sin(3*a),.26);twist=.85+.6*Math.sin(3*a);
      } else if (face==="explain") {
        goal=V(s*(.32+.055*Math.cos(a)),.17+s*.057*Math.sin(a),.24);twist=-.15;
      } else if (face==="pout") goal=V(-s*.103,.18+s*.038,.18);
      else if (face==="surprise") {goal=V(s*.27,.39,.23);twist=1;}
      else if (face==="shy") {goal=V(s*.075,.384,.192);twist=.98;}
      else if (s>0 && ["hair","rub","ponder","yawn","listen"].includes(face)) {
        const high=face==="hair"||face==="listen";
        goal=high?V(.161,.46+.071*Math.cos(a),.087):face==="rub"?V(.056+.018*Math.sin(a*4),.407,.152):
          V(.015,face==="ponder"?.33:.376,.152);
        twist=1.32;
      }
      if(goal) {
        const frame=reach ? new Quaternion() : h.quaternion;
        goal.multiplyScalar(H).applyQuaternion(frame).add(reach ? this.root : position(h));
        const palmQ=new Quaternion().setFromAxisAngle(V(0,0,1),s*twist).premultiply(frame);
        const offset=l.palm.clone().applyQuaternion(palmQ);
        const elbow=V(s*.62,-1,-.37).applyQuaternion(frame);
        solve(arm,fore,hand,goal.clone().sub(offset),elbow,weight);
        const original=hand.quaternion.clone();
        orient(hand,palmQ);
        hand.quaternion.slerp(original,1-weight);
        if(face==="reach" && e>.999) {
          d.contact=true;
          d.palmError=position(hand).add(l.palm.clone().applyQuaternion(hand.getWorldQuaternion(new Quaternion()))).distanceTo(goal);
        }
      }
    }
    this.floor=b.bed;
    return d.closed;
  }
  get canTravel() { return this.director.canTravel; }
  get active() { return this.director.moving || this.moving > 0; }
  get lying() { return this.floor; }
}
