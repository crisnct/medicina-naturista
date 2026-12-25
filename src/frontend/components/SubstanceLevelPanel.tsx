import { useId, useState, type FormEvent } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type { SubstanceLevelCard, SubstanceLevelFilters, SubstanceLevelMessage } from "../api/types";
import { locale, tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";

// A newer publication means the panel's run is gone: it stops and asks for the question again.
const TERMINAL_CODES = ["KNOWLEDGE_STALE", "SESSION_EXPIRED", "SESSION_CLOSED"];

const number = (value: number) => value.toLocaleString(locale());

function errorText(error: unknown): string {
  return error instanceof ApiError ? error.message : tr("interface.knowledge_error");
}

function isTerminal(error: unknown): boolean {
  return error instanceof ApiError && TERMINAL_CODES.includes(error.code ?? "");
}

const capitalized = (text: string) => text.charAt(0).toLocaleUpperCase(locale()) + text.slice(1);

function SubstanceCard({ card }: { card: SubstanceLevelCard }) {
  return <article className="knowledge-item">
    <h4 className="substance-microbe-title">
      {capitalized(card.name)}
      <span className="substance-card-meta">{` - ${card.products}${card.activities ? ` - ${card.activities}` : ""}`}</span>
    </h4>
    {card.top.length > 0 && <ul className="substance-microbe-list">
      {card.top.map((product, index) => <li key={index}>{product}</li>)}
    </ul>}
    {card.more && <p className="knowledge-missing">{card.more}</p>}
  </article>;
}

// The substances level as a whole, laid out like the other levels' panels (KnowledgeLevelPanel): the substances
// the published run holds, with the products that hold each, filtered and paged by the server.
export function SubstanceLevelPanel({ message }: { message: SubstanceLevelMessage }) {
  const activityId = useId();
  const searchId = useId();
  const [activity, setActivity] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const filters: SubstanceLevelFilters = { activity, query: search.trim() || null };
  const query = useInfiniteQuery({
    queryKey: ["substance-level", message.language, message.version, filters],
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => api.getSubstanceLevel(message.version, message.language, filters, pageParam, signal),
    getNextPageParam: (page) => page.nextOffset ?? undefined,
    staleTime: Infinity,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  const terminal = isTerminal(query.error);
  const page = query.data?.pages[0];
  const items = terminal ? [] : query.data?.pages.flatMap((entry) => entry.items) ?? [];
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSearch(draft);
  }
  return <section className="herb-conditions-panel knowledge-panel" aria-label={message.title}>
    <div className="chatbot-message-header">
      <DoctorAvatar />
      <div>
        <h3>{message.title}</h3>
        <p className="knowledge-summary">{message.note}</p>
        <p className="knowledge-summary">{message.summary}</p>
        {message.hints.map((hint, index) => <p key={index} className="knowledge-notice">{hint}</p>)}
      </div>
    </div>
    <div className="herb-evidence-toolbar knowledge-toolbar">
      {message.activities.length > 0 && <label htmlFor={activityId}>{tr("interface.substance_filter_activity")}
        <select id={activityId} value={activity ?? "all"} onChange={(event) => setActivity(event.target.value === "all" ? null : event.target.value)}>
          <option value="all">{tr("common.all")}</option>
          {message.activities.map((entry) => <option key={entry.key} value={entry.key}>{`${entry.label} (${number(entry.count)})`}</option>)}
        </select>
      </label>}
      <form className="knowledge-search" role="search" onSubmit={submit}>
        <label htmlFor={searchId}>{tr("interface.substance_filter_search")}
          <input id={searchId} type="search" maxLength={200} value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <button type="submit" disabled={query.isFetching && !query.isFetchingNextPage}>{tr("interface.knowledge_search_button")}</button>
      </form>
    </div>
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
