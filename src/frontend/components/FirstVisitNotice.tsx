import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api/client";
import { hasValidConsent } from "../lib/consent";
import { tr, type Language } from "../lib/texts";
import { LanguageSelect } from "./LanguageSelect";
import { LegalLinks } from "./LegalLinks";

const MEDICAL_POINTS = ["consent_medical_1", "consent_medical_2", "consent_medical_3"] as const;
const DATA_POINTS = ["consent_data_1", "consent_data_2", "consent_data_3", "consent_data_4"] as const;

// The consent screen: terms, privacy and health-data consent. Nothing else in the page is usable
// until both boxes are ticked and confirmed; the answer is kept 30 days (see lib/consent) and the
// server refuses messages, searches and reports from a session that did not receive it.
export function FirstVisitNotice({ language, languageDisabled, onLanguageChange }: {
  language: Language;
  languageDisabled?: boolean;
  onLanguageChange: (language: Language) => void;
}) {
  const [open, setOpen] = useState(() => !hasValidConsent());
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [healthAccepted, setHealthAccepted] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closing = useRef(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!open || !dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }, [open]);

  if (!open) return null;

  const confirm = async () => {
    if (!termsAccepted || !healthAccepted || saving) return;
    setSaving(true);
    setFailed(false);
    try {
      await api.acceptConsent();
      closing.current = true;
      setOpen(false);
    } catch {
      setFailed(true);
      setSaving(false);
    }
  };

  return createPortal(
    <dialog
      ref={dialogRef}
      className="first-visit-dialog"
      lang={language}
      aria-labelledby="first-visit-title"
      // Escape must not skip the screen; only accepting both boxes does.
      onCancel={(event) => event.preventDefault()}
      onClose={(event) => {
        const dialog = event.currentTarget;
        if (!closing.current && dialog.isConnected && !dialog.open) dialog.showModal();
      }}
    >
      <div className="first-visit-header">
        <h2 id="first-visit-title">{tr("interface.consent_title")}</h2>
        <div className="language-selector">
          <span id="first-visit-language-label">{language === "en" ? "Limbă" : "Language"}</span>
          <LanguageSelect id="first-visit-language" value={language} labelId="first-visit-language-label"
            disabled={languageDisabled} onChange={onLanguageChange} />
        </div>
      </div>
      <div className="consent-body" tabIndex={0}>
        <p className="consent-age">{tr("interface.consent_age")}</p>
        <section className="consent-section consent-medical">
          <h3>{tr("interface.consent_medical_title")}</h3>
          <p>{tr("interface.consent_medical_intro")}</p>
          <ul>{MEDICAL_POINTS.map((key) => <li key={key}>{tr(`interface.${key}`)}</li>)}</ul>
        </section>
        <section className="consent-section">
          <h3>{tr("interface.consent_data_title")}</h3>
          <ul>{DATA_POINTS.map((key) => <li key={key}>{tr(`interface.${key}`)}</li>)}</ul>
        </section>
        <section className="consent-section">
          <h3>{tr("interface.consent_cookies_title")}</h3>
          <p>{tr("interface.consent_cookies_text")}</p>
        </section>
      </div>
      <div className="consent-actions">
        <LegalLinks className="legal-links consent-links" />
        <label className="consent-check">
          <input type="checkbox" checked={termsAccepted} onChange={(event) => setTermsAccepted(event.target.checked)} />
          <span>{tr("interface.consent_terms_checkbox")}</span>
        </label>
        <label className="consent-check">
          <input type="checkbox" checked={healthAccepted} onChange={(event) => setHealthAccepted(event.target.checked)} />
          <span>{tr("interface.consent_health_checkbox")}</span>
        </label>
        {failed && <p role="alert" className="consent-error">{tr("interface.api_unexpected_error")}</p>}
        <button type="button" className="first-visit-confirm" disabled={!termsAccepted || !healthAccepted || saving}
          aria-describedby="consent-hint" onClick={() => void confirm()}>
          {tr("interface.consent_button")}
        </button>
        <p id="consent-hint" className="consent-hint">{tr("interface.consent_hint")}</p>
      </div>
    </dialog>,
    document.body,
  );
}
