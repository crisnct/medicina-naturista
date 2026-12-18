import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type { StudyCacheState, StudySource } from "../api/types";
import { type Language, tr, useLanguage } from "../lib/texts";

// Case and diacritics do not matter when searching a condition.
const folded = (value: string) => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase();

type Condition = StudyCacheState["conditions"][number];

// A dropdown over the cached conditions, alphabetical, filtered by what is typed. The list is a
// native listbox, which stays quick however long the cache gets.
function ConditionPicker({ conditions, selected, onPick }: {
  conditions: Condition[];
  selected: Condition | undefined;
  onPick: (id: number | null) => void;
}) {
  const language = useLanguage();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const list = useRef<HTMLSelectElement>(null);
  const sorted = useMemo(
    () => [...conditions].sort((a, b) => a.name.localeCompare(b.name, language))
      .map((condition) => ({ condition, key: folded(condition.name) })),
    [conditions, language],
  );
  const wanted = folded(search.trim());
  const matches = wanted ? sorted.filter((item) => item.key.includes(wanted)) : sorted;
  const pick = (id: number) => { onPick(id); setOpen(false); };

  return (
    <div className="study-cache-picker">
      <input type="text" role="combobox" aria-expanded={open} aria-controls="study-cache-conditions" autoComplete="off"
        aria-label={tr("interface.cache_condition_label")} placeholder={tr("interface.cache_condition_search")}
        value={open ? search : selected?.name ?? ""}
        onFocus={() => { setSearch(""); setOpen(true); }}
        onClick={() => setOpen(true)}
        onChange={(event) => { setSearch(event.target.value); setOpen(true); onPick(null); }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); list.current?.focus(); }
          if (event.key === "Enter" && open && matches.length > 0) { event.preventDefault(); pick(matches[0].condition.id); }
          // Escape closes the list and nothing around it.
          if (event.key === "Escape" && open) { event.preventDefault(); event.stopPropagation(); setOpen(false); }
        }} />
      {conditions.length === 0 && <p className="learning-note" role="status">{tr("interface.cache_condition_none")}</p>}
      {open && conditions.length > 0 && (matches.length === 0
        ? <p className="learning-note" role="status">{tr("interface.cache_condition_no_match")}</p>
        : (
          <select ref={list} id="study-cache-conditions" size={8} aria-label={tr("interface.cache_condition_label")}
            value={selected?.id ?? ""} onChange={(event) => pick(Number(event.target.value))}>
            {matches.map(({ condition }) => (
              <option key={condition.id} value={condition.id}>
                {tr("interface.cache_condition_option", { name: condition.name, products: condition.products, findings: condition.findings })}
              </option>
            ))}
          </select>
        ))}
    </div>
  );
}

const cacheKey = (language: Language, source: StudySource) => ["study-cache", language, source];

// The name of a source as the texts spell it ("Europe PMC", "NCBI PubMed").
export const sourceName = (source: StudySource) =>
  tr(source === "europe_pmc" ? "interface.cache_source_europe_pmc" : "interface.cache_source_pubmed");

// What one source's cache holds, read when the administration page opens; its tab shows its searches.
export function useStudyCache(source: StudySource, enabled = true) {
  const language = useLanguage();
  return useQuery({
    queryKey: cacheKey(language, source),
    queryFn: ({ signal }) => api.getStudyCache(language, source, signal),
    gcTime: 0,
    retry: false,
    enabled,
  });
}

// The administration page's tab of one source's cache of the report's study check, invalidated
// whole or for one condition; the other source's cache stays. A deletion asks once more first.
export function StudyCachePanel({ source }: { source: StudySource }) {
  const language = useLanguage();
  const client = useQueryClient();
  const [scope, setScope] = useState<"all" | "condition">("all");
  const [conditionId, setConditionId] = useState<number | null>(null);
  const [confirming, setConfirming] = useState(false);
  const key = cacheKey(language, source);
  const query = useStudyCache(source);
  const clear = useMutation({
    mutationFn: (id: number | null) => api.clearStudyCache(language, source, id),
    onSuccess: (state: StudyCacheState) => {
      client.setQueryData(key, state);
      setConditionId(null);
      setScope("all");
    },
    onSettled: () => setConfirming(false),
  });

  const state = query.data;
  const conditions = state?.conditions ?? [];
  const selected = conditions.find((condition) => condition.id === conditionId);
  const empty = state !== undefined && state.searches === 0 && state.articles === 0;
  const ready = scope === "all" ? !empty : selected !== undefined;
  const failure = clear.error ?? query.error;
  // A new choice is a new question: the earlier confirmation and result no longer apply.
  const choose = (next: () => void) => { next(); setConfirming(false); clear.reset(); };

  return (
    <div className="study-cache-panel">
      {query.isPending && <span className="loader" aria-hidden="true" />}
      {failure && <p className="learning-alert" role="alert">{errorMessage(failure, tr("interface.cache_failed"))}</p>}
      {clear.isSuccess && <p className="learning-info" role="status">{tr("interface.cache_cleared")}</p>}
      {state && (
        <>
          <p className="learning-note">
            {empty ? tr("interface.cache_empty") : tr("interface.cache_summary", { searches: state.searches, articles: state.articles })}
          </p>
          <fieldset className="study-cache-scope" disabled={clear.isPending}>
              <label>
                <input type="radio" name="study-cache-scope" checked={scope === "all"} onChange={() => choose(() => setScope("all"))} />
                {tr("interface.cache_scope_all")}
              </label>
              <label>
                <input type="radio" name="study-cache-scope" checked={scope === "condition"}
                  onChange={() => choose(() => setScope("condition"))} />
                {tr("interface.cache_scope_condition")}
              </label>
              {scope === "condition" && (
                <ConditionPicker conditions={conditions} selected={selected}
                  onPick={(id) => choose(() => setConditionId(id))} />
              )}
          </fieldset>
          {confirming ? (
            <div className="study-cache-confirm" role="alertdialog" aria-label={tr("interface.cache_clear")}>
              <p>{scope === "all"
                ? tr("interface.cache_confirm_all", { source: sourceName(source) })
                : tr("interface.cache_confirm_condition", { name: selected?.name ?? "", source: sourceName(source) })}</p>
              <div className="study-cache-actions">
                <button type="button" className="secondary-button" onClick={() => setConfirming(false)} disabled={clear.isPending}>
                  {tr("interface.cache_cancel")}
                </button>
                <button type="button" className="study-cache-delete" disabled={clear.isPending || !ready}
                  onClick={() => clear.mutate(scope === "all" ? null : conditionId)}>
                  {tr("interface.cache_confirm_yes")}
                </button>
              </div>
            </div>
          ) : (
            <div className="study-cache-actions">
              <button type="button" className="study-cache-delete" disabled={!ready} onClick={() => { clear.reset(); setConfirming(true); }}>
                {tr("interface.cache_clear")}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
