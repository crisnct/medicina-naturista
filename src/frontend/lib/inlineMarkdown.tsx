import type { ReactNode } from "react";
import { openPairArticles } from "./pairArticles";

// Renders the very small Markdown subset _recommendation_text() produces
// (**bold** spans, level-three headings, line breaks, the study check's label and links) as plain React elements — never
// dangerouslySetInnerHTML, so there is no HTML-injection surface at all,
// unlike the Gradio version's raw HTML string building.
export function renderRecommendationText(content: string): ReactNode {
  const lines = content.split("\n");
  // Lines between a heading and the first numbered entry are explanatory notes.
  let intro = false;
  return lines.map((line, lineIndex) => {
    const heading = line.match(/^###\s+(.+)$/);
    if (heading) {
      intro = true;
      return <h3 key={lineIndex} className="message-heading">{renderInlineBold(heading[1])}</h3>;
    }
    if (/^\d+\.\s/.test(line)) intro = false;
    const blank = line.trim() === "";
    return (
      <p key={lineIndex} className={blank ? "message-line-spacer" : intro ? "message-line message-note" : "message-line"}>
        {renderInlineBold(line)}
      </p>
    );
  });
}

// **bold**, ==validated label== and a link to a Europe PMC or PubMed article, to a
// ClinicalTrials.gov study or to an EMA medicine or herbal page; no other link is rendered. The one
// exception stays inside the application: "articole științifice: N" / "scientific articles: N" of a pair
// line, shown as a button that opens the page of all its articles in a new tab (lib/pairArticles.ts).
function renderInlineBold(line: string): ReactNode[] {
  const parts = line.split(/(\*\*.+?\*\*|==[^=]+==|\[Europe PMC\]\(https:\/\/europepmc\.org\/article\/(?:PMC\/PMC\d+|[A-Z]{3}\/[A-Za-z0-9._-]{1,40})\)|\[PubMed\]\(https:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/\d+\/\)|\[ClinicalTrials\.gov\]\(https:\/\/clinicaltrials\.gov\/study\/NCT\d{8}\)|\[EMA\]\(https:\/\/www\.ema\.europa\.eu\/en\/medicines\/(?:herbal|human\/EPAR)\/[a-z0-9-]+\)|\[(?:articole științifice|scientific articles): \d{1,9}\]\(#\/evidence\/(?:microorganism|condition)\/\d{1,18}\/[A-Za-z0-9%._~-]{1,300}\))/g);
  return parts.map((part, index) => {
    if (index % 2 === 0) return part;
    if (part.startsWith("**")) return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("==")) return <span key={index} className="study-validated">{part.slice(2, -2)}</span>;
    if (part.includes("(#/evidence/")) {
      const ref = part.slice(part.indexOf("(#/evidence/") + "(#/evidence/".length, -1);
      return <button key={index} type="button" className="pair-articles-link" onClick={() => { void openPairArticles(ref); }}>{part.slice(1, part.indexOf("]"))}</button>;
    }
    const url = part.slice(part.indexOf("(") + 1, -1);
    return <a key={index} href={url} target="_blank" rel="noopener noreferrer">{part.slice(1, part.indexOf("]"))}</a>;
  });
}
