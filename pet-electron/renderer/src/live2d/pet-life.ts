// Local presentation only. No tasks, text, account data or persona writes.
export const performances = {
  doze: 6, hum: 6.8, ponder: 4.8, sleep: 14, peek: 3.6, bright: 3.2,
  bored: 5, dream: 7.5, wake: 2.1, peer: 2.9, dizzy: 2.3, land: 1.2,
  study: 5, write: 4, wait: 4.8, celebrate: 3.3, puzzled: 3.4, relief: 2.8
};
export type PerformanceBeat = keyof typeof performances;
type Cue = { beat: PerformanceBeat; side?: number; until: number; preview?: boolean };
const work = { thinking: "ponder", reading: "study", writing: "write", experiment: "wait" } as const;
const results = { saved: "celebrate", failure: "puzzled", rest: "relief", peer: "peer",
  "experiment-success": "celebrate", "experiment-failure": "puzzled" } as const;
const automatic: PerformanceBeat[] = ["peek","dream","bright","hum","ponder","bored","doze","sleep"];
const unit = (v: number) => Math.max(0, Math.min(1, v));
const own = (table: object, key: string) => Object.prototype.hasOwnProperty.call(table,key);

export class PetLife {
  automatic = true;
  warmth = 0;
  irritation = 0;
  curiosity = .45;
  energy = .75;
  familiarity = 0;
  private lastTick: number;
  private nextBeat: number;
  private lastInteraction: number;
  private lastPeer = -Infinity;
  private nextWork = 0;
  private previous?: PerformanceBeat;
  private active?: PerformanceBeat;
  private expiry = 0;
  private queued?: Cue;
  private lastPoke = -Infinity;
  private pokes = 0;
  private key: string;
  private readonly random: () => number;
  private readonly hour: () => number;
  private readonly clock: () => number;
  private readonly storage?: Pick<Storage, "getItem"|"setItem">;

  readonly role: "kuro"|"yumi";

  constructor(role: "kuro"|"yumi", random = Math.random, clock = () => performance.now(),
              hour = () => new Date().getHours(), storage?: Pick<Storage,"getItem"|"setItem">) {
    this.role = role;
    this.random = random;
    this.clock = clock;
    this.hour = hour;
    this.storage = storage;
    this.key = "pet.familiarity.v1." + role;
    try {
      const value = Number(storage?.getItem(this.key));
      if (Number.isFinite(value)) this.familiarity = unit(value);
    } catch { /* Storage can be disabled. */ }
    this.lastTick = this.lastInteraction = clock();
    this.nextBeat = this.lastTick + 10000 + 12000 * random();
    this.energy = this.daylight();
  }

  private daylight() {
    const h = this.hour();
    return h >= 23 || h < 6 ? .27 : h < 8 || h >= 21 ? .55 : .87;
  }

  duration(beat: PerformanceBeat) { return performances[beat]; }

  tick() {
    const now = this.clock();
    const seconds = (now - this.lastTick) / 1000;
    if (seconds < .25) return;
    this.lastTick = now;
    this.warmth *= Math.exp(-seconds / 720);
    this.irritation *= Math.exp(-seconds / 40);
    this.curiosity = .45 + (this.curiosity - .45) * Math.exp(-seconds / 80);
    const target = this.daylight() - .14 * unit((now - this.lastInteraction) / 1800000);
    this.energy += (target - this.energy) * (1 - Math.exp(-seconds / 300));
    if (now >= this.expiry) this.active = undefined;
    if (this.queued && now >= this.queued.until) this.queued = undefined;
  }

  touch(zone: string) {
    const now = this.clock();
    this.lastInteraction = now;
    this.energy = unit(this.energy + .045);
    if (this.queued?.preview) this.queued = undefined;
    if (zone === "cheek" || zone === "nose") {
      this.pokes = now - this.lastPoke < 1700 ? this.pokes + 1 : 1;
      this.lastPoke = now;
      if (this.pokes >= 3) this.irritation = unit(this.irritation + .46);
    } else if (zone === "pat" || zone === "stroke") {
      this.pokes = 0;
      this.irritation = unit(this.irritation - .75);
      this.warmth = unit(this.warmth + .16 + this.familiarity * .1);
      // One bounded scalar per character. Never store coordinates or a touch log.
      this.familiarity = unit(this.familiarity + .012);
      try { this.storage?.setItem(this.key, this.familiarity.toFixed(3)); } catch { /* In-memory only. */ }
    } else this.curiosity = unit(this.curiosity + .16);
  }

  preview(name: string) {
    if (automatic.some(v => v === name) || name === "wake") {
      this.queued = { beat:name as PerformanceBeat, until:this.clock()+1500, preview:true };
    }
  }

  peer(side: number) {
    const now = this.clock();
    if (!this.automatic || this.active || this.queued || now - this.lastPeer < 90000 ||
        now - this.lastInteraction < 2500 || (side !== 1 && side !== -1)) return;
    this.lastPeer = now;
    this.queued = {beat:"peer", side, until:now+2400};
  }

  activity(name: string) {
    const now = this.clock();
    if (own(work,name)) {
      const beat = work[name as keyof typeof work];
      if (this.active !== beat || now >= this.expiry) this.nextWork = now;
      this.active = beat;
      this.expiry = now + 25000;
      return;
    }
    if (name === "idle") { this.active = undefined; return; }
    if (!own(results,name)) return;
    const beat = results[name as keyof typeof results];
    if (!name.startsWith("experiment-") && name !== "peer") this.active = undefined;
    if (beat === "celebrate") this.warmth = unit(this.warmth + .35);
    if (beat === "puzzled" || beat === "peer") this.curiosity = unit(this.curiosity + .4);
    if (this.automatic && !this.queued?.preview) this.queued = {beat, until:now+8000};
  }

  take(interacting: boolean, quiet: boolean): Cue | undefined {
    const now = this.clock();
    if (this.queued && this.queued.until > now && (!interacting || this.queued.preview)) {
      const cue = this.queued;
      this.queued = undefined;
      if (this.automatic || cue.preview) return cue;
    }
    if (interacting || !this.automatic) return;
    if (this.active && now < this.expiry) {
      if (now < this.nextWork) return;
      this.nextWork = now + (performances[this.active]+.85) * 1000;
      return {beat:this.active, until:this.expiry};
    }
    if (!quiet || now < this.nextBeat) return;
    const sleepy = 1 - this.energy;
    const weights = [1 + this.curiosity, 1, .65 + 2*this.warmth, .7 + this.warmth + (this.role==="yumi" ? .5 : 0),
      .75 + this.curiosity, .6 + this.irritation, .1 + 2*sleepy, sleepy > .55 && now-this.lastInteraction>60000 ? 1.9 : 0];
    const pool = weights.map((weight,i) => automatic[i] === this.previous ? 0 : weight);
    let pick = this.random() * pool.reduce((a,b) => a+b,0);
    const beat = automatic[pool.findIndex(w => (pick -= w) < 0)] ?? "dream";
    this.previous = beat;
    this.nextBeat = now + (24 + this.random()*36 + performances[beat])*1000;
    return {beat, until:this.nextBeat};
  }

  snapshot() {
    const pct = (n: number) => Math.round(n * 100);
    return { warmth:pct(this.warmth), energy:pct(this.energy), curiosity:pct(this.curiosity),
      irritation:pct(this.irritation), familiarity:pct(this.familiarity), work:this.active ?? null };
  }
}
