import { useEffect } from "react";
import { LEGAL_TEXTS, type LegalBlock, type LegalItem, type LegalPageId } from "../lib/legalContent";
import { tr, useLanguage } from "../lib/texts";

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
// texts the consent refers to can always be read. In the language chosen in the application.
export function LegalPage({ page }: { page: LegalPageId }) {
  const language = useLanguage();
  const texts = LEGAL_TEXTS[language];
  const document_ = texts.documents[page];

  useEffect(() => {
    window.document.title = document_.title;
    window.scrollTo(0, 0);
  }, [document_.title]);

  return (
    <main className="legal-page" lang={language}>
      <a className="legal-back" href={import.meta.env.BASE_URL}>← {tr("interface.legal_back")}</a>
      <h1>{document_.title}</h1>
      <p className="legal-updated">{texts.updatedLabel}: {texts.updated}</p>
      {document_.sections.map((section) => (
        <section key={section.title}>
          <h2>{section.title}</h2>
          {section.blocks.map((block, index) => <Block key={index} block={block} />)}
        </section>
      ))}
    </main>
  );
}
