import type { LearningActivity } from "../api/types";
import { FORMULA_LEVEL, isJob, type JobName, LEVEL } from "../lib/levels";
import { locale, tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";
import { currentTask, levelTasks } from "./LearningControl";
import { WritingDoctor } from "./WritingDoctor";

// What a level (or the formula's job) does, in the assistant's words; null for a level newer than
// this page.
function activityKey(level: JobName) {
  if (!isJob(level)) return null;
  return level === FORMULA_LEVEL ? "interface.learning_now_formula" as const
    : `interface.learning_now_level_${level}` as const;
}
const STEPS = {
  substances: "interface.learning_now_step_substances",
  activities: "interface.learning_now_step_activities",
  microbes: "interface.learning_now_step_microbes",
  microorganisms: "interface.learning_now_step_microorganisms",
  evidence: "interface.learning_now_step_evidence",
  condition_substances: "interface.learning_now_step_condition_substances",
  pubchem: "interface.learning_now_step_pubchem",
  storing: "interface.learning_now_step_storing",
  indexing: "interface.learning_now_step_indexing",
  embedding: "interface.learning_now_step_embedding",
  classifying: "interface.learning_now_step_classifying",
  scores: "interface.learning_now_step_scores",
  safety: "interface.learning_now_step_safety",
  extracting: "interface.learning_now_step_extracting",
  consolidating: "interface.learning_now_step_consolidating",
  facts: "interface.learning_now_step_facts",
  conditions: "interface.learning_now_step_conditions",
  products: "interface.learning_now_step_products",
  grouping: "interface.learning_now_step_grouping",
  writing: "interface.learning_now_step_writing",
  dossiers: "interface.learning_now_step_dossiers",
  names: "interface.learning_now_step_names",
  themes: "interface.learning_now_step_themes",
  naming: "interface.learning_now_step_naming",
  rules: "interface.learning_now_step_rules",
  patterns: "interface.learning_now_step_patterns",
  graph: "interface.learning_now_step_graph",
  validation: "interface.learning_now_step_validation",
  evaluation: "interface.learning_now_step_evaluation",
  kge: "interface.learning_now_step_kge",
  candidates: "interface.learning_now_step_candidates",
  generating: "interface.learning_now_step_generating",
  deriving: "interface.learning_now_step_deriving",
  studies: "interface.learning_now_step_studies",
  confirming: "interface.learning_now_step_confirming",
  collecting: "interface.learning_now_step_collecting",
  evaluating: "interface.learning_now_step_evaluating",
} as const;
// The rankings and the safety lists count requests to the model, which say nothing to a visitor:
// they show a percent.
const PERCENT_LEVELS = new Set<JobName>([LEVEL.rankings, LEVEL.safety]);

const number = (value: number) => value.toLocaleString(locale());

// How long the learning still takes, in the words of the learning card.
function waitText(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return tr("interface.learning_eta_minutes", { minutes });
  return tr("interface.learning_eta_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

// How far the step is: of its preparation's count, else of the level's units.
function progressText(activity: LearningActivity): string | null {
  const counted = activity.preparation ?? { done: activity.unitsDone, total: activity.unitsTotal };
  const { done, total } = counted;
  if (done === null || total === null || total <= 0) return null;
  if (PERCENT_LEVELS.has(activity.level)) return `${Math.min(100, Math.floor((done / total) * 100))}%`;
  return tr("interface.learning_now_progress", { done: number(done), total: number(total) });
}

// "Step 1 of 3: reading the passages · 4,416 of 11,930", or the loop's figures of the dreams,
// which have no steps.
function stepText(activity: LearningActivity): string | null {
  if (activity.loop) {
    const { epoch, written, population } = activity.loop;
    return tr("interface.learning_now_loop", { epoch, written: number(written), population: number(population) });
  }
  // The index keeps one step in the learning card; here its vectors are told apart.
  const index = activity.level === LEVEL.index;
  const tasks = index ? ["indexing", "embedding"] : levelTasks(activity.level, activity.phase);
  const task = index ? activity.phase : currentTask(activity);
  if (task === null) return null;
  const name = task.replace(/^step:/, "");
  if (!(name in STEPS)) return null;
  const label = tr(STEPS[name as keyof typeof STEPS]);
  const position = tasks.indexOf(task);
  const step = position >= 0 && tasks.length > 1
    ? tr("interface.learning_now_step", { step: position + 1, steps: tasks.length, task: label })
    : label.charAt(0).toLocaleUpperCase(locale()) + label.slice(1);
  return [step, progressText(activity)].filter(Boolean).join(" · ");
}

// What the assistant does now, in the notice's own paragraph.
function doingText(activity: LearningActivity | null): string | null {
  if (activity?.status === "stopping") return tr("interface.learning_now_stopping");
  if (activity?.status === "paused_for_report") return tr("interface.learning_now_paused");
  const description = activity ? activityKey(activity.level) : null;
  return description ? `${tr("interface.learning_now_label")} ${tr(description)}` : null;
}

// Shown above the closed chat: the assistant is studying and cannot be interrupted. The notice and
// what it does now, then the step and the levels that follow, and last when to come back.
export function LearningNoticeBanner({ etaSeconds, activity, queue, ingesting = false }: {
  etaSeconds: number | null;
  activity: LearningActivity | null;
  // The numbers the levels that follow are shown with.
  queue: number[];
  // New sources are being added, not learned; the visitors are not told which.
  ingesting?: boolean;
}) {
  const dreaming = activity !== null && activity.level !== FORMULA_LEVEL && activity.loop !== null
    && activity.status === "running";
  const notice = tr(ingesting ? "interface.ingestion_notice"
    : dreaming ? "interface.learning_notice_dreaming" : "interface.learning_notice");
  const back = dreaming
    ? tr("interface.learning_return_dreaming")
    : etaSeconds !== null && etaSeconds >= 60
      ? tr("interface.learning_notice_eta", { eta: waitText(etaSeconds) })
      : tr("interface.learning_return_later");
  const step = activity?.status === "running" ? stepText(activity) : null;
  return (
    <div className="message-wrap assistant welcome-message learning-notice">
      <div className="message">
        <div className="chatbot-message-content">
          <DoctorAvatar />
          <div className="chatbot-message-text">
            {/* Only this paragraph is announced: the step's figures change every few seconds. */}
            <p role="status">{[notice, doingText(activity)].filter(Boolean).join(" ")}</p>
            {step && <p>{step}</p>}
            {queue.length > 0 && (
              <p>{tr("interface.learning_now_next", { levels: queue.map((number) => `L${number}`).join(", ") })}</p>
            )}
            <p>{back}</p>
          </div>
        </div>
        <WritingDoctor />
      </div>
    </div>
  );
}
