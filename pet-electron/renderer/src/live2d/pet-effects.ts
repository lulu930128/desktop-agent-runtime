import type { ModelScreenBounds } from "./model-screen-geometry";
import "./pet-effects.css";

// Fixed artwork. Activity / model strings only select an entry, never enter SVG.
const sparkle = "M0 -10 Q1 -1 8 0 Q1 1 0 10 Q-1 1 -8 0 Q-1 -1 0 -10Z";
const note = "M0 5V-11L8 -13V-8L3 -7V6C3 13 -10 14 -10 8C-10 4 -4 3 0 5Z";
const art = new Map<string, string>([
  ["heart", `
    <path fill="#ff89a0" d="M33 52C27 47 9 35 9 22C9 9 25 6 32 18C39 5 56 10 55 23C54 36 40 47 33 52Z"/>
    <path d="M16 23Q17 17 22 17" stroke="white"/>
    <path fill="#ffd16c" transform="translate(52 11) scale(.64)" d="${sparkle}"/>`],
  ["question", `
    <g transform="rotate(12 32 32)" fill="#94def4">
      <path d="M14 20C16 1 51 1 50 21C50 33 36 32 36 40H26C25 29 39 27 39 21C39 13 25 13 24 22Z"/>
      <circle cx="31" cy="51" r="5.5"/>
    </g>`],
  ["exclamation", `
    <path fill="#ffb357" d="M24 12Q24 4 34 5Q44 5 41 14L35 39H26Z"/>
    <circle fill="#ffb357" cx="29" cy="51" r="6"/>
    <path d="M10 15L16 22M55 17L48 23"/>`],
  ["sweat", `
    <path fill="#79d9f7" d="M39 6Q60 55 30 55C8 55 10 33 39 6Z"/>
    <path stroke="white" d="M23 42Q21 36 29 28"/>`],
  ["irritation", `
    <g transform="rotate(14 32 32)" stroke="#ff7671" stroke-width="6">
      <path d="M10 26Q26 26 26 10M38 10Q38 26 54 26M54 38Q38 38 38 54M26 54Q26 38 10 38"/>
    </g>`],
  ["stars", `
    <g fill="#ffda69">
      <path transform="translate(25 33) scale(1.75)" stroke-width="1.7" d="${sparkle}"/>
      <path transform="translate(46 15)" d="${sparkle}"/>
      <path transform="translate(48 47) scale(.75)" d="${sparkle}"/>
    </g>`],
  ["sleep", `
    <path stroke="#70659c" stroke-width="5" d="M7 39H20L8 53H22M22 25H36L22 40H37M38 8H56L38 27H57"/>`],
  ["notes", `
    <path fill="#bdabff" transform="translate(21 37) rotate(-10) scale(1.3)" d="${note}"/>
    <path fill="#78dfce" transform="translate(46 23) rotate(13)" d="${note}"/>`],
  ["ellipsis", `
    <path fill="#fffaf0" d="M13 42Q5 38 5 28C5 5 59 5 59 28Q59 48 26 46L10 53Z"/>
    <path stroke-width="6" d="M19 29h.1M32 29h.1M45 29h.1"/>`],
  ["light", `
    <path fill="#ffe071" d="M24 43C24 37 16 36 16 26A16 16 0 1 1 48 26C48 36 40 37 40 43Z"/>
    <path d="M25 49H39M28 55H36M32 42V33L27 28M32 33L37 28M12 11L8 7M52 11L56 7M9 28H4M55 28H60"/>`],
  ["paper", `
    <path fill="#9ee5d0" transform="rotate(-15 32 32)" d="M14 11H45V52H14Z"/>
    <g transform="rotate(11 32 32)">
      <path fill="#fffdf5" d="M20 8H43L54 19V52H20Z"/>
      <path fill="#c6e8ff" d="M43 8V19H54Z"/>
      <path stroke="#577e93" d="M28 26H46M28 34H46M28 42H39"/>
    </g>`]
]);

export class PetEffects {
  private readonly layer: HTMLDivElement;
  private current: string | null = null;

  constructor(canvas: HTMLCanvasElement) {
    const doc = canvas.ownerDocument;
    this.layer = doc.createElement("div");
    this.layer.className = "pet-effects";
    this.layer.setAttribute("aria-hidden", "true");
    // The surface can shrink and translate. Use the native window's coordinate
    // system so the icon never changes model placement or hit testing.
    doc.body.appendChild(this.layer);
    this.layer.addEventListener("animationend", event => {
      if (event.target === this.layer.firstElementChild) this.layer.replaceChildren();
    });
  }

  update(effect: string | null, bounds: ModelScreenBounds | null): void {
    if (!effect || !bounds || !(bounds.width > 0 && bounds.height > 0) ||
        !Number.isFinite(bounds.left) || !Number.isFinite(bounds.top) || !art.has(effect)) {
      if (this.current) this.layer.replaceChildren();
      this.current = null;
      return;
    }
    if (effect !== this.current) {
      this.current = effect;
      this.layer.dataset.effect = effect;
      this.layer.innerHTML = `<svg viewBox="0 0 64 64" fill="none" stroke="#49384b"
        stroke-width="3" stroke-linecap="round" stroke-linejoin="round">${art.get(effect)}</svg>`;
    }
    // A long phase produces one short visual cue, not a repeating decoration.
    if (!this.layer.firstElementChild) return;
    const size = Math.min(76, Math.max(24, bounds.height * .077));
    const center = bounds.left + bounds.width / 2 - window.screenX;
    const top = bounds.top - window.screenY;
    const offset = Math.min(bounds.width * .4, bounds.height * .16);
    const right = center + offset + size < window.innerWidth;
    const x = right ? center + offset : center - offset - size;
    const y = top + bounds.height * .067 - size * .5;
    if (center + bounds.width / 2 < 0 || center - bounds.width / 2 > window.innerWidth ||
        y + size < 0 || y > window.innerHeight) {
      this.layer.replaceChildren();
      return;
    }
    this.layer.style.width = size + "px";
    this.layer.style.transform = `translate3d(${Math.round(Math.max(0, x))}px,${Math.round(Math.max(0, y))}px,0)`;
  }

  dispose(): void {
    this.layer.remove();
  }
}
