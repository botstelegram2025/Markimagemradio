import { createContext, useContext, useEffect, useRef, useState, useCallback } from "react";
import { api, errMsg, mediaUrl } from "@/lib/api";
import { getStreamRetryDelay, STREAM_STALL_TIMEOUT_MS } from "./streamRecovery";
import {
  BACKGROUND_FADE_IN_MS,
  getAudioCrossfadeProgress,
  getAudioFadeProgress,
  getBackgroundBedVolume,
  getMusicEndFadeProgress,
  getMusicPlaybackEndSeconds,
  getMusicFadeStartSeconds,
  hasBackgroundTailElapsed,
} from "./audioTransition";
function setPlaybackAudioSession() {
  try {
    if (!navigator?.audioSession) return false;
    navigator.audioSession.type = "playback";
    return navigator.audioSession.type === "playback";
  } catch {
    return false;
  }
}

function setMediaSessionPlaybackState(session, playing) {
  try {
    if (session) session.playbackState = playing ? "playing" : "paused";
  } catch {
    // Optional browser integration.
  }
}

function registerMediaSessionActions(session, { onPlay, onPause } = {}) {
  if (!session || typeof session.setActionHandler !== "function") return () => {};
  const registered = [];
  for (const [action, handler] of [["play", onPlay], ["pause", onPause], ["stop", onPause]]) {
    if (typeof handler !== "function") continue;
    try {
      session.setActionHandler(action, handler);
      registered.push(action);
    } catch {
      // Ignore unsupported Media Session actions.
    }
  }
  return () => {
    for (const action of registered) {
      try { session.setActionHandler(action, null); } catch { /* optional API */ }
    }
  };
}

const RadioCtx = createContext(null);

function fadeAudioTo(audioElement, target, duration, timerRef) {
  if (timerRef.current) clearInterval(timerRef.current);

  return new Promise((resolve) => {
    const startVolume = audioElement.volume;
    const startedAt = Date.now();

    if (duration <= 0) {
      audioElement.volume = target;
      timerRef.current = null;
      resolve();
      return;
    }

    timerRef.current = setInterval(() => {
      const progress = Math.min(1, (Date.now() - startedAt) / duration);
      audioElement.volume = Math.max(
        0,
        Math.min(1, startVolume + (target - startVolume) * progress)
      );

      if (progress >= 1) {
        clearInterval(timerRef.current);
        timerRef.current = null;
        resolve();
      }
    }, 20);
  });
}

// Client-side transport for the server-side per-business programming engine.
export function RadioProvider({ businessId = null, publicToken = null, sharedStream = false, children, enableAdOverlap = false }) {
  const continuousStream = Boolean(publicToken || sharedStream);
  const audio = useRef(null);
  const overlayAudio = useRef(null);
  const backgroundAudio = useRef(null);
  const backgroundTrackRef = useRef(null);
  const backgroundAdRef = useRef(null);
  const tailTransitionRef = useRef(null);
  const itemRef = useRef(null);
  const mainItemRef = useRef(null);
  const overlayActiveRef = useRef(false);
  const overlayTriggeredRef = useRef(false);
  const mainEndedRef = useRef(false);
  const pendingNextRef = useRef(null);
  const pendingAdRef = useRef(null);
  const adPrefetchPromiseRef = useRef(null);
  const finishMusicRef = useRef(null);
  const fadeTimerRef = useRef(null);
  const backgroundFadeTimerRef = useRef(null);
  const loadNextRef = useRef(null);
  const [item, setItem] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [conn, setConn] = useState("idle"); // idle | connecting | live | buffering | reconnecting | error
  const [error, setError] = useState("");
  const [volume, setVolume] = useState(() => {
    const saved = localStorage.getItem("mk_vol");
    return saved === null ? 0.8 : Math.max(0, Math.min(1, Number(saved)));
  });
  const [adVolume, setAdVolume] = useState(() => {
    const saved = localStorage.getItem("mk_ad_vol");
    return saved === null ? 0.8 : Math.max(0, Math.min(1, Number(saved)));
  });
  const [progress, setProgress] = useState(0);
  const wantPlay = useRef(false);
  const retries = useRef(0);
  const lastPresenceAt = useRef(0);
  const liveStreamUrlRef = useRef("");

  useEffect(() => {
    if (continuousStream) {
      // Public and authenticated clients keep one fixed source and receive
      // exactly the same server-side program timeline for this business.
      const stream = new Audio();
      const streamUrl = mediaUrl(publicToken
        ? `/api/public/radio/${encodeURIComponent(publicToken)}/live`
        : "/api/radio/live");
      stream.preload = "none";
      stream.crossOrigin = publicToken ? "anonymous" : "use-credentials";
      stream.src = streamUrl;
      liveStreamUrlRef.current = streamUrl;
      audio.current = stream;

      let retryAttempts = 0;
      let retryTimer = null;
      let stallTimer = null;
      let disposed = false;

      const clearRetryTimer = () => {
        if (retryTimer !== null) window.clearTimeout(retryTimer);
        retryTimer = null;
      };
      const clearStallTimer = () => {
        if (stallTimer !== null) window.clearTimeout(stallTimer);
        stallTimer = null;
      };
      const scheduleReconnect = (reason = "Conexão interrompida") => {
        if (!wantPlay.current || disposed || retryTimer !== null) return;
        clearStallTimer();
        setPlaying(false);
        setConn("reconnecting");
        setError(`${reason}. Tentando reconectar à transmissão…`);
        const delay = getStreamRetryDelay(retryAttempts);
        retryAttempts += 1;
        retryTimer = window.setTimeout(async () => {
          retryTimer = null;
          if (!wantPlay.current || disposed) return;
          try {
            stream.pause();
            stream.src = streamUrl;
            stream.load();
            await stream.play();
          } catch {
            scheduleReconnect("Não foi possível restabelecer a conexão");
          }
        }, delay);
      };
      const armStallWatchdog = () => {
        clearStallTimer();
        stallTimer = window.setTimeout(() => {
          stallTimer = null;
          if (wantPlay.current && !disposed && !stream.paused) {
            scheduleReconnect("A transmissão ficou sem receber áudio");
          }
        }, STREAM_STALL_TIMEOUT_MS);
      };

      const onPlaying = () => {
        clearRetryTimer();
        clearStallTimer();
        retryAttempts = 0;
        setConn("live");
        setPlaying(true);
        setError("");
      };
      const onWaiting = () => {
        setConn("buffering");
        armStallWatchdog();
      };
      const onStalled = () => {
        if (wantPlay.current) armStallWatchdog();
      };
      const onPause = () => {
        if (!wantPlay.current) {
          clearRetryTimer();
          clearStallTimer();
          setPlaying(false);
          setConn("idle");
        }
      };
      const onError = () => {
        scheduleReconnect();
      };
      const onEnded = () => {
        // A fila individual do servidor pode terminar quando um cliente
        // fica muito lento; somente este ouvinte reconecta ao fluxo compartilhado.
        scheduleReconnect("A conexão com a transmissão foi encerrada");
      };
      const onOffline = () => {
        if (wantPlay.current) {
          setConn("reconnecting");
          setError("Sem conexão com a internet. Aguardando o retorno da rede…");
        }
      };
      const onOnline = () => {
        if (wantPlay.current && (stream.paused || stream.readyState < 2)) {
          scheduleReconnect("Conexão com a internet restabelecida");
        }
      };

      stream.addEventListener("playing", onPlaying);
      stream.addEventListener("waiting", onWaiting);
      stream.addEventListener("stalled", onStalled);
      stream.addEventListener("pause", onPause);
      stream.addEventListener("error", onError);
      stream.addEventListener("ended", onEnded);
      window.addEventListener("offline", onOffline);
      window.addEventListener("online", onOnline);

      return () => {
        disposed = true;
        clearRetryTimer();
        clearStallTimer();
        stream.removeEventListener("playing", onPlaying);
        stream.removeEventListener("waiting", onWaiting);
        stream.removeEventListener("stalled", onStalled);
        stream.removeEventListener("pause", onPause);
        stream.removeEventListener("error", onError);
        stream.removeEventListener("ended", onEnded);
        window.removeEventListener("offline", onOffline);
        window.removeEventListener("online", onOnline);
        stream.pause();
        stream.removeAttribute("src");
        stream.load();
        audio.current = null;
      };
    }

    const a = new Audio();
    a.preload = "auto";
    a.crossOrigin = "use-credentials";
    audio.current = a;

    const overlay = new Audio();
    overlay.preload = "auto";
    overlay.crossOrigin = "use-credentials";
    overlayAudio.current = overlay;

    const background = new Audio();
    background.preload = "auto";
    background.loop = true;
    background.crossOrigin = "use-credentials";
    backgroundAudio.current = background;

    return () => {
      if (fadeTimerRef.current) clearInterval(fadeTimerRef.current);
      fadeTimerRef.current = null;
      if (backgroundFadeTimerRef.current) clearInterval(backgroundFadeTimerRef.current);
      backgroundFadeTimerRef.current = null;
      a.pause();
      a.src = "";
      overlay.pause();
      overlay.src = "";
      const transition = tailTransitionRef.current;
      if (transition?.timer) clearInterval(transition.timer);
      tailTransitionRef.current = null;
      background.pause();
      background.src = "";
    };
  }, [publicToken, sharedStream, continuousStream]);

  useEffect(() => {
    if (!continuousStream) return undefined;
    let active = true;
    const refreshStatus = async () => {
      if (!wantPlay.current) return;
      const path = publicToken
        ? `/public/radio/${encodeURIComponent(publicToken)}/status`
        : "/radio/live/status";
      try {
        const response = await api.get(path);
        if (!active) return;
        const current = response.data?.current;
        if (!current) {
          itemRef.current = null;
          mainItemRef.current = null;
          setItem(null);
          setProgress(0);
          return;
        }
        itemRef.current = current;
        mainItemRef.current = current;
        setItem(current);
        setProgress(Number(response.data.progress) || 0);
        if ("mediaSession" in navigator && typeof window.MediaMetadata === "function") {
          navigator.mediaSession.metadata = new window.MediaMetadata({
            title: current.title || "Rádio ao vivo",
            artist: current.type === "ad" ? `Anúncio • ${current.artist || ""}` : current.artist || "MarkImagem Rádio Web",
            album: "MarkImagem Rádio Web",
          });
        }
      } catch {
        // A falha de metadados não interrompe o áudio contínuo.
      }
    };
    const timer = window.setInterval(refreshStatus, 4000);
    refreshStatus();
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [continuousStream, publicToken]);

  useEffect(() => {
    if (audio.current) {
      if (continuousStream) {
        // The server has already mixed music, jingle and ad; the listener controls one master volume.
        audio.current.volume = volume;
      } else {
      const current = itemRef.current;
      const duration = audio.current.duration;
      const musicFadeStart = current?.type === "music"
        ? getMusicFadeStartSeconds(duration)
        : null;
      const musicFade = musicFadeStart !== null && audio.current.currentTime >= musicFadeStart
        ? getMusicEndFadeProgress(audio.current.currentTime, duration)
        : 0;
        audio.current.volume = current?.type === "ad"
          ? adVolume
          : musicFadeStart !== null && audio.current.currentTime >= musicFadeStart
            ? volume * (1 - musicFade)
            : overlayActiveRef.current
              ? volume * 0.10
              : volume;
      }
    }
    if (overlayAudio.current) overlayAudio.current.volume = adVolume;
    if (backgroundAudio.current && !backgroundAudio.current.paused) {
      const bed = backgroundAudio.current;
      const transition = tailTransitionRef.current;
      const lowAdBedVolume = getBackgroundBedVolume(volume, adVolume);
      if (transition?.phase === "crossfade") {
        const elapsed = transition.crossfadeElapsedMs +
          (transition.crossfadeStartedAt ? Date.now() - transition.crossfadeStartedAt : 0);
        const progress = getAudioCrossfadeProgress(elapsed);
        bed.volume = transition.startVolume * (1 - progress);
        if (transition.nextType === "music" && transition.main) {
          transition.targetMainVolume = volume;
          transition.main.volume = volume * progress;
        }
      } else if (transition?.phase === "fadeIn") {
        const elapsed = transition.elapsedMs +
          (transition.startedAt ? Date.now() - transition.startedAt : 0);
        const progress = getAudioFadeProgress(elapsed, BACKGROUND_FADE_IN_MS);
        transition.targetVolume = volume;
        bed.volume = transition.startVolume + (volume - transition.startVolume) * progress;
      } else if (transition?.phase === "tail") {
        bed.volume = volume;
        transition.targetVolume = volume;
      } else {
        bed.volume = lowAdBedVolume;
      }
    }
    localStorage.setItem("mk_vol", String(volume));
    localStorage.setItem("mk_ad_vol", String(adVolume));
  }, [volume, adVolume, continuousStream]);

  useEffect(() => {
    if (publicToken) return undefined;
    const sendPresence = (force = false) => {
      const timestamp = Date.now();
      if (!force && timestamp - lastPresenceAt.current < 15000) return;
      lastPresenceAt.current = timestamp;
      const current = playing && item ? item : null;
      api.post("/radio/presence", {
        playing: Boolean(current),
        connection: conn,
        current_id: current?.id || null,
        current_type: current?.type === "ad" ? "ad" : current?.type === "jingle" ? "jingle" : current ? "music" : null,
        current_title: current?.title || "",
        current_artist: current?.artist || "",
        current_duration: Number(current?.duration) || 0,
        current_started_at: current?.started_at || null,
      }).catch(() => {});
    };

    const onPlaybackProgress = () => sendPresence();
    sendPresence(true);
    const timer = window.setInterval(() => sendPresence(), 15000);
    const player = audio.current;
    player?.addEventListener("timeupdate", onPlaybackProgress);

    return () => {
      window.clearInterval(timer);
      player?.removeEventListener("timeupdate", onPlaybackProgress);
    };
  }, [item, playing, conn, publicToken]);

  const report = useCallback((type, message) => {
    if (!publicToken) {
      api.post("/radio/event", { type, message, business_id: businessId }).catch(() => {});
    }
  }, [businessId, publicToken]);

  const startBackground = useCallback(async (track, options = {}) => {
    const bed = backgroundAudio.current;
    if (!bed || !track?.media_url) return false;
    try {
      const isNewTrack = backgroundTrackRef.current !== track.id;
      const needsFadeIn = isNewTrack || bed.paused;
      if (isNewTrack) {
        bed.pause();
        bed.src = mediaUrl(track.media_url);
        backgroundTrackRef.current = track.id;
        bed.currentTime = 0;
      }
      const targetVolume = Number.isFinite(options.targetVolume)
        ? Math.max(0, Math.min(1, options.targetVolume))
        : getBackgroundBedVolume(volume, adVolume);
      if (needsFadeIn) bed.volume = options.immediate ? targetVolume : 0;
      await bed.play();
      if (!wantPlay.current) {
        bed.pause();
        return false;
      }
      if (needsFadeIn && !options.immediate) {
        await fadeAudioTo(bed, targetVolume, options.fadeMs ?? 300, backgroundFadeTimerRef);
      } else {
        bed.volume = targetVolume;
      }
      return true;
    } catch (e) {
      report("error", "background music: " + (e?.message || "falha ao iniciar trilha"));
      bed.pause();
      return false;
    }
  }, [volume, adVolume, report]);

  // Após a locução, eleva o fundo até o volume musical do usuário em 1,5 s,
  // mantém esse volume por seis segundos e cruza para a próxima faixa em 1,5 s.
  const runTailTransition = useCallback(() => {
    const transition = tailTransitionRef.current;
    if (!transition || transition.timer) return;

    if (transition.phase === "crossfade") {
      transition.crossfadeStartedAt = Date.now();
    } else {
      transition.startedAt = Date.now();
    }

    transition.timer = setInterval(() => {
      if (transition.phase === "fadeIn") {
        const elapsed = transition.elapsedMs +
          (transition.startedAt ? Date.now() - transition.startedAt : 0);
        const progress = getAudioFadeProgress(elapsed, BACKGROUND_FADE_IN_MS);
        transition.bed.volume = Math.max(0, Math.min(
          1,
          transition.startVolume + (transition.targetVolume - transition.startVolume) * progress
        ));
        if (progress >= 1) {
          transition.bed.volume = transition.targetVolume;
          transition.phase = "tail";
          transition.elapsedMs = 0;
          transition.startedAt = Date.now();
          transition.startVolume = transition.targetVolume;
        }
        return;
      }

      if (transition.phase === "crossfade") {
        const elapsed = transition.crossfadeElapsedMs +
          (transition.crossfadeStartedAt ? Date.now() - transition.crossfadeStartedAt : 0);
        const progress = getAudioCrossfadeProgress(elapsed);

        transition.bed.volume = Math.max(0, transition.startVolume * (1 - progress));
        if (transition.nextType === "music" && transition.main) {
          transition.main.volume = Math.max(0, Math.min(1, transition.targetMainVolume * progress));
        }

        if (progress >= 1) {
          clearInterval(transition.timer);
          transition.timer = null;
          transition.bed.volume = 0;
          transition.bed.pause();
          transition.bed.removeAttribute("src");
          transition.bed.load();
          backgroundTrackRef.current = null;
          if (tailTransitionRef.current === transition) {
            tailTransitionRef.current = null;
          }
          if (transition.nextBackgroundTrack && wantPlay.current) {
            startBackground(transition.nextBackgroundTrack);
          }
        }
        return;
      }

      const elapsed = transition.elapsedMs + Date.now() - transition.startedAt;
      if (!hasBackgroundTailElapsed(elapsed) || transition.nextRequested) return;

      transition.nextRequested = true;
      loadNextRef.current?.({ tailTransition: transition });
    }, 40);
  }, [startBackground]);

  const beginTailTransition = useCallback((bed) => {
    if (!bed || bed.paused || !bed.src) return false;
    if (tailTransitionRef.current?.timer) {
      clearInterval(tailTransitionRef.current.timer);
    }
    tailTransitionRef.current = {
      bed,
      elapsedMs: 0,
      startedAt: 0,
      timer: null,
      phase: "fadeIn",
      nextRequested: false,
      startVolume: bed.volume,
      targetVolume: volume,
      crossfadeElapsedMs: 0,
      crossfadeStartedAt: 0,
      main: null,
      nextType: null,
      targetMainVolume: volume,
      nextBackgroundTrack: null,
    };
    setConn("live");
    setPlaying(true);
    runTailTransition();
    return true;
  }, [runTailTransition, volume]);

  const pauseTailTransition = () => {
    const transition = tailTransitionRef.current;
    if (!transition || !transition.timer) return;

    const now = Date.now();
    if (transition.phase === "crossfade") {
      transition.crossfadeElapsedMs += transition.crossfadeStartedAt
        ? now - transition.crossfadeStartedAt
        : 0;
      transition.crossfadeStartedAt = 0;
    } else {
      transition.elapsedMs += transition.startedAt ? now - transition.startedAt : 0;
      transition.startedAt = 0;
    }

    clearInterval(transition.timer);
    transition.timer = null;
  };

  const loadNext = useCallback(async (options = {}) => {
    const a = audio.current;
    const transition = options.tailTransition &&
      tailTransitionRef.current === options.tailTransition
      ? options.tailTransition
      : null;
    if (!a || !wantPlay.current || (tailTransitionRef.current && !transition)) return;
    if (!transition) {
      setConn((c) => (c === "live" ? "buffering" : c === "reconnecting" ? c : "connecting"));
      setPlaying(false);
    } else {
      setConn("buffering");
    }
    let data = null;
    try {
      data = pendingNextRef.current;
      pendingNextRef.current = null;

      if (!data) {
        const response = publicToken
          ? await api.post(`/public/radio/${encodeURIComponent(publicToken)}/next`)
          : await api.post("/radio/next", null, {
              params: businessId ? { business_id: businessId } : {},
            });
        data = response.data;
      }

      if (!wantPlay.current) {
        if (transition) {
          pendingNextRef.current = data;
          transition.nextRequested = false;
        }
        return;
      }

      itemRef.current = data;
      mainItemRef.current = data;
      overlayTriggeredRef.current = false;
      mainEndedRef.current = false;
      overlayActiveRef.current = false;
      pendingAdRef.current = null;
      adPrefetchPromiseRef.current = null;

      if (fadeTimerRef.current) clearInterval(fadeTimerRef.current);
      fadeTimerRef.current = null;

      if (overlayAudio.current) overlayAudio.current.pause();
      const bed = backgroundAudio.current;
      const canCrossfadeFromBed = Boolean(
        transition && bed && !bed.paused && bed.src &&
        tailTransitionRef.current === transition
      );

      if (transition && !canCrossfadeFromBed) {
        if (transition.timer) clearInterval(transition.timer);
        transition.timer = null;
        if (tailTransitionRef.current === transition) tailTransitionRef.current = null;
      }

      if (bed && !bed.paused && bed.src && !canCrossfadeFromBed) {
        await fadeAudioTo(bed, 0, 300, backgroundFadeTimerRef);
        bed.pause();
        bed.removeAttribute("src");
        bed.load();
        backgroundTrackRef.current = null;
      }

      a.volume = data.type === "ad" ? adVolume : 0;
      setItem(data);
      setError("");
      a.src = mediaUrl(data.media_url);
      await a.play();

      if (!wantPlay.current) {
        a.pause();
        if (transition && tailTransitionRef.current === transition) {
          pendingNextRef.current = data;
          transition.nextRequested = false;
        }
        return;
      }

      if (canCrossfadeFromBed) {
        transition.phase = "crossfade";
        transition.main = a;
        transition.nextType = data.type;
        transition.targetMainVolume = data.type === "music" ? volume : 0;
        transition.startVolume = bed.volume;
        transition.crossfadeElapsedMs = 0;
        transition.crossfadeStartedAt = Date.now();
        transition.nextBackgroundTrack =
          data.type === "ad" && !enableAdOverlap ? data.background_music : null;
      } else if (data.type === "music") {
        await fadeAudioTo(a, volume, 300, fadeTimerRef);
      }

      if (data.type === "ad" && !enableAdOverlap && data.background_music) {
        backgroundAdRef.current = data;
        if (!canCrossfadeFromBed) await startBackground(data.background_music);
      } else if (data.type === "music") {
        backgroundAdRef.current = null;
      }
      retries.current = 0;
      if ("mediaSession" in navigator && typeof window.MediaMetadata === "function") {
        navigator.mediaSession.metadata = new window.MediaMetadata({
          title: data.title, artist: data.type === "ad" ? `Anúncio • ${data.artist}` : data.artist, album: "MarkImagem Rádio Web",
        });
      }
    } catch (e) {
      if (data) pendingNextRef.current = data;
      const status = e?.response?.status;
      const detail = e?.response?.data?.detail;

      if (status === 409 && typeof detail === "string" && detail.startsWith("WAITING_TRACKS_3H:")) {
        setConn("reconnecting");
        setPlaying(false);
        setError("Aguardando uma música ficar disponível. Nova tentativa em 60 segundos…");
        setTimeout(() => {
          if (transition && tailTransitionRef.current === transition) {
            transition.nextRequested = false;
            if (wantPlay.current) loadNextRef.current?.({ tailTransition: transition });
          } else if (wantPlay.current) {
            loadNextRef.current?.();
          }
        }, 60000);
        return;
      }

      if (status === 402 || status === 409 || status === 403 || status === 400) {
        wantPlay.current = false;
        if (transition && tailTransitionRef.current === transition) {
          transition.phase = "crossfade";
          transition.main = null;
          transition.nextType = "none";
          transition.startVolume = transition.bed.volume;
          transition.crossfadeElapsedMs = 0;
          transition.crossfadeStartedAt = Date.now();
          transition.targetMainVolume = 0;
          transition.nextBackgroundTrack = null;
        }
        setPlaying(false);
        setConn("error");
        setError(errMsg(e));
        return;
      }
      retries.current += 1;
      setConn("reconnecting");
      setError(navigator.onLine ? "Instabilidade na conexão. Reconectando…" : "Sem conexão com a internet. Aguardando retorno…");
      report("error", `next: ${e?.message || status}`);
      setTimeout(() => {
        if (transition && tailTransitionRef.current === transition) {
          transition.nextRequested = false;
          if (wantPlay.current) loadNextRef.current?.({ tailTransition: transition });
        } else if (wantPlay.current) {
          loadNextRef.current?.();
        }
      }, Math.min(15000, 1500 * retries.current));
    }
  }, [businessId, publicToken, report, volume, adVolume, enableAdOverlap, startBackground]);
  loadNextRef.current = loadNext;

  useEffect(() => {
    const a = audio.current;
    const overlay = overlayAudio.current;
    if (!a || !overlay) return undefined;

    const startOverlappedAd = async (ad) => {
      if (!ad || overlayActiveRef.current || !wantPlay.current) return;
      const bedTrack = ad.background_music;
      overlayActiveRef.current = true;
      backgroundAdRef.current = ad;
      itemRef.current = ad;
      a.pause();
      a.volume = 0;
      overlay.volume = adVolume;
      if (overlay.getAttribute("src") !== mediaUrl(ad.media_url)) {
        overlay.src = mediaUrl(ad.media_url);
        overlay.load();
      }
      setItem(ad);
      setProgress(0);

      const bedPromise = bedTrack
        ? startBackground(bedTrack, {
            targetVolume: getBackgroundBedVolume(volume, adVolume),
            immediate: true,
          })
        : Promise.resolve(false);
      const adPromise = overlay.play();
      await Promise.all([bedPromise, adPromise]);
      if (!wantPlay.current) {
        overlay.pause();
        backgroundAudio.current?.pause();
        return;
      }
      setConn("live");
      setPlaying(true);
      if ("mediaSession" in navigator && typeof window.MediaMetadata === "function") {
        navigator.mediaSession.metadata = new window.MediaMetadata({
          title: ad.title,
          artist: `Anúncio • ${ad.artist || ""}`,
          album: "MarkImagem Rádio Web",
        });
      }
    };

    const finishMusicAtBoundary = async () => {
      if (!mainEndedRef.current) {
        mainEndedRef.current = true;
        a.pause();
        a.volume = 0;
        setProgress(1);
      }
      if (enableAdOverlap && adPrefetchPromiseRef.current) {
        try {
          await adPrefetchPromiseRef.current;
        } catch {
          /* segue a programação musical mesmo quando a consulta do anúncio falha */
        }
      }
      if (!wantPlay.current || overlayActiveRef.current) return;
      const pendingAd = enableAdOverlap ? pendingAdRef.current : null;
      if (pendingAd) {
        try {
          await startOverlappedAd(pendingAd);
          return;
        } catch (e) {
          overlayActiveRef.current = false;
          backgroundAdRef.current = null;
          overlay.pause();
          report("error", `ad overlap: ${e?.message || "falha ao iniciar anúncio"}`);
        }
      }
      loadNext();
    };
    finishMusicRef.current = finishMusicAtBoundary;

    const onEnded = () => {
      if (overlayActiveRef.current) {
        mainEndedRef.current = true;
        return;
      }
      if (itemRef.current?.type === "music" && enableAdOverlap) {
        finishMusicAtBoundary();
      } else if (itemRef.current?.type === "ad" && backgroundAudio.current && !backgroundAudio.current.paused) {
        beginTailTransition(backgroundAudio.current);
      } else {
        loadNext();
      }
    };

    const onOverlayEnded = async () => {
      const completedAd = backgroundAdRef.current;
      const adHadBackgroundTail = Boolean(mainEndedRef.current && completedAd?.background_music);
      overlayActiveRef.current = false;
      backgroundAdRef.current = null;
      if (fadeTimerRef.current) clearInterval(fadeTimerRef.current);
      fadeTimerRef.current = null;
      mainEndedRef.current = false;
      a.pause();
      overlay.pause();
      overlay.removeAttribute("src");
      overlay.load();
      const bed = backgroundAudio.current;
      if (adHadBackgroundTail && bed) {
        if (bed.paused) {
          await startBackground(completedAd.background_music, {
            targetVolume: getBackgroundBedVolume(volume, adVolume),
            immediate: true,
          });
        }
        if (!bed.paused) {
          beginTailTransition(bed);
          return;
        }
      }
      setProgress(0);
      loadNext();
    };

    const onPlaying = () => { setConn("live"); setPlaying(true); setError(""); };
    const onWaiting = () => { setConn("buffering"); setPlaying(false); };

    const onTime = () => {
      const current = itemRef.current;
      const duration = a.duration;
      const isMusic = current?.type === "music" && Number.isFinite(duration) && duration > 0;

      if (!isMusic) {
        setProgress(duration ? a.currentTime / duration : 0);
        return;
      }

      const endSeconds = getMusicPlaybackEndSeconds(duration);
      const fadeStartSeconds = getMusicFadeStartSeconds(duration);
      const fadeProgress = getMusicEndFadeProgress(a.currentTime, duration);
      if (fadeStartSeconds !== null && a.currentTime >= fadeStartSeconds) {
        a.volume = volume * (1 - fadeProgress);
      }
      setProgress(endSeconds ? Math.min(1, a.currentTime / endSeconds) : 0);

      // Consulta e pré-carrega o próximo anúncio nos 15 segundos finais.
      // A locução só começa depois de a música terminar seu fade-out.
      if (
        enableAdOverlap &&
        wantPlay.current &&
        !overlayTriggeredRef.current &&
        endSeconds !== null &&
        endSeconds - a.currentTime <= 15
      ) {
        overlayTriggeredRef.current = true;
        const params = businessId ? { business_id: businessId } : {};
        const adDueRequest = publicToken
          ? () => api.get(`/public/radio/${encodeURIComponent(publicToken)}/ad-due`)
          : () => api.get("/radio/ad-due", { params });
        const nextRequest = publicToken
          ? () => api.post(`/public/radio/${encodeURIComponent(publicToken)}/next`)
          : () => api.post("/radio/next", null, { params });
        const prefetchTask = (async () => {
          try {
            const due = await adDueRequest();
            if (!due.data?.due || itemRef.current !== current) return;
            const response = await nextRequest();
            const ad = response.data;
            if (itemRef.current !== current) return;
            if (ad.type === "ad") {
              pendingAdRef.current = ad;
              overlay.src = mediaUrl(ad.media_url);
              overlay.load();
            } else {
              pendingNextRef.current = ad;
            }
          } catch (e) {
            report("error", `ad prefetch: ${e?.message || "falha ao preparar anúncio"}`);
          }
        })();
        adPrefetchPromiseRef.current = prefetchTask;
      }

      // O fade começa dois segundos antes do limite efetivo e dura um segundo.
      // A próxima peça entra assim que o fade termina, sem reproduzir a cauda silenciosa.
      if (a.currentTime >= endSeconds) {
        if (!mainEndedRef.current) finishMusicAtBoundary();
      }
    };

    const onOverlayTime = () => {
      if (overlay.duration) setProgress(overlay.currentTime / overlay.duration);
    };
    const onErr = () => {
      if (!wantPlay.current) return;
      if (tailTransitionRef.current) {
        const transition = tailTransitionRef.current;
        const bed = backgroundAudio.current;
        if (transition.phase === "crossfade" && a.paused && a.src) {
          a.play().catch(() => {});
        }
        if (bed?.src && bed.paused) bed.play().catch(() => {});
        runTailTransition();
        return;
      }
      setPlaying(false);
      report("error", `media error ${a.error?.code || ""}`);
      setConn("reconnecting");
      retries.current += 1;
      setTimeout(() => {
        if (!wantPlay.current) return;
        const t = a.currentTime;
        if (retries.current <= 2 && a.src) {
          a.load();
          a.currentTime = t;
          a.play().catch(() => loadNext());
          if (overlayActiveRef.current) overlay.play().catch(() => {});
          if (backgroundAudio.current?.src) backgroundAudio.current.play().catch(() => {});
        } else loadNext();
      }, 1500);
    };
    const onVisibilityChange = () => {
      if (document.visibilityState !== "visible" || !wantPlay.current) return;
      setPlaybackAudioSession();

      const transition = tailTransitionRef.current;
      const bed = backgroundAudio.current;
      if (transition) {
        if (transition.phase === "crossfade" && a.src && a.paused) {
          a.play().catch(() => {});
        }
        if (bed?.src && bed.paused) bed.play().catch(() => {});
        runTailTransition();
        return;
      }

      if (mainEndedRef.current && !overlayActiveRef.current) {
        finishMusicRef.current?.();
        return;
      }
      if (overlayActiveRef.current) {
        if (overlay.paused) overlay.play().catch(() => {});
        if (bed?.src && bed.paused) bed.play().catch(() => {});
        return;
      }
      if (a.ended) {
        loadNextRef.current?.();
        return;
      }
      if (a.paused && a.src) {
        a.play().catch(() => loadNextRef.current?.());
      }
      if (bed?.src && bed.paused) bed.play().catch(() => {});
    };

    const onOnline = () => {
      if (wantPlay.current && tailTransitionRef.current) {
        const transition = tailTransitionRef.current;
        const bed = backgroundAudio.current;
        const resumeMain = transition.phase === "crossfade" && a.src && a.paused
          ? a.play().catch(() => {})
          : Promise.resolve();
        const resumeBed = bed?.src && bed.paused
          ? bed.play().catch(() => {})
          : Promise.resolve();
        Promise.all([resumeMain, resumeBed]).then(() => runTailTransition());
        return;
      }
      if (wantPlay.current && mainEndedRef.current && !overlayActiveRef.current) {
        finishMusicRef.current?.();
        return;
      }
      if (wantPlay.current && overlayActiveRef.current) {
        overlay.play().catch(() => {});
        if (backgroundAudio.current?.src) backgroundAudio.current.play().catch(() => {});
        return;
      }
      if (wantPlay.current && a.paused) {
        report("reconnect", "online");
        a.play().catch(() => loadNext());
        if (backgroundAudio.current?.src) backgroundAudio.current.play().catch(() => {});
        runTailTransition();
      }
    };
    a.addEventListener("ended", onEnded);
    a.addEventListener("playing", onPlaying);
    a.addEventListener("waiting", onWaiting);
    a.addEventListener("timeupdate", onTime);
    a.addEventListener("error", onErr);
    overlay.addEventListener("timeupdate", onOverlayTime);
    overlay.addEventListener("ended", onOverlayEnded);
    window.addEventListener("online", onOnline);
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pageshow", onVisibilityChange);
    return () => {
      a.removeEventListener("ended", onEnded);
      a.removeEventListener("playing", onPlaying);
      a.removeEventListener("waiting", onWaiting);
      a.removeEventListener("timeupdate", onTime);
      a.removeEventListener("error", onErr);
      overlay.removeEventListener("timeupdate", onOverlayTime);
      overlay.removeEventListener("ended", onOverlayEnded);
      window.removeEventListener("online", onOnline);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pageshow", onVisibilityChange);
    };
  }, [loadNext, report, volume, adVolume, businessId, publicToken, enableAdOverlap, startBackground, beginTailTransition, runTailTransition]);

  const play = useCallback(async () => {
    setPlaybackAudioSession();
    wantPlay.current = true;
    setError("");
    const a = audio.current;

    if (continuousStream) {
      if (!a) return;
      setConn("connecting");
      try {
        // A pause must never resume a listener's old buffered position.
        // Recreate the HTTP connection so the server starts this listener at
        // the current point of the shared live program timeline.
        a.pause();
        a.removeAttribute("src");
        a.load();
        a.src = liveStreamUrlRef.current;
        a.load();
        await a.play();
        setConn("live");
        setPlaying(true);
        setItem({ type: "live", title: "Rádio ao vivo", artist: "MarkImagem Rádio Web" });
        const session = typeof navigator !== "undefined" ? navigator.mediaSession : null;
        if (session && typeof window.MediaMetadata === "function") {
          session.metadata = new window.MediaMetadata({
            title: "Rádio ao vivo",
            artist: "MarkImagem Rádio Web",
            album: "Transmissão ao vivo",
          });
        }
      } catch {
        setConn("error");
        setPlaying(false);
        setError("Não foi possível iniciar a transmissão. Verifique sua conexão e tente novamente.");
      }
      return;
    }
    if (tailTransitionRef.current) {
      const transition = tailTransitionRef.current;
      const bed = backgroundAudio.current;
      if (transition.phase === "crossfade" && a?.src && a.paused) {
        await a.play().catch(() => {});
      }
      if (bed?.src && bed.paused) await bed.play().catch(() => {});
      runTailTransition();
      setConn("live");
      setPlaying(true);
      return;
    }
    if (mainEndedRef.current && !overlayActiveRef.current) {
      finishMusicRef.current?.();
      return;
    }
    if (overlayActiveRef.current) {
      try {
        await overlayAudio.current?.play();
        if (backgroundAudio.current?.src) await backgroundAudio.current.play().catch(() => {});
        setConn("live");
        setPlaying(true);
        return;
      } catch {
        /* tenta restabelecer o player no fluxo normal */
      }
    }
    if (a.src && itemRef.current) {
      setConn("buffering");
      try {
        await a.play();
        if (backgroundAudio.current?.src) await backgroundAudio.current.play().catch(() => {});
        runTailTransition();
        return;
      } catch {
        /* fall through to the next scheduled item */
      }
    }
    loadNextRef.current?.();
  }, [continuousStream, runTailTransition]);

  const pause = useCallback(() => {
    wantPlay.current = false;
    audio.current?.pause();
    overlayAudio.current?.pause();
    backgroundAudio.current?.pause();
    pauseTailTransition();
    setPlaying(false);
    setConn("idle");
  }, []);

  const toggle = useCallback(
    () => (playing || conn === "connecting" || conn === "buffering" ? pause() : play()),
    [playing, conn, pause, play]
  );

  const setMasterVolume = useCallback((value) => {
    const normalized = Math.max(0, Math.min(1, Number(value) || 0));
    setVolume(normalized);
    setAdVolume(normalized);
  }, []);

  useEffect(() => {
    const session = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    if (!session) return undefined;
    return registerMediaSessionActions(session, {
      onPlay: () => { play().catch(() => {}); },
      onPause: pause,
    });
  }, [play, pause]);

  useEffect(() => {
    const session = typeof navigator !== "undefined" ? navigator.mediaSession : null;
    setMediaSessionPlaybackState(session, playing);
  }, [playing]);

  return (
    <RadioCtx.Provider value={{ item, playing, conn, error, volume, setVolume, adVolume, setAdVolume, setMasterVolume, isContinuous: continuousStream, enableAdOverlap, toggle, play, pause, progress }}>
      {children}
    </RadioCtx.Provider>
  );
}

export const useRadio = () => useContext(RadioCtx);
