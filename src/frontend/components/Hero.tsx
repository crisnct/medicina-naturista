import type { ReactNode } from "react";
import { locale, tr } from "../lib/texts";
import { BookSprigEmblem } from "./HeroEmblem";
import doctorPortrait from "../assets/dr-cuisor.webp";

interface HeroProps {
  controls?: ReactNode;
  documentCount?: number | null;
  conditionCount?: number | null;
  herbCount?: number | null;
}

// "386 documents · 1,585 natural products · 6,285 conditions": the counts come from the backend, so until
// all three are known the pill falls back to the document count alone, and to nothing before that.
function statsText({ documentCount, conditionCount, herbCount }: HeroProps): string | null {
  if (typeof documentCount !== "number") return null;
  if (typeof conditionCount !== "number" || typeof herbCount !== "number") {
    return tr("interface.hero_document_count", { count: documentCount });
  }
  const format = new Intl.NumberFormat(locale());
  return tr("interface.hero_stats", {
    documents: format.format(documentCount),
    herbs: format.format(herbCount),
    conditions: format.format(conditionCount),
  });
}

export function Hero(props: HeroProps) {
  const stats = statsText(props);
  const title = `${tr("interface.hero_title_prefix")}${tr("interface.hero_title_emphasis")}`;
  const name = tr("interface.hero_assistant_name");
  return (
    <section id="hero-panel" aria-labelledby="hero-title">
      <div className="hero-header">
        <div className="hero-brand">
          <BookSprigEmblem />
          <h1 id="hero-title">{title}</h1>
        </div>
        {stats && <p className="hero-stats">{stats}</p>}
        {props.controls}
      </div>
      <div className="hero-assistant">
        <img className="hero-doctor" src={doctorPortrait} alt={tr("interface.hero_portrait_alt")} />
        <div className="hero-assistant-text">
          {/* The character carries the application's name; it is repeated only where a language
              translates it. The role says, always next to the portrait, that it is not a doctor. */}
          <p className="hero-assistant-title">
            {name !== title && <><strong>{name}</strong><span aria-hidden="true"> · </span></>}
            <span className="hero-assistant-role">{tr("interface.hero_assistant_label")}</span>
          </p>
          <p className="hero-notice">
            <svg className="hero-info-icon" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false">
              <circle cx="12" cy="12" r="9.25" fill="none" stroke="currentColor" strokeWidth="1.6" />
              <path d="M12 11v5.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              <circle cx="12" cy="7.8" r="1.1" fill="currentColor" />
            </svg>
            <span className="hero-notice-line">{tr("interface.hero_description")} {tr("interface.hero_medical_notice")}</span>
            <span className="hero-notice-line">{tr("interface.hero_verify_notice")}</span>
          </p>
        </div>
      </div>
    </section>
  );
}
