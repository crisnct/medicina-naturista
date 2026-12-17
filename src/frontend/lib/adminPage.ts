// The administration page opens in its own tab (#/admin, target ADMIN_TARGET). While that tab
// lives it holds a lock, which the chat's page asks about before it plays the end-of-level chime or
// turns its "Administration" section red: with the tab open, the alerts show only there.
export const ADMIN_HASH = "#/admin";
export const ADMIN_TARGET = "naturist-admin";
const LOCK = "naturist-admin-page";

export function isAdminHash(hash: string): boolean {
  return hash === ADMIN_HASH;
}

export function adminPageUrl(): string {
  return `${import.meta.env.BASE_URL}${ADMIN_HASH}`;
}

// Held until the returned function is called or the tab closes; shared, so a second administration
// tab does not wait for the first.
export function holdAdminPage(): () => void {
  if (!navigator.locks) return () => undefined;
  let release: () => void = () => undefined;
  const lifetime = new Promise<void>((finish) => { release = finish; });
  void navigator.locks.request(LOCK, { mode: "shared" }, () => lifetime).catch(() => undefined);
  return release;
}

// A browser without locks answers "closed": the chat's page then keeps its alerts.
export async function adminPageOpen(): Promise<boolean> {
  if (!navigator.locks) return false;
  try {
    return ((await navigator.locks.query()).held ?? []).some((lock) => lock.name === LOCK);
  } catch {
    return false;
  }
}
