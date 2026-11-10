import React from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";
import ApplicationErrorBoundary from "./ApplicationErrorBoundary";

describe("ApplicationErrorBoundary", () => {
  let container;
  let root;
  let consoleError;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    consoleError = jest.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    consoleError.mockRestore();
  });

  test("mostra uma tela de recuperação em vez de deixar o root vazio", () => {
    function BrokenScreen() {
      throw new TypeError("Falha simulada de renderização");
    }

    act(() => {
      root.render(
        <ApplicationErrorBoundary>
          <BrokenScreen />
        </ApplicationErrorBoundary>
      );
    });

    expect(container.textContent).toContain("Não foi possível carregar esta tela");
    expect(container.textContent).toContain("Recarregar página");
  });

  test("renderiza normalmente quando não há erro", () => {
    act(() => {
      root.render(
        <ApplicationErrorBoundary>
          <p>Painel carregado</p>
        </ApplicationErrorBoundary>
      );
    });

    expect(container.textContent).toBe("Painel carregado");
  });
});
