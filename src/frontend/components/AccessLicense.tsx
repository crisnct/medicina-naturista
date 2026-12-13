import { moment, tr } from "../lib/texts";

// The user's card above the local models: the date and time their access code is valid until. The
// administrator has no code, so nothing to show.
export function AccessLicense({ expiresAt }: { expiresAt: string | null }) {
  if (!expiresAt) return null;
  return (
    <section className="access-license" aria-label={tr("interface.access_license_title")}>
      <h2>{tr("interface.access_license_title")}</h2>
      <p>{tr("interface.access_license_until", { moment: moment(expiresAt) })}</p>
    </section>
  );
}
