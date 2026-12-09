import { useEffect, useState, useCallback, useRef } from "react";
import { toast } from "sonner";
import { Plus, Sparkles, Wand2, Save, CheckCircle2, Send, Upload, Loader2, Trash2, FileVideo } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader, Panel, StatusBadge, Table, Td, Loading, Field, Empty, NativeSelect } from "@/components/common";
import { api, errMsg, fileUrl, BACKEND } from "@/lib/api";
import { fmtDate, fmtDateTime, LABELS, WEEKDAYS, AD_STYLES } from "@/lib/format";

const AD_STATUSES = ["rascunho", "aguardando_aprovacao", "aprovado", "agendado", "em_veiculacao", "pausado", "expirado", "rejeitado", "arquivado"];

function CopyAssistant({ businessName, onText }) {
  const [f, setF] = useState({ style: AD_STYLES[0], products: "", extra: "", duration_s: 30 });
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    let acc = "";
    try {
      const res = await fetch(`${BACKEND}/api/admin/ai/copy`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...f, business_name: businessName }) });
      if (!res.ok) throw new Error((await res.json()).detail || "Falha");
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split("\n\n");
        buf = parts.pop();
        for (const p of parts) {
          const d = p.replace(/^data: /, "");
          if (d === "[DONE]") continue;
          const j = JSON.parse(d);
          if (j.error) throw new Error(j.error);
          acc += j.t;
          onText(acc);
        }
      }
    } catch (e) {
      toast.error(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="rounded-xl border border-accent/30 bg-accent/5 p-4 space-y-3" data-testid="ai-copy-assistant">
      <p className="text-sm font-semibold flex items-center gap-2 text-accent"><Sparkles className="w-4 h-4" />Assistente de texto publicitário (OpenAI)</p>
      <div className="grid sm:grid-cols-3 gap-3">
        <NativeSelect testid="ai-style-select" value={f.style} onChange={(v) => setF({ ...f, style: v })}>{AD_STYLES.map((s) => <option key={s}>{s}</option>)}</NativeSelect>
        <Input data-testid="ai-products-input" className="sm:col-span-2" placeholder="Produtos e preços: Coxão mole R$ 34,90/kg" value={f.products} onChange={(e) => setF({ ...f, products: e.target.value })} />
        <Input className="sm:col-span-2" placeholder="Observações (até sábado, só hoje…)" value={f.extra} onChange={(e) => setF({ ...f, extra: e.target.value })} />
        <NativeSelect value={f.duration_s} onChange={(v) => setF({ ...f, duration_s: Number(v) })}>{[15, 20, 30, 45, 60].map((s) => <option key={s} value={s}>~{s} segundos</option>)}</NativeSelect>
      </div>
      <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={run} data-testid="ai-generate-copy-btn">{busy ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Wand2 className="w-4 h-4 mr-1" />}Gerar primeira versão</Button>
    </div>
  );
}

function TtsControls({ p, setP, voices }) {
  const sel = voices.find((v) => v.id === p.voice);
  const setPron = (i, k, v) => setP({ ...p, pronunciations: p.pronunciations.map((x, j) => (j === i ? { ...x, [k]: v } : x)) });
  return (
    <div className="space-y-4">
      <Field label="Voz selecionada">
        <NativeSelect testid="tts-voice-select" value={p.voice} onChange={(v) => setP({ ...p, voice: v })}>
          {voices.map((v) => <option key={v.id} value={v.id} disabled={!v.ready}>{v.label}{v.ready ? "" : " (não clonada)"}</option>)}
        </NativeSelect>
      </Field>
      {sel?.provisional && <p data-testid="tts-provisional-warning" className="text-xs text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg p-2">Voz PROVISÓRIA genérica (OpenAI, sotaque não nativo). Não é a voz oficial MarkImagem. Configure a clonagem em Voz oficial.</p>}
      <Field label={`Velocidade da fala: ${p.speed.toFixed(2)}x`}><Slider data-testid="tts-speed-slider" value={[p.speed * 100]} min={70} max={130} step={5} onValueChange={(v) => setP({ ...p, speed: v[0] / 100 })} /></Field>
      <Field label={`Pausa entre frases: ${p.pause.toFixed(1)}s`}><Slider data-testid="tts-pause-slider" value={[p.pause * 10]} min={0} max={20} step={1} onValueChange={(v) => setP({ ...p, pause: v[0] / 10 })} /></Field>
      {sel?.provider === "elevenlabs" && <>
        <div className="rounded-lg border border-primary/30 bg-primary/5 p-3 text-xs text-slate-300 space-y-2" data-testid="tts-emotion-tags-help">
          <p className="font-semibold text-primary">Direção emocional da locução (ElevenLabs)</p>
          <p>Inclua estas marcações no próprio texto do anúncio. Elas orientam a interpretação e não serão pronunciadas. Ao detectar uma marcação, a geração usa o modelo Eleven v4, compatível com Audio Tags.</p>
          <p><strong>[ABERTURA FORTE]</strong> • <strong>[ANIMADO]</strong> • <strong>[TOM FORTE]</strong> • <strong>[VIBRANTE]</strong></p>
          <p><strong>[ALEGRE]</strong> • <strong>[SURPRESA]</strong> • <strong>[PAUSA CURTA]</strong> • <strong>[FECHAMENTO MARCANTE]</strong></p>
          <p className="text-slate-400">Exemplo: [ABERTURA FORTE] Atenção, clientes! [ANIMADO] Hoje tem oferta imperdível! [PAUSA CURTA] Aproveite agora! [FECHAMENTO MARCANTE]</p>
        </div>
        <Field label={`Entonação / expressividade: ${p.style.toFixed(2)}`}><Slider value={[p.style * 100]} max={100} step={5} onValueChange={(v) => setP({ ...p, style: v[0] / 100 })} /></Field>
        <Field label={`Estabilidade: ${p.stability.toFixed(2)}`}><Slider value={[p.stability * 100]} max={100} step={5} onValueChange={(v) => setP({ ...p, stability: v[0] / 100 })} /></Field>
      </>}
      <label className="flex items-center gap-3 text-sm"><Switch checked={p.speak_prices} onCheckedChange={(v) => setP({ ...p, speak_prices: v })} data-testid="tts-speak-prices-switch" />Ler preços e números por extenso (R$ 34,90 → trinta e quatro reais e noventa centavos)</label>
      <label className="flex items-center gap-3 text-sm"><Switch checked={p.speak_dates} onCheckedChange={(v) => setP({ ...p, speak_dates: v })} data-testid="tts-speak-dates-switch" />Ler datas por extenso (25/10 → vinte e cinco de outubro)</label>
      <div className="space-y-2">
        <p className="text-xs uppercase tracking-wider text-slate-400">Pronúncia de nomes comerciais</p>
        {p.pronunciations.map((x, i) => (
          <div key={i} className="flex gap-2"><Input placeholder="Termo (ex.: Hortifruti Bom Preço)" value={x.term} onChange={(e) => setPron(i, "term", e.target.value)} /><Input placeholder="Como falar" value={x.say} onChange={(e) => setPron(i, "say", e.target.value)} />
            <Button type="button" size="icon" variant="ghost" onClick={() => setP({ ...p, pronunciations: p.pronunciations.filter((_, j) => j !== i) })}><Trash2 className="w-4 h-4" /></Button></div>
        ))}
        <Button type="button" size="sm" variant="ghost" data-testid="tts-add-pronunciation-btn" onClick={() => setP({ ...p, pronunciations: [...p.pronunciations, { term: "", say: "" }] })}><Plus className="w-3.5 h-3.5 mr-1" />Adicionar pronúncia</Button>
      </div>
    </div>
  );
}

function AdEditor({ adId, onClose, onSaved, clients, cats, voices, defaultVoice, tracks }) {
  const [ad, setAd] = useState(null);
  const [extra, setExtra] = useState({ versions: [], generations: [] });
  const [p, setP] = useState({ voice: defaultVoice, speed: 1, pause: 0.4, stability: 0.5, style: 0.2, pronunciations: [], speak_prices: true, speak_dates: true });
  const [mix, setMix] = useState({ track_id: "", music_volume: 0.8, voice_music_volume: 0.18, fade_in_s: 1, fade_out_s: 1.5, duck_in_s: 0.6, duck_out_s: 0.8, music_start_s: 0, pre_roll_s: 1, post_roll_s: 2 });
  const [busy, setBusy] = useState("");
  const [norm, setNorm] = useState(null);
  const audioRef = useRef(null);
  const load = useCallback(async () => {
    const { data } = await api.get(`/admin/ads/${adId}`);
    setAd(data.ad);
    setExtra(data);
    if (data.ad.tts_params) setP((x) => ({ ...x, ...data.ad.tts_params }));
    setMix({ track_id: "", music_volume: 0.8, voice_music_volume: 0.18, fade_in_s: 1, fade_out_s: 1.5, duck_in_s: 0.6, duck_out_s: 0.8, music_start_s: 0, pre_roll_s: 1, post_roll_s: 2, ...(data.ad.mix_params || {}) });
  }, [adId]);
  useEffect(() => {
    if (adId) load();
    else setAd(null);
  }, [adId, load]);
  if (!adId) return null;
  const set = (k, v) => setAd({ ...ad, [k]: v });
  const editorPayload = () => ({
    title: ad.title,
    business_id: ad.business_id || "",
    category_id: ad.category_id || "",
    text: ad.text,
    start_date: ad.start_date || "",
    end_date: ad.end_date || "",
    days: ad.days || [],
    hour_start: ad.hour_start || "",
    hour_end: ad.hour_end || "",
    background_music_enabled: ad.background_music_enabled !== false,
    reason: "Edição no editor",
  });
  const save = async (silent) => {
    const { data } = await api.patch(`/admin/ads/${ad.id}`, editorPayload());
    setAd(data);
    if (!silent) toast.success("Rascunho salvo");
    onSaved();
    return data;
  };
  const publish = () => act("pub", async () => {
    const { data } = await api.post(`/admin/ads/${ad.id}/publish`, editorPayload());
    setAd(data);
    toast.success(`Anúncio publicado: ${LABELS[data.status]}`);
    onSaved();
  });
  const act = async (name, fn) => {
    setBusy(name);
    try {
      await fn();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy("");
    }
  };
  const generate = () => act("gen", async () => {
    await save(true);
    const { data } = await api.post(`/admin/ads/${ad.id}/generate`, p);
    setAd(data.ad);
    toast.success(data.generation.provisional ? "Áudio gerado com voz PROVISÓRIA" : "Áudio gerado com a voz oficial");
    load();
    onSaved();
    setTimeout(() => audioRef.current?.play().catch(() => {}), 300);
  });
  const mixAudio = () => act("mix", async () => {
    if (!mix.track_id) throw new Error("Selecione uma música para o fundo");
    await save(true);
    const { data } = await api.post(`/admin/ads/${ad.id}/mix`, mix);
    setAd(data.ad);
    toast.success("Mixagem com fundo musical concluída");
    load();
    onSaved();
    setTimeout(() => audioRef.current?.play().catch(() => {}), 300);
  });
  const status = (st) => act(st, async () => {
    const { data } = await api.post(`/admin/ads/${ad.id}/status`, { status: st });
    setAd(data);
    toast.success(`Status: ${LABELS[data.status]}`);
    onSaved();
  });
  const upload = (e) => act("up", async () => {
    const fd = new FormData();
    fd.append("file", e.target.files[0]);
    const { data } = await api.post(`/admin/ads/${ad.id}/upload-audio`, fd);
    setAd(data);
    toast.success("Áudio enviado");
    onSaved();
  });
  const previewNorm = async () => {
    const { data } = await api.post("/admin/tts/normalize", { text: ad.text, pronunciations: p.pronunciations });
    setNorm(data);
  };
  const toggleDay = (i) => set("days", (ad.days || []).includes(i) ? ad.days.filter((d) => d !== i) : [...(ad.days || []), i]);
  return (
    <Dialog open={!!adId} onOpenChange={onClose}>
      <DialogContent className="bg-card max-w-6xl max-h-[92vh] overflow-y-auto" data-testid="ad-editor-dialog">
        {!ad ? <Loading /> : <>
          <DialogHeader><DialogTitle className="flex items-center gap-3 flex-wrap">{ad.title} <StatusBadge testid="ad-editor-status" status={ad.status} /></DialogTitle></DialogHeader>
          <Tabs defaultValue="edit">
            <TabsList><TabsTrigger value="edit" data-testid="ad-tab-edit">Editor</TabsTrigger><TabsTrigger value="hist" data-testid="ad-tab-history">Histórico ({extra.versions.length})</TabsTrigger></TabsList>
            <TabsContent value="edit" className="grid lg:grid-cols-[1.4fr_1fr] gap-6 mt-4">
              <div className="space-y-4">
                <div className="grid sm:grid-cols-2 gap-4">
                  <Field label="Título"><Input data-testid="ad-title-input" value={ad.title} onChange={(e) => set("title", e.target.value)} /></Field>
                  <Field label="Cliente"><NativeSelect testid="ad-client-select" value={ad.business_id || ""} onChange={(v) => set("business_id", v || null)}><option value="">Todas as rádios (institucional)</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect></Field>
                  <Field label="Categoria"><NativeSelect testid="ad-category-select" value={ad.category_id || ""} onChange={(v) => set("category_id", v)}><option value="">—</option>{cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect></Field>
                  <div className="flex items-center gap-3 rounded-lg border border-border p-3">
                    <Switch
                      data-testid="ad-background-music-toggle"
                      checked={ad.background_music_enabled !== false}
                      onCheckedChange={(value) => set("background_music_enabled", value)}
                    />
                    <div>
                      <p className="text-sm font-medium">Fundo musical automático</p>
                      <p className="text-xs text-slate-400">Desative quando o MP3 do anúncio já tiver música de fundo.</p>
                    </div>
                  </div>
                </div>
                <CopyAssistant businessName={ad.business_name} onText={(t) => set("text", t)} />
                <Field label="Texto do anúncio" hint={`Duração estimada: ~${Math.round((ad.text || "").split(/\s+/).filter(Boolean).length / 2.6 / p.speed + ((ad.text || "").match(/[.!?]/g) || []).length * p.pause)}s`}>
                  <Textarea data-testid="ad-text-input" rows={6} value={ad.text} onChange={(e) => set("text", e.target.value)} />
                </Field>
                {voices.find((v) => v.id === p.voice)?.provider === "elevenlabs" && (
                  <Button type="button" size="sm" variant="secondary" disabled={!!busy || !ad.text?.trim()} onClick={() => act("tags", async () => {
                    const { data } = await api.post("/admin/tts/auto-tags", { text: ad.text });
                    set("text", data.text);
                    toast.success("Tags adicionadas. Revise o texto antes de gerar o áudio.");
                  })} data-testid="tts-auto-tags-btn">
                    {busy === "tags" ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Wand2 className="w-4 h-4 mr-1" />}
                    Adicionar tags automaticamente
                  </Button>
                )}
                <Button type="button" size="sm" variant="ghost" onClick={previewNorm} data-testid="ad-preview-normalized-btn">Ver como será lido</Button>
                {norm && <p className="text-xs text-slate-300 bg-secondary rounded-lg p-3" data-testid="ad-normalized-text">{norm.text}</p>}
                <div className="grid sm:grid-cols-2 gap-4">
                  <Field label="Início da veiculação"><Input data-testid="ad-start-date-input" type="date" value={ad.start_date || ""} onChange={(e) => set("start_date", e.target.value)} /></Field>
                  <Field label="Validade (último dia)"><Input data-testid="ad-end-date-input" type="date" value={ad.end_date || ""} onChange={(e) => set("end_date", e.target.value)} /></Field>
                  <Field label="Horário inicial"><Input type="time" value={ad.hour_start || ""} onChange={(e) => set("hour_start", e.target.value)} /></Field>
                  <Field label="Horário final"><Input type="time" value={ad.hour_end || ""} onChange={(e) => set("hour_end", e.target.value)} /></Field>
                </div>
                <Field label="Dias permitidos (nenhum = todos)">
                  <div className="flex flex-wrap gap-2">{WEEKDAYS.map((d, i) => <button type="button" key={d} onClick={() => toggleDay(i)} data-testid={`ad-day-${i}`} className={`px-3 py-1.5 rounded-full text-xs border ${(ad.days || []).includes(i) ? "bg-primary border-primary text-white" : "border-border text-slate-400"}`}>{d}</button>)}</div>
                </Field>
              </div>
              <div className="space-y-5">
                <Panel title="Locução">
                  <TtsControls p={p} setP={setP} voices={voices} />
                  <div className="flex flex-wrap gap-2 mt-5">
                    <Button data-testid="tts-generate-btn" disabled={!!busy} onClick={generate}>{busy === "gen" ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Wand2 className="w-4 h-4 mr-1" />}{ad.audio_file_id ? "Gerar novamente" : "Gerar áudio"}</Button>
                    <label className="relative inline-flex overflow-hidden"><input type="file" accept=".mp3,audio/mpeg,audio/*" className="absolute inset-0 h-full w-full opacity-0 cursor-pointer" onChange={upload} data-testid="ad-upload-audio-input" /><span className="inline-flex items-center h-10 px-4 rounded-md bg-secondary text-sm cursor-pointer"><Upload className="w-4 h-4 mr-1" />Enviar MP3</span></label>
                  </div>
                </Panel>
                <Panel title="Mixagem com fundo musical">
                  <div className="space-y-4">
                    <Field label="Música de fundo">
                      <NativeSelect testid="ad-mix-track-select" value={mix.track_id} onChange={(v) => setMix({ ...mix, track_id: v })}>
                        <option value="">Selecione uma faixa da biblioteca</option>
                        {tracks.filter((t) => t.status === "ativa").map((t) => <option key={t.id} value={t.id}>{t.artist} — {t.title}</option>)}
                      </NativeSelect>
                    </Field>
                    <div className="grid sm:grid-cols-2 gap-4">
                      <Field label={`Volume da música fora da locução: ${Math.round(mix.music_volume * 100)}%`}>
                        <Slider data-testid="ad-mix-volume-slider" value={[mix.music_volume * 100]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, music_volume: v[0] / 100 })} />
                      </Field>
                      <Field label={`Volume da música durante a voz: ${Math.round(mix.voice_music_volume * 100)}%`}>
                        <Slider data-testid="ad-mix-voice-volume-slider" value={[mix.voice_music_volume * 100]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, voice_music_volume: v[0] / 100 })} />
                      </Field>
                      <Field label={`Fade in da música: ${mix.fade_in_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-fade-in-slider" value={[mix.fade_in_s * 10]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, fade_in_s: v[0] / 10 })} />
                      </Field>
                      <Field label={`Fade out da música: ${mix.fade_out_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-fade-out-slider" value={[mix.fade_out_s * 10]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, fade_out_s: v[0] / 10 })} />
                      </Field>
                      <Field label={`Tempo para baixar a música: ${mix.duck_in_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-duck-in-slider" value={[mix.duck_in_s * 10]} min={0} max={50} step={1} onValueChange={(v) => setMix({ ...mix, duck_in_s: v[0] / 10 })} />
                      </Field>
                      <Field label={`Tempo para recuperar o volume: ${mix.duck_out_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-duck-out-slider" value={[mix.duck_out_s * 10]} min={0} max={50} step={1} onValueChange={(v) => setMix({ ...mix, duck_out_s: v[0] / 10 })} />
                      </Field>
                      <Field label={`Ponto de início da música: ${mix.music_start_s.toFixed(1)}s`}>
                        <Input data-testid="ad-mix-start-input" type="number" min={0} step={0.5} value={mix.music_start_s} onChange={(e) => setMix({ ...mix, music_start_s: Math.max(0, Number(e.target.value) || 0) })} />
                      </Field>
                      <Field label={`Música antes da voz: ${mix.pre_roll_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-preroll-slider" value={[mix.pre_roll_s * 10]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, pre_roll_s: v[0] / 10 })} />
                      </Field>
                      <Field label={`Música após a voz: ${mix.post_roll_s.toFixed(1)}s`}>
                        <Slider data-testid="ad-mix-postroll-slider" value={[mix.post_roll_s * 10]} min={0} max={100} step={1} onValueChange={(v) => setMix({ ...mix, post_roll_s: v[0] / 10 })} />
                      </Field>
                    </div>
                    <p className="text-xs text-muted-foreground">A música começa no ponto escolhido, reduz suavemente durante a locução, recupera o volume no final e encerra com fade out. A mixagem substitui o áudio atual do anúncio, mantendo o MP3 final na prévia.</p>
                    <Button type="button" data-testid="ad-mix-generate-btn" disabled={!!busy || !ad.audio_file_id || !mix.track_id} onClick={mixAudio}>
                      {busy === "mix" ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Wand2 className="w-4 h-4 mr-1" />}Gerar mixagem
                    </Button>
                  </div>
                </Panel>
                <Panel title="Prévia">
                  {ad.audio_file_id ? <>
                    <audio ref={audioRef} controls src={fileUrl(ad.audio_file_id)} className="w-full" data-testid="ad-audio-preview" />
                    <p className="text-xs text-slate-400 mt-2">Duração: {ad.duration}s • {ad.audio_source === "video_extract" ? "Extraído de vídeo" : ad.audio_source === "upload" ? "Enviado" : ad.audio_source === "mix" ? "Mixagem com fundo musical" : ad.audio_provisional ? "Voz PROVISÓRIA" : "Voz oficial"}{ad.client_approval_required ? (ad.client_approved_at ? " • Aprovado pelo cliente" : " • Aguardando aprovação do cliente") : ""}</p>
                  </> : <p className="text-sm text-slate-500">Nenhum áudio. Gere ou envie um MP3.</p>}
                </Panel>
                <div className="flex flex-wrap gap-2">
                  <Button variant="secondary" disabled={!!busy} onClick={() => act("save", () => save(false))} data-testid="ad-save-draft-btn"><Save className="w-4 h-4 mr-1" />Salvar rascunho</Button>
                  <Button variant="secondary" disabled={!!busy} onClick={() => act("ap", async () => { await save(true); await status("aguardando_aprovacao"); })} data-testid="ad-submit-approval-btn">Enviar p/ aprovação</Button>
                  <Button variant="secondary" disabled={!!busy || !ad.audio_file_id} onClick={() => status("aprovado")} data-testid="ad-approve-btn"><CheckCircle2 className="w-4 h-4 mr-1" />Aprovar anúncio</Button>
                  <Button disabled={!!busy || !ad.audio_file_id} onClick={publish} data-testid="ad-publish-btn"><Send className="w-4 h-4 mr-1" />Publicar na programação</Button>
                </div>
                <div className="flex flex-wrap gap-2">
                  {["pausado", "rejeitado", "arquivado"].map((s) => <Button key={s} size="sm" variant="ghost" onClick={() => status(s)} data-testid={`ad-status-${s}-btn`}>{LABELS[s]}</Button>)}
                </div>
              </div>
            </TabsContent>
            <TabsContent value="hist" className="mt-4 space-y-6">
              <div><p className="font-semibold mb-2">Status</p>{(ad.history || []).slice().reverse().map((h, i) => <p key={i} className="text-sm text-slate-300">{fmtDateTime(h.at)} — <StatusBadge status={h.status} /> {h.by} {h.note && `• ${h.note}`}</p>)}</div>
              <div><p className="font-semibold mb-2">Versões (conteúdo anterior → novo)</p>
                {extra.versions.length === 0 ? <Empty>Sem alterações registradas.</Empty> : extra.versions.map((v) => (
                  <div key={v.id} className="rounded-xl border border-border p-3 mb-2 text-xs" data-testid={`ad-version-${v.version}`}>
                    <p className="font-semibold">v{v.version} • {fmtDateTime(v.created_at)} • {v.changed_by} • {v.reason}</p>
                    {v.before.text !== v.after.text && <><p className="text-red-300 mt-1">− {v.before.text}</p><p className="text-emerald-300">+ {v.after.text}</p></>}
                    {(v.before.end_date !== v.after.end_date || v.before.start_date !== v.after.start_date) && <p className="mt-1">Período: {fmtDate(v.before.start_date)}–{fmtDate(v.before.end_date)} → {fmtDate(v.after.start_date)}–{fmtDate(v.after.end_date)}</p>}
                  </div>
                ))}
              </div>
              <div><p className="font-semibold mb-2">Gerações de áudio</p>{extra.generations.map((g) => <p key={g.id} className="text-xs text-slate-400">{fmtDateTime(g.created_at)} • {g.provider} • {g.chars} caracteres • US$ {g.cost_usd}{g.provisional ? " • PROVISÓRIA" : ""}</p>)}</div>
            </TabsContent>
          </Tabs>
        </>}
      </DialogContent>
    </Dialog>
  );
}

export default function Ads() {
  const [rows, setRows] = useState(null);
  const [videoOpen, setVideoOpen] = useState(false);
  const [videoClientId, setVideoClientId] = useState("");
  const [videoTitle, setVideoTitle] = useState("");
  const [videoFile, setVideoFile] = useState(null);
  const [videoBusy, setVideoBusy] = useState(false);
  const [f, setF] = useState({ status: "", business_id: "", category_id: "" });
  const [clients, setClients] = useState([]);
  const [cats, setCats] = useState([]);
  const [voices, setVoices] = useState({ voices: [], default: "openai:onyx" });
  const [tracks, setTracks] = useState([]);
  const [edit, setEdit] = useState(null);
  const load = useCallback(() => api.get("/admin/ads", { params: f }).then((r) => setRows(r.data)), [f]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api.get("/admin/clients").then((r) => setClients(r.data));
    api.get("/categories").then((r) => setCats(r.data));
    api.get("/admin/tts/voices").then((r) => setVoices(r.data));
    api.get("/admin/music/tracks").then((r) => setTracks(r.data.tracks || [])).catch(() => setTracks([]));
  }, []);
  const create = async () => {
    try {
      const { data } = await api.post("/admin/ads", { title: "Novo anúncio", text: "" });
      setEdit(data.id);
      load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const removeDraft = async (ad) => {
    if (!window.confirm(`Excluir definitivamente o rascunho "${ad.title}"? Esta ação não pode ser desfeita.`)) return;
    try {
      await api.delete(`/admin/ads/${ad.id}`);
      toast.success("Rascunho excluído");
      await load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const extractVideo = async (e) => {
    e.preventDefault();
    if (!videoClientId) {
      toast.error("Selecione o cliente que receberá o anúncio.");
      return;
    }
    if (!videoFile) {
      toast.error("Selecione um vídeo para extrair o áudio.");
      return;
    }
    const fd = new FormData();
    fd.append("business_id", videoClientId);
    fd.append("title", videoTitle.trim());
    fd.append("file", videoFile);
    setVideoBusy(true);
    try {
      const { data } = await api.post("/admin/ads/extract-video", fd);
      toast.success("Áudio extraído e adicionado ao pool do cliente como rascunho.");
      setVideoOpen(false);
      setVideoClientId("");
      setVideoTitle("");
      setVideoFile(null);
      await load();
      setEdit(data.id);
    } catch (e2) {
      toast.error(errMsg(e2));
    } finally {
      setVideoBusy(false);
    }
  };
  const catName = (id) => cats.find((c) => c.id === id)?.name || "—";
  return (
    <div>
      <PageHeader title="Anúncios" subtitle="Crie, gere a locução, aprove e publique. A validade é controlada automaticamente.">
        <Button type="button" variant="secondary" className="rounded-full" onClick={() => setVideoOpen(true)} data-testid="extract-video-audio-btn">
          <FileVideo className="w-4 h-4 mr-1" />Extrair áudio de vídeo
        </Button>
        <Button data-testid="new-ad-btn" className="rounded-full" onClick={create}><Plus className="w-4 h-4 mr-1" />Novo anúncio</Button>
      </PageHeader>
      <Dialog open={videoOpen} onOpenChange={(open) => {
        if (!videoBusy) {
          setVideoOpen(open);
          if (!open) { setVideoFile(null); setVideoTitle(""); setVideoClientId(""); }
        }
      }}>
        <DialogContent className="bg-card max-w-xl" data-testid="extract-video-audio-dialog">
          <DialogHeader><DialogTitle>Extrair áudio de vídeo</DialogTitle></DialogHeader>
          <form onSubmit={extractVideo} className="space-y-4">
            <Field label="Cliente que receberá o anúncio">
              <NativeSelect testid="extract-video-client-select" value={videoClientId} onChange={setVideoClientId}>
                <option value="">Selecione um cliente</option>
                {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </NativeSelect>
            </Field>
            <Field label="Título do anúncio (opcional)" hint="Quando vazio, o nome do arquivo será utilizado.">
              <Input data-testid="extract-video-title-input" value={videoTitle} onChange={(e) => setVideoTitle(e.target.value)} maxLength={160} placeholder="Ex.: Promoção de fim de semana" />
            </Field>
            <Field label="Vídeo" hint="MP4, MOV, M4V, AVI, MKV, WEBM, MPEG, MPG, 3GP ou WMV. Máximo de 200 MB e 10 minutos.">
              <Input
                data-testid="extract-video-file-input"
                type="file"
                accept="video/mp4,video/quicktime,video/x-msvideo,video/x-matroska,video/webm,video/*,.mp4,.mov,.m4v,.avi,.mkv,.webm,.mpeg,.mpg,.3gp,.wmv"
                onChange={(e) => setVideoFile(e.target.files?.[0] || null)}
                required
              />
              {videoFile && <p className="text-xs text-slate-400 mt-1">{videoFile.name} • {(videoFile.size / (1024 * 1024)).toFixed(1)} MB</p>}
            </Field>
            <div className="rounded-lg border border-border bg-secondary/40 p-3 text-xs text-slate-400">
              O sistema extrairá somente o áudio e salvará em MP3. O vídeo temporário será descartado. O anúncio será criado como rascunho no pool do cliente e não entrará no ar automaticamente.
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" disabled={videoBusy} onClick={() => setVideoOpen(false)}>Cancelar</Button>
              <Button type="submit" disabled={videoBusy || !videoClientId || !videoFile} data-testid="extract-video-submit-btn">
                {videoBusy ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <FileVideo className="w-4 h-4 mr-1" />}
                {videoBusy ? "Extraindo áudio..." : "Extrair e adicionar ao pool"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
      <Panel>
        <div className="grid sm:grid-cols-3 gap-3 mb-4">
          <NativeSelect testid="ads-status-filter" value={f.status} onChange={(v) => setF({ ...f, status: v })}><option value="">Todos os status</option>{AD_STATUSES.map((s) => <option key={s} value={s}>{LABELS[s]}</option>)}</NativeSelect>
          <NativeSelect testid="ads-client-filter" value={f.business_id} onChange={(v) => setF({ ...f, business_id: v })}><option value="">Todos os clientes</option><option value="global">Institucional (todas)</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect>
          <NativeSelect testid="ads-category-filter" value={f.category_id} onChange={(v) => setF({ ...f, category_id: v })}><option value="">Todas as categorias</option>{cats.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect>
        </div>
        {!rows ? <Loading /> : rows.length === 0 ? <Empty>Nenhum anúncio.</Empty> : (
          <Table cols={["Título", "Cliente", "Categoria", "Período", "Execuções", "Status", "Ações"]} testid="ads-table">
            {rows.map((a) => (
              <tr key={a.id} className="hover:bg-secondary/40 cursor-pointer" onClick={() => setEdit(a.id)} data-testid={`ad-row-${a.id}`}>
                <Td className="font-semibold">{a.title}{a.audio_provisional && <span className="ml-2 text-[10px] text-amber-300">PROVISÓRIA</span>}</Td><Td className="text-slate-400">{a.business_name}</Td><Td>{catName(a.category_id)}</Td>
                <Td className="whitespace-nowrap">{fmtDate(a.start_date)} – {fmtDate(a.end_date)}</Td><Td>{a.play_count || 0}</Td><Td><StatusBadge status={a.status} /></Td>
                <Td className="text-right">
                  {a.status === "rascunho" && <Button type="button" size="icon" variant="ghost" title="Excluir rascunho"
                    data-testid={`delete-draft-${a.id}`} onClick={(e) => { e.stopPropagation(); removeDraft(a); }}>
                    <Trash2 className="w-4 h-4 text-red-400" />
                  </Button>}
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
      <AdEditor adId={edit} onClose={() => setEdit(null)} onSaved={load} clients={clients} cats={cats} voices={voices.voices} defaultVoice={voices.default} tracks={tracks} />
    </div>
  );
}
