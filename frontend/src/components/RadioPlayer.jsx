import { useEffect } from "react";
import { Play, Pause, Loader2, Volume2, VolumeX, Wifi, WifiOff, Megaphone, Music2, Radio } from "lucide-react";
import { Slider } from "@/components/ui/slider";
import { useRadio } from "@/context/RadioContext";
import { mediaUrl } from "@/lib/api";
import { fmtDur } from "@/lib/format";

const CONN = {
  idle: ["Pronta para tocar", "text-slate-400"],
  connecting: ["Conectando…", "text-amber-300"],
  buffering: ["Carregando…", "text-amber-300"],
  live: ["Conectado", "text-emerald-400"],
  reconnecting: ["Reconectando…", "text-amber-300"],
  error: ["Indisponível", "text-red-400"],
};

export const Equalizer = ({ active }) => (
  <div className={`flex items-end gap-[3px] h-6 ${active ? "" : "eq-paused"}`} aria-hidden>
    {[0, 1, 2, 3].map((i) => <span key={i} className="eq-bar h-full" />)}
  </div>
);

export const PlayButton = ({ size = "lg" }) => {
  const { playing, conn, toggle } = useRadio();
  const loading = conn === "connecting" || conn === "buffering" || conn === "reconnecting";
  const dim = size === "lg" ? "w-24 h-24" : "w-11 h-11";
  const ic = size === "lg" ? "w-10 h-10" : "w-5 h-5";
  return (
    <button
      data-testid={size === "lg" ? "radio-player-play-pause-btn" : "mini-player-play-pause-btn"}
      onClick={toggle}
      aria-label={playing ? "Pausar rádio" : "Tocar rádio"}
      className={`${dim} shrink-0 rounded-full bg-primary text-white flex items-center justify-center shadow-lg shadow-red-600/40 hover:scale-105 active:scale-95 transition-transform`}
    >
      {loading && playing === false && conn !== "idle" ? <Loader2 className={`${ic} animate-spin`} /> : playing ? <Pause className={ic} /> : <Play className={`${ic} ml-1`} />}
    </button>
  );
};

export function PublicRadioPlayer({ stationName = "Rádio", logoUrl = null }) {
  const { volume, setMasterVolume, play } = useRadio();

  useEffect(() => {
    // Run after the provider has created the Audio element. Browsers may block
    // audible autoplay; the existing play button remains the user fallback.
    const timer = window.setTimeout(() => play(), 0);
    return () => window.clearTimeout(timer);
  }, [play]);

  return (
    <main className="min-h-screen w-full bg-[#080c13] text-white flex flex-col items-center justify-center px-6 py-10">
      <section className="w-full max-w-sm rounded-3xl border border-white/10 bg-[#0f1522] px-7 py-9 shadow-2xl">
        <div className="flex flex-col items-center gap-7">
          <div className="flex flex-col items-center gap-3 text-center">
            {logoUrl ? (
              <img src={logoUrl} alt={`Logo de ${stationName}`} className="h-24 w-24 rounded-2xl bg-white/5 object-contain p-2" />
            ) : (
              <div className="flex h-24 w-24 items-center justify-center rounded-2xl border border-white/10 bg-white/5">
                <Radio className="h-12 w-12 text-primary" aria-hidden="true" />
              </div>
            )}
            <div>
              <h1 className="text-xl font-bold leading-tight">{stationName}</h1>
              <p className="mt-1 text-sm font-medium tracking-[0.2em] text-primary">RÁDIO WEB</p>
            </div>
          </div>
          <PlayButton size="lg" />
          <div className="flex w-full items-center gap-4">
            <button
              type="button"
              onClick={() => setMasterVolume(volume > 0 ? 0 : 0.8)}
              aria-label={volume > 0 ? "Silenciar rádio" : "Ativar som"}
              className="shrink-0 text-slate-300 hover:text-white"
            >
              {volume > 0 ? <Volume2 className="h-6 w-6" /> : <VolumeX className="h-6 w-6" />}
            </button>
            <Slider
              data-testid="public-radio-volume-slider"
              value={[Math.round(volume * 100)]}
              max={100}
              step={1}
              onValueChange={(values) => setMasterVolume(values[0] / 100)}
              aria-label="Volume da rádio"
            />
          </div>
        </div>
      </section>
      <footer className="mt-8 text-center text-sm text-slate-400">
        <p className="font-semibold text-slate-200">Crie sua Rádio Web</p>
        <p className="mt-1">
          <a href="https://wa.me/5561995021362" target="_blank" rel="noreferrer" className="text-slate-300 transition-colors hover:text-white">
            WhatsApp: (61) 99502-1362
          </a>
        </p>
      </footer>
    </main>
  );
}

const VolumeControl = () => {
  const { volume, setVolume, adVolume, setAdVolume, setMasterVolume, isContinuous, enableAdOverlap } = useRadio();

  if (isContinuous) {
    return (
      <div className="flex items-center gap-3 w-full max-w-[280px]">
        <button
          data-testid="radio-mute-btn"
          aria-label={volume > 0 ? "Silenciar rádio" : "Ativar som"}
          title={volume > 0 ? "Silenciar rádio" : "Ativar som"}
          onClick={() => setMasterVolume(volume > 0 ? 0 : 0.8)}
          className="text-slate-300 hover:text-white"
        >
          {volume > 0 ? <Volume2 className="w-5 h-5" /> : <VolumeX className="w-5 h-5" />}
        </button>
        <div className="flex-1 min-w-0">
          <div className="flex justify-between text-xs text-slate-300 mb-1">
            <span>Volume geral</span>
            <span>{Math.round(volume * 100)}%</span>
          </div>
          <Slider
            data-testid="radio-player-volume-slider"
            value={[Math.round(volume * 100)]}
            max={100}
            step={1}
            onValueChange={(v) => setMasterVolume(v[0] / 100)}
            aria-label="Volume geral da rádio"
          />
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3 w-full max-w-[280px]">
      <div className="flex items-center gap-3 w-full">
        <button
          data-testid="radio-mute-btn"
          aria-label="Silenciar música"
          title="Silenciar música"
          onClick={() => setVolume(volume > 0 ? 0 : 0.8)}
          className="text-slate-300 hover:text-white"
        >
          {volume > 0 ? <Volume2 className="w-5 h-5" /> : <VolumeX className="w-5 h-5" />}
        </button>
        <div className="flex-1 min-w-0">
          <div className="flex justify-between text-xs text-slate-300 mb-1">
            <span>Música</span>
            <span>{Math.round(volume * 100)}%</span>
          </div>
          <Slider
            data-testid="radio-player-volume-slider"
            value={[Math.round(volume * 100)]}
            max={100}
            step={1}
            onValueChange={(v) => setVolume(v[0] / 100)}
            aria-label="Volume da música"
          />
        </div>
      </div>

      {enableAdOverlap && (
        <div className="flex items-center gap-3 w-full">
          <Megaphone className="w-5 h-5 shrink-0 text-slate-300" aria-hidden="true" />
          <div className="flex-1 min-w-0">
            <div className="flex justify-between text-xs text-slate-300 mb-1">
              <span>Anúncios</span>
              <span>{Math.round(adVolume * 100)}%</span>
            </div>
            <Slider
              data-testid="radio-player-ad-volume-slider"
              value={[Math.round(adVolume * 100)]}
              max={100}
              step={1}
              onValueChange={(v) => setAdVolume(v[0] / 100)}
              aria-label="Volume dos anúncios"
            />
          </div>
        </div>
      )}
    </div>
  );
};

export default function RadioPlayer({ stationName = "Minha Rádio" }) {
  const { item, playing, conn, error, progress } = useRadio();
  const [label, color] = CONN[conn];
  const isAd = item?.type === "ad";
  const isJingle = item?.type === "jingle";
  return (
    <div data-testid="radio-player" className="grain relative overflow-hidden rounded-3xl border border-border bg-[#0f1522] p-6 sm:p-8">
      <div className="absolute -top-24 -right-24 w-72 h-72 rounded-full bg-primary/20 blur-3xl" />
      <div className="relative flex flex-col sm:flex-row gap-6 sm:items-center">
        <div className="w-28 h-28 sm:w-36 sm:h-36 rounded-2xl bg-secondary overflow-hidden flex items-center justify-center shrink-0 border border-border">
          {item?.cover_url ? <img src={mediaUrl(item.cover_url)} alt="Capa" className="w-full h-full object-cover" />
            : isAd ? <Megaphone className="w-12 h-12 text-accent" /> : isJingle ? <Radio className="w-12 h-12 text-primary" /> : <Music2 className="w-12 h-12 text-slate-500" />}
        </div>
        <div className="flex-1 min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            {playing && conn === "live" ? (
              <span data-testid="radio-onair-badge" className="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs font-bold uppercase tracking-wider bg-red-500/10 text-red-400 border border-red-500/30">
                <span className="w-2 h-2 rounded-full bg-red-500 onair-dot" /> No ar
              </span>
            ) : null}
            <span data-testid="radio-connection-status" className={`inline-flex items-center gap-1.5 text-xs font-semibold ${color}`}>
              {conn === "error" || conn === "reconnecting" ? <WifiOff className="w-3.5 h-3.5" /> : <Wifi className="w-3.5 h-3.5" />} {label}
            </span>
            {isAd && <span data-testid="radio-current-ad-badge" className="text-xs font-bold uppercase tracking-wider px-2 py-0.5 rounded bg-accent text-accent-foreground">Anúncio</span>}
            {isJingle && <span data-testid="radio-current-jingle-badge" className="text-xs font-bold uppercase tracking-wider px-2 py-0.5 rounded bg-primary/20 text-primary">Vinheta</span>}
          </div>
          <p className="text-xs uppercase tracking-[0.2em] text-slate-400">{stationName}</p>
          <h2 data-testid="radio-now-playing-title" className="text-2xl sm:text-3xl font-bold truncate">{item?.title || "Aperte o play para começar"}</h2>
          <p data-testid="radio-now-playing-artist" className="text-slate-400 truncate">{item ? item.artist : "Programação musical com seus anúncios"}</p>
          <div className="h-1 rounded-full bg-secondary overflow-hidden"><div className="h-full bg-primary transition-[width] duration-500" style={{ width: `${progress * 100}%` }} /></div>
          {item && <p className="text-xs text-slate-500 font-mono">{fmtDur(item.duration)}</p>}
        </div>
      </div>
      <div className="relative mt-6 flex flex-col sm:flex-row items-center gap-6">
        <PlayButton />
        <Equalizer active={playing && conn === "live"} />
        <VolumeControl />
      </div>
      {error && <p data-testid="radio-error-message" role="alert" className="relative mt-4 text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">{error}</p>}
    </div>
  );
}

export function MiniPlayer() {
  const { item, playing, conn } = useRadio();
  return (
    <div data-testid="mini-player" className="flex items-center gap-3 min-w-0">
      <PlayButton size="sm" />
      <div className="min-w-0 hidden sm:block">
        <p className="text-sm font-semibold truncate max-w-[220px]">{item?.title || "Minha Rádio"}</p>
        <p className="text-xs text-slate-400 truncate max-w-[220px]">{item ? (item.type === "ad" ? "Anúncio" : item.type === "jingle" ? "Vinheta" : item.artist) : CONN[conn][0]}</p>
      </div>
      <Equalizer active={playing && conn === "live"} />
    </div>
  );
}
