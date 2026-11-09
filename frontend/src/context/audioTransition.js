export const BACKGROUND_TAIL_MS = 6000;
export const BACKGROUND_CROSSFADE_MS = 1500;

export function hasBackgroundTailElapsed(elapsedMs) {
  return Number.isFinite(elapsedMs) && elapsedMs >= BACKGROUND_TAIL_MS;
}

export function getAudioCrossfadeProgress(elapsedMs) {
  if (!Number.isFinite(elapsedMs) || elapsedMs <= 0) return 0;
  return Math.max(0, Math.min(1, elapsedMs / BACKGROUND_CROSSFADE_MS));
}
