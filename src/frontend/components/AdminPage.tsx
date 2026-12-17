import { useEffect, useState } from "react";
import { ApiError } from "../api/client";
import { useLocalModels } from "../hooks/useLocalModels";
import { holdAdminPage } from "../lib/adminPage";
import { followStoredLanguage, tr, useLanguage } from "../lib/texts";
import { AccessPanel, useAccessUsers } from "./AccessControl";
import { AdminCard } from "./AdminCard";
import { isAdmin } from "./AdminSection";
import { GpuTemperature } from "./GpuTemperature";
import { HostUsage } from "./HostUsage";
import { LearningPanel } from "./LearningControl";
import { LocalModelsList } from "./LocalModelsList";
import { SourcesPanel } from "./SourcesControl";
import { StudyCachePanel, useStudyCache } from "./StudyCacheControl";

type Tab = "cache" | "access";
// The tab chosen in the last card, kept in this browser like the state of the local models window.
const TAB_KEY = "naturist_admin_tab";

function storedTab(): Tab {
  try {
    return localStorage.getItem(TAB_KEY) === "access" ? "access" : "cache";
  } catch {
    return "cache";
  }
}

// The studies cache and the users' access share one card with two tabs; each tab carries its
// number (the cached searches, the active users).
function CacheAndAccess({ cache, access }: { cache: boolean; access: boolean }) {
  const [chosen, setChosen] = useState<Tab>(storedTab);
  const searches = useStudyCache(cache).data?.searches;
  const active = useAccessUsers(access).data?.users.filter((user) => user.status === "active").length;
  const tab: Tab = chosen === "access" ? (access ? "access" : "cache") : (cache ? "cache" : "access");
  const choose = (next: Tab) => {
    setChosen(next);
    try {
      localStorage.setItem(TAB_KEY, next);
    } catch {
      // A browser that refuses storage keeps the tab for this page.
    }
  };
  const button = (name: Tab, label: string, count: number | undefined) => (
    <button type="button" role="tab" id={`admin-tab-${name}`} className="admin-tab" aria-selected={tab === name}
      aria-controls="admin-tab-panel" onClick={() => choose(name)}>
      {label}
      {count !== undefined && <span className="admin-count">{count}</span>}
    </button>
  );
  return (
    <section className="admin-card admin-tabs-card">
      <div className="admin-tabs" role="tablist" aria-label={tr("interface.admin_tabs_label")}>
        {cache && button("cache", tr("interface.cache_dialog_title"), searches)}
        {access && button("access", tr("interface.access_title"), active)}
      </div>
      <div id="admin-tab-panel" role="tabpanel" aria-labelledby={`admin-tab-${tab}`}>
        {tab === "cache" ? <StudyCachePanel /> : <AccessPanel />}
      </div>
    </section>
  );
}

// The administrator's tools on one page, in its own tab (#/admin): the multilevel learning on the
// left; the host's resources, the local models, the new sources, and the studies cache with the
// users' access on the right. It opens no chat session; anyone but the administrator sees only that
// the page is not theirs, and nothing else is asked of the server.
export function AdminPage() {
  const language = useLanguage();
  const query = useLocalModels();
  const state = query.data;

  // The chat's page asks about this lock before it plays the chime or turns its section red.
  useEffect(holdAdminPage, []);
  // No selector here: the language is the chat's, and changes with it.
  useEffect(followStoredLanguage, []);
  useEffect(() => {
    document.title = tr("interface.admin_page_title");
  }, [language]);

  // A refusal (no admin cookie and no access code) closes the page; a request that only failed
  // keeps what is on it.
  const refused = query.error instanceof ApiError && query.error.status === 403;
  if (state === undefined && !query.isError) {
    return <main className="admin-page" lang={language}><span className="loader" aria-hidden="true" /></main>;
  }
  if (state === undefined || refused || !isAdmin(state)) {
    return (
      <main className="admin-page admin-page-refused" lang={language}>
        <p role="alert">{tr("interface.admin_only")}</p>
        <a className="legal-back" href={import.meta.env.BASE_URL}>← {tr("interface.legal_back")}</a>
      </main>
    );
  }
  return (
    <main className="admin-page" lang={language}>
      <header className="admin-header">
        <h1>{tr("interface.admin_page_title")}</h1>
        <span className="admin-badge">{tr("interface.admin_badge")}</span>
      </header>
      <div className={`admin-grid${state.canLearn ? "" : " admin-grid-one"}`}>
        {state.canLearn && <LearningPanel />}
        <div className="admin-side">
          <div className="admin-side-top">
            <AdminCard className="admin-resources" title={tr("interface.admin_resources_title")}
              end={<GpuTemperature celsius={state.gpuTemperatureC} />}>
              <HostUsage state={state} />
            </AdminCard>
            <AdminCard className="admin-models" title={tr("interface.local_models_title")}>
              <LocalModelsList state={state} failed={query.isError} />
            </AdminCard>
          </div>
          {state.canAddSources && <SourcesPanel />}
          {(state.canClearCache || state.canManageAccess) && (
            <CacheAndAccess cache={state.canClearCache === true} access={state.canManageAccess === true} />
          )}
        </div>
      </div>
    </main>
  );
}
