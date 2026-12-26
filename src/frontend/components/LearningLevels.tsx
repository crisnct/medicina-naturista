import { type ReactNode, useId, useState, useSyncExternalStore } from "react";
import type { LearningLanguageState, LearningLoopState, LearningState } from "../api/types";
import { LEVEL, WARNINGS_JOB } from "../lib/levels";
import { tr } from "../lib/texts";
import {
  capitalize, datasetText, euro, formatDate, formatDuration, isUnfinished, levelErrorView, type LevelView, listText, nextSize,
  number, optionText, outdatedReasons, outdatedText, RANKING_LEVEL, type Ranking, SAFETY_LEVEL, STATUS_LABELS, STUDY_LEVELS,
  unfinishedUnits,
} from "./LearningControl";
import { GraphExportDialog, type GraphLevel } from "./GraphExportDialog";
import type { Pool } from "./LearningPool";
import { LevelIcon } from "./LevelIcon";

const RANKINGS = {
  kge: "interface.learning_ranking_kge",
  adamic_adar: "interface.learning_ranking_adamic_adar",
} as const satisfies Record<Ranking, string>;

// Keep equal to the page's narrow layout in admin.css.
const NARROW_QUERY = "(max-width: 1100px)";
// The evidence sources' proper names, as the card's figures per source write them.
const EVIDENCE_SOURCES: Record<string, string> = {
  pubmed: "PubMed",
  europe_pmc: "Europe PMC",
  clinicaltrials: "ClinicalTrials.gov",
};

function useNarrow(): boolean {
  return useSyncExternalStore(
    (changed) => {
      const media = window.matchMedia?.(NARROW_QUERY);
      media?.addEventListener("change", changed);
      return () => media?.removeEventListener("change", changed);
    },
    () => window.matchMedia?.(NARROW_QUERY).matches ?? false,
  );
}

// What a level's colours say: its state, never which level it is.
function toneOf(view: LevelView): "run" | "failed" | "wait" | "old" | "ok" | "none" {
  if (view.working) return "run";
  if (view.failed) return "failed";
  if (view.waiting) return "wait";
  const { status } = view.level;
  if (view.outdated || status === "stopped" || status === "partial") return "old";
  return status === "published" ? "ok" : "none";
}

function stateText(view: LevelView): string {
  if (view.memory) return tr("interface.learning_pool_state_memory");
  if (view.working) return tr(STATUS_LABELS[view.level.status]);
  if (view.failed) return tr("interface.learning_status_failed");
  if (view.waiting) return tr("interface.learning_pool_state");
  if (view.outdated) return tr("interface.learning_chip_outdated");
  if (view.formula?.status === "evaluated") return tr("interface.learning_formula_evaluated");
  if (view.formula?.status === "not_evaluated") return tr("interface.learning_formula_not_evaluated");
  return tr(STATUS_LABELS[view.level.status]);
}

// The level's emblem, a leaf on the stem that joins the levels: what it builds, and its number.
function LevelMark({ view }: { view: LevelView }) {
  return (
    <span className={`level-mark${view.working && !view.memory ? " level-mark-working" : ""}`}>
      <LevelIcon level={view.id} />
      {view.label}
    </span>
  );
}

// The level's state as a chip, then why: its place in the pool, what outdated it, what failed, and
// on the index the documents that wait for a reindexing.
function LevelState({ view, pool, state }: { view: LevelView; pool: Pool; state: LearningState }) {
  const total = state.pool.length;
  return (
    <>
      <span className="level-chip">{stateText(view)}</span>
      {view.waiting && (
        <span className="level-why">
          {view.place === 1 ? tr("interface.learning_pool_place_first", { total })
            : tr("interface.learning_pool_place", { place: view.place, total })}
        </span>
      )}
      {view.outdated && !view.waiting && !view.working && (
        <span className="level-why">{outdatedReasons(view.level.outdated).join(", ")}</span>
      )}
      {view.failed && view.level.error && (
        <button type="button" className="level-link" onClick={() => pool.showError(levelErrorView(view))}>
          {tr("interface.learning_error_details")}
        </button>
      )}
      {view.id === LEVEL.index && <PendingSources sources={state.pendingSources} />}
    </>
  );
}

// The documents that wait for a reindexing (plan 2026-12-14, D5), under the index's status whatever it
// is. The list opens on hover, on focus and on a click or a tap, one document a line.
function PendingSources({ sources }: { sources: LearningState["pendingSources"] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  if (!sources || sources.length === 0) return null;
  const added = sources.filter((source) => source.change === "new").length;
  const modified = sources.length - added;
  const parts = [
    added === 1 ? tr("interface.learning_pending_new_one") : added > 1 ? tr("interface.learning_pending_new_many", { count: number(added) }) : null,
    modified === 1 ? tr("interface.learning_pending_modified_one") : modified > 1 ? tr("interface.learning_pending_modified_many", { count: number(modified) }) : null,
  ].filter(Boolean).join(", ");
  return (
    <div className={`learning-pending${open ? " learning-pending-open" : ""}`}
      onKeyDown={(event) => {
        // Escape closes the list and nothing around it.
        if (event.key === "Escape" && open) { event.preventDefault(); event.stopPropagation(); setOpen(false); }
      }}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
      <button type="button" className="learning-pending-button" aria-expanded={open} aria-controls={id}
        onClick={() => setOpen((value) => !value)}>
        {tr("interface.learning_pending_sources", { sources: parts })}
      </button>
      <div id={id} className="learning-pending-list" tabIndex={0} role="group"
        aria-label={tr("interface.learning_pending_title")}>
        <strong>{tr("interface.learning_pending_title")}</strong>
        <ul>
          {sources.map((source) => (
            <li key={source.path}>
              {source.path} ({tr(source.change === "new" ? "interface.learning_pending_new" : "interface.learning_pending_modified")})
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

// Languages published at the same moment share their lines: "RO și EN: 15.12.2026, 21:05", then
// "26 min, 284 documente RO și 254 EN".
function byPublication(languages: LearningLanguageState[]): LearningLanguageState[][] {
  const groups = new Map<string, LearningLanguageState[]>();
  for (const item of languages) {
    const key = item.published ? formatDate(item.published) : item.language;
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.values()];
}

function builtText(view: LevelView, group: LearningLanguageState[]): string {
  const durations = group.map((item) => item.durationSeconds).filter((seconds): seconds is number => seconds !== null);
  const sized = group.filter((item) => item.datasetUnits !== null);
  const data = sized.map((item, index) => {
    const units = index === 0 ? datasetText(view.id, item.datasetUnits, null) : number(item.datasetUnits ?? 0);
    return group.length === 1 ? units : `${units} ${item.language.toUpperCase()}`;
  });
  return [durations.length > 0 ? formatDuration(Math.max(...durations)) : null, data.length > 0 ? listText(data) : null]
    .filter(Boolean).join(", ");
}

function LanguageRuns({ view, group }: { view: LevelView; group: LearningLanguageState[] }) {
  const names = listText(group.map((item) => item.language.toUpperCase()));
  const published = group[0].published;
  const built = published ? builtText(view, group) : "";
  return (
    <div>
      <span className="level-date">
        {published ? tr("interface.learning_last_published", { languages: names, date: formatDate(published) })
          : tr("interface.learning_language_not_published", { language: names })}
      </span>
      {built && <span>{built}</span>}
      {group.map((item) => (
        // A run counts its units only after reading its plans (0 of 0 until then).
        isUnfinished(item.runStatus) && item.unitsTotal && item.unitsDone !== null
          ? <span key={item.language}>{unfinishedUnits(view.id, item.unitsDone, item.unitsTotal)}</span> : null
      ))}
      {/* A published level says what outdated it beside its state. */}
      {!view.outdated && group.map((item) => item.outdated.length > 0
        && <span key={`${item.language}-old`}>{capitalize(outdatedText(item.outdated))}</span>)}
    </div>
  );
}

// The dreams' loop has no end: its newest run's figures (plan 2026-12-08, 6).
function LoopFigures({ loop }: { loop: LearningLoopState }) {
  return (
    <>
      <span>
        {tr("interface.learning_loop_started", {
          started: loop.startedUtc ? formatDate(loop.startedUtc) : "—",
          epoch: number(loop.epoch),
          iterations: number(loop.iterations),
        })}
      </span>
      <span>
        {tr("interface.learning_loop_figures", {
          population: number(loop.population),
          written: number(loop.written),
          per_hour: loop.newPerHour === null ? "—" : number(Math.round(loop.newPerHour)),
        })}
      </span>
      {loop.plausibleShare !== null && (
        <span>
          {tr("interface.learning_loop_plausible", {
            share: number(Math.round(loop.plausibleShare * 100)),
            strategy: loop.bestStrategy ?? "—",
          })}
        </span>
      )}
    </>
  );
}

// The formula is no level of knowledge: its last evaluation and its result (plan 8.5).
function FormulaRun({ view }: { view: LevelView }) {
  const formula = view.formula;
  if (!formula) return null;
  const { dataset } = formula;
  const built = [
    formula.durationSeconds === null ? null : formatDuration(formula.durationSeconds),
    // An evaluation on part of the labelled queries says on how many.
    dataset && dataset.published !== null && dataset.total !== null
      ? tr("interface.learning_formula_queries", { queries: number(dataset.published), total: number(dataset.total) }) : null,
    formula.outcome === "not_better" ? tr("interface.learning_formula_outcome_not_better") : null,
  ].filter(Boolean).join(", ");
  return (
    <>
      {formula.evaluatedUtc !== null && <span className="level-date">{formatDate(formula.evaluatedUtc)}</span>}
      {formula.evaluatedUtc !== null && built && <span>{built}</span>}
      {formula.proposedFormula && formula.proposedK != null && (
        <span>{tr("interface.learning_formula_proposed", { formula: formula.proposedFormula, k: number(formula.proposedK) })}</span>
      )}
      {formula.stoppedDone && formula.stoppedTotal ? (
        <span>
          {tr("interface.learning_formula_stopped_units", { done: number(formula.stoppedDone), total: number(formula.stoppedTotal) })}
        </span>
      ) : null}
    </>
  );
}

// Whether the next run continues a stopped one (the same dataset size) or, on another size, begins
// a new run from 0.
function ResumeNote({ view, size }: { view: LevelView; size: number | null }) {
  const dataset = view.level.dataset;
  if (view.working || !dataset?.stopped) return null;
  const stoppedSize = dataset.stoppedSize ?? null;
  return (
    <span className="level-resume">
      {size === stoppedSize ? tr("interface.learning_resume_same")
        : tr("interface.learning_resume_other", { dataset: datasetText(view.id, stoppedSize, dataset.total) })}
    </span>
  );
}

// When the level was last built, for how long, on what data, at what cost.
function LastRun({ view, pool }: { view: LevelView; pool: Pool }) {
  const { level } = view;
  return (
    <div className="level-last">
      {view.formula ? <FormulaRun view={view} />
        : byPublication(level.languages).map((group) => <LanguageRuns key={group[0].language} view={view} group={group} />)}
      {level.loop && <LoopFigures loop={level.loop} />}
      {level.studies != null && level.studies.total > 0 && (
        <span>
          {tr("interface.learning_studies_progress", { done: number(level.studies.checked), total: number(level.studies.total) })}
        </span>
      )}
      <ResumeNote view={view} size={nextSize(view, pool.choices)} />
      {level.pairEvidence != null && (
        <span>
          {tr("interface.learning_level_evidence", { kept: number(level.pairEvidence.withArticles), checked: number(level.pairEvidence.checked) })}
          {Object.entries(level.pairEvidence.bySource ?? {}).map(([source, count]) => ` · ${EVIDENCE_SOURCES[source] ?? source}: ${number(count)}`).join("")}
        </span>
      )}
      {level.costEur != null && (
        <span title={tr("interface.learning_level_cost_tooltip")}>
          {tr("interface.learning_level_cost", { amount: euro(level.costEur) })}
        </span>
      )}
      {level.lastRunCostEur != null && <span>{tr("interface.learning_run_cost", { amount: euro(level.lastRunCostEur) })}</span>}
    </div>
  );
}

// What the next run takes: the dataset size and, on the links, what ranks their hypotheses. A level in the
// pool keeps what it was added with.
function NextRun({ view, pool }: { view: LevelView; pool: Pool }) {
  const { dataset } = view.level;
  if (dataset === undefined) return null;
  const locked = view.place > 0 || view.working;
  const size = nextSize(view, pool.choices);
  // A level added on a size the column no longer offers (the total shrank) still shows its size.
  const options = dataset.options.some((option) => option.size === size) ? dataset.options
    : [{ size, seconds: null }, ...dataset.options];
  return (
    <div className="level-next">
      <select aria-label={tr("interface.learning_dataset_label", { level: view.label })} value={size ?? ""} disabled={locked}
        onChange={(event) => pool.choose(view.id, event.target.value === "" ? null : Number(event.target.value))}>
        {options.map((option) => (
          <option key={option.size ?? "all"} value={option.size ?? ""}>{optionText(view.id, option, dataset.total)}</option>
        ))}
      </select>
      {/* The size of the published run, when it is part of the data (plan 2026-12-08, D1). */}
      {!view.formula && dataset.published !== null && (
        <span>{tr("interface.learning_dataset_published", { option: datasetText(view.id, dataset.published, null) })}</span>
      )}
      {view.id === RANKING_LEVEL && (
        <select aria-label={tr("interface.learning_ranking_label", { level: view.label })}
          title={tr("interface.learning_ranking_tooltip")} value={pool.ranking} disabled={locked}
          onChange={(event) => pool.chooseRanking(event.target.value === "adamic_adar" ? "adamic_adar" : "kge")}>
          {(Object.keys(RANKINGS) as Ranking[]).map((name) => <option key={name} value={name}>{tr(RANKINGS[name])}</option>)}
        </select>
      )}
      {STUDY_LEVELS.includes(view.id) && (
        <label className="level-studies" title={tr("interface.learning_studies_tooltip")}>
          <input type="checkbox" checked={pool.studies.includes(view.id)} disabled={locked}
            aria-label={tr("interface.learning_studies_row_label", { level: view.label })}
            onChange={(event) => pool.chooseStudies(view.id, event.target.checked)} />
          {tr("interface.learning_studies_label")}
        </label>
      )}
    </div>
  );
}

// "Add" or "Take out".
function PoolCommand({ view, pool }: { view: LevelView; pool: Pool }) {
  const level = view.label;
  if (view.place > 0) {
    return (
      <button type="button" className="admin-button" disabled={!pool.ready}
        aria-label={tr(view.working ? "interface.learning_pool_remove_running_label" : "interface.learning_pool_remove_label", { level })}
        onClick={() => pool.remove([view.id])}>{tr("interface.learning_pool_remove")}</button>
    );
  }
  return (
    <button type="button" className={`admin-button${toneOf(view) === "old" ? " admin-button-solid" : ""}`}
      disabled={!pool.ready} aria-label={tr("interface.learning_pool_add_label", { level })}
      onClick={() => pool.add([view.id])}>{tr("interface.learning_pool_add")}</button>
  );
}

// The safety lists' product warnings: added to the pool as a job of their own, which the lists'
// row does not show.
function WarningsCommand({ view, pool }: { view: LevelView; pool: Pool }) {
  if (view.id !== SAFETY_LEVEL) return null;
  const added = pool.state?.pool.includes(WARNINGS_JOB) ?? false;
  return (
    <button type="button" className="admin-button admin-button-quiet"
      title={tr(added ? "interface.learning_pool_warnings_added" : "interface.learning_warnings_tooltip")}
      disabled={!pool.ready || added} onClick={() => pool.add([WARNINGS_JOB])}>
      {tr("interface.learning_warnings")}
    </button>
  );
}

const GRAPH_TITLES = {
  facts: { open: "interface.learning_graph_export_tooltip", unpublished: "interface.learning_graph_unpublished" },
  links: { open: "interface.learning_graph_links_export_tooltip", unpublished: "interface.learning_graph_links_unpublished" },
  dreams: { open: "interface.learning_graph_dreams_export_tooltip", unpublished: "interface.learning_graph_dreams_unpublished" },
} as const satisfies Record<GraphLevel, { open: string; unpublished: string }>;

// "Vizualizare graf" of the facts', the links' and the dreams' rows: the published graph shown as a
// picture. It reads only, so it works whatever the pool and the host agent do.
function GraphCommand({ view, onExport }: { view: LevelView; onExport: (level: GraphLevel) => void }) {
  const level = view.id === LEVEL.facts ? "facts" : view.id === LEVEL.links ? "links"
    : view.id === LEVEL.dreams ? "dreams" : null;
  if (level === null) return null;
  const published = view.level.languages.some((item) => item.published !== null);
  return (
    <button type="button" className="admin-button admin-button-quiet" disabled={!published}
      title={tr(GRAPH_TITLES[level][published ? "open" : "unpublished"])}
      onClick={() => onExport(level)}>
      {tr("interface.learning_graph_export")}
    </button>
  );
}

// The warnings' job is in the pool only: it has no row.
const rowViews = (pool: Pool) => pool.levels.filter((view) => view.id !== WARNINGS_JOB);

const modelTitle = (view: LevelView) =>
  (view.formula ? tr("interface.learning_formula_note") : tr("interface.learning_model_tooltip", { model: view.level.model }));
const rowClass = (view: LevelView) => `level level-${toneOf(view)}${view.formula ? " level-formula" : ""}`;

function LevelsTable({ pool, state, onExport }: { pool: Pool; state: LearningState; onExport: (level: GraphLevel) => void }) {
  return (
    <table className="levels">
      <thead>
        <tr>
          <th scope="col">{tr("interface.learning_column_level")}</th>
          <th scope="col">{tr("interface.learning_column_status")}</th>
          <th scope="col">{tr("interface.learning_column_last")}</th>
          <th scope="col">{tr("interface.learning_column_command")}</th>
        </tr>
      </thead>
      <tbody>
        {rowViews(pool).map((view) => (
          <tr key={view.id} className={rowClass(view)}>
            <th scope="row">
              <div className="level-name">
                <LevelMark view={view} />
                <span title={modelTitle(view)}>{view.name}</span>
              </div>
            </th>
            <td><LevelState view={view} pool={pool} state={state} /></td>
            <td><LastRun view={view} pool={pool} /></td>
            <td>
              <div className="level-commands">
                <NextRun view={view} pool={pool} />
                <PoolCommand view={view} pool={pool} />
                <WarningsCommand view={view} pool={pool} />
                <GraphCommand view={view} onExport={onExport} />
              </div>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// The same levels on a narrow screen: one under another, the last run and the choices folded.
function LevelsList({ pool, state, onExport }: { pool: Pool; state: LearningState; onExport: (level: GraphLevel) => void }) {
  return (
    <ul className="levels levels-list">
      {rowViews(pool).map((view) => (
        <li key={view.id} className={rowClass(view)}>
          <LevelMark view={view} />
          <div className="level-body">
            <span className="level-title">{view.name}</span>
            <LevelState view={view} pool={pool} state={state} />
            <details>
              <summary>{tr("interface.learning_details_dataset")}</summary>
              <LastRun view={view} pool={pool} />
              <NextRun view={view} pool={pool} />
              <WarningsCommand view={view} pool={pool} />
              <GraphCommand view={view} onExport={onExport} />
            </details>
          </div>
          <PoolCommand view={view} pool={pool} />
        </li>
      ))}
    </ul>
  );
}

// What changed in the index since the published facts (plan 5.4c), with a warning when its next run
// would withdraw many sources.
function IndexChanges({ state }: { state: LearningState }): ReactNode {
  const changes = state.indexChanges ?? [];
  return (
    <>
      {changes.some((item) => item.new > 0 || item.removed > 0) && (
        <p className="learning-info" role="status">
          {tr("interface.learning_index_changes_title")}:{" "}
          {changes.map((item) => tr("interface.learning_index_changes", {
            language: item.language.toUpperCase(), new: number(item.new), removed: number(item.removed),
          })).join(" · ")}
        </p>
      )}
      {changes.filter((item) => item.needsConfirmation).map((item) => (
        <p key={item.language} className="learning-alert" role="status">
          {tr("interface.learning_removal_warning", {
            count: number(item.removed), percent: item.removedPercent, language: item.language.toUpperCase(),
          })}
        </p>
      ))}
    </>
  );
}

// The administration page's panel of the levels, in the order they run in: the state of each, its
// last run, what its next one takes, and the command that adds it to the pool or takes it out.
export function LevelsPanel({ pool }: { pool: Pool }) {
  const narrow = useNarrow();
  const { state } = pool;
  // The graph's export window: kept here, so it stays when the page turns narrow or wide.
  const [exporting, setExporting] = useState<GraphLevel | null>(null);
  const onExport = (level: GraphLevel) => setExporting(level);
  return (
    <>
      <div className="admin-panel-head">
        <h2>{tr("interface.learning_title")}</h2>
        <p>{tr("interface.learning_intro")}</p>
        {state && <IndexChanges state={state} />}
      </div>
      {state ? narrow ? <LevelsList pool={pool} state={state} onExport={onExport} />
        : <LevelsTable pool={pool} state={state} onExport={onExport} />
        : !pool.error && <span className="loader" aria-hidden="true" />}
      {exporting && <GraphExportDialog level={exporting} onClose={() => setExporting(null)} />}
    </>
  );
}
