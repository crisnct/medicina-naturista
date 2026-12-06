import "@testing-library/jest-dom/vitest";
declare const __APP_TEST_TEXTS__: Record<"ro" | "en", Record<string, string>>;
globalThis.__APP_TEXTS__ = __APP_TEST_TEXTS__;

// Node 26 exposes its own Web Storage. Use the browser storage supplied by
// Vitest's jsdom environment so tests stay isolated and never persist to disk.
const { jsdom } = globalThis as typeof globalThis & { jsdom: { window: Window } };
Object.defineProperty(globalThis, "localStorage", {
  configurable: true,
  get: () => jsdom.window.localStorage,
});

// The consent screen is a modal; existing tests start as a visitor who accepted the current terms.
beforeEach(() => {
  jsdom.window.localStorage.setItem("naturist_consent", JSON.stringify({ version: "v1.0", acceptedAt: Date.now() }));
});
