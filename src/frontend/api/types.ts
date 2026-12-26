// Mirrors the JSON shapes produced by backend/web/main.py and
// web/handlers.py's message builders. Kept in sync by hand (no live
// deployment to generate this from OpenAPI yet) — see the backend module
// docstrings for the authoritative shape.

import type { ExportGraph } from "../lib/graphSvg";
import type { JobName, LevelName } from "../lib/levels";

export interface MessageIdentity {
  language?: "ro" | "en";
  groupId?: string;
}

export interface TextMessage extends MessageIdentity {
  kind: "text";
  role: "user" | "assistant";
  content: string;
  // Generation failures render only in their search's action panel.
  generationSearchId?: string;
}

// A message the application wrote for the admin on its own initiative (plan 8.3); shown once.
export interface AppNoticeMessage extends MessageIdentity {
  kind: "app_notice";
  role: "assistant";
  content: string;
}

export interface AdminNotice {
  id: number;
  text: string;
  createdUtc: string;
}

export interface FragmentItem {
  document: string;
  text: string;
  // The text is an excerpt cut by the server; only the administrator gets the whole fragment.
  excerpt?: boolean;
  // Original evidence text length, before display whitespace normalization.
  charactersCount?: number;
  relevancePercent: number | null;
  // Raw cosine similarity to the question (the min-similarity filter uses it); absent in old messages.
  semanticSimilarity?: number | null;
  // The ranks the score formula uses: V (by cosine similarity) and L (by BM25); null without one.
  semanticRank?: number | null;
  lexicalRank?: number | null;
  // Q: the rank of the fragment's closest question of the facts; null without one, absent in old messages.
  questionRank?: number | null;
  // The BM25 of the fragment as a percentage of the best BM25 of the search; null when it has none.
  lexicalPercent?: number | null;
  // Where the condition the patient named was found: in the fragment's title, in its text, or nowhere.
  conditionMatch: "title" | "text" | null;
  matchLabel: string;
  foundByLexical: boolean;
  // Where the patient's conditions ("searched") and words ("lexical") are in `text`; absent in old messages.
  highlights?: FragmentHighlight[];
}

// Half-open Unicode code-point offsets into the displayed fragment text.
export interface FragmentHighlight {
  start: number;
  end: number;
  kind: "searched" | "lexical";
}

// The signals a search's score is made of (chosen in the "Surse și opțiuni de căutare" panel).
export interface SearchSignals {
  conditions: boolean;
  lexical: boolean;
  semantic: boolean;
  // Q: the questions of the published facts (absent on messages from before the signal existed).
  questions: boolean;
  // H: the questions of the published dreams' hypotheses (E, on by default since 2026-12-09).
  dreamQuestions: boolean;
}

export interface FragmentsMessage extends MessageIdentity {
  kind: "fragments";
  role: "assistant";
  searchId: string;
  // The signals this search was scored with; absent on messages from before the
  // choice existed, which were scored with every signal.
  signals?: SearchSignals;
  // The cosine similarity below which the search kept no fragment (SEARCH_MIN_SEMANTIC_SIMILARITY);
  // absent on messages from before it existed.
  minSemanticSimilarity?: number;
  // The relative BM25 tolerance of the search (SEARCH_LEXICAL_TIE_TOLERANCE); absent on older messages.
  lexicalTieTolerance?: number;
  indexGeneration?: string | null;
  removedCategoryIds?: string[];
  fragmentsCount: number;
  documentsCount: number;
  fragments: FragmentItem[];
}

export interface GenerateMessage extends MessageIdentity {
  kind: "generate";
  role: "assistant";
  searchId: string;
  busy: boolean;
}

export type ReportModel = "ollama-gemma4:12b" | "ollama-gemma3:1b" | "ollama-qwen3.5:9b" | "ollama-qwen3.5:4b"
  | "ollama-ministral-3:8b" | "ollama-deepseek-r1:8b" | "vllm-qwen3.5:4b" | "vllm-qwen3.5:9b" | "vllm-gemma4:e2b"
  | "colibri-qwen3.8-flash-next:125b" | "llamacpp-qwen3.6:35b-a3b" | "deepseek-flash" | "huggingface-deepseek-v4-flash"
  | "grok-4.3";

export type ReportEffort = "low" | "medium" | "high";

export const REPORT_EFFORTS: readonly ReportEffort[] = ["low", "medium", "high"];

export interface ReportModelsResponse {
  models: ReportModel[];
  defaultModel?: ReportModel | null;
  allowedModels?: ReportModel[];
  // Models whose request can carry an effort; the others ignore it.
  effortModels?: ReportModel[];
  // The model's context window, and the effort the panel starts with for it.
  contextTokens?: Partial<Record<ReportModel, number>>;
  // What one request may use while batches run in parallel; the whole context with 0 parallel batches.
  parallelContextTokens?: Partial<Record<ReportModel, number>>;
  defaultEfforts?: Partial<Record<ReportModel, ReportEffort>>;
  // Generation limits and their configured defaults; sent to the admin only.
  batchMaxChars?: Partial<Record<ReportModel, number>>;
  // `defaults`: the count a model starts with when it has its own (the others start at 0).
  batchWorkers?: { max: number; defaults?: Partial<Record<ReportModel, number>> };
  maxOutputTokens?: Partial<Record<ReportModel, number>>;
  // The configured thinking budget of a batch, added to the output limit when the model thinks.
  thinkingTokens?: Partial<Record<ReportModel, number>>;
  // The bounds the limits must respect.
  tokenBounds?: TokenBounds;
  // Kept in server memory only, so a restart clears it; sent to the admin only.
  lastReportModel?: LastReportModel | null;
}

export interface TokenBounds {
  // The fragment characters one batch may carry.
  minInputChars: number;
  maxChars: number;
  // The tokens the context must keep for the input after the output and thinking.
  minInput: number;
  max: number;
  // Below this many output tokens the AI answer is likely to be cut off.
  lowOutput: number;
  // The thinking of one request may use at most this share (1/n) of its context.
  thinkingContextDivisor: number;
}

// The admin's per-report generation limits.
export interface GenerationLimits {
  batchMaxChars: number;
  batchWorkers: number;
  maxOutputTokens: number;
  // Sent only while the chosen effort lets the model think.
  thinkingTokens?: number;
}

export interface GenerationLimitDefaults {
  batchMaxChars: Partial<Record<ReportModel, number>>;
  batchWorkers: { max: number; defaults?: Partial<Record<ReportModel, number>> };
  maxOutputTokens: Partial<Record<ReportModel, number>>;
  thinkingTokens: Partial<Record<ReportModel, number>>;
  tokenBounds: TokenBounds;
}

export interface ReportModelDetails {
  contextTokens: Partial<Record<ReportModel, number>>;
  parallelContextTokens: Partial<Record<ReportModel, number>>;
  defaultEfforts: Partial<Record<ReportModel, ReportEffort>>;
  // The model of the last report published since the server started; admin only.
  lastReportModel?: LastReportModel | null;
}

export interface LastReportModel {
  model: string;
  effort?: ReportEffort | null;
}

export interface ReportDurationEstimate {
  model: ReportModel;
  effort?: ReportEffort | null;
  characters: number;
  estimatedSeconds: number | null;
  sampleCount: number;
}

export interface ReportOutputRecommendation {
  model: ReportModel;
  effort?: ReportEffort | null;
  // Per-batch output limit the measured reports would have fitted; null without enough data.
  recommendedTokens: number | null;
  sampleCount: number;
}

export interface ReportBatchEstimate {
  searchId: string;
  batches: number;
  // Batches whose single fragment is over the model's context (minus the output) by itself.
  oversizedBatches: number;
  // The fragment characters one batch may carry.
  inputChars: number;
}

export interface DownloadMessage extends MessageIdentity {
  kind: "download";
  role: "assistant";
  reportId: string;
  url: string;
  filename: string;
}

export type HerbEvidenceKind = "positive" | "contraindication";

export interface HerbConditionsMessage extends MessageIdentity {
  herbAgreement?: "masculine" | "feminine" | "plural";
  kind: "herb_conditions";
  role: "assistant";
  herbName: string;
  // The plant of an essential oil in English; only in a Romanian answer.
  englishName?: string;
  // The product's substances from the substances level (a model's knowledge), one line each; empty or missing
  // when the published run holds none.
  composition?: string[];
  species: string[];
  entriesCount: number;
  conditions: { id: number; name: string }[];
  herbId?: number;
  positiveRunId?: string;
  fragmentsCount?: number;
  documentsCount?: number;
  cautionRunId?: string | null;
  contraindicationsStatus?: "ready" | "partial" | "not_ready" | "stale";
  contraindicationsCount?: number | null;
  contraindications?: { id: number; name: string; hasRecommendation: boolean }[];
  contraindicationFragmentsCount?: number;
  contraindicationDocumentsCount?: number;
  safetyRunId?: string | null;
  warningsStatus?: "ready" | "partial" | "not_ready" | "stale";
  warningsCount?: number | null;
  warningFragmentsCount?: number;
  warningDocumentsCount?: number;
  warningCandidateFragmentsCount?: number;
}

// Half-open Unicode code-point offsets, matching Python's unchanged source strings.
export interface HerbHighlight {
  start: number;
  end: number;
  kind: "herb" | "condition" | "warning" | "searched" | "lexical" | "quote";
}

export interface HerbWarning {
  id: string;
  text: string;
  kind: string;
  // "source": from a documentary source, not from the model's knowledge.
  origin: "model" | "source";
  partners: string[];
  sourcesCount: number;
}

export interface HerbSafetyPage {
  herbId: number;
  safetyRunId: string;
  warningsStatus: "ready" | "partial" | "not_ready" | "stale";
  warningsCount: number;
  warnings: HerbWarning[];
  nextOffset: number | null;
}

export interface HerbEvidenceFragment {
  chunkId: number;
  document: string;
  lineStart: number;
  lineEnd: number;
  heading: string;
  text: string;
  conditions: { id: number; name: string }[];
  headingHighlights: HerbHighlight[];
  textHighlights: HerbHighlight[];
  // The heading and text are an excerpt cut by the server; only the administrator gets them whole.
  excerpt?: boolean;
}

export interface HerbEvidencePage {
  herbId: number;
  positiveRunId: string;
  fragmentsCount: number;
  documentsCount: number;
  fragments: HerbEvidenceFragment[];
  nextOffset: number | null;
  evidenceKind?: HerbEvidenceKind;
  cautionRunId?: string;
}

export type KnowledgeKind = "claim" | "question" | "fact" | "dossier" | "theme" | "pattern" | "gap" | "rule"
  | "connection" | "hypothesis" | "research_gap" | "safety_conflict" | "precaution"
  // The dreams' own kinds (their hypotheses and research gaps share the links').
  | "combination" | "transfer" | "population" | "safety_concern";
export type KnowledgeRelevance = "normal" | "low";
// What a dossier is about: a condition, a product (herb) or a free group of facts.
export type KnowledgeDossierType = "condition" | "herb" | "free";

export interface KnowledgeSubject {
  key: string;
  name: string;
  type: "herb" | "condition";
}

// One published knowledge level shown in the chat. `version` is the run (the levels built from the
// corpus) or the index generation (the index) the pages are read from; after a new publication they answer KNOWLEDGE_STALE.
export interface KnowledgeLevelMessage extends MessageIdentity {
  kind: "knowledge_level";
  role: "assistant";
  level: LevelName;
  // The number the level is shown with.
  number: number;
  version: string;
  itemsCount: number;
  publishedUtc: string | null;
  model: string;
  kinds: { kind: KnowledgeKind; count: number }[];
  // The dossiers per type (the dossiers level); absent on older messages and empty on other levels.
  dossierTypes?: { type: KnowledgeDossierType; count: number }[];
  subject: KnowledgeSubject | null;
  // Free text the subject filter fell back to, when no single catalog entity was recognized.
  query: string | null;
}

export interface KnowledgeItem {
  itemId: number;
  kind: KnowledgeKind;
  body: string;
  subjectKey: string | null;
  subject: string;
  relation: string;
  object: string;
  subjectType: string;
  plantPart: string;
  preparationForm: string;
  dose: string;
  duration: string;
  population: string;
  relevance: KnowledgeRelevance;
  sourceCount: number;
  ancestorCount: number;
  origin: string;
  verificationStatus: "unverified" | "supported" | "contradicted" | "no_evidence" | null;
  conflict: boolean;
  // KGE top-200 hypotheses: "both" when also in the Adamic-Adar top 1,000; a label only.
  methods: "both" | "kge_only" | null;
  // A hypothesis or connection of the links: how many of the model's answers asked support its
  // mechanism.
  agreement: { agreeing: number; samples: number } | null;
  // An item of the links with a step of the substances' model composition: no source states that
  // step.
  modelComposition?: boolean;
  // The dreams' free hypotheses: the tribunal's label, the Elo, how often the loop reached it and the
  // dream it started from; null on the other levels.
  freeHypothesis?: KnowledgeFreeHypothesis | null;
  // A hypothesis of the links or of the dreams: the scientific studies that support it; null on the
  // other items.
  studies?: HypothesisStudies | null;
}

export interface HypothesisStudies {
  // "unchecked": some product - condition pair is not checked yet in all the sources.
  state: "supported" | "none" | "unchecked";
  count: number;
  pairs: {
    product: string;
    condition: string;
    checked: boolean;
    studies: {
      title: string;
      year: string;
      journal: string;
      links: { source: string; url: string }[];
      supportPercent: number;
      summary: string;
    }[];
  }[];
}

export interface KnowledgeFreeHypothesis {
  tribunal: string;
  elo: number | null;
  seen: number | null;
  strategy: string;
  dream: string;
  // The safety lists' warnings of its products about its condition or population: such a hypothesis is
  // listed below the others and shows them (plan 2026-12-12, H3).
  safetyFlags?: { product: string; text: string }[];
}

export interface KnowledgeFragment {
  chunkId: number | null;
  textSha256: string;
  document: string;
  lineStart: number;
  lineEnd: number;
  heading: string;
  // null when the fragment is no longer in the index.
  text: string | null;
  headingHighlights: HerbHighlight[];
  textHighlights: HerbHighlight[];
  excerpt?: boolean;
}

export interface KnowledgeItemsPage {
  level: LevelName;
  version: string;
  total: number;
  nextOffset: number | null;
  items?: KnowledgeItem[];
  fragments?: KnowledgeFragment[];
}

export interface KnowledgeSourcesPage {
  itemId: number;
  total: number;
  nextOffset: number | null;
  fragments: KnowledgeFragment[];
}

export interface KnowledgeAncestorsPage {
  itemId: number;
  level: LevelName | null;
  levels: { level: LevelName; number: number; count: number }[];
  total: number;
  nextOffset: number | null;
  items: KnowledgeItem[];
}

export interface KnowledgeFilters {
  kind: KnowledgeKind | null;
  subject: string | null;
  query: string | null;
  relevance: KnowledgeRelevance | null;
  dossier: KnowledgeDossierType | null;
}

// The microorganisms of the bioactive substances (the microbes level), the administrator's panel: the catalog's
// kinds of a microorganism, and the substance or microorganism a request named. `version` is the
// run the pages are read from; after a new publication they answer KNOWLEDGE_STALE.
export type MicrobeKind = "bacterium" | "fungus" | "virus";

export interface SubstanceMicrobeSubject {
  // "substance:<key>" or "microbe:<id>", as the page filter takes it.
  key: string;
  name: string;
  type: "substance" | "microbe";
}

export interface SubstanceMicrobesMessage extends MessageIdentity {
  kind: "substance_microbes";
  role: "assistant";
  version: string;
  substancesCount: number;
  linksCount: number;
  microorganismsCount: number;
  publishedUtc: string | null;
  model: string;
  kinds: { kind: MicrobeKind; count: number }[];
  subject: SubstanceMicrobeSubject | null;
  // Free text the subject filter fell back to, when nothing known was recognized.
  query: string | null;
  // The names the model gave that the microorganism catalog does not know.
  unmatchedNames?: number;
  // Only for a run with the evidence phase: the pairs asked of PubMed and those an article names.
  pairsChecked?: number;
  pairsWithArticles?: number;
}

export interface SubstanceMicrobeLink {
  id: number;
  name: string;
  score: number;
  // The PubMed articles that name the substance and the microorganism; null when never asked.
  articles?: number | null;
  // What the laboratory says about the pair (PubChem): the measured concentration and the number of
  // tests, "tested without effect" or "not tested"; empty for a run without the PubChem phase.
  measure?: string;
}

export interface SubstanceMicrobeGroup {
  kind: MicrobeKind;
  // none: the model wrote 0; unanswered: no valid answer; listed: it named microorganisms (those
  // of the catalog are in `microbes`, possibly none).
  state: "none" | "unanswered" | "listed";
  microbes: SubstanceMicrobeLink[];
}

export interface SubstanceMicrobeCard {
  key: string;
  nameRo: string;
  nameEn: string;
  groups: SubstanceMicrobeGroup[];
}

export interface SubstanceMicrobesPage {
  total: number;
  nextOffset: number | null;
  items: SubstanceMicrobeCard[];
}

export interface SubstanceMicrobeFilters {
  kind: MicrobeKind | null;
  subject: string | null;
  query: string | null;
}

// The substances' composition of one product: the texts are already in the session's language.
export interface SubstanceCompositionMessage extends MessageIdentity {
  kind: "substance_composition";
  role: "assistant";
  title: string;
  note: string;
  // `text` starts with `name`; a message from before the field has no name.
  items: { name?: string; text: string; activities: string }[];
}

// The substances level as a whole: its substances are paged through /api/substances, from the run named here.
export interface SubstanceLevelMessage extends MessageIdentity {
  kind: "substance_level";
  role: "assistant";
  version: string;
  language: "ro" | "en";
  title: string;
  note: string;
  summary: string;
  hints: string[];
  // Empty outside the full source scope.
  activities: { key: string; label: string; count: number }[];
}

export interface SubstanceLevelCard {
  key: string;
  name: string;
  products: string;
  activities: string;
  top: string[];
  more: string;
}

export interface SubstanceLevelPage {
  total: number;
  nextOffset: number | null;
  items: SubstanceLevelCard[];
}

export interface SubstanceLevelFilters {
  activity: string | null;
  query: string | null;
}

export type ChatMessage = TextMessage | AppNoticeMessage | FragmentsMessage | GenerateMessage | DownloadMessage | HerbConditionsMessage | KnowledgeLevelMessage | SubstanceMicrobesMessage | SubstanceCompositionMessage | SubstanceLevelMessage;

export interface CategoryNode {
  id: string;
  label: string;
  ownDocuments: number;
  totalDocuments: number;
  isReal: boolean;
  children: CategoryNode[];
}

// GET and POST /api/access: whether this browser may use the application and until when (null for
// the administrator, who needs no code).
export interface AccessStatus {
  granted: boolean;
  expiresAt: string | null;
}

// The named users and their access codes (admin only).
export type AccessPeriod = "1h" | "1m" | "3m" | "1y";

export interface AccessUser {
  id: number;
  name: string;
  // null when the server can no longer show it (OWNER_KEY changed); the code still works.
  code: string | null;
  createdUtc: string;
  expiresUtc: string;
  status: "active" | "expired" | "revoked";
}

export interface AccessUsers {
  users: AccessUser[];
}

export interface SessionResponse {
  history: ChatMessage[];
  latestReportId?: string | null;
  generations?: ReportGeneration[];
  documentCounts?: Record<string, number>;
}

// Whether the learning has closed the chat (GET /api/learning-notice, every visitor), and for how
// long when it is known.
export interface LearningNotice {
  inProgress: boolean;
  etaSeconds: number | null;
  activity: LearningActivity | null;
  // The numbers the levels that follow are shown with.
  queue: number[];
  // What closed the chat: the learning, or the ingestion of new sources.
  kind?: "learning" | "ingestion";
}

// The administrator's new sources (backend/core/ingestion.py).
export type SourceLanguage = "auto" | "ro" | "en";
export type SourceStep = "upload" | "verify" | "merge" | "extract" | "clean" | "translate" | "final_clean";

export interface NewSource {
  kind: "pdf" | "folder";
  name: string;
  location: string;
  subfolder: string;
  language: SourceLanguage;
  replace: boolean;
  files: { name: string; size: number }[];
}

export type SourceWarning =
  | { code: "pages_uncertain" | "pages_empty"; pages: number[] }
  | { code: "pages_missing"; ranges: [number, number][] }
  | { code: "spreads_whole"; file: string; pages: number[] }
  | { code: "page_count"; file: string; expected: number; found: number }
  | { code: "english_left"; count: number }
  | { code: "merged_pdf_kept"; path: string }
  | { code: "merged_pdf_failed"; folder: string; reason: "unset" | "missing" | "denied" | "blocked" | "other"; path: string };

export interface SourceView {
  index: number;
  kind: "pdf" | "folder";
  name: string;
  size: number;
  received: number;
  files: number;
  target: string;
  language: SourceLanguage;
  detectedLanguage: string | null;
  status: "uploading" | "uploaded" | "waiting" | "running" | "published" | "warnings" | "error" | "stopped";
  steps: { step: SourceStep; status: "done" | "running" | "pending" | "maybe" }[];
  step: SourceStep | null;
  done: number;
  total: number;
  stepEtaSeconds: number | null;
  etaSeconds: number | null;
  pages: number | null;
  warnings: SourceWarning[];
  error: { id: string; code: string | null; type: string; message: string; step: SourceStep; timeUtc: string } | null;
}

export interface SourceBatch {
  id: string;
  status: "uploading" | "running" | "stopping" | "finished" | "failed" | "stopped";
  sources: SourceView[];
  // The part of the whole batch's work that is done, 0 to 1; null until its pages are counted.
  progress: number | null;
  etaSeconds: number | null;
  translationOpen: boolean;
  startingTranslation: boolean;
  // The computer is shut down once everything is finished; the seconds count the last moments.
  shutdown: boolean;
  shutdownSeconds: number | null;
}

export interface SourcesState {
  agentAvailable: boolean;
  repoDir: string | null;
  batch: SourceBatch | null;
  // Only when asked for: the folders and the files of documents/ro.
  folders?: string[];
  files?: string[];
}

// The level (or the search formula's job) at work, its step and how far it got.
export interface LearningActivity {
  level: JobName;
  status: "running" | "stopping" | "paused_for_report";
  phase: string | null;
  preparation: LearningLevelState["preparation"];
  unitsDone: number | null;
  unitsTotal: number | null;
  loop: { epoch: number; written: number; population: number } | null;
}

export interface StartupStatus {
  status: "initializing" | "ready" | "degraded";
  message: string | null;
}

export interface AIActivity {
  phase: "waiting" | "processing" | "thinking" | "answering";
  lastActivityAgeMs: number | null;
  firstEventElapsedMs: number | null;
  firstThinkingElapsedMs: number | null;
  firstAnswerElapsedMs: number | null;
  thinkingCharactersReceived: number;
}

export interface ReportBatchPreview {
  index: number;
  state: "pending" | "running" | "validated" | "failed" | "cancelled" | "timed_out";
  reportPreview?: string | null;
  streamPreview?: string | null;
  thinkingPreview?: string | null;
  aiActivity?: AIActivity | null;
  streamTokensPerSecond?: number | null;
  thinkingTokensPerSecond?: number | null;
  // Whole-batch average, present once the batch is validated.
  averageTokensPerSecond?: number | null;
}

// The memory test before a Colibri server starts: "blocking" cannot start, "warning" starts slower.
export interface ResourceCheck {
  level: "ok" | "warning" | "blocking";
  ramAvailableGb?: number | null;
  ramMinimumGb?: number | null;
  ramRecommendedGb: number;
  vramFreeGb?: number | null;
  vramRecommendedGb: number;
  planValid: boolean;
  planWarnings: string[];
  expertsPerLayer?: number | null;
  expertResidencyPct?: number | null;
}

export type ResourceDecision = "continue" | "retry";

export interface ReportGeneration {
  language?: "ro" | "en";
  jobId: string;
  searchId: string;
  state: "accepted" | "running" | "succeeded" | "failed" | "cancelled" | "timed_out";
  stage: string;
  provider: string;
  model: string;
  batchMaxChars?: number | null;
  batchWorkers?: number | null;
  maxOutputTokens?: number | null;
  thinkingTokens?: number | null;
  createdAt: number;
  startedAt?: number | null;
  deadlineAt: number;
  reportId?: string | null;
  partial?: boolean;
  errorCode?: string | null;
  message?: string | null;
  workerActive?: boolean;
  queuePosition?: number | null;
  streamPreview?: string | null;
  reportPreview?: string | null;
  previewVersion?: number;
  batchesCompleted?: number;
  batchesTotal?: number;
  batchPreviews?: ReportBatchPreview[];
  thinkingPreview?: string | null;
  streamTokensPerSecond?: number | null;
  thinkingTokensPerSecond?: number | null;
  aiActivity?: AIActivity | null;
  resourceCheck?: ResourceCheck | null;
  // The study check while it runs; absent or null before and after it.
  studies?: StudyProgress | null;
}

// The sources of the study check; each has its own cache, emptied on its own.
export type StudySource = "europe_pmc" | "pubmed" | "clinicaltrials" | "ema";

export interface StudyCacheState {
  conditions: { id: number; name: string; products: number; findings: number }[];
  searches: number;
  articles: number;
}

// What the database holds of ChEMBL and, while it runs, the download's progress.
export interface ChemblState {
  version: string | null;
  released: string | null;
  downloadedAt: string | null;
  indications: number;
  molecules: number;
  names: number;
  // The code of the last failed download, cleared by a successful one.
  error: string | null;
  errorAt: string | null;
  running: boolean;
  progress: { phase: "indications" | "molecules" | "saving"; done: number; total: number } | null;
  // How the last download of the running application ended.
  result: "downloaded" | "current" | "failed" | null;
}

export interface StudyProgress {
  phase: "starting" | "searching" | "analyzing";
  done: number;
  total: number;
  // The sources that still have requests to send or in flight.
  sources?: StudySource[];
}

export interface CategoriesResponse {
  indexGeneration: string | null;
  tree: CategoryNode | null;
  defaultSelection: string[];
  // Sizes of the condition and product catalogs; absent when the index is not available.
  conditionCount?: number;
  herbCount?: number;
}

export interface ResourceInvalidations {
  evictedSearchIds?: string[];
  evictedReportIds?: string[];
  evictedGroupIds?: string[];
  cancelled?: boolean;
}

export interface EmbeddingModelStatus {
  loaded: boolean;
  // Its load would push out a model in use (a running report's, vllm-embed, vllm-translate).
  busy?: boolean;
}

export type LocalModelRuntime = "ollama" | "vllm" | "colibri" | "llamacpp";
export type LocalModelRole = "query_embedding" | "classifier" | "report" | "index_embedding" | "translation" | "unknown";

// One local model in memory. The percentages add up to 100, or are both null when the split is
// unknown; approximate marks an estimate (Colibri, llama.cpp), loading a server that does not answer yet.
export interface LocalModel {
  // What an unload names: the Ollama model, the vLLM Compose service, "colibri" or "llamacpp".
  id: string;
  name: string;
  runtime: LocalModelRuntime;
  roles: LocalModelRole[];
  ramPct: number | null;
  vramPct: number | null;
  approximate: boolean;
  loading: boolean;
}

export interface LocalModelsState {
  available: boolean;
  partial: boolean;
  models: LocalModel[];
  // The host GPU's temperature in degrees Celsius, for the admin only; null when unknown.
  gpuTemperatureC?: number | null;
  // The host's RAM and the GPU's VRAM in use and in total, in GB, for the admin only; null otherwise.
  ramUsedGb?: number | null;
  ramTotalGb?: number | null;
  vramUsedGb?: number | null;
  vramTotalGb?: number | null;
  // The viewer is the admin: each model gets an unload button.
  canUnload?: boolean;
  // The viewer is the admin and the app reads the knowledge runs: the administration page has the learning card.
  canLearn?: boolean;
  // Admin: the administration page has the studies cache tab.
  canClearCache?: boolean;
  // Admin: the administration page has the ChEMBL tab.
  canLoadChembl?: boolean;
  // Admin: the administration page has the users' access tab, whether or not the learning is available.
  canManageAccess?: boolean;
  canAddSources?: boolean;
}

// The multilevel learning control (GET /api/learning, admin only); backend.core.learning.
export type LearningLevelStatus =
  | "running" | "stopping" | "paused_for_report" | "queued"
  | "published" | "partial" | "stopped" | "failed" | "not_built";
export type LearningOutdatedReason =
  | "model"
  | "prompt"
  | "index"
  | "consolidation"
  | "lower_level"
  | "catalog";

export interface LearningLanguageState {
  language: "ro" | "en";
  runStatus: string | null;
  published: string | null;
  model: string | null;
  unitsDone: number | null;
  unitsTotal: number | null;
  outdated: LearningOutdatedReason[];
  // How long the build of the published run worked, pauses left out; null when not published.
  durationSeconds: number | null;
  // The data the published run was built on, in the level's units; null when not known.
  datasetUnits: number | null;
}

// The dataset column of a level or of the formula (plan 2026-12-08): the sizes offered with the
// estimated seconds of a run on each (null before a measured run), the last option being
// all the data (size null); the level's total units, and the size of its scheduled job and of its
// published run (null: all the data, or nothing scheduled or published).
export interface LearningDatasetOption {
  size: number | null;
  seconds: number | null;
}

export interface LearningDatasetState {
  options: LearningDatasetOption[];
  total: number | null;
  running: number | null;
  published: number | null;
  // A stopped (or failed) run a start continues on its size (null: all the data); another size
  // starts from 0.
  stopped?: boolean;
  stoppedSize?: number | null;
}

// The failure of a learning run, with its whole stack trace, for the admin's error window
// (migration 064, backend.core.error_report); only the admin receives it.
export interface LearningError {
  code: string | null;
  type: string;
  message: string;
  trace: string;
  level: JobName | null;
  language: string | null;
  runId: number | null;
  step: string | null;
  unitsDone: number | null;
  unitsTotal: number | null;
  model: string | null;
  timeUtc: string;
  python: string;
  host: string;
  pid: number;
}

export interface LearningLevelState {
  level: JobName;
  // The number it is shown with: its place in the order the levels run in.
  number: number;
  model: string;
  status: LearningLevelStatus;
  phase: string | null;
  unitsDone: number | null;
  unitsTotal: number | null;
  etaSeconds: number | null;
  outdated: LearningOutdatedReason[];
  languages: LearningLanguageState[];
  // What the level's vLLM server generates now: all requests' tokens per second (null until
  // measured) and the requests it generates for; null when the level does not work on vLLM.
  generation?: { tokensPerSecond: number | null; activeRequests: number } | null;
  // The requests the embedding server computes and has queued, on a level that embeds; else null.
  // What a running rankings build found while analysing its pairs; null otherwise.
  details?: { pairs?: number; ambiguous?: number; cache_hits?: number; batches?: number } | null;
  embedRequests?: { running: number; waiting: number; tokensPerSecond: number | null } | null;
  // While a run of the dossiers prepares them: its step and the step's subjects done of how many
  // (null when the step does not count them); null otherwise.
  preparation?: { step: string; done: number | null; total: number | null } | null;
  // While a run of the links waits for GPU memory before its KGE training (Ollama already stopped):
  // the free VRAM, what the training needs and the available RAM; null otherwise.
  kgeMemory?: { vramFreeGb: number; vramNeededGb: number; ramAvailableGb: number | null } | null;
  // The newest run that checked the studies of its hypotheses: the hypotheses checked, then the
  // articles confirmed by the second check; null when it did not.
  studies?: { checked: number; total: number; confirmed: number; toConfirm: number } | null;
  dataset?: LearningDatasetState;
  // The dreams' loop, which never ends on its own: its newest run's figures in place of a time
  // left; null on the other levels and before its first run.
  loop?: LearningLoopState | null;
  // The failure of the level's newest run; null when it did not fail.
  error?: LearningError | null;
  // Euro paid to the cloud model by the substances and the microbes, all their runs together; null on the other levels.
  costEur?: number | null;
  // Euro the newest run of the substances or the microbes cost (every resume included); null on the other levels.
  lastRunCostEur?: number | null;
  // The microbes, once a run went through their evidence phase: the pairs asked of the sources and those
  // at least one result names, and the pairs each source (pubmed, europe_pmc, clinicaltrials) found a
  // result for; null on the other levels and before such a run.
  pairEvidence?: { checked: number; withArticles: number; bySource: Record<string, number> } | null;
}

export interface LearningLoopState {
  startedUtc: string | null;
  epoch: number;
  iterations: number;
  population: number;
  written: number;
  newPerHour: number | null;
  plausibleShare: number | null;
  bestStrategy: string | null;
}

// The search formula's evaluation, the last row of the learning card (plan 8.5); the last
// evaluation's result is "proposed" (a better formula went to the chat) or "not_better".
export interface LearningFormulaState {
  status: "running" | "stopping" | "paused_for_report" | "queued" | "stopped" | "failed" | "evaluated" | "not_evaluated";
  phase: string | null;
  unitsDone: number | null;
  unitsTotal: number | null;
  etaSeconds: number | null;
  evaluatedUtc: string | null;
  // "probe": an evaluation on part of the queries, which proposes nothing.
  outcome: "proposed" | "not_better" | "probe" | null;
  durationSeconds: number | null;
  // The formula and K the newest evaluation on all the queries proposed (null: it found none).
  proposedFormula?: string | null;
  proposedK?: number | null;
  // The queries the stopped evaluation kept, of how many.
  stoppedDone?: number | null;
  stoppedTotal?: number | null;
  dataset?: LearningDatasetState;
  error?: LearningError | null;
}

// The published facts graph for "Vizualizare graf" (GET /api/learning/graph, admin only);
// backend.ai.knowledge_graph_export.
export interface GraphSubject {
  id: number;
  name: string;
  // The edges of its node; 0: there is nothing to export.
  edges: number;
}
export interface GraphSubjects {
  run: { id: number; publishedUtc: string | null; nodes: number; edges: number };
  products: (GraphSubject & { category: string })[];
  conditions: GraphSubject[];
}
// The page of all the articles of a pair of a substance and a microorganism or condition: what each
// source finds, asked at the click (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md).
export interface PairArticles {
  substance: string;
  subject: string;
  sources: {
    source: string;
    label: string;
    total: number;
    listed: number;
    status: "ok" | "unavailable" | "disabled";
    articles: { id: string; title: string; url: string }[];
  }[];
}

export interface PublishedGraph extends ExportGraph {
  runId: number;
  publishedUtc: string | null;
}
// The published links run, the same window's data with `level=links`; backend.ai.knowledge_links_graph.
export interface LinksGraphSubject {
  id: number;
  name: string;
  // The pairs it is an end of; 0 and 0: there is nothing to export.
  hypotheses: number;
  connections: number;
}
export interface LinksGraphSubjects {
  run: { id: number; publishedUtc: string | null; hypotheses: number; connections: number };
  products: (LinksGraphSubject & { category: string })[];
  conditions: LinksGraphSubject[];
}
// Which pairs the links' picture keeps, or which dreams the dreams'.
export type GraphShow = "all" | "hypotheses" | "connections" | "plausible";

// The published dreams run, the same window's data with `level=dreams`;
// backend.ai.knowledge_dreams_graph.
export interface DreamsGraphSubject {
  id: number;
  name: string;
  // The dreams about it, and the plausible ones among them; 0: there is nothing to export.
  dreams: number;
  plausible: number;
}
export interface DreamEntry {
  id: number;
  // The place by Elo among the ranked dreams; null for an unranked one.
  rank: number | null;
  elo: number | null;
  verdict: string;
  kind: string;
  products: string[];
  statement: string;
}
export interface DreamsGraphSubjects {
  run: { id: number; publishedUtc: string | null; dreams: number; plausible: number };
  products: (DreamsGraphSubject & { category: string })[];
  conditions: DreamsGraphSubject[];
  dreams: DreamEntry[];
}

// The safety lists' product warnings as a job of the pool; `error` is the code of a failed run.
export interface LearningWarningsState {
  status: LearningLevelStatus;
  error: string | null;
}

export interface LearningState {
  // The documents on disk the index does not hold as they are; null when they cannot be compared.
  pendingSources?: { path: string; change: "new" | "modified" }[] | null;
  agentAvailable: boolean;
  indexMaintenance: boolean;
  externalBuild: boolean;
  pausedForReport: boolean;
  queue: LevelName[];
  // The admin's pool in the order it runs, the level at work first (the formula's job included), and
  // whether it is on. While it is off `queue` is empty and its levels keep their own states.
  pool: JobName[];
  poolOn: boolean;
  // The pool's levels placed before levels of the pool they read: they run on what those have
  // published.
  orderWarnings?: { level: JobName; lower: LevelName[] }[];
  // "Shut the computer down when the pool ends", and the seconds left of the countdown that follows
  // the end of the pool (null while it does not count down).
  shutdown: boolean;
  shutdownSeconds: number | null;
  // `log`: what a failed process wrote since it started, for a failure before its run existed.
  lastExit: { level?: JobName; outcome?: string; exitCode?: number | null; error?: string | null; log?: string | null; finishedUtc?: string } | null;
  levels: LearningLevelState[];
  formula?: LearningFormulaState;
  warnings?: LearningWarningsState;
  // Per language with published facts: the fragments new to it and gone from the index (plan 5.4c);
  // needsConfirmation when over a fifth of its fragments left (an interrupted reindex?).
  indexChanges?: LearningIndexChanges[];
}

export interface LearningIndexChanges {
  language: "ro" | "en";
  new: number;
  removed: number;
  removedPercent: number;
  needsConfirmation: boolean;
}

export interface MessagesResponse extends ResourceInvalidations {
  indexGeneration?: string;
  removedCategoryIds?: string[];
  messages: ChatMessage[];
}

export interface SendMessageResponse extends ResourceInvalidations {
  messages: ChatMessage[];
  // True when POST /api/search should be called next to actually run
  // retrieval — kept as a separate, slower call so the echo/notice above
  // render immediately instead of waiting for the search to finish too.
  startSearch: boolean;
  // True when POST /api/condition should be called first: the dictionary does
  // not know the condition, so the AI is asked for it before the search starts.
  identifyCondition?: boolean;
  contextRevision?: number;
  classifyMessage?: boolean;
}

export interface ClassificationResponse extends SendMessageResponse {
  intent?: "remedii" | "planta" | "diverse" | "email_raport" | "top_plante" | "cunostinte";
  // The classification needs the local classifier, which Ollama does not hold: nothing was
  // classified; load it and ask again.
  loadClassifierModel?: boolean;
}

export interface ConditionResponse extends ResourceInvalidations {
  messages: ChatMessage[];
  startSearch: boolean;
}

export interface GenerateResponse extends ResourceInvalidations {
  partial: boolean;
  validationWarnings: { code: string; section?: string | null; index?: number | null; count?: number | null }[];
  messages: ChatMessage[];
  ownerNotice: string | null;
}
