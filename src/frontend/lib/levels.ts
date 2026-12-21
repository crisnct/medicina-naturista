// The learning levels, as core.learning names them. A level is its name everywhere; the number shown
// is its place in the order the server sends the levels in, and comes from the server with it.
export const LEVEL = {
  index: "index",
  rankings: "rankings",
  safety: "safety",
  substances: "substances",
  microbes: "microbes",
  facts: "facts",
  dossiers: "dossiers",
  themes: "themes",
  links: "links",
  dreams: "dreams",
} as const;
export type LevelName = keyof typeof LEVEL;
// The search formula's evaluation runs as one more job of the queue (core.learning.FORMULA_LEVEL).
export const FORMULA_LEVEL = "formula";
export type JobName = LevelName | typeof FORMULA_LEVEL;
// The dreams have no end, so they always run last.
export const LOOP_LEVEL = LEVEL.dreams;

// A name this version of the page knows; a page older than the server may be sent another.
export function isJob(name: string): name is JobName {
  return name === FORMULA_LEVEL || name in LEVEL;
}
