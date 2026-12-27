import actions from "../../../src/vrm-actions.json";

export type Clip = typeof actions[number];
export const library = new Map(actions.map(c => [c.id, c]));
const commands = new Map<string,string>([
  ["走路","stroll"], ["跑步","dash"], ["轉圈","spin"], ["躺下","lieDown"], ["跳","jump"],
  ["停止","idle"], ["起身","idle"], ["stand","idle"], ["stop","idle"], ["lie","lieDown"]
]);
for (const clip of actions) {
  commands.set(clip.id.toLowerCase(),clip.id);
  commands.set(clip.label,clip.id);
}
type Track = { clip: Clip; elapsed: number };
export type Sample = { id: string; phase: number; fade?: number };
const track = (id: string): Track => ({ clip: library.get(id)!, elapsed: 0 });
const hold: Record<string, string> = { stand: "idle", walk: "walk", run: "run", bed: "sleep", seat: "sit", crouch: "crouch" };
const sample = (t: Track): Sample => ({ id: t.clip.id, phase: t.elapsed / t.clip.sec });

// Find a route through the authored contacts, e.g. lie -> sit -> stand -> walk.
export function transitions(from: string, to: string): string[] {
  const seen = new Set([from]), queue = [{ state: from, ids: [] as string[] }];
  for (const { state, ids } of queue) {
    if (state === to) return ids;
    for (const clip of actions) {
      if (clip.kind !== "transition" || clip.from !== state || seen.has(clip.to)) continue;
      seen.add(clip.to);
      queue.push({ state: clip.to, ids: [...ids, clip.id] });
    }
  }
  throw Error("unreachable-contact");
}

export function dialogueCue(text: string) {
  if (/再見|晚安|さようなら|またね|おやすみ|good ?bye/i.test(text)) return "bye";
  if (/你好|早安|哈囉|こんにちは|おはよう|hello/i.test(text)) return "wave";
  if (/謝謝|感謝|ありがとう|thank/i.test(text)) return "thanks";
  if (/抱歉|對不起|すみません|ごめん|sorry/i.test(text)) return "bow";
  if (/太好了|太棒|やった|すごい|great!/i.test(text)) return "cheer";
  if (/[?？]/.test(text)) return "tilt";
  return "";
}

type Signals = { activity: string; emotion: string; automatic?: boolean; hour?: number };
export class Director {
  private base = track("idle");
  private upper?: Track;
  private pending = [] as string[];
  private nextUpper = "";
  private release = 0;

  private finishUpper() {
    this.nextUpper = "";
    if (!this.upper || this.release) return;
    // Freeze the current target and let its influence fall back to zero.
    this.release = .24;
  }
  private now = 0;
  private nextChoice = 7;
  private nextSpeech = 0;
  private cue = "";
  private cueUntil = 0;
  private last = "";
  private cooldown = new Map<string, number>();
  private autoUpper = false;
  private autoBase = false;
  private previous = "";
  private energy = 1;
  constructor(private random: () => number = Math.random) {}
  hear(text: string) {
    const cue = dialogueCue(text);
    if (cue) { this.cue = cue; this.cueUntil = this.now + 4; }
  }
  interrupt() {
    this.cue = "";
    this.previous = "";
    this.nextSpeech = this.now;
    if (this.autoUpper) this.finishUpper();
  }
  get canTravel() {
    // An upper-body gesture does not consume the lower-body travel track.
    return this.base.clip.id === "idle" && !this.pending.length;
  }
  get moving() {
    return !!this.upper || !!this.pending.length || !["idle","sleep","sit","crouch"].includes(this.base.clip.id);
  }
  play(id: string, auto = false) {
    id = commands.get(id.trim().toLowerCase()) ?? id;
    const clip = library.get(id);
    if (!clip) return false;
    if (!auto) { this.cue = ""; this.nextChoice = this.now + 12; }
    if (clip.layer === "upper") {
      // Do not jump between incompatible wrist targets.
      if (this.base.clip.to === "bed" || this.base.clip.from === "bed" ||
          this.pending.some(key => library.get(key)?.to === "bed")) {
        if (auto) return false;
        this.play("idle");
        this.nextUpper = id;
        this.autoUpper = false;
        return true;
      }
      if (this.upper) this.nextUpper = id;
      else this.upper = track(id);
      this.autoUpper = auto;
    } else {
      const b = this.base.clip;
      const route = [...transitions(b.to, clip.from), id];
      // Static holds can leave immediately, without waiting up to a full
      // sleep cycle. Finish a moving gait at its next foot contact.
      if (b.kind === "loop" && (["idle","sit","sleep","crouch"].includes(b.id) || this.base.elapsed < .001)) {
        this.base = track(route.shift()!);
      }
      this.pending = route;
      this.autoBase = auto;
      if (clip.to === "bed" || clip.from === "bed" || id === "idle") {
        this.finishUpper();
      }
    }
    return true;
  }
  private choose(signals: Signals) {
    if (!signals.automatic || ["offline", "connecting", "interrupted"].includes(signals.activity)) {
      this.interrupt();
      if (this.autoBase && this.base.clip.id !== "idle" && !this.pending.length) this.play("idle");
      return;
    }
    // Keep a pending text cue for the actual speech. Never make an
    // explanatory gesture while the audio is still being prepared.
    if (signals.activity === "preparing") {
      if (this.autoUpper) this.finishUpper();
      this.nextSpeech = this.now;
      return;
    }
    const state = signals.activity + "/" + signals.emotion;
    const changed = this.previous !== state;
    if (this.autoUpper && this.upper && changed && !this.previous.startsWith(signals.activity + "/")) {
      this.finishUpper();
      this.nextSpeech = this.now;
    }
    if (this.upper || this.nextUpper || this.pending.length || this.base.clip.kind !== "loop" || this.base.clip.to === "bed") return;
    this.previous = state;
    const busy = signals.activity !== "idle";
    const hour = signals.hour ?? new Date().getHours();
    const tired = hour >= 23 || hour < 6 || this.energy < .28;
    const moods: Record<string, string[]> = {
      happy: ["cheer", "clap", "nod"], sad: ["sigh", "shy"], angry: ["pout", "shake"],
      surprised: ["surprise", "tilt"], relaxed: ["stretch", "hair"]
    };
    let options: string[];
    if (this.cue && this.now <= this.cueUntil && this.now >= this.nextSpeech) {
      options = [this.cue]; this.cue = "";
    } else if (changed && this.now >= this.nextSpeech && (busy || moods[signals.emotion])) {
      options = moods[signals.emotion] ?? (signals.activity === "thinking" ? ["ponder", "tilt"] :
        signals.activity === "listening" ? ["listen", "nod"] : ["explain", "nod"]);
    } else {
      if (this.now < this.nextChoice || busy || this.base.clip.id !== "idle") return;
      options = tired ? ["yawn", "rub", "stretch", "sigh"] : ["hair", "scan", "tilt", "stretch", "sway"];
    }
    const valid = options.filter(k => k !== this.last && this.now >= (this.cooldown.get(k) ?? 0));
    if (!valid.length) return;
    const id = valid[Math.floor(this.random() * valid.length)];
    if (!this.play(id, true)) return;
    this.last = id;
    this.cooldown.set(id, this.now + 24 + 24 * this.random());
    this.nextChoice = this.now + 15 + 24 * this.random();
    this.nextSpeech = this.now + 4.5;
    if (id === "sway") this.pending.push("idle");
  }
  advance(delta: number, signals: Signals) {
    this.now += delta;
    this.energy = Math.max(0, Math.min(1, this.energy + delta *
      (["bed", "seat"].includes(this.base.clip.to) ? .08 : ["walk", "run"].includes(this.base.clip.to) ? -.045 : -.0003)));
    this.choose(signals);
    this.base.elapsed += delta;
    if (this.base.elapsed >= this.base.clip.sec) {
      const { clip, elapsed } = this.base;
      this.base = track(this.pending.shift() ?? (clip.kind === "loop" ? clip.id : hold[clip.to]));
      this.base.elapsed = elapsed - clip.sec;
    }
    if (this.upper) {
      if (this.release > 0) {
        this.release = Math.max(0,this.release-delta);
        if (!this.release) this.upper = undefined;
      } else {
        this.upper.elapsed += delta;
        if (this.upper.elapsed >= this.upper.clip.sec) this.upper = undefined;
      }
    }
    if (!this.upper && this.nextUpper && this.base.clip.from !== "bed" && this.base.clip.to !== "bed") {
      this.upper = track(this.nextUpper);
      this.nextUpper = "";
    }
    const upper = this.upper && sample(this.upper);
    if (upper && this.release > 0) {
      upper.fade = this.release / .24;
    }
    return {base:sample(this.base), upper};
  }
  snapshot() {
    return { base: this.base.clip.id, upper: this.upper?.clip.id ?? null, pending: this.pending.slice(),
      energy: this.energy, automatic: this.upper ? this.autoUpper : this.autoBase };
  }
}
