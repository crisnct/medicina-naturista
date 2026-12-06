import { useEffect } from "react";
import { LAST_UPDATED, LEGAL_DOCUMENTS, type LegalBlock, type LegalItem, type LegalPageId } from "../lib/legalContent";
import { tr } from "../lib/texts";

function Items({ items }: { items: LegalItem[] }) {
  return (
    <ul>
      {items.map((item, index) => (
        <li key={index}>
          {item.lead && <strong>{item.lead} </strong>}{item.text}
          {item.sub && <Items items={item.sub} />}
        </li>
      ))}
    </ul>
  );
}

function Block({ block }: { block: LegalBlock }) {
  return block.kind === "p" ? <p>{block.text}</p> : <Items items={block.items} />;
}

// A static page of the application: reachable without a session or the consent screen, so the
// texts the consent refers to can always be read.
export function LegalPage({ page }: { page: LegalPageId }) {
  const document_ = LEGAL_DOCUMENTS[page];

  useEffect(() => {
    window.document.title = document_.title;
    window.scrollTo(0, 0);
  }, [document_.title]);

  return (
    <main className="legal-page" lang="ro">
      <a className="legal-back" href={import.meta.env.BASE_URL}>← {tr("interface.legal_back")}</a>
      <h1>{document_.title}</h1>
      <p className="legal-updated">Ultima actualizare: {LAST_UPDATED}</p>
      {document_.sections.map((section) => (
        <section key={section.title}>
          <h2>{section.title}</h2>
          {section.blocks.map((block, index) => <Block key={index} block={block} />)}
        </section>
      ))}
    </main>
  );
}
