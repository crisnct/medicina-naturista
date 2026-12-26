import { useId, useState, type FormEvent } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type { KnowledgeDossierType, KnowledgeFilters, KnowledgeFragment, KnowledgeItem, KnowledgeKind, KnowledgeLevelMessage, KnowledgeRelevance } from "../api/types";
import { LEVEL, type LevelName } from "../lib/levels";
import { locale, tr, type Language } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";
import { ExcerptNote } from "./ExcerptNote";
import { HighlightedSource } from "./HerbEvidencePanel";

const KIND_LABELS = {
  claim: "interface.knowledge_kind_claim",
  question: "interface.knowledge_kind_question",
  fact: "interface.knowledge_kind_fact",
  dossier: "interface.knowledge_kind_dossier",
  theme: "interface.knowledge_kind_theme",
  pattern: "interface.knowledge_kind_pattern",
  gap: "interface.knowledge_kind_gap",
  rule: "interface.knowledge_kind_rule",
  connection: "interface.knowledge_kind_connection",
  hypothesis: "interface.knowledge_kind_hypothesis",
  research_gap: "interface.knowledge_kind_research_gap",
  safety_conflict: "interface.knowledge_kind_safety_conflict",
  precaution: "interface.knowledge_kind_precaution",
  combination: "interface.knowledge_kind_combination",
  transfer: "interface.knowledge_kind_transfer",
  population: "interface.knowledge_kind_population",
  safety_concern: "interface.knowledge_kind_safety_concern",
} as const satisfies Record<KnowledgeKind, string>;

// The levels whose items come from items of other levels, which the card lists.
const WITH_ANCESTORS = new Set<LevelName>([LEVEL.dossiers, LEVEL.themes, LEVEL.links, LEVEL.dreams]);

// The dreams' tribunal labels (signals recorded on every free hypothesis; none refused it).
const TRIBUNAL_LABELS: Record<string, "interface.knowledge_tribunal_plausible" | "interface.knowledge_tribunal_weak"
  | "interface.knowledge_tribunal_unanchored" | "interface.knowledge_tribunal_rediscovered"
  | "interface.knowledge_tribunal_contradicted"> = {
  plausible: "interface.knowledge_tribunal_plausible",
  weak: "interface.knowledge_tribunal_weak",
  unanchored: "interface.knowledge_tribunal_unanchored",
  rediscovered: "interface.knowledge_tribunal_rediscovered",
  contradicted: "interface.knowledge_tribunal_contradicted",
};

const VERIFICATION_LABELS = {
  unverified: "interface.knowledge_verification_unverified",
  supported: "interface.knowledge_verification_supported",
  contradicted: "interface.knowledge_verification_contradicted",
  no_evidence: "interface.knowledge_verification_no_evidence",
} as const;

// A stale page means a new publication: the panel stops and asks for the question again.
const TERMINAL_CODES = ["KNOWLEDGE_STALE", "SESSION_EXPIRED", "SESSION_CLOSED"];

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : tr("interface.knowledge_error");
}

function isTerminal(error: unknown): boolean {
  return error instanceof ApiError && TERMINAL_CODES.includes(error.code ?? "");
}

const number = (value: number) => value.toLocaleString(locale());

function FragmentCard({ fragment }: { fragment: KnowledgeFragment }) {
  return <article className="herb-evidence-fragment">
    {fragment.heading && <h5><HighlightedSource text={fragment.heading} highlights={fragment.headingHighlights} /></h5>}
    {fragment.text === null
      ? <p className="knowledge-missing">{tr("interface.knowledge_fragment_missing")}</p>
      : <p className="herb-evidence-text"><HighlightedSource text={fragment.text} highlights={fragment.textHighlights} /></p>}
    <ExcerptNote excerpt={fragment.excerpt} />
    <p className="fragment-source">{tr("interface.herb_evidence_source", { document: fragment.document, line_start: fragment.lineStart, line_end: fragment.lineEnd })}</p>
  </article>;
}

function KnowledgeSources({ item, language }: { item: KnowledgeItem; language: Language }) {
  const query = useInfiniteQuery({
    queryKey: ["knowledge-sources", language, item.itemId],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => api.getKnowledgeSources(item.itemId, language, pageParam, signal),
    getNextPageParam: (page) => page.nextOffset ?? undefined,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const terminal = isTerminal(query.error);
  const fragments = terminal ? [] : query.data?.pages.flatMap((page) => page.fragments) ?? [];
  const page = query.data?.pages[0];
  return <div className="knowledge-nested" aria-busy={query.isFetching}>
    {item.kind === "claim" && <p className="herb-evidence-legend"><mark className="herb-evidence-mark-quote">{tr("interface.knowledge_quote_legend")}</mark></p>}
    {query.isPending && <p role="status">{tr("interface.knowledge_loading")}</p>}
    {query.isError && <div role="alert">
      <p>{errorText(query.error)}</p>
      {!terminal && <button type="button" disabled={query.isFetching} onClick={() => void (query.isFetchNextPageError ? query.fetchNextPage() : query.refetch())}>{tr("interface.herb_evidence_retry")}</button>}
    </div>}
    {fragments.map((fragment) => <FragmentCard key={`${fragment.textSha256}-${fragment.document}-${fragment.lineStart}`} fragment={fragment} />)}
    {!terminal && page && <>
      <p className="herb-evidence-count" role="status">{tr("interface.knowledge_shown", { visible_count: number(fragments.length), total_count: number(page.total) })}</p>
      {query.hasNextPage && !query.isError && <button type="button" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? tr("interface.knowledge_loading") : tr("interface.herb_evidence_more")}</button>}
    </>}
  </div>;
}

function KnowledgeAncestors({ item, language }: { item: KnowledgeItem; language: Language }) {
  // null: the server opens the level just below the item.
  const [level, setLevel] = useState<LevelName | null>(null);
  const query = useInfiniteQuery({
    queryKey: ["knowledge-ancestors", language, item.itemId, level],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => api.getKnowledgeAncestors(item.itemId, language, level, pageParam, signal),
    getNextPageParam: (page) => page.nextOffset ?? undefined,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const terminal = isTerminal(query.error);
  const page = query.data?.pages[0];
  const items = terminal ? [] : query.data?.pages.flatMap((entry) => entry.items) ?? [];
  return <div className="knowledge-nested" aria-busy={query.isFetching}>
    {page && page.levels.length > 1 && <div className="knowledge-levels" role="group" aria-label={tr("interface.knowledge_ancestors_levels")}>
      {page.levels.map((entry) => <button key={entry.level} type="button" aria-pressed={entry.level === page.level} onClick={() => setLevel(entry.level)}>
        {tr("interface.knowledge_ancestors_level", { level: entry.number,count: number(entry.count) })}
      </button>)}
    </div>}
    {query.isPending && <p role="status">{tr("interface.knowledge_loading")}</p>}
    {query.isError && <div role="alert">
      <p>{errorText(query.error)}</p>
      {!terminal && <button type="button" disabled={query.isFetching} onClick={() => void (query.isFetchNextPageError ? query.fetchNextPage() : query.refetch())}>{tr("interface.herb_evidence_retry")}</button>}
    </div>}
    {page && page.levels.length === 0 && <p>{tr("interface.knowledge_ancestors_empty")}</p>}
    {items.map((ancestor) => <KnowledgeItemCard key={ancestor.itemId} item={ancestor} level={page?.level ?? LEVEL.facts} language={language} />)}
    {!terminal && page && page.levels.length > 0 && <>
      <p className="herb-evidence-count" role="status">{tr("interface.knowledge_shown", { visible_count: number(items.length), total_count: number(page.total) })}</p>
      {query.hasNextPage && !query.isError && <button type="button" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? tr("interface.knowledge_loading") : tr("interface.herb_evidence_more")}</button>}
    </>}
  </div>;
}

function KnowledgeItemCard({ item, level, language }: { item: KnowledgeItem; level: LevelName; language: Language }) {
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [ancestorsOpen, setAncestorsOpen] = useState(false);
  const details = [
    ["interface.knowledge_detail_subject", item.subject],
    ["interface.knowledge_detail_part", item.plantPart],
    ["interface.knowledge_detail_form", item.preparationForm],
    ["interface.knowledge_detail_dose", item.dose],
    ["interface.knowledge_detail_duration", item.duration],
    ["interface.knowledge_detail_population", item.population],
  ] as const;
  return <article className={`knowledge-item${item.relevance === "low" ? " knowledge-item-low" : ""}${item.kind === "dossier" || item.kind === "theme" ? " knowledge-item-dossier" : ""}`}>
    <p className="knowledge-badges">
      <span className="knowledge-badge">{tr(KIND_LABELS[item.kind])}</span>
      {item.relevance === "low" && <span className="knowledge-badge knowledge-badge-muted">{tr("interface.knowledge_low_relevance")}</span>}
      {level === LEVEL.links && <span className="knowledge-badge knowledge-badge-deduction">{tr("interface.knowledge_deduction")}</span>}
      {level === LEVEL.dreams && <span className="knowledge-badge knowledge-badge-deduction">{tr("interface.knowledge_free_hypothesis")}</span>}
      {item.verificationStatus && <span className="knowledge-badge">{tr(VERIFICATION_LABELS[item.verificationStatus])}</span>}
      {item.conflict && <span className="knowledge-badge knowledge-badge-conflict">{tr("interface.knowledge_conflict")}</span>}
      {item.agreement && <span className="knowledge-badge">{item.agreement.agreeing >= 2 ? tr("interface.knowledge_agreement", { agreeing: number(item.agreement.agreeing), samples: number(item.agreement.samples) }) : tr("interface.knowledge_agreement_none")}</span>}
      {item.methods && <span className="knowledge-badge">{tr(item.methods === "both" ? "interface.knowledge_methods_both" : "interface.knowledge_methods_kge_only")}</span>}
      {item.modelComposition && <span className="knowledge-badge knowledge-badge-deduction">{tr("interface.knowledge_model_composition")}</span>}
    </p>
    <p className="knowledge-body">{item.body}</p>
    {item.freeHypothesis && <FreeHypothesisDetails free={item.freeHypothesis} />}
    {item.studies && <HypothesisStudiesBlock studies={item.studies} />}
    {details.some(([, value]) => value) && <dl className="knowledge-details">
      {details.filter(([, value]) => value).map(([label, value]) => <div key={label}><dt>{tr(label)}</dt><dd>{value}</dd></div>)}
    </dl>}
    <p className="knowledge-links">
      {item.sourceCount > 0
        ? <button type="button" className="link-button" aria-expanded={sourcesOpen} onClick={() => setSourcesOpen((open) => !open)}>{tr("interface.knowledge_sources", { count: number(item.sourceCount) })}</button>
        : <span className="knowledge-missing">{tr("interface.knowledge_no_sources")}</span>}
      {WITH_ANCESTORS.has(level) && <button type="button" className="link-button" aria-expanded={ancestorsOpen} disabled={item.ancestorCount === 0} onClick={() => setAncestorsOpen((open) => !open)}>{tr("interface.knowledge_ancestors", { count: number(item.ancestorCount) })}</button>}
    </p>
    {sourcesOpen && <KnowledgeSources item={item} language={language} />}
    {ancestorsOpen && <KnowledgeAncestors item={item} language={language} />}
  </article>;
}

const SUPPORTED_KEYS = {
  few: "interface.knowledge_studies_supported_few",
  other: "interface.knowledge_studies_supported_other",
} as const;
const STUDY_COUNT_KEYS = {
  few: "interface.knowledge_studies_count_few",
  other: "interface.knowledge_studies_count_other",
} as const;
const STUDIES_SHOWN = 5;

// Romanian says "3 studii" but "20 de studii".
function pluralForm(count: number): "one" | "few" | "other" {
  const form = new Intl.PluralRules(locale()).select(count);
  return form === "one" || form === "few" ? form : "other";
}

function supportedText(count: number): string {
  const form = pluralForm(count);
  return form === "one" ? tr("interface.knowledge_studies_supported_one")
    : tr(SUPPORTED_KEYS[form], { count: number(count) });
}

function pairText(pair: NonNullable<KnowledgeItem["studies"]>["pairs"][number]): string {
  const count = pair.studies.length;
  if (count === 0) {
    return tr(pair.checked ? "interface.knowledge_studies_pair_none" : "interface.knowledge_studies_pair_unchecked");
  }
  const form = pluralForm(count);
  return form === "one" ? tr("interface.knowledge_studies_count_one") : tr(STUDY_COUNT_KEYS[form], { count: number(count) });
}

// The scientific studies that support a hypothesis (plan 2026-12-26), pair by pair when it names
// several plants or conditions.
function HypothesisStudiesBlock({ studies }: { studies: NonNullable<KnowledgeItem["studies"]> }) {
  const several = studies.pairs.length > 1;
  return <div className="knowledge-studies">
    <p className={`knowledge-studies-state${studies.state === "supported" ? " knowledge-studies-supported" : ""}`}>
      {studies.state === "supported" ? supportedText(studies.count)
        : tr(studies.state === "none" ? "interface.knowledge_studies_none" : "interface.knowledge_studies_unchecked")}
    </p>
    {studies.pairs.map((pair) => <div key={`${pair.product}|${pair.condition}`}>
      {several && <p>{pair.product} - {pair.condition}: {pairText(pair)}</p>}
      {pair.studies.length > 0 && <StudyRows studies={pair.studies} />}
    </div>)}
    {several && <p className="knowledge-studies-meta">{tr("interface.knowledge_studies_pair_note")}</p>}
  </div>;
}

function StudyRows({ studies }: { studies: NonNullable<KnowledgeItem["studies"]>["pairs"][number]["studies"] }) {
  const [all, setAll] = useState(false);
  return <>
    <ul>
      {(all ? studies : studies.slice(0, STUDIES_SHOWN)).map((study, index) => <li key={study.links[0]?.url ?? index}>
        <span className="knowledge-studies-title">{study.title}</span>
        <span className="knowledge-studies-meta">
          {[study.year, study.journal].filter(Boolean).map((part) => `${part} · `)}
          {study.links.map((link) => <a key={link.url} href={link.url} target="_blank" rel="noreferrer">{link.source}</a>)}
          {`· ${tr("interface.knowledge_studies_support", { percent: number(study.supportPercent) })}`}
        </span>
        <span>{study.summary}</span>
      </li>)}
    </ul>
    {!all && studies.length > STUDIES_SHOWN && <button type="button" className="link-button" onClick={() => setAll(true)}>
      {tr("interface.knowledge_studies_show_all", { count: number(studies.length) })}
    </button>}
  </>;
}

function FreeHypothesisDetails({ free }: { free: NonNullable<KnowledgeItem["freeHypothesis"]> }) {
  const label = TRIBUNAL_LABELS[free.tribunal];
  return <>
    <p className="knowledge-free-meta">
      {tr("interface.knowledge_dream_meta", {
        tribunal: label ? tr(label) : free.tribunal,
        elo: free.elo === null ? "—" : number(Math.round(free.elo)),
        seen: free.seen === null ? "—" : number(free.seen),
      })}
    </p>
    {(free.safetyFlags ?? []).map((flag, index) => <p key={index} className="knowledge-free-warning">
      {tr("interface.knowledge_dream_safety_flag", { product: flag.product, text: flag.text })}
    </p>)}
    {free.dream && <details className="knowledge-free-dream">
      <summary>{tr("interface.knowledge_dream_dream")}</summary>
      <p>{free.dream}</p>
    </details>}
  </>;
}

const DOSSIER_LABELS = {
  condition: "interface.knowledge_dossier_condition",
  herb: "interface.knowledge_dossier_herb",
  free: "interface.knowledge_dossier_free",
} as const;

export function KnowledgeLevelPanel({ message }: { message: KnowledgeLevelMessage }) {
  const kindId = useId();
  const relevanceId = useId();
  const dossierId = useId();
  const searchId = useId();
  const language: Language = message.language ?? "ro";
  const [kind, setKind] = useState<KnowledgeKind | null>(null);
  const [relevance, setRelevance] = useState<KnowledgeRelevance | null>(null);
  const [dossier, setDossier] = useState<KnowledgeDossierType | null>(null);
  const dossierTypes = message.dossierTypes ?? [];
  const [bySubject, setBySubject] = useState(message.subject !== null);
  const [draft, setDraft] = useState(message.query ?? "");
  const [search, setSearch] = useState(message.query ?? "");
  const filters: KnowledgeFilters = {
    kind,
    subject: bySubject ? message.subject?.key ?? null : null,
    query: search.trim() || null,
    relevance,
    dossier,
  };
  const query = useInfiniteQuery({
    queryKey: ["knowledge-level", language, message.level, message.version, filters],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => api.getKnowledgeLevel(message.level, language, message.version, filters, pageParam, signal),
    getNextPageParam: (page) => page.nextOffset ?? undefined,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const terminal = isTerminal(query.error);
  const page = query.data?.pages[0];
  const items = terminal ? [] : query.data?.pages.flatMap((entry) => entry.items ?? []) ?? [];
  const fragments = terminal ? [] : query.data?.pages.flatMap((entry) => entry.fragments ?? []) ?? [];
  const shown = message.level === LEVEL.index ? fragments.length : items.length;
  const published = message.publishedUtc ? new Date(message.publishedUtc).toLocaleDateString(locale(), { dateStyle: "medium" }) : "";
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSearch(draft);
  }
  return <section className="herb-conditions-panel knowledge-panel" aria-label={tr("interface.knowledge_title", { level: message.number })}>
    <div className="chatbot-message-header">
      <DoctorAvatar />
      <div>
        <h3>{tr("interface.knowledge_title", { level: message.number })}</h3>
        <p className="knowledge-summary">{message.level === LEVEL.index
          ? tr("interface.knowledge_summary_fragments", { items_count: number(message.itemsCount), model: message.model })
          : tr("interface.knowledge_summary", { items_count: number(message.itemsCount), date: published, model: message.model })}</p>
      </div>
    </div>
    <div className="herb-evidence-toolbar knowledge-toolbar">
      {message.level !== LEVEL.index && message.kinds.length > 1 && <label htmlFor={kindId}>{tr("interface.knowledge_kind_filter")}
        <select id={kindId} value={kind ?? "all"} onChange={(event) => setKind(event.target.value === "all" ? null : event.target.value as KnowledgeKind)}>
          <option value="all">{tr("common.all")}</option>
          {message.kinds.map((entry) => <option key={entry.kind} value={entry.kind}>{`${tr(KIND_LABELS[entry.kind])} (${number(entry.count)})`}</option>)}
        </select>
      </label>}
      {dossierTypes.length > 1 && <label htmlFor={dossierId}>{tr("interface.knowledge_dossier_filter")}
        <select id={dossierId} value={dossier ?? "all"} onChange={(event) => setDossier(event.target.value === "all" ? null : event.target.value as KnowledgeDossierType)}>
          <option value="all">{tr("common.all")}</option>
          {dossierTypes.map((entry) => <option key={entry.type} value={entry.type}>{`${tr(DOSSIER_LABELS[entry.type])} (${number(entry.count)})`}</option>)}
        </select>
      </label>}
      {message.level === LEVEL.facts && <label htmlFor={relevanceId}>{tr("interface.knowledge_relevance_filter")}
        <select id={relevanceId} value={relevance ?? "all"} onChange={(event) => setRelevance(event.target.value === "all" ? null : event.target.value as KnowledgeRelevance)}>
          <option value="all">{tr("common.all")}</option>
          <option value="normal">{tr("interface.knowledge_relevance_normal")}</option>
          <option value="low">{tr("interface.knowledge_relevance_low")}</option>
        </select>
      </label>}
      {message.subject && <label className="knowledge-subject">
        <input type="checkbox" checked={bySubject} onChange={(event) => setBySubject(event.target.checked)} />
        {tr(message.subject.type === "herb" ? "interface.knowledge_subject_herb" : "interface.knowledge_subject_condition", { name: message.subject.name })}
      </label>}
      <form className="knowledge-search" role="search" onSubmit={submit}>
        <label htmlFor={searchId}>{tr(dossier === "condition" || dossier === "herb" ? "interface.knowledge_search_title_label" : "interface.knowledge_search_label")}
          <input id={searchId} type="search" maxLength={200} value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <button type="submit" disabled={query.isFetching && !query.isFetchingNextPage}>{tr("interface.knowledge_search_button")}</button>
      </form>
    </div>
    {message.query && <p className="knowledge-notice">{tr("interface.knowledge_query_notice", { query: message.query })}</p>}
    <div className="knowledge-results" aria-busy={query.isFetching}>
      {query.isPending && <p role="status">{tr("interface.knowledge_loading")}</p>}
      {query.isError && <div role="alert">
        <p>{errorText(query.error)}</p>
        {!terminal && <button type="button" disabled={query.isFetching} onClick={() => void (query.isFetchNextPageError ? query.fetchNextPage() : query.refetch())}>{tr("interface.herb_evidence_retry")}</button>}
      </div>}
      {message.level === LEVEL.index
        ? fragments.map((fragment) => <FragmentCard key={fragment.chunkId ?? fragment.textSha256} fragment={fragment} />)
        : items.map((item) => <KnowledgeItemCard key={item.itemId} item={item} level={message.level} language={language} />)}
      {!terminal && page && <>
        {shown === 0 && <p>{tr("interface.knowledge_empty")}</p>}
        <p className="herb-evidence-count" role="status">{tr("interface.knowledge_shown", { visible_count: number(shown), total_count: number(page.total) })}</p>
        {query.hasNextPage && !query.isError && <button type="button" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? tr("interface.knowledge_loading") : tr("interface.herb_evidence_more")}</button>}
      </>}
    </div>
  </section>;
}
