import { EXCERPT_CHARS } from "../lib/excerpt";
import { tr } from "../lib/texts";

// Says that the text above is only an excerpt of the source's fragment.
export function ExcerptNote({ excerpt }: { excerpt?: boolean }) {
  return excerpt ? <p className="excerpt-note">{tr("interface.excerpt_note", { count: EXCERPT_CHARS })}</p> : null;
}
