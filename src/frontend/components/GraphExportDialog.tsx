import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type {
  DreamsGraphSubject, DreamsGraphSubjects, GraphShow, GraphSubject, GraphSubjects, LinksGraphSubject,
  LinksGraphSubjects, PublishedGraph,
} from "../api/types";
import type { ExportReply, ExportRequest } from "../lib/graphExport.worker";
import type { SvgLabels } from "../lib/graphSvg";
import { locale, tr, useLanguage } from "../lib/texts";
import { number } from "./LearningControl";
import { type PickerOption, SearchPicker } from "./SearchPicker";

// "Vizualizare graf" of the facts', the links' and the dreams' rows (plans 2026-12-22): the published
// graph of one of them, whole or around one condition or product (of the dreams, one dream too), drawn
// as an SVG kept in memory and shown in a new tab of the browser.

export type GraphLevel = "facts" | "links" | "dreams";
type Scope = "all" | "condition" | "product" | "dream";
type Stage = "reading" | "layout" | "writing";

// What differs between the levels in the window.
const LEVELS = {
  facts: { title: "interface.learning_graph_title", changed: "interface.learning_graph_run_changed", shows: [] },
  links: {
    title: "interface.learning_graph_links_title", changed: "interface.learning_graph_links_run_changed",
    shows: ["all", "hypotheses", "connections"],
  },
  dreams: {
    title: "interface.learning_graph_dreams_title", changed: "interface.learning_graph_dreams_run_changed",
    shows: ["all", "plausible"],
  },
} as const satisfies Record<GraphLevel, { title: string; changed: string; shows: readonly GraphShow[] }>;
// The filter's choices, and what the lists say of a subject it leaves without anything.
const SHOWS = {
  all: { label: "interface.learning_graph_show_all", none: "interface.learning_graph_no_pairs" },
  hypotheses: { label: "interface.learning_graph_show_hypotheses", none: "interface.learning_graph_no_hypotheses" },
  connections: { label: "interface.learning_graph_show_connections", none: "interface.learning_graph_no_connections" },
  plausible: { label: "interface.learning_graph_show_plausible", none: "interface.learning_graph_no_plausible_dreams" },
} as const satisfies Record<GraphShow, { label: string; none: string }>;
const STAGES = {
  reading: "interface.learning_graph_stage_reading",
  layout: "interface.learning_graph_stage_layout",
  writing: "interface.learning_graph_stage_writing",
} as const satisfies Record<Stage, string>;
const KINDS = {
  herb: "interface.learning_graph_kind_herb",
  condition: "interface.learning_graph_kind_condition",
  constituent: "interface.learning_graph_kind_constituent",
  process: "interface.learning_graph_kind_process",
  symptom: "interface.learning_graph_kind_symptom",
  drug: "interface.learning_graph_kind_drug",
  organ: "interface.learning_graph_kind_organ",
  microbe: "interface.learning_graph_kind_microbe",
  property: "interface.learning_graph_kind_property",
  term: "interface.learning_graph_kind_term",
  dream: "interface.learning_graph_kind_dream",
  idea: "interface.learning_graph_kind_idea",
} as const;
// The words of the dreams' pictures.
const VERDICTS = {
  plausible: "interface.learning_graph_dream_verdict_plausible",
  weak: "interface.learning_graph_dream_verdict_weak",
  rediscovered: "interface.learning_graph_dream_verdict_rediscovered",
  unanchored: "interface.learning_graph_dream_verdict_unanchored",
  contradicted: "interface.learning_graph_dream_verdict_contradicted",
} as const;
const DREAM_KINDS = {
  hypothesis: "interface.knowledge_kind_hypothesis",
  combination: "interface.knowledge_kind_combination",
  transfer: "interface.knowledge_kind_transfer",
  population: "interface.knowledge_kind_population",
  research_gap: "interface.knowledge_kind_research_gap",
  connection: "interface.knowledge_kind_connection",
  precaution: "interface.knowledge_kind_precaution",
  safety_concern: "interface.knowledge_kind_safety_concern",
} as const;
const STRATEGIES = {
  walk: "interface.learning_graph_dream_strategy_walk",
  bridge: "interface.learning_graph_dream_strategy_bridge",
  bridge_term: "interface.learning_graph_dream_strategy_bridge_term",
  transfer: "interface.learning_graph_dream_strategy_transfer",
  mutate: "interface.learning_graph_dream_strategy_mutate",
  crossover: "interface.learning_graph_dream_strategy_crossover",
  gap: "interface.learning_graph_dream_strategy_gap",
  combo: "interface.learning_graph_dream_strategy_combo",
} as const;
const SIGNALS = {
  in_links: "interface.learning_graph_dream_signal_in_links",
  kge_top: "interface.learning_graph_dream_signal_kge_top",
  lbd: "interface.learning_graph_dream_signal_lbd",
  juxtaposed: "interface.learning_graph_dream_signal_juxtaposed",
  rediscovered: "interface.learning_graph_dream_signal_rediscovered",
  corpus_contradicted: "interface.learning_graph_dream_signal_corpus_contradicted",
} as const;
const DREAM_ORIGINS = {
  fact: "interface.learning_graph_dream_origin_fact",
  cited: "interface.learning_graph_dream_origin_cited",
  new: "interface.learning_graph_dream_origin_new",
} as const;
const BOOKS = {
  supports: "interface.learning_graph_dream_books_supports",
  contradicts: "interface.learning_graph_dream_books_contradicts",
  silent: "interface.learning_graph_dream_books_silent",
  unasked: "interface.learning_graph_dream_books_unasked",
} as const;
const RELATIONS = {
  helps: "interface.learning_graph_relation_helps",
  treats: "interface.learning_graph_relation_treats",
  prevents: "interface.learning_graph_relation_prevents",
  contains: "interface.learning_graph_relation_contains",
  property: "interface.learning_graph_relation_property",
  acts_on: "interface.learning_graph_relation_acts_on",
  stimulates: "interface.learning_graph_relation_stimulates",
  inhibits: "interface.learning_graph_relation_inhibits",
  acts_against: "interface.learning_graph_relation_acts_against",
  symptom_of: "interface.learning_graph_relation_symptom_of",
  affects: "interface.learning_graph_relation_affects",
  causes: "interface.learning_graph_relation_causes",
  lowers: "interface.learning_graph_relation_lowers",
  raises: "interface.learning_graph_relation_raises",
  form_of: "interface.learning_graph_relation_form_of",
  hypothesis: "interface.learning_graph_relation_hypothesis",
  connection: "interface.learning_graph_relation_connection",
  analog: "interface.learning_graph_relation_analog",
} as const;
const ORIGINS = {
  model: "interface.learning_graph_svg_model",
  rule: "interface.learning_graph_svg_rule",
} as const;
const STATUSES = {
  unverified: "interface.knowledge_verification_unverified",
  supported: "interface.knowledge_verification_supported",
  contradicted: "interface.knowledge_verification_contradicted",
  no_evidence: "interface.knowledge_verification_no_evidence",
} as const;
const ITEM_LABELS = {
  single_source: "interface.learning_graph_svg_single_source",
  model_composition: "interface.knowledge_model_composition",
} as const;

type Word = (typeof KINDS)[keyof typeof KINDS] | (typeof RELATIONS)[keyof typeof RELATIONS]
  | (typeof ORIGINS)[keyof typeof ORIGINS] | (typeof STATUSES)[keyof typeof STATUSES]
  | (typeof ITEM_LABELS)[keyof typeof ITEM_LABELS] | (typeof VERDICTS)[keyof typeof VERDICTS]
  | (typeof DREAM_KINDS)[keyof typeof DREAM_KINDS] | (typeof STRATEGIES)[keyof typeof STRATEGIES]
  | (typeof SIGNALS)[keyof typeof SIGNALS] | (typeof DREAM_ORIGINS)[keyof typeof DREAM_ORIGINS]
  | (typeof BOOKS)[keyof typeof BOOKS];
const words = (keys: Record<string, Word>) =>
  Object.fromEntries(Object.entries(keys).map(([name, key]) => [name, tr(key)]));

const day = (iso: string | null) => (iso === null ? "—" : new Date(iso).toLocaleDateString(locale()));

const progressText = (stage: Stage, percent: number) =>
  tr("interface.learning_graph_progress", { stage: tr(STAGES[stage]), percent });

// What the new tab says until the picture is ready; returns how to tell it how far the drawing is.
function waitingPage(tab: Window, title: string): (stage: Stage, percent: number) => void {
  const page = tab.document;
  page.title = title;
  page.body.style.cssText = "margin: 32px; font: 16px system-ui, sans-serif";
  const text = page.createElement("p");
  const bar = page.createElement("progress");
  bar.max = 100;
  page.body.append(text, bar);
  return (stage, percent) => {
    text.textContent = progressText(stage, percent);
    bar.value = percent;
  };
}

const dreamLabels = (): SvgLabels["dreams"] => ({
  verdicts: words(VERDICTS),
  kinds: words(DREAM_KINDS),
  strategies: words(STRATEGIES),
  signals: words(SIGNALS),
  origins: words(DREAM_ORIGINS),
  books: words(BOOKS),
  // The picture puts the values in the places.
  head: tr("interface.learning_graph_dream_head", { rank: "{rank}", ranked: "{ranked}" }),
  unranked: tr("interface.learning_graph_dream_unranked"),
  elo: tr("interface.learning_graph_dream_elo", { elo: "{elo}" }),
  products: tr("interface.learning_graph_dream_products", { names: "{names}" }),
  conditions: tr("interface.learning_graph_dream_conditions", { names: "{names}" }),
  population: `${tr("interface.knowledge_detail_population")} {text}`,
  form: tr("interface.learning_graph_dream_form", { text: "{text}" }),
  tribunal: tr("interface.learning_graph_dream_tribunal", { dossier: "{dossier}", rule: "{rule}", links: "{links}" }),
  yes: tr("interface.learning_graph_dream_yes"),
  no: tr("interface.learning_graph_dream_no"),
  record: tr("interface.learning_graph_dream_record", { won: "{won}", lost: "{lost}", split: "{split}" }),
  seed: tr("interface.learning_graph_dream_seed", { strategy: "{strategy}" }),
  parents: tr("interface.learning_graph_dream_parents", { names: "{names}" }),
  children: tr("interface.learning_graph_dream_children", { names: "{names}" }),
  ref: tr("interface.learning_graph_dream_ref", { rank: "{rank}" }),
  unrankedRef: tr("interface.learning_graph_dream_unranked_ref"),
  chain: tr("interface.learning_graph_dream_chain"),
  questionCount: tr("interface.learning_graph_dream_question_count", { count: "{count}" }),
  questions: tr("interface.learning_graph_dream_questions"),
  matches: tr("interface.learning_graph_dream_matches"),
  family: tr("interface.learning_graph_dream_family"),
  raw: tr("interface.knowledge_dream_dream"),
  safety: tr("interface.knowledge_dream_safety_flag", { product: "{product}", text: "{text}" }),
  match: tr("interface.learning_graph_dream_match", { result: "{result}", opponent: "{opponent}" }),
  won: tr("interface.learning_graph_dream_won"),
  lost: tr("interface.learning_graph_dream_lost"),
  split: tr("interface.learning_graph_dream_split"),
  asA: tr("interface.learning_graph_dream_as_a"),
  asB: tr("interface.learning_graph_dream_as_b"),
  outside: tr("interface.learning_graph_dream_outside", { names: "{names}" }),
  legendVerdicts: tr("interface.learning_graph_dream_legend_verdicts"),
  legendRelations: tr("interface.learning_graph_dream_legend_relations"),
  jump: tr("interface.learning_graph_dream_jump"),
  contradicted: tr("interface.learning_graph_dream_contradicted"),
  bandLinks: tr("interface.learning_graph_dream_band_links", { first: "{first}", second: "{second}", count: "{count}" }),
  bandSteps: tr("interface.learning_graph_dream_band_steps",
    { first: "{first}", second: "{second}", count: "{count}", origins: "{origins}" }),
  counts: {
    fact: tr("interface.learning_graph_dream_count_fact", { count: "{count}" }),
    cited: tr("interface.learning_graph_dream_count_cited", { count: "{count}" }),
    new: tr("interface.learning_graph_dream_count_new", { count: "{count}" }),
  },
});

// The worker's picture; stopping the signal ends it.
function draw(
  graph: PublishedGraph, labels: SvgLabels, single: boolean, signal: AbortSignal, onPercent: (percent: number) => void,
): Promise<Blob> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const worker = new Worker(new URL("../lib/graphExport.worker.ts", import.meta.url), { type: "module" });
    const done = () => {
      signal.removeEventListener("abort", stop);
      worker.terminate();
    };
    const stop = () => {
      done();
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal.addEventListener("abort", stop);
    worker.onmessage = ({ data }: MessageEvent<ExportReply>) => {
      if ("percent" in data) {
        onPercent(data.percent);
        return;
      }
      done();
      resolve(data.file);
    };
    worker.onerror = (event) => {
      done();
      reject(new Error(event.message));
    };
    worker.postMessage({ graph, labels, single } satisfies ExportRequest);
  });
}

export function GraphExportDialog({ level, onClose }: { level: GraphLevel; onClose: () => void }) {
  const language = useLanguage();
  const ref = useRef<HTMLDialogElement>(null);
  const subjects = useQuery<GraphSubjects | LinksGraphSubjects | DreamsGraphSubjects>({
    queryKey: ["graph-subjects", level, language],
    queryFn: ({ signal }) => (level === "dreams" ? api.getDreamsGraphSubjects(language, signal)
      : level === "links" ? api.getLinksGraphSubjects(language, signal) : api.getGraphSubjects(language, signal)),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  });
  const [show, setShow] = useState<GraphShow>("all");
  const [scope, setScope] = useState<Scope>("all");
  const [conditionId, setConditionId] = useState<number | null>(null);
  const [productId, setProductId] = useState<number | null>(null);
  const [dreamId, setDreamId] = useState<number | null>(null);
  const [job, setJob] = useState<{ stage: Stage; percent: number } | null>(null);
  // The bar shows only for a drawing that takes more than 2 seconds.
  const [slow, setSlow] = useState(false);
  const [opened, setOpened] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const running = useRef<AbortController | null>(null);

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal?.();
    return () => {
      running.current?.abort();
      dialog?.close?.();
    };
  }, []);

  const data = subjects.data;
  // A list's entry; one with nothing to show is marked and cannot be picked.
  const option = useMemo(() => (
    item: GraphSubject | LinksGraphSubject | DreamsGraphSubject, shown: string,
  ): PickerOption => {
    const count = "edges" in item ? item.edges
      : "dreams" in item ? (show === "plausible" ? item.plausible : item.dreams)
        : show === "hypotheses" || show === "connections" ? item[show] : item.hypotheses + item.connections;
    const none = "edges" in item ? "interface.learning_graph_no_edges"
      : "dreams" in item && show === "all" ? "interface.learning_graph_no_dreams" : SHOWS[show].none;
    return { id: item.id, name: item.name, disabled: count === 0, text: count === 0 ? tr(none, { option: shown }) : shown };
  }, [show]);
  const conditions = useMemo(
    () => (data?.conditions ?? []).map((item) => option(item, item.name)), [data, option]);
  const products = useMemo(() => (data?.products ?? []).map((item) =>
    option(item, tr("interface.learning_graph_product_option", { name: item.name, category: item.category }))),
  [data, option]);
  // The dreams in the order of their Elo, each on a row that is searched whole.
  const dreams = useMemo(() => (data && "dreams" in data ? data.dreams : []).map((dream): PickerOption => {
    const verdict = VERDICTS[dream.verdict as keyof typeof VERDICTS];
    const row = `${dream.rank === null ? "—" : number(dream.rank)} · ${verdict ? tr(verdict) : dream.verdict} · `
      + `${dream.products.join(" + ")}: ${dream.statement}…`;
    const disabled = show === "plausible" && dream.verdict !== "plausible";
    return {
      id: dream.id, name: row, disabled,
      text: disabled ? tr("interface.learning_graph_not_plausible", { option: row }) : row,
    };
  }), [data, show]);

  const lists = { condition: conditions, product: products, dream: dreams };
  const pickedIds = { condition: conditionId, product: productId, dream: dreamId };
  const picked = scope === "all" ? null
    : lists[scope].find((entry) => entry.id === pickedIds[scope] && !entry.disabled);
  const chosen = scope === "all" || picked !== undefined;
  const subject = scope === "all" || !picked ? null : `${scope === "product" ? "herb" : scope}:${picked.id}`;
  const busy = job !== null;
  // A new choice: the earlier result no longer applies.
  const choose = (next: () => void) => {
    next();
    setOpened(null);
    setFailure(null);
  };

  // The line under the window's title: the run the lists are of.
  const runLine = () => {
    if (!data) return null;
    const run = data.run;
    const date = day(run.publishedUtc);
    if ("nodes" in run) {
      return tr("interface.learning_graph_run", { date, nodes: number(run.nodes), edges: number(run.edges) });
    }
    return "dreams" in run
      ? tr("interface.learning_graph_dreams_run", {
        date, dreams: number(run.dreams), plausible: number(run.plausible),
      })
      : tr("interface.learning_graph_links_run", {
        date, hypotheses: number(run.hypotheses), connections: number(run.connections),
      });
  };

  // The picture's title and words, and what the window says once it is shown.
  const describe = (graph: PublishedGraph): { labels: SvgLabels; done: string } => {
    const date = day(graph.publishedUtc);
    const nodes = number(graph.nodes.length);
    // A dream's links to the nodes it touches are no edges of the graph.
    const edges = number(graph.edges.filter((edge) => edge[5] !== "about").length);
    let title: string;
    if (level === "facts") {
      title = picked ? tr("interface.learning_graph_svg_title_of", { name: picked.name, date, nodes, edges })
        : tr("interface.learning_graph_svg_title_all", { date, nodes, edges });
    } else if (level === "dreams") {
      const cards = graph.dreams ?? [];
      const counts = {
        date, nodes, dreams: number(cards.length),
        plausible: number(cards.filter((card) => card.verdict === "plausible").length),
      };
      if (scope === "dream") {
        title = tr("interface.learning_graph_dreams_svg_title_dream",
          { name: (cards[0]?.products ?? []).join(" + "), date });
      } else {
        title = picked ? tr("interface.learning_graph_dreams_svg_title_of", { name: picked.name, ...counts })
          : tr("interface.learning_graph_dreams_svg_title_all", counts);
        if (show !== "all") title = `${title} · ${tr(SHOWS[show].label)}`;
      }
    } else {
      const count = (relation: string) => number(
        graph.edges.filter((edge) => graph.relations[edge[2]] === relation).length);
      const counts = { date, nodes, hypotheses: count("hypothesis"), connections: count("connection") };
      title = picked ? tr("interface.learning_graph_links_svg_title_of", { name: picked.name, ...counts })
        : tr("interface.learning_graph_links_svg_title_all", counts);
      // A filtered picture says what it shows.
      if (show !== "all") title = `${title} · ${tr(SHOWS[show].label)}`;
    }
    const labels: SvgLabels = {
      locale: locale(),
      title,
      kinds: words(KINDS),
      relations: words(RELATIONS),
      conflict: tr(level === "links" ? "interface.knowledge_verification_contradicted"
        : "interface.learning_graph_svg_conflict"),
      // The worker puts the counts and the names in the places.
      sources: tr("interface.learning_graph_svg_sources", { support: "{support}", against: "{against}" }),
      more: tr("interface.learning_graph_svg_more", { count: "{count}" }),
      band: tr("interface.learning_graph_svg_band", { first: "{first}", second: "{second}", count: "{count}" }),
      bandsNote: tr("interface.learning_graph_svg_bands"),
      ...(level === "dreams" ? { dreams: dreamLabels() } : {}),
      ...(level !== "links" ? {} : {
        links: {
          origins: words(ORIGINS),
          statuses: words(STATUSES),
          itemLabels: words(ITEM_LABELS),
          agreement: tr("interface.knowledge_agreement", { agreeing: "{agreeing}", samples: "{samples}" }),
          noAgreement: tr("interface.knowledge_agreement_none"),
          chains: tr("interface.learning_graph_svg_chains"),
        },
      }),
    };
    return { labels, done: tr("interface.learning_graph_opened", { nodes, edges }) };
  };

  const run = async () => {
    if (!data || !chosen) return;
    setOpened(null);
    setFailure(null);
    // Opened at the click itself: a browser refuses a new tab asked for later.
    const tab = window.open("", "_blank");
    if (!tab) {
      setFailure(tr("interface.learning_graph_blocked"));
      return;
    }
    const tellTab = waitingPage(tab, tr(LEVELS[level].title));
    const controller = new AbortController();
    running.current = controller;
    const tell = (stage: Stage, percent: number) => {
      // The admin closed the new tab: nothing is left to draw for.
      if (tab.closed) {
        controller.abort();
        return;
      }
      tellTab(stage, percent);
      setJob({ stage, percent });
    };
    let shown = false;
    const timer = window.setTimeout(() => setSlow(true), 2000);
    try {
      tell("reading", 0);
      const graph = await (level === "dreams" ? api.getDreamsGraph(subject, show, controller.signal)
        : level === "links" ? api.getLinksGraph(subject, show, controller.signal)
          : api.getGraph(subject, controller.signal));
      if (graph.runId !== data.run.id) {
        await subjects.refetch();
        setFailure(tr(LEVELS[level].changed));
        return;
      }
      tell("layout", 5);
      const { labels, done } = describe(graph);
      const picture = await draw(graph, labels, scope === "dream", controller.signal,
        (percent) => tell(percent >= 40 ? "writing" : "layout", percent));
      if (tab.closed) return;
      // The picture stays in memory, as long as the administration page is open.
      tab.location.replace(URL.createObjectURL(picture));
      shown = true;
      setOpened(done);
    } catch (error) {
      if (!controller.signal.aborted) setFailure(errorMessage(error, tr("interface.learning_graph_failed")));
    } finally {
      if (!shown) tab.close();
      window.clearTimeout(timer);
      running.current = null;
      setJob(null);
      setSlow(false);
    }
  };

  // While a graph is drawn, "Renunță" (and Escape) stops it and keeps the window.
  const leave = () => {
    if (running.current) running.current.abort();
    else onClose();
  };

  return (
    <dialog ref={ref} className="admin-dialog graph-export" aria-labelledby="graph-export-title"
      onCancel={(event) => { event.preventDefault(); leave(); }}>
      <h2 id="graph-export-title">{tr(LEVELS[level].title)}</h2>
      {data && <p className="graph-export-run">{runLine()}</p>}
      {subjects.isPending && <span className="loader" aria-hidden="true" />}
      {subjects.error && (
        <p className="learning-alert" role="alert">{errorMessage(subjects.error, tr("interface.learning_graph_failed"))}</p>
      )}
      {data && LEVELS[level].shows.length > 0 && (
        <fieldset className="graph-export-show" disabled={busy} aria-label={tr("interface.learning_graph_show")}>
          <span aria-hidden="true">{tr("interface.learning_graph_show")}</span>
          {LEVELS[level].shows.map((name: GraphShow) => (
            <label key={name}>
              <input type="radio" name="graph-show" checked={show === name} onChange={() => choose(() => setShow(name))} />
              {tr(SHOWS[name].label)}
            </label>
          ))}
        </fieldset>
      )}
      {data && (
        <fieldset disabled={busy}>
          <label>
            <input type="radio" name="graph-scope" checked={scope === "all"} onChange={() => choose(() => setScope("all"))} />
            {tr("interface.learning_graph_scope_all")}
          </label>
          <label>
            <input type="radio" name="graph-scope" checked={scope === "condition"}
              onChange={() => choose(() => setScope("condition"))} />
            {tr("interface.learning_graph_scope_condition")}
          </label>
          {scope === "condition" && (
            <SearchPicker key="condition" listId="graph-conditions" options={conditions} selected={conditionId}
              label={tr("interface.learning_graph_condition_label")} placeholder={tr("interface.learning_graph_condition_search")}
              none={tr("interface.learning_graph_none")} noMatch={tr("interface.learning_graph_no_match")}
              onPick={(id) => choose(() => setConditionId(id))} />
          )}
          <label>
            <input type="radio" name="graph-scope" checked={scope === "product"}
              onChange={() => choose(() => setScope("product"))} />
            {tr("interface.learning_graph_scope_product")}
          </label>
          {scope === "product" && (
            <SearchPicker key="product" listId="graph-products" options={products} selected={productId}
              label={tr("interface.learning_graph_product_label")} placeholder={tr("interface.learning_graph_product_search")}
              none={tr("interface.learning_graph_none")} noMatch={tr("interface.learning_graph_no_match")}
              onPick={(id) => choose(() => setProductId(id))} />
          )}
          {level === "dreams" && (
            <label>
              <input type="radio" name="graph-scope" checked={scope === "dream"}
                onChange={() => choose(() => setScope("dream"))} />
              {tr("interface.learning_graph_scope_dream")}
            </label>
          )}
          {scope === "dream" && (
            <SearchPicker key="dream" listId="graph-dreams" options={dreams} selected={dreamId} ordered
              label={tr("interface.learning_graph_dream_label")} placeholder={tr("interface.learning_graph_dream_search")}
              none={tr("interface.learning_graph_none")} noMatch={tr("interface.learning_graph_no_match")}
              onPick={(id) => choose(() => setDreamId(id))} />
          )}
        </fieldset>
      )}
      {job && slow && (
        <>
          <div className="graph-export-progress" role="progressbar" aria-label={tr(STAGES[job.stage])}
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={job.percent}>
            <span style={{ width: `${job.percent}%` }} />
          </div>
          <p className="graph-export-hint" role="status">{progressText(job.stage, job.percent)}</p>
        </>
      )}
      {opened && <p className="learning-info" role="status">{opened}</p>}
      {failure && <p className="learning-alert" role="alert">{failure}</p>}
      <div className="admin-actions">
        <button type="button" className="admin-button" onClick={leave}>
          {tr(opened && !busy ? "interface.learning_graph_close" : "interface.learning_graph_cancel")}
        </button>
        <button type="button" className="admin-button admin-button-solid"
          disabled={!data || !chosen || busy} onClick={() => void run()}>
          {tr("interface.learning_graph_confirm")}
        </button>
      </div>
    </dialog>
  );
}
