// The learning levels by name, mirroring core.learning's constants: the only place the interface
// writes a level's number (plan 2026-12-20, renumbering). Everywhere else a level is named.
export const LEVEL = {
  index: 0,
  rankings: 1,
  safety: 2,
  facts: 3,
  dossiers: 4,
  themes: 5,
  links: 6,
  dreams: 7,
  substances: 8,
  microbes: 9,
} as const;
export type LevelName = keyof typeof LEVEL;
// The search formula's evaluation runs as one more job of the queue (core.learning.FORMULA_LEVEL).
export const FORMULA_LEVEL = 10;
// The dreams have no end, so they always run last.
export const LOOP_LEVEL = LEVEL.dreams;
// The order the levels run in (core.learning.LEVEL_ORDER), and the page's: the substances read only
// the catalog and run after the safety lists, the microbes read the substances and follow them.
export const LEVEL_ORDER: readonly number[] = [
  LEVEL.index,
  LEVEL.rankings,
  LEVEL.safety,
  LEVEL.substances,
  LEVEL.microbes,
  LEVEL.facts,
  LEVEL.dossiers,
  LEVEL.themes,
  LEVEL.links,
  LEVEL.dreams,
];
const NAMES = new Map<number, LevelName>(
  (Object.entries(LEVEL) as [LevelName, number][]).map(([name, id]) => [id, name]),
);

// A level's name, for the text keys that carry it; undefined for the formula's job or an unknown
// number.
export function levelName(level: number): LevelName | undefined {
  return NAMES.get(level);
}
