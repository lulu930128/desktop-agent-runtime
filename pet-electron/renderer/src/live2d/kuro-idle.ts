import type { CubismModel } from "@framework/model/cubismmodel";
import type { ModelScreenBounds } from "./model-screen-geometry";
import type { PetLife, PerformanceBeat } from "./pet-life";

// Kuro's authored axes, in degrees and native slider units. Eye closure
// multiplies the natural blink so a glance cannot reopen a blinking eye.
const axes = ["AngleX", "AngleY", "AngleZ", "BodyAngleX", "BodyAngleY", "BodyAngleZ",
  "EyeBallX", "EyeBallY", "EyeLOpen", "EyeROpen", "EyeLSmile", "EyeRSmile",
  "MouthForm", "BrowLY", "BrowRY", "Cheek", "6"];
const ease = (x: number) => {
  const u = Math.max(0, Math.min(1, x));
  return u * u * (3 - 2 * u);
};
const clamp = (x: number) => Math.max(-1, Math.min(1, x));
const beats = ["curious", "reading", "smile", "stretch", "glance"] as const;
type Touch = "ear" | "pat" | "stroke" | "cheek" | "nose" | "collar" | "sleeve" | "notice";
type Beat = typeof beats[number] | "pointer" | "quiet" | Touch | PerformanceBeat;
const symbols: Partial<Record<Beat,string>> = {
  pat:"heart", stroke:"heart", ear:"exclamation", nose:"question", cheek:"sweat",
  doze:"sleep", sleep:"sleep", hum:"notes", bored:"ellipsis", ponder:"question",
  bright:"stars", wake:"exclamation", peer:"light", land:"sweat", dizzy:"stars",
  study:"paper", write:"paper", wait:"ellipsis", celebrate:"light", puzzled:"question"
};

// The renderer has already checked the visible mesh. Coordinates use the
// current projected silhouette, including the active outfit and zoom.
export function kuroContact(x: number, y: number, box: ModelScreenBounds | null, hood: boolean) {
  if (!box || box.width <= 0 || box.height <= 0) return null;
  const u = (x - box.left) / box.width;
  const v = (y - box.top) / box.height;
  if (!(u >= 0 && u <= 1 && v >= 0 && v <= 1)) return null;
  const edge = Math.abs(u - .5);
  const zone: Touch = hood && v < .09 && edge > .15 ? "ear" :
    v < .145 ? "pat" : v < .25 ? (edge < .075 ? "nose" : "cheek") :
    v < .37 && edge < .19 ? "collar" : v < .59 && edge >= .19 ? "sleeve" : "notice";
  return { zone, side: u < .5 ? -1 : 1, width: box.width };
}

export class KuroIdle {
  life?: PetLife;
  attention = "";
  nativePreview = false;
  private touching = false;
  private previewing = false;
  private dragForce = 0;
  private dropping = false;
  private woke = false;
  enabled = false;
  private indices: number[] = [];
  private values = axes.map(() => 0);
  private beat: Beat = "quiet";
  private last = -1;
  private remaining: number[] = [];
  private elapsed = 0;
  private duration = 1.6;
  private side = 1;
  private strength = 1;
  private phase = 0;
  private pointerX = 0;
  private pointerY = 0;
  private nextLook: number;
  private lookUntil = 0;
  private stroking = false;
  private strokeX = 0;
  private lastTouch = -Infinity;
  private repeated = false;
  private lastPoint?: { x: number; y: number };

  private readonly random: () => number;
  private readonly clock: () => number;
  constructor(random = Math.random, clock = () => performance.now()) {
    this.random = random;
    this.clock = clock;
    this.nextLook = clock() + this.lookInterval();
  }

  private lookInterval() { return (30 + this.random() * 30) * 60_000; }

  touch(zone: Touch, side: number) {
    if (!this.enabled) return;
    const now = this.clock();
    this.woke = this.beat === "sleep" || this.beat === "doze";
    this.life?.touch(zone);
    this.touching = true;
    this.previewing = false;
    this.repeated = this.beat === zone && now - this.lastTouch < 1150;
    this.lastTouch = now;
    this.stroking = zone === "stroke";
    this.strokeX = 0;
    this.beat = zone;
    this.side = side;
    this.elapsed = 0;
    this.duration = zone === "stroke" ? 4 : zone === "pat" ? 2.25 : 1.65;
    this.strength = .88 + this.random() * .12;
  }

  stroke(delta: number) {
    if (this.stroking) this.strokeX = clamp(delta);
  }

  release(cancelled: boolean) {
    if (!this.stroking) return;
    this.stroking = false;
    if (cancelled) this.quiet(1.4);
    else this.elapsed = Math.max(this.elapsed, this.duration - .85);
  }

  bind(model: CubismModel) {
    const ids = new Map<string, number>();
    for (let i = 0; i < model.getParameterCount(); i++) {
      ids.set(model.getParameterId(i).getString(), i);
    }
    const alias: Record<string,string> = this.life?.role === "yumi" ? {
      EyeLOpen:"EyeOpenL", EyeROpen:"EyeOpenR", EyeLSmile:"EyeSmileL", EyeRSmile:"EyeSmileR",
      BrowLY:"BrowYL", BrowRY:"BrowYR", Cheek:"smileshy", "6":""
    } : {};
    this.indices = axes.map(name => ids.get("Param" + (alias[name] ?? name)) ?? -1);
  }

  landed(force: number) {
    this.dragForce = clamp(force);
    this.dropping = true;
  }

  effect() {
    if (!this.enabled) return null;
    if (this.touching && this.woke) return "exclamation";
    if (this.touching && (this.life?.irritation ?? 0) > .38) return "irritation";
    return symbols[this.beat] ?? null;
  }

  pointer(x: number, y: number, bounds: ModelScreenBounds | null) {
    if (!this.enabled || this.life?.automatic === false || !bounds || bounds.width <= 0 || bounds.height <= 0 ||
        !Number.isFinite(x) || !Number.isFinite(y)) return;
    if (this.lastPoint && Math.hypot(x - this.lastPoint.x, y - this.lastPoint.y) < 3) return;
    this.lastPoint = { x, y };
    const dx = (x - bounds.left) / bounds.width - .5;
    const dy = .17 - (y - bounds.top) / bounds.height;
    if (Math.abs(dx) > .98 || Math.abs(dy) > .55) return;
    const now = this.clock();
    if (this.beat !== "pointer") {
      if (now < this.nextLook || now - this.lastTouch < 5000 || this.beat !== "quiet") return;
      this.beat = "pointer";
      this.elapsed = 0;
      this.lookUntil = now + 2200;
      this.nextLook = now + this.lookInterval();
    }
    this.pointerX = clamp(dx / .66);
    this.pointerY = clamp(dy / .38);
  }

  prepareNativePreview() {
    this.stroking = this.dropping = false;
    this.quiet(6.3);
  }

  private choose() {
    // Yuki's original Cubism breath controller supplies the baseline pose.
    if (this.life?.role === "yumi") { this.quiet(3); return; }
    // Avoid repeating a beat. Each one resolves to a quiet pose before the next.
    if (!this.remaining.length) this.remaining = beats.map((_, i) => i);
    const choices = this.remaining.filter(index => index !== this.last);
    this.last = choices[Math.floor(this.random() * choices.length)];
    this.remaining.splice(this.remaining.indexOf(this.last), 1);
    this.beat = beats[this.last];
    this.duration = (this.beat === "reading" ? 4 : 2.6) + this.random() * 1.6;
    this.elapsed = 0;
    this.side = this.random() < .5 ? -1 : 1;
    this.strength = .8 + this.random() * .2;
  }

  private quiet(seconds: number) {
    this.touching = this.previewing = this.woke = false;
    this.beat = "quiet";
    this.elapsed = 0;
    this.duration = seconds;
  }

  apply(model: CubismModel, seconds: number) {
    const dt = Math.min(.1, Math.max(0, seconds));
    this.phase += dt;
    this.elapsed += dt;
    const life = this.life;
    life?.tick();
    // A follow-up work phase can arrive immediately after an experiment result.
    const reacting = this.beat === "celebrate" || this.beat === "puzzled" ||
      this.beat === "relief" || this.beat === "peer";
    const cue = this.enabled && !this.dropping &&
      life?.take(this.touching || this.previewing || reacting || this.nativePreview, this.beat === "quiet");
    if (!this.enabled) {
      this.stroking = false;
      this.dropping = false;
      this.quiet(1.4);
    } else if (this.dropping) {
      this.dropping = false;
      this.quiet(1);
      this.beat = Math.abs(this.dragForce) > .7 ? "dizzy" : "land";
      this.duration = life?.duration(this.beat) ?? 1.2;
      this.side = Math.sign(this.dragForce) || 1;
    } else if (cue && life) {
      this.quiet(life.duration(cue.beat));
      this.stroking = false;
      this.beat = cue.beat;
      this.previewing = !!cue.preview;
      this.side = cue.side ?? (this.random() < .5 ? -1 : 1);
      this.strength = .9;
    } else if (life?.automatic === false && !this.previewing && !this.touching) {
      this.quiet(1.4);
    } else if (this.beat === "pointer") {
      if (this.clock() >= this.lookUntil) this.quiet(3);
    } else if (this.elapsed >= this.duration) {
      this.stroking = false;
      if (this.beat === "doze" || this.beat === "sleep") {
        this.quiet(2.1);
        this.beat = "wake";
      } else if (this.beat === "quiet") this.choose();
      else this.quiet(2.2 + this.random() * 4.8);
    }

    const t = this.elapsed / this.duration;
    const s = this.side;
    const envelope = (start: number, rise: number, end: number, fall: number) =>
      ease((t - start) / rise) * ease((end - t) / fall);
    const eyes = envelope(0, .05, .78, .09);
    const head = envelope(.045, .21, .94, .24) * this.strength;
    const torso = envelope(.12, .27, 1, .32);
    let x = 0, y = 0, tilt = 0, gazeX = 0, gazeY = 0, close = 0;
    let lean = 0, lift = 0, smile = 0, brow = 0;
    let blush = 0, wink = 0, mouth = 0;
    const recoil = envelope(0, .065, .36, .24);
    const settle = envelope(.12, .2, .96, .36);
    switch (this.beat) {
      case "sleep":
      case "doze": {
        const deep = this.beat === "sleep";
        const nod = deep ? envelope(0,.11,1,.06) :
          envelope(0,.22,.47,.08) + envelope(.46,.28,1,.06);
        close = Math.min(1,nod * 1.35);
        y = -nod * (deep ? 15 : 19) + Math.sin(this.elapsed * 1.8) * 1.8;
        tilt = s * nod * 11; lift = -4 * nod; lean = s * nod * 2;
        break;
      }
      case "wake":
        y = 16 * recoil - 5 * settle; tilt = s * 6 * recoil;
        brow = .72 * recoil; gazeX = s * .55 * Math.sin(t * 10) * eyes;
        close = envelope(.31,.04,.47,.09); lift = 4 * recoil;
        break;
      case "hum": {
        const rhythm = Math.sin(this.elapsed * 4.5);
        tilt = rhythm * 10 * head; x = s * 5 * torso;
        y = (3 + 3 * Math.cos(this.elapsed * 9)) * head;
        lean = 3 * Math.sin(this.elapsed * 4.5 - .6) * torso;
        smile = (.57 + .2 * rhythm) * head; close = envelope(.22,.1,.74,.14);
        mouth = .15 * Math.sin(this.elapsed * 8) * head;
        break;
      }
      case "peek":
      case "peer":
        gazeX = s * .77 * eyes;
        x = s * (this.beat === "peer" ? 21 : 8) * head;
        tilt = -s * 7 * head; lean = s * 3.8 * torso;
        y = -5 * envelope(.53,.08,.8,.15); smile = .48 * settle;
        break;
      case "dream":
      case "bored":
        gazeY = (this.beat === "dream" ? .45 : -.36) * eyes;
        close = (.26 + .72 * envelope(.42,.07,.64,.09)) * head;
        tilt = s * 12 * head; y = 15 * gazeY; lean = -s * 3 * torso;
        mouth = -.23 * settle; break;
      case "ponder":
      case "puzzled":
        gazeX = s * .47 * eyes; gazeY = .43 * eyes;
        x = s * 9 * head; tilt = -s * (this.beat === "ponder" ? 10 : 17) * head;
        brow = .4 * settle; mouth = -.36 * head; close = .18 * settle;
        break;
      case "bright":
      case "celebrate":
      case "relief":
        smile = .88 * settle; blush = .46 * settle; close = envelope(.19,.1,.7,.15);
        y = (this.beat === "relief" ? -8 : 10) * head;
        tilt = s * 9 * head; lift = 4 * recoil; break;
      case "land":
      case "dizzy": {
        const shake = Math.sin(t * (this.beat === "land" ? 7 : 17)) * Math.exp(-3.6*t);
        tilt = -this.dragForce * 24 * shake; x = 10 * this.dragForce * shake;
        y = -10 * recoil; lift = -4 * recoil; close = .81 * recoil;
        gazeX = -s * shake; mouth = -.24 * settle; break;
      }
      case "wait":
        gazeX = Math.sin(t * 9) * .42 * eyes; y = -6 * head;
        x = gazeX * 12; brow = .26 * head; break;
      case "write":
        gazeX = s * Math.sin(t * 13) * .38 * eyes;
        y = (-12 + Math.sin(t * 20) * 1.7) * head;
        x = 9 * gazeX; tilt = s * 6 * torso; gazeY = -.58 * eyes;
        break;
      case "pat":
      case "stroke": {
        const rub = this.beat === "stroke";
        const p = rub ? envelope(0, .08, 1, .21) : head;
        const direction = rub ? this.strokeX : s * .55;
        tilt = -12 * direction * p;
        y = -8 * recoil + (rub ? 7 + 2 * Math.sin(this.elapsed * 5) : 5) * p;
        x = direction * 7 * p;
        close = rub ? p : envelope(.04, .1, .69, .19);
        smile = .9 * p; blush = (rub || this.repeated ? .65 : .32) * p;
        lift = -2 * recoil + 1.5 * p; lean = direction * 3 * p;
        break;
      }
      case "ear":
        tilt = s * (16 * recoil - 9 * settle);
        gazeX = s * .55 * eyes; gazeY = .62 * eyes;
        brow = .54 * recoil; y = 9 * settle; x = s * 8 * settle;
        close = .86 * recoil; smile = .37 * settle;
        break;
      case "cheek":
        x = -s * 13 * recoil + s * 8 * settle;
        tilt = s * 11 * recoil - s * 5 * settle; lean = -s * 3 * recoil;
        gazeX = s * .55 * eyes; wink = envelope(0, .07, .49, .17);
        close = this.repeated ? wink : 0;
        smile = .68 * settle; blush = (this.repeated ? .85 : .45) * settle;
        break;
      case "nose":
        close = envelope(0, .05, .23, .12) + envelope(.24, .05, .44, .13);
        y = 10 * recoil - 5 * settle; brow = .62 * recoil;
        gazeY = -.38 * eyes; mouth = -.26 * recoil; smile = .45 * settle;
        break;
      case "sleeve":
      case "collar":
      case "notice": {
        const sleeve = this.beat === "sleeve";
        const turn = this.beat === "collar" ? 0 : s;
        gazeX = turn * .64 * eyes; gazeY = -.7 * eyes;
        y = -14 * head + 3 * recoil; x = turn * 13 * head;
        tilt = -turn * 8 * head; lean = turn * (sleeve ? 5 : 2) * torso;
        brow = .29 * recoil; smile = (sleeve ? .48 : .25) * settle;
        if (this.beat === "collar") blush = .4 * settle;
        break;
      }
      case "curious":
        gazeX = s * .36 * eyes; gazeY = .29 * eyes;
        x = s * 11 * head; y = 8 * head; tilt = -s * 13 * head;
        lean = s * 3 * torso; brow = .31 * head; smile = .25 * torso;
        break;
      case "study":
      case "reading":
        gazeX = (-.48 + .89 * ease((t - .19) / .37) - .51 * ease((t - .6) / .06)) * eyes;
        gazeY = -.54 * eyes; x = 9 * gazeX; y = -13 * head;
        tilt = s * 5 * head; lift = -3.4 * torso; close = .17 * head;
        break;
      case "smile":
        close = envelope(.19, .07, .57, .14);
        smile = .83 * head; tilt = s * 10 * torso;
        y = 4 * head - 10 * envelope(.21, .13, .59, .19);
        lean = -s * 2 * torso;
        break;
      case "stretch":
        y = 15 * head; tilt = s * 8 * head; lift = 5.5 * torso;
        close = envelope(.1, .11, .67, .17);
        smile = .32 * head; lean = s * 3.8 * torso;
        break;
      case "glance":
        x = s * 18 * head; gazeX = s * .68 * eyes;
        tilt = -s * 4 * head; y = -4 * head; lean = s * 4.5 * torso;
        brow = .21 * head;
        break;
      case "pointer":
        gazeX = this.pointerX * .64; gazeY = this.pointerY * .55;
        x = 16 * this.pointerX; y = 11 * this.pointerY;
        tilt = -7 * this.pointerX; lean = 2.7 * this.pointerX;
        smile = .38; brow = .2;
        break;
    }
    if (life && this.enabled) {
      if (this.woke) { brow += .45 * recoil; y += 11 * recoil; }
      const annoyed = life.irritation * (this.touching ? settle : .32);
      smile *= 1 - annoyed;
      mouth -= .55 * annoyed;
      brow -= .42 * annoyed;
      if (this.beat === "quiet" && life.automatic) {
        smile += life.warmth * .29;
        close += (1-life.energy) * .1;
      }
      if (this.beat === "pat" || this.beat === "stroke") {
        tilt *= 1 + life.familiarity * .27;
        blush += life.familiarity * .19 * settle;
      }
    }
    // Kuro's profile already supplies listen/ponder. Yumi's native library
    // has no dialogue tracks. Use the bound axes and their existing damping
    // while idle is parked, never the mouth or the blink channels.
    if (!this.enabled && life) {
      if (this.attention === "preparing") {
        y = 2.4;
        gazeY = .1;
        tilt = life.role === "yumi" ? 2 : -2;
      } else if (life.role === "yumi" && this.attention === "listening") {
        tilt = 5;
        gazeY = .08;
        y = 1.8 + .7 * Math.sin(this.phase * 2);
      } else if (life.role === "yumi" && this.attention === "thinking") {
        const glance = .8 + .2 * Math.cos(this.phase * 1.6);
        gazeX = -.34 * glance;
        gazeY = .21 * glance;
        x = -6 * glance;
        tilt = -3;
      }
    }
    const procedural = this.enabled && life?.role !== "yumi";
    const breath = procedural ? Math.sin(this.phase * 1.63 + .32 * Math.sin(this.phase * .47)) : 0;
    const sway = procedural ? Math.sin(this.phase * .79) + .6 * Math.sin(this.phase * .32) : 0;
    const target = [x + sway * 2, y + breath * 1.6, tilt + sway * 1.9, lean + sway,
      lift + breath * .65, -lean * .56, gazeX, gazeY,
      s > 0 ? Math.max(wink, close) : close, s < 0 ? Math.max(wink, close) : close,
      smile, smile, smile * .65 + mouth, brow, brow * .74, blush, blush * .68];
    for (let i = 0; i < this.indices.length; i++) {
      const index = this.indices[i];
      if (index < 0) continue;
      const lag = !this.enabled ? .085 : i < 3 ? .14 : i < 6 ? .24 : i < 10 ? .038 : .1;
      this.values[i] += (target[i] - this.values[i]) * (1 - Math.exp(-dt / lag));
      if (i >= 3 && i < 6) continue;
      const v = this.values[i];
      if (Math.abs(v) < .0001) continue;
      const base = model.getParameterValueByIndex(index);
      model.setParameterValueByIndex(index, i === 8 || i === 9 ? base * (1 - v) : base + v);
    }
  }

  // Kuro's physics settings 3–5 replace the three body angles at 100% weight.
  // Keep that follow-through and add only a fraction of the weight shift.
  afterPhysics(model: CubismModel) {
    for (let i = 3; i < 6; i++) {
      const index = this.indices[i];
      if (index < 0 || Math.abs(this.values[i]) < .0001) continue;
      const base = model.getParameterValueByIndex(index);
      const room = Math.max(0, 1 - Math.abs(base) / 10);
      model.setParameterValueByIndex(index, base + this.values[i] * .55 * room);
    }
  }

  snapshot() { return this.enabled ? this.beat : "paused"; }
}
