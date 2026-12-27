// Coordinates are desktop DIPs. Stay on the current work area, clear of
// other pets and the cursor, and within one short step of the user's anchor.
function clearPath({ area, bounds, peers, anchor, cursor }, homeX, x) {
  if (!bounds || !area || !cursor || peers.some(p => !p)) return false;
  const { left, top, right, bottom } = bounds;
  if (!(left < right && top < bottom && left >= area.x && right <= area.x + area.width &&
        top >= area.y && bottom <= area.y + area.height)) return false;
  const dx = x - anchor.x;
  const min = Math.min(left, left + dx), max = Math.max(right, right + dx);
  if (Math.abs(x - homeX) > 88 || left + dx < area.x + 12 || right + dx > area.x + area.width - 12) return false;
  if (cursor.x > min - 80 && cursor.x < max + 80 && cursor.y > top - 80 && cursor.y < bottom + 80) return false;
  return !peers.some(p => p.left < max + 28 && p.right > min - 28 &&
    p.bottom > top - 28 && p.top < bottom + 28);
}

function stepTarget(state, homeX, random) {
  const preferred = random() < .5 ? -1 : 1;
  const distance = Math.round(36 + random() * 36);
  for (const direction of [preferred, -preferred]) {
    const x = state.anchor.x + direction * distance;
    if (clearPath(state, homeX, x)) return x;
  }
  return null;
}

function createExploration({ sample, move, travel = () => {}, random = Math.random, clock = Date.now, schedule = setTimeout }) {
  let timer, homeX, active = false, flight, manual = false, waitUntil = 0;
  function next(delay) {
    clearTimeout(timer);
    if (active || manual) {
      timer = schedule(tick, delay);
      timer.unref?.();
    }
  }
  function interrupt(resetHome = false) {
    if (resetHome) homeX = undefined;
    if (flight) travel(false);
    flight = null;
    manual = false;
    next((30 + random() * 30) * 60_000);
  }
  function tick() {
    if (!active && !manual) return;
    const s = sample(manual);
    if (!s) return interrupt();
    if (!flight) {
      homeX ??= s.anchor.x;
      const target = stepTarget(s, homeX, random);
      // Give the pointer a moment to leave the context menu. Never resume
      // a trip that was interrupted after the first step.
      if (target === null && manual && clock() < waitUntil) return next(150);
      if (target === null) return interrupt();
      travel(true);
      flight = { from: s.anchor.x, target, started: clock(), revision: s.revision, area: s.area };
    }
    const { revision, started, from, target, area } = flight;
    const elapsed = clock() - started;
    if (revision !== s.revision || elapsed < 0 || elapsed > 2450 ||
        !["x", "y", "width", "height"].every(key => area[key] === s.area[key])) return interrupt();
    // Recheck the remaining path when another pet or the pointer moves.
    if (!s.bounds) return next(40);
    if (!clearPath(s, homeX, target)) return interrupt();
    const t = Math.min(1, elapsed / 2100);
    const x = from + Math.round((target - from) * t * t * (3 - 2 * t));
    if (s.anchor.x !== x) flight.revision = move(x, s.anchor.y);
    if (t === 1) return interrupt();
    next(40);
  }
  return {
    once() {
      interrupt(true);
      manual = true;
      waitUntil = clock() + 1800;
      next(400);
    },
    configure(enabled, first = true) {
      if (flight) travel(false);
      manual = false;
      active = enabled;
      homeX = undefined;
      flight = null;
      if (active && first) next(3000);
      else interrupt();
    },
    interrupt
  };
}

module.exports = { createExploration, stepTarget };
