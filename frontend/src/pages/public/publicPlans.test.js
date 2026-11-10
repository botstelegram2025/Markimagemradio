import { normalizePublicPlans } from "./publicPlans";

describe("normalizePublicPlans", () => {
  test("preserva uma lista de planos válida", () => {
    const plans = [{ id: "p1", name: "Essencial", features: ["Rádio"] }];
    expect(normalizePublicPlans(plans)).toEqual(plans);
  });

  test.each([
    ["envelope plans", { plans: [{ id: "p1" }] }],
    ["envelope items", { items: [{ id: "p1" }] }],
    ["envelope data", { data: [{ id: "p1" }] }],
    ["envelopes aninhados", { data: { result: { payload: { items: [{ id: "p1" }] } } } }],
  ])("aceita listas dentro de %s", (_label, payload) => {
    expect(normalizePublicPlans(payload)).toHaveLength(1);
    expect(normalizePublicPlans(payload)[0].id).toBe("p1");
  });

  test.each([
    null,
    undefined,
    {},
    { detail: "Resposta de erro" },
    "resposta inesperada",
    42,
  ])("retorna uma lista vazia para payload inválido: %p", (payload) => {
    expect(normalizePublicPlans(payload)).toEqual([]);
  });

  test("remove itens inválidos e garante features como lista", () => {
    const result = normalizePublicPlans([
      null,
      "texto",
      ["não é um plano"],
      { id: "p1", features: null },
      { id: "p2", features: "não é uma lista" },
    ]);

    expect(result).toEqual([
      { id: "p1", features: [] },
      { id: "p2", features: [] },
    ]);
  });
});
