import type { SubstanceCompositionMessage } from "../api/types";
import { tr } from "../lib/texts";
import { DoctorAvatar } from "./DoctorAvatar";

// The substances' composition of a product, laid out like the other levels' panels (KnowledgeLevelPanel).
export function SubstanceCompositionPanel({ message }: { message: SubstanceCompositionMessage }) {
  return <section className="herb-conditions-panel knowledge-panel" aria-label={message.title}>
    <div className="chatbot-message-header">
      <DoctorAvatar />
      <div>
        <h3>{message.title}</h3>
        <p className="knowledge-summary">{message.note}</p>
      </div>
    </div>
    <div className="knowledge-results">
      {message.items.length > 0 ? <ul className="substance-composition-list">
        {message.items.map((item, index) => <li key={index} className="knowledge-item">
          <p className="knowledge-body">{item.name && item.text.startsWith(item.name)
            ? <><strong>{item.name}</strong>{item.text.slice(item.name.length)}</>
            : item.text}</p>
          {item.activities && <p className="knowledge-free-meta">{item.activities}</p>}
        </li>)}
      </ul> : <p>{tr("interface.knowledge_empty")}</p>}
    </div>
  </section>;
}
