"""ClinicalTrials.gov's API v2: the trials of a product for a condition that have evidence, posted
results or an article that reports them.

Only the query (product and condition names) leaves the machine, in the address of a GET: the
registry offers nothing else. No key and no cookie, and nothing logged names what was searched.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.integrations.rate_limit import Checkpoint, RateLimiter, hide_address, request_bytes

BASE_URL = "https://clinicaltrials.gov/api/v2"
# A generic client name; nothing about who we are.
USER_AGENT = "study-lookup/1.0"
# The registry publishes no limit; others report about 50 requests a minute or 3 a second.
REQUESTS_PER_SECOND = 1
TIMEOUT_SECONDS = 60.0
PAGE_SIZE = 1000
# A study's results as text, so that it fits the judging model's context beside the prompt.
MAX_RESULTS_CHARS = 30_000
MAX_DESCRIPTION_CHARS = 500
# The registry's own filter: posted results, or a reference the sponsor declared as the results or
# the registry linked by the study's number. BACKGROUND references are the protocol's bibliography.
_HAS_EVIDENCE = "AREA[HasResults]true OR AREA[ReferenceType]RESULT OR AREA[ReferenceType]DERIVED"
_RESULT_TYPES = ("RESULT", "DERIVED")
_OUTCOME_ORDER = ("PRIMARY", "SECONDARY")
_FIELDS = ",".join(
    "NCTId BriefTitle LeadSponsorName StartDate PrimaryCompletionDate OverallStatus StudyType "
    "Phase DesignAllocation DesignMasking EnrollmentCount Condition ArmsInterventionsModule "
    "HasResults OutcomeMeasuresModule ReferencesModule LastUpdatePostDate".split()
)

_limiter = RateLimiter()


class ClinicalTrialsError(Exception):
    pass


@dataclass(frozen=True)
class ClinicalTrial:
    nct_id: str
    title: str
    sponsor: str
    # Of the primary completion, else of the start.
    year: str
    # The posted results as text; None without them.
    body: str | None
    # The PubMed IDs of the articles with its results, the sponsor's own first.
    result_pmids: tuple[str, ...]
    last_update: date | None


def _dict(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _dicts(value: object) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _strings(value: object) -> list[str]:
    return [_text(item) for item in value if _text(item)] if isinstance(value, list) else []


def _text(value: object) -> str:
    return " ".join(str("" if value is None else value).split())


# An enumeration of the registry ("NON_RANDOMIZED") as words.
def _words(value: object) -> str:
    return _text(value).replace("_", " ").lower()


def _short(value: object) -> str:
    text = _text(value)
    return text if len(text) <= MAX_DESCRIPTION_CHARS else text[:MAX_DESCRIPTION_CHARS] + "..."


def _summary(protocol: Mapping[str, Any]) -> str:
    design = _dict(protocol.get("designModule"))
    info = _dict(design.get("designInfo"))
    arms = _dict(protocol.get("armsInterventionsModule"))
    enrolled = _text(_dict(design.get("enrollmentInfo")).get("count"))
    facts = [
        _words(design.get("studyType")),
        ", ".join(_words(phase) for phase in _strings(design.get("phases"))),
        f"allocation {_words(info.get('allocation'))}" if info.get("allocation") else "",
        f"masking {_words(_dict(info.get('maskingInfo')).get('masking'))}"
        if _dict(info.get("maskingInfo")).get("masking")
        else "",
        f"{enrolled} participants" if enrolled else "",
        _words(_dict(protocol.get("statusModule")).get("overallStatus")),
    ]
    conditions = _strings(_dict(protocol.get("conditionsModule")).get("conditions"))
    lines = [
        f"Study: {_text(_dict(protocol.get('identificationModule')).get('briefTitle'))}",
        f"Conditions: {'; '.join(conditions)}",
        f"Design: {'; '.join(fact for fact in facts if fact)}",
        "Arms:",
    ]
    for arm in _dicts(arms.get("armGroups")):
        given = ", ".join(_strings(arm.get("interventionNames")))
        lines.append(
            f"- {_text(arm.get('label'))} ({_words(arm.get('type'))}): "
            f"{_short(arm.get('description'))} [{given}]"
        )
    lines.append("Interventions:")
    for item in _dicts(arms.get("interventions")):
        other = ", ".join(_strings(item.get("otherNames")))
        lines.append(
            f"- {_text(item.get('name'))}{f' (also: {other})' if other else ''}: "
            f"{_short(item.get('description'))}"
        )
    return "\n".join(lines)


# Participants per group, from a measure's or a class's denominators.
def _counts(denoms: object) -> dict[str, str]:
    first = _dicts(denoms)[:1]
    return {
        _text(count.get("groupId")): _text(count.get("value"))
        for denom in first
        for count in _dicts(denom.get("counts"))
    }


def _value(measurement: Mapping[str, Any]) -> str:
    value = _text(measurement.get("value"))
    if spread := _text(measurement.get("spread")):
        value += f" ({spread})"
    low, high = _text(measurement.get("lowerLimit")), _text(measurement.get("upperLimit"))
    if low or high:
        value += f" [{low} to {high}]"
    return value


def _analysis(analysis: Mapping[str, Any], groups: Mapping[str, str]) -> str:
    compared = " vs ".join(groups.get(group, group) for group in _strings(analysis.get("groupIds")))
    parts = []
    if value := _text(analysis.get("pValue")):
        parts.append(f"p = {value}")
    if method := _text(analysis.get("statisticalMethod")):
        parts.append(f"method {method}")
    if estimate := _text(analysis.get("paramValue")):
        parts.append(f"{_text(analysis.get('paramType'))} {estimate}")
    low, high = _text(analysis.get("ciLowerLimit")), _text(analysis.get("ciUpperLimit"))
    if low or high:
        parts.append(f"{_text(analysis.get('ciPctValue'))}% CI {low} to {high}")
    if kind := _words(analysis.get("nonInferiorityType")):
        parts.append(f"{kind} test")
    if comment := _short(analysis.get("statisticalComment")):
        parts.append(comment)
    return f"Analysis of {compared}: {'; '.join(parts)}" if parts else ""


# One outcome with its numbers, "" when none were posted.
def _outcome(measure: Mapping[str, Any]) -> str:
    groups = {
        _text(group.get("id")): _text(group.get("title")) for group in _dicts(measure.get("groups"))
    }
    values = []
    for group_class in _dicts(measure.get("classes")):
        counts = _counts(group_class.get("denoms"))
        for category in _dicts(group_class.get("categories")):
            row = []
            for measurement in _dicts(category.get("measurements")):
                if not _text(measurement.get("value")):
                    continue
                ident = _text(measurement.get("groupId"))
                count = f" (n={counts[ident]})" if ident in counts else ""
                row.append(f"{groups.get(ident, ident)}{count}: {_value(measurement)}")
            if row:
                titles = (_text(group_class.get("title")), _text(category.get("title")))
                label = " / ".join(title for title in titles if title)
                values.append(f"- {f'[{label}] ' if label else ''}{'; '.join(row)}")
    if not values:
        return ""
    counts = _counts(measure.get("denoms"))
    lines = [f"{_words(measure.get('type')).capitalize()} outcome: {_text(measure.get('title'))}"]
    if description := _short(measure.get("description")):
        lines.append(description)
    kind = _words(measure.get("paramType"))
    if spread := _text(measure.get("dispersionType")):
        kind += f" ({spread})"
    lines.append(f"Time frame: {_text(measure.get('timeFrame'))}")
    lines.append(f"Measure: {kind}; unit: {_text(measure.get('unitOfMeasure'))}")
    lines.append("Groups:")
    for group in _dicts(measure.get("groups")):
        ident = _text(group.get("id"))
        count = f" (n={counts[ident]})" if ident in counts else ""
        lines.append(f"- {_text(group.get('title'))}{count}: {_short(group.get('description'))}")
    lines.append("Values:")
    lines.extend(values)
    lines.extend(
        line for item in _dicts(measure.get("analyses")) if (line := _analysis(item, groups))
    )
    return "\n".join(lines)


def results_text(study: Mapping[str, Any], max_chars: int) -> str:
    """The protocol in short and every posted outcome with its numbers, the primary ones first;
    whole outcomes only, while they fit. "" without any posted number."""
    module = _dict(_dict(study.get("resultsSection")).get("outcomeMeasuresModule"))

    def place(measure: Mapping[str, Any]) -> int:
        kind = _text(measure.get("type"))
        return _OUTCOME_ORDER.index(kind) if kind in _OUTCOME_ORDER else len(_OUTCOME_ORDER)

    measures = sorted(_dicts(module.get("outcomeMeasures")), key=place)
    blocks = [block for measure in measures if (block := _outcome(measure))]
    if not blocks:
        return ""
    text = _summary(_dict(study.get("protocolSection")))
    for index, block in enumerate(blocks):
        if len(text) + 2 + len(block) > max_chars:
            # The first outcome is cut rather than lost.
            if index == 0:
                text = f"{text}\n\n{block}"
            break
        text = f"{text}\n\n{block}"
    return text[:max_chars]


# None for a study without evidence: no posted number and no article with its results.
def _trial(study: Mapping[str, Any]) -> ClinicalTrial | None:
    protocol = _dict(study.get("protocolSection"))
    identification = _dict(protocol.get("identificationModule"))
    nct_id = _text(identification.get("nctId"))
    if not re.fullmatch(r"NCT\d{8}", nct_id):
        return None
    references = _dicts(_dict(protocol.get("referencesModule")).get("references"))
    pmids = dict.fromkeys(
        pmid
        for kind in _RESULT_TYPES
        for reference in references
        if reference.get("type") == kind
        and re.fullmatch(r"\d+", pmid := _text(reference.get("pmid")))
    )
    body = results_text(study, MAX_RESULTS_CHARS) or None
    if body is None and not pmids:
        return None
    status = _dict(protocol.get("statusModule"))
    year = ""
    for field in ("primaryCompletionDateStruct", "startDateStruct"):
        year = _text(_dict(status.get(field)).get("date"))[:4]
        if year:
            break
    try:
        updated = date.fromisoformat(
            _text(_dict(status.get("lastUpdatePostDateStruct")).get("date"))
        )
    except ValueError:
        updated = None
    sponsor = _dict(_dict(protocol.get("sponsorCollaboratorsModule")).get("leadSponsor"))
    return ClinicalTrial(
        nct_id=nct_id,
        title=_text(identification.get("briefTitle")),
        sponsor=_text(sponsor.get("name")),
        year=year,
        body=body,
        result_pmids=tuple(pmids),
        last_update=updated,
    )


class ClinicalTrialsClient:
    def __init__(self, *, http: httpx.Client | None = None) -> None:
        hide_address(BASE_URL)
        # The registry sets a cookie for a year; a jar that refuses every cookie keeps the
        # requests unlinkable.
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=10.0),
            headers={"User-Agent": USER_AGENT},
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        )

    def close(self) -> None:
        self.http.close()

    # How many trials with evidence the registry finds (countTotal) and the NCT number and title of
    # the first `limit`, most relevant first; the same filter as `search`, without reading the results.
    def lookup(
        self, intervention: str, condition: str, limit: int, checkpoint: Checkpoint
    ) -> tuple[int, list[tuple[str, str]]]:
        params = {
            "query.intr": intervention,
            "query.cond": condition,
            "filter.advanced": _HAS_EVIDENCE,
            "sort": "@relevance",
            "pageSize": max(1, min(limit, PAGE_SIZE)),
            "countTotal": "true",
            "fields": "NCTId,BriefTitle",
        }
        url = f"{BASE_URL}/studies?{urlencode(params)}"
        content = request_bytes(
            lambda: self.http.get(url),
            limiter=_limiter,
            rate=REQUESTS_PER_SECOND,
            checkpoint=checkpoint,
            error=ClinicalTrialsError,
            source="clinicaltrials",
        )
        if content is None:
            raise ClinicalTrialsError("http_404")
        try:
            payload = json.loads(content)
            total = int(payload["totalCount"])
            studies = _dicts(payload["studies"])
        except (ValueError, KeyError, TypeError):
            raise ClinicalTrialsError("invalid_response") from None
        if total < 0:
            raise ClinicalTrialsError("invalid_response")
        found = []
        for study in studies:
            identification = _dict(_dict(study.get("protocolSection")).get("identificationModule"))
            nct_id = _text(identification.get("nctId"))
            if re.fullmatch(r"NCT\d{8}", nct_id):
                found.append((nct_id, _text(identification.get("briefTitle"))))
        return total, found[:limit]

    # The trials with evidence that a query finds, most relevant first, up to `limit` (0: all).
    # `intervention` and `condition` are the registry's two search fields.
    def search(
        self, intervention: str, condition: str, limit: int, checkpoint: Checkpoint
    ) -> list[ClinicalTrial]:
        params = {
            "query.intr": intervention,
            "query.cond": condition,
            "filter.advanced": _HAS_EVIDENCE,
            "sort": "@relevance",
            "pageSize": min(limit, PAGE_SIZE) if limit else PAGE_SIZE,
            "fields": _FIELDS,
        }
        trials: dict[str, ClinicalTrial] = {}
        token = ""
        while True:
            query = {**params, "pageToken": token} if token else params
            url = f"{BASE_URL}/studies?{urlencode(query)}"
            content = request_bytes(
                lambda: self.http.get(url),
                limiter=_limiter,
                rate=REQUESTS_PER_SECOND,
                checkpoint=checkpoint,
                error=ClinicalTrialsError,
                source="clinicaltrials",
            )
            if content is None:
                raise ClinicalTrialsError("http_404")
            try:
                payload = json.loads(content)
                studies = payload["studies"]
                if not isinstance(studies, list):
                    raise TypeError
                for study in _dicts(studies):
                    if (trial := _trial(study)) is not None:
                        trials.setdefault(trial.nct_id, trial)
            except (ValueError, KeyError, TypeError):
                raise ClinicalTrialsError("invalid_response") from None
            if limit and len(trials) >= limit:
                return list(trials.values())[:limit]
            following = _text(payload.get("nextPageToken"))
            if not studies or not following or following == token:
                return list(trials.values())
            token = following
