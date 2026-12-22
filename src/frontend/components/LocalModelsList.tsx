import type { LocalModel, LocalModelRuntime, LocalModelsState } from "../api/types";
import { useUnloadLocalModel } from "../hooks/useLocalModels";
import { tr } from "../lib/texts";

const RUNTIMES: LocalModelRuntime[] = ["ollama", "vllm", "colibri", "llamacpp"];
const RUNTIME_LABELS = {
  ollama: "interface.local_models_runtime_ollama",
  vllm: "interface.local_models_runtime_vllm",
  colibri: "interface.local_models_runtime_colibri",
  llamacpp: "interface.local_models_runtime_llamacpp",
} as const;
const ROLE_LABELS = {
  query_embedding: "interface.local_models_role_query_embedding",
  classifier: "interface.local_models_role_classifier",
  report: "interface.local_models_role_report",
  index_embedding: "interface.local_models_role_index_embedding",
  translation: "interface.local_models_role_translation",
  unknown: "interface.local_models_role_unknown",
} as const;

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

// The same models on the administration page: one a row, with its share of the VRAM as a bar.
export function LocalModelsTable({ state, failed }: { state: LocalModelsState; failed: boolean }) {
  const unload = useUnloadLocalModel();
  if (failed || !state.available) return <p className="models-note">{tr("interface.local_models_unavailable")}</p>;
  const groups = RUNTIMES.filter((runtime) => state.models.some((model) => model.runtime === runtime));
  return (
    <>
      {groups.length === 0 && <p className="models-note">{tr("interface.local_models_empty")}</p>}
      {groups.map((runtime) => (
        <section key={runtime} className="models-group">
          <h3>{tr(RUNTIME_LABELS[runtime])}</h3>
          <ul>
            {state.models.filter((model) => model.runtime === runtime).map((model) => (
              <li key={model.name}>
                <div className="models-name">
                  <strong>{model.name}</strong>
                  {model.loading && <span>{tr("interface.local_models_loading")}</span>}
                  {model.roles.map((role) => <span key={role}>{tr(ROLE_LABELS[role])}</span>)}
                </div>
                <div className="models-place" title={model.approximate ? tr("interface.local_models_approximate") : undefined}>
                  <span>
                    {model.approximate ? "~" : ""}
                    {model.ramPct === null || model.vramPct === null ? tr("interface.local_models_split_unknown")
                      : model.vramPct === 100 ? `${tr("interface.local_models_vram")} 100%`
                        : model.ramPct === 100 ? `${tr("interface.local_models_ram")} 100%`
                          : tr("interface.local_models_split", { ram: model.ramPct, vram: model.vramPct })}
                  </span>
                  {model.vramPct !== null && (
                    <span className="models-bar" aria-hidden="true"><span style={{ width: `${model.vramPct}%` }} /></span>
                  )}
                </div>
                {state.canUnload && (
                  <button type="button" className="admin-button admin-button-quiet" disabled={unload.isPending}
                    aria-label={tr("interface.local_models_unload", { name: model.name })} onClick={() => unload.mutate(model)}>
                    {tr("interface.local_models_unload_button")}
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {state.partial && <p className="models-note">{tr("interface.local_models_partial")}</p>}
      {unload.isError && <p className="learning-alert" role="alert">{tr("interface.local_models_unload_failed")}</p>}
    </>
  );
}

// The local AI models in memory right now, by runtime, with where each sits and what it does; the
// admin also gets the button that unloads one. Shown in the chat's window.
export function LocalModelsList({ state, failed }: { state: LocalModelsState | undefined; failed: boolean }) {
  const unload = useUnloadLocalModel();
  const models = state?.available ? state.models : [];
  const unavailable = failed || (state !== undefined && !state.available);
  return (
    <>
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
    </>
  );
}
