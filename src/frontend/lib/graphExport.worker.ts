// Draws a graph of "Vizualizare graf" away from the page (plans 2026-12-22): places the matrices,
// writes the SVG and tells how far it is, from 5 (the data is read) to 100. One dream has a picture
// of its own, with no matrices.

import { writeDreamSvg } from "./dreamSvg";
import { arrangeGraph } from "./graphLayout";
import { type ExportGraph, type SvgLabels, writeSvg } from "./graphSvg";

export interface ExportRequest {
  graph: ExportGraph;
  labels: SvgLabels;
  // The picture of one dream.
  single: boolean;
}
export type ExportReply = { percent: number } | { file: Blob };

self.onmessage = ({ data }: MessageEvent<ExportRequest>) => {
  const { graph, labels, single } = data;
  if (single) {
    const picture = new Blob(writeDreamSvg(graph, labels), { type: "image/svg+xml" });
    self.postMessage({ file: picture } satisfies ExportReply);
    return;
  }
  let told = 5;
  const tell = (percent: number) => {
    const whole = Math.floor(percent);
    if (whole <= told) return;
    told = whole;
    self.postMessage({ percent: whole } satisfies ExportReply);
  };
  const layout = arrangeGraph(graph);
  tell(40);
  const parts = writeSvg(graph, layout, labels, (done) => tell(40 + 60 * done));
  self.postMessage({ file: new Blob(parts, { type: "image/svg+xml" }) } satisfies ExportReply);
};
