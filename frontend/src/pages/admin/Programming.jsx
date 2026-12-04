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
  const [musicSource, setMusicSource] = useState("vps");
  const [driveUrl, setDriveUrl] = useState("");
  const [driveTree, setDriveTree] = useState([]);
  const [selectedFolders, setSelectedFolders] = useState([]);
  const [driveBusy, setDriveBusy] = useState(false);
  const [driveCount, setDriveCount] = useState(0);
  const [driveLastSync, setDriveLastSync] = useState(null);
  const [backgroundMix, setBackgroundMix] = useState({
    pre_roll_seconds: 3,
    volume_percent: 6,
    fade_out_seconds: 3,
  });
  const [savingBackgroundMix, setSavingBackgroundMix] = useState(false);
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
      api.get("/admin/radio/background-mix-settings", { params: { business_id: biz } }).then(({ data }) => {
        setBackgroundMix({
          pre_roll_seconds: Number(data?.pre_roll_seconds ?? 3),
          volume_percent: Number(data?.volume_percent ?? 6),
          fade_out_seconds: Number(data?.fade_out_seconds ?? 3),
        });
      }).catch((e) => toast.error(errMsg(e)));
      api.get("/admin/music/drive/config", { params: { business_id: biz } }).then(async ({ data }) => {
        setMusicSource(data.source || "vps");
        setDriveUrl(data.folder_url || "");
        setSelectedFolders(data.selected_folder_ids || []);
        setDriveCount(data.track_count || 0);
        setDriveLastSync(data.last_sync_at || null);
        if (data.folder_url) {
          try {
            const tree = await api.get("/admin/music/drive/tree", { params: { business_id: biz } });
            setDriveTree(tree.data.items || []);
          } catch (_) { setDriveTree([]); }
        } else setDriveTree([]);
      }).catch(() => {});
    } else {
      setDriveTree([]);
      setSelectedFolders([]);
      setBackgroundMix({
        pre_roll_seconds: 3,
        volume_percent: 6,
        fade_out_seconds: 3,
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
  const saveBackgroundMix = async () => {
    if (!biz) return;
    setSavingBackgroundMix(true);
    try {
      const payload = {
        pre_roll_seconds: Math.max(0, Math.min(15, Number(backgroundMix.pre_roll_seconds) || 0)),
        volume_percent: Math.max(0, Math.min(100, Number(backgroundMix.volume_percent) || 0)),
        fade_out_seconds: Math.max(0, Math.min(15, Number(backgroundMix.fade_out_seconds) || 0)),
      };
      const { data } = await api.put(
        "/admin/radio/background-mix-settings",
        payload,
        { params: { business_id: biz } },
      );
      setBackgroundMix(payload);
      toast.success("Fundo musical sincronizado salvo para esta rádio.");
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setSavingBackgroundMix(false);
    }
  };
  const saveDriveSettings = async () => {
    if (!biz) return;
    setDriveBusy(true);
    try {
      await api.put("/admin/music/drive/config", {
        source: musicSource,
        folder_url: driveUrl,
        selected_folder_ids: selectedFolders,
      }, { params: { business_id: biz } });
      toast.success("Origem musical salva para este cliente.");
      if (driveUrl.trim()) {
        const tree = await api.get("/admin/music/drive/tree", { params: { business_id: biz } });
        setDriveTree(tree.data.items || []);
      }
    } catch (e) { toast.error(errMsg(e)); }
    finally { setDriveBusy(false); }
  };
  const loadDriveTree = async () => {
    if (!biz) return;
    setDriveBusy(true);
    try {
      const tree = await api.get("/admin/music/drive/tree", { params: { business_id: biz } });
      setDriveTree(tree.data.items || []);
      toast.success("Pastas do Google Drive carregadas.");
    } catch (e) { toast.error(errMsg(e)); }
    finally { setDriveBusy(false); }
  };
  const syncDrive = async () => {
    if (!biz) return;
    setDriveBusy(true);
    try {
      const { data } = await api.post("/admin/music/drive/sync", null, { params: { business_id: biz } });
      setDriveCount(data.available_tracks || 0);
      setDriveLastSync(data.last_sync_at || null);
      toast.success(`Sincronização concluída: ${data.available_tracks || 0} músicas disponíveis.`);
    } catch (e) { toast.error(errMsg(e)); }
    finally { setDriveBusy(false); }
  };
  const toggleFolder = (id, checked) => setSelectedFolders((old) =>
    checked ? [...new Set([...old, id])] : old.filter((x) => x !== id)
  );
  const renderDriveNodes = (nodes, depth = 0) => nodes.map((node) => node.type === "folder" ? (
    <div key={node.id} className="py-1" style={{ paddingLeft: depth * 18 }}>
      <label className="flex items-center gap-2 text-sm text-slate-200">
        <input type="checkbox" checked={selectedFolders.includes(node.id)} onChange={(e) => toggleFolder(node.id, e.target.checked)} />
        <span>📁 {node.name}</span>
      </label>
      {renderDriveNodes(node.children || [], depth + 1)}
    </div>
  ) : null);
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
      {role === "superadmin" && biz && (
        <Panel title="Fundo musical sincronizado nos anúncios (Administrador Master)">
          <p className="text-sm text-slate-400 mb-4">
            Estas opções valem para esta rádio. O servidor prepara uma única transmissão com o pré-roll,
            a locução e os fades; ouvintes públicos e privados recebem exatamente a mesma sequência.
            O fundo continua respeitando a opção individual de cada anúncio.
          </p>
          <div className="grid sm:grid-cols-3 gap-4 max-w-3xl">
            <label className="text-sm text-slate-300">
              Entrada antecipada (segundos)
              <input
                aria-label="Entrada antecipada do fundo musical"
                type="number" min="0" max="15"
                value={backgroundMix.pre_roll_seconds}
                onChange={(e) => setBackgroundMix((old) => ({ ...old, pre_roll_seconds: e.target.value }))}
                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white"
              />
            </label>
            <label className="text-sm text-slate-300">
              Volume durante a locução (%)
              <input
                aria-label="Volume do fundo durante a locução"
                type="number" min="0" max="100"
                value={backgroundMix.volume_percent}
                onChange={(e) => setBackgroundMix((old) => ({ ...old, volume_percent: e.target.value }))}
                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white"
              />
            </label>
            <label className="text-sm text-slate-300">
              Saída antecipada (segundos)
              <input
                aria-label="Saída antecipada do fundo musical"
                type="number" min="0" max="15"
                value={backgroundMix.fade_out_seconds}
                onChange={(e) => setBackgroundMix((old) => ({ ...old, fade_out_seconds: e.target.value }))}
                className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white"
              />
            </label>
          </div>
          <div className="mt-4">
            <Button onClick={saveBackgroundMix} disabled={savingBackgroundMix}>
              {savingBackgroundMix ? "Salvando..." : "Salvar fundo musical desta rádio"}
            </Button>
          </div>
        </Panel>
      )}
      {role === "superadmin" && biz && (
        <Panel title="Origem das músicas — Google Drive (Administrador Master)">
          <p className="text-sm text-slate-400 mb-4">Esta configuração vale somente para o cliente selecionado. A opção VPS preserva a programação musical atual. No modo Drive, as faixas são sincronizadas para cache local e continuam usando o reprodutor atual.</p>
          <div className="flex flex-wrap gap-5 mb-4 text-sm">
            <label className="flex items-center gap-2"><input type="radio" name="music-source" checked={musicSource === "vps"} onChange={() => setMusicSource("vps")} /> Músicas salvas na VPS</label>
            <label className="flex items-center gap-2"><input type="radio" name="music-source" checked={musicSource === "drive"} onChange={() => setMusicSource("drive")} /> Google Drive</label>
          </div>
          {musicSource === "drive" && (
            <div className="space-y-4">
              <label className="block text-sm text-slate-300">Link compartilhado da pasta principal
                <input value={driveUrl} onChange={(e) => setDriveUrl(e.target.value)} placeholder="https://drive.google.com/drive/folders/..." className="mt-1 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-2 text-white" />
              </label>
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" onClick={saveDriveSettings} disabled={driveBusy || !driveUrl.trim()}>{driveBusy ? "Salvando..." : "Salvar link e configuração"}</Button>
                <Button variant="secondary" onClick={loadDriveTree} disabled={driveBusy || !driveUrl.trim()}>Carregar pastas</Button>
              </div>
              {driveTree.length > 0 && (
                <div className="rounded-md border border-slate-700 p-3">
                  <p className="text-sm font-medium mb-2">Selecione as pastas e subpastas que entram na programação:</p>
                  <p className="text-xs text-slate-400 mb-3">Marcar uma pasta inclui seus arquivos e subpastas. Você também pode marcar somente uma subpasta.</p>
                  {renderDriveNodes(driveTree)}
                </div>
              )}
              <div className="flex flex-wrap items-center gap-3">
                <Button onClick={saveDriveSettings} disabled={driveBusy || !driveUrl.trim()}>Salvar seleção de pastas</Button>
                <Button variant="secondary" onClick={syncDrive} disabled={driveBusy || selectedFolders.length === 0}>{driveBusy ? "Processando..." : "Sincronizar músicas selecionadas"}</Button>
              </div>
              <p className="text-xs text-slate-400">Músicas em cache: {driveCount} • Verificação automática a cada hora. {driveLastSync ? `• Última sincronização: ${new Date(driveLastSync).toLocaleString("pt-BR")}` : "• Ainda não sincronizado"}</p>
            </div>
          )}
          {musicSource === "vps" && <p className="text-xs text-slate-400">A rádio continuará utilizando a playlist e os arquivos já armazenados na VPS.</p>}
          <div className="mt-4"><Button onClick={saveDriveSettings} disabled={driveBusy}>{driveBusy ? "Salvando..." : "Salvar origem musical deste cliente"}</Button></div>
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
