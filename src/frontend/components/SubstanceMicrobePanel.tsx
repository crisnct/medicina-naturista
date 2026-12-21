import { useId, useState, type FormEvent } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type { MicrobeKind, SubstanceMicrobeCard, SubstanceMicrobeFilters, SubstanceMicrobesMessage } from "../api/types";
import { locale, tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";

// The microbes' panel (the microorganisms of the bioactive substances), the administrator's: the
// chat message holds the header, the pages come from /api/substance-microbes.
const KIND_LABELS = {
  bacterium: "interface.substance_microbes_kind_bacterium",
  fungus: "interface.substance_microbes_kind_fungus",
  virus: "interface.substance_microbes_kind_virus",
} as const satisfies Record<MicrobeKind, string>;

const NONE_LABELS = {
  bacterium: "interface.substance_microbes_none_bacterium",
  fungus: "interface.substance_microbes_none_fungus",
  virus: "interface.substance_microbes_none_virus",
} as const satisfies Record<MicrobeKind, string>;

// A stale page means a new publication: the panel stops and asks for the question again.
const TERMINAL_CODES = ["KNOWLEDGE_STALE", "SESSION_EXPIRED", "SESSION_CLOSED"];

const number = (value: number) => value.toLocaleString(locale());

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : tr("interface.knowledge_error");
}

function isTerminal(error: unknown): boolean {
  return error instanceof ApiError && TERMINAL_CODES.includes(error.code ?? "");
}

function SubstanceCard({ card }: { card: SubstanceMicrobeCard }) {
  const title = card.nameRo || card.nameEn;
  return <article className="knowledge-item substance-microbe-card">
    <h4 className="substance-microbe-title">
      {title}
      {card.nameEn && card.nameEn.toLowerCase() !== title.toLowerCase() && <span className="substance-microbe-english"> ({card.nameEn})</span>}
    </h4>
    {card.groups.map((group) => <div key={group.kind} className="substance-microbe-group">
      <h5>{tr(KIND_LABELS[group.kind])}</h5>
      {group.state === "unanswered" && <p className="knowledge-missing">{tr("interface.substance_microbes_unanswered")}</p>}
      {group.state === "none" && <p className="knowledge-missing">{tr(NONE_LABELS[group.kind])}</p>}
      {group.state === "listed" && group.microbes.length === 0 && <p className="knowledge-missing">{tr("interface.substance_microbes_no_match")}</p>}
      {group.microbes.length > 0 && <ul className="substance-microbe-list">
        {group.microbes.map((microbe) => <li key={microbe.id}>
          <span>{microbe.name}</span>
          <span className="knowledge-badge">{tr("interface.substance_microbes_score", { score: microbe.score })}</span>
          {microbe.measure && <span className="knowledge-badge">{microbe.measure}</span>}
          {microbe.articles != null && <span className="knowledge-badge">{tr("interface.substance_microbes_articles", { count: microbe.articles })}</span>}
        </li>)}
      </ul>}
    </div>)}
  </article>;
}

export function SubstanceMicrobePanel({ message }: { message: SubstanceMicrobesMessage }) {
  const kindId = useId();
  const searchId = useId();
  const [kind, setKind] = useState<MicrobeKind | null>(null);
  const [bySubject, setBySubject] = useState(message.subject !== null);
  const [draft, setDraft] = useState(message.query ?? "");
  const [search, setSearch] = useState(message.query ?? "");
  const filters: SubstanceMicrobeFilters = {
    kind,
    subject: bySubject ? message.subject?.key ?? null : null,
    query: search.trim() || null,
  };
  const query = useInfiniteQuery({
    queryKey: ["substance-microbes", message.version, filters],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => api.getSubstanceMicrobes(message.version, filters, pageParam, signal),
    getNextPageParam: (page) => page.nextOffset ?? undefined,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const terminal = isTerminal(query.error);
  const page = query.data?.pages[0];
  const items = terminal ? [] : query.data?.pages.flatMap((entry) => entry.items) ?? [];
  const published = message.publishedUtc ? new Date(message.publishedUtc).toLocaleDateString(locale(), { dateStyle: "medium" }) : "";
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSearch(draft);
  }
  return <section className="herb-conditions-panel knowledge-panel" aria-label={tr("interface.substance_microbes_title")}>
    <div className="chatbot-message-header">
      <DoctorAvatar />
      <div>
        <h3>{tr("interface.substance_microbes_title")}</h3>
        <p className="knowledge-summary">{tr("interface.substance_microbes_summary", {
          substances: number(message.substancesCount),
          links: number(message.linksCount),
          microorganisms: number(message.microorganismsCount),
          date: published,
          model: message.model,
        })}</p>
        <p className="knowledge-notice">{tr("interface.substance_microbes_notice")}</p>
        {(message.unmatchedNames ?? 0) > 0 && <p className="knowledge-notice">{tr("interface.substance_microbes_unmatched", { count: number(message.unmatchedNames ?? 0) })}</p>}
        {message.pairsChecked != null && message.pairsWithArticles != null && <p className="knowledge-notice">{tr("interface.substance_microbes_evidence", { kept: number(message.pairsWithArticles), checked: number(message.pairsChecked) })}</p>}
      </div>
    </div>
    <div className="herb-evidence-toolbar knowledge-toolbar">
      <label htmlFor={kindId}>{tr("interface.knowledge_kind_filter")}
        <select id={kindId} value={kind ?? "all"} onChange={(event) => setKind(event.target.value === "all" ? null : event.target.value as MicrobeKind)}>
          <option value="all">{tr("common.all")}</option>
          {message.kinds.map((entry) => <option key={entry.kind} value={entry.kind}>{`${tr(KIND_LABELS[entry.kind])} (${number(entry.count)})`}</option>)}
        </select>
      </label>
      {message.subject && <label className="knowledge-subject">
        <input type="checkbox" checked={bySubject} onChange={(event) => setBySubject(event.target.checked)} />
        {tr(message.subject.type === "substance" ? "interface.substance_microbes_subject_substance" : "interface.substance_microbes_subject_microbe", { name: message.subject.name })}
      </label>}
      <form className="knowledge-search" role="search" onSubmit={submit}>
        <label htmlFor={searchId}>{tr("interface.substance_microbes_search_label")}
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
      {items.map((card) => <SubstanceCard key={card.key} card={card} />)}
      {!terminal && page && <>
        {items.length === 0 && <p>{tr("interface.knowledge_empty")}</p>}
        <p className="herb-evidence-count" role="status">{tr("interface.knowledge_shown", { visible_count: number(items.length), total_count: number(page.total) })}</p>
        {query.hasNextPage && !query.isError && <button type="button" disabled={query.isFetching} onClick={() => void query.fetchNextPage()}>{query.isFetchingNextPage ? tr("interface.knowledge_loading") : tr("interface.herb_evidence_more")}</button>}
      </>}
    </div>
  </section>;
}
