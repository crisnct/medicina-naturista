import { useEffect, useRef, useState } from "react";
import type { LearningError } from "../api/types";
import { tr } from "../lib/texts";
import { levelTitle } from "./LearningControl";

// What the window shows of a failure: from a run's recorded error, or, for a failure before any run
// existed, from the agent's last exit (its code and the log section of the process).
export interface ErrorView {
  title: string;
  error: LearningError | null;
  code: string | null;
  exitCode: number | null;
  finishedUtc: string | null;
  log: string | null;
  // A failure already written as one text (the sources' window): shown and copied as it is; null
  // while it is being read.
  text?: string | null;
}

function fields(view: ErrorView): [string, string][] {
  const error = view.error;
  const rows: [string, string | null | undefined][] = [
    [tr("interface.learning_error_level"), error?.level ? levelTitle(error.level) : null],
    [tr("interface.learning_error_language"), error?.language?.toUpperCase()],
    [tr("interface.learning_error_run"), error?.runId !== null && error?.runId !== undefined ? String(error.runId) : null],
    [tr("interface.learning_error_step"), error?.step],
    [tr("interface.learning_error_progress"),
      error?.unitsTotal ? `${error.unitsDone ?? 0} / ${error.unitsTotal}` : null],
    [tr("interface.learning_error_model"), error?.model],
    [tr("interface.learning_error_time"), error?.timeUtc ?? view.finishedUtc],
    [tr("interface.learning_error_exit_code"), view.exitCode !== null ? String(view.exitCode) : null],
    [tr("interface.learning_error_environment"),
      error ? `Python ${error.python} · ${error.host} · PID ${error.pid}` : null],
  ];
  return rows.filter((row): row is [string, string] => row[1] !== null && row[1] !== undefined && row[1] !== "");
}

// The whole text, for "Copy all".
function plainText(view: ErrorView): string {
  if (view.text !== undefined) return view.text ?? "";
  const error = view.error;
  const parts = [view.title, ...fields(view).map(([label, value]) => `${label}: ${value}`)];
  const code = error?.code ?? view.code;
  if (code) parts.push(`${tr("interface.learning_error_code")}: ${code}`);
  if (error) parts.push("", `${error.type}: ${error.message}`, "", error.trace);
  if (view.log) parts.push("", tr("interface.learning_error_log"), view.log);
  return parts.join("\n");
}

// A modal with the failure's details: the header and the buttons stay, only the details scroll.
export function LearningErrorDialog({ view, onClose }: { view: ErrorView; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [copied, setCopied] = useState<"copied" | "failed" | null>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    return () => {
      if (typeof dialog.close === "function") dialog.close();
    };
  }, []);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(plainText(view));
      setCopied("copied");
    } catch {
      setCopied("failed");
    }
  };
  const error = view.error;
  const code = error?.code ?? view.code;
  return (
    <dialog ref={ref} className="learning-error-dialog" aria-labelledby="learning-error-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <header className="learning-error-header">
        <h2 id="learning-error-title">{view.title}</h2>
        <dl className="learning-error-fields">
          {fields(view).map(([label, value]) => (
            <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
          ))}
        </dl>
      </header>
      <div className="learning-error-body" tabIndex={0}>
        {view.text === null && <p role="status">{tr("interface.sources_error_loading")}</p>}
        {view.text && <pre className="learning-error-trace">{view.text}</pre>}
        {code && <p className="learning-error-code"><strong>{tr("interface.learning_error_code")}:</strong> {code}</p>}
        {error && <p className="learning-error-message">{error.type}: {error.message}</p>}
        {error && <pre className="learning-error-trace">{error.trace}</pre>}
        {view.log && (
          <>
            <h3>{tr("interface.learning_error_log")}</h3>
            <pre className="learning-error-trace">{view.log}</pre>
          </>
        )}
      </div>
      <footer className="learning-error-footer">
        {copied === "failed" && <p className="learning-error-copy-failed" role="alert">{tr("interface.sources_error_copy_failed")}</p>}
        <button type="button" className="secondary-button" disabled={view.text === null} onClick={() => void copy()}>
          {copied === "copied" ? tr("interface.learning_error_copied") : tr("interface.learning_error_copy")}
        </button>
        <button type="button" className="secondary-button" onClick={onClose}>{tr("interface.learning_error_close")}</button>
      </footer>
    </dialog>
  );
}
