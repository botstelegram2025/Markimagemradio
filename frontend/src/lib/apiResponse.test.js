import {
  extractApiList,
  hasApiList,
  normalizeReportPayload,
  unwrapApiPayload,
} from "./apiResponse";

describe("unwrapApiPayload", () => {
  test("desembrulha múltiplos níveis de envelope", () => {
    const payload = { data: { result: { payload: { value: 7 } } } };
    expect(unwrapApiPayload(payload)).toEqual({ value: 7 });
  });

  test("preserva objetos que não têm envelope e listas diretas", () => {
    const value = { clients: [{ id: "c1" }] };
    expect(unwrapApiPayload(value)).toBe(value);
    expect(unwrapApiPayload([{ id: "c1" }])).toEqual([{ id: "c1" }]);
  });
});

describe("extractApiList", () => {
  test.each([
    ["lista direta", [{ id: "c1" }]],
    ["envelope data", { data: [{ id: "c1" }] }],
    ["envelope result", { result: [{ id: "c1" }] }],
    ["envelopes aninhados", { data: { result: { clients: [{ id: "c1" }] } } }],
    ["chave preferida", { data: { businesses: [{ id: "c1" }] } }],
    ["chave items", { items: [{ id: "c1" }] }],
  ])("extrai listas de %s", (_label, payload) => {
    expect(extractApiList(payload, ["clients", "businesses"])).toEqual([{ id: "c1" }]);
  });

  test("retorna lista vazia quando nenhum formato contém lista", () => {
    expect(extractApiList({ detail: "Formato inesperado" }, ["clients"])).toEqual([]);
  });

  test("identifica listas válidas dentro de envelopes", () => {
    expect(hasApiList({ data: { plans: [{ id: "p1" }] } }, ["plans"])).toBe(true);
    expect(hasApiList({ data: { detail: "erro" } }, ["plans"])).toBe(false);
  });
});

describe("normalizeReportPayload", () => {
  test("preserva o formato do backend", () => {
    const payload = {
      columns: ["Cliente", "Status"],
      rows: [["Mercado A", "ativa"]],
    };
    expect(normalizeReportPayload(payload)).toEqual(payload);
  });

  test("normaliza relatório dentro de envelope report", () => {
    expect(normalizeReportPayload({
      report: {
        columns: ["Cliente"],
        rows: [["Mercado A"]],
      },
    })).toEqual({
      columns: ["Cliente"],
      rows: [["Mercado A"]],
    });
  });

  test("normaliza relatório dentro de envelopes aninhados", () => {
    const payload = {
      data: {
        result: {
          columns: ["Cliente", "Status"],
          rows: [["Mercado A", "ativa"]],
        },
      },
    };
    expect(normalizeReportPayload(payload)).toEqual({
      columns: ["Cliente", "Status"],
      rows: [["Mercado A", "ativa"]],
    });
  });

  test("não confunde linhas com cabeçalhos quando columns está ausente", () => {
    expect(normalizeReportPayload({ rows: [["A", "B"]] })).toEqual({
      columns: ["Coluna 1", "Coluna 2"],
      rows: [["A", "B"]],
    });
  });

  test("converte linhas em objeto para linhas tabulares", () => {
    expect(normalizeReportPayload({
      columns: ["Cliente", "Status"],
      rows: [{ Cliente: "Mercado A", Status: "ativa" }],
    })).toEqual({
      columns: ["Cliente", "Status"],
      rows: [["Mercado A", "ativa"]],
    });
  });

  test.each([null, undefined, "erro", 42, []])(
    "retorna um relatório vazio para payload inválido: %p",
    (payload) => {
      expect(normalizeReportPayload(payload)).toEqual({ columns: [], rows: [] });
    }
  );
});
