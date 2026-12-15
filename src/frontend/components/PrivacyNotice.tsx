import { useState, type ReactNode } from "react";
import { api } from "../api/client";
import { clearConsent, consentId } from "../lib/consent";
import { tr } from "../lib/texts";
import { LegalLinks } from "./LegalLinks";

const svgProps = {
  width: 18, height: 18, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
  strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true,
} as const;

const ShieldIcon = ({ filled = false }: { filled?: boolean }) => (
  <svg {...svgProps} className="privacy-icon">
    <path d="M12 3 5 6v5.5c0 4.4 2.9 7.8 7 9.5 4.1-1.7 7-5.1 7-9.5V6l-7-3Z" fill={filled ? "currentColor" : "none"} fillOpacity={filled ? 0.15 : 0} />
    {filled ? <path d="M12 7v10" /> : <path d="m9 12 2 2 4-4" />}
  </svg>
);

const RobotIcon = () => (
  <svg {...svgProps} className="privacy-icon">
    <rect x="5" y="8" width="14" height="11" rx="3" />
    <path d="M12 4v4M9 13v1M15 13v1M3 13v2M21 13v2" />
    <circle cx="12" cy="3.5" r="0.8" />
  </svg>
);

const LockIcon = () => (
  <svg {...svgProps} className="privacy-icon">
    <rect x="5" y="11" width="14" height="9" rx="2" />
    <path d="M8 11V8a4 4 0 0 1 8 0v3M12 15v2" />
  </svg>
);

const ShieldUserIcon = () => (
  <svg {...svgProps} className="privacy-icon">
    <path d="M12 3 5 6v5.5c0 4.4 2.9 7.8 7 9.5 4.1-1.7 7-5.1 7-9.5V6l-7-3Z" />
    <circle cx="12" cy="10" r="2.2" />
    <path d="M8.5 16c.7-1.6 2-2.4 3.5-2.4s2.8.8 3.5 2.4" />
  </svg>
);

const BookIcon = () => (
  <svg {...svgProps} className="privacy-icon">
    <path d="M5 4h9a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3V4Z" />
    <path d="M5 17a3 3 0 0 1 3-3h9M9 8h4" />
  </svg>
);

const TrashIcon = () => (
  <svg {...svgProps} width={16} height={16} className="privacy-icon">
    <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
  </svg>
);

const points: { icon: ReactNode; label: string; text: string; extra?: string }[] = [
  { icon: <RobotIcon />, label: "interface.app_data_usage_providers_label", text: "interface.app_data_usage_providers_text", extra: "interface.app_data_usage_providers_list" },
  { icon: <BookIcon />, label: "interface.app_data_usage_studies_label", text: "interface.app_data_usage_studies_text" },
  { icon: <LockIcon />, label: "interface.app_data_usage_storage_label", text: "interface.app_data_usage_storage_text" },
  { icon: <ShieldUserIcon />, label: "interface.app_data_usage_gdpr_label", text: "interface.app_data_usage_gdpr_text" },
];

// A compact chip that opens a short privacy card; the medical warning lives in the first-visit notice.
export function PrivacyNotice() {
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [failed, setFailed] = useState(false);

  // Ends the session on the server (messages and reports leave its memory), removes the access code
  // from this browser, then starts a clean page, which asks for the code again.
  const deleteData = async () => {
    if (!window.confirm(tr("interface.app_data_usage_delete_confirm"))) return;
    setDeleting(true);
    setFailed(false);
    // Deleting the data also withdraws the consent, so the consent screen comes back after the
    // reload; this holds even when the server cannot be reached.
    clearConsent();
    try {
      await api.endSession();
      await api.leaveAccess();
    } catch {
      setFailed(true);
      setDeleting(false);
      return;
    }
    window.location.reload();
  };

  return (
    <footer className="source-notice">
      <div className="privacy-bar">
        <button type="button" className="privacy-chip" aria-expanded={open} aria-controls="privacy-card"
          onClick={() => setOpen((value) => !value)}>
          <ShieldIcon filled />
          <span>{tr("interface.app_data_usage_toggle")}</span>
          <svg {...svgProps} width={12} height={12} strokeWidth={2.4} className="privacy-chevron"><path d="m6 9 6 6 6-6" /></svg>
        </button>
        <LegalLinks className="legal-links" />
      </div>
      {open && (
        <section id="privacy-card" className="privacy-card" aria-labelledby="privacy-card-title">
          <h3 id="privacy-card-title"><ShieldIcon />{tr("interface.app_data_usage_title")}</h3>
          <ul className="privacy-points">
            {points.map((point) => (
              <li key={point.label}>
                <span className="privacy-point-icon">{point.icon}</span>
                <div>
                  <strong>{tr(point.label as never)}</strong>
                  <p>{tr(point.text as never)}</p>
                  {point.extra && <p className="privacy-extra">{tr(point.extra as never)}</p>}
                </div>
              </li>
            ))}
          </ul>
          {consentId() && <p className="privacy-extra">{tr("interface.app_data_usage_consent_id", { id: consentId() ?? "" })}</p>}
          <div className="privacy-actions">
            <button type="button" className="privacy-delete" disabled={deleting} onClick={() => void deleteData()}>
              <TrashIcon />{tr("interface.app_data_usage_delete_button")}
            </button>
            {failed && <span role="alert" className="privacy-delete-error">{tr("interface.app_data_usage_delete_failed")}</span>}
          </div>
        </section>
      )}
    </footer>
  );
}
