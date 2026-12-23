// What the user accepted on the consent screen is kept in this browser for as long as the access
// code is valid: when the access ends the consent is cleared too (hooks/useAccess), and the whole
// screen comes back. The server only trusts its own session flag: every new session is told about
// a stored consent, with the identifier of its proof on the server (null until the server gave one).
export const CONSENT_VERSION = "v1.4"; // keep equal to backend/core/consent.py
const CONSENT_KEY = "naturist_consent";

interface StoredConsent {
  version: string;
  id?: string | null;
}

function stored(): StoredConsent | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(CONSENT_KEY) ?? "null") as StoredConsent | null;
    return value && value.version === CONSENT_VERSION ? value : null;
  } catch { return null; }
}

export function hasValidConsent(): boolean {
  return stored() !== null;
}

// The identifier of the recorded consent, shown to the user as their proof.
export function consentId(): string | null {
  return stored()?.id ?? null;
}

// Withdrawing the consent: the screen shows again and the server refuses the session until then.
export function clearConsent(): void {
  try { window.localStorage.removeItem(CONSENT_KEY); } catch { /* Nothing stored to clear. */ }
}

export function storeConsent(id: string | null = null): void {
  try {
    window.localStorage.setItem(CONSENT_KEY, JSON.stringify({ version: CONSENT_VERSION, id }));
  } catch { /* The screen simply shows again on the next visit. */ }
}
