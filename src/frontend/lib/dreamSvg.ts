// The picture of one dream (plan 2026-12-22, vizualizare-graf-vise): its chain drawn with arrows, from
// the nodes that are only subjects to those that are only objects, and under it everything the dreams
// level knows about it, written out. A standalone SVG, as the graphs'. No DOM: it runs in the export's
// worker.

import {
  dreamCatalog, dreamFamily, dreamHead, dreamRecord, dreamSafety, dreamSeed, type DreamStep, dreamTarget,
  dreamTribunal, fill, refName, stepNote,
} from "./dreamWords";
import {
  BACKGROUND, escape, type ExportGraph, FONT, KIND_COLOURS, type Origin, OTHER_COLOUR, round, type SvgLabels,
  token, wrapLines,
} from "./graphSvg";

const WIDTH = 1200;
const MARGIN = 40;
const BOX = 170;
// The room between two columns, where the arrows and the relations' names are.
const GAP = 150;
const ROW = 24;
const LINE = 15;
// The characters of a name on one line of a box.
const NAME = 24;
// The arrows of the three origins.
const ARROWS = {
  fact: { colour: "#455a64", dash: "" },
  new: { colour: "#d500f9", dash: "9 5" },
  cited: { colour: "#9e9e9e", dash: "2 4" },
} as const;
type Drawn = keyof typeof ARROWS;

interface Link {
  source: number;
  target: number;
  step: DreamStep;
}

// The column of each node: the longest path that ends at it. A link that closes a cycle does not move
// the columns; it is drawn backwards.
function columns(nodes: number[], links: Link[]): Map<number, number> {
  const state = new Map<number, number>();
  const back = new Set<Link>();
  const visit = (node: number) => {
    state.set(node, 1);
    for (const link of links) {
      if (link.source !== node || link.target === node) continue;
      if (state.get(link.target) === 1) back.add(link);
      else if (!state.has(link.target)) visit(link.target);
    }
    state.set(node, 2);
  };
  // The nodes that no link reaches start first.
  const reached = new Set(links.map((link) => link.target));
  [...nodes].sort((a, b) => Number(reached.has(a)) - Number(reached.has(b)))
    .forEach((node) => { if (!state.has(node)) visit(node); });
  const column = new Map(nodes.map((node) => [node, 0]));
  for (let pass = 0; pass < nodes.length; pass += 1) {
    for (const link of links) {
      if (back.has(link) || link.source === link.target) continue;
      column.set(link.target, Math.max(column.get(link.target)!, column.get(link.source)! + 1));
    }
  }
  return column;
}

export function writeDreamSvg(graph: ExportGraph, labels: SvgLabels): string[] {
  const { nodes, relations, edges } = graph;
  const words = labels.dreams!;
  const dream = graph.dreams![0];
  const amount = (value: number) => value.toLocaleString(labels.locale);
  const sources = (support: number, against: number) =>
    labels.sources.replace("{support}", amount(support)).replace("{against}", amount(against));
  const relationName = (i: number) => labels.relations[relations[i]] ?? relations[i];

  // A link written twice is drawn once, as its strongest writing.
  const rank: Partial<Record<Origin, number>> = { fact: 0, cited: 1, new: 2 };
  const byEdge = new Map<number, DreamStep>();
  for (const step of dream.chain ?? []) {
    const held = byEdge.get(step.edge);
    if (!held || (rank[step.origin] ?? 3) < (rank[held.origin] ?? 3)) byEdge.set(step.edge, step);
  }
  const links: Link[] = [...byEdge].map(([edge, step]) => ({ source: edges[edge][0], target: edges[edge][1], step }));
  const chainNodes = [...new Set(links.flatMap((link) => [link.source, link.target]))];
  const column = columns(chainNodes, links);
  const last = Math.max(0, ...column.values());

  // In a column, by the height of what points at the node, so the arrows cross little.
  const stacks: number[][] = Array.from({ length: last + 1 }, () => []);
  chainNodes.forEach((node) => stacks[column.get(node)!].push(node));
  const order = new Map<number, number>();
  for (const stack of stacks) {
    const pull = (node: number) => {
      const from = links.filter((link) => link.target === node && order.has(link.source))
        .map((link) => order.get(link.source)!);
      return from.length ? from.reduce((sum, value) => sum + value, 0) / from.length : order.size;
    };
    stack.sort((a, b) => pull(a) - pull(b));
    stack.forEach((node, i) => order.set(node, i - (stack.length - 1) / 2));
  }

  const texts = chainNodes.map((node) => wrapLines(nodes[node][1], NAME));
  const textOf = new Map(chainNodes.map((node, i) => [node, texts[i]]));
  const tall = (node: number) => 16 + textOf.get(node)!.length * LINE;
  const stackHeight = (stack: number[]) => stack.reduce((sum, node) => sum + tall(node) + ROW, -ROW);
  const chainHeight = Math.max(0, ...stacks.map(stackHeight));
  const width = Math.max(WIDTH, 2 * MARGIN + (last + 1) * BOX + last * GAP);
  const gap = last === 0 ? 0 : (width - 2 * MARGIN - (last + 1) * BOX) / last;

  const out: string[] = [];
  let y = MARGIN;
  // A block of text under what is drawn already, broken to the picture's width.
  const write = (text: string, size = 13, style = "", indent = 0) => {
    const most = Math.floor((width - 2 * MARGIN - indent) / (size * 0.54));
    for (const paragraph of text.split(/\n+/).filter(Boolean)) {
      for (const line of wrapLines(paragraph, most)) {
        out.push(`<text x="${MARGIN + indent}" y="${round(y + size)}" style="font-size:${size}px;${style}">${escape(line)}</text>\n`);
        y += size * 1.45;
      }
    }
  };
  const heading = (text: string) => {
    y += 16;
    write(text, 15, "font-weight:600");
    y += 4;
  };

  write(`${dreamHead(dream, words, amount)} · ${dreamRecord(dream, words, amount)}`, 18, "font-weight:600");
  y += 6;
  write(dream.statement, 14);
  y += 4;
  write([dreamTribunal(dream, words), dreamSeed(dream, words)].filter(Boolean).join(" · "));
  write(dreamCatalog(dream, words));
  write(dreamTarget(dream, words));
  const outside = dream.about.filter((node) => !column.has(node)).map((node) => nodes[node][1]);
  if (outside.length) write(fill(words.outside, { names: outside.join(", ") }));
  y += 28;

  const places = new Map<number, { x: number; y: number; height: number }>();
  stacks.forEach((stack, i) => {
    let at = y + (chainHeight - stackHeight(stack)) / 2;
    for (const node of stack) {
      places.set(node, { x: MARGIN + i * (BOX + gap), y: at, height: tall(node) });
      at += tall(node) + ROW;
    }
  });

  // The arrows lie under the boxes, their names above everything of the chain.
  const names: string[] = [];
  const taken: { x: number; y: number }[] = [];
  const seenPairs = new Map<string, number>();
  let lowest = y + chainHeight;
  for (const { source, target, step } of links) {
    const from = places.get(source)!;
    const to = places.get(target)!;
    const origin: Drawn = step.origin in ARROWS ? (step.origin as Drawn) : "new";
    const pair = `${Math.min(source, target)}|${Math.max(source, target)}`;
    const beside = seenPairs.get(pair) ?? 0;
    seenPairs.set(pair, beside + 1);
    let path: string;
    let middle: { x: number; y: number };
    if (source === target) {
      // A loop over the box.
      const x = from.x + BOX / 2;
      path = `M${round(x - 30)} ${round(from.y)}C${round(x - 40)} ${round(from.y - 36)} ${round(x + 40)} ${round(from.y - 36)} ${round(x + 30)} ${round(from.y)}`;
      middle = { x, y: from.y - 30 };
    } else if (column.get(target)! > column.get(source)!) {
      const start = { x: from.x + BOX, y: from.y + from.height / 2 + beside * 14 };
      const end = { x: to.x, y: to.y + to.height / 2 + beside * 14 };
      const reach = (end.x - start.x) / 2;
      path = `M${round(start.x)} ${round(start.y)}C${round(start.x + reach)} ${round(start.y)} ${round(end.x - reach)} ${round(end.y)} ${round(end.x)} ${round(end.y)}`;
      // Near the target, where the arrows of one source have parted.
      middle = { x: start.x + (end.x - start.x) * 0.6, y: start.y + (end.y - start.y) * 0.65 };
    } else {
      // Backwards: under both boxes.
      const start = { x: from.x + BOX / 2, y: from.y + from.height };
      const end = { x: to.x + BOX / 2, y: to.y + to.height };
      const low = Math.max(start.y, end.y) + 46 + beside * 14;
      path = `M${round(start.x)} ${round(start.y)}C${round(start.x)} ${round(low)} ${round(end.x)} ${round(low)} ${round(end.x)} ${round(end.y)}`;
      middle = { x: (start.x + end.x) / 2, y: low - 14 };
      lowest = Math.max(lowest, low);
    }
    const name = relationName(edges[step.edge][2]);
    while (taken.some((other) => Math.abs(other.x - middle.x) < 90 && Math.abs(other.y - middle.y) < 14)) {
      middle = { x: middle.x, y: middle.y + 15 };
    }
    taken.push(middle);
    const tip = [
      `${nodes[source][1]} — ${name} → ${nodes[target][1]}`,
      ...wrapLines(stepNote(step, words, sources)),
      ...(step.books?.quote ? wrapLines(`«${step.books.quote}»`) : []),
    ].join("\n");
    const { colour, dash } = ARROWS[origin];
    out.push(`<g><path fill="none" stroke="${colour}" stroke-width="2"${dash ? ` stroke-dasharray="${dash}"` : ""} marker-end="url(#a-${origin})" d="${path}"/><title>${escape(tip)}</title></g>\n`);
    names.push(`<g><text class="r" text-anchor="middle" x="${round(middle.x)}" y="${round(middle.y + 4)}">${escape(name)}</text><title>${escape(tip)}</title></g>\n`);
  }
  for (const node of chainNodes) {
    const box = places.get(node)!;
    const kind = token(nodes[node][0]);
    const thick = dream.about.includes(node) ? 3.5 : 1.2;
    out.push(`<rect fill="#fff" x="${round(box.x)}" y="${round(box.y)}" width="${BOX}" height="${box.height}" rx="8"/>`
      + `<rect class="k-${kind}" stroke-width="${thick}" x="${round(box.x)}" y="${round(box.y)}" width="${BOX}" height="${box.height}" rx="8"/>\n`);
    textOf.get(node)!.forEach((line, i) => out.push(
      `<text class="n" text-anchor="middle" x="${round(box.x + BOX / 2)}" y="${round(box.y + 8 + (i + 1) * LINE - 3)}">${escape(line)}</text>\n`));
  }
  out.push(...names);
  y = lowest + 34;

  // What the three kinds of lines and the boxes' colours are.
  let x = MARGIN;
  for (const origin of ["fact", "new", "cited"] as Drawn[]) {
    const { colour, dash } = ARROWS[origin];
    const text = words.origins[origin] ?? origin;
    out.push(`<path stroke="${colour}" stroke-width="2"${dash ? ` stroke-dasharray="${dash}"` : ""} d="M${round(x)} ${round(y)}h36"/>`
      + `<text x="${round(x + 44)}" y="${round(y + 4)}">${escape(text)}</text>\n`);
    x += 80 + text.length * 7;
  }
  y += 26;
  x = MARGIN;
  for (const kind of [...new Set(chainNodes.map((node) => nodes[node][0]))]) {
    const text = labels.kinds[kind] ?? kind;
    if (x + 40 + text.length * 7 > width - MARGIN) {
      x = MARGIN;
      y += 22;
    }
    out.push(`<rect class="k-${token(kind)}" x="${round(x)}" y="${round(y - 10)}" width="18" height="13" rx="3"/>`
      + `<text x="${round(x + 24)}" y="${round(y + 1)}">${escape(text)}</text>\n`);
    x += 44 + text.length * 7;
  }
  y += 14;

  const questions = dream.questions ?? [];
  if (questions.length) {
    heading(words.questions);
    questions.forEach((question, i) => write(`${i + 1}. ${question}`));
  }
  const matches = dream.matches ?? [];
  if (matches.length) {
    heading(words.matches);
    for (const match of matches) {
      const result = match.score === 1 ? words.won : match.score === 0 ? words.lost : words.split;
      const opponent = refName(match.opponent, words, amount);
      write(fill(words.match, { result, opponent }) + (match.opponent ? `: «${match.opponent.statement}»` : ""));
      // The judge speaks of "A" and "B": which one is this dream, in each order.
      match.reasons.forEach((reason, i) => {
        if (reason) write(`${reason} ${(match.aFirst ? i === 0 : i === 1) ? words.asA : words.asB}`, 12, "fill:#5a675c", 18);
      });
      y += 4;
    }
  }
  const family = dreamFamily(dream, words, amount);
  if (family) {
    heading(words.family);
    write(family);
    for (const ref of [...(dream.parents ?? []), ...(dream.children ?? [])]) {
      write(`${refName(ref, words, amount)}: «${ref.statement}»`, 12, "fill:#5a675c", 18);
    }
  }
  const safety = dreamSafety(dream, words);
  if (safety.length) {
    y += 16;
    safety.forEach((line) => write(line));
  }
  if (dream.raw) {
    heading(words.raw);
    write(dream.raw);
  }

  const height = Math.ceil(y + MARGIN);
  const kinds = [...new Set(chainNodes.map((node) => nodes[node][0]))];
  return [
    '<?xml version="1.0" encoding="UTF-8"?>\n',
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">\n`,
    `<title>${escape(labels.title)}</title>\n<style>\n`,
    `text { font-family: ${FONT}; font-size: 12px; fill: #1f2a1f; }\n`,
    ".n { font-size: 12px; font-weight: 600; }\n",
    `.r { font-size: 11px; paint-order: stroke; stroke: ${BACKGROUND}; stroke-width: 4px; stroke-linejoin: round; }\n`,
    ...kinds.map((kind) => `.k-${token(kind)} { fill: ${KIND_COLOURS[kind] ?? OTHER_COLOUR}; fill-opacity: 0.18; stroke: ${KIND_COLOURS[kind] ?? OTHER_COLOUR}; }\n`),
    "</style>\n<defs>\n",
    ...Object.entries(ARROWS).map(([origin, { colour }]) =>
      `<marker id="a-${origin}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="${colour}"/></marker>\n`),
    "</defs>\n",
    `<rect width="${width}" height="${height}" fill="${BACKGROUND}"/>\n`,
    ...out,
    "</svg>\n",
  ];
}
