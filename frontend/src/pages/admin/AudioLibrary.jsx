import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { AudioLines, Check, X, RefreshCw } from "lucide-react";
import { api, errMsg, fileUrl } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { PageHeader, Panel, Table, Td, Loading, Empty, NativeSelect } from "@/components/common";

const CATEGORIES = [
  ["produto", "Produto"], ["preco", "Preço"], ["introducao", "Introdução"],
  ["aviso", "Aviso"], ["encerramento", "Encerramento"], ["outro", "Outro"],
];

export default function AudioLibrary() {
  const [items, setItems] = useState([]);
  const [clients, setClients] = useState([]);
  const [businessId, setBusinessId] = useState("");
  const [provider, setProvider] = useState("local");
  const [progress, setProgress] = useState({ completed: 0, failed: 0, processing: 0 });
  const [status, setStatus] = useState("pendente");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get("/admin/audio-library", { params: { business_id: businessId, status } });
      setItems(data.items || []);
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setLoading(false);
    }
  }, [businessId, status]);

  const loadProgress = useCallback(async () => {
    try {
      const { data } = await api.get("/admin/audio-library/progress", { params: { business_id: businessId } });
      setProgress(data);
    } catch (e) {
      toast.error(errMsg(e));
    }
  }, [businessId]);

  useEffect(() => {
    api.get("/admin/audio-library/clients").then((r) => setClients(r.data || []))
      .catch((e) => toast.error(errMsg(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { loadProgress(); }, [loadProgress]);

  const importAds = async () => {
    setBusy(true);
    let checked = 0, created = 0, duplicates = 0, failures = [];
    try {
      // Each request processes exactly one MP3; the next begins only after it finishes.
      for (let i = 0; i < 30; i += 1) {
        const { data } = await api.post("/admin/audio-library/import-existing-ads", null, {
          params: { business_id: businessId, limit: 1, provider },
        });
        checked += data.ads_checked || 0;
        created += data.segments_created || 0;
        duplicates += data.duplicates_skipped || 0;
        if (data.failed?.length) {
          failures = data.failed;
          break;
        }
        if (!data.ads_checked || data.remaining === 0) break;
      }
      if (failures.length) {
        toast.error(failures[0].reason || "Falha ao processar o anúncio. O progresso anterior foi preservado.");
      } else {
        toast.success(`Anúncios processados: ${checked}. Trechos novos: ${created}. Duplicados ignorados: ${duplicates}.`);
      }
      await Promise.all([load(), loadProgress()]);
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const rebuildClips = async () => {\n    setBusy(true);\n    try {\n      const response = await api.post("/admin/audio-library/rebuild-clips", null, { params: { business_id: businessId, status, limit: 20 } });\n      const data = response.data;\n      if (data.failed?.length) toast.error("Recriados: " + data.rebuilt + ". Falhas: " + data.failed.length + ". " + data.failed[0].reason);\n      else toast.success("Cortes recriados: " + data.rebuilt + ". Originais e cortes anteriores preservados.");\n      await load();\n    } catch (e) { toast.error(errMsg(e)); } finally { setBusy(false); }\n  };\n\n  const review = async (item, nextStatus, category = item.category) => {
    try {
      await api.patch(`/admin/audio-library/${item.id}`, { status: nextStatus, category });
      toast.success(nextStatus === "aprovado" ? "Gravação aprovada." : nextStatus === "descartado" ? "Gravação descartada." : "Categoria atualizada.");
      await load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };

  return (
    <div className="space-y-6" data-testid="audio-library-page">
      <PageHeader title="Banco de gravações" subtitle="Extraia e organize trechos dos anúncios MP3 já cadastrados, sem alterar os anúncios originais." />
      <Panel title="Importar anúncios existentes">
        <div className="grid gap-3 md:grid-cols-3">
          <div>
            <label className="text-sm text-slate-400 block mb-1">Cliente</label>
            <NativeSelect value={businessId} onChange={setBusinessId}>
              <option value="">Todos os clientes</option>
              {clients.map((client) => <option key={client.id} value={client.id}>{client.name}</option>)}
            </NativeSelect>
          </div>
          <div>
            <label className="text-sm text-slate-400 block mb-1">Inteligência de transcrição</label>
            <NativeSelect value={provider} onChange={setProvider}>
              <option value="local">Gratuita no servidor (Whisper local)</option>
              <option value="openai">OpenAI API (consome créditos)</option>
            </NativeSelect>
          </div>
          <div className="flex items-end">
            <Button className="w-full" onClick={importAds} disabled={busy}>
              {busy ? <RefreshCw className="w-4 h-4 mr-2 animate-spin" /> : <AudioLines className="w-4 h-4 mr-2" />}
              {busy ? "Processando um anúncio por vez..." : "Continuar análise"}
            </Button>
          </div>
        </div>
        <div className="rounded-lg bg-secondary/50 p-3 mt-4 text-sm text-slate-400">
          <p>O sistema processa um MP3 por vez e salva cada anúncio concluído. Se parar ou ocorrer uma falha, clique em “Continuar análise” depois: os anúncios concluídos não serão repetidos.</p>
          <p className="mt-2">Progresso: {progress.completed} concluídos • {progress.failed} com erro • {progress.processing} em processamento.</p>
          {provider === "local" && <p className="mt-2">Whisper local é gratuito e não usa créditos da OpenAI. Requer a instalação inicial do pacote faster-whisper e do modelo no servidor.</p>}
        </div>
      </Panel>
      <Panel title="Gravações identificadas">
        <div className="flex flex-wrap gap-3 mb-4">
          <NativeSelect value={status} onChange={setStatus}>
            <option value="pendente">Pendentes de revisão</option>
            <option value="aprovado">Aprovadas</option>
            <option value="descartado">Descartadas</option>
          </NativeSelect>
          <Button variant="secondary" onClick={load} disabled={loading}><RefreshCw className="w-4 h-4 mr-2" />Atualizar</Button>\n          <Button variant="outline" onClick={rebuildClips} disabled={busy}>Recriar cortes com margens (até 20)</Button>
        </div>
        {loading ? <Loading /> : items.length === 0 ? <Empty>Nenhum trecho nesta situação. Execute a análise dos anúncios para começar.</Empty> : (
          <Table cols={["Trecho / transcrição", "Cliente / origem", "Categoria", "Áudio novo / anterior", "Revisão"]}>
            {items.map((item) => (
              <tr key={item.id} data-testid={`audio-library-item-${item.id}`}>
                <Td>
                  <p className="font-medium">{item.title}</p>
                  <p className="text-xs text-slate-500">{item.start_seconds}s – {item.end_seconds}s • {item.duration}s</p>
                </Td>
                <Td><p>{item.business_name}</p><p className="text-xs text-slate-500">{item.source_ad_title}</p></Td>
                <Td>
                  <NativeSelect value={item.category} onChange={(v) => review(item, "pendente", v)}>
                    {CATEGORIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </NativeSelect>
                </Td>
                <Td><div><p className="text-xs">Atual</p><audio controls preload="none" src={fileUrl(item.file_id)} className="w-44 max-w-full" />{item.previous_file_id && <><p className="text-xs mt-2">Anterior</p><audio controls preload="none" src={fileUrl(item.previous_file_id)} className="w-44 max-w-full" /></>}</div></Td>
                <Td>
                  <div className="flex gap-2">
                    <Button size="sm" onClick={() => review(item, "aprovado", item.category)} title="Aprovar"><Check className="w-4 h-4" /></Button>
                    <Button size="sm" variant="destructive" onClick={() => review(item, "descartado", item.category)} title="Descartar"><X className="w-4 h-4" /></Button>
                  </div>
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
    </div>
  );
}
