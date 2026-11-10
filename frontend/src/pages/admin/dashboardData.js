import { unwrapApiPayload } from "../../lib/apiResponse";

const SUBSCRIPTION_STATUSES = [
  "ativa",
  "teste",
  "pagamento_pendente",
  "inadimplente",
  "cancelada",
  "cancelamento_solicitado",
];
const AD_STATUSES = [
  "em_veiculacao",
  "agendado",
  "aguardando_aprovacao",
  "rascunho",
  "expirado",
  "pausado",
];
const SERVICE_KEYS = [
  "storage",
  "tts_provisional",
  "voice_clone",
  "mercadopago",
  "webhook_secret",
  "email",
];

function asRecord(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

function asCount(value) {
  const count = Number(value);
  return Number.isFinite(count) && count >= 0 ? count : 0;
}

function dashboardSource(payload) {
  const source = asRecord(unwrapApiPayload(payload));
  const nested = asRecord(source.dashboard);
  if (["subscriptions", "ads", "services", "clients_active"].some((field) => field in nested)) {
    return nested;
  }
  return source;
}

export function dashboardPayloadIssues(payload) {
  const source = dashboardSource(payload);
  const issues = [];
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    return ["resposta"];
  }
  for (const key of ["subscriptions", "ads", "services", "expiring_ads", "recent_activity"]) {
    if (!(key in source)) issues.push(key);
  }
  const subscriptions = asRecord(source.subscriptions);
  for (const key of SUBSCRIPTION_STATUSES) {
    if (!(key in subscriptions)) issues.push(`subscriptions.${key}`);
  }
  const ads = asRecord(source.ads);
  for (const key of AD_STATUSES) {
    if (!(key in ads)) issues.push(`ads.${key}`);
  }
  if (!Array.isArray(source.expiring_ads)) issues.push("expiring_ads(lista)");
  if (!Array.isArray(source.recent_activity)) issues.push("recent_activity(lista)");
  const live = asRecord(source.services);
  for (const key of SERVICE_KEYS) {
    if (!(key in live)) issues.push(`services.${key}`);
  }
  return issues;
}

export function normalizeDashboard(payload) {
  const source = dashboardSource(payload);
  const subscriptions = asRecord(source.subscriptions);
  const ads = asRecord(source.ads);
  const services = asRecord(source.services);
  const payments = asRecord(source.payments_month);

  return {
    ...source,
    clients_active: asCount(source.clients_active),
    clients_new_30d: asCount(source.clients_new_30d),
    subscriptions: Object.fromEntries(SUBSCRIPTION_STATUSES.map((key) => [key, asCount(subscriptions[key])])),
    ads: Object.fromEntries(AD_STATUSES.map((key) => [key, asCount(ads[key])])),
    expiring_ads: Array.isArray(source.expiring_ads)
      ? source.expiring_ads.filter((item) => item && typeof item === "object" && !Array.isArray(item))
      : [],
    tracks_total: asCount(source.tracks_total),
    tracks_active: asCount(source.tracks_active),
    requests_pending: asCount(source.requests_pending),
    playlist: source.playlist && typeof source.playlist === "object" && !Array.isArray(source.playlist)
      ? source.playlist
      : null,
    services: Object.fromEntries(SERVICE_KEYS.map((key) => [key, services[key] === true])),
    recent_activity: Array.isArray(source.recent_activity)
      ? source.recent_activity.filter((item) => item && typeof item === "object" && !Array.isArray(item))
      : [],
    stream_failures_24h: asCount(source.stream_failures_24h),
    payments_month: source.payments_month && typeof source.payments_month === "object" && !Array.isArray(source.payments_month)
      ? {
          aprovado: asCount(payments.aprovado),
          recusado: asCount(payments.recusado),
          pendente: asCount(payments.pendente),
        }
      : null,
    mrr: Number.isFinite(Number(source.mrr)) ? Number(source.mrr) : undefined,
  };
}

export function normalizeLiveStatus(payload) {
  const source = asRecord(unwrapApiPayload(payload));
  return {
    clients: Array.isArray(source.clients)
      ? source.clients.filter((item) => item && typeof item === "object" && !Array.isArray(item))
      : [],
    online: asCount(source.online),
    users_online_total: asCount(source.users_online_total),
    updated_at: typeof source.updated_at === "string" ? source.updated_at : null,
  };
}
