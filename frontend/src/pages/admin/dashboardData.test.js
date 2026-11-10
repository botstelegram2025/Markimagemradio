import {
  dashboardPayloadIssues,
  normalizeDashboard,
  normalizeLiveStatus,
} from "./dashboardData";

describe("normalizeDashboard", () => {
  test("preserva todos os grupos quando a API retorna o formato completo", () => {
    const payload = {
      clients_active: 12,
      clients_new_30d: 3,
      subscriptions: {
        ativa: 4,
        teste: 1,
        pagamento_pendente: 2,
        inadimplente: 1,
        cancelada: 3,
        cancelamento_solicitado: 1,
      },
      ads: {
        em_veiculacao: 5,
        agendado: 2,
        aguardando_aprovacao: 1,
        rascunho: 3,
        expirado: 4,
        pausado: 1,
      },
      services: {
        storage: true,
        tts_provisional: true,
        voice_clone: false,
        mercadopago: true,
        webhook_secret: false,
        email: true,
      },
      expiring_ads: [{ id: "a1" }],
      recent_activity: [{ id: "l1" }],
      playlist: null,
      tracks_total: 20,
      tracks_active: 18,
      requests_pending: 2,
      stream_failures_24h: 1,
      payments_month: { aprovado: 5, recusado: 1, pendente: 2 },
      mrr: 950,
    };

    expect(normalizeDashboard(payload)).toEqual(payload);
    expect(dashboardPayloadIssues(payload)).toEqual([]);
  });

  test("aceita dashboard dentro de envelopes aninhados", () => {
    const normalized = normalizeDashboard({
      data: {
        result: {
          dashboard: {
            clients_active: 9,
            subscriptions: { ativa: 3 },
            ads: { em_veiculacao: 4 },
            services: { storage: true },
          },
        },
      },
    });

    expect(normalized.clients_active).toBe(9);
    expect(normalized.subscriptions.ativa).toBe(3);
    expect(normalized.ads.em_veiculacao).toBe(4);
    expect(normalized.services.storage).toBe(true);
  });

  test("aceita dashboard dentro do envelope data", () => {
    const normalized = normalizeDashboard({
      data: {
        clients_active: 7,
        subscriptions: { ativa: 2 },
        ads: { em_veiculacao: 3 },
        services: { storage: true },
      },
    });

    expect(normalized.clients_active).toBe(7);
    expect(normalized.subscriptions.ativa).toBe(2);
    expect(normalized.ads.em_veiculacao).toBe(3);
    expect(normalized.services.storage).toBe(true);
  });

  test("evita erro quando subscriptions, ads ou services não existem", () => {
    const result = normalizeDashboard({
      clients_active: 2,
      services: null,
    });

    expect(result.subscriptions.ativa).toBe(0);
    expect(result.subscriptions.teste).toBe(0);
    expect(result.ads.em_veiculacao).toBe(0);
    expect(result.ads.aguardando_aprovacao).toBe(0);
    expect(result.services.email).toBe(false);
    expect(result.expiring_ads).toEqual([]);
    expect(result.recent_activity).toEqual([]);
    expect(dashboardPayloadIssues({ clients_active: 2 })).toContain("subscriptions.ativa");
  });

  test("normaliza contadores inválidos e filtra listas com elementos inválidos", () => {
    const result = normalizeDashboard({
      clients_active: "inválido",
      subscriptions: { ativa: undefined, teste: -2 },
      ads: { expirado: "x" },
      expiring_ads: [null, "texto", { id: "a1" }],
      recent_activity: [null, {}, []],
      stream_failures_24h: -1,
      payments_month: { aprovado: "3", recusado: "x", pendente: -1 },
    });

    expect(result.clients_active).toBe(0);
    expect(result.subscriptions.ativa).toBe(0);
    expect(result.subscriptions.teste).toBe(0);
    expect(result.ads.expirado).toBe(0);
    expect(result.expiring_ads).toEqual([{ id: "a1" }]);
    expect(result.recent_activity).toEqual([{}]);
    expect(result.stream_failures_24h).toBe(0);
    expect(result.payments_month).toEqual({ aprovado: 3, recusado: 0, pendente: 0 });
  });

  test.each([null, undefined, "erro", 42, []])(
    "retorna estado seguro para payload inválido: %p",
    (payload) => {
      const result = normalizeDashboard(payload);
      expect(result.subscriptions.ativa).toBe(0);
      expect(result.ads.em_veiculacao).toBe(0);
      expect(result.expiring_ads).toEqual([]);
      expect(result.recent_activity).toEqual([]);
    }
  );
});

describe("normalizeLiveStatus", () => {
  test("normaliza a lista de clientes e os contadores", () => {
    expect(normalizeLiveStatus({
      clients: [null, { business_id: "b1" }, "inválido"],
      online: "2",
      users_online_total: 4,
      updated_at: "2026-11-10T12:00:00",
    })).toEqual({
      clients: [{ business_id: "b1" }],
      online: 2,
      users_online_total: 4,
      updated_at: "2026-11-10T12:00:00",
    });
  });

  test("retorna estado vazio para payload inválido", () => {
    expect(normalizeLiveStatus(null)).toEqual({
      clients: [],
      online: 0,
      users_online_total: 0,
      updated_at: null,
    });
  });
});
