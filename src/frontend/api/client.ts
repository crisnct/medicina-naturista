import { getLanguage, tr, type Language } from "../lib/texts";
import type {
  AccessPeriod,
  AccessStatus,
  AccessUsers,
  CategoriesResponse,
  ChemblState,
  ClassificationResponse,
  ConditionResponse,
  EmbeddingModelStatus,
  HerbEvidencePage,
  LocalModelRuntime,
  LocalModelsState,
  LearningState,
  DreamsGraphSubjects,
  GraphShow,
  GraphSubjects,
  LinksGraphSubjects,
  PairArticles,
  PublishedGraph,
  AdminNotice,
  HerbEvidenceKind,
  HerbSafetyPage,
  KnowledgeAncestorsPage,
  KnowledgeFilters,
  KnowledgeItemsPage,
  KnowledgeSourcesPage,
  SubstanceLevelFilters,
  SubstanceLevelPage,
  SubstanceMicrobeFilters,
  SubstanceMicrobesPage,
  ReportGeneration,
  StudyCacheState,
  StudySource,
  MessagesResponse,
  GenerationLimits,
  ReportEffort,
  ReportModel,
  ReportModelsResponse,
  ReportBatchEstimate,
  ReportDurationEstimate,
  ReportOutputRecommendation,
  SearchSignals,
  SendMessageResponse,
  SessionResponse,
  LearningNotice,
  StartupStatus,
  ResourceDecision,
  NewSource,
  SourcesState,
} from "./types";
import type { JobName, LevelName } from "../lib/levels";
import { claimTab, releaseTab } from "../lib/tabLease";
import { CONSENT_VERSION, clearConsent, consentId, hasValidConsent, storeConsent } from "../lib/consent";

// Each loaded document owns a new conversation, including after a hard reload.
// Keep the identity in memory so retries within this page use the same session.
let tabId = crypto.randomUUID();
// Unload requests still identify their document, so delayed cleanup cannot
// close another document's session.
const PAGE_ID = crypto.randomUUID();
let sessionAdmitted = false;

function getTabId(): string {
  return tabId;
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string, public retryAfter?: number) {
    super(message);
    this.name = "ApiError";
  }
}

// Told when the server refuses a request for lack of a valid access code (missing, expired or
// revoked): the conversation then closes (hooks/useAccess).
const accessListeners = new Set<() => void>();

export function onAccessRequired(listener: () => void): () => void {
  accessListeners.add(listener);
  return () => { accessListeners.delete(listener); };
}

// Told when the server finds no valid consent for this browser: the stored one is dropped and the
// consent screen shows again (hooks/useAccess).
const consentListeners = new Set<() => void>();

export function onConsentRequired(listener: () => void): () => void {
  consentListeners.add(listener);
  return () => { consentListeners.delete(listener); };
}

// The access ended: the server refuses this page's session from now on, so nothing is sent to it.
export function forgetSession(): void {
  sessionAdmitted = false;
}

// Vite's own base path (PUBLIC_BASE_PATH at build time — see vite.config.ts),
// e.g. "/medicina/" behind the nginx/Caddy sub-path deployment, or "/" at the
// domain root. Every API call must be prefixed with it too: unlike asset URLs
// (which Vite rewrites automatically), a hand-written fetch("/api/...") is an
// absolute path from the DOMAIN root, not from the app's own mount point — it
// would reach the reverse proxy's root location instead of this app's.
const API_BASE = import.meta.env.BASE_URL.replace(/\/$/, "");

export function herbImageUrl(herbId: number): string {
  return `${API_BASE}/api/herb-images/${herbId}`;
}

const ACCESS_PATH = "/api/access";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-App-Language": getLanguage(),
      "X-Tab-Id": getTabId(),
      "X-Page-Id": PAGE_ID,
      // Harmless everywhere else; tells an ngrok free-tier tunnel (used for
      // quick live testing) to skip its browser-warning interstitial for
      // fetch/XHR calls instead of returning its own 401 in front of the app.
      "ngrok-skip-browser-warning": "true",
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail : detail?.message;
    // A refused code on the consent screen is that screen's own error.
    if (detail?.code === "ACCESS_REQUIRED" && path !== ACCESS_PATH) accessListeners.forEach((listener) => listener());
    if (detail?.code === "CONSENT_REQUIRED") {
      clearConsent();
      consentListeners.forEach((listener) => listener());
    }
    throw new ApiError(response.status, message ?? tr("interface.api_unexpected_error"), detail?.code, Number(response.headers.get("Retry-After")) || undefined);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

// The administrator's changes of the users' access carry the CSRF token of the owner's page.
async function changeAccess(path: string, method: "POST" | "DELETE", body: object = {}): Promise<AccessUsers> {
  const { csrfToken } = await request<{ csrfToken: string }>("/api/owner");
  return request<AccessUsers>(`/api/admin/access-users${path}`, {
    method,
    headers: { "X-CSRF-Token": csrfToken },
    ...(method === "POST" ? { body: JSON.stringify(body) } : {}),
    signal: AbortSignal.timeout(15000),
  });
}

// A change of the administrator's new sources, with the CSRF token of the owner's page.
async function changeSources(path: string, method: "POST" | "DELETE", body?: object): Promise<SourcesState> {
  const { csrfToken } = await request<{ csrfToken: string }>("/api/owner");
  return request<SourcesState>(`/api/admin/sources/batches${path}`, {
    method,
    headers: { "X-CSRF-Token": csrfToken },
    ...(body ? { body: JSON.stringify(body) } : {}),
    signal: AbortSignal.timeout(60000),
  });
}

export const api = {
  ownerCsrfToken: async () => (await request<{ csrfToken: string }>("/api/owner", { signal: AbortSignal.timeout(15000) })).csrfToken,
  // `places` also asks for the corpus folders and files, which the sources card reads when it opens.
  getSources: (places: boolean, signal?: AbortSignal) => request<SourcesState>(`/api/admin/sources${places ? "?places=true" : ""}`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(30000)]) : AbortSignal.timeout(30000),
  }),
  createSourceBatch: (sources: NewSource[]) => changeSources("", "POST", { sources }),
  // More sources for a batch that exists, also while it is processed.
  addSources: (batchId: string, sources: NewSource[]) => changeSources(`/${batchId}/sources`, "POST", { sources }),
  // One piece of one file; a piece that takes longer than five minutes is sent again.
  sendSourcePiece: (batchId: string, source: number, file: number, offset: number, piece: Blob, csrfToken: string, signal: AbortSignal) =>
    request<{ received: number }>(`/api/admin/sources/batches/${batchId}/sources/${source}/files/${file}?offset=${offset}`, {
      method: "PUT",
      body: piece,
      headers: { "Content-Type": "application/octet-stream", "X-CSRF-Token": csrfToken },
      signal: AbortSignal.any([signal, AbortSignal.timeout(300000)]),
    }),
  // The sources whose upload is complete: they join the process at work, or start one.
  startSources: (batchId: string, sources: number[]) => changeSources(`/${batchId}/start`, "POST", { sources }),
  setSourcesShutdown: (batchId: string, shutdown: boolean) => changeSources(`/${batchId}/shutdown`, "POST", { shutdown }),
  stopSources: (batchId: string) => changeSources(`/${batchId}/stop`, "POST"),
  // null: every source not published yet.
  retrySource: (batchId: string, source: number | null) => changeSources(`/${batchId}/retry`, "POST", { source }),
  // null: the whole batch with its files; what is published stays in the library.
  discardSource: (batchId: string, source: number | null) =>
    changeSources(`/${batchId}${source === null ? "" : `?source=${source}`}`, "DELETE"),
  getSourceErrors: (batchId: string, signal?: AbortSignal) => request<{ text: string }>(`/api/admin/sources/batches/${batchId}/errors`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(30000)]) : AbortSignal.timeout(30000),
  }),
  getAccess: () => request<AccessStatus>(ACCESS_PATH, { signal: AbortSignal.timeout(10000) }),
  // The server keeps a valid code in a cookie no script can read, until the code expires.
  enterAccess: (code: string) => request<AccessStatus>(ACCESS_PATH, {
    method: "POST", body: JSON.stringify({ code }), signal: AbortSignal.timeout(15000),
  }),
  // "Delete my data": the server removes the code's cookie from this browser.
  leaveAccess: () => request<void>(ACCESS_PATH, { method: "DELETE", signal: AbortSignal.timeout(15000) }),
  getAccessUsers: (signal?: AbortSignal) => request<AccessUsers>("/api/admin/access-users", {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  addAccessUser: (name: string, period: AccessPeriod) => changeAccess("", "POST", { name, period }),
  renewAccessUser: (id: number, period: AccessPeriod) => changeAccess(`/${id}/renew`, "POST", { period }),
  revokeAccessUser: (id: number) => changeAccess(`/${id}/revoke`, "POST"),
  deleteAccessUser: (id: number) => changeAccess(`/${id}`, "DELETE"),
  changeLanguage: (language: Language) => request<{ language: Language }>("/api/language", { method: "POST", headers: { "X-App-Language": language } }),
  getStartup: () => request<StartupStatus>("/api/startup", { signal: AbortSignal.timeout(10000) }),
  getLearningNotice: () => request<LearningNotice>("/api/learning-notice", { signal: AbortSignal.timeout(10000) }),
  getSession: async () => {
    while (!await claimTab(getTabId())) {
      tabId = crypto.randomUUID();
    }
    try {
      const session = await request<SessionResponse>("/api/session");
      sessionAdmitted = true;
      // A consent still valid in this browser covers the new session too.
      if (hasValidConsent()) await api.sendConsent().catch(() => {});
      return session;
    } catch (error) {
      if (!sessionAdmitted) releaseTab();
      throw error;
    }
  },
  // The three boxes of the consent screen were ticked: the server's session records the accepted
  // version. Without an identifier the server records the consent as proof and returns its own,
  // which this browser keeps; with one, the server checks it is on record.
  sendConsent: async () => {
    const answer = await request<{ consentId: string | null }>("/api/session/consent", {
      method: "POST",
      body: JSON.stringify({
        termsAccepted: true, healthDataAccepted: true, adultConfirmed: true, version: CONSENT_VERSION,
        consentId: consentId(),
      }),
    });
    if (answer.consentId && answer.consentId !== consentId()) storeConsent(answer.consentId);
  },
  // The user accepted on the screen: keep it and tell the session, if it already exists (otherwise
  // getSession sends it as soon as the session does).
  acceptConsent: async () => {
    storeConsent();
    if (sessionAdmitted) await api.sendConsent();
  },
  // The language is the one the caller means, not the current one: refetching a cached entry of
  // another language must not return the current language's tree.
  getCategories: (language?: Language) =>
    request<CategoriesResponse>("/api/categories", language ? { headers: { "X-App-Language": language } } : undefined),
  getHerbEvidence: (groupId: string, conditionId: number | null, offset: number, signal: AbortSignal, evidenceKind: HerbEvidenceKind = "positive") => {
    const query = new URLSearchParams({ offset: String(offset) });
    if (evidenceKind !== "positive") query.set("evidenceKind", evidenceKind);
    if (conditionId !== null) query.set("conditionId", String(conditionId));
    return request<HerbEvidencePage>(`/api/herb-evidence/${encodeURIComponent(groupId)}?${query}`, { signal });
  },
  getKnowledgeLevel: (level: LevelName,language: Language, version: string, filters: KnowledgeFilters, offset: number, signal: AbortSignal) => {
    const query = new URLSearchParams({ language, version, offset: String(offset) });
    if (filters.kind) query.set("kind", filters.kind);
    if (filters.subject) query.set("subject", filters.subject);
    if (filters.query) query.set("q", filters.query);
    if (filters.relevance) query.set("relevance", filters.relevance);
    if (filters.dossier) query.set("dossier", filters.dossier);
    return request<KnowledgeItemsPage>(`/api/knowledge/${level}?${query}`, { signal });
  },
  getSubstanceMicrobes: (version: string, filters: SubstanceMicrobeFilters, offset: number, signal: AbortSignal) => {
    const query = new URLSearchParams({ version, offset: String(offset) });
    if (filters.kind) query.set("kind", filters.kind);
    if (filters.subject) query.set("subject", filters.subject);
    if (filters.query) query.set("q", filters.query);
    return request<SubstanceMicrobesPage>(`/api/substance-microbes?${query}`, { signal });
  },
  getSubstanceLevel: (version: string, language: Language, filters: SubstanceLevelFilters, offset: number, signal: AbortSignal) => {
    const query = new URLSearchParams({ version, language, offset: String(offset) });
    if (filters.activity) query.set("activity", filters.activity);
    if (filters.query) query.set("q", filters.query);
    return request<SubstanceLevelPage>(`/api/substances?${query}`, { signal });
  },
  getKnowledgeSources: (itemId: number, language: Language, offset: number, signal: AbortSignal) =>
    request<KnowledgeSourcesPage>(`/api/knowledge/items/${itemId}/sources?${new URLSearchParams({ language, offset: String(offset) })}`, { signal }),
  getKnowledgeAncestors: (itemId: number, language: Language, level: LevelName | null, offset: number, signal: AbortSignal) => {
    const query = new URLSearchParams({ language, offset: String(offset) });
    if (level !== null) query.set("level", level);
    return request<KnowledgeAncestorsPage>(`/api/knowledge/items/${itemId}/ancestors?${query}`, { signal });
  },
  getReportModels: () => request<ReportModelsResponse>("/api/report-models"),
  getHerbSafety: (groupId: string, offset: number, signal: AbortSignal) =>
    request<HerbSafetyPage>(`/api/herb-safety/${encodeURIComponent(groupId)}?${new URLSearchParams({ offset: String(offset) })}`, { signal }),
  getReportDurationEstimate: (model: ReportModel, characters: number, signal: AbortSignal, effort?: ReportEffort) =>
    request<ReportDurationEstimate>(`/api/report-duration-estimate?${new URLSearchParams({ model, characters: String(characters), ...(effort ? { effort } : {}) })}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
    }),
  getReportOutputRecommendation: (model: ReportModel, effort: ReportEffort | undefined, signal: AbortSignal) =>
    request<ReportOutputRecommendation>(`/api/report-output-recommendation?${new URLSearchParams({ model, ...(effort ? { effort } : {}) })}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
    }),
  getReportBatchEstimate: (searchId: string, minScore: number, model: ReportModel, effort: ReportEffort | undefined, limits: Partial<GenerationLimits> | undefined, signal: AbortSignal) => {
    const query = new URLSearchParams({ model, minScore: String(minScore) });
    if (effort) query.set("effort", effort);
    if (limits?.batchMaxChars !== undefined) query.set("batchMaxChars", String(limits.batchMaxChars));
    if (limits?.batchWorkers !== undefined) query.set("batchWorkers", String(limits.batchWorkers));
    if (limits?.maxOutputTokens !== undefined) query.set("maxOutputTokens", String(limits.maxOutputTokens));
    if (limits?.thinkingTokens !== undefined) query.set("thinkingTokens", String(limits.thinkingTokens));
    return request<ReportBatchEstimate>(`/api/searches/${encodeURIComponent(searchId)}/report-batches?${query}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
    });
  },
  sendMessage: (message: string, categories: string[], signals: SearchSignals) =>
    request<SendMessageResponse>("/api/messages", {
      method: "POST",
      body: JSON.stringify({ message, categories, signals, messageId: crypto.randomUUID() }),
    }),
  // Classify the accepted message before any content search or external delivery.
  // After loadClassifierModel the chat asks again with modelLoaded, so the server goes on whatever
  // the load did.
  classifyMessage: (revision: number, modelLoaded = false) => request<ClassificationResponse>("/api/classify", {
    method: "POST",
    headers: { "X-Context-Revision": String(revision), ...(modelLoaded ? { "X-Classifier-Model-Loaded": "1" } : {}) },
  }),
  // Whether Ollama holds the local classifier, and its load (it leaves after the message's last call).
  getClassifierModel: () => request<EmbeddingModelStatus>("/api/classifier-model"),
  loadClassifierModel: () => request<EmbeddingModelStatus>("/api/classifier-model/load", { method: "POST" }),
  // Asks the AI for the condition the dictionary does not know; only called
  // when classifyMessage() said identifyCondition. Its startSearch says whether
  // the retrieval should follow.
  identifyCondition: (revision?: number) => request<ConditionResponse>("/api/condition", {
    method: "POST", headers: revision === undefined ? {} : { "X-Context-Revision": String(revision) },
  }),
  // Slower retrieval step for the health problem/categories the previous
  // message/classification calls stored on the session, when routing permits it.
  // Before a semantic search: whether Ollama holds the question model, and loading it when it does
  // not, so the chat can say why the first question after an Ollama restart waits.
  getEmbeddingModel: () => request<EmbeddingModelStatus>("/api/embedding-model"),
  loadEmbeddingModel: () => request<EmbeddingModelStatus>("/api/embedding-model/load", { method: "POST" }),
  // The admin's studies cache of one source: what it holds, and its invalidation (null: all of it).
  // Emptying one source leaves the other's cache.
  getStudyCache: (language: string, source: StudySource, signal?: AbortSignal) => request<StudyCacheState>(`/api/study-cache?language=${encodeURIComponent(language)}&source=${source}`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  clearStudyCache: (language: string, source: StudySource, conditionId: number | null) => request<StudyCacheState>(`/api/study-cache/clear?language=${encodeURIComponent(language)}&source=${source}`, {
    method: "POST", body: JSON.stringify({ conditionId }), signal: AbortSignal.timeout(30000),
  }),
  // The admin's ChEMBL data: what is stored, and its download, which goes on after the answer.
  getChembl: (signal?: AbortSignal) => request<ChemblState>("/api/admin/chembl", {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  downloadChembl: () => request<ChemblState>("/api/admin/chembl/download", {
    method: "POST", signal: AbortSignal.timeout(30000),
  }),
  // The admin's unload of one model from the window; answers the window's fresh state.
  unloadLocalModel: (runtime: LocalModelRuntime, id: string) => request<LocalModelsState>("/api/local-models/unload", {
    method: "POST", body: JSON.stringify({ runtime, id }),
  }),
  // The local AI models in memory and their RAM/VRAM split, for the floating window.
  getLocalModels: (signal?: AbortSignal) => request<LocalModelsState>("/api/local-models", {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  // The admin's multilevel learning: the levels' state and the pool of levels to run.
  getLearning: (signal?: AbortSignal) => request<LearningState>("/api/learning", {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  // Levels that join the pool; they run only while it is on.
  // `sizes`: the dataset size chosen per level; a level without one runs on all its data.
  // `ranking`: what ranks the links' new hypotheses, the KGE or Adamic-Adar.
  // `studies`: the levels that check the scientific studies of their hypotheses.
  addToPool: ({ levels, includeLower, confirmRemoval, sizes, ranking, studies }: {
    levels: JobName[]; includeLower: boolean; confirmRemoval: boolean; sizes: Partial<Record<JobName, number>>;
    ranking: "kge" | "adamic_adar"; studies: JobName[];
  }) => request<LearningState>("/api/learning/pool", {
    method: "POST",
    body: JSON.stringify({
      levels, include_lower: includeLower, confirm_removal: confirmRemoval, sizes, ranking, studies,
    }),
    signal: AbortSignal.timeout(30000),
  }),
  // Null takes out every level that waits; a named level at work is stopped, its progress saved.
  removeFromPool: (levels: JobName[] | null) => request<LearningState>("/api/learning/pool/remove", {
    method: "POST",
    body: JSON.stringify(levels === null ? { waiting: true } : { levels }),
    signal: AbortSignal.timeout(30000),
  }),
  // The waiting levels in the order the admin dragged them into.
  orderPool: (levels: JobName[]) => request<LearningState>("/api/learning/pool/order", {
    method: "POST",
    body: JSON.stringify({ levels }),
    signal: AbortSignal.timeout(30000),
  }),
  startPool: () => request<LearningState>("/api/learning/start", {
    method: "POST",
    // A start may first stop an idle vLLM report server to free the GPU.
    signal: AbortSignal.timeout(60000),
  }),
  stopPool: () => request<LearningState>("/api/learning/stop", {
    method: "POST",
    signal: AbortSignal.timeout(30000),
  }),
  // The published facts graph for "Vizualizare graf": what can be chosen, then the graph itself, whole
  // or around a product or a condition ("herb:<id>", "condition:<id>").
  getGraphSubjects: (language: string, signal: AbortSignal) =>
    request<GraphSubjects>(`/api/learning/graph/subjects?language=${encodeURIComponent(language)}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    }),
  getGraph: (subject: string | null, signal: AbortSignal) =>
    request<PublishedGraph>(`/api/learning/graph${subject === null ? "" : `?subject=${encodeURIComponent(subject)}`}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
    }),
  // The same for the links: its pairs product -> condition, filtered by `show`.
  getLinksGraphSubjects: (language: string, signal: AbortSignal) =>
    request<LinksGraphSubjects>(`/api/learning/graph/subjects?level=links&language=${encodeURIComponent(language)}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    }),
  getLinksGraph: (subject: string | null, show: GraphShow, signal: AbortSignal) => {
    const query = new URLSearchParams({ level: "links", show, ...(subject === null ? {} : { subject }) });
    return request<PublishedGraph>(`/api/learning/graph?${query}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
    });
  },
  // The same for the dreams: filtered by the tribunal's verdict, and one dream ("dream:<id>") too.
  getDreamsGraphSubjects: (language: string, signal: AbortSignal) =>
    request<DreamsGraphSubjects>(`/api/learning/graph/subjects?level=dreams&language=${encodeURIComponent(language)}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    }),
  getDreamsGraph: (subject: string | null, show: GraphShow, signal: AbortSignal) => {
    const query = new URLSearchParams({ level: "dreams", show, ...(subject === null ? {} : { subject }) });
    return request<PublishedGraph>(`/api/learning/graph?${query}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
    });
  },
  // The articles the three evidence sources find for one pair, asked live (the administrator's).
  getPairArticles: (kind: string, id: string, substance: string, language: string, signal: AbortSignal) => {
    const query = new URLSearchParams({ language, kind, id, substance });
    return request<PairArticles>(`/api/evidence/articles?${query}`, {
      signal: AbortSignal.any([signal, AbortSignal.timeout(90000)]),
    });
  },
  // The "shut down when the pool ends" box.
  setLearningShutdown: (shutdown: boolean) => request<LearningState>("/api/learning/shutdown", {
    method: "POST",
    body: JSON.stringify({ shutdown }),
    signal: AbortSignal.timeout(30000),
  }),
  // A run of the links waiting for GPU memory before its KGE training measures it again.
  retryLearning: () => request<LearningState>("/api/learning/retry", {
    method: "POST",
    signal: AbortSignal.timeout(30000),
  }),
  // The application's messages for the admin: each is handed out once, in the interface language.
  getAdminNotices: (language: string, signal?: AbortSignal) => request<{ notices: AdminNotice[] }>(`/api/admin/notices?language=${encodeURIComponent(language)}`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  markAdminNoticeRead: (id: number) => request<void>(`/api/admin/notices/${id}/read`, {
    method: "POST", signal: AbortSignal.timeout(15000),
  }),
  search: (revision?: number) => request<MessagesResponse>("/api/search", {
    method: "POST", headers: revision === undefined ? {} : { "X-Context-Revision": String(revision) },
  }),
  // minScore: only fragments whose relevance percent reaches it go to the AI (0 = all).
  generateReport: (searchId: string, minScore: number, model: ReportModel = "ollama-gemma4:12b", requestId: string = crypto.randomUUID(), effort: ReportEffort = "low", limits?: GenerationLimits) =>
    request<ReportGeneration>(`/api/searches/${encodeURIComponent(searchId)}/generate`, {
      method: "POST",
      body: JSON.stringify({ minScore, model, effort, requestId, ...limits }),
      signal: AbortSignal.timeout(15000),
    }),
  getGeneration: (jobId: string, signal?: AbortSignal) => request<ReportGeneration>(`/api/report-generations/${encodeURIComponent(jobId)}`, {
    signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : AbortSignal.timeout(15000),
  }),
  cancelGeneration: (jobId: string) => request<ReportGeneration>(`/api/report-generations/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST", signal: AbortSignal.timeout(15000),
  }),
  // Ends only the study check; the report is still published, without the studies.
  skipStudies: (jobId: string) => request<ReportGeneration>(`/api/report-generations/${encodeURIComponent(jobId)}/skip-studies`, {
    method: "POST", signal: AbortSignal.timeout(15000),
  }),
  // The answer to the memory test a Colibri job waits on; giving up is cancelGeneration.
  decideResources: ({ jobId, decision }: { jobId: string; decision: ResourceDecision }) =>
    request<ReportGeneration>(`/api/report-generations/${encodeURIComponent(jobId)}/resource-decision`, {
      method: "POST", body: JSON.stringify({ decision }), signal: AbortSignal.timeout(15000),
    }),
  endSession: () => request<MessagesResponse>("/api/session/end", { method: "POST" }),
  // keepalive fetch (not navigator.sendBeacon, which can't carry the X-Tab-Id
  // header) so the request has a chance to complete after the page unloads.
  unloadSession: () => {
    if (sessionAdmitted) {
      sessionAdmitted = false;
      void request("/api/session/unload", { method: "POST", keepalive: true }).catch(() => {});
    }
    releaseTab();
  },
};

export function errorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  if (error.code === "APP_INITIALIZING") return error.message;
  if (error.status === 413) return tr("interface.api_request_too_large");
  if (error.status === 429) {
    if (error.code === "GENERATION_CAPACITY" || error.code === "GENERATION_QUEUE_FULL" || error.code === "GENERATION_HISTORY_LIMIT" || error.code === "OPERATION_LIMIT") return error.message;
    if (error.code === "RATE_LIMIT" && error.retryAfter) return tr("interface.api_retry_after", { retry_after: error.retryAfter });
    return tr("interface.api_rate_limited");
  }
  if (error.status === 409) return error.message;
  if (error.code?.startsWith("INDEX_")) return tr("interface.api_index_maintenance");
  if (error.code === "OWNER_AUTH_UNAVAILABLE") return tr("interface.api_authorization_unavailable");
  if (error.code === "POSITIVE_RANKING_NOT_READY") return tr("interface.api_positive_ranking_not_ready");
  if (error.code === "POSITIVE_RANKING_STALE") return tr("interface.api_positive_ranking_stale");
  if (error.status === 503) return tr("interface.api_service_unavailable");
  return error.message;
}

export function isSessionUnavailable(error: unknown): boolean {
  return error instanceof ApiError && (
    error.status === 401 || error.code === "SESSION_EXPIRED" || error.code === "SESSION_CLOSED"
  );
}
