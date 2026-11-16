export const MUSIC_CUTOFF_SECONDS = 240;
export const MUSIC_END_FADE_MS = 1000;
export const MUSIC_FADE_START_OFFSET_SECONDS = 2;
export const BACKGROUND_TAIL_MS = 6000;
export const BACKGROUND_FADE_IN_MS = 1500;
export const BACKGROUND_CROSSFADE_MS = 1500;
export const BACKGROUND_AD_MAX_VOLUME = 0.04;

function getMusicSourceEndSeconds(durationSeconds) {
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) return null;
  return Math.min(durationSeconds, MUSIC_CUTOFF_SECONDS);
}

export function getMusicPlaybackEndSeconds(durationSeconds) {
  const sourceEndSeconds = getMusicSourceEndSeconds(durationSeconds);
  if (sourceEndSeconds === null) return null;
  const fadeStartSeconds = Math.max(0, sourceEndSeconds - MUSIC_FADE_START_OFFSET_SECONDS);
  const fadeDurationSeconds = Math.min(
    MUSIC_END_FADE_MS / 1000,
    sourceEndSeconds - fadeStartSeconds
  );
  return fadeStartSeconds + fadeDurationSeconds;
}

export function getMusicFadeStartSeconds(durationSeconds) {
  const sourceEndSeconds = getMusicSourceEndSeconds(durationSeconds);
  if (sourceEndSeconds === null) return null;
  return Math.max(0, sourceEndSeconds - MUSIC_FADE_START_OFFSET_SECONDS);
}

export function getMusicEndFadeProgress(currentTimeSeconds, durationSeconds) {
  if (!Number.isFinite(currentTimeSeconds)) return 0;
  const endSeconds = getMusicPlaybackEndSeconds(durationSeconds);
  const startSeconds = getMusicFadeStartSeconds(durationSeconds);
  if (endSeconds === null || startSeconds === null) return 0;
  const fadeSeconds = Math.min(MUSIC_END_FADE_MS / 1000, endSeconds - startSeconds);
  if (fadeSeconds <= 0) return currentTimeSeconds >= endSeconds ? 1 : 0;
  return Math.max(0, Math.min(1, (currentTimeSeconds - startSeconds) / fadeSeconds));
}

export function getBackgroundBedVolume(musicVolume, adVolume) {
  const music = Number.isFinite(musicVolume) ? Math.max(0, Math.min(1, musicVolume)) : 0;
  const ad = Number.isFinite(adVolume) ? Math.max(0, Math.min(1, adVolume)) : 0;
  return Math.max(0, Math.min(BACKGROUND_AD_MAX_VOLUME, music * 0.12, ad * 0.20));
}

export function hasBackgroundTailElapsed(elapsedMs) {
  return Number.isFinite(elapsedMs) && elapsedMs >= BACKGROUND_TAIL_MS;
}

export function getAudioFadeProgress(elapsedMs, durationMs) {
  if (!Number.isFinite(elapsedMs) || !Number.isFinite(durationMs) || durationMs <= 0 || elapsedMs <= 0) {
    return 0;
  }
  return Math.max(0, Math.min(1, elapsedMs / durationMs));
}

export function getAudioCrossfadeProgress(elapsedMs) {
  return getAudioFadeProgress(elapsedMs, BACKGROUND_CROSSFADE_MS);
}
