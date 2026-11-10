import React from "react";

export default class ApplicationErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    // Keep diagnostics in the browser console without exposing internals to users.
    console.error("Falha inesperada na interface MarkImagem Rádio Web:", error, info?.componentStack);
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="min-h-screen bg-[#080c13] text-slate-100 flex items-center justify-center px-6 py-12">
          <section className="w-full max-w-lg rounded-2xl border border-slate-700 bg-[#111827] p-8 text-center shadow-xl">
            <h1 className="text-2xl font-bold">Não foi possível carregar esta tela</h1>
            <p className="mt-3 text-sm leading-6 text-slate-300">
              O painel encontrou uma falha inesperada. Recarregue a página para tentar novamente.
              Se o problema continuar, a equipe técnica poderá usar o erro registrado no Console
              para corrigir a origem.
            </p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="mt-6 inline-flex items-center justify-center rounded-full bg-red-600 px-6 py-3 text-sm font-semibold text-white hover:bg-red-500 focus:outline-none focus:ring-2 focus:ring-red-400 focus:ring-offset-2 focus:ring-offset-[#111827]"
            >
              Recarregar página
            </button>
          </section>
        </main>
      );
    }

    return this.props.children;
  }
}
