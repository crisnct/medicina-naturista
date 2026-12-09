import { tr } from "../lib/texts";

// How long the learning still takes, in the words of the learning window.
function waitText(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return tr("interface.learning_eta_minutes", { minutes });
  return tr("interface.learning_eta_hours", { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

// Shown above the closed chat: the assistant is studying and cannot be interrupted.
export function LearningNoticeBanner({ etaSeconds }: { etaSeconds: number | null }) {
  const name = tr("interface.hero_doctor_name");
  return (
    <p className="learning-notice-banner" role="status">
      {etaSeconds !== null && etaSeconds >= 60
        ? tr("interface.learning_notice_eta", { name, eta: waitText(etaSeconds) })
        : tr("interface.learning_notice", { name })}
    </p>
  );
}
