import {
  registerMediaSessionActions,
  setMediaSessionPlaybackState,
  setPlaybackAudioSession,
} from "./mobilePlayback";

describe("mobile playback integration", () => {
  test("requests the native playback audio session when supported", () => {
    const navigatorMock = { audioSession: { type: "auto" } };
    expect(setPlaybackAudioSession(navigatorMock)).toBe(true);
    expect(navigatorMock.audioSession.type).toBe("playback");
  });

  test("gracefully skips AudioSession on browsers that do not expose it", () => {
    expect(setPlaybackAudioSession({})).toBe(false);
    expect(setPlaybackAudioSession(null)).toBe(false);
  });

  test("updates the operating system media playback state", () => {
    const session = { playbackState: "none" };
    setMediaSessionPlaybackState(session, true);
    expect(session.playbackState).toBe("playing");
    setMediaSessionPlaybackState(session, false);
    expect(session.playbackState).toBe("paused");
  });

  test("registers lock-screen play, pause and stop controls and cleans them up", () => {
    const handlers = {};
    const session = {
      setActionHandler: jest.fn((action, handler) => {
        handlers[action] = handler;
      }),
    };
    const onPlay = jest.fn();
    const onPause = jest.fn();

    const cleanup = registerMediaSessionActions(session, { onPlay, onPause });
    handlers.play();
    handlers.pause();
    handlers.stop();

    expect(onPlay).toHaveBeenCalledTimes(1);
    expect(onPause).toHaveBeenCalledTimes(2);
    expect(session.setActionHandler).toHaveBeenCalledWith("play", onPlay);
    expect(session.setActionHandler).toHaveBeenCalledWith("pause", onPause);

    cleanup();
    expect(session.setActionHandler).toHaveBeenCalledWith("play", null);
    expect(session.setActionHandler).toHaveBeenCalledWith("pause", null);
    expect(session.setActionHandler).toHaveBeenCalledWith("stop", null);
  });

  test("ignores browsers without Media Session action handlers", () => {
    expect(registerMediaSessionActions(null)).toEqual(expect.any(Function));
    expect(registerMediaSessionActions({})).toEqual(expect.any(Function));
  });
});
