import type { SearchSignals } from "../api/types";

// Which signals make up the score of a search, chosen in the "Căutare avansată"
// panel: conditions (A), lexical (B), semantic (C), questions (D), the dreams' questions (E, on by
// default since 2026-12-09). Mirrors ai/search.py's SearchSignals; the server validates it too.
export const ALL_SIGNALS: SearchSignals = {
  conditions: true, lexical: true, semantic: true, questions: true, dreamQuestions: true,
};

// localStorage key of the last choice (per browser, not synced between devices).
export const SEARCH_SIGNALS_KEY = "naturist.searchSignals";

export const SIGNAL_KEYS = ["conditions", "lexical", "semantic", "questions", "dreamQuestions"] as const;

export function countOn(signals: SearchSignals): number {
  return SIGNAL_KEYS.filter((key) => signals[key]).length;
}

// The stored choice, or every signal on when it is missing, unreadable,
// malformed or has no signal on (the UI never lets zero be chosen). A choice stored before the
// questions signal existed keeps its three signals and gets the new one on; one stored before the
// dreams' questions signal had its name (2026-12-20) gets it on (its default).
export function readStoredSignals(): SearchSignals {
  try {
    const raw = window.localStorage.getItem(SEARCH_SIGNALS_KEY);
    if (raw === null) return ALL_SIGNALS;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return ALL_SIGNALS;
    const record: Record<string, unknown> = {
      questions: true, dreamQuestions: true, ...(parsed as Record<string, unknown>),
    };
    if (SIGNAL_KEYS.some((key) => typeof record[key] !== "boolean")) return ALL_SIGNALS;
    const signals: SearchSignals = {
      conditions: record.conditions as boolean,
      lexical: record.lexical as boolean,
      semantic: record.semantic as boolean,
      questions: record.questions as boolean,
      dreamQuestions: record.dreamQuestions as boolean,
    };
    return countOn(signals) === 0 ? ALL_SIGNALS : signals;
  } catch {
    return ALL_SIGNALS;
  }
}

export function storeSignals(signals: SearchSignals): void {
  try {
    window.localStorage.setItem(SEARCH_SIGNALS_KEY, JSON.stringify(signals));
  } catch {
    // Private window or blocked storage: the choice just is not remembered.
  }
}
