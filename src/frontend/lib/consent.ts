// What the user accepted on the consent screen is kept in this browser for 30 days. The server
// only trusts its own session flag: every new session is told about a stored, still valid consent.
export const CONSENT_VERSION = "v1.0"; // keep equal to backend/core/consent.py
export const CONSENT_VALIDITY_MS = 30 * 24 * 60 * 60 * 1000;
const CONSENT_KEY = "naturist_consent";

interface StoredConsent {
  version: string;
  acceptedAt: number;
}

export function hasValidConsent(now: number = Date.now()): boolean {
  try {
    const stored = JSON.parse(window.localStorage.getItem(CONSENT_KEY) ?? "null") as StoredConsent | null;
    return !!stored && stored.version === CONSENT_VERSION
      && Number.isFinite(stored.acceptedAt) && stored.acceptedAt <= now && now - stored.acceptedAt < CONSENT_VALIDITY_MS;
  } catch { return false; }
}

// Withdrawing the consent: the screen shows again and the server refuses the session until then.
export function clearConsent(): void {
  try { window.localStorage.removeItem(CONSENT_KEY); } catch { /* Nothing stored to clear. */ }
}

export function storeConsent(now: number = Date.now()): void {
  try {
    window.localStorage.setItem(CONSENT_KEY, JSON.stringify({ version: CONSENT_VERSION, acceptedAt: now }));
  } catch { /* The screen simply shows again on the next visit. */ }
}
