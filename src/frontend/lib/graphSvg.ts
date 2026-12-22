// The picture of the facts graph, of the links' graph and of the dreams' graph (plans 2026-12-22): a
// standalone SVG with its styles inside, a title, a legend, the matrices of the nodes and, between two
// matrices, one band as wide as the edges that join them are many. In the graph of one node a cell has
// the colour of its relation with that node. A tooltip on every cell lists its links; in the links'
// graph of one node, the other end of a pair shows the pair's statement and chains. In the dreams'
// graph a dream is a node of its own, coloured by the tribunal's verdict. No DOM: it runs in the
// export's worker.

import {
  dreamCatalog, type DreamLabels, dreamFamily, dreamHead, dreamRecord, dreamSafety, dreamSeed, dreamTarget,
  dreamTribunal, type ExportDream, fill, refName, stepNote,
} from "./dreamWords";
import type { Box, Layout } from "./graphLayout";

// Where a link of the links' and of the dreams' graphs comes from; the facts' edges have none.
export type Origin = "pair" | "fact" | "model" | "analog" | "rule" | "cited" | "new" | "about";

// What the links' graph of one node knows of a pair product -> condition.
export interface ExportPair {
  // The pair's place in `edges`, and its chains as places there too.
  edge: number;
  chains: number[][];
  status: string;
  // [the model's answers that agree, of how many]
  agreement: [number, number] | null;
  labels: string[];
  statement: string;
}

export interface ExportGraph {
  // [kind, name] of each node.
  nodes: [string, string][];
  relations: string[];
  // [source, target, relation, sources for, sources against, origin]
  edges: [number, number, number, number, number, Origin?][];
  centre: number | null;
  pairs?: ExportPair[];
  dreams?: ExportDream[];
}

// The words of the picture, in the interface language.
export interface SvgLabels {
  // For the numbers.
  locale: string;
  title: string;
  // The name of a matrix, by the kind of its nodes.
  kinds: Record<string, string>;
  relations: Record<string, string>;
  // The legend's word for the dashed cells.
  conflict: string;
  // An edge's sources, with "{support}" and "{against}" for the two counts.
  sources: string;
  // The end of a tooltip too long to show whole, with "{count}".
  more: string;
  // A band's tooltip, with "{first}", "{second}" and "{count}".
  band: string;
  // What the bands are, for the legend.
  bandsNote: string;
  // The words of the links' graph.
  links?: {
    // The note of a link that is no fact.
    origins: Partial<Record<Origin, string>>;
    // The verification states and the items' labels.
    statuses: Record<string, string>;
    itemLabels: Record<string, string>;
    // With "{agreeing}" and "{samples}"; `noAgreement` when fewer than two answers agree.
    agreement: string;
    noAgreement: string;
    chains: string;
  };
  // The words of the dreams' graph.
  dreams?: DreamLabels;
}

export const KIND_COLOURS: Record<string, string> = {
  dream: "#283593",
  idea: "#7cb342",
  herb: "#2e7d32",
  condition: "#c62828",
  constituent: "#6a1b9a",
  process: "#1565c0",
  symptom: "#ef6c00",
  drug: "#ad1457",
  organ: "#6d4c41",
  microbe: "#00838f",
  property: "#a66f00",
  term: "#616161",
};
const RELATION_COLOURS: Record<string, string> = {
  helps: "#43a047",
  prevents: "#00897b",
  treats: "#2e7d32",
  contains: "#8e24aa",
  property: "#f9a825",
  acts_on: "#1e88e5",
  stimulates: "#fb8c00",
  form_of: "#9e9e9e",
  acts_against: "#00acc1",
  symptom_of: "#ff7043",
  inhibits: "#5e35b1",
  affects: "#78909c",
  causes: "#e53935",
  lowers: "#3949ab",
  raises: "#d81b60",
  // The links' graph: the two kinds of pairs and the resemblance of two products.
  hypothesis: "#d500f9",
  connection: "#827717",
  analog: "#8d6e63",
};
// The pairs stand first in the legend and in a cell's links.
const PAIR_RELATIONS = ["hypothesis", "connection"];
// The tribunal's verdicts of the dreams' cells, in the legend's order.
const VERDICT_COLOURS: Record<string, string> = {
  plausible: "#00c853",
  weak: "#ffab00",
  rediscovered: "#2979ff",
  unanchored: "#9e9e9e",
  contradicted: "#d50000",
};
// Where a long line of a tooltip is broken.
const LINE = 110;
export const OTHER_COLOUR = "#90a4ae";
export const BACKGROUND = "#fbfaf5";
export const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif';
const MARGIN = 40;
// The most links a tooltip lists: in the graph of one node, and in the whole graph.
const LINES = { node: 30, whole: 8 };
// The longest name a cell shows; the tooltip has it whole.
const NAME = 30;

export const escape = (text: string) => text
  // Characters XML does not allow at all.
  .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, " ")
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
export const token = (name: string) => name.replace(/[^a-z_]/gi, "");
export const round = (value: number) => Math.round(value * 10) / 10;
const short = (name: string) => (name.length > NAME ? `${name.slice(0, NAME - 1)}…` : name);
// Broken at spaces: not every browser wraps a long line of a tooltip.
export const wrapLines = (text: string, most: number = LINE) => {
  const lines: string[] = [];
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const last = lines.length - 1;
    if (last >= 0 && lines[last].length + word.length < most) lines[last] += ` ${word}`;
    else lines.push(word);
  }
  return lines;
};
const wrap = (text: string) => wrapLines(text).join("\n");
const pairRank = (name: string) => {
  const rank = PAIR_RELATIONS.indexOf(name);
  return rank < 0 ? PAIR_RELATIONS.length : rank;
};
// The classes of a cell or a legend entry of a relation; a pair's is filled more strongly.
const colourOf = (name: string) => `n-${token(name)}${PAIR_RELATIONS.includes(name) ? " p" : ""}`;
const overlaps = (a: Box, b: Box) =>
  a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

interface Point { x: number; y: number }
interface Band {
  // Matrices by index; -1 is the centre.
  from: number;
  to: number;
  count: number;
  relations: Map<number, number>;
  // In the dreams' graph, by where the links come from.
  origins: Map<Origin, number>;
}

// The picture in pieces (a Blob joins them); `onProgress` goes from 0 to 1.
export function writeSvg(
  graph: ExportGraph, layout: Layout, labels: SvgLabels, onProgress?: (done: number) => void,
): string[] {
  const { nodes, relations, edges, centre } = graph;
  const { matrices, middle } = layout;
  // Everything but the cells grows with the strip of the matrices' names.
  const scale = layout.header / 28;
  const margin = MARGIN * scale;
  const amount = (value: number) => value.toLocaleString(labels.locale);
  const relationName = (i: number) => labels.relations[relations[i]] ?? relations[i];
  const words = graph.dreams ? labels.dreams : undefined;
  const dreams = graph.dreams ?? [];
  const dreamOf = new Map(dreams.map((dream) => [dream.node, dream] as const));
  const sourcesText = (support: number, against: number) =>
    labels.sources.replace("{support}", amount(support)).replace("{against}", amount(against));

  const used = [...new Set(matrices.flatMap((matrix) => matrix.cells.map((cell) => cell.relation))
    .filter((relation): relation is number => relation !== null))]
    .sort((a, b) => pairRank(relations[a]) - pairRank(relations[b]) || a - b);
  const swatches: { text: string; style: string | null }[] =
    used.map((i) => ({ text: relationName(i), style: `class="c ${colourOf(relations[i])}"` }));
  const DASHED = 'class="d" fill="none" stroke="#555"';
  const conflicting = matrices.some((matrix) => matrix.cells.some((cell) => cell.conflict));
  let legend = [...swatches, ...(conflicting ? [{ text: labels.conflict, style: DASHED }] : [])];
  if (words) {
    // Two groups under their names: a dream's colour is its verdict, another cell's its relation.
    const cells = matrices.flatMap((matrix) => matrix.cells);
    const verdicts = Object.keys(VERDICT_COLOURS)
      .filter((verdict) => cells.some((cell) => dreamOf.get(cell.node)?.verdict === verdict));
    legend = [
      { text: words.legendVerdicts, style: null },
      ...verdicts.map((verdict) => ({ text: words.verdicts[verdict] ?? verdict, style: `class="c s-${verdict} p"` })),
      ...(dreams.some((dream) => dream.contradicted) ? [{ text: words.contradicted, style: DASHED }] : []),
      ...(swatches.length ? [{ text: words.legendRelations, style: null }, ...swatches] : []),
      ...(cells.some((cell) => cell.jump)
        ? [{ text: words.jump, style: 'class="c v" fill="#777" stroke="#555"' }] : []),
    ];
  }
  const width = Math.ceil(Math.max(900, layout.width + 2 * margin, labels.title.length * 12 * scale + 2 * margin));
  let x = margin;
  let row = 0;
  const places = legend.map((item) => {
    const wide = (40 + item.text.length * 7.5) * scale;
    if (x + wide > width - margin && x > margin) {
      x = margin;
      row += 1;
    }
    const placed = { ...item, x, row };
    x += wide;
    return placed;
  });
  const legendTop = margin + 40 * scale;
  const noteTop = legendTop + (places.length ? (row + 1) * 24 * scale : 0);
  const top = noteTop + margin;
  const left = (width - layout.width) / 2;
  const height = Math.ceil(top + layout.height + margin);
  const at = (box: Box): Box => ({ ...box, x: box.x + left, y: box.y + top });
  const hub = { x: middle.x + left, y: middle.y + top };

  const kinds = [...new Set([...matrices.map((matrix) => matrix.kind), ...(centre === null ? [] : [nodes[centre][0]])])];
  const out: string[] = [
    '<?xml version="1.0" encoding="UTF-8"?>\n',
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">\n`,
    `<title>${escape(labels.title)}</title>\n<style>\n`,
    `text { font-family: ${FONT}; font-size: 11px; fill: #1f2a1f; }\n`,
    `.g { font-size: ${13 * scale}px; }\n`,
    `.h { fill: #fff; font-size: ${13 * scale}px; font-weight: 600; }\n`,
    `.l { font-size: ${12 * scale}px; font-weight: 600; fill: #37453a; paint-order: stroke; stroke: ${BACKGROUND}; stroke-width: ${4 * scale}px; stroke-linejoin: round; }\n`,
    ".c { fill-opacity: 0.18; stroke-width: 1px; }\n.p { fill-opacity: 0.4; }\n.d { stroke-dasharray: 4 3; stroke-width: 1.5px; }\n",
    ...(words ? [
      // A step the dream added is filled more strongly than a fact's.
      ".v { fill-opacity: 0.65; }\n",
      ...Object.entries(VERDICT_COLOURS).map(([verdict, colour]) => `.s-${verdict} { fill: ${colour}; stroke: ${colour}; }\n`),
    ] : []),
    // The bands of the centre stand out; the ones between matrices stay behind.
    ".b { fill: none; stroke: #8da08f; stroke-opacity: 0.3; stroke-linecap: round; }\n",
    ".o { stroke: #5f7a63; stroke-opacity: 0.6; }\n.b:hover { stroke-opacity: 0.85; }\n",
    ...kinds.map((kind) => `.k-${token(kind)} { fill: ${KIND_COLOURS[kind] ?? OTHER_COLOUR}; stroke: ${KIND_COLOURS[kind] ?? OTHER_COLOUR}; }\n`),
    ...relations.map((name) => `.n-${token(name)} { fill: ${RELATION_COLOURS[name] ?? OTHER_COLOUR}; stroke: ${RELATION_COLOURS[name] ?? OTHER_COLOUR}; }\n`),
    "</style>\n",
    `<rect width="${width}" height="${height}" fill="${BACKGROUND}"/>\n`,
    `<text x="${margin}" y="${margin + 8 * scale}" style="font-size:${22 * scale}px;font-weight:600">${escape(labels.title)}</text>\n`,
  ];
  for (const { text, style, x: placeX, row: placeRow } of places) {
    const line = legendTop + placeRow * 24 * scale;
    out.push(style === null
      // The name of a group of the legend.
      ? `<text class="g" style="font-weight:600" x="${round(placeX)}" y="${round(line)}">${escape(text)}:</text>\n`
      : `<rect ${style} x="${round(placeX)}" y="${round(line - 11 * scale)}" width="${round(18 * scale)}" height="${round(13 * scale)}" rx="3"/>`
        + `<text class="g" x="${round(placeX + 24 * scale)}" y="${round(line)}">${escape(text)}</text>\n`);
  }
  out.push(`<path class="b o" stroke-width="${round(8 * scale)}" d="M${round(margin + 4 * scale)} ${round(noteTop - 4 * scale)}h${round(14 * scale)}"/>`
    + `<text class="g" x="${round(margin + 30 * scale)}" y="${round(noteTop)}">${escape(labels.bandsNote)}</text>\n`);

  // Each node's matrix, and its edges for the tooltip, the ones with the centre first.
  const matrixOf = new Int32Array(nodes.length).fill(-1);
  matrices.forEach((matrix, i) => matrix.cells.forEach((cell) => { matrixOf[cell.node] = i; }));
  const links: number[][] = nodes.map(() => []);
  // The dreams that touch each node.
  const dreamsOf: number[][] = words ? nodes.map(() => []) : [];
  const bands = new Map<string, Band>();
  for (let i = 0; i < edges.length; i += 1) {
    const [source, target, relation, , , origin] = edges[i];
    if (origin === "about") dreamsOf[target].push(source);
    else {
      links[source].push(i);
      if (target !== source) links[target].push(i);
    }
    const from = Math.min(matrixOf[source], matrixOf[target]);
    const to = Math.max(matrixOf[source], matrixOf[target]);
    // Edges inside one matrix are in the tooltips only.
    if (from === to) continue;
    let band = bands.get(`${from}|${to}`);
    if (!band) bands.set(`${from}|${to}`, band = { from, to, count: 0, relations: new Map(), origins: new Map() });
    band.count += 1;
    band.relations.set(relation, (band.relations.get(relation) ?? 0) + 1);
    if (words && origin) band.origins.set(origin, (band.origins.get(origin) ?? 0) + 1);
  }
  const linkText = (i: number) => {
    const [source, target, relation] = edges[i];
    return `${nodes[source][1]} — ${relationName(relation)} → ${nodes[target][1]}`;
  };
  // In the graph of one node, the pair of each node that is its other end.
  const pairOf = new Map((graph.pairs ?? []).map((pair) => {
    const [source, target] = edges[pair.edge];
    return [source === centre ? target : source, pair] as const;
  }));
  const pairLines = (pair: ExportPair): string[] => {
    const words = labels.links!;
    const [agreeing, samples] = pair.agreement ?? [0, 0];
    const head = [relationName(edges[pair.edge][2]), words.statuses[pair.status] ?? pair.status];
    if (pair.agreement) {
      head.push(agreeing < 2 ? words.noAgreement
        : words.agreement.replace("{agreeing}", amount(agreeing)).replace("{samples}", amount(samples)));
    }
    // A step of a chain that is no fact says so where it stands.
    const step = (i: number) => {
      const note = words.origins[edges[i][5] ?? "fact"];
      return note ? `${linkText(i)} (${note})` : linkText(i);
    };
    return [
      head.join(" · "),
      wrap(pair.statement),
      words.chains,
      ...pair.chains.map((chain, at) => wrap(`${at + 1}. ${chain.map(step).join(" · ")}`)),
      ...pair.labels.flatMap((name) => words.itemLabels[name] ?? []),
    ];
  };
  // The graph of one node knows the whole of a dream; the whole graph only what it is about.
  const dreamLines = (dream: ExportDream, say: DreamLabels): string[] => [
    dreamHead(dream, say, amount),
    wrap(dream.statement),
    wrap(dreamCatalog(dream, say)),
    dreamTarget(dream, say),
    ...(dream.chain ? [
      wrap(dreamTribunal(dream, say)),
      [dreamRecord(dream, say, amount), dreamSeed(dream, say)].filter(Boolean).join(" · "),
      dreamFamily(dream, say, amount),
      say.chain,
      ...dream.chain.map((step, at) => wrap(`${at + 1}. ${linkText(step.edge)} (${stepNote(step, say, sourcesText)})`)),
      fill(say.questionCount, { count: amount(dream.questions?.length ?? 0) }),
      ...dreamSafety(dream, say).map(wrap),
    ] : []),
  ].filter(Boolean);
  const tooltip = (node: number): string => {
    const dream = dreamOf.get(node);
    if (dream && words) return escape(dreamLines(dream, words).join("\n"));
    const pair = pairOf.get(node);
    if (pair && node !== centre) return escape([nodes[node][1], ...pairLines(pair)].join("\n"));
    const own = links[node];
    // The hypotheses first, then the connections, then the other links with the centre.
    const first = (i: number) => (edges[i][5] === "pair" ? 3 - pairRank(relations[edges[i][2]])
      : Number(centre !== null && node !== centre && (edges[i][0] === centre || edges[i][1] === centre)));
    if (centre !== null || graph.pairs) own.sort((a, b) => first(b) - first(a));
    const limit = centre === null ? LINES.whole : LINES.node;
    const touching = words ? dreamsOf[node].map((i) => {
      const about = dreamOf.get(i)!;
      return `${refName(about, words, amount)} · ${words.verdicts[about.verdict] ?? about.verdict}`;
    }) : [];
    const listed = own.slice(0, Math.max(0, limit - touching.length)).map((i) => {
      const [, , , support, against, origin] = edges[i];
      // A fact without a number is one whose facts run is gone.
      const note = origin === undefined || (origin === "fact" && support + against > 0)
        ? sourcesText(support, against)
        : (words?.origins ?? labels.links?.origins)?.[origin];
      return note ? `${linkText(i)} · ${note}` : linkText(i);
    });
    const lines = [...touching.slice(0, limit), ...listed];
    const hidden = touching.length + own.length - lines.length;
    if (hidden > 0) lines.push(labels.more.replace("{count}", amount(hidden)));
    return escape([nodes[node][1], ...lines].join("\n"));
  };

  // The bands lie under the matrices; their counts are written last, where nothing covers them.
  const centreOf = (i: number): Point => (i < 0 ? hub
    : { x: matrices[i].x + left + matrices[i].width / 2, y: matrices[i].y + top + matrices[i].height / 2 });
  const nameOf = (i: number) => (i < 0 ? nodes[centre!][1] : labels.kinds[matrices[i].kind] ?? matrices[i].kind);
  const kindOf = (i: number) => (i < 0 ? nodes[centre!][0] : matrices[i].kind);
  const taken: Box[] = [...matrices.map(at), ...(layout.centre ? [at(layout.centre)] : [])];
  const counts: string[] = [];
  const largest = Math.max(1, ...[...bands.values()].map((band) => band.count));
  for (const band of [...bands.values()].sort((a, b) => b.count - a.count)) {
    const start = centreOf(band.from);
    const end = centreOf(band.to);
    const half = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2 };
    let control = half;
    // A band of the centre, or of the matrix that stands in the middle, goes straight and stands out.
    const inner = band.from < 0 || band.from === layout.core || band.to === layout.core;
    if (!inner) {
      // Curved on its own side of the middle, so it does not run through the centre.
      let away = { x: half.x - hub.x, y: half.y - hub.y };
      let length = Math.hypot(away.x, away.y);
      if (length < 1) away = { x: start.y - end.y, y: end.x - start.x };
      const unit = Math.hypot(away.x, away.y) || 1;
      if (length < 1) length = 0;
      const reach = 0.7 * length + 0.2 * Math.hypot(start.x - hub.x, start.y - hub.y);
      control = {
        x: 2 * (hub.x + (away.x / unit) * reach) - half.x,
        y: 2 * (hub.y + (away.y / unit) * reach) - half.y,
      };
    }
    const places = { first: nameOf(band.from), second: nameOf(band.to), count: amount(band.count) };
    // A dream's band counts what it touches; another one of the dreams' graph, its steps by origin.
    const touches = words && (kindOf(band.from) === "dream" || kindOf(band.to) === "dream");
    const title = !words ? fill(labels.band, places) : touches ? fill(words.bandLinks, places)
      : fill(words.bandSteps, {
        ...places,
        origins: (["fact", "cited", "new"] as Origin[]).filter((origin) => band.origins.has(origin))
          .map((origin) => fill(words.counts[origin] ?? "{count}", { count: amount(band.origins.get(origin)!) }))
          .join(", "),
      });
    const byRelation = touches ? [] : [...band.relations]
      .sort((a, b) => pairRank(relations[a[0]]) - pairRank(relations[b[0]]) || b[1] - a[1])
      .map(([i, many]) => `${relationName(i)}: ${amount(many)}`);
    out.push(`<path class="${inner ? "b o" : "b"}" stroke-width="${round((2 + 16 * Math.sqrt(band.count / largest)) * scale)}" `
      + `d="M${round(start.x)} ${round(start.y)}Q${round(control.x)} ${round(control.y)} ${round(end.x)} ${round(end.y)}">`
      + `<title>${escape([title, ...byRelation].join("\n"))}</title></path>\n`);

    const text = amount(band.count);
    for (const t of [0.5, 0.4, 0.6, 0.3, 0.7, 0.35, 0.65, 0.25, 0.75]) {
      const u = 1 - t;
      const point = {
        x: u * u * start.x + 2 * u * t * control.x + t * t * end.x,
        y: u * u * start.y + 2 * u * t * control.y + t * t * end.y,
      };
      const wide = (text.length * 8 + 8) * scale;
      const box = { x: point.x - wide / 2, y: point.y - 8 * scale, width: wide, height: 16 * scale };
      if (taken.some((other) => overlaps(box, other))) continue;
      taken.push(box);
      counts.push(`<text class="l" text-anchor="middle" x="${round(point.x)}" y="${round(point.y + 4 * scale)}">${text}</text>\n`);
      break;
    }
  }

  if (centre !== null && layout.centre) {
    const box = at(layout.centre);
    out.push(`<g><rect class="k-${token(nodes[centre][0])}" x="${round(box.x)}" y="${round(box.y)}" width="${box.width}" height="${box.height}" rx="10"/>`
      + `<text class="h" text-anchor="middle" style="font-size:17px" x="${round(hub.x)}" y="${round(hub.y + 6)}">${escape(nodes[centre][1])}</text>`
      + `<title>${tooltip(centre)}</title></g>\n`);
  }

  // A matrix's name is drawn narrower when the matrix is too small to hold it.
  const named = (matrix: Layout["matrices"][number]) =>
    `${labels.kinds[matrix.kind] ?? matrix.kind} (${amount(matrix.cells.length)})`;
  const fitted = (matrix: Layout["matrices"][number], wide: number) => {
    const room = wide - 20 * scale;
    return named(matrix).length * 7.6 * scale > room ? ` textLength="${round(room)}" lengthAdjust="spacingAndGlyphs"` : "";
  };

  let written = 0;
  for (const matrix of matrices) {
    const box = at(matrix);
    const kind = token(matrix.kind);
    out.push(`<rect x="${round(box.x)}" y="${round(box.y)}" width="${box.width}" height="${box.height}" rx="10" fill="#fff" `
      + `stroke="${KIND_COLOURS[matrix.kind] ?? OTHER_COLOUR}" stroke-width="1.5"/>\n`,
    `<rect class="k-${kind}" x="${round(box.x)}" y="${round(box.y)}" width="${box.width}" height="${layout.header}" rx="10"/>\n`,
    `<text class="h" x="${round(box.x + 10 * scale)}" y="${round(box.y + 19 * scale)}"${fitted(matrix, box.width)}>${escape(named(matrix))}</text>\n`);
    for (const cell of matrix.cells) {
      const cellX = round(cell.x + left);
      const cellY = round(cell.y + top);
      const dream = dreamOf.get(cell.node);
      const colour = dream ? `s-${token(dream.verdict)} p`
        : cell.relation === null ? `k-${kind}` : `${colourOf(relations[cell.relation])}${cell.jump ? " v" : ""}`;
      const dashed = dream ? dream.contradicted : cell.conflict;
      out.push(`<g><rect class="c ${colour}${dashed ? " d" : ""}" x="${cellX}" y="${cellY}" width="${layout.cell.width}" height="${layout.cell.height}" rx="3"/>`
        + `<text x="${round(cellX + 6)}" y="${round(cellY + 14)}">${escape(short(nodes[cell.node][1]))}</text>`
        + `<title>${tooltip(cell.node)}</title></g>\n`);
      written += 1;
      if (written % 1000 === 0) onProgress?.(written / nodes.length);
    }
  }
  out.push(...counts, "</svg>\n");
  onProgress?.(1);
  return out;
}
