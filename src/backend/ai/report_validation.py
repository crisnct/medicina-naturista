"""Validate the report contract against the exact evidence snapshot."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from backend.core.texts import tr


def partial_notice() -> str:
    return tr("common.partial_report_notice")


Section = Literal["uz_intern", "nutritie", "uz_extern", "alte_recomandari", "atentionari"]
SECTIONS: tuple[Section, ...] = (
    "uz_intern",
    "nutritie",
    "uz_extern",
    "alte_recomandari",
    "atentionari",
)


# Only a malformed item can be dropped without trusting the model less: an invented or missing
# citation says the answer is unreliable, so those still reject the batch.
SALVAGEABLE_WARNINGS = frozenset({"INVALID_ITEM"})


class ReportValidationError(ValueError):
    # What a lenient pass kept of a rejected answer whose only problems are salvageable, so a batch
    # that stays invalid after its retry can still contribute its valid items.
    salvaged: ValidatedReport | None = None

    def __init__(self, code: str, *, warnings: list[ValidationWarning] | None = None) -> None:
        super().__init__(code)
        self.warnings = tuple(warnings or ())


class Recommendation(BaseModel):
    model_config = ConfigDict(strict=True)
    text: str
    evidence_ids: list[str]


class ValidationWarning(BaseModel):
    code: str
    section: Section | None = None
    index: int | None = None
    count: int | None = None


class ValidatedReport(BaseModel):
    sections: dict[Section, list[Recommendation]]
    partial: bool
    validationWarnings: list[ValidationWarning]

    def section_payload(self) -> dict[str, list[dict[str, Any]]]:
        return {key: [item.model_dump() for item in items] for key, items in self.sections.items()}


NUTRITION_FIELDS = {
    "retete": "RETETA",
    "recomandate": "RECOMANDAT",
    "nerecomandate": "NERECOMANDAT",
    "interzise": "INTERZIS",
    "alte": "ALTE",
}

# The model reads and writes English keys (the system prompts and the schema are in English); the
# rest of the application, the stored reports and the PDF keep the internal names.
MODEL_SECTION_KEYS: dict[str, Section] = {
    "internal_use": "uz_intern",
    "nutrition": "nutritie",
    "external_use": "uz_extern",
    "other_recommendations": "alte_recomandari",
    "warnings": "atentionari",
}
MODEL_NUTRITION_KEYS = {
    "recipes": "retete",
    "recommended_foods": "recomandate",
    "not_recommended_foods": "nerecomandate",
    "forbidden_foods": "interzise",
    "other": "alte",
}
_SECTION_MODEL_KEYS = {internal: model for model, internal in MODEL_SECTION_KEYS.items()}
_NUTRITION_MODEL_KEYS = {internal: model for model, internal in MODEL_NUTRITION_KEYS.items()}


# A model answer with the internal keys, ready for validate_report; unknown keys are kept, so the
# validation still reports them.
def from_model_keys(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    report = {MODEL_SECTION_KEYS.get(key, key): items for key, items in value.items()}
    nutrition = report.get("nutritie")
    if isinstance(nutrition, dict):
        report["nutritie"] = {
            MODEL_NUTRITION_KEYS.get(key, key): items for key, items in nutrition.items()
        }
    return report


# Constrain structure and batch-local citations before generation, then validate again locally.
# The schema uses the model's English keys (MODEL_SECTION_KEYS, MODEL_NUTRITION_KEYS).
def report_response_schema(evidence: dict) -> dict[str, Any]:
    def recommendation(min_ids: int) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["text", "evidence_ids"],
            "properties": {
                "text": {"type": "string", "minLength": 1},
                "evidence_ids": {
                    "type": "array",
                    "minItems": min_ids,
                    "items": {"type": "string", "enum": list(evidence)},
                },
            },
        }

    properties: dict[str, Any] = {
        _SECTION_MODEL_KEYS[section]: {"type": "array", "items": recommendation(1)}
        for section in SECTIONS
        if section != "nutritie"
    }
    properties[_SECTION_MODEL_KEYS["nutritie"]] = {
        "type": "object",
        "additionalProperties": False,
        "required": [_NUTRITION_MODEL_KEYS[field] for field in NUTRITION_FIELDS],
        "properties": {
            _NUTRITION_MODEL_KEYS["retete"]: {
                "type": "array",
                "items": {
                    "anyOf": [
                        {"type": "string", "minLength": 1},
                        recommendation(0),
                    ]
                },
            },
            **{
                _NUTRITION_MODEL_KEYS[field]: {"type": "string"}
                for field in NUTRITION_FIELDS
                if field != "retete"
            },
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [_SECTION_MODEL_KEYS[section] for section in SECTIONS],
        "properties": properties,
    }


# Empty nutrition placeholders may contain whitespace, ASCII dashes or bullets.
def normalize_nutrition(value: dict) -> list[tuple[Any, str]]:
    """Accepted scalar/list forms; retain malformed items for validation."""
    items = []
    for field, prefix in NUTRITION_FIELDS.items():
        raw = value.get(field, [])
        if raw is None:
            continue
        for item in raw if isinstance(raw, list) else [raw]:
            if isinstance(item, str):
                if not item.strip().strip(" -•\r\n\t"):
                    continue
                item = {"text": item, "evidence_ids": []}
            items.append((item, f"[{prefix}]: "))
    return items


def validate_report(
    value: Any, evidence: dict, *, allow_empty: bool = False, strict: bool = False
) -> ValidatedReport:
    if not isinstance(value, dict):
        raise ReportValidationError("REPORT_INVALID")
    sections: dict[Section, list[Recommendation]] = {key: [] for key in SECTIONS}
    warnings: list[ValidationWarning] = []

    def warn(code, section=None, index=None, count=None):
        warnings.append(ValidationWarning(code=code, section=section, index=index, count=count))

    if value.keys() - set(SECTIONS):
        warn("EXTRA_KEYS", count=len(value.keys() - set(SECTIONS)))
    for section in SECTIONS:
        if section not in value:
            warn("MISSING_SECTION", section)
            continue
        items = value[section]
        structured = section == "nutritie" and isinstance(items, dict)
        if structured:
            if items.keys() - NUTRITION_FIELDS.keys():
                warn("EXTRA_KEYS", section, count=len(items.keys() - NUTRITION_FIELDS.keys()))
            if strict and NUTRITION_FIELDS.keys() - items.keys():
                warn("MISSING_NUTRITION_FIELD", section)
            items = normalize_nutrition(items)
        elif isinstance(items, list):
            items = [(item, "") for item in items]
        else:
            warn("INVALID_SECTION", section)
            continue
        for index, (item, prefix) in enumerate(items):
            if not isinstance(item, dict):
                warn("INVALID_ITEM", section, index)
                continue
            if item.keys() - {"text", "evidence_ids"}:
                warn("EXTRA_KEYS", section, index)
            text, ids = item.get("text"), item.get("evidence_ids", [])
            if (
                not isinstance(text, str)
                or not text.strip(" -•\r\n\t")
                or not isinstance(ids, list)
                or any(type(token) is not str for token in ids)
            ):
                warn("INVALID_ITEM", section, index)
                continue
            if any(token not in evidence for token in ids):
                warn("UNKNOWN_EVIDENCE", section, index)
                continue
            if not ids and section != "nutritie":
                warn("MISSING_EVIDENCE", section, index)
                continue
            text = "\n".join(
                line.strip() for line in text.replace("\r\n", "\n").split("\n") if line.strip()
            )
            sections[section].append(
                Recommendation(text=prefix + text, evidence_ids=list(dict.fromkeys(ids)))
            )
    if strict and warnings:
        raise ReportValidationError("REPORT_INVALID", warnings=warnings)
    if not allow_empty and not any(sections.values()):
        raise ReportValidationError("REPORT_EMPTY", warnings=warnings)
    return ValidatedReport(sections=sections, partial=bool(warnings), validationWarnings=warnings)
