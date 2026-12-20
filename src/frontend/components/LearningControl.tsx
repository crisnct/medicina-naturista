import { Fragment, type ReactNode, useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import type {
  LearningDatasetOption, LearningDatasetState, LearningFormulaState, LearningLanguageState, LearningLevelState,
  LearningLevelStatus, LearningLoopState, LearningOutdatedReason, LearningState,
} from "../api/types";
import { useLearning, useLearningShutdown, useRetryLearning, useStartLearning, useStopLearning } from "../hooks/useLearning";
import { locale, tr } from "../lib/texts";
import { AdminCard } from "./AdminCard";
import { type ErrorView, LearningErrorDialog } from "./LearningErrorDialog";

const STATUS_LABELS = {
  not_implemented: "interface.learning_status_not_implemented",
  running: "interface.learning_status_running",
  stopping: "interface.learning_status_stopping",
  paused_for_report: "interface.learning_status_paused_for_report",
  queued: "interface.learning_status_queued",
  published: "interface.learning_status_published",
  partial: "interface.learning_status_partial",
  stopped: "interface.learning_status_stopped",
  failed: "interface.learning_status_failed",
  not_built: "interface.learning_status_not_built",
} as const;
const OUTDATED_LABELS = {
  model: "interface.learning_outdated_model",
  prompt: "interface.learning_outdated_prompt",
  index: "interface.learning_outdated_index",
  consolidation: "interface.learning_outdated_consolidation",
  lower_level: "interface.learning_outdated_lower_level",
} as const;
// What the error window shows for a level's failed run, for the formula's, and for a process that
// failed before it had a run (its exit and its log).
function levelErrorView(level: LearningLevelState): ErrorView {
  return {
    title: tr("interface.learning_error_title", { level: level.level }), error: level.error ?? null,
    code: level.error?.code ?? null, exitCode: null, finishedUtc: null, log: null,
  };
}
function formulaErrorView(formula: LearningFormulaState): ErrorView {
  return {
    title: tr("interface.learning_error_title_formula"), error: formula.error ?? null,
    code: formula.error?.code ?? null, exitCode: null, finishedUtc: null, log: null,
  };
}
function processErrorView(exit: NonNullable<LearningState["lastExit"]>): ErrorView {
  return {
    title: tr("interface.learning_error_title_process"), error: null, code: exit.error ?? null,
    exitCode: exit.exitCode ?? null, finishedUtc: exit.finishedUtc ?? null, log: exit.log ?? null,
  };
}
const LEVEL_NAMES = {
  0: "interface.learning_level_0",
  1: "interface.learning_level_1",
  2: "interface.learning_level_2",
  3: "interface.learning_level_3",
  4: "interface.learning_level_4",
  5: "interface.learning_level_5",
  6: "interface.learning_level_6",
  7: "interface.learning_level_7",
  8: "interface.learning_level_8",
  9: "interface.learning_level_9",
} as const;
const PHASE_LABELS = {
  substances: "interface.learning_phase_substances",
  activities: "interface.learning_phase_activities",
  microbes: "interface.learning_phase_microbes",
  microorganisms: "interface.learning_phase_microorganisms",
  evidence: "interface.learning_phase_evidence",
  condition_substances: "interface.learning_phase_condition_substances",
  // The banner's sentence: a label of its own needs a new text key, which cannot be added while a level runs.
  pubchem: "interface.learning_now_step_pubchem",
  storing: "interface.learning_phase_storing",
  extracting: "interface.learning_phase_extracting",
  embedding: "interface.learning_phase_embedding",
  consolidating: "interface.learning_phase_consolidating",
  preparing: "interface.learning_phase_preparing",
  writing: "interface.learning_phase_writing",
  grouping: "interface.learning_phase_grouping",
  naming: "interface.learning_phase_naming",
  rules: "interface.learning_phase_rules",
  patterns: "interface.learning_phase_patterns",
  discovering: "interface.learning_phase_discovering",
  dreaming: "interface.learning_phase_dreaming",
  generating: "interface.learning_phase_generating",
  deriving: "interface.learning_phase_deriving",
  collecting: "interface.learning_phase_collecting",
  evaluating: "interface.learning_phase_evaluating",
  indexing: "interface.learning_phase_indexing",
  classifying: "interface.learning_phase_classifying",
  scores: "interface.learning_phase_scores",
  safety: "interface.learning_phase_safety",
} as const;
// The search formula's steps count their own units (queries, evaluation steps).
// Level 8 counts products, then, while it asks for their activities, substances.
const PHASE_UNITS = {
  collecting: "interface.learning_units_queries",
  evaluating: "interface.learning_units_steps",
  activities: "interface.learning_units_substances",
} as const;
// The unit a level counts, when it is not fragments.
const LEVEL_UNITS: Partial<Record<number,
  "interface.learning_units_dossiers" | "interface.learning_units_themes" | "interface.learning_units_candidates"
  | "interface.learning_units_files" | "interface.learning_units_requests" | "interface.learning_units_products"
  | "interface.learning_units_substances" | "interface.learning_units_substances_microorganisms">> = {
  0: "interface.learning_units_files",
  1: "interface.learning_units_requests",
  2: "interface.learning_units_requests",
  4: "interface.learning_units_dossiers",
  5: "interface.learning_units_themes",
  6: "interface.learning_units_candidates",
  8: "interface.learning_units_products",
  9: "interface.learning_units_substances_microorganisms",
};
// The steps a level prepares before it counts a unit (level 4: its dossiers' inputs; level 5: the
// grouping into themes), in order, and the unit of the steps that count what they do.
type StepKey =
  | "interface.learning_preparing_facts" | "interface.learning_preparing_conditions"
  | "interface.learning_preparing_products" | "interface.learning_preparing_grouping"
  | "interface.learning_preparing_dossiers" | "interface.learning_preparing_names"
  | "interface.learning_preparing_themes"
  | "interface.learning_preparing_graph" | "interface.learning_preparing_validation"
  | "interface.learning_preparing_evaluation" | "interface.learning_preparing_kge"
  | "interface.learning_preparing_candidates";
type UnitKey =
  | "interface.learning_units_conditions" | "interface.learning_units_products"
  | "interface.learning_units_groupings" | "interface.learning_units_themes"
  | "interface.learning_units_epochs" | "interface.learning_units_candidates" | "interface.learning_units"
  | "interface.learning_units_edges" | "interface.learning_units_hidden_sets"
  | "interface.learning_units_checked" | "interface.learning_units_items";
const PREPARATION_STEPS: Record<number, Record<string, StepKey>> = {
  4: {
    facts: "interface.learning_preparing_facts",
    conditions: "interface.learning_preparing_conditions",
    products: "interface.learning_preparing_products",
    grouping: "interface.learning_preparing_grouping",
  },
  5: {
    dossiers: "interface.learning_preparing_dossiers",
    names: "interface.learning_preparing_names",
    themes: "interface.learning_preparing_themes",
  },
  6: {
    graph: "interface.learning_preparing_graph",
    validation: "interface.learning_preparing_validation",
    evaluation: "interface.learning_preparing_evaluation",
    kge: "interface.learning_preparing_kge",
    candidates: "interface.learning_preparing_candidates",
  },
};
const PREPARATION_UNITS: Record<number, Record<string, UnitKey>> = {
  4: { conditions: "interface.learning_units_conditions", products: "interface.learning_units_products" },
  5: {
    names: "interface.learning_units_conditions",
    themes: "interface.learning_units_groupings",
    fragments: "interface.learning_units_themes",
  },
  // Level 6 counts the fragments read for names, the edges validated, the hidden sets evaluated,
  // the KGE epochs over every seed and what the candidates step checks (its total grows once,
  // after the selection).
  6: {
    graph: "interface.learning_units",
    validation: "interface.learning_units_edges",
    evaluation: "interface.learning_units_hidden_sets",
    kge: "interface.learning_units_epochs",
    candidates: "interface.learning_units_checked",
  },
};
// The later phases that count their work like a step (currentTask keeps them phases).
const COUNTED_PHASE_UNITS: Record<number, Record<string, UnitKey>> = {
  6: { deriving: "interface.learning_units_items" },
};
// A level whose build process exists: it can be stopped, not started.
const WORKING = new Set(["running", "stopping", "paused_for_report"]);
// The search formula's evaluation runs as an internal job number (core.learning.FORMULA_LEVEL),
// higher than every level so it stays last in the queue.
const FORMULA_LEVEL = 10;
// The order the levels run in (core.learning.LEVEL_ORDER): L8 reads only the catalog and runs
// after L2, L9 reads L8 and follows it, though their rows come last.
const LEVEL_ORDER = [0, 1, 2, 8, 9, 3, 4, 5, 6, 7];
// The level that reads the index fragments and extracts the facts (core.learning.FACTS_LEVEL).
const FACTS_LEVEL = 3;
// The unit of each level's dataset sizes; the formula job (10) counts labelled queries.
const DATASET_UNITS = {
  0: "interface.learning_dataset_units_0",
  1: "interface.learning_dataset_units_1",
  2: "interface.learning_dataset_units_2",
  3: "interface.learning_dataset_units_3",
  4: "interface.learning_dataset_units_4",
  5: "interface.learning_dataset_units_5",
  6: "interface.learning_dataset_units_6",
  7: "interface.learning_dataset_units_7",
  8: "interface.learning_dataset_units_8",
  9: "interface.learning_dataset_units_9",
  10: "interface.learning_dataset_units_formula",
} as const;
// The dataset size the admin chose per level (plan 2026-12-08), kept in this browser: {"3": 2000}.
// A level without one runs on all its data.
// v2: the choices saved under the numbers before the renumbering of the levels (plan 2026-11-30) no longer apply.
const DATASET_KEY = "learning.dataset.v2";
type DatasetChoices = Record<number, number>;
// What ranks level 6's new hypotheses (the "all" scope): the KGE trained on the GPU, or Adamic-Adar
// (nothing is trained). The choice of the next start, kept in this browser.
const RANKING_LEVEL = 6;
const RANKING_KEY = "learning.ranking.v1";
type Ranking = "kge" | "adamic_adar";
const RANKINGS = {
  kge: "interface.learning_ranking_kge",
  adamic_adar: "interface.learning_ranking_adamic_adar",
} as const satisfies Record<Ranking, string>;
// Unfinished runs of a language, whose saved progress the next start continues.
const UNFINISHED_RUNS = new Set(["queued", "running", "paused", "stopping", "failed"]);

const number = (value: number) => value.toLocaleString(locale());

// Euro with two decimals; a positive sum under a cent shows as "< 0,01 €" (never as 0).
// The sign stays "€" in both languages (Intl's currency style spells it "EUR" in Romanian); the
// spaces are non-breaking so the amount never splits across lines.
function euro(value: number): string {
  const format = (amount: number) =>
    `${amount.toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 })}\u00a0€`;
  return value > 0 && value < 0.005 ? `<\u00a0${format(0.01)}` : format(value);
}

export function formatEta(seconds: number): string {
  if (seconds < 60) return tr("interface.learning_eta_less_than_minute");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return tr("interface.learning_eta_minutes", { minutes });
  return tr("interface.learning_eta_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

// A finished build's working time, without the "~" of an estimate.
function formatDuration(seconds: number): string {
  if (seconds < 60) return tr("interface.learning_eta_less_than_minute");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return tr("interface.learning_duration_minutes", { minutes });
  return tr("interface.learning_duration_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

function formatDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
}

// "4.416 / 11.930 fragmente" as the count on one line and the unit on the next; both languages
// write the count first, and a text that does not start with it is shown whole.
// The count with its unit ("42 / 43 teme") on one line.
function ProgressUnits({ text }: { text: string }) {
  return <span className="learning-phase learning-units">{text}</span>;
}

function outdatedText(reasons: LearningOutdatedReason[], separator = ", "): string {
  return tr("interface.learning_outdated", { reasons: reasons.map((reason) => tr(OUTDATED_LABELS[reason])).join(separator) });
}

// The short state under "Administration" beside the chat: the level at work and its time left; null
// when nothing runs or waits.
export function learningSummary(state: LearningState | undefined): string | null {
  if (state === undefined) return null;
  const working = state.levels.find((level) => WORKING.has(level.status));
  if (working) {
    const level = working.level;
    if (working.status === "stopping") return tr("interface.learning_summary_stopping", { level });
    if (working.status === "paused_for_report") return tr("interface.learning_summary_paused", { level });
    // The loop of level 7 has no time left to estimate.
    if (working.loop) return tr("interface.learning_summary_loop", { level });
    return working.etaSeconds === null
      ? tr("interface.learning_summary_estimating", { level })
      : tr("interface.learning_summary_running", { level, eta: formatEta(working.etaSeconds) });
  }
  const queued = state.levels.find((level) => level.status === "queued");
  if (queued) return tr("interface.learning_summary_queued", { level: queued.level });
  const formula = state.formula?.status;
  if (formula === "running") return tr("interface.learning_summary_formula_running");
  if (formula === "stopping") return tr("interface.learning_summary_formula_stopping");
  if (formula === "paused_for_report") return tr("interface.learning_summary_formula_paused");
  if (formula === "queued") return tr("interface.learning_summary_formula_queued");
  return null;
}

// The level learning now, as the colour it pulses in and the name beside the title ("L2", "f(x)").
export function learningTone(state: LearningState | undefined): { tone: string; name: string } | null {
  const learning = state?.levels.find((level) => LEARNING.has(level.status));
  if (learning) return { tone: `l${learning.level}`, name: `L${learning.level}` };
  const formula = state?.formula?.status;
  return formula !== undefined && LEARNING.has(formula) ? { tone: "formula", name: "f(x)" } : null;
}

// Whether a level's or the formula's last run failed.
export function learningFailed(state: LearningState | undefined): boolean {
  return state !== undefined
    && (state.levels.some((level) => level.status === "failed") || state.formula?.status === "failed");
}

function readDatasetChoices(): DatasetChoices {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(DATASET_KEY) ?? "{}");
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return {};
    return Object.fromEntries(Object.entries(raw)
      .filter(([level, size]) => /^([3-7]|10)$/.test(level) && Number.isInteger(size) && size > 0)
      .map(([level, size]) => [Number(level), size as number]));
  } catch {
    return {};
  }
}

function useDatasetChoices(): [DatasetChoices, (level: number, size: number | null) => void] {
  const [choices, setChoices] = useState(readDatasetChoices);
  const choose = (level: number, size: number | null) => {
    const next = { ...choices };
    if (size === null) delete next[level];
    else next[level] = size;
    setChoices(next);
    try {
      localStorage.setItem(DATASET_KEY, JSON.stringify(next));
    } catch {
      // A browser that refuses storage keeps the choice for this page.
    }
  };
  return [choices, choose];
}

function useRankingChoice(): [Ranking, (ranking: Ranking) => void] {
  const [ranking, setRanking] = useState<Ranking>(() => {
    try {
      const saved = localStorage.getItem(RANKING_KEY);
      return saved === "adamic_adar" ? saved : "kge";
    } catch {
      return "kge";
    }
  });
  const choose = (next: Ranking) => {
    setRanking(next);
    try {
      localStorage.setItem(RANKING_KEY, next);
    } catch {
      // A browser that refuses storage keeps the choice for this page.
    }
  };
  return [ranking, choose];
}

// The size chosen for a level when the column still offers it; null (all the data) otherwise.
function chosenSize(dataset: LearningDatasetState | undefined, choice: number | undefined): number | null {
  return dataset !== undefined && choice !== undefined && dataset.options.some((option) => option.size === choice)
    ? choice : null;
}

// The sizes a start sends: every level's choice still offered (the server keeps those it starts).
function startSizes(state: LearningState | undefined, choices: DatasetChoices): Record<number, number> {
  const sizes: Record<number, number> = {};
  const datasets: [number, LearningDatasetState | undefined][] = [
    ...(state?.levels ?? []).map((level): [number, LearningDatasetState | undefined] => [level.level, level.dataset]),
    [FORMULA_LEVEL, state?.formula?.dataset],
  ];
  for (const [level, dataset] of datasets) {
    const size = chosenSize(dataset, choices[level]);
    if (size !== null) sizes[level] = size;
  }
  return sizes;
}

// "2.000 fragmente", or "Toate (11.930)" for all the data.
function datasetText(level: number, size: number | null, total: number | null): string {
  if (size === null) {
    return total === null ? tr("interface.learning_dataset_all")
      : tr("interface.learning_dataset_all_total", { total: number(total) });
  }
  return tr(DATASET_UNITS[level as keyof typeof DATASET_UNITS], { count: number(size) });
}

function optionText(level: number, option: LearningDatasetOption, total: number | null): string {
  const text = datasetText(level, option.size, total);
  return option.seconds === null ? text
    : tr("interface.learning_dataset_option_eta", { option: text, eta: formatEta(option.seconds) });
}

interface DatasetProps {
  level: number;
  label: string;
  dataset: LearningDatasetState | undefined;
  choice: number | undefined;
  locked: boolean;
  showPublished: boolean;
  onChoose: (level: number, size: number | null) => void;
}

// The dataset choice: the size the next start of the level runs on. While the level is scheduled it
// shows the size of its job and cannot change; below, the size of the published run when it is
// part of the data (the level is still "published", plan 2026-12-08 D1).
function DatasetChoice({ level, label, dataset, choice, locked, showPublished, onChoose }: DatasetProps) {
  if (dataset === undefined) return <>—</>;
  const value = locked ? dataset.running : chosenSize(dataset, choice);
  // A job on a size the column no longer offers (the total shrank) still shows its size.
  const options = dataset.options.some((option) => option.size === value) ? dataset.options
    : [{ size: value, seconds: null }, ...dataset.options];
  return (
    <>
      <select aria-label={tr("interface.learning_dataset_label", { level: label })} value={value ?? ""}
        disabled={locked} onChange={(event) => onChoose(level, event.target.value === "" ? null : Number(event.target.value))}>
        {options.map((option) => (
          <option key={option.size ?? "all"} value={option.size ?? ""}>{optionText(level, option, dataset.total)}</option>
        ))}
      </select>
      {showPublished && dataset.published !== null && (
        <span className="learning-dataset-published">
          {tr("interface.learning_dataset_published", { option: datasetText(level, dataset.published, null) })}
        </span>
      )}
    </>
  );
}

// The command cell: the dataset choice sits above the command (the table has no dataset column).
function CommandCell({ dataset, children }: { dataset: DatasetProps | null; children: ReactNode }) {
  return (
    <td className="learning-command-cell">
      {dataset && <div className="learning-dataset-inline"><DatasetChoice {...dataset} /></div>}
      {children}
    </td>
  );
}

function commandError(error: unknown): string {
  return error instanceof ApiError && error.code ? error.message : tr("interface.learning_command_failed");
}

function stateError(error: unknown): string {
  return error instanceof ApiError && error.code ? error.message : tr("interface.learning_state_failed");
}

function LanguageLine({ item, level, outdatedShownAbove }: {
  item: LearningLanguageState; level: number; outdatedShownAbove: boolean;
}) {
  const language = item.language.toUpperCase();
  const parts = [
    item.published
      ? tr("interface.learning_language_published", { language, date: formatDate(item.published) })
      : tr("interface.learning_language_not_published", { language }),
  ];
  // How long it learned and on how much data, each on its own line.
  const built: string[] = [];
  if (item.published && item.durationSeconds !== null) {
    built.push(tr("interface.learning_language_duration", { duration: formatDuration(item.durationSeconds) }));
  }
  if (item.published && item.datasetUnits != null) {
    built.push(tr("interface.learning_language_dataset", { dataset: datasetText(level, item.datasetUnits, null) }));
  }
  // A level-2 or level-3 run counts its units only after reading its plans (0 of 0 until then).
  if (item.runStatus && UNFINISHED_RUNS.has(item.runStatus) && item.unitsTotal && item.unitsDone !== null) {
    parts.push(tr(LEVEL_UNITS[level] ?? "interface.learning_units", { done: number(item.unitsDone), total: number(item.unitsTotal) }));
  }
  // The outdated reasons of a published level are already in the line over its languages.
  if (item.outdated.length > 0 && !outdatedShownAbove) parts.push(outdatedText(item.outdated));
  // The publication on the first line; the units and the outdated reasons after the build's lines.
  const [published, ...details] = parts;
  const lines = [...built, ...(details.length > 0 ? [details.join(" · ")] : [])];
  return (
    <li>
      {published}
      {lines.map((line) => <span key={line} className="learning-language-details">{capitalize(line)}</span>)}
    </li>
  );
}

// The phases a level goes through after its preparation steps, in the order its build runs them.
const LATER_PHASES: Record<number, string[]> = {
  0: ["indexing"],
  1: ["classifying", "scores"],
  2: ["safety"],
  3: ["extracting", "embedding", "consolidating"],
  4: ["writing", "embedding"],
  5: ["naming", "rules", "patterns"],
  6: ["generating", "deriving", "embedding"],
  8: ["substances", "activities", "storing"],
  9: ["microbes", "microorganisms", "condition_substances", "evidence", "pubchem", "storing"],
  10: ["collecting", "evaluating"],
};
// The phases in which a level reads its inputs step by step (the steps are reported separately).
const PREPARING = new Set(["preparing", "grouping", "discovering"]);

// A level's tasks in order: its preparation steps ("step:<name>"), then its phases. The vectors'
// final computation is a task of its own, with its own bar.
export function levelTasks(level: number): string[] {
  return [...Object.keys(PREPARATION_STEPS[level] ?? {}).map((step) => `step:${step}`), ...(LATER_PHASES[level] ?? [])];
}

// The task a working level is at, or null when its build has not reported one yet.
export function currentTask(level: Pick<LearningLevelState, "level" | "phase" | "preparation">): string | null {
  // A later phase may count its work like a step (level 6's deriving): it stays that phase.
  if (level.preparation && (LATER_PHASES[level.level] ?? []).includes(level.preparation.step)) {
    return level.preparation.step;
  }
  if (level.preparation) return `step:${level.preparation.step}`;
  if (level.phase && PREPARING.has(level.phase)) {
    const first = Object.keys(PREPARATION_STEPS[level.level] ?? {})[0];
    return first ? `step:${first}` : null;
  }
  return level.phase ?? (level.level === FACTS_LEVEL ? "extracting" : null);
}

const capitalize = (text: string) => text.charAt(0).toLocaleUpperCase(locale()) + text.slice(1);

// The time left of a counted step, from how fast the page has seen it advance (the build reports
// no speed for the steps); null until it advanced for a few seconds.
function useStepEta(key: string, done: number | null, total: number | null): number | null {
  const start = useRef<{ key: string; time: number; done: number } | null>(null);
  if (done === null || total === null) {
    start.current = null;
    return null;
  }
  const now = Date.now();
  if (start.current === null || start.current.key !== key || done < start.current.done) {
    start.current = { key, time: now, done };
    return null;
  }
  const elapsed = (now - start.current.time) / 1000;
  const gained = done - start.current.done;
  if (gained <= 0 || elapsed < 5) return null;
  return Math.round(((total - done) * elapsed) / gained);
}

// A working level's progress: "Task 2/6 - ETA ~25 min" for the whole level, then the bar, the
// description and the time left of the task at hand. A task that cannot be measured shows a moving
// bar and "unknown" instead of a made-up figure.
function LevelProgress({ level }: { level: LearningLevelState }) {
  const tasks = levelTasks(level.level);
  const task = currentTask(level);
  const index = task === null ? -1 : tasks.indexOf(task);
  const isStep = task !== null && task.startsWith("step:");
  const stepName = isStep ? task.slice(5) : null;
  const prep = level.preparation;
  const unit = stepName !== null
    ? (PREPARATION_UNITS[level.level] ?? {})[stepName]
    : task !== null && prep?.step === task ? (COUNTED_PHASE_UNITS[level.level] ?? {})[task] : undefined;
  const stepCounted = !!prep && unit !== undefined
    && prep.done !== null && prep.total !== null && prep.total > 0;
  const unitsCounted = !isStep && level.unitsDone !== null && level.unitsTotal !== null && level.unitsTotal > 0;
  const done = stepCounted ? prep.done : unitsCounted ? level.unitsDone : null;
  const total = stepCounted ? prep.total : unitsCounted ? level.unitsTotal : null;
  const percent = done !== null && total !== null && total > 0 ? Math.min(100, Math.round((done / total) * 100)) : null;
  const stepEta = useStepEta(`${level.level}:${task}:${total}`, stepCounted ? done : null, stepCounted ? total : null);
  const running = level.status === "running";
  const taskEta = !running ? null : stepCounted ? stepEta : unitsCounted ? level.etaSeconds : null;
  const phaseLabel = level.phase && level.phase in PHASE_LABELS
    ? tr(PHASE_LABELS[level.phase as keyof typeof PHASE_LABELS]) : null;
  const description = stepName !== null
    ? tr((PREPARATION_STEPS[level.level] ?? {})[stepName])
    : phaseLabel;
  const unitsText = done !== null && total !== null
    ? tr(stepCounted ? unit : level.phase === "embedding" ? "interface.learning_units_embedding"
      : PHASE_UNITS[level.phase as keyof typeof PHASE_UNITS] ?? LEVEL_UNITS[level.level] ?? "interface.learning_units",
    { done: number(done), total: number(total) })
    : null;
  return (
    <>
      {index >= 0 && (
        <span className="learning-task-line">
          {tr("interface.learning_task_line", { task: index + 1, tasks: tasks.length })}
        </span>
      )}
      {percent !== null ? (
        <span className="learning-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
          <span style={{ width: `${percent}%` }} />
        </span>
      ) : (
        <span className="learning-progress learning-progress-indeterminate" role="progressbar" aria-busy="true">
          <span />
        </span>
      )}
      {description && <span className="learning-phase learning-task-description">{capitalize(description)}</span>}
      {unitsText && <ProgressUnits text={unitsText} />}
      {!(running && taskEta === null) && (
        <span className="learning-phase learning-task-eta">
          {tr("interface.learning_subtask_eta", { eta: running && taskEta !== null ? formatEta(taskEta) : "—" })}
        </span>
      )}
    </>
  );
}

function LevelRow({ level, state, busy, choice, onChoose, ranking, onRanking, onStart, onStop, onWarnings, onShowError }: {
  level: LearningLevelState;
  state: LearningState;
  busy: boolean;
  choice: number | undefined;
  onChoose: (level: number, size: number | null) => void;
  ranking: Ranking;
  onRanking: (ranking: Ranking) => void;
  onStart: (level: number) => void;
  onStop: (level: number) => void;
  onWarnings: () => void;
  onShowError: (view: ErrorView) => void;
}) {
  const working = WORKING.has(level.status);
  const canCommand = state.agentAvailable && !busy;
  let command;
  if (!level.implemented) {
    command = (
      <button type="button" className="learning-command" disabled>
        <CommandIcon kind="play" />{tr("interface.learning_start")}
      </button>
    );
  } else if (working) {
    command = (
      <button type="button" className="learning-command learning-command-stop"
        disabled={!canCommand || level.status === "stopping"} onClick={() => onStop(level.level)}>
        <CommandIcon kind="pause" />{tr("interface.learning_stop")}
      </button>
    );
  } else if (level.status === "queued") {
    command = (
      <button type="button" className="learning-command" disabled={!canCommand} onClick={() => onStop(level.level)}>
        {tr("interface.learning_cancel")}
      </button>
    );
  } else {
    command = (
      <button type="button" className="learning-command learning-command-start"
        disabled={!canCommand || state.indexMaintenance || state.externalBuild} onClick={() => onStart(level.level)}>
        <CommandIcon kind="play" />{tr("interface.learning_start")}
      </button>
    );
  }
  const dataset: DatasetProps | null = level.implemented ? {
    level: level.level, label: `L${level.level}`, dataset: level.dataset, choice,
    locked: working || level.status === "queued", showPublished: true, onChoose,
  } : null;
  const statusLabel = (
    <span className={`learning-status learning-status-${level.status}${
      level.status === "published" && level.outdated.length > 0 ? " learning-status-outdated" : ""}`}>
      {/* "Stopped, progress saved" wraps after the comma: its last two words stay together. */}
      {level.status === "stopped"
        ? tr(STATUS_LABELS[level.status]).replace(/ (?=[^ ]*$)/, "\u00a0")
        : tr(STATUS_LABELS[level.status])}
    </span>
  );
  return (
    <tr className={`learning-level-${level.level}${level.implemented ? "" : " learning-row-disabled"}${
      LEARNING.has(level.status) ? " learning-row-active" : ""}`}>
      <th scope="row" className="learning-level-cell" title={tr("interface.learning_model_tooltip", { model: level.model })}>
        {/* The long "stopped, progress saved" label goes under the name; the short ones beside the number. */}
        <span className="learning-level-head">
          <span className="learning-level">L{level.level}</span>
          {level.status !== "stopped" && statusLabel}
        </span>
        <span className="learning-level-name">{tr(LEVEL_NAMES[level.level as keyof typeof LEVEL_NAMES])}</span>
        {level.costEur != null && (
          <span className="learning-level-cost" title={tr("interface.learning_level_cost_tooltip")}>
            {tr("interface.learning_level_cost", { amount: euro(level.costEur) })}
          </span>
        )}
        {level.pairEvidence != null && (
          <span className="learning-level-cost">
            {tr("interface.learning_level_evidence", { kept: level.pairEvidence.withArticles, checked: level.pairEvidence.checked })}
          </span>
        )}
        {level.status === "stopped" && <span className="learning-level-below">{statusLabel}</span>}
      </th>
      <td>
        {level.outdated.length > 0 && level.status === "published" && (
          // Each reason after the first on its own line (the line breaks show through pre-line).
          <span className="learning-outdated">{outdatedText(level.outdated, ",\n")}</span>
        )}
        {level.status === "failed" && level.error && (
          <button type="button" className="learning-error-button"
            onClick={() => onShowError(levelErrorView(level))}>{tr("interface.learning_error_details")}</button>
        )}
        {level.level === 0 && <PendingSources sources={state.pendingSources} />}
        {level.implemented && (
          <ul className="learning-languages">
            {level.languages.map((item) => (
              <LanguageLine key={item.language} item={item} level={level.level}
                outdatedShownAbove={level.status === "published" && level.outdated.length > 0} />
            ))}
          </ul>
        )}
        {(level.status === "stopped" || level.status === "failed") && (
          <ResumeNote level={level.level} dataset={level.dataset} choice={choice} />
        )}
        {/* Level 6: the path of the evaluation report of the finished run, to review. */}
        {level.evaluationFile != null && !working && (
          <span className="learning-language-details" style={{ overflowWrap: "anywhere" }}>
            {level.evaluationFile}
          </span>
        )}
        {level.lastRunCostEur != null && (
          <span className="learning-run-cost">
            {tr("interface.learning_run_cost", { amount: euro(level.lastRunCostEur) })}
          </span>
        )}
      </td>
      <td>
        {working ? (
          <>
            <LevelProgress level={level} />
            {level.details && (
              <ul className="learning-details">
                {level.details.ambiguous !== undefined && (
                  <li>{tr("interface.learning_detail_ambiguous", { count: number(level.details.ambiguous) })}</li>
                )}
              </ul>
            )}
            {level.embedRequests && (
              <span className="learning-phase learning-generation">
                {level.embedRequests.tokensPerSecond === null
                  ? tr("interface.learning_generation_measuring")
                  : tr("interface.learning_generation", { speed: number(Math.round(level.embedRequests.tokensPerSecond)) })}
              </span>
            )}
            {level.embedRequests && (
              <span className="learning-phase learning-generation">
                {/* The text also carries the waiting requests, which the table does not show. */}
                {tr("interface.learning_embed_requests", {
                  running: number(level.embedRequests.running),
                  waiting: number(level.embedRequests.waiting),
                }).split(", ")[0]}
              </span>
            )}
            {level.generation && (
              <>
                <span className="learning-phase learning-generation">
                  {level.generation.tokensPerSecond === null
                    ? tr("interface.learning_generation_measuring")
                    : tr("interface.learning_generation", { speed: number(Math.round(level.generation.tokensPerSecond)) })}
                </span>
                <span className="learning-phase learning-generation">
                  {tr("interface.learning_active_requests", { requests: number(level.generation.activeRequests) })}
                </span>
              </>
            )}
          </>
        ) : level.loop ? null : "—"}
        {level.loop && <LoopFigures loop={level.loop} />}
      </td>
      <CommandCell dataset={dataset}>
        {level.level === RANKING_LEVEL && level.implemented && (
          <div className="learning-dataset-inline">
            <select aria-label={tr("interface.learning_ranking_label", { level: `L${level.level}` })}
              title={tr("interface.learning_ranking_tooltip")} value={ranking}
              disabled={working || level.status === "queued"}
              onChange={(event) => onRanking(event.target.value === "adamic_adar" ? "adamic_adar" : "kge")}>
              {(Object.keys(RANKINGS) as Ranking[]).map((name) => (
                <option key={name} value={name}>{tr(RANKINGS[name])}</option>
              ))}
            </select>
          </div>
        )}
        {command}
        {level.level === 2 && !working && level.status !== "queued" && (
          <button type="button" className="learning-command learning-command-warnings" title={tr("interface.learning_warnings_tooltip")}
            disabled={!canCommand || state.indexMaintenance || state.externalBuild} onClick={onWarnings}>
            {tr("interface.learning_warnings")}
          </button>
        )}
      </CommandCell>
    </tr>
  );
}

// The documents that wait for a reindexing (plan 2026-12-14, D5), under level 0's status whatever it
// is. The list opens on hover, on focus and on a click or a tap, one document a line.
function PendingSources({ sources }: { sources: LearningState["pendingSources"] }) {
  const [open, setOpen] = useState(false);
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
      <button type="button" className="learning-pending-button" aria-expanded={open} aria-controls="learning-pending-list"
        onClick={() => setOpen((value) => !value)}>
        {tr("interface.learning_pending_sources", { sources: parts })}
      </button>
      <div id="learning-pending-list" className="learning-pending-list" tabIndex={0} role="group"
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

// The loop of level 7 has no time left: its newest run's figures instead (plan 2026-12-08, 6).
function LoopFigures({ loop }: { loop: LearningLoopState }) {
  return (
    <>
      <span className="learning-phase learning-loop">
        {tr("interface.learning_loop_started", {
          started: loop.startedUtc ? formatDate(loop.startedUtc) : "—",
          epoch: number(loop.epoch),
          iterations: number(loop.iterations),
        })}
      </span>
      <span className="learning-phase learning-loop">
        {tr("interface.learning_loop_figures", {
          population: number(loop.population),
          written: number(loop.written),
          per_hour: loop.newPerHour === null ? "—" : number(Math.round(loop.newPerHour)),
        })}
      </span>
      {loop.plausibleShare !== null && (
        <span className="learning-phase learning-loop">
          {tr("interface.learning_loop_plausible", {
            share: number(Math.round(loop.plausibleShare * 100)),
            strategy: loop.bestStrategy ?? "—",
          })}
        </span>
      )}
    </>
  );
}

// The formula's job states as the levels' statuses, so its progress is drawn like a level's.
const FORMULA_STATUS: Record<LearningFormulaState["status"], LearningLevelStatus> = {
  running: "running",
  stopping: "stopping",
  paused_for_report: "paused_for_report",
  queued: "queued",
  stopped: "stopped",
  failed: "failed",
  evaluated: "published",
  not_evaluated: "not_built",
};

function formulaAsLevel(formula: LearningFormulaState): LearningLevelState {
  return {
    level: FORMULA_LEVEL,
    implemented: true,
    model: "",
    status: FORMULA_STATUS[formula.status],
    phase: formula.phase,
    unitsDone: formula.unitsDone,
    unitsTotal: formula.unitsTotal,
    etaSeconds: formula.etaSeconds,
    outdated: [],
    languages: [],
  };
}

// The search formula's evaluation (plan 8.5): not a level of knowledge, so it has its own row with
// the last evaluation and its result.
function FormulaRow({ formula, state, busy, choice, onChoose, onStart, onStop, onShowError }: {
  formula: LearningFormulaState;
  state: LearningState;
  busy: boolean;
  choice: number | undefined;
  onChoose: (level: number, size: number | null) => void;
  onStart: (level: number) => void;
  onStop: (level: number) => void;
  onShowError: (view: ErrorView) => void;
}) {
  const working = WORKING.has(formula.status);
  const canCommand = state.agentAvailable && !busy;
  let command;
  if (working) {
    command = (
      <button type="button" className="learning-command learning-command-stop"
        disabled={!canCommand || formula.status === "stopping"} onClick={() => onStop(FORMULA_LEVEL)}>
        <CommandIcon kind="pause" />{tr("interface.learning_stop")}
      </button>
    );
  } else if (formula.status === "queued") {
    command = (
      <button type="button" className="learning-command" disabled={!canCommand} onClick={() => onStop(FORMULA_LEVEL)}>
        {tr("interface.learning_cancel")}
      </button>
    );
  } else {
    command = (
      <button type="button" className="learning-command learning-command-start"
        disabled={!canCommand || state.indexMaintenance || state.externalBuild} onClick={() => onStart(FORMULA_LEVEL)}>
        <CommandIcon kind="play" />{tr("interface.learning_start")}
      </button>
    );
  }
  const evaluated = formula.evaluatedUtc !== null;
  const details: string[] = [];
  if (evaluated) {
    details.push(formatDate(formula.evaluatedUtc ?? ""));
    if (formula.durationSeconds !== null) {
      details.push(tr("interface.learning_language_duration", { duration: formatDuration(formula.durationSeconds) }));
    }
    // An evaluation on part of the labelled queries says on how many.
    const dataset = formula.dataset;
    if (dataset && dataset.published !== null && dataset.total !== null) {
      details.push(tr("interface.learning_formula_queries", {
        queries: number(dataset.published), total: number(dataset.total),
      }));
    }
    if (formula.outcome === "not_better") details.push(tr("interface.learning_formula_outcome_not_better"));
  }
  const dataset: DatasetProps = {
    level: FORMULA_LEVEL, label: "f(x)", dataset: formula.dataset, choice,
    locked: working || formula.status === "queued", showPublished: false, onChoose,
  };
  const label = working || formula.status === "queued" || formula.status === "stopped" || formula.status === "failed"
    ? tr(STATUS_LABELS[FORMULA_STATUS[formula.status]])
    : tr(evaluated ? "interface.learning_formula_evaluated" : "interface.learning_formula_not_evaluated");
  const statusLabel = (
    <span className={`learning-status learning-status-${FORMULA_STATUS[formula.status]}${
      evaluated && !working && formula.status !== "stopped" ? " learning-status-published" : ""}`}>
      {formula.status === "stopped" ? label.replace(/ (?=[^ ]*$)/, "\u00a0") : label}
    </span>
  );
  return (
    <tr className={`learning-level-formula${formula.status === "running" || formula.status === "stopping" ? " learning-row-active" : ""}`}>
      <th scope="row" className="learning-level-cell">
        <span className="learning-level-head">
          <span className="learning-level">f(x)</span>
          {formula.status !== "stopped" && statusLabel}
        </span>
        <span className="learning-level-name">{tr("interface.learning_formula_title")}</span>
        {formula.status === "stopped" && <span className="learning-level-below">{statusLabel}</span>}
      </th>
      <td>
        {formula.status === "failed" && formula.error && (
          <button type="button" className="learning-error-button"
            onClick={() => onShowError(formulaErrorView(formula))}>{tr("interface.learning_error_details")}</button>
        )}
        <ul className="learning-languages">
          <li>
            {tr("interface.learning_formula_note")}
            {details.length > 0 && <span className="learning-language-details">{capitalize(details.join(" · "))}</span>}
            {formula.proposedFormula && formula.proposedK != null && (
              <span className="learning-language-details learning-formula-proposed">
                {tr("interface.learning_formula_proposed", { formula: formula.proposedFormula, k: number(formula.proposedK) })}
              </span>
            )}
            {formula.status === "stopped" && formula.stoppedDone && formula.stoppedTotal ? (
              <span className="learning-language-details">
                {tr("interface.learning_formula_stopped_units", {
                  done: number(formula.stoppedDone), total: number(formula.stoppedTotal),
                })}
              </span>
            ) : null}
          </li>
        </ul>
        {formula.status === "stopped" && <ResumeNote level={FORMULA_LEVEL} dataset={formula.dataset} choice={choice} />}
      </td>
      <td>{working ? <LevelProgress level={formulaAsLevel(formula)} /> : "—"}</td>
      <CommandCell dataset={dataset}>{command}</CommandCell>
    </tr>
  );
}

const shutdownClock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

// The administration page's card of the multilevel learning: the levels' state and their commands.
export function LearningPanel() {
  const query = useLearning(true);
  const state = query.data;
  const error = query.error;
  const start = useStartLearning();
  const stop = useStopLearning();
  const retry = useRetryLearning();
  const shutdown = useLearningShutdown();
  const [stopRequested, setStopRequested] = useState(false);
  // "Shut the computer down when the learning ends": what the admin ticked while nothing runs; it goes
  // with every start. While a level runs or the countdown counts down, the agent holds the value.
  const [shutdownTicked, setShutdownTicked] = useState(false);
  useFinishedChime(state);
  // The error window of a failed run (plan 2026-11-30, 5.2): it opens by itself once, when a level
  // goes to "failed" while the page is open, and again from the row's "Error details".
  const [errorView, setErrorView] = useState<ErrorView | null>(null);
  const seenStatuses = useRef<Map<string, string> | null>(null);
  // A start whose lower level is unpublished, or that would withdraw the sources of over a fifth of
  // L3's fragments, asks first; the server's message holds the question, and the answer is sent
  // with the consents already given.
  const [confirm, setConfirm] = useState<{
    level: number | null; message: string; kind: "lower" | "removal"; includeLower: boolean; confirmRemoval: boolean;
  } | null>(null);

  const [choices, choose] = useDatasetChoices();
  const [ranking, chooseRanking] = useRankingChoice();
  const busy = start.isPending || stop.isPending || retry.isPending || shutdown.isPending;
  const startLevel = (level: number | null, includeLower = false, confirmRemoval = false, caution = false) => {
    setConfirm(null);
    stop.reset();
    start.mutate({ level, includeLower, confirmRemoval, sizes: startSizes(state, choices), caution, shutdown: shutdownTicked, ranking }, {
      onSuccess: () => setStopRequested(false),
      onError: (failure) => {
        if (!(failure instanceof ApiError)) return;
        const kind = failure.code === "KNOWLEDGE_LOWER_LEVEL_REQUIRED" && level !== null ? "lower"
          : failure.code === "KNOWLEDGE_REMOVAL_CONFIRMATION_REQUIRED" ? "removal" : null;
        if (kind) {
          start.reset();
          setConfirm({ level, message: failure.message, kind, includeLower, confirmRemoval });
        }
      },
    });
  };
  const stopLevel = (level: number | null) => {
    setConfirm(null);
    start.reset();
    stop.mutate(level, { onSuccess: () => setStopRequested(true) });
  };

  useEffect(() => {
    if (!state) return;
    const current = new Map<string, string>(state.levels.map((item) => [`L${item.level}`, item.status]));
    if (state.formula) current.set("f", state.formula.status);
    const previous = seenStatuses.current;
    seenStatuses.current = current;
    if (previous === null) return;
    const failed = state.levels.find((item) => item.status === "failed" && previous.get(`L${item.level}`) !== "failed" && item.error);
    if (failed) setErrorView(levelErrorView(failed));
    else if (state.formula?.status === "failed" && previous.get("f") !== "failed" && state.formula.error) {
      setErrorView(formulaErrorView(state.formula));
    }
  }, [state]);

  const levels = state?.levels ?? [];
  const formulaStatus = state?.formula?.status;
  const working = levels.some((level) => WORKING.has(level.status) || level.status === "queued")
    || (formulaStatus !== undefined && (WORKING.has(formulaStatus) || formulaStatus === "queued"));
  // "Continue with the next levels": the implemented levels after the one learning now go into the
  // agent's queue (a start of the last, the ones between it and the running level included),
  // which starts each after the one before it finishes and drops them when it fails or is stopped.
  // Checked while a level after the learning one is queued; unchecking takes them off the queue
  // and leaves the running level alone. "After" is a level's place in the order the levels run in
  // (LEVEL_ORDER: L8 runs after L2), not its number or its row.
  const learningLevel = levels.find((level) => level.status === "running" || level.status === "paused_for_report");
  const nextLevels = learningLevel === undefined ? []
    : LEVEL_ORDER.slice(LEVEL_ORDER.indexOf(learningLevel.level) + 1)
      .filter((next) => levels.some((level) => level.level === next && level.implemented));
  const continueAvailable = nextLevels.length > 0 && !!state?.agentAvailable && !state.indexMaintenance && !state.externalBuild;
  const continueChecked = learningLevel !== undefined
    && (state?.queue ?? []).some((queued) => nextLevels.includes(queued));
  // The shutdown box counts only when the last level of the chain ends (finished or failed; the admin's
  // stop of the running level drops it): with "continue" ticked the shutdown waits for the last level.
  // The agent holds the value while a level runs or the countdown counts down.
  const shutdownHeld = working || (state?.shutdownSeconds ?? null) !== null;
  const shutdownAgent = state?.shutdown ?? false;
  useEffect(() => {
    if (shutdownHeld) setShutdownTicked(shutdownAgent);
  }, [shutdownHeld, shutdownAgent]);
  const toggleShutdown = (checked: boolean) => {
    setShutdownTicked(checked);
    if (shutdownHeld) shutdown.mutate(checked);
  };
  const toggleContinue = (checked: boolean) => {
    if (learningLevel === undefined || nextLevels.length === 0) return;
    setConfirm(null);
    if (checked) {
      stop.reset();
      start.mutate({
        level: nextLevels[nextLevels.length - 1], includeLower: true, confirmRemoval: false, sizes: startSizes(state, choices),
        shutdown: shutdownTicked, ranking,
      });
    } else {
      start.reset();
      stop.mutate(nextLevels[0]);
    }
  };
  // The title row takes the colour of the level learning now and pulses with it.
  const activeLevel = levels.find((level) => WORKING.has(level.status));
  const headerTone = activeLevel !== undefined ? `l${activeLevel.level}`
    : formulaStatus !== undefined && WORKING.has(formulaStatus) ? "formula" : null;
  // The title names the level learning now: "Învățare multinivel - L2".
  const workingName = activeLevel !== undefined ? `L${activeLevel.level}` : headerTone === "formula" ? "f(x)" : null;
  // The "continue with the next levels" checkbox: in the levels' table, above the line before level 8.
  const continueControl = (
    <div className="learning-actions learning-continue-row">
      <label className="learning-continue"
        title={continueAvailable ? undefined : tr("interface.learning_continue_next_unavailable")}>
        <input type="checkbox" checked={continueChecked} disabled={busy || !continueAvailable}
          onChange={(event) => toggleContinue(event.target.checked)} />
        {tr("interface.learning_continue_next")}
      </label>
      <label className="learning-continue" title={tr("interface.learning_shutdown_tooltip")}>
        <input type="checkbox" checked={shutdownTicked} disabled={busy || !state?.agentAvailable}
          onChange={(event) => toggleShutdown(event.target.checked)} />
        {tr("interface.learning_shutdown")}
      </label>
    </div>
  );
  const failedExit = state?.lastExit?.outcome === "failed" ? state.lastExit : null;
  const commandFailure = start.error ?? stop.error ?? retry.error;
  // A level-4 run waiting for GPU memory before its KGE training (Ollama already stopped): the admin
  // frees the GPU and retries, or gives up (the level's stop).
  const memoryLevel = levels.find((level) => level.kgeMemory);
  const memory = memoryLevel?.kgeMemory ?? null;
  const changes = state?.indexChanges ?? [];
  const changed = changes.some((item) => item.new > 0 || item.removed > 0);

  return (
    <AdminCard className="admin-learning" tone={headerTone}
      title={`${tr("interface.learning_title")}${workingName ? ` - ${workingName}` : ""}`}>
      {state === undefined ? (
        error ? <p className="learning-alert" role="alert">{stateError(error)}</p>
          : <span className="loader" aria-hidden="true" />
      ) : (
        <>
          <div className="learning-scroll">
          {!state.agentAvailable && <p className="learning-alert" role="status">{tr("interface.learning_agent_unavailable")}</p>}
          {state.indexMaintenance && <p className="learning-alert" role="status">{tr("interface.learning_index_maintenance")}</p>}
          {state.externalBuild && <p className="learning-alert" role="status">{tr("interface.learning_external_build")}</p>}
          {state.pausedForReport && <p className="learning-info" role="status">{tr("interface.learning_paused_for_report")}</p>}
          {state.shutdownSeconds !== null && (
            <p className="learning-alert" role="alert">
              {tr("interface.learning_shutdown_soon", { time: shutdownClock(state.shutdownSeconds) })}
            </p>
          )}
          {failedExit && !working && (
            <p className="learning-alert" role="status">
              {failedExit.level === FORMULA_LEVEL
                ? tr("interface.learning_last_failed_formula", {
                  error: failedExit.error ?? tr("interface.learning_last_failed_unknown"),
                })
                : failedExit.error === "KNOWLEDGE_HERB_RANKINGS_UNAVAILABLE"
                ? tr("interface.learning_failed_herb_rankings", { level: failedExit.level ?? "?" })
                : failedExit.error === "KNOWLEDGE_KGE_UNAVAILABLE"
                ? tr("interface.learning_failed_kge_unavailable")
                : failedExit.error === "KNOWLEDGE_KGE_MEMORY_INSUFFICIENT"
                ? tr("interface.learning_failed_kge_memory")
                : tr("interface.learning_last_failed", {
                  level: failedExit.level ?? "?",
                  error: failedExit.error ?? tr("interface.learning_last_failed_unknown"),
                })}
              {failedExit.log && (
                <button type="button" className="learning-error-button"
                  onClick={() => setErrorView(processErrorView(failedExit))}>{tr("interface.learning_error_details")}</button>
              )}
            </p>
          )}
          {changed && (
            <div className="learning-info learning-changes" role="status">
              <span>{tr("interface.learning_index_changes_title")}: </span>
              {changes.map((item) => tr("interface.learning_index_changes", {
                language: item.language.toUpperCase(), new: number(item.new), removed: number(item.removed),
              })).join(" · ")}
            </div>
          )}
          {changes.filter((item) => item.needsConfirmation).map((item) => (
            <p key={item.language} className="learning-alert" role="status">
              {tr("interface.learning_removal_warning", {
                count: number(item.removed), percent: item.removedPercent, language: item.language.toUpperCase(),
              })}
            </p>
          ))}
          <div className="learning-table-wrap">
            <table className="learning-table learning-table-levels">
              <thead>
                <tr>
                  <th scope="col">{tr("interface.learning_column_level")}</th>
                  <th scope="col">{tr("interface.learning_column_status")}</th>
                  <th scope="col" className="learning-progress-column">{tr("interface.learning_column_progress")}</th>
                  <th scope="col">{tr("interface.learning_column_command")}</th>
                </tr>
              </thead>
              <tbody>
                {levels.map((level) => (
                  <Fragment key={level.level}>
                    {level.level === 8 && (
                      <tr className="learning-continue-table-row">
                        <td colSpan={4}>{continueControl}</td>
                      </tr>
                    )}
                    {level.level === 8 && (
                      <tr className="learning-separator" aria-hidden="true">
                        <td colSpan={4}><div className="learning-separator-line" /></td>
                      </tr>
                    )}
                    <LevelRow level={level} state={state} busy={busy}
                      choice={choices[level.level]} onChoose={choose}
                      ranking={ranking} onRanking={chooseRanking}
                      onStart={(value) => startLevel(value)} onStop={stopLevel}
                      onWarnings={() => startLevel(2, false, false, true)} onShowError={setErrorView} />
                  </Fragment>
                ))}
                {state.formula && (
                  <FormulaRow formula={state.formula} state={state} busy={busy}
                    choice={choices[FORMULA_LEVEL]} onChoose={choose}
                    onStart={(value) => startLevel(value)} onStop={stopLevel} onShowError={setErrorView} />
                )}
              </tbody>
            </table>
          </div>
          </div>
          {!levels.some((level) => level.level === 8) && continueControl}
          <div className="learning-footer">
          {(stopRequested || levels.some((level) => level.status === "stopping")) && (
            <p className="learning-info" role="status">{tr("interface.learning_stop_note")}</p>
          )}
          {memoryLevel && memory && (
            <div className="learning-confirm" role="alertdialog" aria-label={tr("interface.learning_kge_memory_title")}>
              <p><strong>{tr("interface.learning_kge_memory_title")}</strong></p>
              <p>{tr("interface.learning_kge_memory_body")}</p>
              <ul>
                <li>{tr("interface.learning_kge_memory_vram", {
                  available: memory.vramFreeGb.toLocaleString(locale()),
                  needed: memory.vramNeededGb.toLocaleString(locale()),
                })}</li>
                {memory.ramAvailableGb !== null && (
                  <li>{tr("interface.learning_kge_memory_ram", { available: memory.ramAvailableGb.toLocaleString(locale()) })}</li>
                )}
              </ul>
              <div className="learning-actions">
                <button type="button" className="first-visit-confirm learning-primary" disabled={busy}
                  onClick={() => { stop.reset(); retry.mutate(); }}>
                  {tr("interface.learning_kge_memory_retry")}
                </button>
                <button type="button" className="secondary-button" disabled={busy}
                  onClick={() => stopLevel(memoryLevel.level)}>
                  {tr("interface.learning_kge_memory_give_up")}
                </button>
              </div>
            </div>
          )}
          {confirm && (
            <div className="learning-confirm" role="alertdialog" aria-label={confirm.message}>
              <p>{confirm.message}</p>
              <div className="learning-actions">
                <button type="button" className="first-visit-confirm learning-primary" disabled={busy}
                  onClick={() => startLevel(confirm.level, confirm.includeLower || confirm.kind === "lower",
                    confirm.confirmRemoval || confirm.kind === "removal")}>
                  {tr(confirm.kind === "lower" ? "interface.learning_confirm_yes" : "interface.learning_confirm_removal")}
                </button>
                <button type="button" className="secondary-button" onClick={() => setConfirm(null)}>
                  {tr("interface.learning_confirm_no")}
                </button>
              </div>
            </div>
          )}
          {commandFailure && <p className="learning-alert" role="alert">{commandError(commandFailure)}</p>}
          </div>
        </>
      )}
      {errorView && <LearningErrorDialog view={errorView} onClose={() => setErrorView(null)} />}
    </AdminCard>
  );
}

// Under a stopped level: whether its start continues the stopped run (the same dataset size) or,
// on another size, begins a new run from 0.
function ResumeNote({ level, dataset, choice }: {
  level: number; dataset: LearningDatasetState | undefined; choice: number | undefined;
}) {
  if (!dataset?.stopped) return null;
  const stoppedSize = dataset.stoppedSize ?? null;
  return (
    <p className="learning-resume">
      {chosenSize(dataset, choice) === stoppedSize ? tr("interface.learning_resume_same")
        : tr("interface.learning_resume_other", { dataset: datasetText(level, stoppedSize, dataset.total) })}
    </p>
  );
}

// The command buttons' icon: play on a stopped level, pause on one that learns now, and a red
// square on the button that stops everything.
export function CommandIcon({ kind }: { kind: "play" | "pause" | "stop" }) {
  return (
    <svg className={`learning-command-icon learning-command-icon-${kind}`} viewBox="0 0 12 12" width="12" height="12"
      aria-hidden="true" focusable="false">
      {kind === "play" ? <path d="M3 1.5v9l7.5-4.5z" fill="currentColor" />
        : kind === "pause" ? <path d="M2.5 1.5h2.5v9H2.5zM7 1.5h2.5v9H7z" fill="currentColor" />
        : <rect x="1.5" y="1.5" width="9" height="9" rx="1" fill="currentColor" />}
    </svg>
  );
}

// Statuses in which a level is learning right now; its title then pulses in that level's colour.
const LEARNING = new Set(["running", "stopping"]);
// Statuses a level reaches when its learning finished (every language, or only some of them).
const FINISHED = new Set(["published", "partial"]);

// Two short rising notes, made in the browser (no audio file). A browser plays it only after the
// page had a click or a key press; before that it stays silent instead of failing.
function playFinishedChime(): void {
  const Context = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Context) return;
  const context = new Context();
  void context.resume().catch(() => undefined);
  const start = context.currentTime;
  [[880, 0], [1318.5, 0.18]].forEach(([frequency, offset]) => {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = "sine";
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, start + offset);
    gain.gain.exponentialRampToValueAtTime(0.25, start + offset + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + offset + 0.45);
    oscillator.connect(gain).connect(context.destination);
    oscillator.start(start + offset);
    oscillator.stop(start + offset + 0.5);
  });
  window.setTimeout(() => void context.close().catch(() => undefined), 1000);
}

// Plays the chime once when a level seen learning is seen finished (not on a stop or a failure).
// `muted` is asked at that moment: the chat's page stays silent while the administration page is open.
export function useFinishedChime(state: LearningState | undefined, muted?: () => Promise<boolean>): void {
  const previous = useRef(new Map<number, string>());
  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  useEffect(() => {
    if (state === undefined) return;
    const finished = state.levels.some(
      (level) => FINISHED.has(level.status) && LEARNING.has(previous.current.get(level.level) ?? ""),
    );
    previous.current = new Map(state.levels.map((level) => [level.level, level.status]));
    if (!finished) return;
    if (mutedRef.current === undefined) playFinishedChime();
    else void mutedRef.current().then((silent) => { if (!silent) playFinishedChime(); });
  }, [state]);
}
