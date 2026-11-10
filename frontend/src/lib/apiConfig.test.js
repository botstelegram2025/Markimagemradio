import {
  buildApiBaseUrl,
  buildFileUrl,
  buildMediaUrl,
  normalizeBackendOrigin,
} from "./apiConfig";

describe("configuração do endereço da API", () => {
  test("usa /api no próprio domínio quando o host não está configurado", () => {
    expect(normalizeBackendOrigin(undefined)).toBe("");
    expect(normalizeBackendOrigin("")).toBe("");
    expect(buildApiBaseUrl(undefined)).toBe("/api");
  });

  test("normaliza host explícito removendo espaços e barras finais", () => {
    expect(normalizeBackendOrigin(" https://api.example.com/// ")).toBe("https://api.example.com");
    expect(buildApiBaseUrl(" https://api.example.com/// ")).toBe("https://api.example.com/api");
  });

  test("monta URLs de mídia no mesmo domínio por padrão", () => {
    expect(buildMediaUrl("", "/media/audio.mp3")).toBe("/media/audio.mp3");
    expect(buildMediaUrl(undefined, "media/audio.mp3")).toBe("/media/audio.mp3");
    expect(buildMediaUrl("", "https://cdn.example.com/audio.mp3")).toBe("https://cdn.example.com/audio.mp3");
  });

  test("monta URL de arquivos no caminho /api/media", () => {
    expect(buildFileUrl("", "abc123")).toBe("/api/media/abc123");
    expect(buildFileUrl("https://api.example.com/", "abc123")).toBe("https://api.example.com/api/media/abc123");
    expect(buildFileUrl("", "")).toBeNull();
  });
});
