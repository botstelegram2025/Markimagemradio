import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { AudioLines, Play, Check, X, RefreshCw } from "lucide-react";
import { api, errMsg, fileUrl } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { PageHeader, Panel, Table, Td, Loading, Empty, NativeSelect } from "@/components/common";

const CATEGORIES = [
  ["produto", "Produto"], ["preco", "Preço"], ["introducao", "Introdução"],
  ["aviso", "Aviso"], ["encerramento", "Encerramento"], ["outro", "Outro"],
];

export default function AudioLibrary() {
  const [items, setItems] = useState([]);
  const [businessId, setBusinessId] = useState("");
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

  useEffect(() => { load(); }, [load]);

  const importAds = async () => {
    setBusy(true);
    try {
      const { data } = await api.post("/admin/audio-library/import-existing-ads", null, {
        params: { business_id: businessId, limit: 30 },
      });
      toast.success(`Anúncios analisados: ${data.ads_checked}. Trechos novos: ${data.segments_created}. Duplicados ignorados: ${data.duplicates_skipped}.`);
      if (data.failed?.length) toast.warning(`${data.failed.length} anúncio(s) não puderam ser processados. Consulte os registros e tente novamente.`);
      await load();
    } catch (e) {
      toast.error(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const review = async (item, nextStatus, category = item.category) => {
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
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-64 flex-1">
            <label className="text-sm text-slate-400 block mb-1">ID do cliente (opcional — vazio importa todos)</label>
            <Input value={businessId} onChange={(e) => setBusinessId(e.target.value)} placeholder="ID do cliente" />
          </div>
          <Button onClick={importAds} disabled={busy}>
            {busy ? <RefreshCw className="w-4 h-4 mr-2 animate-spin" /> : <AudioLines className="w-4 h-4 mr-2" />}
            {busy ? "Analisando MP3..." : "Analisar anúncios MP3"}
          </Button>
        </div>
        <p className="text-xs text-slate-500 mt-3">Analisa até 30 anúncios por execução. Usa a chave OpenAI configurada e o FFmpeg instalado no servidor. Os trechos ficam pendentes de revisão; os anúncios originais não são modificados.</p>
      </Panel>
      <Panel title="Gravações identificadas">
        <div className="flex flex-wrap gap-3 mb-4">
          <NativeSelect value={status} onChange={setStatus}>
            <option value="pendente">Pendentes de revisão</option>
            <option value="aprovado">Aprovadas</option>
            <option value="descartado">Descartadas</option>
          </NativeSelect>
          <Button variant="secondary" onClick={load} disabled={loading}><RefreshCw className="w-4 h-4 mr-2" />Atualizar</Button>
        </div>
        {loading ? <Loading /> : items.length === 0 ? <Empty>Nenhum trecho nesta situação. Execute a análise dos anúncios para começar.</Empty> : (
          <Table cols={["Trecho / transcrição", "Cliente / origem", "Categoria", "Áudio", "Revisão"]}>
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
                    {item.category === "produto_revisar" && <option value="produto_revisar">Produto (revisar)</option>}
                  </NativeSelect>
                </Td>
                <Td><audio controls preload="none" src={fileUrl(item.file_id)} className="w-44 max-w-full" /></Td>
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
