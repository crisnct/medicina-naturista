import { useMemo, useRef, useState } from "react";
import { useLanguage } from "../lib/texts";

export interface PickerOption {
  id: number;
  // What is searched and sorted, and what the field shows once picked.
  name: string;
  // The option's line in the list.
  text: string;
  disabled?: boolean;
}

// Case and diacritics do not matter when searching.
const folded = (value: string) => value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase();

// A dropdown over named things, alphabetical unless `ordered`, filtered by what is typed. The list
// is a native listbox, which stays quick however long it gets. Typing drops the earlier pick.
export function SearchPicker({ options, selected, onPick, listId, label, placeholder, none, noMatch, ordered }: {
  options: PickerOption[];
  // The options come in the order to show them.
  ordered?: boolean;
  selected: number | null;
  onPick: (id: number | null) => void;
  listId: string;
  label: string;
  placeholder: string;
  // Said when there is nothing to pick from, and when what was typed matches nothing.
  none: string;
  noMatch: string;
}) {
  const language = useLanguage();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const list = useRef<HTMLSelectElement>(null);
  const sorted = useMemo(
    () => (ordered ? options : [...options].sort((a, b) => a.name.localeCompare(b.name, language)))
      .map((option) => ({ option, key: folded(option.name) })),
    [options, language, ordered],
  );
  const wanted = folded(search.trim());
  const matches = wanted ? sorted.filter((item) => item.key.includes(wanted)) : sorted;
  const pick = (id: number) => { onPick(id); setOpen(false); };

  return (
    <div className="search-picker">
      <input type="text" role="combobox" aria-expanded={open} aria-controls={listId} autoComplete="off"
        aria-label={label} placeholder={placeholder}
        value={open ? search : options.find((option) => option.id === selected)?.name ?? ""}
        onFocus={() => { setSearch(""); setOpen(true); }}
        onClick={() => setOpen(true)}
        onChange={(event) => { setSearch(event.target.value); setOpen(true); onPick(null); }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); list.current?.focus(); }
          if (event.key === "Enter" && open) {
            const first = matches.find((item) => !item.option.disabled);
            if (first) { event.preventDefault(); pick(first.option.id); }
          }
          // Escape closes the list and nothing around it.
          if (event.key === "Escape" && open) { event.preventDefault(); event.stopPropagation(); setOpen(false); }
        }} />
      {options.length === 0 && <p className="learning-note" role="status">{none}</p>}
      {open && options.length > 0 && (matches.length === 0
        ? <p className="learning-note" role="status">{noMatch}</p>
        : (
          <select ref={list} id={listId} size={8} aria-label={label}
            value={selected ?? ""} onChange={(event) => pick(Number(event.target.value))}>
            {/* Holds the selection while nothing is picked: a listbox would otherwise preselect the
                first option, and clicking that one would change nothing. */}
            <option value="" disabled hidden />
            {matches.map(({ option }) => (
              <option key={option.id} value={option.id} disabled={option.disabled}>{option.text}</option>
            ))}
          </select>
        ))}
    </div>
  );
}
