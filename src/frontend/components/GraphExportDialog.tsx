import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import type { FactsGraph } from "../api/types";
import type { ExportReply, ExportRequest } from "../lib/graphExport.worker";
import type { SvgLabels } from "../lib/graphSvg";
import { locale, tr, useLanguage } from "../lib/texts";
import { number } from "./LearningControl";
import { type PickerOption, SearchPicker } from "./SearchPicker";

// "Vizualizare graf" of the facts' row (plan 2026-12-22): the published facts graph, whole or around
// one condition or product, drawn as an SVG kept in memory and shown in a new tab of the browser.

type Scope = "all" | "condition" | "product";
type Stage = "reading" | "layout" | "writing";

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
} as const;

type Word = (typeof KINDS)[keyof typeof KINDS] | (typeof RELATIONS)[keyof typeof RELATIONS];
const words = (keys: Record<string, Word>) =>
  Object.fromEntries(Object.entries(keys).map(([name, key]) => [name, tr(key)]));

const day = (iso: string | null) => (iso === null ? "—" : new Date(iso).toLocaleDateString(locale()));

const progressText = (stage: Stage, percent: number) =>
  tr("interface.learning_graph_progress", { stage: tr(STAGES[stage]), percent });

// What the new tab says until the picture is ready; returns how to tell it how far the drawing is.
function waitingPage(tab: Window): (stage: Stage, percent: number) => void {
  const page = tab.document;
  page.title = tr("interface.learning_graph_title");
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

// The worker's picture; stopping the signal ends it.
function draw(graph: FactsGraph, labels: SvgLabels, signal: AbortSignal, onPercent: (percent: number) => void): Promise<Blob> {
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
    worker.postMessage({ graph, labels } satisfies ExportRequest);
  });
}

export function GraphExportDialog({ onClose }: { onClose: () => void }) {
  const language = useLanguage();
  const ref = useRef<HTMLDialogElement>(null);
  const subjects = useQuery({
    queryKey: ["graph-subjects", language],
    queryFn: ({ signal }) => api.getGraphSubjects(language, signal),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  });
  const [scope, setScope] = useState<Scope>("all");
  const [conditionId, setConditionId] = useState<number | null>(null);
  const [productId, setProductId] = useState<number | null>(null);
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
  const conditions = useMemo<PickerOption[]>(() => (data?.conditions ?? []).map((item) => ({
    id: item.id, name: item.name, disabled: item.edges === 0,
    text: item.edges === 0 ? tr("interface.learning_graph_no_edges", { option: item.name }) : item.name,
  })), [data]);
  const products = useMemo<PickerOption[]>(() => (data?.products ?? []).map((item) => {
    const shown = tr("interface.learning_graph_product_option", { name: item.name, category: item.category });
    return {
      id: item.id, name: item.name, disabled: item.edges === 0,
      text: item.edges === 0 ? tr("interface.learning_graph_no_edges", { option: shown }) : shown,
    };
  }), [data]);

  const pickedId = scope === "condition" ? conditionId : productId;
  const picked = scope === "all" ? null
    : (scope === "condition" ? conditions : products).find((option) => option.id === pickedId && !option.disabled);
  const chosen = scope === "all" || picked !== undefined;
  const subject = scope === "all" || !picked ? null : `${scope === "condition" ? "condition" : "herb"}:${picked.id}`;
  const busy = job !== null;
  // A new choice: the earlier result no longer applies.
  const choose = (next: () => void) => {
    next();
    setOpened(null);
    setFailure(null);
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
    const tellTab = waitingPage(tab);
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
      const graph = await api.getGraph(subject, controller.signal);
      if (graph.runId !== data.run.id) {
        await subjects.refetch();
        setFailure(tr("interface.learning_graph_run_changed"));
        return;
      }
      tell("layout", 5);
      const counts = { date: day(graph.publishedUtc), nodes: number(graph.nodes.length), edges: number(graph.edges.length) };
      const labels: SvgLabels = {
        locale: locale(),
        title: picked ? tr("interface.learning_graph_svg_title_of", { name: picked.name, ...counts })
          : tr("interface.learning_graph_svg_title_all", counts),
        kinds: words(KINDS),
        relations: words(RELATIONS),
        conflict: tr("interface.learning_graph_svg_conflict"),
        // The worker puts the counts and the names in the places.
        sources: tr("interface.learning_graph_svg_sources", { support: "{support}", against: "{against}" }),
        more: tr("interface.learning_graph_svg_more", { count: "{count}" }),
        band: tr("interface.learning_graph_svg_band", { first: "{first}", second: "{second}", count: "{count}" }),
        bandsNote: tr("interface.learning_graph_svg_bands"),
      };
      const picture = await draw(graph, labels, controller.signal,
        (percent) => tell(percent >= 40 ? "writing" : "layout", percent));
      if (tab.closed) return;
      // The picture stays in memory, as long as the administration page is open.
      tab.location.replace(URL.createObjectURL(picture));
      shown = true;
      setOpened(tr("interface.learning_graph_opened", { nodes: counts.nodes, edges: counts.edges }));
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
      <h2 id="graph-export-title">{tr("interface.learning_graph_title")}</h2>
      {data && (
        <p className="graph-export-run">
          {tr("interface.learning_graph_run", { date: day(data.run.publishedUtc), nodes: number(data.run.nodes), edges: number(data.run.edges) })}
        </p>
      )}
      {subjects.isPending && <span className="loader" aria-hidden="true" />}
      {subjects.error && (
        <p className="learning-alert" role="alert">{errorMessage(subjects.error, tr("interface.learning_graph_failed"))}</p>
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
