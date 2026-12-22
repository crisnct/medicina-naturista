// Draws the facts graph away from the page (plan 2026-12-22): places the matrices, writes the SVG
// and tells how far it is, from 5 (the data is read) to 100.

import { arrangeGraph } from "./graphLayout";
import { type ExportGraph, type SvgLabels, writeSvg } from "./graphSvg";

export interface ExportRequest {
  graph: ExportGraph;
  labels: SvgLabels;
}
export type ExportReply = { percent: number } | { file: Blob };

self.onmessage = ({ data }: MessageEvent<ExportRequest>) => {
  const { graph, labels } = data;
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
