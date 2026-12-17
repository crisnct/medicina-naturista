import { useState } from "react";
import { useLocalModels } from "../hooks/useLocalModels";
import { tr } from "../lib/texts";
import { AccessLicense } from "./AccessLicense";
import { AdminSection, isAdmin } from "./AdminSection";
import { LocalModelsList } from "./LocalModelsList";

const OPEN_KEY = "naturist_local_models_open";
// Below this width the window would cover the chat, so it starts as the pill there.
const NARROW_QUERY = "(max-width: 640px)";

function initiallyOpen(): boolean {
  try {
    if (window.matchMedia?.(NARROW_QUERY).matches) return false;
    return localStorage.getItem(OPEN_KEY) !== "0";
  } catch {
    return true;
  }
}

// The local AI models in memory right now, fixed at the lower right; collapsible into a pill. The
// admin's link to the administration page sits above it, whether the window is open or not.
export function LocalModelsDock({ accessExpiresAt }: { accessExpiresAt: string | null }) {
  const [open, setOpen] = useState(initiallyOpen);
  const query = useLocalModels();
  const state = query.data;
  const models = state?.available ? state.models : [];

  const toggle = (next: boolean) => {
    setOpen(next);
    try {
      localStorage.setItem(OPEN_KEY, next ? "1" : "0");
    } catch {
      // A browser that refuses storage still collapses the window for this page.
    }
  };

  const admin = state !== undefined && isAdmin(state) && <AdminSection state={state} />;
  const license = <AccessLicense expiresAt={accessExpiresAt} />;
  if (!open) {
    return (
      <div className="local-dock-stack">
        {admin}
        {license}
        <button type="button" className="local-models-pill" aria-expanded="false"
          aria-label={tr("interface.local_models_toggle_open")} title={tr("interface.local_models_title")}
          onClick={() => toggle(true)}>
          <span aria-hidden="true">🧠</span>
          {state?.available && <span className="local-models-count">{models.length}</span>}
        </button>
      </div>
    );
  }

  return (
    <div className="local-dock-stack">
      {admin}
      {license}
      <aside className="local-models-dock" aria-label={tr("interface.local_models_title")}>
        <header className="local-models-header">
          <h2>{tr("interface.local_models_title")}</h2>
          <button type="button" className="local-models-collapse" aria-expanded="true"
            aria-label={tr("interface.local_models_toggle_close")} title={tr("interface.local_models_toggle_close")}
            onClick={() => toggle(false)}>
            <span aria-hidden="true">−</span>
          </button>
        </header>
        <LocalModelsList state={state} failed={query.isError} />
      </aside>
    </div>
  );
}
