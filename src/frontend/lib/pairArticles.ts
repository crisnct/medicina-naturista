import { api, errorMessage } from "../api/client";
import type { PairArticles } from "../api/types";
import { getLanguage, tr } from "./texts";

// "Toate articolele" of a pair line (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): a new tab
// that lists every article PubMed, Europe PMC and ClinicalTrials.gov find for the pair, each with its
// title. The pair is asked live at the click and nothing is kept; the page is built with DOM calls,
// never from HTML text.

// "microorganism/<id>/<substance, percent-encoded>" or "condition/...", as the chat's link carries it.
export const PAIR_REF = /^(microorganism|condition)\/(\d{1,18})\/([A-Za-z0-9%._~-]{1,300})$/;

const STYLE = `
  body { margin: 32px auto; max-width: 56rem; padding: 0 16px; font: 16px/1.5 system-ui, sans-serif; color: #1c1c1c; }
  h1 { font-size: 1.4rem; margin: 0 0 8px; }
  h2 { font-size: 1.1rem; margin: 24px 0 6px; }
  p.note { color: #555; font-size: 0.9rem; margin: 0; }
  ul { margin: 0; padding-left: 1.4rem; }
  li { margin: 3px 0; }
  a { color: #0b57d0; }
  @media print { a { color: inherit; } }
`;

function element<K extends keyof HTMLElementTagNameMap>(
  doc: Document, tag: K, text?: string,
): HTMLElementTagNameMap[K] {
  const node = doc.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function startPage(doc: Document, title: string): void {
  doc.title = title;
  doc.head.replaceChildren(element(doc, "style", STYLE));
  doc.body.replaceChildren(element(doc, "p", tr("interface.pair_articles_loading")));
}

function writePage(doc: Document, found: PairArticles): void {
  doc.title = `${found.substance} - ${found.subject}`;
  const body: HTMLElement[] = [
    element(doc, "h1", `${found.substance} - ${found.subject}`),
    Object.assign(element(doc, "p", tr("interface.pair_articles_note", { subject: found.subject })), { className: "note" }),
  ];
  for (const source of found.sources) {
    const params = { label: source.label, total: source.total, listed: source.listed };
    if (source.status === "disabled") {
      body.push(element(doc, "h2", source.label), element(doc, "p", tr("interface.pair_articles_disabled", { label: source.label })));
      continue;
    }
    if (source.status === "unavailable") {
      body.push(element(doc, "h2", source.label), element(doc, "p", tr("interface.pair_articles_unavailable", { label: source.label })));
      continue;
    }
    body.push(element(doc, "h2", tr(source.listed < source.total ? "interface.pair_articles_partial" : "interface.pair_articles_count", params)));
    if (source.articles.length === 0) {
      body.push(element(doc, "p", tr("interface.pair_articles_none")));
      continue;
    }
    const list = element(doc, "ul");
    for (const article of source.articles) {
      const item = element(doc, "li");
      // The backend only builds addresses of the three sources' own pages.
      if (article.url.startsWith("https://")) {
        const link = element(doc, "a", article.title);
        link.href = article.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        item.append(link);
      } else {
        item.textContent = article.title;
      }
      list.append(item);
    }
    body.push(list);
  }
  doc.body.replaceChildren(...body);
}

// Opens the tab at the click itself (a browser refuses one asked for later), then fills it.
export async function openPairArticles(ref: string): Promise<void> {
  const match = PAIR_REF.exec(ref);
  if (!match) return;
  const tab = window.open("", "_blank");
  if (!tab) {
    window.alert(tr("interface.learning_graph_blocked"));
    return;
  }
  startPage(tab.document, tr("interface.pair_articles_loading"));
  try {
    const found = await api.getPairArticles(match[1], match[2], decodeURIComponent(match[3]), getLanguage(), new AbortController().signal);
    if (!tab.closed) writePage(tab.document, found);
  } catch (error) {
    if (!tab.closed) {
      tab.document.body.replaceChildren(element(tab.document, "p", errorMessage(error, tr("interface.pair_articles_failed"))));
    }
  }
}
