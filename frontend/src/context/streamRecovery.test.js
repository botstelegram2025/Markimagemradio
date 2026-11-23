import { getStreamRetryDelay, STREAM_STALL_TIMEOUT_MS } from "./streamRecovery";

describe("stream recovery policy", () => {
  test.each([
    [0, 1000],
    [1, 2000],
    [2, 4000],
    [3, 8000],
    [4, 15000],
    [5, 15000],
    [20, 15000],
  ])("uses a bounded progressive retry delay for attempt %i", (attempt, expected) => {
    expect(getStreamRetryDelay(attempt)).toBe(expected);
  });

  it("uses a stall watchdog long enough to tolerate short network fluctuations", () => {
    expect(STREAM_STALL_TIMEOUT_MS).toBe(18000);
  });

  it("normalizes negative or invalid retry attempts safely", () => {
    expect(getStreamRetryDelay(-3)).toBe(1000);
    expect(getStreamRetryDelay(Number.NaN)).toBe(1000);
  });
});
