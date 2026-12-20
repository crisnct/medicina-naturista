import type { ReactNode } from "react";
import { CommandIcon } from "./LearningControl";

export interface SourcesCommand {
  kind: "play" | "stop";
  text: string;
  title?: string;
  disabled: boolean;
  onClick: () => void;
}

export function SourcesCommandButton({ command }: { command: SourcesCommand }) {
  return (
    <button type="button" className={`learning-command sources-command sources-command-${command.kind}`}
      title={command.title} disabled={command.disabled} onClick={command.onClick}>
      <CommandIcon kind={command.kind} />{command.text}
    </button>
  );
}

// The line that stays on top while the sources scroll under it: where the batch is and the one
// command that fits its state, in the same place from "Process" to "Stop" and back.
export function SourcesBar({ text, end, progress = null, command, children }: {
  text: string;
  // What stands at the line's end when there is no command.
  end?: string;
  // The whole batch's, 0 to 1.
  progress?: number | null;
  command: SourcesCommand | null;
  children?: ReactNode;
}) {
  // Rounded down: 100% only when everything is done.
  const percent = progress === null ? null : Math.floor(Math.min(1, progress) * 100);
  return (
    <div className="sources-bar">
      <div className="source-total">
        <strong role="status">{text}</strong>
        {command ? <SourcesCommandButton command={command} /> : end && <span>{end}</span>}
      </div>
      {percent !== null && (
        <div className="sources-overall">
          <span className="learning-progress" role="progressbar" aria-label={text}
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
            <span style={{ width: `${percent}%` }} />
          </span>
          <strong aria-hidden="true">{percent}%</strong>
        </div>
      )}
      {children}
    </div>
  );
}
