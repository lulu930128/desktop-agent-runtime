import type { CubismModel } from "@framework/model/cubismmodel";
import { CubismMotion } from "@framework/motion/cubismmotion";
import { CubismMotionManager } from "@framework/motion/cubismmotionmanager";

type Entry = {id:string; file?:string; idle?:boolean};
type Binding = {Id:string; Value:number; Blend?:string};
type Clip = {motion?:CubismMotion; params?:Binding[]; seconds:number};
const reactions: Record<string,string> = {
  dizzy:"exp:蚊香眼", celebrate:"exp:星星眼", bright:"exp:猫猫嘴",
  peer:"motion:wave", puzzled:"param:ParamBrowAngleL", cheek:"param:ParamCheekpuff",
  nose:"param:ParamMouthpucker", sleeve:"exp:抬手右"
};

// A separate, transient layer. Never save preview values in the model's base pose.
export class NativePerformance {
  private clips = new Map<string,Clip>();
  private indices = new Map<string,number>();
  private manager = new CubismMotionManager();
  private disposed = false;
  private idle = "";
  private current = "";
  private previous = "";
  private elapsed = 0;
  private untilIdle = 7;
  private manual = false;
  get previewing() { return this.manual; }
  private motions = 0;
  private expressions = 0;
  private finish = Infinity;
  private yuki = false;

  async load(model: CubismModel, modelUrl:string) {
    const url = new URL(modelUrl);
    if (url.protocol !== "kuro-model:") return;
    this.manager.setEventCallback(()=>{});
    this.yuki = url.pathname.endsWith("/yumi/yumi.model3.json");
    for (let i=0; i<model.getParameterCount(); i++)
      this.indices.set(String(model.getParameterId(i).getString()),i);
    url.searchParams.set("petNative","1");
    try {
      const entries:Entry[] = await (await fetch(url.href,{cache:"no-store"})).json();
      if (this.disposed || !Array.isArray(entries)) return;
      await Promise.allSettled(entries.map(async item=>{
        let params: Binding[];
        if (item.file) {
          const data = await (await fetch(new URL(item.file,modelUrl).href,{cache:"no-store"})).arrayBuffer();
          if (this.disposed) return;
          const asset = JSON.parse(new TextDecoder().decode(data));
          if (item.id.startsWith("motion:")) {
            if (!asset.Curves?.length || !asset.Curves.every((c:any)=>
                c.Target==="Parameter" && this.indices.has(c.Id))) return;
            const motion = CubismMotion.create(data,data.byteLength);
            if (!motion) return;
            motion.setLoop(false);
            motion.setEffectIds([],[]);
            motion.setFadeInTime(.25);
            motion.setFadeOutTime(.3);
            this.clips.set(item.id,{motion,seconds:motion.getDuration()});
            this.motions++;
            if (item.idle) this.idle = item.id;
            return;
          }
          params = asset.Parameters;
        } else params = [{Id:item.id.slice(6),Value:.8,Blend:"Overwrite"}];
        if (params?.length && params.every(p=>this.indices.has(p.Id) && Number.isFinite(p.Value))) {
          this.clips.set(item.id,{params,seconds:6});
          if (item.id.startsWith("exp:")) this.expressions++;
        }
      }));
    } catch { /* Optional sidecar files must not block model setup. */ }
  }

  get expressionCount() { return this.expressions; }
  get motionCount() { return this.motions; }

  snapshot() {
    return {loaded:[...this.clips.keys()].sort(),motions:this.motions,expressions:this.expressions,idle:this.idle,active:this.current};
  }

  play(id:string, manual=true) {
    if (id && !this.clips.has(id)) return false;
    this.manager.stopAllMotions();
    this.current=id;
    this.elapsed=0;
    this.finish=Infinity;
    this.manual=manual && !!id;
    if (manual) this.untilIdle=12;
    // The author separates the tear visibility toggle from the droplet animation.
    const motion=this.clips.get(this.yuki && id==="exp:眼泪" ? "motion:tear" : id)?.motion;
    if (motion) this.manager.startMotionPriority(motion,false,1);
    return true;
  }

  update(model:CubismModel, dt:number, allowed:boolean, auto:boolean, beat:string) {
    if (!this.clips.size) return;
    const changed = beat!==this.previous;
    const previous=this.previous;
    this.previous=beat;
    if (!allowed || (!auto && !this.manual)) {
      if (this.current) this.play("",false);
      return;
    }
    this.untilIdle-=dt;
    if (changed && beat!=="quiet") {
      this.play("",false);
      if (auto && this.yuki && reactions[beat]) this.play(reactions[beat],false);
    } else if (changed && !this.manual) {
      if (previous==="stroke" && auto && this.yuki) {
        this.play("exp:爱心眼",false);
        this.finish=1.6;
      } else if (this.clips.get(this.current)?.params) this.finish=this.elapsed+.35;
    }
    if (!this.current && auto && this.idle && beat==="quiet" && this.untilIdle<=0) {
      this.play(this.idle,false);
      this.untilIdle=35+Math.random()*35;
    }
    const clip=this.clips.get(this.current);
    if (!clip) return;
    this.elapsed+=dt;
    const end=Math.min(clip.seconds,this.finish);
    if (this.elapsed>=end) { this.play("",false); return; }
    if (!this.manager.isFinished()) this.manager.updateMotion(model,dt);
    if (clip.motion) return;
    const weight=Math.min(1,this.elapsed/.3,(end-this.elapsed)/.35);
    for (const p of clip.params!) {
      const i=this.indices.get(p.Id)!;
      const base=model.getParameterValueByIndex(i);
      const target=p.Blend==="Multiply" ? base*p.Value : p.Blend==="Overwrite" ? p.Value : base+p.Value;
      model.setParameterValueByIndex(i,base+(target-base)*weight);
    }
  }

  release() {
    this.disposed=true;
    this.manager.release();
    for (const clip of this.clips.values()) clip.motion?.release();
    this.clips.clear();
  }
}
