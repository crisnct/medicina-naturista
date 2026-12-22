// What the dreams' graph knows of a dream and how its pictures say it (plan 2026-12-22,
// vizualizare-graf-vise): shared by the matrices (graphSvg) and by the picture of one dream
// (dreamSvg). No DOM: it runs in the export's worker.

import type { Origin } from "./graphSvg";

export interface DreamRef {
  rank: number | null;
  statement: string;
}

export interface DreamStep {
  // The link's place in the graph's edges; the dream's own origin and sources are here.
  edge: number;
  origin: Origin;
  support: number;
  against: number;
  books: { verdict: string; quote: string } | null;
}

export interface DreamMatch {
  opponent: DreamRef | null;
  score: number;
  aFirst: boolean;
  reasons: string[];
}

export interface ExportDream {
  // The dream's node; -1 in the picture of one dream.
  node: number;
  verdict: string;
  contradicted: boolean;
  kind: string;
  rank: number | null;
  ranked: number;
  elo: number | null;
  statement: string;
  products: string[];
  conditions: string[];
  population: string;
  form: string;
  // The nodes of its catalog products and conditions.
  about: number[];
  // In the graph of one product or condition and in the picture of one dream only.
  strategy?: string;
  votes?: Record<string, boolean>;
  signals?: string[];
  record?: [number, number, number];
  parents?: DreamRef[];
  children?: DreamRef[];
  chain?: DreamStep[];
  questions?: string[];
  safety?: [string, string][];
  // In the picture of one dream only.
  matches?: DreamMatch[];
  raw?: string;
}

// The words of the dreams' pictures; the "{...}" places are filled here.
export interface DreamLabels {
  verdicts: Record<string, string>;
  kinds: Record<string, string>;
  strategies: Record<string, string>;
  signals: Record<string, string>;
  // Keys: fact, cited, new.
  origins: Partial<Record<Origin, string>>;
  // Keys: supports, contradicts, silent, unasked.
  books: Record<string, string>;
  // "{rank}" and "{ranked}".
  head: string;
  unranked: string;
  elo: string;
  products: string;
  conditions: string;
  population: string;
  form: string;
  // "{dossier}", "{rule}", "{links}".
  tribunal: string;
  yes: string;
  no: string;
  // "{won}", "{lost}", "{split}".
  record: string;
  seed: string;
  parents: string;
  children: string;
  // "{rank}".
  ref: string;
  unrankedRef: string;
  chain: string;
  // "{count}".
  questionCount: string;
  questions: string;
  matches: string;
  family: string;
  raw: string;
  // "{product}" and "{text}".
  safety: string;
  // "{result}" and "{opponent}".
  match: string;
  won: string;
  lost: string;
  split: string;
  asA: string;
  asB: string;
  // "{names}".
  outside: string;
  // The legend of the matrices and the tooltips of their bands.
  legendVerdicts: string;
  legendRelations: string;
  jump: string;
  contradicted: string;
  // "{first}", "{second}", "{count}".
  bandLinks: string;
  // ... and "{origins}".
  bandSteps: string;
  // "{count}", by origin: fact, cited, new.
  counts: Partial<Record<Origin, string>>;
}

export type Amount = (value: number) => string;

const fill = (text: string, values: Record<string, string>) =>
  text.replace(/\{(\w+)\}/g, (place, name: string) => values[name] ?? place);

export const refName = (ref: DreamRef | null, words: DreamLabels, amount: Amount) =>
  ref === null || ref.rank === null ? words.unrankedRef : fill(words.ref, { rank: amount(ref.rank) });

export function dreamHead(dream: ExportDream, words: DreamLabels, amount: Amount): string {
  const place = dream.rank === null ? words.unranked
    : fill(words.head, { rank: amount(dream.rank), ranked: amount(dream.ranked) });
  return [
    place, words.kinds[dream.kind] ?? dream.kind, words.verdicts[dream.verdict] ?? dream.verdict,
    dream.elo === null ? "" : fill(words.elo, { elo: amount(dream.elo) }),
  ].filter(Boolean).join(" · ");
}

export const dreamCatalog = (dream: ExportDream, words: DreamLabels): string => [
  dream.products.length ? fill(words.products, { names: dream.products.join(", ") }) : "",
  dream.conditions.length ? fill(words.conditions, { names: dream.conditions.join(", ") }) : "",
].filter(Boolean).join(" · ");

export const dreamTarget = (dream: ExportDream, words: DreamLabels): string => [
  dream.population ? fill(words.population, { text: dream.population }) : "",
  dream.form ? fill(words.form, { text: dream.form }) : "",
].filter(Boolean).join(" · ");

export function dreamTribunal(dream: ExportDream, words: DreamLabels): string {
  const votes = dream.votes ?? {};
  const said = (name: string) => (votes[name] ? words.yes : words.no);
  const line = fill(words.tribunal, { dossier: said("dossier"), rule: said("rule"), links: said("links") });
  const signals = (dream.signals ?? []).map((name) => words.signals[name] ?? name);
  return signals.length ? `${line} (${signals.join(", ")})` : line;
}

export function dreamRecord(dream: ExportDream, words: DreamLabels, amount: Amount): string {
  const [won, lost, split] = dream.record ?? [0, 0, 0];
  return fill(words.record, { won: amount(won), lost: amount(lost), split: amount(split) });
}

export const dreamSeed = (dream: ExportDream, words: DreamLabels) => (dream.strategy
  ? fill(words.seed, { strategy: words.strategies[dream.strategy] ?? dream.strategy }) : "");

export function dreamFamily(dream: ExportDream, words: DreamLabels, amount: Amount): string {
  const names = (refs: DreamRef[] = []) => refs.map((ref) => refName(ref, words, amount)).join(", ");
  return [
    dream.parents?.length ? fill(words.parents, { names: names(dream.parents) }) : "",
    dream.children?.length ? fill(words.children, { names: names(dream.children) }) : "",
  ].filter(Boolean).join(" · ");
}

export const dreamSafety = (dream: ExportDream, words: DreamLabels): string[] =>
  (dream.safety ?? []).map(([product, text]) => fill(words.safety, { product, text }));

// Where a step comes from; a fact's sources in the words of the facts' graph, and what the books
// say of a new step.
export function stepNote(
  step: DreamStep, words: DreamLabels, sources: (support: number, against: number) => string,
): string {
  const origin = words.origins[step.origin] ?? step.origin;
  if (step.origin === "fact") {
    return step.support + step.against > 0 ? `${origin}, ${sources(step.support, step.against)}` : origin;
  }
  if (step.origin !== "new") return origin;
  const verdict = step.books?.verdict ?? "unasked";
  return `${origin} · ${words.books[verdict] ?? verdict}`;
}

export { fill };
