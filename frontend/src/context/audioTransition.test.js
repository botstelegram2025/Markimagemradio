import {
  BACKGROUND_CROSSFADE_MS,
  BACKGROUND_TAIL_MS,
  getAudioCrossfadeProgress,
  hasBackgroundTailElapsed,
} from "./audioTransition";

describe("anúncio: transição do fundo para a próxima faixa", () => {
  test("mantém o fundo durante seis segundos completos após a locução", () => {
    expect(BACKGROUND_TAIL_MS).toBe(6000);
    expect(hasBackgroundTailElapsed(0)).toBe(false);
    expect(hasBackgroundTailElapsed(5999)).toBe(false);
    expect(hasBackgroundTailElapsed(6000)).toBe(true);
  });

  test("usa fade cruzado simultâneo de 1,5 segundo", () => {
    expect(BACKGROUND_CROSSFADE_MS).toBe(1500);
    expect(getAudioCrossfadeProgress(0)).toBe(0);
    expect(getAudioCrossfadeProgress(750)).toBe(0.5);
    expect(getAudioCrossfadeProgress(1500)).toBe(1);
    expect(getAudioCrossfadeProgress(2000)).toBe(1);
  });

  test("protege contra valores inválidos e negativos", () => {
    expect(getAudioCrossfadeProgress(-1)).toBe(0);
    expect(getAudioCrossfadeProgress(Number.NaN)).toBe(0);
    expect(hasBackgroundTailElapsed(Number.NaN)).toBe(false);
  });
});
