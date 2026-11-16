import {
  BACKGROUND_AD_MAX_VOLUME,
  BACKGROUND_CROSSFADE_MS,
  BACKGROUND_FADE_IN_MS,
  BACKGROUND_TAIL_MS,
  MUSIC_CUTOFF_SECONDS,
  MUSIC_END_FADE_MS,
  MUSIC_FADE_START_OFFSET_SECONDS,
  getAudioCrossfadeProgress,
  getAudioFadeProgress,
  getBackgroundBedVolume,
  getMusicEndFadeProgress,
  getMusicFadeStartSeconds,
  getMusicPlaybackEndSeconds,
  hasBackgroundTailElapsed,
} from "./audioTransition";

describe("limite e fade-out da música", () => {
  test("encerra músicas acima de quatro minutos após o fade, aos 239 segundos", () => {
    expect(MUSIC_CUTOFF_SECONDS).toBe(240);
    expect(getMusicPlaybackEndSeconds(300)).toBe(239);
    expect(getMusicPlaybackEndSeconds(241.2)).toBe(239);
  });

  test("encerra músicas curtas imediatamente após o fade e preserva o limite de quatro minutos", () => {
    expect(getMusicPlaybackEndSeconds(210)).toBe(209);
    expect(getMusicPlaybackEndSeconds(240)).toBe(239);
    expect(getMusicPlaybackEndSeconds(3.5)).toBe(2.5);
    expect(getMusicPlaybackEndSeconds(1.5)).toBe(1);
  });

  test("começa o fade dois segundos antes do limite e termina em um segundo", () => {
    expect(MUSIC_END_FADE_MS).toBe(1000);
    expect(MUSIC_FADE_START_OFFSET_SECONDS).toBe(2);
    expect(getMusicFadeStartSeconds(300)).toBe(238);
    expect(getMusicEndFadeProgress(237.99, 300)).toBe(0);
    expect(getMusicEndFadeProgress(238, 300)).toBe(0);
    expect(getMusicEndFadeProgress(238.5, 300)).toBe(0.5);
    expect(getMusicEndFadeProgress(239, 300)).toBe(1);
    expect(getMusicEndFadeProgress(240, 300)).toBe(1);
  });

  test("aplica a mesma janela de fade ao final de músicas mais curtas", () => {
    expect(getMusicFadeStartSeconds(180)).toBe(178);
    expect(getMusicEndFadeProgress(178.5, 180)).toBe(0.5);
    expect(getMusicEndFadeProgress(179, 180)).toBe(1);
    expect(getMusicEndFadeProgress(180, 180)).toBe(1);
    expect(getMusicFadeStartSeconds(1.5)).toBe(0);
    expect(getMusicEndFadeProgress(0.5, 1.5)).toBe(0.5);
    expect(getMusicEndFadeProgress(1, 1.5)).toBe(1);
  });

  test("protege contra durações e posições inválidas", () => {
    expect(getMusicPlaybackEndSeconds(Number.NaN)).toBeNull();
    expect(getMusicFadeStartSeconds(0)).toBeNull();
    expect(getMusicEndFadeProgress(Number.NaN, 240)).toBe(0);
  });
});

describe("anúncio: fundo musical e transição para a próxima faixa", () => {
  test("mantém o fundo por seis segundos após o fade-in chegar ao volume de música", () => {
    expect(BACKGROUND_FADE_IN_MS).toBe(1500);
    expect(BACKGROUND_TAIL_MS).toBe(6000);
    expect(hasBackgroundTailElapsed(0)).toBe(false);
    expect(hasBackgroundTailElapsed(5999)).toBe(false);
    expect(hasBackgroundTailElapsed(6000)).toBe(true);
  });

  test("mantém o fundo discreto durante o anúncio, limitado a 4% do volume de saída", () => {
    expect(BACKGROUND_AD_MAX_VOLUME).toBe(0.04);
    expect(getBackgroundBedVolume(0.8, 0.8)).toBeCloseTo(0.04);
    expect(getBackgroundBedVolume(1, 1)).toBeCloseTo(0.04);
    expect(getBackgroundBedVolume(0.5, 0.3)).toBeCloseTo(0.04);
    expect(getBackgroundBedVolume(0.2, 0.2)).toBeCloseTo(0.024);
    expect(getBackgroundBedVolume(0, 1)).toBe(0);
  });

  test("usa fade de 1,5 segundo para voltar o fundo ao volume normal", () => {
    expect(getAudioFadeProgress(0, BACKGROUND_FADE_IN_MS)).toBe(0);
    expect(getAudioFadeProgress(750, BACKGROUND_FADE_IN_MS)).toBe(0.5);
    expect(getAudioFadeProgress(1500, BACKGROUND_FADE_IN_MS)).toBe(1);
  });

  test("usa fade cruzado simultâneo de 1,5 segundo para a próxima faixa", () => {
    expect(BACKGROUND_CROSSFADE_MS).toBe(1500);
    expect(getAudioCrossfadeProgress(0)).toBe(0);
    expect(getAudioCrossfadeProgress(750)).toBe(0.5);
    expect(getAudioCrossfadeProgress(1500)).toBe(1);
    expect(getAudioCrossfadeProgress(2000)).toBe(1);
  });

  test("protege contra valores inválidos e negativos", () => {
    expect(getAudioCrossfadeProgress(-1)).toBe(0);
    expect(getAudioCrossfadeProgress(Number.NaN)).toBe(0);
    expect(getAudioFadeProgress(500, 0)).toBe(0);
    expect(hasBackgroundTailElapsed(Number.NaN)).toBe(false);
    expect(getBackgroundBedVolume(Number.NaN, Number.NaN)).toBe(0);
  });
});
