import type { ReactNode } from "react";
import { FORMULA_LEVEL, type JobName, LEVEL, WARNINGS_JOB } from "../lib/levels";

// What each level builds, drawn on 48 x 48 in two tones: lines in the emblem's ink, and the shapes
// marked "tint" also filled with its lighter tone.
const DRAWINGS: Record<JobName, ReactNode> = {
  // The index: a document under a lens.
  [LEVEL.index]: <>
    <path d="M36 20v-6l-9-9H13a3 3 0 0 0-3 3v31a3 3 0 0 0 3 3h8M27 5v9h9M16.500 21h8M16.500 28h4" />
    <circle className="tint" cx="31" cy="31" r="7.500" /><path d="m36.500 36.500 6 6" />
  </>,
  // The plants' rankings: a podium with a leaf on its first place.
  [LEVEL.rankings]: <>
    <path className="tint" d="M17 42V25h14v17z" /><path d="M6 42V32h11M31 35h11v7M3.500 42h41" />
    <path className="tint" d="M24 18.500C22.500 10 27.500 4.500 37 4.500c.5 9-5 14.500-13 14z" /><path d="M24 25v-6.500l6.500-7" />
  </>,
  // The safety lists: a shield.
  [LEVEL.safety]: <>
    <path className="tint" d="M24 4 40 10v13c0 10-6.500 17-16 21z" />
    <path d="M24 4 40 10v13c0 10-6.500 17-16 21C14.500 40 8 33 8 23V10zM16.500 24l5.500 5.500 9.500-11" />
  </>,
  // Claims, facts and questions: something said.
  [LEVEL.facts]: <>
    <path className="tint" d="M9 6h30a4 4 0 0 1 4 4v20a4 4 0 0 1-4 4H25L14.500 43v-9H9a4 4 0 0 1-4-4V10a4 4 0 0 1 4-4z" />
    <path d="M14 15.500h20M14 24h12" />
  </>,
  // The dossiers: a folder with its sheet.
  [LEVEL.dossiers]: <>
    <path d="M12 13V6h24v12" />
    <path className="tint" d="M5 13h13l5 5.500h20V39a3.500 3.500 0 0 1-3.500 3.500h-31A3.500 3.500 0 0 1 5 39z" />
    <path d="M14 27.500h20M14 34.500h11" />
  </>,
  // Themes and patterns: shapes in groups.
  [LEVEL.themes]: <>
    <circle className="tint" cx="14.500" cy="14.500" r="8.500" /><rect x="28" y="6" width="15" height="15" rx="3" />
    <path d="M14.500 27.500 23 42H6z" /><path className="tint" d="m35.500 26.500 8 8-8 8-8-8z" />
  </>,
  // Connections: a network around a node.
  [LEVEL.links]: <>
    <path d="m12.500 13.500 7 6.300M35 15l-6.300 5M14 35.500l5.800-6.800M34.500 34l-5.700-5.600" />
    <circle className="tint" cx="24" cy="24" r="6.500" /><circle cx="9.500" cy="10.500" r="4.200" /><circle cx="38.500" cy="12" r="4.200" />
    <circle cx="11" cy="39" r="4.200" /><circle cx="38" cy="37.500" r="4.200" />
  </>,
  // Dreams: the moon and a star.
  [LEVEL.dreams]: <>
    <path className="tint" d="M39 29.500A17.500 17.500 0 1 1 19.500 7 14.500 14.500 0 0 0 39 29.500z" />
    <path d="m35 5 2 5.500L42.500 12.500 37 14.500 35 20l-2-5.500-5.500-2 5.500-2z" />
  </>,
  // The products' substances: a molecule.
  [LEVEL.substances]: <>
    <path className="tint" d="m21 10 12 7v14l-12 7-12-7V17z" /><path d="m21 16.500 6.500 3.800v7.400M21 10V4M33 31l4.500 2.600M9 31l-4.500 2.600" />
    <circle cx="40.500" cy="35.300" r="3.500" />
  </>,
  // Microorganisms: a germ.
  [LEVEL.microbes]: <>
    <path d="M24 12V5.500M24 42.500V36M36 24h6.500M5.500 24H12M32.500 15.500l4.600-4.600M10.900 37.100l4.600-4.600M32.500 32.500l4.600 4.600M10.900 10.900l4.600 4.600" />
    <circle className="tint" cx="24" cy="24" r="12" /><circle cx="20" cy="20.500" r="2.300" /><path d="M28.500 22.500h.01M22 29.500h.01M29 29h.01" />
  </>,
  // The search formula's evaluation: a curve and its best point.
  [FORMULA_LEVEL]: <>
    <path className="tint" d="M12 34.500c8 0 7.500-21 15-21s7 21 15 21" /><path d="M6 5v32.500a4 4 0 0 0 4 4h33" />
    <circle cx="27" cy="9.500" r="3.500" />
  </>,
  // The product warnings: a warning sign. Drawn nowhere yet (they have no row).
  [WARNINGS_JOB]: <>
    <path className="tint" d="M24 6 43 40H5z" /><path d="M24 18.500v10M24 34.500h.01" />
  </>,
};

export function LevelIcon({ level }: { level: JobName }) {
  return <svg className="level-icon" viewBox="0 0 48 48" aria-hidden="true" focusable="false">{DRAWINGS[level]}</svg>;
}
