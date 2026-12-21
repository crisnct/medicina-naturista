import { type MouseEvent, useEffect, useState } from "react";
import type { LocalModelsState } from "../api/types";
import { useLearning } from "../hooks/useLearning";
import { ADMIN_TARGET, adminPageOpen, adminPageUrl } from "../lib/adminPage";
import { tr } from "../lib/texts";
import { learningFailed, learningSummary, learningTone, useFinishedChime } from "./LearningControl";
import { sourcesFailed, sourcesSummary, useSources } from "./SourcesControl";

// Whether the viewer is the administrator: the server sends these only to them.
export function isAdmin(state: LocalModelsState | undefined): boolean {
  return Boolean(state?.canLearn || state?.canAddSources || state?.canManageAccess || state?.canClearCache);
}

// The admin's link to the administration page, above the window of local models: it opens the page
// in its own tab (a second click brings that tab back) and shows the short state of the learning and
// of the new sources. While that tab is closed, a failure turns the section red and a finished level
// plays the chime here; while it is open, the alerts show only there.
export function AdminSection({ state }: { state: LocalModelsState }) {
  const learning = useLearning(false, state.canLearn === true);
  const sources = useSources(false, state.canAddSources === true);
  const [pageOpen, setPageOpen] = useState(false);
  useFinishedChime(learning.data, adminPageOpen);
  // Asked again with every reading of the state.
  useEffect(() => {
    let current = true;
    void adminPageOpen().then((open) => { if (current) setPageOpen(open); });
    return () => { current = false; };
  }, [learning.dataUpdatedAt, sources.dataUpdatedAt]);

  const tone = learningTone(learning.data);
  const learningText = learningSummary(learning.data);
  const sourcesText = sourcesSummary(sources.data);
  const sourcesStatus = sources.data?.batch?.status;
  const sourcesWorking = sourcesStatus === "uploading" || sourcesStatus === "running" || sourcesStatus === "stopping";
  const failed = !pageOpen && (learningFailed(learning.data) || sourcesFailed(sources.data));
  const active = tone?.tone ?? (sourcesWorking ? "index" : null);
  const open = (event: MouseEvent<HTMLAnchorElement>) => {
    // A plain click opens the page's tab or brings it back; any other click is the browser's.
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    window.open(adminPageUrl(), ADMIN_TARGET)?.focus();
  };
  return (
    <a className={`learning-button admin-section${failed ? " admin-section-failed"
      : active ? ` learning-button-active learning-button-${active}` : ""}`}
      href={adminPageUrl()} target={ADMIN_TARGET} title={tr("interface.admin_section_open")} onClick={open}>
      <span aria-hidden="true">🛠️</span>
      <span className="learning-button-text">
        <span className="learning-button-title">{tr("interface.admin_section_title")}</span>
        {learningText && (
          <>
            <span className="admin-section-line">{tr("interface.learning_title")}{tone ? ` - ${tone.name}` : ""}</span>
            <span className="learning-button-state">{learningText}</span>
          </>
        )}
        {sourcesText && (
          <span className="learning-button-state">{tr("interface.admin_section_sources", { state: sourcesText })}</span>
        )}
      </span>
    </a>
  );
}
