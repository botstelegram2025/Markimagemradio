import { createContext, useContext, useEffect, useRef, useState, useCallback } from "react";
import { api, errMsg, mediaUrl } from "@/lib/api";
import { getAudioCrossfadeProgress, hasBackgroundTailElapsed } from "./audioTransition";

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
export function RadioProvider({ businessId = null, children, enableAdOverlap = false }) {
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

  useEffect(() => {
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
  }, []);

  useEffect(() => {
    if (audio.current) {
      const current = itemRef.current;
      audio.current.volume = current?.type === "ad"
        ? adVolume
        : overlayActiveRef.current
          ? volume * 0.10
          : volume;
    }
    if (overlayAudio.current) overlayAudio.current.volume = adVolume;
    if (backgroundAudio.current && !backgroundAudio.current.paused) {
      const targetBedVolume = Math.max(0, Math.min(0.14, volume * 0.12, adVolume * 0.20));
      const transition = tailTransitionRef.current;
      if (transition?.phase === "crossfade") {
        const elapsed = transition.crossfadeElapsedMs +
          (transition.crossfadeStartedAt ? Date.now() - transition.crossfadeStartedAt : 0);
        const progress = getAudioCrossfadeProgress(elapsed);
        transition.startVolume = targetBedVolume;
        backgroundAudio.current.volume = targetBedVolume * (1 - progress);
        if (transition.nextType === "music" && transition.main) {
          transition.targetMainVolume = volume;
          transition.main.volume = volume * progress;
        }
      } else if (transition) {
        const elapsed = transition.elapsedMs +
          (transition.startedAt ? Date.now() - transition.startedAt : 0);
        if (!hasBackgroundTailElapsed(elapsed)) {
          transition.startVolume = targetBedVolume;
          backgroundAudio.current.volume = targetBedVolume;
        }
      } else {
        backgroundAudio.current.volume = targetBedVolume;
      }
    }
    localStorage.setItem("mk_vol", String(volume));
    localStorage.setItem("mk_ad_vol", String(adVolume));
  }, [volume, adVolume]);

  useEffect(() => {
    const sendPresence = (force = false) => {
      const timestamp = Date.now();
      if (!force && timestamp - lastPresenceAt.current < 15000) return;
      lastPresenceAt.current = timestamp;
      const current = playing && item ? item : null;
      api.post("/radio/presence", {
        playing: Boolean(current),
        connection: conn,
        current_id: current?.id || null,
        current_type: current?.type || null,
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
  }, [item, playing, conn]);

  const report = useCallback((type, message) => {
    api.post("/radio/event", { type, message, business_id: businessId }).catch(() => {});
  }, [businessId]);

  const startBackground = useCallback(async (track) => {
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
      const targetVolume = Math.max(0, Math.min(0.14, volume * 0.12, adVolume * 0.20));
      if (needsFadeIn) bed.volume = 0;
      await bed.play();
      if (!wantPlay.current) {
        bed.pause();
        return false;
      }
      if (needsFadeIn) await fadeAudioTo(bed, targetVolume, 300, backgroundFadeTimerRef);
      return true;
    } catch (e) {
      report("error", "background music: " + (e?.message || "falha ao iniciar trilha"));
      bed.pause();
      return false;
    }
  }, [volume, adVolume, report]);

  // Mantém o fundo por seis segundos após a locução. Em seguida, faz
  // crossfade simultâneo de 1,5 s: o fundo sai enquanto a próxima faixa entra.
  const runTailTransition = useCallback(() => {
    const transition = tailTransitionRef.current;
    if (!transition || transition.timer) return;

    if (transition.phase === "crossfade") {
      transition.crossfadeStartedAt = Date.now();
    } else {
      transition.startedAt = Date.now();
    }

    transition.timer = setInterval(() => {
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
      phase: "tail",
      nextRequested: false,
      startVolume: bed.volume,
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
        const response = await api.post("/radio/next", null, {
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
      if ("mediaSession" in navigator) {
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
  }, [businessId, report, volume, adVolume, enableAdOverlap, startBackground]);
  loadNextRef.current = loadNext;

  useEffect(() => {
    const a = audio.current;
    const overlay = overlayAudio.current;
    if (!a || !overlay) return undefined;

    const onEnded = () => {
      if (overlayActiveRef.current) {
        mainEndedRef.current = true;
        if (backgroundAdRef.current?.background_music) {
          startBackground(backgroundAdRef.current.background_music);
        }
        return;
      }
      if (itemRef.current?.type === "ad" && backgroundAudio.current && !backgroundAudio.current.paused) {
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

      // A locução terminou. Se a música principal já havia acabado,
      // garante que a trilha ambiente iniciou antes de buscar a próxima faixa.
      mainEndedRef.current = false;
      a.pause();
      const bed = backgroundAudio.current;
      if (adHadBackgroundTail && bed) {
        if (bed.paused) await startBackground(completedAd.background_music);
        if (!bed.paused) {
          beginTailTransition(bed);
          return;
        }
      }
      loadNext();
    };

    const onPlaying = () => { setConn("live"); setPlaying(true); setError(""); };
    const onWaiting = () => { setConn("buffering"); setPlaying(false); };

    const onTime = () => {
      setProgress(a.duration ? a.currentTime / a.duration : 0);

      const current = itemRef.current;

      // Limite de quatro minutos para músicas mais longas.
      const hasFourMinuteLimit =
        current?.type === "music" &&
        Number.isFinite(a.duration) &&
        a.duration > 240;

      if (hasFourMinuteLimit && a.currentTime >= 240) {
        a.pause();
        setProgress(1);

        if (overlayActiveRef.current) {
          // A locução continua; a música já terminou.
          mainEndedRef.current = true;
          if (backgroundAdRef.current?.background_music) {
            startBackground(backgroundAdRef.current.background_music);
          }
        } else {
          // Sem locução ativa, segue diretamente para a próxima faixa.
          loadNext();
        }
        return;
      }

      // Para músicas longas, a janela do anúncio termina aos 4 minutos.
      const adWindowEnd = hasFourMinuteLimit ? 240 : a.duration;

      if (
        !enableAdOverlap ||
        !wantPlay.current ||
        !current ||
        current.type !== "music" ||
        overlayTriggeredRef.current ||
        !Number.isFinite(a.duration) ||
        adWindowEnd - a.currentTime > 15
      ) return;

      overlayTriggeredRef.current = true;

      (async () => {
        try {
          const params = businessId ? { business_id: businessId } : {};
          const due = await api.get("/radio/ad-due", { params });
          if (!due.data?.due || !wantPlay.current || itemRef.current !== current) return;

          const response = await api.post("/radio/next", null, { params });
          const ad = response.data;

          if (!wantPlay.current || itemRef.current !== current) return;

          if (ad.type !== "ad") {
            // Preserve the returned item for the normal transition.
            pendingNextRef.current = ad;
            return;
          }

          overlayActiveRef.current = true;
          backgroundAdRef.current = ad;

          // Reduz a música em 1 segundo antes de iniciar a locução.
          await fadeAudioTo(a, volume * 0.10, 1000, fadeTimerRef);

          // Se a reprodução foi pausada ou a faixa mudou durante o fade,
          // não inicia um anúncio fora de hora.
          if (!wantPlay.current || itemRef.current !== current) {
            if (itemRef.current === current) {
              overlayActiveRef.current = false;
              a.volume = volume;
            }
            return;
          }

          overlay.volume = adVolume;
          setItem(ad);
          overlay.src = mediaUrl(ad.media_url);
          await overlay.play();
        } catch (e) {
          // Falha no anúncio: restaura a música e não deixa a rádio travada.
          overlayActiveRef.current = false;
          if (fadeTimerRef.current) clearInterval(fadeTimerRef.current);
          fadeTimerRef.current = null;
          overlay.pause();
          overlay.src = "";
          a.volume = mainItemRef.current?.type === "ad" ? adVolume : volume;
          setItem(mainItemRef.current);
          report("error", `ad overlap: ${e?.message || "falha ao iniciar anúncio"}`);

          if (mainEndedRef.current) {
            mainEndedRef.current = false;
            loadNext();
          }
        }
      })();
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
      if (wantPlay.current && a.paused) {
        report("reconnect", "online");
        a.play().catch(() => loadNext());
        if (overlayActiveRef.current) overlay.play().catch(() => {});
        if (backgroundAudio.current?.src) backgroundAudio.current.play().catch(() => {});
        runTailTransition();
      }
    };
    a.addEventListener("ended", onEnded);
    a.addEventListener("playing", onPlaying);
    a.addEventListener("waiting", onWaiting);
    a.addEventListener("timeupdate", onTime);
    a.addEventListener("error", onErr);
    overlay.addEventListener("ended", onOverlayEnded);
    window.addEventListener("online", onOnline);
    return () => {
      a.removeEventListener("ended", onEnded);
      a.removeEventListener("playing", onPlaying);
      a.removeEventListener("waiting", onWaiting);
      a.removeEventListener("timeupdate", onTime);
      a.removeEventListener("error", onErr);
      overlay.removeEventListener("ended", onOverlayEnded);
      window.removeEventListener("online", onOnline);
    };
  }, [loadNext, report, volume, adVolume, businessId, enableAdOverlap, startBackground, beginTailTransition, runTailTransition]);

  const play = async () => {
    wantPlay.current = true;
    setError("");
    const a = audio.current;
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
    if (a.src && item) {
      setConn("buffering");
      try {
        await a.play();
        if (overlayActiveRef.current) await overlayAudio.current?.play();
        if (backgroundAudio.current?.src) await backgroundAudio.current.play().catch(() => {});
        runTailTransition();
        return;
      } catch {
        /* fall through to next item */
      }
    }
    loadNext();
  };
  const pause = () => {
    wantPlay.current = false;
    audio.current?.pause();
    overlayAudio.current?.pause();
    backgroundAudio.current?.pause();
    pauseTailTransition();
    setPlaying(false);
    setConn("idle");
  };
  const toggle = () => (playing || conn === "connecting" || conn === "buffering" ? pause() : play());

  return (
    <RadioCtx.Provider value={{ item, playing, conn, error, volume, setVolume, adVolume, setAdVolume, enableAdOverlap, toggle, play, pause, progress }}>
      {children}
    </RadioCtx.Provider>
  );
}

export const useRadio = () => useContext(RadioCtx);
