import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { RadioProvider } from "@/context/RadioContext";
import { PublicRadioPlayer } from "@/components/RadioPlayer";
import { api } from "@/lib/api";

export default function PublicRadio() {
  const { token } = useParams();
  const [status, setStatus] = useState("loading");
  const [station, setStation] = useState({ name: "Rádio", logo_url: null });

  useEffect(() => {
    let active = true;
    setStatus("loading");
    api.get(`/public/radio/${encodeURIComponent(token)}`)
      .then(({ data }) => {
        if (active) {
          setStation({ name: data?.name || "Rádio", logo_url: data?.logo_url || null });
          setStatus("ready");
        }
      })
      .catch(() => {
        if (active) setStatus("unavailable");
      });
    return () => {
      active = false;
    };
  }, [token]);

  if (status === "loading") {
    return (
      <main className="min-h-screen bg-[#080c13] flex items-center justify-center text-sm text-slate-400">
        Carregando rádio…
      </main>
    );
  }

  if (status !== "ready") {
    return (
      <main className="min-h-screen bg-[#080c13] flex items-center justify-center px-6 text-center text-sm text-slate-300">
        Rádio não encontrada ou temporariamente indisponível.
      </main>
    );
  }

  return (
    <RadioProvider publicToken={token} enableAdOverlap>
      <PublicRadioPlayer stationName={station.name} logoUrl={station.logo_url} />
    </RadioProvider>
  );
}
