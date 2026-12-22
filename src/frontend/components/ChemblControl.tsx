import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type { ChemblState } from "../api/types";
import { locale, tr } from "../lib/texts";
import { formatEta, useStepEta } from "./LearningControl";

const KEY = ["chembl"];

const when = (value: string | null) => (value ? new Date(value).toLocaleString(locale()) : "");

function progressText(progress: ChemblState["progress"]) {
  if (progress === null) return tr("interface.chembl_progress_starting");
  if (progress.phase === "saving") return tr("interface.chembl_progress_saving");
  return tr(`interface.chembl_progress_${progress.phase}`, {
    done: progress.done.toLocaleString(locale()),
    total: progress.total.toLocaleString(locale()),
  });
}

// The step at work, its bar and its time left, measured from what the page has seen it advance, so
// it appears a few seconds after the tab opens. The starting and the saving count nothing. The
// molecules are the last counted step: only their time left is the download's.
function RunningDownload({ progress }: { progress: ChemblState["progress"] }) {
  const counted = progress !== null && progress.total > 0 ? progress : null;
  const eta = useStepEta(`${counted?.phase}:${counted?.total}`, counted?.done ?? null, counted?.total ?? null);
  const percent = counted === null ? undefined : Math.min(100, Math.round((counted.done / counted.total) * 100));
  return (
    <div className="learning-info chembl-progress">
      <span role="status">{progressText(progress)}</span>
      <span className={`learning-progress${counted === null ? " learning-progress-indeterminate" : ""}`}
        role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <span style={percent === undefined ? undefined : { width: `${percent}%` }} />
      </span>
      {counted !== null && (
        <span className="chembl-progress-figures">
          <strong>{percent}%</strong>
          <span>
            {eta === null
              ? tr("interface.learning_pool_estimating")
              : tr(counted.phase === "molecules" ? "interface.sources_total_eta" : "interface.sources_step_eta",
                { eta: formatEta(eta) })}
          </span>
        </span>
      )}
    </div>
  );
}

// The administration page's tab of ChEMBL's clinical indications: what the database holds and the
// button that downloads them. The download goes on by itself, so the state is read while it runs.
// Nothing is removed before the new data is here, so the button asks no confirmation.
export function ChemblPanel() {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: KEY,
    queryFn: ({ signal }) => api.getChembl(signal),
    gcTime: 0,
    retry: false,
    refetchInterval: (current) => (current.state.data?.running ? 3000 : false),
  });
  const start = useMutation({
    mutationFn: api.downloadChembl,
    onSuccess: (state: ChemblState) => client.setQueryData(KEY, state),
  });

  const state = query.data;
  const failure = start.error ?? query.error;

  return (
    <div className="study-cache-panel">
      {query.isPending && <span className="loader" aria-hidden="true" />}
      {failure && <p className="learning-alert" role="alert">{errorMessage(failure, tr("interface.chembl_failed"))}</p>}
      {state && (
        <>
          <p>
            {state.version === null
              ? tr("interface.chembl_state_empty")
              : tr("interface.chembl_state", {
                version: state.version,
                released: state.released ?? "",
                downloaded: when(state.downloadedAt),
                indications: state.indications.toLocaleString(locale()),
                molecules: state.molecules.toLocaleString(locale()),
              })}
          </p>
          {state.running && <RunningDownload progress={state.progress} />}
          {!state.running && state.result === "downloaded" && (
            <p className="learning-info" role="status">{tr("interface.chembl_result_downloaded")}</p>
          )}
          {!state.running && state.result === "current" && (
            <p className="learning-info" role="status">{tr("interface.chembl_result_current")}</p>
          )}
          {!state.running && state.error !== null && (
            <p className="learning-alert" role="alert">
              {tr("interface.chembl_last_error", { code: state.error, when: when(state.errorAt) })}
            </p>
          )}
          <button type="button" className="admin-button admin-button-solid" disabled={state.running || start.isPending}
            onClick={() => start.mutate()}>
            {tr("interface.chembl_download")}
          </button>
        </>
      )}
    </div>
  );
}
