// What the user accepted on the consent screen is kept in this browser for as long as the access
// code is valid: when the access ends the consent is cleared too (hooks/useAccess), and the whole
// screen comes back. The server only trusts its own session flag: every new session is told about
// a stored consent.
export const CONSENT_VERSION = "v1.1"; // keep equal to backend/core/consent.py
const CONSENT_KEY = "naturist_consent";

interface StoredConsent {
  version: string;
}

export function hasValidConsent(): boolean {
  try {
    const stored = JSON.parse(window.localStorage.getItem(CONSENT_KEY) ?? "null") as StoredConsent | null;
    return !!stored && stored.version === CONSENT_VERSION;
  } catch { return false; }
}

// Withdrawing the consent: the screen shows again and the server refuses the session until then.
export function clearConsent(): void {
  try { window.localStorage.removeItem(CONSENT_KEY); } catch { /* Nothing stored to clear. */ }
}

export function storeConsent(): void {
  try {
    window.localStorage.setItem(CONSENT_KEY, JSON.stringify({ version: CONSENT_VERSION }));
  } catch { /* The screen simply shows again on the next visit. */ }
}
