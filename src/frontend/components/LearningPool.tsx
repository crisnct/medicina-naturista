import { type LiHTMLAttributes, type ReactNode, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import type { LearningState, LocalModelsState } from "../api/types";
import { useLearning, useLearningCommand } from "../hooks/useLearning";
import { type JobName, WARNINGS_JOB } from "../lib/levels";
import { tr } from "../lib/texts";
import { HostResources, hostLine } from "./HostUsage";
import {
  CommandIcon, commandError, type DatasetChoices, estimatedSeconds, FORMULA_LEVEL, formatEta, levelErrorView, type LevelView,
  levelViews, listText, LOOP_LEVEL, number, processErrorView, type Progress, type Ranking, startSizes, STATUS_LABELS,
  stateError, useDatasetChoices, useFinishedChime, useLevelProgress, useRankingChoice, useStudyChoices, waitingNote,workingFigures,
} from "./LearningControl";
import { type ErrorView, LearningErrorDialog } from "./LearningErrorDialog";

export interface Pool {
  state: LearningState | undefined;
  // Why the state cannot be read.
  error: string | null;
  levels: LevelView[];
  busy: boolean;
  // A command can be sent: the host agent answers and no other command is on its way.
  ready: boolean;
  // The pool's level at work, and where it is.
  working: LevelView | null;
  progress: Progress | null;
  choices: DatasetChoices;
  choose: (level: JobName, size: number | null) => void;
  ranking: Ranking;
  chooseRanking: (ranking: Ranking) => void;
  // The levels whose next run checks the scientific studies of its hypotheses.
  studies: JobName[];
  chooseStudies: (level: JobName, wanted: boolean) => void;
  shutdown: boolean;
  add: (levels: JobName[]) => void;
  // Null: every level that waits.
  remove: (levels: JobName[] | null) => void;
  // The waiting levels as the admin just dragged them, until the agent answers.
  order: JobName[] | null;
  reorder: (levels: JobName[]) => void;
  toggle: () => void;
  retry: () => void;
  setShutdown: (wanted: boolean) => void;
  showError: (view: ErrorView) => void;
  // The questions and the error windows, small windows over the page.
  windows: ReactNode;
}

// A question before levels join the pool, or a command that failed (no confirmation).
interface Question {
  message: string;
  confirm: { text: string; run: () => void } | null;
}

function QuestionDialog({ question, onClose }: { question: Question; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal?.();
    return () => dialog?.close?.();
  }, []);
  const { message, confirm } = question;
  return (
    <dialog ref={ref} className="admin-dialog" role="alertdialog" aria-label={message}
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <p>{message}</p>
      <div className="admin-actions">
        {confirm && (
          <button type="button" className="admin-button admin-button-solid" onClick={confirm.run}>{confirm.text}</button>
        )}
        <button type="button" className="admin-button" onClick={onClose}>
          {tr(confirm ? "interface.learning_confirm_no" : "interface.learning_error_close")}
        </button>
      </div>
    </dialog>
  );
}

// The pool of levels to run: what the page shows of it and the admin's commands. The host agent
// keeps it, so it is the same in every tab and after a reload. `enabled` is off for an admin without
// the learning.
export function useLearningPool(enabled: boolean): Pool {
  const query = useLearning(true, enabled);
  const state = query.data;
  const command = useLearningCommand();
  const [choices, choose] = useDatasetChoices();
  const [ranking, chooseRanking] = useRankingChoice();
  const [studies, chooseStudies] = useStudyChoices();
  const [question, setQuestion] = useState<Question | null>(null);
  // The box as the admin just set it, until the agent answers.
  const [shutdownSent, setShutdownSent] = useState<boolean | null>(null);
  const [orderSent, setOrderSent] = useState<JobName[] | null>(null);
  const [errorView, setErrorView] = useState<ErrorView | null>(null);
  useFinishedChime(state);

  const levels = state ? levelViews(state) : [];
  const working = levels.find((view) => view.working && view.place > 0) ?? null;
  const progress = useLevelProgress(working?.level ?? null);

  // The error window of a failed run (plan 2026-11-30, 5.2): it opens by itself once, when a level
  // goes to "failed" while the page is open, and again from "Error details".
  const seenStatuses = useRef<Map<JobName, string> | null>(null);
  useEffect(() => {
    if (!state) return;
    const views = levelViews(state);
    const previous = seenStatuses.current;
    seenStatuses.current = new Map(views.map((view) => [view.id, view.level.status]));
    if (previous === null) return;
    const failed = views.find((view) => view.level.status === "failed" && previous.get(view.id) !== "failed" && view.level.error);
    if (failed) setErrorView(levelErrorView(failed));
  }, [state]);

  const send = (run: () => Promise<LearningState>, onError?: (error: unknown) => Question | null) => {
    setQuestion(null);
    command.mutate(run, {
      onError: (error) => setQuestion(onError?.(error) ?? { message: commandError(error), confirm: null }),
      onSettled: () => {
        setShutdownSent(null);
        setOrderSent(null);
      },
    });
  };
  // A level that reads an unpublished one, or that would withdraw the sources of over a fifth of
  // the facts' fragments, asks first; the server's message holds the question, and the answer is sent with
  // the consents already given.
  const add = (ids: JobName[],includeLower = false, confirmRemoval = false): void => send(
    () => api.addToPool({ levels: ids, includeLower, confirmRemoval, sizes: startSizes(levels, choices), ranking, studies }),
    (error) => {
      if (!(error instanceof ApiError)) return null;
      if (error.code === "KNOWLEDGE_LOWER_LEVEL_REQUIRED") {
        return { message: error.message, confirm: { text: tr("interface.learning_confirm_yes"), run: () => add(ids, true, confirmRemoval) } };
      }
      if (error.code === "KNOWLEDGE_REMOVAL_CONFIRMATION_REQUIRED") {
        return { message: error.message, confirm: { text: tr("interface.learning_confirm_removal"), run: () => add(ids, includeLower, true) } };
      }
      return null;
    },
  );
  return {
    state, levels, working, progress, choices, choose, ranking, chooseRanking, studies, chooseStudies,
    error: state === undefined && query.error ? stateError(query.error) : null,
    busy: command.isPending,
    ready: Boolean(state?.agentAvailable) && !command.isPending,
    shutdown: shutdownSent ?? state?.shutdown ?? false,
    add: (ids) => add(ids),
    remove: (ids) => send(() => api.removeFromPool(ids)),
    order: orderSent,
    reorder: (ids) => {
      setOrderSent(ids);
      send(() => api.orderPool(ids));
    },
    toggle: () => send(state?.poolOn ? api.stopPool : api.startPool),
    retry: () => send(api.retryLearning),
    setShutdown: (wanted) => {
      setShutdownSent(wanted);
      send(() => api.setLearningShutdown(wanted));
    },
    showError: setErrorView,
    windows: (
      <>
        {question && <QuestionDialog question={question} onClose={() => setQuestion(null)} />}
        {errorView && <LearningErrorDialog view={errorView} onClose={() => setErrorView(null)} />}
      </>
    ),
  };
}

const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

// The pool's levels, the one at work first (the order the agent keeps them in, or the one just
// dragged, which names the waiting levels only).
const pooled = (pool: Pool) => {
  const items = pool.levels.filter((view) => view.place > 0).sort((a, b) => a.place - b.place);
  const order = pool.order;
  return order ? items.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id)) : items;
};

// "5 niveluri, ~2 h 39 min, apoi visele până la oprire". A total that misses a level's time says "at
// least"; with no time known it is left out.
function summary(pool: Pool): string {
  const items = pooled(pool);
  if (items.length === 0) return tr("interface.learning_pool_empty");
  const finite = items.filter((view) => view.id !== LOOP_LEVEL);
  const times = finite.map((view) => (view === pool.working ? pool.progress?.etaSeconds ?? null : null)
    ?? estimatedSeconds(view, view.level.dataset?.running ?? null));
  const known = times.filter((seconds): seconds is number => seconds !== null);
  const total = known.length === 0 ? null : formatEta(known.reduce((sum, seconds) => sum + seconds, 0));
  const time = total === null ? null : known.length === times.length ? total : tr("interface.learning_pool_at_least", { eta: total });
  const loop = finite.length === items.length ? null
    : tr(finite.length > 0 ? "interface.learning_pool_then_loop" : "interface.learning_pool_only_loop");
  return [
    items.length === 1 ? tr("interface.learning_pool_count_one") : tr("interface.learning_pool_count_many", { count: number(items.length) }),
    time, loop,
  ].filter(Boolean).join(", ");
}

// "L<n> rulează, ~18 min; urmează L<n>, L<n>" (each level's number), for the bar that stays on the
// screen.
function brief(pool: Pool): string {
  const { state, working } = pool;
  if (state?.shutdownSeconds != null) return tr("interface.learning_shutdown_soon", { time: clock(state.shutdownSeconds) });
  const items = pooled(pool);
  if (items.length === 0) return tr("interface.learning_pool_empty");
  const waiting = items.filter((view) => view !== working).map((view) => view.label).join(", ");
  if (!working) return tr("interface.learning_pool_brief_held", { levels: waiting });
  const level = working.label;
  const eta = pool.progress?.etaSeconds ?? null;
  const now = working.memory ? tr("interface.learning_pool_brief_memory", { level })
    : working.level.status === "stopping" ? tr("interface.learning_pool_brief_stopping", { level })
      : working.level.status === "paused_for_report" ? tr("interface.learning_pool_brief_paused", { level })
        : eta === null ? tr("interface.learning_pool_brief_running", { level })
          : tr("interface.learning_pool_brief_eta", { level, eta: formatEta(eta) });
  return waiting && state?.poolOn ? tr("interface.learning_pool_brief_next", { now, levels: waiting }) : now;
}

// "Start the pool" / "Stop the pool"; the bar shows only the verb.
function PoolButton({ pool, short = false }: { pool: Pool; short?: boolean }) {
  const { state } = pool;
  const on = state?.poolOn ?? false;
  const empty = (state?.pool.length ?? 0) === 0;
  const label = tr(on ? "interface.learning_pool_stop" : "interface.learning_pool_start");
  return (
    <button type="button" className={`pool-toggle${on ? " pool-toggle-on" : ""}${short ? " pool-toggle-short" : ""}`} aria-label={label}
      title={tr(on ? "interface.learning_pool_stop_hint" : empty ? "interface.learning_pool_empty_hint" : "interface.learning_pool_start_hint")}
      disabled={!pool.ready || (!on && (empty || state?.indexMaintenance || state?.externalBuild))} onClick={pool.toggle}>
      <CommandIcon kind={on ? "stop" : "play"} />
      {short ? tr(on ? "interface.learning_stop" : "interface.learning_start") : label}
    </button>
  );
}

function RemoveButton({ pool, view }: { pool: Pool; view: LevelView }) {
  return (
    <button type="button" className="pool-remove" title={tr("interface.learning_pool_remove_hint")}
      aria-label={tr(view.working ? "interface.learning_pool_remove_running_label" : "interface.learning_pool_remove_label", { level: view.label })}
      disabled={!pool.ready} onClick={() => pool.remove([view.id])}>
      <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12">
        <path d="M1.500 1.500l9 9M10.500 1.500l-9 9" fill="none" stroke="currentColor" strokeWidth="1.800" strokeLinecap="round" />
      </svg>
    </button>
  );
}

// What makes a waiting card draggable onto another one, to take its place.
interface Drag {
  over: boolean;
  props: LiHTMLAttributes<HTMLLIElement>;
}

function WaitingItem({ pool, view, drag }: { pool: Pool; view: LevelView; drag: Drag | null }) {
  return (
    <li {...drag?.props}
      className={`pool-item${view.failed ? " pool-item-failed" : ""}${drag ? " pool-item-movable" : ""}${drag?.over ? " pool-item-over" : ""}`}>
      <span className="pool-item-id">{view.label}</span>
      <div className="pool-item-text">
        <span className="pool-item-name">{view.name}</span>
        <span className="pool-item-note">{waitingNote(view)}</span>
        {view.failed && view.level.error && (
          <button type="button" className="pool-link" onClick={() => pool.showError(levelErrorView(view))}>
            {tr("interface.learning_error_details")}
          </button>
        )}
        {/* The warnings have no run of their own: their failure is the process's, with its log. */}
        {view.failed && view.id === WARNINGS_JOB && pool.state?.lastExit?.log && (
          <button type="button" className="pool-link" onClick={() => pool.showError(processErrorView(pool.state!.lastExit!))}>
            {tr("interface.learning_error_details")}
          </button>
        )}
      </div>
      <RemoveButton pool={pool} view={view} />
    </li>
  );
}

// The level at work: its steps, the one at hand filled as far as it got (moving while that cannot be
// measured), the time left and the figures.
function WorkingItem({ pool, view }: { pool: Pool; view: LevelView }) {
  const { level } = view;
  const progress = pool.progress;
  const index = progress?.index ?? -1;
  const status = level.status;
  const eta = status !== "running" ? tr(STATUS_LABELS[status])
    : view.id === LOOP_LEVEL ? tr("interface.learning_pool_endless")
      : view.id === WARNINGS_JOB ? tr("interface.learning_pool_warnings_note")
        : progress?.etaSeconds == null ? tr("interface.learning_pool_estimating") : formatEta(progress.etaSeconds);
  const step = !progress ? null : index >= 0
    ? tr("interface.learning_pool_step", { task: index + 1, tasks: progress.tasks, name: progress.description ?? "" })
    : progress.description;
  return (
    <li className="pool-item pool-item-working">
      <div className="pool-working-head">
        <span className="pool-item-id">{view.label}</span>
        <span className="pool-item-name">{view.name}</span>
        <strong>{eta}</strong>
        <RemoveButton pool={pool} view={view} />
      </div>
      <div className="pool-steps" role="progressbar" aria-label={step ?? view.name} aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={progress?.percent ?? undefined}>
        {Array.from({ length: Math.max(1, progress?.tasks ?? 1) }, (_, place) => {
          const now = place === Math.max(0, index);
          const moving = now && progress?.percent == null;
          return (
            <span key={place}>
              <span className={moving ? "pool-step-moving" : undefined}
                style={{ width: place < index ? "100%" : moving ? "30%" : now ? `${progress?.percent}%` : "0%" }} />
            </span>
          );
        })}
      </div>
      <div className="pool-working-foot">
        {step && <strong>{step}</strong>}
        <span>{workingFigures(level, progress)}</span>
      </div>
    </li>
  );
}

// A run of the links that waits for GPU memory before its KGE training (llama.cpp already stopped): the admin
// frees the GPU and retries, or takes the level out of the pool.
function MemoryItem({ pool, view }: { pool: Pool; view: LevelView }) {
  const memory = view.level.kgeMemory;
  if (!memory) return null;
  return (
    <li className="pool-item pool-item-memory">
      <div role="alert">
        <strong>{tr("interface.learning_kge_memory_title")}</strong>
        <p>{tr("interface.learning_kge_memory_body")}</p>
        <p className="pool-memory-figures">
          {[
            tr("interface.learning_kge_memory_vram", { available: number(memory.vramFreeGb), needed: number(memory.vramNeededGb) }),
            memory.ramAvailableGb === null ? null : tr("interface.learning_kge_memory_ram", { available: number(memory.ramAvailableGb) }),
          ].filter(Boolean).join("; ")}
        </p>
      </div>
      <div className="admin-actions">
        <button type="button" className="admin-button admin-button-solid" disabled={!pool.ready} onClick={pool.retry}>
          {tr("interface.learning_kge_memory_retry")}
        </button>
        <button type="button" className="admin-button" disabled={!pool.ready} onClick={() => pool.remove([view.id])}>
          {tr("interface.learning_pool_remove_hint")}
        </button>
      </div>
    </li>
  );
}

// Why the last run failed, in words for the failures the admin can do something about.
function failureText(exit: NonNullable<LearningState["lastExit"]>, state: LearningState): string {
  const error = exit.error ?? tr("interface.learning_last_failed_unknown");
  const level = state.levels.find((item) => item.level === exit.level)?.number ?? "?";
  if (exit.level === FORMULA_LEVEL) return tr("interface.learning_last_failed_formula", { error });
  if (exit.level === WARNINGS_JOB) return tr("interface.learning_last_failed_warnings", { error });
  switch (exit.error) {
    case "KNOWLEDGE_HERB_RANKINGS_UNAVAILABLE": return tr("interface.learning_failed_herb_rankings", { level });
    case "KNOWLEDGE_KGE_UNAVAILABLE": return tr("interface.learning_failed_kge_unavailable");
    case "KNOWLEDGE_KGE_MEMORY_INSUFFICIENT": return tr("interface.learning_failed_kge_memory");
    default: return tr("interface.learning_last_failed", { level, error });
  }
}

// What keeps the pool from running, or what it does that its levels do not show.
function PoolNotes({ pool, state }: { pool: Pool; state: LearningState }) {
  const exit = state.lastExit?.outcome === "failed" && !state.poolOn ? state.lastExit : null;
  return (
    <>
      {state.shutdownSeconds !== null && (
        <p className="pool-alert" role="alert">{tr("interface.learning_shutdown_soon", { time: clock(state.shutdownSeconds) })}</p>
      )}
      {!state.agentAvailable && <p className="pool-alert" role="status">{tr("interface.learning_agent_unavailable")}</p>}
      {state.indexMaintenance && <p className="pool-alert" role="status">{tr("interface.learning_index_maintenance")}</p>}
      {state.externalBuild && <p className="pool-alert" role="status">{tr("interface.learning_external_build")}</p>}
      {state.pausedForReport && <p className="pool-note" role="status">{tr("interface.learning_paused_for_report")}</p>}
      {state.orderWarnings?.map(({ level, lower }) => {
        const label = (id: JobName) => pool.levels.find((view) => view.id === id)?.label ?? id;
        return (
          <p key={level} className="pool-alert" role="status">
            {tr("interface.learning_pool_order_warning", { level: label(level), lower: listText(lower.map(label)) })}
          </p>
        );
      })}
      {pool.levels.some((view) => view.level.status === "stopping") && (
        <p className="pool-note" role="status">{tr("interface.learning_stop_note")}</p>
      )}
      {exit && (
        <p className="pool-alert" role="status">
          {failureText(exit, state)}
          {exit.log && (
            <button type="button" className="pool-link" onClick={() => pool.showError(processErrorView(exit))}>
              {tr("interface.learning_error_details")}
            </button>
          )}
        </p>
      )}
    </>
  );
}

function PoolItems({ pool, state }: { pool: Pool; state: LearningState }) {
  const items = pooled(pool);
  // The card being dragged and the one under it.
  const [dragged, setDragged] = useState<JobName | null>(null);
  const [over, setOver] = useState<JobName | null>(null);
  const waiting = items.filter((view) => !view.working).map((view) => view.id);
  // The dreams' loop stays last, so it does not move and nothing is dropped on it.
  const movable: JobName[] = waiting.filter((id) => id !== LOOP_LEVEL);
  const end = () => {
    setDragged(null);
    setOver(null);
  };
  const dragOf = (id: JobName): Drag | null => {
    if (!pool.ready || movable.length < 2 || !movable.includes(id)) return null;
    return {
      over: over === id && dragged !== id,
      props: {
        draggable: true,
        onDragStart: (event) => {
          event.dataTransfer.effectAllowed = "move";
          // Firefox starts a drag only with data.
          event.dataTransfer.setData("text/plain", id);
          setDragged(id);
        },
        onDragEnd: end,
        onDragOver: (event) => {
          if (!dragged) return;
          event.preventDefault();
          setOver(id);
        },
        onDragLeave: (event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(null);
        },
        onDrop: (event) => {
          event.preventDefault();
          end();
          if (!dragged || dragged === id) return;
          const order = waiting.filter((other) => other !== dragged);
          order.splice(waiting.indexOf(id), 0, dragged);
          pool.reorder(order);
        },
      },
    };
  };
  if (items.length > 0) {
    return (
      <ol className="pool-items">
        {items.map((view) => (view.memory ? <MemoryItem key={view.id} pool={pool} view={view} />
          : view.working ? <WorkingItem key={view.id} pool={pool} view={view} />
            : <WaitingItem key={view.id} pool={pool} view={view} drag={dragOf(view.id)} />))}
      </ol>
    );
  }
  const outdated = pool.levels.filter((view) => view.outdated && !view.working);
  return (
    <div className="pool-empty">
      <span>{tr("interface.learning_pool_invite")}</span>
      {outdated.length > 0 && (
        <button type="button" className="pool-ghost" disabled={!pool.ready || !state.agentAvailable}
          onClick={() => pool.add(outdated.map((view) => view.id))}>
          {tr(outdated.length === 1 ? "interface.learning_pool_add_outdated_one" : "interface.learning_pool_add_outdated_many",
            { levels: listText(outdated.map((view) => view.label)) })}
        </button>
      )}
    </div>
  );
}

// The band over the page's tabs: the pool, with its commands, and the host's resources. While it is
// scrolled out of sight a slim bar keeps its state and its command at the top of the screen.
export function PoolBand({ pool, host }: { pool: Pool; host: LocalModelsState }) {
  const band = useRef<HTMLElement>(null);
  const [away, setAway] = useState(false);
  useEffect(() => {
    if (!band.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) =>
      setAway(!entry.isIntersecting && entry.boundingClientRect.bottom <= 0));
    observer.observe(band.current);
    return () => observer.disconnect();
  }, []);
  const { state } = pool;
  const on = state?.poolOn ?? false;
  const waiting = pooled(pool).some((view) => !view.working);
  const stopping = !on && pool.working?.level.status === "stopping";
  return (
    <>
      <section ref={band} className="pool" aria-label={tr("interface.learning_pool_title")}>
        <div className="pool-head">
          <div className="pool-title">
            <h2>{tr("interface.learning_pool_title")}</h2>
            {state && (
              <span className={`pool-chip${on ? " pool-chip-on" : ""}`}>
                {tr(stopping ? "interface.learning_status_stopping" : on ? "interface.learning_pool_on" : "interface.learning_pool_off")}
              </span>
            )}
            {state && <p>{summary(pool)}</p>}
          </div>
          <HostResources state={host} />
        </div>
        {state === undefined ? (pool.error ? <p className="pool-alert" role="alert">{pool.error}</p>
          : <span className="loader" aria-hidden="true" />) : (
          <>
            <div className="pool-commands">
              <div className="pool-buttons">
                {waiting && (
                  <button type="button" className="pool-ghost pool-clear" title={tr("interface.learning_pool_clear_hint")}
                    disabled={!pool.ready} onClick={() => pool.remove(null)}>{tr("interface.learning_pool_clear")}</button>
                )}
                <PoolButton pool={pool} />
              </div>
              <label className="pool-shutdown" title={tr("interface.learning_shutdown_tooltip")}>
                <input type="checkbox" checked={pool.shutdown} disabled={!pool.ready}
                  onChange={(event) => pool.setShutdown(event.target.checked)} />
                {tr("interface.learning_shutdown")}
              </label>
            </div>
            <PoolNotes pool={pool} state={state} />
            <PoolItems pool={pool} state={state} />
          </>
        )}
      </section>
      {away && state && (
        <div className="pool-bar">
          <strong>{tr(on ? "interface.learning_pool_named_on" : "interface.learning_pool_named_off")}</strong>
          <span className="pool-bar-brief">{brief(pool)}</span>
          <span className="pool-bar-host">{hostLine(host)}</span>
          <PoolButton pool={pool} short />
        </div>
      )}
      {pool.windows}
    </>
  );
}
