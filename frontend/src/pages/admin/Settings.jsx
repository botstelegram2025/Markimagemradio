import { useEffect, useState, useCallback } from "react";
import { toast } from "sonner";
import { Plus, Trash2, Download, PlayCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { PageHeader, Panel, Loading, Field, NativeSelect } from "@/components/common";
import { api, errMsg, downloadFile } from "@/lib/api";
import { today } from "@/lib/today";

function Categories() {
  const [rows, setRows] = useState([]);
  const [name, setName] = useState("");
  const load = useCallback(() => api.get("/categories").then((r) => setRows(r.data)), []);
  useEffect(() => {
    load();
  }, [load]);
  const run = async (fn, msg) => {
    try {
      await fn();
      if (msg) toast.success(msg);
      load();
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  return (
    <Panel title="Categorias de anúncios">
      <div className="flex gap-2 mb-4"><Input data-testid="category-name-input" placeholder="Nova categoria" value={name} onChange={(e) => setName(e.target.value)} />
        <Button data-testid="category-add-btn" disabled={name.length < 2} onClick={() => run(() => api.post("/admin/categories", { name, active: true }), "Categoria criada").then(() => setName(""))}><Plus className="w-4 h-4" /></Button></div>
      <ul className="divide-y divide-border max-h-96 overflow-y-auto" data-testid="categories-list">
        {rows.map((c) => (
          <li key={c.id} className="flex items-center gap-3 py-2">
            <Input defaultValue={c.name} className="h-8" onBlur={(e) => e.target.value !== c.name && run(() => api.patch(`/admin/categories/${c.id}`, { name: e.target.value, active: c.active }), "Renomeada")} />
            <Switch data-testid={`category-active-${c.id}`} checked={c.active} onCheckedChange={(v) => run(() => api.patch(`/admin/categories/${c.id}`, { name: c.name, active: v }))} />
            <Button size="icon" variant="ghost" data-testid={`category-delete-${c.id}`} onClick={() => run(() => api.delete(`/admin/categories/${c.id}`), "Excluída")}><Trash2 className="w-4 h-4" /></Button>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

function RadioClockSettings() {
  const [businesses, setBusinesses] = useState([]);
  const [businessId, setBusinessId] = useState("");
  const [config, setConfig] = useState(null);
  const [voices, setVoices] = useState([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const defaultTemplate = "Atenção! Você está ouvindo a rádio de {nome_estabelecimento}. Agora são {hora}. Acompanhe nossa programação e fique ligado nas novidades!";
  useEffect(() => {
    api.get("/admin/clients").then((r) => {
      const rows = Array.isArray(r.data) ? r.data : (r.data?.clients || r.data?.businesses || []);
      setBusinesses(rows);
      if (rows.length) setBusinessId(rows[0].id);
    }).catch((e) => toast.error(errMsg(e)));
    api.get("/admin/tts/voices").then((r) => {
      setVoices((r.data.voices || []).filter((v) => v.provider === "elevenlabs" && v.ready));
    }).catch(() => setVoices([]));
  }, []);
  const loadConfig = useCallback(async () => {
    if (!businessId) { setConfig(null); return; }
    setLoading(true);
    try {
      const { data } = await api.get("/admin/radio-clock/settings", { params: { business_id: businessId } });
      setConfig({ ...data, interval_songs: data.interval_songs || 3, announcement_template: data.announcement_template || defaultTemplate });
    } catch (e) {
      toast.error(errMsg(e));
      setConfig(null);
    } finally { setLoading(false); }
  }, [businessId]);
  useEffect(() => { loadConfig(); }, [loadConfig]);
  const set = (key) => (e) => setConfig((current) => ({ ...current, [key]: e?.target ? e.target.value : e }));
  const save = async () => {
    setSaving(true);
    try {
      const body = { ...config, volume: Number(config.volume ?? 25) };
      const { data } = await api.put("/admin/radio-clock/settings", body, { params: { business_id: businessId } });
      setConfig(data);
      toast.success("Relógio falado salvo para este estabelecimento.");
    } catch (e) { toast.error(errMsg(e)); }
    finally { setSaving(false); }
  };
  const test = async () => {
    let objectUrl = null;
    try {
      const { data } = await api.post("/admin/radio-clock/test", {}, { params: { business_id: businessId }, responseType: "blob" });
      objectUrl = URL.createObjectURL(data);
      const player = new Audio(objectUrl);
      player.onended = () => URL.revokeObjectURL(objectUrl);
      await player.play();
    } catch (e) {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      toast.error(errMsg(e, "Não foi possível reproduzir o teste do relógio."));
    }
  };
  return (
    <Panel title="Relógio Falado — configuração por rádio" testid="settings-radio-clock">
      <div className="space-y-4">
        <p className="text-sm text-slate-500">Configuração independente por estabelecimento. A hora entra no final de uma música, imediatamente antes do início do bloco de anúncios, conforme a quantidade de músicas escolhida. O horário falado é atualizado no instante da locução (Brasília).</p>
        <Field label="Estabelecimento">
          <NativeSelect testid="radio-clock-business" value={businessId} onChange={setBusinessId}>
            <option value="">Selecione um estabelecimento</option>
            {businesses.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </NativeSelect>
        </Field>
        {!businessId ? <p className="text-sm text-slate-500">Nenhum estabelecimento disponível.</p> : loading || !config ? <Loading /> : <>
          <label className="flex items-center gap-3 text-sm">
            <Switch data-testid="settings-radio-clock-enabled" checked={!!config.enabled} onCheckedChange={set("enabled")} />
            Ativar anúncio automático da hora certa nesta rádio
          </label>
          <Field label="Anunciar a hora após quantas músicas?" hint="A contagem considera somente músicas concluídas. A locução aguarda o próximo bloco comercial e nunca corta música, anúncio ou vinheta.">
            <Input data-testid="settings-radio-clock-interval" type="number" min="1" max="50" step="1" value={config.interval_songs ?? 3} onChange={set("interval_songs")} />
          </Field>
          <Field label="Voz clonada da locução">
            <NativeSelect testid="settings-radio-clock-voice" value={config.voice || ""} onChange={set("voice")}>
              <option value="">Selecione uma voz clonada</option>
              {voices.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Efeito sonoro antes da locução">
            <NativeSelect testid="settings-radio-clock-sound" value={config.sound || "classic"} onChange={set("sound")}>
              <option value="classic">Relógio clássico — tic-tac tradicional</option>
              <option value="none">Sem efeito sonoro</option>
            </NativeSelect>
          </Field>
          <Field label="Volume do tic-tac (0 a 100)">
            <Input data-testid="settings-radio-clock-volume" type="number" min="0" max="100" value={config.volume ?? 25} onChange={set("volume")} />
          </Field>
          <Field label="Texto personalizado da locução" hint="Use {nome_estabelecimento} para inserir o nome da rádio e {hora} para inserir o horário por extenso. O marcador {hora} é obrigatório.">
            <textarea data-testid="settings-radio-clock-template" className="w-full min-h-28 rounded-md border border-input bg-background px-3 py-2 text-sm" maxLength={1000} value={config.announcement_template || defaultTemplate} onChange={set("announcement_template")} />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button data-testid="settings-radio-clock-save" disabled={saving || !config.voice} onClick={save}>{saving ? "Salvando..." : "Salvar configuração desta rádio"}</Button>
            <Button variant="secondary" data-testid="settings-radio-clock-test" disabled={!config.voice || !voices.length} onClick={test}>Testar locução</Button>
          </div>
          <p className="text-xs text-slate-500">Salve as alterações antes de testar. A locução será reproduzida entre o fim da música e o início do bloco comercial; se não houver bloco naquele momento, aguardará a próxima oportunidade.</p>
        </>}
      </div>
    </Panel>
  );
}

export default function SettingsPage() {
  const [s, setS] = useState(null);
  const [driveServiceAccount, setDriveServiceAccount] = useState(null);
  const [driveServiceAccountJson, setDriveServiceAccountJson] = useState("");
  const [driveServiceAccountBusy, setDriveServiceAccountBusy] = useState(false);
  const load = useCallback(() => api.get("/admin/settings").then((r) => setS(r.data)), []);
  useEffect(() => {
    load();
    api.get("/admin/music/drive/service-account/status").then((r) => setDriveServiceAccount(r.data)).catch(() => setDriveServiceAccount(null));
  }, [load]);
  if (!s) return <Loading />;
  const set = (k) => (e) => setS({ ...s, [k]: e?.target ? e.target.value : e });
  const save = async () => {
    try {
      const body = { ...s, grace_days: Number(s.grace_days), expiry_alert_days: Number(s.expiry_alert_days), tts_monthly_char_limit_per_client: Number(s.tts_monthly_char_limit_per_client), playlist_max_hours: Number(s.playlist_max_hours), radio_clock_volume: Number(s.radio_clock_volume ?? 25) };
      delete body.webhook_url;
      const { data } = await api.put("/admin/settings", body);
      setS({ ...data, webhook_url: s.webhook_url });
      toast.success("Configurações salvas com segurança no servidor");
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const saveDriveServiceAccount = async () => {
    setDriveServiceAccountBusy(true);
    try {
      await api.put("/admin/music/drive/service-account/config", { service_account_json: driveServiceAccountJson });
      setDriveServiceAccountJson("");
      const { data } = await api.get("/admin/music/drive/service-account/status");
      setDriveServiceAccount(data);
      toast.success(data.configured ? "Conta de serviço Google salva com criptografia." : "Conta de serviço removida.");
    } catch (e) { toast.error(errMsg(e)); }
    finally { setDriveServiceAccountBusy(false); }
  };
  const testRadioClock = async () => {
    let objectUrl = null;
    try {
      const { data } = await api.post("/admin/radio-clock/test", {}, { responseType: "blob" });
      objectUrl = URL.createObjectURL(data);
      const player = new Audio(objectUrl);
      player.onended = () => URL.revokeObjectURL(objectUrl);
      await player.play();
    } catch (e) {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      toast.error(errMsg(e, "Não foi possível reproduzir o teste do relógio."));
    }
  };
  const testMp = async () => {
    try {
      const { data } = await api.post("/admin/settings/test-mp");
      toast.success(`Conectado ao Mercado Pago: ${data.account} (${data.site})`);
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const maintenance = async () => {
    try {
      const { data } = await api.post("/admin/maintenance/run");
      toast.success(`Expirados: ${data.ads.expired} • Iniciados: ${data.ads.started} • Alertas: ${data.ads.alerts} • Inadimplentes: ${data.subscriptions.overdue}`);
    } catch (e) {
      toast.error(errMsg(e));
    }
  };
  const secret = (k, label, testid) => <Field label={label} hint={s[k] ? `Configurado (${s[k]}). Digite para substituir.` : "Não configurado"}><Input data-testid={testid} type="password" autoComplete="off" placeholder={s[k] || ""} onChange={(e) => setS({ ...s, [k]: e.target.value })} /></Field>;
  return (
    <div className="space-y-6">
      <PageHeader title="Configurações" subtitle="Credenciais ficam criptografadas no backend e nunca são enviadas ao navegador.">
        <Button data-testid="settings-save-btn" className="rounded-full" onClick={save}>Salvar configurações</Button>
      </PageHeader>
      <div className="grid lg:grid-cols-2 gap-6">
        <Panel title="Mercado Pago" testid="settings-mercadopago">
          <div className="space-y-4">
            <Field label="Ambiente"><NativeSelect testid="settings-mp-mode" value={s.mp_mode} onChange={set("mp_mode")}><option value="teste">Teste (credenciais de teste)</option><option value="producao">Produção</option></NativeSelect></Field>
            {secret("mp_access_token", "Access Token", "settings-mp-access-token")}
            <Field label="Public Key"><Input data-testid="settings-mp-public-key" value={s.mp_public_key} onChange={set("mp_public_key")} /></Field>
            {secret("mp_webhook_secret", "Assinatura secreta do Webhook", "settings-mp-webhook-secret")}
            <Field label="URL do Webhook (cadastre no painel Mercado Pago: Suas integrações > Webhooks)" hint="Eventos: Planos e assinaturas (subscription_preapproval, subscription_authorized_payment) e Pagamentos."><Input readOnly value={s.webhook_url} data-testid="settings-webhook-url" onFocus={(e) => e.target.select()} /></Field>
            <Button variant="secondary" onClick={testMp} data-testid="settings-test-mp-btn">Testar conexão</Button>
          </div>
        </Panel>
        <Panel title="Google Drive — biblioteca musical central" testid="settings-google-drive">
          <div className="space-y-4">
            <p className="text-sm text-slate-500">Conecte uma única vez o seu próprio Drive usando uma conta de serviço. Os clientes não precisam autorizar nem conectar contas Google.</p>
            <div className="rounded-lg border border-border p-3 text-sm">
              <div className="font-medium">{driveServiceAccount?.configured ? "Conta de serviço configurada" : "Conta de serviço não configurada"}</div>
              {driveServiceAccount?.service_account_email && <div className="mt-1 text-slate-500 break-all">Compartilhe sua pasta musical com: {driveServiceAccount.service_account_email}</div>}
            </div>
            <Field label="Chave JSON da conta de serviço" hint="Cole o conteúdo completo do arquivo JSON baixado ao criar a conta de serviço. O segredo será criptografado e não será exibido novamente.">
              <textarea data-testid="settings-google-service-account-json" className="w-full min-h-36 rounded-md border border-input bg-background px-3 py-2 text-sm font-mono" value={driveServiceAccountJson} onChange={(e) => setDriveServiceAccountJson(e.target.value)} placeholder={driveServiceAccount?.configured ? "Chave já cadastrada. Cole outra apenas para substituir." : "{ ... }"} />
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" disabled={driveServiceAccountBusy || !driveServiceAccountJson.trim()} onClick={saveDriveServiceAccount} data-testid="settings-google-service-account-save">Salvar chave da conta de serviço</Button>
              {driveServiceAccount?.configured && <Button variant="outline" disabled={driveServiceAccountBusy} onClick={() => { setDriveServiceAccountJson(""); api.put("/admin/music/drive/service-account/config", { service_account_json: "" }).then(() => api.get("/admin/music/drive/service-account/status")).then((r) => { setDriveServiceAccount(r.data); toast.success("Conta de serviço removida."); }).catch((e) => toast.error(errMsg(e))); }} data-testid="settings-google-service-account-remove">Remover conexão</Button>}
            </div>
            <p className="text-xs text-slate-500">Depois de salvar, compartilhe a pasta principal do seu Google Drive com o e-mail da conta de serviço acima, com permissão de leitor. Não é necessário cadastrar URL de retorno OAuth.</p>
          </div>
        </Panel>
        <Panel title="Voz e geração de áudio">
          <div className="space-y-4">
            {secret("elevenlabs_api_key", "Chave ElevenLabs (clonagem da voz oficial)", "settings-elevenlabs-key")}
            {secret("openai_api_key", "Chave da OpenAI (geração de anúncios e voz provisória)", "settings-openai-key")}
            <Field label="Modelo de voz provisória (OpenAI)"><NativeSelect value={s.openai_tts_model} onChange={set("openai_tts_model")}><option value="tts-1">tts-1 (mais barato)</option><option value="tts-1-hd">tts-1-hd (melhor qualidade)</option></NativeSelect></Field>
            <Field label="Voz padrão"><Input value={s.default_voice} onChange={set("default_voice")} data-testid="settings-default-voice" /></Field>
            <Field label="Limite mensal de caracteres por cliente (controle de custo)"><Input type="number" value={s.tts_monthly_char_limit_per_client} onChange={set("tts_monthly_char_limit_per_client")} /></Field>
          </div>
        </Panel>
        <RadioClockSettings />
        <Panel title="Inadimplência e validade">
          <div className="space-y-4">
            <Field label="Período de tolerância (dias)"><Input data-testid="settings-grace-days" type="number" value={s.grace_days} onChange={set("grace_days")} /></Field>
            <label className="flex items-center gap-3 text-sm"><Switch data-testid="settings-suspend-switch" checked={!!s.suspend_radio_when_overdue} onCheckedChange={set("suspend_radio_when_overdue")} />Suspender a rádio após a tolerância (os dados nunca são excluídos)</label>
            <Field label="Avisar vencimento de anúncios com antecedência (dias)"><Input type="number" value={s.expiry_alert_days} onChange={set("expiry_alert_days")} /></Field>
            <Field label="Duração máxima da playlist (horas)" hint="Limite máximo do sistema: 48 horas. Após salvar, reconstrua a playlist."><Input data-testid="settings-playlist-max-hours" type="number" min={1} max={48} step={1} value={s.playlist_max_hours} onChange={set("playlist_max_hours")} /></Field>
          </div>
        </Panel>
        <Panel title="Geral">
          <div className="space-y-4">
            <Field label="E-mail de suporte"><Input value={s.support_email} onChange={set("support_email")} /></Field>
            <Field label="Telefone de suporte"><Input value={s.support_phone} onChange={set("support_phone")} /></Field>
            <p className="text-xs text-slate-500">E-mail automático: não configurado — notificações apenas internas.</p>
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" data-testid="settings-backup-btn" onClick={() => downloadFile("/admin/backup", `backup-markimagem-${today()}.json`)}><Download className="w-4 h-4 mr-1" />Baixar backup</Button>
              <Button variant="secondary" data-testid="settings-maintenance-btn" onClick={maintenance}><PlayCircle className="w-4 h-4 mr-1" />Executar rotina de validade agora</Button>
            </div>
          </div>
        </Panel>
        <Categories />
      </div>
    </div>
  );
}
