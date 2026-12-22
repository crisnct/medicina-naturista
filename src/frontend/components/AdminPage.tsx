import { type KeyboardEvent, type ReactNode, useEffect, useState } from "react";
import { ApiError } from "../api/client";
import type { LocalModelsState } from "../api/types";
import { useLocalModels } from "../hooks/useLocalModels";
import { holdAdminPage } from "../lib/adminPage";
import { followStoredLanguage, locale, tr, useLanguage } from "../lib/texts";
import { AccessPanel, useAccessUsers } from "./AccessControl";
import { isAdmin } from "./AdminSection";
import { ChemblPanel } from "./ChemblControl";
import { HostResources } from "./HostUsage";
import { LevelsPanel } from "./LearningLevels";
import { PoolBand, useLearningPool } from "./LearningPool";
import { LocalModelsTable } from "./LocalModelsList";
import { SourcesPanel } from "./SourcesControl";
import { sourceName, StudyCachePanel, useStudyCache } from "./StudyCacheControl";

type Tab = "learning" | "sources" | "europe_pmc" | "pubmed" | "clinicaltrials" | "ema" | "chembl" | "access" | "models";
// The tab chosen last, kept in this browser. v2: a choice saved while the page had cards does not apply.
const TAB_KEY = "naturist_admin_tab.v2";
const ICONS: Record<Tab, string> = {
  learning: "M12 3 2.500 8 12 13l9.500-5zM4 12.500 12 17l8-4.500M4 17l8 4.500 8-4.500",
  sources: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  europe_pmc: "M4 6c0-1.700 3.600-3 8-3s8 1.300 8 3-3.600 3-8 3-8-1.300-8-3zM4 6v12c0 1.700 3.600 3 8 3s8-1.300 8-3V6M4 12c0 1.700 3.600 3 8 3s8-1.300 8-3",
  pubmed: "M12 6c-2-1.600-5-2-8-2v14c3 0 6 .4 8 2 2-1.600 5-2 8-2V4c-3 0-6 .4-8 2zM12 6v14",
  clinicaltrials: "M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.800 3h10.400a2 2 0 0 0 1.800-3l-5-9V3M7.500 15h9",
  ema: "M12 3 4 6v6c0 4.500 3.400 7.700 8 9 4.600-1.300 8-4.500 8-9V6zM12 8.500v7M8.500 12h7",
  chembl: "M12 3l7.800 4.500v9L12 21l-7.800-4.500v-9zM12 8.500a3.500 3.500 0 1 0 0 7 3.500 3.500 0 0 0 0-7z",
  access: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2 21c0-4 3-6 7-6s7 2 7 6M16 3.500a4 4 0 0 1 0 7M18.500 15.500c2.200.8 3.500 2.600 3.500 5.500",
  models: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
};

function storedTab(): string | null {
  try {
    return localStorage.getItem(TAB_KEY);
  } catch {
    return null;
  }
}

interface TabView {
  id: Tab;
  name: string;
  count?: number;
}

// The page's sections: beside the panel, one under another; on a narrow screen two on a row, between
// the pool and the panel. The arrow keys move between them.
function Tabs({ tabs, chosen, onChoose }: { tabs: TabView[]; chosen: Tab; onChoose: (tab: Tab) => void }) {
  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const next = tabs[(tabs.findIndex((tab) => tab.id === chosen) + step + tabs.length) % tabs.length];
    onChoose(next.id);
    document.getElementById(`admin-tab-${next.id}`)?.focus();
  };
  return (
    <div className="admin-tabs" role="tablist" aria-orientation="vertical" aria-label={tr("interface.admin_tabs_label")} onKeyDown={move}>
      {tabs.map(({ id, name, count }) => (
        <button key={id} type="button" role="tab" id={`admin-tab-${id}`} className="admin-tab" aria-selected={id === chosen}
          aria-controls="admin-panel" tabIndex={id === chosen ? 0 : -1} onClick={() => onChoose(id)}>
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            strokeWidth="1.800" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[id]} /></svg>
          <span>{name}</span>
          {count !== undefined && <span className="admin-count">{count.toLocaleString(locale())}</span>}
        </button>
      ))}
    </div>
  );
}

// The pool on top, under it the section chosen and the tabs.
function AdminTools({ state, failed }: { state: LocalModelsState; failed: boolean }) {
  const learning = state.canLearn === true;
  const cache = state.canClearCache === true;
  const access = state.canManageAccess === true;
  const pool = useLearningPool(learning);
  const europeSearches = useStudyCache("europe_pmc", cache).data?.searches;
  const pubmedSearches = useStudyCache("pubmed", cache).data?.searches;
  const trialSearches = useStudyCache("clinicaltrials", cache).data?.searches;
  const emaSearches = useStudyCache("ema", cache).data?.searches;
  const activeUsers = useAccessUsers(access).data?.users.filter((user) => user.status === "active").length;
  const [stored, setStored] = useState(storedTab);
  const tabs: TabView[] = [
    ...(learning ? [{ id: "learning", name: tr("interface.learning_title") } as const] : []),
    ...(state.canAddSources ? [{ id: "sources", name: tr("interface.admin_sources_title") } as const] : []),
    ...(cache ? [
      { id: "europe_pmc", name: tr("interface.cache_tab", { source: sourceName("europe_pmc") }), count: europeSearches } as const,
      { id: "pubmed", name: tr("interface.cache_tab", { source: sourceName("pubmed") }), count: pubmedSearches } as const,
      { id: "clinicaltrials", name: tr("interface.cache_tab", { source: sourceName("clinicaltrials") }), count: trialSearches } as const,
      { id: "ema", name: tr("interface.cache_tab", { source: sourceName("ema") }), count: emaSearches } as const,
    ] : []),
    ...(state.canLoadChembl ? [{ id: "chembl", name: tr("interface.chembl_tab") } as const] : []),
    ...(access ? [{ id: "access", name: tr("interface.access_title"), count: activeUsers } as const] : []),
    { id: "models", name: tr("interface.local_models_title"), count: state.available ? state.models.length : undefined },
  ];
  const tab = (tabs.find(({ id }) => id === stored) ?? tabs[0]).id;
  const choose = (next: Tab) => {
    setStored(next);
    try {
      localStorage.setItem(TAB_KEY, next);
    } catch {
      // A browser that refuses storage keeps the tab for this page.
    }
  };
  const titled = (panel: ReactNode) => (
    <div className="admin-panel-body">
      <h2>{tabs.find(({ id }) => id === tab)?.name}</h2>
      {panel}
    </div>
  );
  return (
    <>
      {learning ? <PoolBand pool={pool} host={state} /> : <section className="pool"><HostResources state={state} /></section>}
      <div className="admin-sections">
        <section id="admin-panel" className={`admin-panel${tab === tabs[0].id ? " admin-panel-first" : ""}`} role="tabpanel"
          aria-labelledby={`admin-tab-${tab}`}>
          {tab === "learning" && <LevelsPanel pool={pool} />}
          {/* Always there, only hidden: it holds the documents being prepared, and its error window opens
              whatever the tab. */}
          {state.canAddSources && <SourcesPanel hidden={tab !== "sources"} />}
          {(tab === "europe_pmc" || tab === "pubmed" || tab === "clinicaltrials" || tab === "ema")
            && titled(<StudyCachePanel key={tab} source={tab} />)}
          {tab === "chembl" && titled(<ChemblPanel />)}
          {tab === "access" && titled(<AccessPanel />)}
          {tab === "models" && titled(<LocalModelsTable state={state} failed={failed} />)}
        </section>
        <Tabs tabs={tabs} chosen={tab} onChoose={choose} />
      </div>
    </>
  );
}

// The administrator's tools on one page, in its own tab (#/admin). It opens no chat session; anyone
// but the administrator sees only that the page is not theirs, and nothing else is asked of the server.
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
        <span>{tr("interface.admin_badge")}</span>
      </header>
      <AdminTools state={state} failed={query.isError} />
    </main>
  );
}
