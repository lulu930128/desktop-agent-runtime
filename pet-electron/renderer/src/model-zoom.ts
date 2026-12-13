// The main-process transform already persists zoom with the actor and model.
// All file:// renderers share localStorage and 1.0 is a legitimate selection.
export function resolveInitialZoomScale(configZoomScale: unknown): number {
  const value = Number(configZoomScale);
  return Number.isFinite(value) && value > 0 ? value : 1;
}
