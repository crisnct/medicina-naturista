import { useEffect, useRef, useState } from "react";
import { ApiError } from "../api/client";
import type {
  LearningDatasetOption, LearningDatasetState, LearningFormulaState, LearningLevelState, LearningLevelStatus,
  LearningOutdatedReason, LearningState, LearningWarningsState,
} from "../api/types";
import { FORMULA_LEVEL, isJob, type JobName, LEVEL, LOOP_LEVEL, WARNINGS_JOB } from "../lib/levels";
import { locale, tr } from "../lib/texts";
import type { ErrorView } from "./LearningErrorDialog";

export { FORMULA_LEVEL, LOOP_LEVEL };

// What the administration page's pool (LearningPool) and levels (LearningLevels) and the chat's
// Administration section share: the levels' names, states, dataset sizes and progress.

export const STATUS_LABELS = {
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
  catalog: "interface.learning_outdated_catalog",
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
  studies: "interface.learning_phase_studies",
  confirming: "interface.learning_phase_confirming",
  collecting: "interface.learning_phase_collecting",
  evaluating: "interface.learning_phase_evaluating",
  indexing: "interface.learning_phase_indexing",
  classifying: "interface.learning_phase_classifying",
  scores: "interface.learning_phase_scores",
  safety: "interface.learning_phase_safety",
} as const;
// The search formula's steps count their own units (queries, evaluation steps).
// The substances count products, then, while they ask for their activities, substances.
const PHASE_UNITS = {
  collecting: "interface.learning_units_queries",
  evaluating: "interface.learning_units_steps",
  activities: "interface.learning_units_substances",
  studies: "interface.learning_units_hypotheses",
  confirming: "interface.learning_units_studies",
} as const;
// The unit a level counts, when it is not fragments.
const LEVEL_UNITS: Partial<Record<JobName,
  "interface.learning_units_dossiers" | "interface.learning_units_themes" | "interface.learning_units_candidates"
  | "interface.learning_units_files" | "interface.learning_units_requests" | "interface.learning_units_products"
  | "interface.learning_units_substances" | "interface.learning_units_substances_microorganisms">> = {
  [LEVEL.index]: "interface.learning_units_files",
  [LEVEL.rankings]: "interface.learning_units_requests",
  [LEVEL.safety]: "interface.learning_units_requests",
  [LEVEL.dossiers]: "interface.learning_units_dossiers",
  [LEVEL.themes]: "interface.learning_units_themes",
  [LEVEL.links]: "interface.learning_units_candidates",
  [LEVEL.substances]: "interface.learning_units_products",
  [LEVEL.microbes]: "interface.learning_units_substances_microorganisms",
};
// The steps a level prepares before it counts a unit (the dossiers: their inputs; the themes: the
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
const PREPARATION_STEPS: Partial<Record<JobName,Record<string, StepKey>>> = {
  [LEVEL.dossiers]: {
    facts: "interface.learning_preparing_facts",
    conditions: "interface.learning_preparing_conditions",
    products: "interface.learning_preparing_products",
    grouping: "interface.learning_preparing_grouping",
  },
  [LEVEL.themes]: {
    dossiers: "interface.learning_preparing_dossiers",
    names: "interface.learning_preparing_names",
    themes: "interface.learning_preparing_themes",
  },
  [LEVEL.links]: {
    graph: "interface.learning_preparing_graph",
    validation: "interface.learning_preparing_validation",
    kge: "interface.learning_preparing_kge",
    candidates: "interface.learning_preparing_candidates",
  },
};
const PREPARATION_UNITS: Partial<Record<JobName, Record<string, UnitKey>>> = {
  [LEVEL.dossiers]: {
    conditions: "interface.learning_units_conditions", products: "interface.learning_units_products",
  },
  [LEVEL.themes]: {
    names: "interface.learning_units_conditions",
    themes: "interface.learning_units_groupings",
    fragments: "interface.learning_units_themes",
  },
  // The links count the fragments read for names, the edges validated, the KGE epochs over every
  // seed and what the candidates step checks (its total grows once, after the selection).
  [LEVEL.links]: {
    graph: "interface.learning_units",
    validation: "interface.learning_units_edges",
    kge: "interface.learning_units_epochs",
    candidates: "interface.learning_units_checked",
  },
};
// The later phases that count their work like a step (currentTask keeps them phases).
const COUNTED_PHASE_UNITS: Partial<Record<JobName, Record<string, UnitKey>>> = {
  [LEVEL.links]: { deriving: "interface.learning_units_items" },
};
// The phases a level goes through after its preparation steps, in the order its build runs them.
const LATER_PHASES: Record<JobName, string[]> = {
  [LEVEL.index]: ["indexing"],
  [LEVEL.rankings]: ["classifying", "scores"],
  [LEVEL.safety]: ["safety"],
  [LEVEL.facts]: ["extracting", "embedding", "consolidating"],
  [LEVEL.dossiers]: ["writing", "embedding"],
  [LEVEL.themes]: ["naming", "rules", "patterns"],
  [LEVEL.links]: ["generating", "deriving", "embedding"],
  [LEVEL.dreams]: ["dreaming"],
  [LEVEL.substances]: ["substances", "activities", "storing"],
  [LEVEL.microbes]: ["microbes", "microorganisms", "condition_substances", "evidence", "pubchem", "storing"],
  [FORMULA_LEVEL]: ["collecting", "evaluating"],
  // The warnings take a few seconds and report no step: their bar moves.
  [WARNINGS_JOB]: [],
};
// The waits for the studies of the hypotheses (the links and the dreams, when asked).
const STUDY_PHASES = ["studies", "confirming"];
// The phases in which a level reads its inputs step by step (the steps are reported separately).
const PREPARING = new Set(["preparing", "grouping", "discovering"]);
// A level whose build process exists.
const WORKING = new Set(["running", "stopping", "paused_for_report"]);
export const SAFETY_LEVEL = LEVEL.safety;
// The title of a level, of the formula's job or of the warnings'.
export const levelTitle = (level: JobName) =>
  tr(level === FORMULA_LEVEL ? "interface.learning_formula_title"
    : level === WARNINGS_JOB ? "interface.learning_warnings" : `interface.learning_level_${level}`);
// The unit of each level's dataset sizes; the formula's job counts labelled queries. The warnings
// have no dataset, so no size of theirs is ever written.
const datasetUnits = (level: JobName) =>
  `interface.learning_dataset_units_${level === WARNINGS_JOB ? SAFETY_LEVEL : level}` as const;
// The dataset size the admin chose per level (plan 2026-12-08), kept in this browser by the level's
// name. A level without one runs on all its data.
// v3: the choices saved under the levels' numbers (before the plan 2026-12-20) no longer apply.
const DATASET_KEY = "learning.dataset.v3";
export type DatasetChoices = Partial<Record<JobName, number>>;
// What ranks the links' new hypotheses (the "all" scope): the KGE trained on the GPU, or Adamic-Adar
// (nothing is trained). The choice of the next run, kept in this browser.
export const RANKING_LEVEL = LEVEL.links;
const RANKING_KEY = "learning.ranking.v1";
export type Ranking = "kge" | "adamic_adar";
// The levels that may check the scientific studies of their hypotheses, each chosen on its own for
// its next run, kept in this browser.
export const STUDY_LEVELS: JobName[] = [LEVEL.links, LEVEL.dreams];
const STUDIES_KEY = "learning.studies.v1";
// Unfinished runs of a language, whose saved progress the next run continues.
const UNFINISHED_RUNS = new Set(["queued", "running", "paused", "stopping", "failed"]);

export const number = (value: number) => value.toLocaleString(locale());
export const capitalize = (text: string) => text.charAt(0).toLocaleUpperCase(locale()) + text.slice(1);

// "faptele, dosarele și visele"
export function listText(items: string[]): string {
  return items.length < 2 ? items.join("")
    : tr("interface.learning_and", { first: items.slice(0, -1).join(", "), last: items[items.length - 1] });
}

// Euro with two decimals; a positive sum under a cent shows as "< 0,01 €" (never as 0).
// The sign stays "€" in both languages (Intl's currency style spells it "EUR" in Romanian); the
// spaces are non-breaking so the amount never splits across lines.
export function euro(value: number): string {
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
export function formatDuration(seconds: number): string {
  if (seconds < 60) return tr("interface.learning_eta_less_than_minute");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return tr("interface.learning_duration_minutes", { minutes });
  return tr("interface.learning_duration_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

export function formatDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" });
}

export const outdatedReasons = (reasons: LearningOutdatedReason[]) => reasons.map((reason) => tr(OUTDATED_LABELS[reason]));
export const outdatedText = (reasons: LearningOutdatedReason[]) =>
  tr("interface.learning_outdated", { reasons: outdatedReasons(reasons).join(", ") });

// What the error window shows for a level's failed run, for the formula's, and for a process that
// failed before it had a run (its exit and its log).
export function levelErrorView(view: LevelView): ErrorView {
  return {
    title: view.formula ? tr("interface.learning_error_title_formula") : tr("interface.learning_error_title", { level: view.level.number }),
    error: view.level.error ?? null, code: view.level.error?.code ?? null, exitCode: null, finishedUtc: null, log: null,
  };
}
export function processErrorView(exit: NonNullable<LearningState["lastExit"]>): ErrorView {
  return {
    title: tr("interface.learning_error_title_process"), error: null, code: exit.error ?? null,
    exitCode: exit.exitCode ?? null, finishedUtc: exit.finishedUtc ?? null, log: exit.log ?? null,
  };
}

// The formula's job states as the levels' statuses, so its row and its progress are drawn like a level's.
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

// Its number is never shown: its label is "f(x)".
function formulaAsLevel(formula: LearningFormulaState): LearningLevelState {
  return {
    level: FORMULA_LEVEL, number: 0, model: "", status: FORMULA_STATUS[formula.status],
    phase: formula.phase, unitsDone: formula.unitsDone, unitsTotal: formula.unitsTotal, etaSeconds: formula.etaSeconds,
    outdated: [], languages: [], dataset: formula.dataset, error: formula.error,
  };
}

// The warnings' job, drawn like a level in the pool only: it has no row and no number of its own.
function warningsAsLevel(warnings: LearningWarningsState): LearningLevelState {
  return {
    level: WARNINGS_JOB, number: 0, model: "", status: warnings.status,
    phase: null, unitsDone: null, unitsTotal: null, etaSeconds: null, outdated: [], languages: [],
  };
}

// A level, the formula or the warnings, as the page shows it.
export interface LevelView {
  id: JobName;
  // "L" and the level's number (the warnings carry the safety lists'), or "f(x)".
  label: string;
  name: string;
  level: LearningLevelState;
  formula: LearningFormulaState | null;
  // Its place in the pool, from 1; 0 outside it.
  place: number;
  // Its build exists: it runs, stops or is paused for a report.
  working: boolean;
  // In the pool, not at work.
  waiting: boolean;
  // Its build waits for GPU memory, for the admin's answer.
  memory: boolean;
  failed: boolean;
  // Published, but something it was built from has changed.
  outdated: boolean;
}

// The levels in the order they run in, which is the one the server sends, then the formula and the
// warnings (neither is a level of knowledge).
export function levelViews(state: LearningState): LevelView[] {
  const rows: [LearningLevelState, LearningFormulaState | null][] = state.levels.map((level) => [level, null]);
  if (state.formula) rows.push([formulaAsLevel(state.formula), state.formula]);
  if (state.warnings) rows.push([warningsAsLevel(state.warnings), null]);
  const safety = state.levels.find((level) => level.level === SAFETY_LEVEL)?.number;
  return rows.map(([level, formula]) => {
    const id = level.level;
    const working = WORKING.has(level.status);
    const place = state.pool.indexOf(id) + 1;
    // A failure before the build had a run leaves the level its earlier state.
    const exitFailed = state.lastExit?.outcome === "failed" && state.lastExit.level === id && place > 0 && !state.poolOn;
    return {
      id, level, formula, place, working,
      label: formula ? "f(x)" : `L${id === WARNINGS_JOB ? safety : level.number}`,
      name: levelTitle(id),
      waiting: place > 0 && !working,
      memory: working && Boolean(level.kgeMemory),
      failed: !working && (level.status === "failed" || exitFailed),
      outdated: (level.status === "published" || level.status === "partial") && level.outdated.length > 0,
    };
  });
}

// The short state under "Administration" beside the chat: the level at work and its time left; null
// when nothing runs or waits its turn.
export function learningSummary(state: LearningState | undefined): string | null {
  if (state === undefined) return null;
  const working = state.levels.find((level) => WORKING.has(level.status));
  if (working) {
    const level = working.number;
    if (working.status === "stopping") return tr("interface.learning_summary_stopping", { level });
    if (working.status === "paused_for_report") return tr("interface.learning_summary_paused", { level });
    // The dreams' loop has no time left to estimate.
    if (working.loop) return tr("interface.learning_summary_loop", { level });
    return working.etaSeconds === null
      ? tr("interface.learning_summary_estimating", { level })
      : tr("interface.learning_summary_running", { level, eta: formatEta(working.etaSeconds) });
  }
  const queued = state.levels.find((level) => level.status === "queued");
  if (queued) return tr("interface.learning_summary_queued", { level: queued.number });
  const formula = state.formula?.status;
  if (formula === "running") return tr("interface.learning_summary_formula_running");
  if (formula === "stopping") return tr("interface.learning_summary_formula_stopping");
  if (formula === "paused_for_report") return tr("interface.learning_summary_formula_paused");
  if (formula === "queued") return tr("interface.learning_summary_formula_queued");
  return null;
}

// The level learning now, as the colour the chat's section pulses in and the name beside its title
// ("L" and the level's number, or "f(x)").
export function learningTone(state: LearningState | undefined): { tone: string; name: string } | null {
  const learning = state?.levels.find((level) => LEARNING.has(level.status));
  if (learning) return { tone: learning.level, name: `L${learning.number}` };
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
      .filter(([level, size]) => isJob(level) && Number.isInteger(size) && size > 0));
  } catch {
    return {};
  }
}

export function useDatasetChoices(): [DatasetChoices, (level: JobName, size: number | null) => void] {
  const [choices, setChoices] = useState(readDatasetChoices);
  const choose = (level: JobName,size: number | null) => {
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

export function useRankingChoice(): [Ranking, (ranking: Ranking) => void] {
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

export function useStudyChoices(): [JobName[], (level: JobName, wanted: boolean) => void] {
  const [levels, setLevels] = useState<JobName[]>(() => {
    try {
      const saved: unknown = JSON.parse(localStorage.getItem(STUDIES_KEY) ?? "[]");
      return Array.isArray(saved) ? STUDY_LEVELS.filter((level) => saved.includes(level)) : [];
    } catch {
      return [];
    }
  });
  const choose = (level: JobName, wanted: boolean) => {
    const next = STUDY_LEVELS.filter((item) => (item === level ? wanted : levels.includes(item)));
    setLevels(next);
    try {
      localStorage.setItem(STUDIES_KEY, JSON.stringify(next));
    } catch {
      // A browser that refuses storage keeps the choice for this page.
    }
  };
  return [levels, choose];
}

// The size chosen for a level when the column still offers it; null (all the data) otherwise.
function chosenSize(dataset: LearningDatasetState | undefined, choice: number | undefined): number | null {
  return dataset !== undefined && choice !== undefined && dataset.options.some((option) => option.size === choice)
    ? choice : null;
}

// The size a level's next run takes: in the pool the one it was added with, outside it the chosen one.
export function nextSize(view: LevelView, choices: DatasetChoices): number | null {
  return view.place > 0 ? view.level.dataset?.running ?? null : chosenSize(view.level.dataset, choices[view.id]);
}

// The sizes sent with the levels added: every level's choice still offered (the server keeps those that join).
export function startSizes(views: LevelView[], choices: DatasetChoices): DatasetChoices {
  const sizes: DatasetChoices = {};
  for (const view of views) {
    const size = chosenSize(view.level.dataset, choices[view.id]);
    if (size !== null) sizes[view.id] = size;
  }
  return sizes;
}

// "2.000 fragmente", or "Toate (11.930)" for all the data.
export function datasetText(level: JobName, size: number | null, total: number | null): string {
  if (size === null) {
    return total === null ? tr("interface.learning_dataset_all")
      : tr("interface.learning_dataset_all_total", { total: number(total) });
  }
  return tr(datasetUnits(level), { count: number(size) });
}

export function optionText(level: JobName, option: LearningDatasetOption, total: number | null): string {
  const text = datasetText(level, option.size, total);
  return option.seconds === null ? text
    : tr("interface.learning_dataset_option_eta", { option: text, eta: formatEta(option.seconds) });
}

// How long the next run of a level should take: the estimate of its dataset size, else, on all the
// data, the time of the published run; null when neither is known.
export function estimatedSeconds(view: LevelView, size: number | null): number | null {
  // A few seconds: they add nothing to the pool's total.
  if (view.id === WARNINGS_JOB) return 0;
  const estimate = view.level.dataset?.options.find((option) => option.size === size)?.seconds ?? null;
  if (estimate !== null || size !== null || (view.level.dataset?.published ?? null) !== null) return estimate;
  const runs = [...view.level.languages.map((language) => language.durationSeconds), view.formula?.durationSeconds ?? null]
    .filter((seconds): seconds is number => seconds !== null);
  return runs.length > 0 ? Math.max(...runs) : null;
}

// How far a stopped run got, in percent; null when it counted nothing.
function stoppedPercent(view: LevelView): number | null {
  const runs: [number | null | undefined, number | null | undefined][] = view.formula
    ? [[view.formula.stoppedDone, view.formula.stoppedTotal]]
    : view.level.languages.filter((item) => item.runStatus !== null && UNFINISHED_RUNS.has(item.runStatus))
      .map((item) => [item.unitsDone, item.unitsTotal]);
  const counted = runs.find(([done, total]) => done && total);
  return counted ? Math.min(100, Math.floor(((counted[0] ?? 0) / (counted[1] ?? 1)) * 100)) : null;
}

// What a waiting level's card says under its name: how far it got, or the data it will run on and
// for how long.
export function waitingNote(view: LevelView): string {
  if (view.failed) return tr("interface.learning_pool_failed");
  if (view.id === WARNINGS_JOB) return tr("interface.learning_pool_warnings_note");
  const dataset = view.level.dataset;
  const size = dataset?.running ?? null;
  if (dataset?.stopped && (dataset.stoppedSize ?? null) === size) {
    const percent = stoppedPercent(view);
    return percent === null ? tr("interface.learning_pool_stopped") : tr("interface.learning_pool_stopped_at", { percent });
  }
  const seconds = estimatedSeconds(view, size);
  const time = view.id === LOOP_LEVEL ? tr("interface.learning_pool_until_stopped")
    : seconds === null ? null : formatEta(seconds).replace(/ /g, "\u00a0");
  return [datasetText(view.id, size, dataset?.total ?? null), time].filter(Boolean).join(", ");
}

// "8.412 / 23.003 fragmente", for the languages of a run that has not finished.
export function unfinishedUnits(level: JobName, done: number, total: number): string {
  return tr(LEVEL_UNITS[level] ?? "interface.learning_units", { done: number(done), total: number(total) });
}
export const isUnfinished = (runStatus: string | null) => runStatus !== null && UNFINISHED_RUNS.has(runStatus);

export function commandError(error: unknown): string {
  return error instanceof ApiError && error.code ? error.message : tr("interface.learning_command_failed");
}

export function stateError(error: unknown): string {
  return error instanceof ApiError && error.code ? error.message : tr("interface.learning_state_failed");
}

// A level's tasks in order: its preparation steps ("step:<name>"), then its phases. The vectors'
// final computation is a task of its own, with its own bar.
// The waits for the studies are tasks only while a run is at one (a run without them has none),
// before the vectors.
export function levelTasks(level: JobName, phase: string | null = null): string[] {
  const later = LATER_PHASES[level] ?? [];
  const vectors = later.indexOf("embedding");
  const at = vectors < 0 ? later.length : vectors;
  const studies = phase !== null && STUDY_PHASES.includes(phase) ? STUDY_PHASES : [];
  return [
    ...Object.keys(PREPARATION_STEPS[level] ?? {}).map((step) => `step:${step}`),
    ...later.slice(0, at), ...studies, ...later.slice(at),
  ];
}

// The task a working level is at, or null when its build has not reported one yet.
export function currentTask(level: Pick<LearningLevelState, "level" | "phase" | "preparation">): string | null {
  // A later phase may count its work like a step (the links' deriving): it stays that phase.
  if (level.preparation && (LATER_PHASES[level.level] ?? []).includes(level.preparation.step)) {
    return level.preparation.step;
  }
  if (level.preparation) return `step:${level.preparation.step}`;
  if (level.phase && PREPARING.has(level.phase)) {
    const first = Object.keys(PREPARATION_STEPS[level.level] ?? {})[0];
    return first ? `step:${first}` : null;
  }
  return level.phase ?? (level.level === LEVEL.facts ? "extracting" : null);
}

// The time left of a counted step, from how fast the page has seen it advance (the build reports
// no speed for the steps); null until it advanced for a few seconds.
export function useStepEta(key: string, done: number | null, total: number | null): number | null {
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

export interface Progress {
  // The task at hand, from 0 (-1 before the build reported one), of how many.
  index: number;
  tasks: number;
  // How far the task is; null when it cannot be measured, so no figure is made up.
  percent: number | null;
  description: string | null;
  units: string | null;
  etaSeconds: number | null;
}

// Where a working level is: the task at hand, how far it got and its time left.
export function useLevelProgress(level: LearningLevelState | null): Progress | null {
  const tasks = level ? levelTasks(level.level, level.phase) : [];
  const task = level ? currentTask(level) : null;
  const stepName = task?.startsWith("step:") ? task.slice(5) : null;
  const prep = level?.preparation;
  const unit = level === null || task === null ? undefined
    : stepName !== null ? (PREPARATION_UNITS[level.level] ?? {})[stepName]
      : prep?.step === task ? (COUNTED_PHASE_UNITS[level.level] ?? {})[task] : undefined;
  const stepCounted = !!prep && unit !== undefined && prep.done !== null && prep.total !== null && prep.total > 0;
  const unitsCounted = level !== null && stepName === null
    && level.unitsDone !== null && level.unitsTotal !== null && level.unitsTotal > 0;
  const done = stepCounted ? prep.done : unitsCounted ? level.unitsDone : null;
  const total = stepCounted ? prep.total : unitsCounted ? level.unitsTotal : null;
  const stepEta = useStepEta(`${level?.level}:${task}:${total}`, stepCounted ? done : null, stepCounted ? total : null);
  if (level === null) return null;
  const phase = level.phase && level.phase in PHASE_LABELS ? tr(PHASE_LABELS[level.phase as keyof typeof PHASE_LABELS]) : null;
  const unitKey = stepCounted ? unit : level.phase === "embedding" ? "interface.learning_units_embedding"
    : PHASE_UNITS[level.phase as keyof typeof PHASE_UNITS] ?? LEVEL_UNITS[level.level] ?? "interface.learning_units";
  return {
    index: task === null ? -1 : tasks.indexOf(task),
    tasks: tasks.length,
    percent: done !== null && total !== null ? Math.min(100, Math.round((done / total) * 100)) : null,
    description: stepName !== null ? tr((PREPARATION_STEPS[level.level] ?? {})[stepName]) : phase,
    units: done !== null && total !== null ? tr(unitKey, { done: number(done), total: number(total) }) : null,
    etaSeconds: level.status !== "running" ? null : stepCounted ? stepEta : unitsCounted ? level.etaSeconds : null,
  };
}

// What a working level does now, in figures: its units, the model's speed and its requests.
export function workingFigures(level: LearningLevelState, progress: Progress | null): string {
  const speed = level.embedRequests ?? level.generation;
  return [
    progress?.units,
    level.details?.ambiguous !== undefined
      ? tr("interface.learning_detail_ambiguous", { count: number(level.details.ambiguous) }) : null,
    speed && (speed.tokensPerSecond === null ? tr("interface.learning_generation_measuring")
      : tr("interface.learning_generation", { speed: number(Math.round(speed.tokensPerSecond)) })),
    // The text also carries the waiting requests, which the page does not show.
    level.embedRequests && tr("interface.learning_embed_requests", {
      running: number(level.embedRequests.running), waiting: number(level.embedRequests.waiting),
    }).split(", ")[0],
    level.generation && tr("interface.learning_active_requests", { requests: number(level.generation.activeRequests) }),
  ].filter(Boolean).join(", ");
}

// The command buttons' icon: play on what starts, a square on what stops.
export function CommandIcon({ kind }: { kind: "play" | "stop" }) {
  return (
    <svg className="learning-command-icon" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      {kind === "play" ? <path d="M2 .8v10.400L11 6z" fill="currentColor" />
        : <rect x="1" y="1" width="10" height="10" rx="1.500" fill="currentColor" />}
    </svg>
  );
}

// Statuses in which a level is learning right now.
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
  const previous = useRef(new Map<JobName, string>());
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
