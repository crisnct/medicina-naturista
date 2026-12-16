import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, errorMessage } from "../api/client";
import type { AccessStatus } from "../api/types";
import doctorPortrait from "../assets/dr-cuisor.webp";
import { OPERATOR_NAME } from "../lib/legalContent";
import { tr, type Language } from "../lib/texts";
import { LanguageSelect } from "./LanguageSelect";
import { LegalLinks } from "./LegalLinks";

const MEDICAL_POINTS = ["consent_medical_1", "consent_medical_2", "consent_medical_3"] as const;
const DATA_POINTS = ["consent_data_1", "consent_data_2", "consent_data_3", "consent_data_4"] as const;

// The consent screen: terms, privacy, health-data consent, the age of 18 (each its own box) and,
// without a valid one in this browser, the access code. Nothing else in the page is usable until it is confirmed; the answer is kept as
// long as the access (see lib/consent) and the server refuses everything that shows data to a
// visitor without a code or a session without the consent. The parent shows it while it is needed.
export function FirstVisitNotice({ language, languageDisabled, needsCode, accessLost, onLanguageChange, onAccepted }: {
  language: Language;
  languageDisabled?: boolean;
  needsCode: boolean;
  // The access ended while the page was open: the screen says why it is back.
  accessLost: boolean;
  onLanguageChange: (language: Language) => void;
  onAccepted: (access: AccessStatus | null) => void;
}) {
  const [code, setCode] = useState("");
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [healthAccepted, setHealthAccepted] = useState(false);
  const [adultConfirmed, setAdultConfirmed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }, []);

  const ready = termsAccepted && healthAccepted && adultConfirmed && (!needsCode || code.trim() !== "");

  const confirm = async () => {
    if (!ready || saving) return;
    setSaving(true);
    setFailure(null);
    try {
      const access = needsCode ? await api.enterAccess(code) : null;
      await api.acceptConsent();
      onAccepted(access);
    } catch (error) {
      setFailure(errorMessage(error, tr("interface.api_unexpected_error")));
      setSaving(false);
    }
  };

  return createPortal(
    <dialog
      ref={dialogRef}
      className={needsCode ? "first-visit-dialog first-visit-with-code" : "first-visit-dialog"}
      lang={language}
      aria-labelledby="first-visit-title"
      // Escape must not skip the screen; only completing it does.
      onCancel={(event) => event.preventDefault()}
      onClose={(event) => {
        const dialog = event.currentTarget;
        if (dialog.isConnected && !dialog.open) dialog.showModal();
      }}
    >
      <div className="first-visit-header">
        {/* The character, top left; its name stands next to it, so the portrait is not read twice. */}
        <div className="first-visit-brand">
          <img className="first-visit-avatar" src={doctorPortrait} alt="" width={56} height={56} />
          <span className="first-visit-name">{tr("interface.hero_assistant_name")}</span>
        </div>
        <div className="language-selector">
          <span id="first-visit-language-label">{language === "en" ? "Limbă" : "Language"}</span>
          <LanguageSelect id="first-visit-language" value={language} labelId="first-visit-language-label"
            disabled={languageDisabled} onChange={onLanguageChange} />
        </div>
        <h2 id="first-visit-title">{tr("interface.consent_title")}</h2>
      </div>
      {accessLost && <p role="status" className="consent-age">{tr("interface.access_lost")}</p>}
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
        <label className="consent-check">
          <input type="checkbox" checked={adultConfirmed} onChange={(event) => setAdultConfirmed(event.target.checked)} />
          <span>{tr("interface.consent_age_checkbox")}</span>
        </label>
        {needsCode && (
          <div className="consent-access">
            <p id="access-code-request">{tr("interface.access_code_request", { name: OPERATOR_NAME })}</p>
            <label htmlFor="access-code">{tr("interface.access_code_label")}</label>
            <input id="access-code" type="text" maxLength={128} autoComplete="off" autoCapitalize="characters" spellCheck={false}
              required aria-invalid={code.trim() === ""} aria-describedby="access-code-request" value={code} onChange={(event) => setCode(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); void confirm(); } }} />
          </div>
        )}
        {failure && <p role="alert" className="consent-error">{failure}</p>}
        <button type="button" className="first-visit-confirm" disabled={!ready || saving}
          aria-describedby={needsCode ? "access-code-request" : "consent-hint"} onClick={() => void confirm()}>
          {tr("interface.consent_button")}
        </button>
        {!needsCode && <p id="consent-hint" className="consent-hint">{tr("interface.consent_hint")}</p>}
      </div>
    </dialog>,
    document.body,
  );
}
