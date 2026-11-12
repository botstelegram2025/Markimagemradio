import { useEffect, useState, useCallback } from "react";
import { toast } from "sonner";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { PageHeader, Panel, Table, Td, Loading, Empty, NativeSelect, StatCard } from "@/components/common";
import { RadioProvider } from "@/context/RadioContext";
import RadioPlayer from "@/components/RadioPlayer";
import { api, errMsg } from "@/lib/api";
import { fmtDateTime, fmtDur } from "@/lib/format";

export default function Programming() {
  const [d, setD] = useState(null);
  const [versions, setVersions] = useState([]);
  const [clients, setClients] = useState([]);
  const [biz, setBiz] = useState("");
  const [hist, setHist] = useState([]);
  const [role, setRole] = useState("");
  const [musicPerInterval, setMusicPerInterval] = useState(1);
  const [adsPerInterval, setAdsPerInterval] = useState(1);
  const [savingInterval, setSavingInterval] = useState(false);
  const load = useCallback(async () => {
    const [a, v] = await Promise.all([api.get("/admin/playlists/active"), api.get("/admin/playlists")]);
    setD(a.data);
    setVersions(v.data);
  }, []);
  useEffect(() => {
    load();
    api.get("/admin/clients").then((r) => setClients(r.data));
    api.get("/auth/me").then((r) => setRole(r.data?.role || "")).catch(() => setRole(""));
  }, [load]);
  useEffect(() => {
    api.get("/admin/playback", { params: { business_id: biz } }).then((r) => setHist(r.data));
    if (biz) {
      api.get("/admin/programming/rules", { params: { business_id: biz } }).then((r) => {
        setMusicPerInterval(Number(r.data?.music_per_interval || 1));
        setAdsPerInterval(Number(r.data?.ads_per_interval || 1));
      });
    }
  }, [biz]);
  const saveInterval = async () => {
    if (!biz) return;
    setSavingInterval(true);
    try {
      const music = Math.max(1, Math.min(50, Number(musicPerInterval) || 1));
      const ads = Math.max(1, Math.min(50, Number(adsPerInterval) || 1));
      await api.put("/admin/programming/rules", { enabled: true, music_per_interval: music, ads_per_interval: ads }, { params: { business_id: biz } });
      setMusicPerInterval(music);
      setAdsPerInterval(ads);
      toast.success("Intervalo de programação salvo para esta rádio.");
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setSavingInterval(false);
    }
  };
  const rebuild = async () => {
    try {
      const { data } = await api.post("/admin/playlists/build");
      toast.success(`Playlist v${data.version} gerada (${fmtDur(data.total_duration)})`);
      load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  if (!d) return <Loading />;
  return (
    <div className="space-y-6">
      <PageHeader title="Programação da rádio" subtitle="Playlist ativa de até 48 horas: pacote mais recente primeiro, completada com pacotes anteriores sem duplicar faixas.">
        <Button data-testid="playlist-rebuild-btn" variant="secondary" onClick={rebuild}><RefreshCw className="w-4 h-4 mr-1" />Reconstruir playlist</Button>
      </PageHeader>
      <div className="grid sm:grid-cols-3 gap-4">
        <StatCard testid="playlist-version" label="Versão ativa" value={d.playlist ? `v${d.playlist.version}` : "—"} hint={d.playlist?.reason} />
        <StatCard testid="playlist-duration" label="Duração total" value={d.playlist ? fmtDur(d.playlist.total_duration) : "—"} hint="Limite máximo: 48h" />
        <StatCard testid="playlist-tracks" label="Faixas" value={d.items.length} />
      </div>
      <Panel title="Ouvir a rádio de um estabelecimento (monitoramento)">
        <div className="max-w-sm mb-4"><NativeSelect testid="programming-business-select" value={biz} onChange={setBiz}><option value="">Selecione o cliente…</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</NativeSelect></div>
        {biz && <RadioProvider key={biz} businessId={biz}><RadioPlayer stationName={`Monitorando: ${clients.find((c) => c.id === biz)?.name}`} /></RadioProvider>}
      </Panel>
      {role === "superadmin" && biz && (
        <Panel title="Intervalo de músicas e anúncios (Administrador Master)">
          <p className="text-sm text-slate-400 mb-4">Configuração exclusiva desta rádio. O administrador do estabelecimento não pode alterar estes valores.</p>
          <div className="grid sm:grid-cols-2 gap-4 max-w-xl">
            <label className="text-sm text-slate-300">Quantidade de músicas por intervalo
              <input aria-label="Quantidade de músicas por intervalo" type="number" min="1" max="50" value={musicPerInterval} onChange={(e) => setMusicPerInterval(e.target.value)} className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white" />
            </label>
            <label className="text-sm text-slate-300">Quantidade de anúncios por intervalo
              <input aria-label="Quantidade de anúncios por intervalo" type="number" min="1" max="50" value={adsPerInterval} onChange={(e) => setAdsPerInterval(e.target.value)} className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white" />
            </label>
          </div>
          <div className="mt-4"><Button onClick={saveInterval} disabled={savingInterval}>{savingInterval ? "Salvando..." : "Salvar configuração desta rádio"}</Button></div>
        </Panel>
      )}
      <div className="grid lg:grid-cols-2 gap-6">
        <Panel title="Músicas disponíveis para reprodução aleatória">
          <p className="text-xs text-slate-400 mb-3">Esta tabela mostra as faixas disponíveis, não a ordem de execução. Cada estabelecimento tem sua própria sequência aleatória; as faixas só voltam ao próximo ciclo e continuam respeitando a proteção das últimas três horas.</p>
          {d.items.length === 0 ? <Empty>Playlist vazia. Importe músicas na Biblioteca.</Empty> : (
            <div className="max-h-[480px] overflow-y-auto"><Table cols={["#", "Título", "Artista", "Duração"]} testid="playlist-items-table">
              {d.items.map((t, i) => <tr key={t.id}><Td className="text-slate-500 font-mono text-xs">{i + 1}</Td><Td className="font-medium">{t.title}</Td><Td className="text-slate-400">{t.artist}</Td><Td className="font-mono text-xs">{fmtDur(t.duration)}</Td></tr>)}
            </Table></div>
          )}
        </Panel>
        <Panel title="Histórico de reprodução">
          {hist.length === 0 ? <Empty>Sem reproduções.</Empty> : (
            <div className="max-h-[480px] overflow-y-auto"><Table cols={["Horário", "Tipo", "Título"]} testid="playback-history-table">
              {hist.map((h) => <tr key={h.id}><Td className="text-xs whitespace-nowrap">{fmtDateTime(h.started_at)}</Td><Td>{h.type === "ad" ? <span className="text-accent">Anúncio</span> : "Música"}</Td><Td>{h.title}</Td></tr>)}
            </Table></div>
          )}
        </Panel>
      </div>
      <Panel title="Versões da programação">
        <Table cols={["Versão", "Criada em", "Faixas / duração", "Motivo", "Ativa"]} testid="playlist-versions-table">
          {versions.map((v) => <tr key={v.id}><Td>v{v.version}</Td><Td>{fmtDateTime(v.created_at)}</Td><Td>{fmtDur(v.total_duration)}</Td><Td className="text-slate-400">{v.reason}</Td><Td>{v.active ? "Sim" : ""}</Td></tr>)}
        </Table>
      </Panel>
    </div>
  );
}
