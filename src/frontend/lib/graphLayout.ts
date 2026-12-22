// Where everything goes in the picture of the facts graph or of the links' (plans 2026-12-22): the nodes of one kind
// form a matrix, and the matrices stand at equal angles on a circle around the node the graph is of
// (around an empty middle for the whole graph). The same graph gives the same picture. No DOM: it
// runs in the export's worker.

import type { ExportGraph } from "./graphSvg";

const CELL_WIDTH = 180;
const CELL_HEIGHT = 20;
const CELL_GAP = 4;
// The strip with the matrix's name, and the room around its cells. The whole graph is seen from far,
// so its names and bands are larger.
const HEADER = 28;
const HEADER_WHOLE = 96;
const PAD = 10;
// Room between two matrices, where the bands are seen.
const BETWEEN = 90;
const LEAST_RADIUS = 260;

export interface Cell {
  node: number;
  x: number;
  y: number;
  // The relation it has with the centre (the one with most sources); null without a centre.
  relation: number | null;
  // Sources disagree on a link with the centre.
  conflict: boolean;
}
export interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}
export interface Matrix extends Box {
  kind: string;
  cells: Cell[];
}
export interface Layout {
  matrices: Matrix[];
  // The box of the node the graph is of; null for the whole graph.
  centre: Box | null;
  // The middle of the circle.
  middle: { x: number; y: number };
  // The sizes of a matrix's cell and of the strip with its name.
  cell: { width: number; height: number };
  header: number;
  width: number;
  height: number;
}

export function arrangeGraph(graph: ExportGraph): Layout {
  const { nodes, edges, centre } = graph;

  // What each node is to the centre.
  const relation = new Int32Array(nodes.length).fill(-1);
  const weight = new Float64Array(nodes.length).fill(-1);
  const conflict = new Uint8Array(nodes.length);
  if (centre !== null) {
    for (const [source, target, name, support, against, origin] of edges) {
      const other: number = source === centre ? target : target === centre ? source : centre;
      if (other === centre) continue;
      // In the facts, sources for and against; the links' graph dashes its contradicted pairs below.
      if (origin === undefined && support > 0 && against > 0) conflict[other] = 1;
      // A pair with the centre gives the colour, before any link of a chain.
      const sources = origin === "pair" ? Infinity : support + against;
      if (sources > weight[other] || (sources === weight[other] && name < relation[other])) {
        weight[other] = sources;
        relation[other] = name;
      }
    }
    for (const pair of graph.pairs ?? []) {
      const [source, target] = edges[pair.edge];
      if (pair.status === "contradicted") conflict[source === centre ? target : source] = 1;
    }
  }
  // The hypotheses stand first, then the connections, then the other relations; without one, last.
  const rank = (node: number) => {
    if (relation[node] < 0) return graph.relations.length + 2;
    const pair = ["hypothesis", "connection"].indexOf(graph.relations[relation[node]]);
    return pair < 0 ? relation[node] + 2 : pair;
  };

  const kinds = new Map<string, number[]>();
  for (let node = 0; node < nodes.length; node += 1) {
    if (node === centre) continue;
    const members = kinds.get(nodes[node][0]);
    if (members) members.push(node);
    else kinds.set(nodes[node][0], [node]);
  }
  // A large matrix beside a small one, so the circle stays tight.
  const sorted = [...kinds].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  const order: [string, number[]][] = [];
  while (sorted.length > 0) {
    order.push(sorted.shift()!);
    if (sorted.length > 0) order.push(sorted.pop()!);
  }

  const header = centre === null ? HEADER_WHOLE : HEADER;
  const collator = new Intl.Collator("ro");
  const shapes = order.map(([kind, members]) => {
    // By the relation with the centre, then by name; the matrix is read down its columns.
    members.sort((a, b) => rank(a) - rank(b) || collator.compare(nodes[a][1], nodes[b][1]));
    const wide = Math.max(1, Math.round(Math.sqrt(members.length * 1.4 * (CELL_HEIGHT + CELL_GAP) / (CELL_WIDTH + CELL_GAP))));
    const rows = Math.ceil(members.length / wide);
    const columns = Math.ceil(members.length / rows);
    return {
      kind, members, rows,
      width: columns * (CELL_WIDTH + CELL_GAP) - CELL_GAP + 2 * PAD,
      height: header + rows * (CELL_HEIGHT + CELL_GAP) - CELL_GAP + 2 * PAD,
    };
  });

  // Equal angles; one matrix goes below the centre, two beside it, more start at the top.
  const start = shapes.length === 1 ? Math.PI / 2 : shapes.length === 2 ? Math.PI : -Math.PI / 2;
  const directions = shapes.map((_, i) => {
    const angle = start + (2 * Math.PI * i) / shapes.length;
    return { x: Math.cos(angle), y: Math.sin(angle) };
  });
  const middleBox = centre === null ? null : { width: Math.max(220, nodes[centre][1].length * 11 + 40), height: 44 };
  // The smallest radius at which no matrix touches another or the centre.
  const boxes = shapes.map((shape, i) => ({ ...shape, direction: directions[i] }));
  const all = [...boxes, { width: middleBox?.width ?? 0, height: middleBox?.height ?? 0, direction: { x: 0, y: 0 } }];
  let radius = LEAST_RADIUS;
  for (let i = 0; i < all.length; i += 1) {
    for (let j = i + 1; j < all.length; j += 1) {
      const dx = Math.abs(all[i].direction.x - all[j].direction.x);
      const dy = Math.abs(all[i].direction.y - all[j].direction.y);
      // Apart sideways or apart upwards is enough.
      const sideways = dx > 1e-6 ? ((all[i].width + all[j].width) / 2 + BETWEEN) / dx : Infinity;
      const upwards = dy > 1e-6 ? ((all[i].height + all[j].height) / 2 + BETWEEN) / dy : Infinity;
      radius = Math.max(radius, Math.min(sideways, upwards));
    }
  }

  const placed = boxes.map((box) => ({
    ...box,
    x: radius * box.direction.x - box.width / 2,
    y: radius * box.direction.y - box.height / 2,
  }));
  const hub = middleBox && { ...middleBox, x: -middleBox.width / 2, y: -middleBox.height / 2 };
  const outer: Box[] = [...placed, ...(hub ? [hub] : [{ x: 0, y: 0, width: 0, height: 0 }])];
  const left = Math.min(...outer.map((box) => box.x));
  const top = Math.min(...outer.map((box) => box.y));
  const right = Math.max(...outer.map((box) => box.x + box.width));
  const bottom = Math.max(...outer.map((box) => box.y + box.height));

  const matrices = placed.map(({ kind, members, rows, width, height, x, y }) => ({
    kind, width, height, x: x - left, y: y - top,
    cells: members.map((node, i) => ({
      node,
      x: x - left + PAD + Math.floor(i / rows) * (CELL_WIDTH + CELL_GAP),
      y: y - top + header + PAD + (i % rows) * (CELL_HEIGHT + CELL_GAP),
      relation: relation[node] < 0 ? null : relation[node],
      conflict: conflict[node] === 1,
    })),
  }));
  return {
    matrices,
    centre: hub && { ...hub, x: hub.x - left, y: hub.y - top },
    middle: { x: -left, y: -top },
    cell: { width: CELL_WIDTH, height: CELL_HEIGHT },
    header,
    width: right - left,
    height: bottom - top,
  };
}
