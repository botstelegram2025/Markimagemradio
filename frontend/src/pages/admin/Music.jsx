import { useEffect, useState, useCallback } from "react";
import { toast } from "sonner";
import { Upload, FileArchive, RefreshCw, ShieldCheck, Copy, Music2, Radio } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { PageHeader, Panel, StatusBadge, Table, Td, Loading, Field, Empty, NativeSelect } from "@/components/common";
import { api, errMsg, fileUrl } from "@/lib/api";
import { fmtDateTime, fmtDur, LABELS } from "@/lib/format";

function Importer({ onDone }) {
  const [genre, setGenre] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [audioUrl, setAudioUrl] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [urlBusy, setUrlBusy] = useState(false);
  const importUrl = async () => {
    if (!audioUrl.trim() || !authorized) return;
    const fd = new FormData();
    fd.append("url", audioUrl.trim());
    fd.append("genre", genre);
    fd.append("package_name", name);
    fd.append("authorized", "true");
    setUrlBusy(true);
    setResult(null);
    try {
      const { data } = await api.post("/admin/music/import-audio-url", fd, { timeout: 60000 });
      setResult(data);
      if (data.accepted) {
        toast.success("Música cadastrada e playlist atualizada");
        setAudioUrl("");
        setAuthorized(false);
        onDone();
      } else if (data.duplicates?.length) {
        toast.info("Essa música já está cadastrada na biblioteca");
      } else {
        toast.error(data.rejected?.[0]?.reason || "Não foi possível importar o áudio");
      }
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setUrlBusy(false);
    }
  };
  const send = async (files, zip) => {
    if (!files?.length) return;
    setBusy(true);
    const fd = new FormData();
    if (zip) fd.append("file", files[0]);
    else Array.from(files).forEach((f) => fd.append("files", f));
    fd.append("genre", genre);
    fd.append("package_name", name);
    try {
      const { data } = await api.post(zip ? "/admin/music/upload-zip" : "/admin/music/upload", fd, { timeout: 600000 });
      setResult(data);
      toast.success(`${data.accepted} música(s) importada(s)`);
      onDone();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Panel title="Importar músicas autorizadas">
      <p className="text-xs text-slate-400 mb-4 flex gap-2"><ShieldCheck className="w-4 h-4 text-primary shrink-0" />Importe apenas músicas licenciadas para execução pública comercial no Brasil (ECAD/licenças aplicáveis). Não use downloads de plataformas de streaming.</p>
      <div className="grid sm:grid-cols-2 gap-4">
        <Field label="Nome do pacote (opcional)"><Input data-testid="music-package-name-input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Gênero / categoria musical (opcional)"><Input data-testid="music-genre-input" value={genre} onChange={(e) => setGenre(e.target.value)} placeholder="Ex.: Sertanejo, Pop, MPB" /></Field>
      </div>
      <div className="flex flex-wrap gap-3 mt-4">
        <label className="relative inline-flex overflow-hidden"><input type="file" multiple accept=".mp3,.m4a,audio/mpeg,audio/mp4,audio/x-m4a" className="absolute inset-0 h-full w-full opacity-0 cursor-pointer" disabled={busy} onChange={(e) => send(e.target.files, false)} data-testid="music-upload-files-input" /><span className="inline-flex items-center h-10 px-4 rounded-md bg-primary text-white text-sm cursor-pointer"><Upload className="w-4 h-4 mr-2" />{busy ? "Processando…" : "Enviar MP3/M4A (lote)"}</span></label>
        <label className="relative inline-flex overflow-hidden"><input type="file" accept=".zip,application/zip" className="absolute inset-0 h-full w-full opacity-0 cursor-pointer" disabled={busy} onChange={(e) => send(e.target.files, true)} data-testid="music-upload-zip-input" /><span className="inline-flex items-center h-10 px-4 rounded-md bg-secondary text-sm cursor-pointer"><FileArchive className="w-4 h-4 mr-2" />Enviar pacote ZIP</span></label>
      </div>
      <div className="mt-5 rounded-xl border border-border p-4 space-y-3" data-testid="music-import-by-link">
        <div>
          <p className="font-semibold text-sm">Adicionar pelo link de áudio</p>
          <p className="text-xs text-slate-400 mt-1">Cole um link HTTPS direto para um arquivo MP3 ou M4A público. Links de páginas do YouTube não permitem importar o áudio diretamente por este recurso.</p>
        </div>
        <Field label="Link direto do arquivo MP3/M4A">
          <Input data-testid="music-audio-url-input" type="url" placeholder="https://site.com.br/audio/musica.mp3" value={audioUrl} onChange={(e) => setAudioUrl(e.target.value)} disabled={urlBusy || busy} />
        </Field>
        <label className="flex items-start gap-2 text-xs text-slate-400">
          <input data-testid="music-audio-authorized-checkbox" type="checkbox" checked={authorized} onChange={(e) => setAuthorized(e.target.checked)} className="mt-0.5" disabled={urlBusy || busy} />
          Confirmo que tenho autorização para armazenar e executar publicamente este áudio.
        </label>
        <Button type="button" data-testid="music-import-audio-url-btn" onClick={importUrl} disabled={!audioUrl.trim() || !authorized || urlBusy || busy}>
          <Music2 className="w-4 h-4 mr-2" />{urlBusy ? "Importando áudio…" : "Importar e adicionar à playlist"}
        </Button>
        <p className="text-[11px] text-slate-500">MP3/M4A até 30 MB • HTTPS • sem redirecionamentos • a faixa entra na nova versão da playlist; a música em reprodução não é interrompida.</p>
      </div>
      {result && (
        <div className="mt-4 text-sm rounded-xl border border-border p-4" data-testid="music-import-result">
          <p><strong>{result.accepted}</strong> aceitas • <strong>{result.duplicates.length}</strong> duplicadas • <strong>{result.rejected.length}</strong> rejeitadas • duração {fmtDur(result.total_duration)} • playlist v{result.playlist_version}</p>
          {result.rejected.map((r, i) => <p key={i} className="text-xs text-red-300">✕ {r.file}: {r.reason}</p>)}
          {result.duplicates.map((r, i) => <p key={i} className="text-xs text-amber-300">≡ {r.file}: {r.reason}</p>)}
        </div>
      )}
    </Panel>
  );
}

function Tracks({ tick }) {
  const [d, setD] = useState(null);
  const [f, setF] = useState({ q: "", status: "", genre: "" });
  const load = useCallback(() => api.get("/admin/music/tracks", { params: f }).then((r) => setD(r.data)), [f]);
  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load, tick]);
  const setStatus = async (t, status) => {
    try {
      if (status === "excluida") await api.delete(`/admin/music/tracks/${t.id}`);
      else await api.patch(`/admin/music/tracks/${t.id}`, { status });
      load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Panel>
      <div className="grid sm:grid-cols-3 gap-3 mb-4">
        <Input data-testid="tracks-search-input" placeholder="Buscar título ou artista" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <NativeSelect testid="tracks-status-filter" value={f.status} onChange={(v) => setF({ ...f, status: v })}><option value="">Todos os status</option>{["ativa", "pausada", "retirada", "indisponivel"].map((s) => <option key={s} value={s}>{LABELS[s]}</option>)}</NativeSelect>
        <NativeSelect value={f.genre} onChange={(v) => setF({ ...f, genre: v })}><option value="">Todos os gêneros</option>{(d?.genres || []).map((g) => <option key={g}>{g}</option>)}</NativeSelect>
      </div>
      {!d ? <Loading /> : d.tracks.length === 0 ? <Empty>Nenhuma música. Importe um pacote acima.</Empty> : (
        <Table cols={["Título", "Artista", "Duração", "Gênero", "Origem", "Execuções", "Status", "Ações"]} testid="tracks-table">
          {d.tracks.map((t) => (
            <tr key={t.id} data-testid={`track-row-${t.id}`}>
              <Td className="font-semibold">{t.title}</Td><Td className="text-slate-400">{t.artist}</Td><Td className="font-mono text-xs">{fmtDur(t.duration)}</Td><Td>{t.genre}</Td>
              <Td className="text-xs text-slate-500 max-w-[160px] truncate">{t.source_filename}</Td><Td>{t.play_count}</Td><Td><StatusBadge status={t.status} /></Td>
              <Td><NativeSelect className="h-8 w-32" testid={`track-action-${t.id}`} value="" onChange={(v) => v && setStatus(t, v)}><option value="">Alterar…</option><option value="ativa">Ativar</option><option value="pausada">Pausar</option><option value="retirada">Retirar</option><option value="excluida">Excluir</option></NativeSelect></Td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

function Packages({ tick }) {
  const [rows, setRows] = useState(null);
  const [dups, setDups] = useState([]);
  useEffect(() => {
    api.get("/admin/music/packages").then((r) => setRows(r.data));
    api.get("/admin/music/duplicates").then((r) => setDups(r.data));
  }, [tick]);
  return (
    <div className="space-y-6">
      <Panel title="Histórico de importações (o pacote mais recente tem prioridade)">
        {!rows ? <Loading /> : rows.length === 0 ? <Empty>Nenhum pacote importado.</Empty> : (
          <Table cols={["Data", "Pacote", "Origem", "Faixas", "Duração", "Rejeitadas", "Duplicadas"]} testid="packages-table">
            {rows.map((p) => <tr key={p.id}><Td>{fmtDateTime(p.created_at)}</Td><Td className="font-semibold">{p.name}</Td><Td>{p.source.toUpperCase()}</Td><Td>{p.track_ids.length}</Td><Td>{fmtDur(p.total_duration)}</Td><Td>{p.rejected.length}</Td><Td>{p.duplicates.length}</Td></tr>)}
          </Table>
        )}
      </Panel>
      <Panel title={<span className="flex items-center gap-2"><Copy className="w-4 h-4" />Possíveis duplicadas (mesmo título e artista)</span>}>
        {dups.length === 0 ? <p className="text-sm text-slate-500">Nenhuma duplicidade encontrada.</p> : dups.map((g, i) => <p key={i} className="text-sm py-1">{g.title} — {g.artist} <span className="text-slate-500">({g.tracks.length} cópias)</span></p>)}
      </Panel>
    </div>
  );
}


function BackgroundMusicLibrary() {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const load = useCallback(async () => {
    try {
      const response = await api.get("/admin/background-music");
      setData(response.data);
    } catch (e) {
      toast.error(errMsg(e));
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const upload = async (files) => {
    if (!files?.length) return;
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append("files", f));
    setBusy(true);
    setResult(null);
    try {
      const response = await api.post("/admin/background-music/upload", fd, { timeout: 600000 });
      setResult(response.data);
      toast.success(String(response.data.accepted) + " fundo(s) musical(is) adicionado(s)");
      await load();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const setStatus = async (track, status) => {
    try {
      await api.patch("/admin/background-music/" + track.id, { status });
      await load();
      toast.success(status === "ativa" ? "Fundo musical ativado" : status === "pausada" ? "Fundo musical pausado" : "Fundo musical excluído da biblioteca");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  return (
    <div className="space-y-6">
      <Panel title="Banco de fundos musicais dos anúncios">
        <p className="text-sm text-slate-400 mb-4">Cadastre trilhas instrumentais ou ambientes discretos para acompanhar a locução dos anúncios. A rádio escolhe uma faixa aleatória e evita repetir a mesma faixa em sequência sempre que houver outra disponível. Use somente áudios licenciados para execução pública comercial.</p>
        <div className="grid sm:grid-cols-3 gap-3 mb-4">
          <div className="rounded-xl border border-border p-4"><p className="text-xs text-slate-400">Tempo cadastrado</p><p className="text-xl font-bold">{data ? fmtDur(data.total_duration) : "—"}</p></div>
          <div className="rounded-xl border border-border p-4"><p className="text-xs text-slate-400">Limite máximo</p><p className="text-xl font-bold">5 horas</p></div>
          <div className="rounded-xl border border-border p-4"><p className="text-xs text-slate-400">Tempo disponível</p><p className="text-xl font-bold">{data ? fmtDur(data.remaining_duration) : "—"}</p></div>
        </div>
        <label className="relative inline-flex overflow-hidden">
          <input
            type="file"
            multiple
            accept=".mp3,audio/mpeg"
            className="absolute inset-0 h-full w-full opacity-0 cursor-pointer"
            disabled={busy || (data?.remaining_duration ?? 0) <= 0}
            onChange={(e) => { upload(e.target.files); e.target.value = ""; }}
            data-testid="background-music-upload-input"
          />
          <span className={"inline-flex items-center h-10 px-4 rounded-md text-sm " + (busy || (data?.remaining_duration ?? 0) <= 0 ? "bg-secondary text-slate-500" : "bg-primary text-white cursor-pointer")}>
            <Upload className="w-4 h-4 mr-2" />{busy ? "Enviando arquivos…" : "Adicionar fundos musicais MP3"}
          </span>
        </label>
        <p className="text-xs text-slate-500 mt-2">Somente MP3 • até 30 MB por arquivo • arquivos ativos e pausados contam no limite de cinco horas. Envie apenas trilhas com autorização para uso comercial.</p>
      </Panel>

      {result && (
        <Panel title="Resultado do envio">
          <p className="text-sm"><strong>{result.accepted}</strong> adicionados • <strong>{result.duplicates.length}</strong> duplicados • <strong>{result.rejected.length}</strong> rejeitados</p>
          {result.rejected.map((r, i) => <p key={i} className="text-xs text-red-300 mt-1">✕ {r.file}: {r.reason}</p>)}
          {result.duplicates.map((r, i) => <p key={i} className="text-xs text-amber-300 mt-1">≡ {r.file}: {r.reason}</p>)}
        </Panel>
      )}

      <Panel title="Faixas cadastradas">
        {!data ? <Loading /> : data.tracks.length === 0 ? <Empty>Nenhum fundo musical cadastrado.</Empty> : (
          <Table cols={["Faixa", "Duração", "Seleções", "Status", "Ações"]} testid="background-music-table">
            {data.tracks.map((track) => (
              <tr key={track.id} data-testid={"background-track-" + track.id}>
                <Td><div className="flex items-center gap-2"><Music2 className="w-4 h-4 text-slate-500 shrink-0" /><div className="min-w-0"><p className="font-semibold truncate">{track.title}</p><p className="text-xs text-slate-500 truncate">{track.artist} • {track.source_filename}</p></div></div></Td>
                <Td className="font-mono text-xs">{fmtDur(track.duration)}</Td>
                <Td>{track.play_count || 0}</Td>
                <Td><StatusBadge status={track.status} /></Td>
                <Td><NativeSelect className="h-8 w-32" value="" onChange={(v) => v && setStatus(track, v)} testid={"background-track-action-" + track.id}>
                  <option value="">Alterar…</option>
                  {track.status !== "ativa" && <option value="ativa">Ativar</option>}
                  {track.status !== "pausada" && <option value="pausada">Pausar</option>}
                  {track.status !== "excluida" && <option value="excluida">Excluir</option>}
                </NativeSelect></Td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
    </div>
  );
}

function JingleLibrary() {
  const [data, setData] = useState(null);
  const [clients, setClients] = useState([]);
  const [selectedBusinessId, setSelectedBusinessId] = useState("");
  const [settings, setSettings] = useState({ enabled: false, interval_songs: 3 });
  const [intervalDrafts, setIntervalDrafts] = useState({});
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const load = useCallback(async () => {
    try {
      const response = await api.get("/admin/radio/jingles");
      setData(response.data);
    } catch (e) {
      toast.error(errMsg(e));
    }
  }, []);

  useEffect(() => {
    load();
    api.get("/admin/clients")
      .then((response) => setClients(response.data || []))
      .catch((e) => toast.error(errMsg(e)));
  }, [load]);

  useEffect(() => {
    if (!selectedBusinessId) {
      setSettings({ enabled: false, interval_songs: 3 });
      setSettingsLoading(false);
      return;
    }
    let active = true;
    setSettings({ enabled: false, interval_songs: 3 });
    setSettingsLoading(true);
    api.get("/admin/radio/jingles/settings", {
      params: { business_id: selectedBusinessId },
    }).then((response) => {
      if (active) setSettings(response.data);
    }).catch((e) => {
      if (active) toast.error(errMsg(e));
    }).finally(() => {
      if (active) setSettingsLoading(false);
    });
    return () => { active = false; };
  }, [selectedBusinessId]);

  const saveSettings = async (patch) => {
    if (!selectedBusinessId) {
      toast.error("Selecione o cliente das vinhetas.");
      return;
    }
    const payload = {
      business_id: selectedBusinessId,
      enabled: settings.enabled,
      interval_songs: settings.interval_songs,
      ...patch,
    };
    try {
      const response = await api.put("/admin/radio/jingles/settings", payload);
      setSettings(response.data);
      toast.success("Programação de vinhetas atualizada para este cliente");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  const upload = async (files) => {
    if (!files?.length) return;
    if (!selectedBusinessId) {
      toast.error("Selecione o cliente que receberá as vinhetas.");
      return;
    }
    const fd = new FormData();
    fd.append("business_id", selectedBusinessId);
    Array.from(files).forEach((file) => fd.append("files", file));
    setBusy(true);
    setResult(null);
    try {
      const response = await api.post("/admin/radio/jingles/upload", fd, { timeout: 600000 });
      setResult(response.data);
      toast.success(String(response.data.accepted) + " vinheta(s) adicionada(s) ao cliente");
      await load();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const setStatus = async (jingle, status) => {
    try {
      await api.patch("/admin/radio/jingles/" + jingle.id, { status });
      await load();
      toast.success(status === "ativa" ? "Vinheta ativada" : status === "pausada" ? "Vinheta pausada" : "Vinheta retirada da biblioteca");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  const setInterval = async (jingle) => {
    const interval = Math.max(1, Math.min(50, Number(intervalDrafts[jingle.id] ?? jingle.interval_songs) || 1));
    try {
      await api.patch("/admin/radio/jingles/" + jingle.id, { interval_songs: interval });
      setIntervalDrafts((current) => ({ ...current, [jingle.id]: interval }));
      await load();
      toast.success("Intervalo individual da vinheta salvo.");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  const setBusiness = async (jingle, businessId) => {
    if (!businessId) return;
    try {
      await api.patch("/admin/radio/jingles/" + jingle.id, { business_id: businessId });
      await load();
      toast.success("Vinheta vinculada ao cliente selecionado");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  const selectedClient = clients.find((client) => client.id === selectedBusinessId);

  return (
    <div className="space-y-6">
      <Panel title="Programação de vinhetas por cliente">
        <div className="grid md:grid-cols-2 gap-4">
          <Field label="Cliente da rádio">
            <NativeSelect
              testid="radio-jingles-client-select"
              value={selectedBusinessId}
              onChange={setSelectedBusinessId}
            >
              <option value="">Selecione um cliente</option>
              {clients.map((client) => <option key={client.id} value={client.id}>{client.name}</option>)}
            </NativeSelect>
          </Field>
          <div className="text-sm text-slate-400 flex items-center">
            O intervalo agora é configurado individualmente em cada vinheta, na biblioteca abaixo.
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3 mt-4">
          <Button
            type="button"
            data-testid="radio-jingles-toggle-btn"
            aria-pressed={Boolean(settings.enabled)}
            disabled={!selectedBusinessId || settingsLoading}
            variant={settings.enabled ? "default" : "secondary"}
            onClick={() => saveSettings({ enabled: !settings.enabled })}
          >
            <Radio className="w-4 h-4 mr-2" />
            {settings.enabled ? "Vinhetas ativadas para este cliente" : "Ativar vinhetas deste cliente"}
          </Button>
          <span className="text-xs text-slate-400">
            {selectedClient
              ? settings.enabled
                ? `Na rádio ${selectedClient.name}, cada vinheta ativa seguirá seu próprio intervalo de músicas.`
                : "As vinhetas deste cliente estão desativadas. Os anúncios elegíveis continuam seguindo a programação normal."
              : "Selecione um cliente para configurar sua programação de vinhetas."}
          </span>
        </div>

        <div className="mt-5">
          <label className="relative inline-flex overflow-hidden">
            <input
              type="file"
              multiple
              accept=".mp3,audio/mpeg"
              className="absolute inset-0 h-full w-full opacity-0 cursor-pointer"
              disabled={busy || !selectedBusinessId}
              onChange={(e) => { upload(e.target.files); e.target.value = ""; }}
              data-testid="radio-jingles-upload-input"
            />
            <span className={"inline-flex items-center h-10 px-4 rounded-md text-sm " + (busy || !selectedBusinessId ? "bg-secondary text-slate-500" : "bg-primary text-white cursor-pointer")}>
              <Upload className="w-4 h-4 mr-2" />{busy ? "Enviando vinhetas…" : "Adicionar vinhetas MP3 ao cliente"}
            </span>
          </label>
          <p className="text-xs text-slate-500 mt-2">Somente MP3 • até 30 MB por arquivo • duração de 1 a 5 minutos. Cada arquivo pertence a um único cliente. O intervalo inicial é de 3 músicas e pode ser ajustado individualmente.</p>
        </div>
      </Panel>

      {result && (
        <Panel title="Resultado do envio">
          <p className="text-sm"><strong>{result.accepted}</strong> adicionadas • <strong>{result.duplicates.length}</strong> duplicadas • <strong>{result.rejected.length}</strong> rejeitadas</p>
          {result.rejected.map((row, index) => <p key={index} className="text-xs text-red-300 mt-1">✕ {row.file}: {row.reason}</p>)}
          {result.duplicates.map((row, index) => <p key={index} className="text-xs text-amber-300 mt-1">≡ {row.file}: {row.reason}</p>)}
        </Panel>
      )}

      <Panel title="Biblioteca de vinhetas cadastradas">
        {!data ? <Loading /> : data.jingles.length === 0 ? <Empty>Nenhuma vinheta cadastrada.</Empty> : (
          <Table cols={["Vinheta", "Cliente", "Intervalo", "Duração", "Execuções", "Prévia", "Status", "Ações"]} testid="radio-jingles-table">
            {data.jingles.map((jingle) => (
              <tr key={jingle.id} data-testid={"radio-jingle-" + jingle.id}>
                <Td>
                  <div className="min-w-0">
                    <p className="font-semibold truncate">{jingle.title}</p>
                    <p className="text-xs text-slate-500 truncate">{jingle.source_filename}</p>
                  </div>
                </Td>
                <Td>
                  <NativeSelect
                    className="h-8 min-w-36"
                    value={jingle.business_id || ""}
                    onChange={(value) => setBusiness(jingle, value)}
                    testid={"radio-jingle-client-" + jingle.id}
                  >
                    <option value="">Sem cliente</option>
                    {clients.map((client) => <option key={client.id} value={client.id}>{client.name}</option>)}
                  </NativeSelect>
                  {jingle.business_name && <p className="text-[10px] text-slate-500 mt-1">{jingle.business_name}</p>}
                </Td>
                <Td>
                  <div className="flex items-center gap-2 min-w-36">
                    <Input
                      type="number"
                      min="1"
                      max="50"
                      className="h-8 w-20"
                      aria-label={"Intervalo de músicas da vinheta " + jingle.title}
                      data-testid={"radio-jingle-interval-" + jingle.id}
                      value={intervalDrafts[jingle.id] ?? jingle.interval_songs ?? 3}
                      onChange={(event) => setIntervalDrafts((current) => ({ ...current, [jingle.id]: event.target.value }))}
                    />
                    <span className="text-xs text-slate-500">músicas</span>
                    <Button type="button" size="sm" variant="secondary" onClick={() => setInterval(jingle)}>Salvar</Button>
                  </div>
                </Td>
                <Td className="font-mono text-xs">{fmtDur(jingle.duration)}</Td>
                <Td>{jingle.play_count || 0}</Td>
                <Td><audio controls preload="none" src={fileUrl(jingle.file_id)} className="w-40 max-w-full" /></Td>
                <Td><StatusBadge status={jingle.status} /></Td>
                <Td>
                  <NativeSelect
                    className="h-8 w-32"
                    value=""
                    onChange={(value) => value && setStatus(jingle, value)}
                    testid={"radio-jingle-action-" + jingle.id}
                  >
                    <option value="">Alterar…</option>
                    {jingle.status !== "ativa" && <option value="ativa">Ativar</option>}
                    {jingle.status !== "pausada" && <option value="pausada">Pausar</option>}
                    {jingle.status !== "excluida" && <option value="excluida">Retirar</option>}
                  </NativeSelect>
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
    </div>
  );
}


export default function Music() {
  const [tick, setTick] = useState(0);
  const verify = async () => {
    try {
      const { data } = await api.post("/admin/music/verify");
      toast.success(`${data.checked} verificadas • ${data.missing} indisponíveis`);
      setTick((t) => t + 1);
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <div className="space-y-6">
      <PageHeader title="Biblioteca musical" subtitle="Importação, metadados, duplicidades e verificação de arquivos.">
        <Button data-testid="music-verify-btn" variant="secondary" onClick={verify}><RefreshCw className="w-4 h-4 mr-1" />Verificar arquivos</Button>
      </PageHeader>
      <Importer onDone={() => setTick((t) => t + 1)} />
      <Tabs defaultValue="tracks">
        <TabsList className="mb-4"><TabsTrigger value="tracks" data-testid="tab-tracks">Músicas</TabsTrigger><TabsTrigger value="packages" data-testid="tab-packages">Pacotes e duplicadas</TabsTrigger><TabsTrigger value="background" data-testid="tab-background-music">Fundos dos anúncios</TabsTrigger><TabsTrigger value="jingles" data-testid="tab-radio-jingles">Vinhetas</TabsTrigger></TabsList>
        <TabsContent value="tracks"><Tracks tick={tick} /></TabsContent>
        <TabsContent value="packages"><Packages tick={tick} /></TabsContent><TabsContent value="background"><BackgroundMusicLibrary /></TabsContent><TabsContent value="jingles"><JingleLibrary /></TabsContent>
      </Tabs>
    </div>
  );
}
