import { LEGAL_PATHS } from "../lib/legalContent";
import { tr } from "../lib/texts";

// Links to the two legal pages. They open in a new tab so that the consent screen and the
// conversation stay where they are.
export function LegalLinks({ className }: { className: string }) {
  const base = import.meta.env.BASE_URL;
  return (
    <nav className={className}>
      <a href={`${base}${LEGAL_PATHS.termeni}`} target="_blank" rel="noopener noreferrer">{tr("interface.legal_terms_link")}</a>
      <a href={`${base}${LEGAL_PATHS.confidentialitate}`} target="_blank" rel="noopener noreferrer">{tr("interface.legal_privacy_link")}</a>
    </nav>
  );
}
