import { tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";
import { ReadingDoctor } from "./ReadingDoctor";

// How long the learning still takes, in the words of the learning window.
function waitText(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return tr("interface.learning_eta_minutes", { minutes });
  return tr("interface.learning_eta_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

// Shown above the closed chat: the assistant is studying and cannot be interrupted.
export function LearningNoticeBanner({ etaSeconds }: { etaSeconds: number | null }) {
  return (
    <div className="message-wrap assistant learning-notice">
      <div className="message">
        <div className="chatbot-message-content">
          <DoctorAvatar />
          <p className="chatbot-message-text" role="status">
            {etaSeconds !== null && etaSeconds >= 60
              ? tr("interface.learning_notice_eta", { eta: waitText(etaSeconds) })
              : tr("interface.learning_notice")}
          </p>
        </div>
        <ReadingDoctor />
      </div>
    </div>
  );
}
