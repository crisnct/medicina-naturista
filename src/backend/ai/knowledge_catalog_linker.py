"""Linking the names level 3's model writes to the catalog's products and conditions (CatalogLinker):
Romanian inflected forms, acronyms, states and the names shared by several catalog entries.

Pure functions; no file or database is read."""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from backend.ai.herb_index_catalog import HERB_TOKENS, normalize_herb_name
from backend.ai.knowledge_facts import longer_form, name_words, split_name


@dataclass(frozen=True)
class CatalogEntry:
    """One catalog row: the name its key uses, the English name, the Latin name (herbs) and every
    other name it is known by (Latin synonyms, regional and English aliases, condition synonyms)."""

    name: str
    en: str | None = None
    latin: str | None = None
    aliases: tuple[str, ...] = ()
    # The herb's catalog category ("vitamine", "plante medicinale", ...); None for a condition.
    category: str | None = None


# States of a person, not products: a product alias spelled so names the state in a text ("sarcina"
# was a regional alias of sulfina, which made sulfina the most contraindicated product, plan 3.3).
STATE_NAMES = frozenset(
    {"sarcina", "graviditate", "alaptare", "lactatie", "pregnancy", "breastfeeding", "lactation"}
)


# A one-word catalog name in capitals, or of at most 4 characters with a capital ("PE", "Hpv",
# "MSM"), is an acronym: a text holds it only written so, never as the common word ("pe" = "on").
def _acronym(term: str) -> bool:
    stripped = term.strip()
    return " " not in stripped and (
        stripped.isupper() or (len(stripped) <= 4 and any(char.isupper() for char in stripped))
    )


# Romanian definite-article and plural endings a name may carry and the catalog's does not
# ("ardeiul iute" -> "ardei iute"), each with the shortest stem it may leave.
_RO_ENDINGS: tuple[tuple[str, int], ...] = (
    ("ile", 3),
    ("ul", 3),
    ("le", 3),
    ("ua", 4),
    ("ii", 4),
    ("a", 4),
)


# Words left as written: "parul" is mostly the hair, "par" the pear.
_KEPT_ENDINGS = frozenset({"parul"})
# A longer name is not tried without its endings.
MAX_INFLECTED_WORDS = 5
# A word in the names of at least this many products ("ulei", "vitamina", "acid") does not say which
# product a text means.
GENERIC_WORD_PRODUCTS = 3


def _ro_forms(word: str) -> set[str]:
    forms = {word}
    if word in _KEPT_ENDINGS:
        return forms
    for ending, shortest in _RO_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= shortest:
            forms.add(word[: -len(ending)])
    # "ardeii" is "ardei" with the article, not "arde".
    if word.endswith("ii") and len(word) > 4:
        forms.add(word[:-1])
    return forms


@dataclass(frozen=True)
class CatalogLinker:
    """Normalized catalog names (herbs with Latin names and aliases, conditions with synonyms) to
    entity keys (`herb:<name>`, `condition:<canonical name>`). A canonical name wins over other
    entities' aliases ("musetel" is one herb's name and another's regional alias); any other shared
    name links to none. A Latin genus links only when a single herb has it. A herb's other name that
    is a condition's name or synonym, or a state (STATE_NAMES), is dropped: it names the condition or
    the state in a text, not the product. `display` holds the name the model is asked to use, per
    language."""

    terms: Mapping[str, str]
    display: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # Normalized one-word term -> the acronyms spelling it, found in a text only as written.
    acronyms: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Words in the longest term: the widest window names_in tries.
    longest: int = 1
    # Herb key -> catalog category.
    categories: Mapping[str, str] = field(default_factory=dict)
    # The herbs' other names dropped as a condition's or a state's name: "herb:<name>: <alias>".
    dropped: tuple[str, ...] = ()
    # Key -> every normalized term that links to it (its names in all languages, aliases, synonyms).
    names: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Words in the names of GENERIC_WORD_PRODUCTS products or more.
    generic: frozenset[str] = frozenset()

    @classmethod
    def build(
        cls, herbs: Iterable[CatalogEntry], conditions: Iterable[CatalogEntry]
    ) -> CatalogLinker:
        # owners[term] = (keys owning it as canonical name, keys owning it as an alias)
        owners: dict[str, tuple[set[str], set[str]]] = {}
        display: dict[str, dict[str, str]] = {}
        acronyms: dict[str, set[str]] = {}
        genera: dict[str, set[str]] = {}
        categories: dict[str, str] = {}
        dropped: list[str] = []
        conditions = list(conditions)
        reserved = {normalize_herb_name(name) for name in STATE_NAMES} | {
            normalize_herb_name(name)
            for entry in conditions
            for name in (entry.name, entry.en, entry.latin, *entry.aliases)
            if name
        }
        for prefix, entries in (("herb", herbs), ("condition", conditions)):
            for entry in entries:
                key = f"{prefix}:{entry.name}"
                display[key] = {"ro": entry.name, "en": entry.en or entry.latin or entry.name}
                if entry.category:
                    categories[key] = entry.category
                others = [name for name in (entry.en, entry.latin, *entry.aliases) if name]
                for tier, term in [(0, entry.name), *((1, name) for name in others)]:
                    normalized = normalize_herb_name(term)
                    if not normalized:
                        continue
                    if prefix == "herb" and tier == 1 and normalized in reserved:
                        dropped.append(f"{key}: {term}")
                        continue
                    owners.setdefault(normalized, (set(), set()))[tier].add(key)
                    if _acronym(term):
                        acronyms.setdefault(normalized, set()).add(term.strip())
                latin_words = normalize_herb_name(entry.latin or "").split()
                if len(latin_words) > 1:
                    genera.setdefault(latin_words[0], set()).add(key)
        terms = {}
        for term, (canonical, aliases) in owners.items():
            keys = canonical or aliases
            if len(keys) == 1:
                terms[term] = next(iter(keys))
        for genus, keys in genera.items():
            if len(keys) == 1 and genus not in owners:
                terms[genus] = next(iter(keys))
        names: dict[str, list[str]] = {}
        holders: dict[str, set[str]] = {}
        for term, key in terms.items():
            names.setdefault(key, []).append(term)
            if key.startswith("herb:"):
                for word in term.split():
                    holders.setdefault(word, set()).add(key)
        return cls(
            terms,
            display,
            {term: tuple(sorted(spelled)) for term, spelled in acronyms.items() if term in terms},
            max((term.count(" ") + 1 for term in terms), default=1),
            categories,
            tuple(sorted(set(dropped))),
            {key: tuple(sorted(found)) for key, found in names.items()},
            frozenset(word for word, keys in holders.items() if len(keys) >= GENERIC_WORD_PRODUCTS),
        )

    # Every catalog name of a key (none for None or an unknown key).
    def names_of(self, key: str | None) -> tuple[str, ...]:
        return self.names.get(key, ()) if key else ()

    # The name the model is asked to use for a key in this language (its catalog name otherwise).
    def display_name(self, key: str, language: str) -> str:
        return self.display.get(key, {}).get(language) or key.split(":", 1)[1]

    # The key of a name, else of the name without its plant part and preparation form.
    def link_exact(self, name: str, language: str = "ro") -> str | None:
        key = self.terms.get(normalize_herb_name(name))
        if key is None:
            rest, _ = split_name(name, language)
            key = self.terms.get(rest)
        return key

    # The exact key, else the single key the name gets once its words drop a Romanian article or
    # plural ending.
    def link(self, name: str, language: str = "ro") -> str | None:
        return self.link_exact(name, language) or self._inflected(name, language)

    def _inflected(self, name: str, language: str) -> str | None:
        if language != "ro":
            return None
        keys: set[str] = set()
        for variant in {normalize_herb_name(name), split_name(name, language)[0]}:
            words = variant.split()
            if not 0 < len(words) <= MAX_INFLECTED_WORDS:
                continue
            for forms in itertools.product(*map(_ro_forms, words)):
                term = " ".join(forms)
                if term in self.terms and term not in self.acronyms:
                    keys.add(self.terms[term])
        return keys.pop() if len(keys) == 1 else None

    # The single product named in `quote` whose names hold every word of an unlinked subject, one of
    # them telling products apart ("astragalus" where the text says "astragal").
    def named_product(self, subject: str, quote: str, language: str = "ro") -> str | None:
        words = name_words(split_name(subject, language)[0])
        if not any(word not in self.generic for word in words):
            return None
        found = []
        for key in self.terms_in(quote):
            if not key.startswith("herb:"):
                continue
            known = {part for term in self.names_of(key) for part in term.split()}
            if all(any(longer_form(word, part) for part in known) for word in words):
                found.append(key)
        return found[0] if len(found) == 1 else None

    # The catalog names in `text` (the section path and one window) in order of first appearance,
    # each as the language's display name, followed by the form found in the text when that differs
    # ("levantica (in the text: lavandula)"). Longest match first; acronyms only as written.
    def names_in(self, text: str, language: str) -> list[str]:
        names = []
        for key, term in self.terms_in(text).items():
            shown = self.display_name(key, language)
            names.append(
                shown if normalize_herb_name(shown) == term else f"{shown} (in the text: {term})"
            )
        return names

    # The keys of the catalog names in `text`, in order of first appearance, each with the
    # normalized form found; same matching as names_in.
    def terms_in(self, text: str) -> dict[str, str]:
        pairs = [(token, normalize_herb_name(token)) for token in HERB_TOKENS.findall(text)]
        written = [token for token, word in pairs if word]
        words = [word for _, word in pairs if word]
        found: dict[str, str] = {}
        index = 0
        while index < len(words):
            size = min(self.longest, len(words) - index)
            while size > 0:
                term = " ".join(words[index : index + size])
                key = self.terms.get(term)
                spelled = self.acronyms.get(term) if size == 1 else None
                if key is not None and (
                    not spelled
                    or any(written[index] in (acronym, acronym.upper()) for acronym in spelled)
                ):
                    found.setdefault(key, term)
                    break
                size -= 1
            index += max(size, 1)
        return found
