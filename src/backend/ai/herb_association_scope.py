"""Verify local disease identities and source boundaries without fuzzy equivalence."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import replace

from backend.ai.conditions import ConditionDictionary, make_condition
from backend.ai.herb_association_rules import Candidate, Unit
from backend.ai.herb_index_catalog import normalize_herb_name

# Generic treatment subsections inherit their disease; a new disease closes that scope.
_SUBSECTION = re.compile(
    r"^(?:internal use|external use|treatment|recommendations|herbs|administration|dosage|preparation|diet|nutrition|foods|remedies|recipes|warnings|precautions|contraindications|uz intern|uz extern|tratament|recomandari|plante|administrare|dozare|doze|"
    r"mod de preparare|preparare|dieta|nutritie|nutrienti|suplimente|alimente|remedii|"
    r"retete|preparate|atentionari|precautii|contraindicatii)\b"
)
_CLINICAL_HEADING = re.compile(
    r"^(?:conditions|diseases|disorders|afectiuni|boli|boala|tulburari|maladii)\b"
)
# OCR can leave one or two short carry-over words before an otherwise clinical title.
_OCR_HEADING = re.compile(r"(?:[a-zăâîșț]+[-\s]+){1,2}[A-ZĂÂÎȘȚ][A-ZĂÂÎȘȚ \t-]{3,}")
_INSTRUCTION = re.compile(
    r"\b(?:use|take|drink|contains|helps|capsules|teaspoons|se|sunt|este|are|ajuta|contine|bea|folos\w*|utiliz\w*|infuz\w*|"
    r"lingur\w*|capsul\w*|mg|ml|tinctur\w*|flori|frunze)\b"
)
_INTRODUCTION = re.compile(
    r"\b(?:[iî]n\s+)?(?:tratarea|tratamentul)\s+([^\n:;.()]{1,160})", re.IGNORECASE
)
# Diacritics folded one character for one, so offsets in the folded text are the source's.
_FOLD = str.maketrans("ăâîșşțţĂÂÎȘŞȚŢ", "aaissttAAISSTT")


# The model's name of a condition, found without diacritics and on the root of each word
# (plan 2026-12-15, D20): "gastrita" also finds "gastritei"; a word of up to 4 letters stays exact.
def _name_pattern(name: str) -> re.Pattern[str] | None:
    words = re.findall(r"\w+", name.translate(_FOLD).lower())
    if not words:
        return None
    parts = [
        re.escape(word) + r"\b"
        if len(word) <= 4
        else re.escape(word[: max(4, len(word) - 2)]) + r"\w*"
        for word in words
    ]
    return re.compile(r"\b" + r"\W+".join(parts), re.IGNORECASE)


_MARKDOWN = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
# "Icter (hepatita)": the parenthesis gives another name of the condition.
_PARENTHESIS = re.compile(r"\s*([^()]+?)\s*\(([^()]+)\)\s*")
# A fragment longer than this may be sent section by section, each at most SECTION_CHARS long.
LONG_FRAGMENT_CHARS = 8000
SECTION_CHARS = 6000


class LocalConditionScope:
    # One catalog and boundary cache belong to one preparation worker, never global state.
    def __init__(self, conditions: dict[int, str], synonyms: dict[int, tuple[str, ...]]) -> None:
        self.identifiers = {name: identifier for identifier, name in conditions.items()}
        self._acronyms: dict[str, set[int]] = {}
        catalog = []
        for identifier, name in conditions.items():
            condition = make_condition(name, synonyms.get(identifier, ()))
            aliases = []
            for term in condition.terms[1:]:
                # Acronyms must retain case: Romanian "pe" is not the catalog alias "PE".
                if len(term) > 1 and term.isalpha() and term.isupper():
                    self._acronyms.setdefault(term, set()).add(identifier)
                else:
                    aliases.append(term)
            catalog.append(make_condition(condition.name, aliases))
        self.dictionary = ConditionDictionary(catalog)
        self._boundaries: OrderedDict[tuple[str, str], tuple[tuple[int, frozenset[int]], ...]] = (
            OrderedDict()
        )

    def resolve(self, text: str) -> frozenset[int]:
        identifiers = {self.identifiers[item.name] for item in self.dictionary.find(text)}
        for token in re.findall(r"[^\W_]+", text, flags=re.UNICODE):
            identifiers.update(self._acronyms.get(token, ()))
        return frozenset(identifiers)

    def boundaries(self, unit: Unit) -> tuple[tuple[int, frozenset[int]], ...]:
        key = (unit.identity, unit.text)
        if key in self._boundaries:
            self._boundaries.move_to_end(key)
            return self._boundaries[key]
        markers: dict[int, frozenset[int]] = {0: frozenset()}
        offset = 0
        lines = unit.text.splitlines(keepends=True)
        # The markdown level of the heading that named the disease in scope.
        scope_level: int | None = None
        for index, line in enumerate(lines):
            stripped = line.strip()
            markdown = re.match(r"^#{1,6}\s+", stripped)
            heading = re.sub(r"\{[^}]*\}", "", stripped)
            heading = re.sub(r"^[#\s*\[\]]+|[\s*\[\]]+$", "", heading)
            plain = normalize_herb_name(heading)
            resolved = self.resolve(heading)
            listed = re.match(r"^(?:\\?[-+*]\s|\d+[.)]\\?\s|[|])", stripped)
            isolated = (index == 0 or not lines[index - 1].strip()) and (
                index + 1 == len(lines) or not lines[index + 1].strip()
            )
            short = (
                0 < len(heading) <= 120
                and len(plain.split()) <= 12
                and not listed
                and not _INSTRUCTION.search(plain)
                and not re.search(r"[;!?]", heading)
                and (
                    isolated
                    or heading.isupper()
                    or _CLINICAL_HEADING.search(plain)
                    or _OCR_HEADING.fullmatch(heading)
                )
            )
            clinical = _CLINICAL_HEADING.search(plain)
            if markdown or (short and (resolved or clinical)):
                level = len(markdown[0].rstrip()) if markdown else None
                # A subtitle naming no disease stays in the disease of the title above it; only
                # another disease, a clinical title or a higher heading closes the section.
                subtitle = (
                    level is not None
                    and not clinical
                    and (scope_level is None or level >= scope_level)
                )
                if resolved or not (_SUBSECTION.search(plain) or subtitle):
                    markers[offset] = resolved
                    scope_level = level if resolved else None
            offset += len(line)
        for match in _INTRODUCTION.finditer(unit.text):
            # Only a named condition opens a scope; "tratamentul cu ceai" names none (D20).
            resolved = self.resolve(match[1])
            if resolved:
                markers[match.start()] = resolved
        merged: list[tuple[int, frozenset[int]]] = []
        for position, diseases in sorted(markers.items()):
            if diseases and merged and diseases == merged[-1][1]:
                continue
            merged.append((position, diseases))
        result = tuple(merged)
        self._boundaries[key] = result
        if len(self._boundaries) > 128:
            self._boundaries.popitem(last=False)
        return result

    def verifies(
        self,
        unit: Unit,
        candidate: Candidate,
        local_condition: str,
        scope_quote: tuple[int, int] | None,
        evidence_quote: tuple[int, int],
    ) -> bool:
        parts = _PARENTHESIS.fullmatch(local_condition)
        names = [local_condition, parts[1], parts[2]] if parts else [local_condition]
        named = False
        accepted: list[str] = []
        for name in names:
            resolved = self.resolve(name)
            if not resolved:
                continue
            named = True
            # A shared ambiguous alias is not proof that catalog identities are equivalent.
            if candidate.condition_id in resolved and (
                len(resolved) == 1 or re.search(r",|;|/|\b(?:si|sau)\b", name)
            ):
                accepted.append(name.strip())
        if named and not accepted:
            return False
        evidence_start, evidence_end = evidence_quote
        positions: list[int] = []
        folded = unit.text.translate(_FOLD)
        for name in dict.fromkeys(n for n in accepted if n):
            pattern = _name_pattern(name)
            if pattern is None:
                continue
            found: list[int] = []
            if scope_quote is not None:
                start, end = scope_quote
                found = [start + m.start() for m in pattern.finditer(folded[start:end])]
            # Recover missing wire references only from the unchanged source itself.
            positions += found or [m.start() for m in pattern.finditer(folded)]
        boundaries = self.boundaries(unit)
        starts = [start for start, _ in boundaries]
        for a, b in candidate.mentions or (candidate.mention,):
            # The evidence must name this product, not another recommendation nearby.
            if not (a < evidence_end and b > evidence_start):
                continue
            anchor = bisect_right(starts, a) - 1
            # An unambiguous source heading/intro is stronger than a missing model name.
            if boundaries[anchor][1] == {candidate.condition_id}:
                return True
            for position in positions:
                if bisect_right(starts, position) - 1 != anchor:
                    continue
                governing = boundaries[anchor][1]
                if not governing or candidate.condition_id in governing:
                    return True
                # An explicit disease in the same sentence can override a parent heading.
                lo, hi = sorted((position, a))
                if not re.search(r"[.!?;\n]", unit.text[lo:hi]):
                    return True
        return False

    # What the model is shown for one relation: (the relation to verify, the view to send). With
    # `sections`, a long fragment is sent as the sections around the mentions, each with its heading
    # path; the mentions of one section stay one relation. The answer is always verified against the
    # whole fragment, so evidence keeps the positions of the fragment.
    def model_parts(
        self, work: tuple[Unit, Candidate], *, sections: bool
    ) -> list[tuple[tuple[Unit, Candidate], tuple[Unit, Candidate]]]:
        unit, candidate = work
        if not sections or len(unit.text) <= LONG_FRAGMENT_CHARS:
            return [(work, work)]
        text = unit.text
        starts = [start for start, _ in self.boundaries(unit)]
        pending = sorted(candidate.mentions or (candidate.mention,))
        parts: list[tuple[tuple[Unit, Candidate], tuple[Unit, Candidate]]] = []
        while pending:
            first_start, first_end = pending[0]
            anchor = bisect_right(starts, first_start) - 1
            begin = starts[anchor]
            end = starts[anchor + 1] if anchor + 1 < len(starts) else len(text)
            low = max(begin, min(first_start - SECTION_CHARS // 2, end - SECTION_CHARS))
            high = min(end, low + SECTION_CHARS)
            # Whole lines, never less than the mention itself.
            if low > begin:
                line = text.find("\n", low, first_start)
                low = line + 1 if line >= 0 else low
            if high < end:
                line = text.rfind("\n", first_end, high)
                high = line + 1 if line >= 0 else high
            high = max(high, first_end)
            inside = tuple((a, b) for a, b in pending if low <= a and b <= high)
            pending = [span for span in pending if span not in inside]
            parts.append(
                (
                    (unit, replace(candidate, mention=inside[0], mentions=inside)),
                    _section(unit, candidate, inside, begin, low, high),
                )
            )
        return parts


# The view unit of text[low:high]: its offsets are its own, its heading path and the introduction
# that precedes it come from the fragment.
def _section(
    unit: Unit,
    candidate: Candidate,
    mentions: tuple[tuple[int, int], ...],
    begin: int,
    low: int,
    high: int,
) -> tuple[Unit, Candidate]:
    text = unit.text
    path: list[tuple[int, str]] = []
    for line in text[:low].splitlines():
        heading = _MARKDOWN.match(line)
        if heading:
            level = len(heading[1])
            path = [item for item in path if item[0] < level] + [(level, heading[2])]
    headings = [unit.passage.heading, *(title for _, title in path)]
    governing = text[begin : text.find("\n", begin) % (len(text) + 1)].strip()
    if begin < low and governing and not _MARKDOWN.match(governing) and len(governing) <= 120:
        headings.append(governing)
    before = text[:low].rstrip()
    introduction = before[before.rfind("\n\n") + 1 :].strip()
    scope = (
        ((unit.start + before.rfind(introduction), unit.start + len(before)),)
        if before.endswith(":") and len(introduction) <= 600
        else ()
    )

    def shift(spans: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
        return tuple((a - low, b - low) for a, b in spans)

    local = replace(candidate, mention=shift(mentions)[0], mentions=shift(mentions))
    return (
        replace(
            unit,
            start=unit.start + low,
            end=unit.start + high,
            headings=tuple(headings),
            candidates=tuple(
                replace(other, mention=shift((other.mention,))[0], mentions=shift(other.mentions))
                for other in unit.candidates
                if low <= other.mention[0] and other.mention[1] <= high
            ),
            scope=scope,
            table_header=None,
            condition_mentions=tuple(
                (identifier, (a - low, b - low))
                for identifier, (a, b) in unit.condition_mentions
                if low <= a and b <= high
            ),
            section=True,
        ),
        local,
    )
