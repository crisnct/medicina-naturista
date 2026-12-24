import { tr } from "../lib/texts";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

const MAX_CHAT_CHARS = 4000;

export function Composer({
  disabled,
  processing,
  onSend,
  options,
  admin = false,
}: {
  // The administrator also gets the examples only they can use (the top by bioactive substances).
  admin?: boolean;
  disabled: boolean;
  processing: boolean;
  onSend: (message: string, onAccepted: () => void) => void;
  // The search options toggle, shown on the right of the question label.
  options?: ReactNode;
}) {
  const [value, setValue] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const busy = disabled || submitting;

  useEffect(() => {
    if (!processing) setSubmitting(false);
  }, [processing]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = value.trim();
    if (!trimmed || busy) return;
    setSubmitting(true);
    onSend(trimmed, () => setValue(""));
  };

  return (
    <form id="message-row" onSubmit={submit}>
      <div className="composer-heading">
        <label htmlFor="health-message">{tr("interface.composer_question_label")}</label>
        {options}
      </div>
      <div className="composer-input-row">
        <input
          ref={input}
          id="health-message"
          type="text"
          enterKeyHint="send"
          placeholder={tr("interface.composer_placeholder")}
          aria-describedby="message-helper"
          maxLength={MAX_CHAT_CHARS}
          disabled={busy}
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
        <button id="send-message" type="submit" disabled={busy || value.trim().length === 0}>
          {processing ? tr("interface.composer_processing") : (
            <>
              <span>{tr("interface.composer_send")}</span>
              <svg className="send-question-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">
                <path d="m22 2-7 20-4-9-9-4Z" fill="currentColor" fillOpacity="0.15" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                <path d="M22 2 11 13" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
            </>
          )}
        </button>
      </div>
      <p id="message-helper"><span aria-hidden="true">💡</span> {tr("interface.composer_search_hint")}</p>
      <p id="question-examples-label" className="question-examples-label">{tr("interface.composer_examples_label")}</p>
      <div className="question-examples" role="group" aria-labelledby="question-examples-label">
        {[
          { label: tr("interface.example_flu_label"), text: tr("interface.example_flu_query") },
          { label: tr("interface.example_garlic_label"), text: tr("interface.example_garlic_query") },
          { label: tr("interface.example_mint_composition_label"), text: tr("interface.example_mint_composition_query") },
          { label: tr("interface.example_top_products_label"), text: tr("interface.example_top_products_query") },
          { label: tr("interface.example_top_flu_label"), text: tr("interface.example_top_flu_query") },
          ...(admin
            ? [
              { label: tr("interface.example_top_antibacterial_label"), text: tr("interface.example_top_antibacterial_query") },
              { label: tr("interface.example_top_microbe_label"), text: tr("interface.example_top_microbe_query") },
              { label: tr("interface.example_microbe_details_label"), text: tr("interface.example_microbe_details_query") },
              { label: tr("interface.example_substance_details_label"), text: tr("interface.example_substance_details_query") },
              { label: tr("interface.example_microbe_formula_label"), text: tr("interface.example_microbe_formula_query") },
            ]
            : []),
          { label: tr("interface.example_top_citral_label"), text: tr("interface.example_top_citral_query") },
          { label: tr("interface.example_top_substances_label"), text: tr("interface.example_top_substances_query") },
          { label: tr("interface.example_author_label"), text: tr("interface.example_author_query") },
          { label: tr("interface.example_mushrooms_label"), text: tr("interface.example_mushrooms_query") },
          { label: tr("interface.example_knowledge_label"), text: tr("interface.example_knowledge_query") },
          { label: tr("interface.example_knowledge_herb_label"), text: tr("interface.example_knowledge_herb_query") },
          { label: tr("interface.example_cloves_label"), text: tr("interface.example_cloves_query") },
        ].map((example) => (
          <button key={example.label} type="button" className="example-button"
            disabled={busy || value.trim().length > 0}
            onClick={() => { setValue(example.text); input.current?.focus({ preventScroll: true }); }}>
            {example.label}
          </button>
        ))}
      </div>
    </form>
  );
}
