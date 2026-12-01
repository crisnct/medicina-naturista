import { useState } from "react";
import type { LocalModel, LocalModelRuntime, LocalModelsState } from "../api/types";
import { useLocalModels, useUnloadLocalModel } from "../hooks/useLocalModels";
import { locale, tr } from "../lib/texts";
import { LearningControl } from "./LearningControl";

const RUNTIMES: LocalModelRuntime[] = ["ollama", "vllm", "colibri"];
const RUNTIME_LABELS = {
  ollama: "interface.local_models_runtime_ollama",
  vllm: "interface.local_models_runtime_vllm",
  colibri: "interface.local_models_runtime_colibri",
} as const;
const ROLE_LABELS = {
  query_embedding: "interface.local_models_role_query_embedding",
  classifier: "interface.local_models_role_classifier",
  report: "interface.local_models_role_report",
  index_embedding: "interface.local_models_role_index_embedding",
  translation: "interface.local_models_role_translation",
  unknown: "interface.local_models_role_unknown",
} as const;
const OPEN_KEY = "naturist_local_models_open";
// Below this width the window would cover the chat, so it starts as the pill there.
const NARROW_QUERY = "(max-width: 640px)";

// The GPU temperature's colour band: up to 50 °C green, to 60 yellow, to 70 red, above it a
// pulsing bright red.
function temperatureBand(celsius: number): "cool" | "warm" | "hot" | "critical" {
  if (celsius <= 50) return "cool";
  if (celsius <= 60) return "warm";
  if (celsius <= 70) return "hot";
  return "critical";
}

const gigabytes = (value: number) => value.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });

// One memory's use with a thin bar; nothing when the host did not report it.
function MemoryUsage({ used, total, text, title }: {
  used: number | null | undefined;
  total: number | null | undefined;
  text: "interface.ram_usage" | "interface.vram_usage";
  title: "interface.ram_usage_title" | "interface.vram_usage_title";
}) {
  if (used === null || used === undefined || !total) return null;
  const percent = Math.min(100, Math.round((used / total) * 100));
  return (
    <div className="host-memory" title={tr(title)}>
      <span className="host-memory-text">{tr(text, { used: gigabytes(used), total: gigabytes(total) })}</span>
      <span className="host-memory-bar" role="progressbar" aria-label={tr(title)}
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <span style={{ width: `${percent}%` }} />
      </span>
    </div>
  );
}

// The host's GPU temperature, and under it the RAM and VRAM in use, under the learning button; the
// server sends them only to the admin, and each part shows only when reported.
function HostUsage({ state }: { state: LocalModelsState | undefined }) {
  const celsius = state?.gpuTemperatureC;
  const memory = [
    <MemoryUsage key="ram" used={state?.ramUsedGb} total={state?.ramTotalGb}
      text="interface.ram_usage" title="interface.ram_usage_title" />,
    <MemoryUsage key="vram" used={state?.vramUsedGb} total={state?.vramTotalGb}
      text="interface.vram_usage" title="interface.vram_usage_title" />,
  ];
  const hasMemory = Boolean(state?.ramTotalGb || state?.vramTotalGb);
  if ((celsius === null || celsius === undefined) && !hasMemory) return null;
  return (
    <div className="host-usage">
      {celsius !== null && celsius !== undefined && (
        <div className={`gpu-temperature gpu-temperature-${temperatureBand(celsius)}`}
          title={tr("interface.gpu_temperature_title")}>
          <span aria-hidden="true">🌡️</span>
          {tr("interface.gpu_temperature", { temperature: celsius.toLocaleString(locale(), { maximumFractionDigits: 2 }) })}
        </div>
      )}
      {hasMemory && memory}
    </div>
  );
}

function initiallyOpen(): boolean {
  try {
    if (window.matchMedia?.(NARROW_QUERY).matches) return false;
    return localStorage.getItem(OPEN_KEY) !== "0";
  } catch {
    return true;
  }
}

function Placement({ model }: { model: LocalModel }) {
  const prefix = model.approximate ? "~" : "";
  const title = model.approximate ? tr("interface.local_models_approximate") : undefined;
  if (model.ramPct === null || model.vramPct === null) {
    return <span className="local-model-place" title={title}>{tr("interface.local_models_split_unknown")}</span>;
  }
  if (model.vramPct === 100 || model.ramPct === 100) {
    return (
      <span className="local-model-place" title={title}>
        {prefix}{model.vramPct === 100 ? tr("interface.local_models_vram") : tr("interface.local_models_ram")}
      </span>
    );
  }
  return (
    <span className="local-model-split" title={title}>
      <span className="local-model-place">
        {prefix}{tr("interface.local_models_split", { ram: model.ramPct, vram: model.vramPct })}
      </span>
      <span className="local-model-bar" aria-hidden="true">
        <span className="local-model-bar-ram" style={{ width: `${model.ramPct}%` }} />
        <span className="local-model-bar-vram" style={{ width: `${model.vramPct}%` }} />
      </span>
    </span>
  );
}

// The local AI models in memory right now, fixed at the lower right; collapsible into a pill. The
// admin's multilevel learning button sits above it.
export function LocalModelsDock() {
  const [open, setOpen] = useState(initiallyOpen);
  const query = useLocalModels();
  const unload = useUnloadLocalModel();
  const state = query.data;
  const models = state?.available ? state.models : [];

  const toggle = (next: boolean) => {
    setOpen(next);
    try {
      localStorage.setItem(OPEN_KEY, next ? "1" : "0");
    } catch {
      // A browser that refuses storage still collapses the window for this page.
    }
  };

  const learning = state?.canLearn ? <LearningControl /> : null;
  const temperature = <HostUsage state={state} />;
  if (!open) {
    return (
      <div className="local-dock-stack">
        {learning}
        {temperature}
        <button type="button" className="local-models-pill" aria-expanded="false"
          aria-label={tr("interface.local_models_toggle_open")} title={tr("interface.local_models_title")}
          onClick={() => toggle(true)}>
          <span aria-hidden="true">🧠</span>
          {state?.available && <span className="local-models-count">{models.length}</span>}
        </button>
      </div>
    );
  }

  const unavailable = query.isError || (state !== undefined && !state.available);
  return (
    <div className="local-dock-stack">
      {learning}
      {temperature}
      <aside className="local-models-dock" aria-label={tr("interface.local_models_title")}>
        <header className="local-models-header">
          <h2>{tr("interface.local_models_title")}</h2>
          <button type="button" className="local-models-collapse" aria-expanded="true"
            aria-label={tr("interface.local_models_toggle_close")} title={tr("interface.local_models_toggle_close")}
            onClick={() => toggle(false)}>
            <span aria-hidden="true">−</span>
          </button>
        </header>
        {unavailable ? (
          <p className="local-models-note">{tr("interface.local_models_unavailable")}</p>
        ) : state === undefined ? (
          <span className="loader" aria-hidden="true" />
        ) : models.length === 0 ? (
          <p className="local-models-note">{tr("interface.local_models_empty")}</p>
        ) : (
          RUNTIMES.filter((runtime) => models.some((model) => model.runtime === runtime)).map((runtime) => (
            <section key={runtime} className="local-models-group">
              <h3>{tr(RUNTIME_LABELS[runtime])}</h3>
              <ul>
                {models.filter((model) => model.runtime === runtime).map((model) => (
                  <li key={`${runtime}:${model.name}`} className="local-model">
                    <div className="local-model-line">
                      <span className="local-model-name">{model.name}</span>
                      {model.loading && <span className="local-model-loading">{tr("interface.local_models_loading")}</span>}
                      <Placement model={model} />
                      {state?.canUnload && (
                        <button type="button" className="local-model-unload"
                          aria-label={tr("interface.local_models_unload", { name: model.name })}
                          title={tr("interface.local_models_unload", { name: model.name })}
                          disabled={unload.isPending}
                          onClick={() => unload.mutate(model)}>
                          <span aria-hidden="true">{unload.isPending && unload.variables?.id === model.id ? "…" : "×"}</span>
                        </button>
                      )}
                    </div>
                    {model.roles.map((role) => (
                      <p key={role} className="local-model-role">{tr(ROLE_LABELS[role])}</p>
                    ))}
                  </li>
                ))}
              </ul>
            </section>
          ))
        )}
        {state?.available && state.partial && <p className="local-models-note">{tr("interface.local_models_partial")}</p>}
        {unload.isError && <p className="local-models-note" role="alert">{tr("interface.local_models_unload_failed")}</p>}
      </aside>
    </div>
  );
}
