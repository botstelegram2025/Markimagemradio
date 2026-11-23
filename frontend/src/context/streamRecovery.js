export const STREAM_STALL_TIMEOUT_MS = 18000;
const STREAM_RETRY_BASE_MS = 1000;
const STREAM_RETRY_MAX_MS = 15000;

export function getStreamRetryDelay(attempt) {
  const safeAttempt = Number.isFinite(attempt) ? Math.max(0, Math.floor(attempt)) : 0;
  return Math.min(
    STREAM_RETRY_MAX_MS,
    STREAM_RETRY_BASE_MS * (2 ** Math.min(safeAttempt, 4))
  );
}
