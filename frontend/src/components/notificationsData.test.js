import { normalizeNotifications } from "./notificationsData";

describe("normalizeNotifications", () => {
  test("preserva o formato esperado da API", () => {
    const payload = {
      items: [{ id: "n1", title: "Aviso", read: false }],
      unread: 1,
    };
    expect(normalizeNotifications(payload)).toEqual(payload);
  });

  test("aceita uma lista direta ou envelope alternativo", () => {
    const item = { id: "n1" };
    expect(normalizeNotifications([item]).items).toEqual([item]);
    expect(normalizeNotifications({ notifications: [item] }).items).toEqual([item]);
  });

  test.each([
    null,
    undefined,
    {},
    { detail: "Resposta inesperada" },
    "resposta inválida",
    42,
  ])("retorna estado vazio para payload inválido: %p", (payload) => {
    expect(normalizeNotifications(payload)).toEqual({ items: [], unread: 0 });
  });

  test("filtra itens inválidos e normaliza contador de não lidas", () => {
    expect(normalizeNotifications({
      items: [null, "texto", { id: "n1" }],
      unread: "3",
    })).toEqual({
      items: [{ id: "n1" }],
      unread: 3,
    });
    expect(normalizeNotifications({ items: [], unread: Number.NaN }).unread).toBe(0);
    expect(normalizeNotifications({ items: [], unread: -2 }).unread).toBe(0);
  });
});
