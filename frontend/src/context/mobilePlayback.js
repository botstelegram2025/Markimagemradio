export function setPlaybackAudioSession(navigatorObject = (typeof navigator !== "undefined" ? navigator : null)) {
  try {
    const audioSession = navigatorObject?.audioSession;
    if (!audioSession) return false;
    audioSession.type = "playback";
    return audioSession.type === "playback";
  } catch {
    // AudioSession is not available in every mobile browser.
    return false;
  }
}

export function setMediaSessionPlaybackState(mediaSession, playing) {
  try {
    if (!mediaSession) return;
    mediaSession.playbackState = playing ? "playing" : "paused";
  } catch {
    // Media Session is an optional enhancement; audio playback remains native.
  }
}

export function registerMediaSessionActions(mediaSession, { onPlay, onPause } = {}) {
  if (!mediaSession || typeof mediaSession.setActionHandler !== "function") {
    return () => {};
  }

  const actions = [
    ["play", onPlay],
    ["pause", onPause],
    ["stop", onPause],
  ];
  const registered = [];

  for (const [action, handler] of actions) {
    if (typeof handler !== "function") continue;
    try {
      mediaSession.setActionHandler(action, handler);
      registered.push(action);
    } catch {
      // Ignore unsupported actions on older browser versions.
    }
  }

  return () => {
    for (const action of registered) {
      try {
        mediaSession.setActionHandler(action, null);
      } catch {
        // Ignore cleanup failures for unsupported actions.
      }
    }
  };
}
