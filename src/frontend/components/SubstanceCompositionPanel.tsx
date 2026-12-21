import { useId, useState, type FormEvent } from "react";
import type { SubstanceCompositionMessage } from "../api/types";
import { locale, tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";

const number = (value: number) => value.toLocaleString(locale());

// Text typed without diacritics matches the names written with them.
const plain = (value: string) => value.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

// The substances' composition of a product, laid out like the other levels' panels (KnowledgeLevelPanel),
// with filters over the substances already in the message.
export function SubstanceCompositionPanel({ message }: { message: SubstanceCompositionMessage }) {
  const activityId = useId();
  const searchId = useId();
  const [activity, setActivity] = useState("all");
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const needle = plain(search.trim());
  const items = message.items.filter((item) =>
    (activity === "all" || item.activityKeys.includes(activity))
    && (needle === "" || plain(item.text).includes(needle)));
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
      </div>
    </div>
    <div className="herb-evidence-toolbar knowledge-toolbar">
      {message.activities.length > 0 && <label htmlFor={activityId}>{tr("interface.substance_filter_activity")}
        <select id={activityId} value={activity} onChange={(event) => setActivity(event.target.value)}>
          <option value="all">{tr("common.all")}</option>
          {message.activities.map((entry) => <option key={entry.key} value={entry.key}>{`${entry.label} (${number(entry.count)})`}</option>)}
        </select>
      </label>}
      <form className="knowledge-search" role="search" onSubmit={submit}>
        <label htmlFor={searchId}>{tr("interface.substance_filter_search")}
          <input id={searchId} type="search" maxLength={200} value={draft} onChange={(event) => setDraft(event.target.value)} />
        </label>
        <button type="submit">{tr("interface.knowledge_search_button")}</button>
      </form>
    </div>
    <div className="knowledge-results">
      {items.map((item, index) => <article key={index} className="knowledge-item">
        <p className="knowledge-body">{item.text}</p>
        {item.activities && <p className="knowledge-free-meta">{item.activities}</p>}
      </article>)}
      {items.length === 0 && <p>{tr("interface.knowledge_empty")}</p>}
      <p className="herb-evidence-count" role="status">{tr("interface.knowledge_shown", { visible_count: number(items.length), total_count: number(message.items.length) })}</p>
    </div>
  </section>;
}
