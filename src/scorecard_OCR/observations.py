"""Auditable OCR observations for UFC scorecard parsing.

OCR output is evidence, not ground truth. This module normalizes names and
dates for review, preserves raw OCR text and token confidence evidence, and
records explicit check outcomes and a record state. Parsing never raises for a
bad scorecard; failures stay reviewable as quarantined observations.
"""

from __future__ import annotations

import datetime
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Optional

from .config import MIN_TOKEN_CONFIDENCE, PARSER_VERSION

CheckSeverity = Literal["hard", "warning"]
CheckResult = Literal["pass", "fail", "not_checked"]
RecordState = Literal["valid", "warning", "quarantined"]

SEVERITY_HARD: CheckSeverity = "hard"
SEVERITY_WARNING: CheckSeverity = "warning"
RESULT_PASS: CheckResult = "pass"
RESULT_FAIL: CheckResult = "fail"
RESULT_NOT_CHECKED: CheckResult = "not_checked"
STATE_VALID: RecordState = "valid"
STATE_WARNING: RecordState = "warning"
STATE_QUARANTINED: RecordState = "quarantined"

REASON_EVIDENCE_UNAVAILABLE = "evidence_unavailable"

MIN_JUDGE_SCORE = 0
MAX_JUDGE_SCORE = 50

CHECK_PARSE_COMPLETED = "OCR_PARSE_COMPLETED"
CHECK_RED_NAME_REQUIRED = "OCR_RED_NAME_REQUIRED"
CHECK_BLUE_NAME_REQUIRED = "OCR_BLUE_NAME_REQUIRED"
CHECK_DATE_REQUIRED = "OCR_DATE_REQUIRED"
CHECK_DATE_VALID = "OCR_DATE_VALID"
CHECK_RED_JUDGE_TOTALS_REQUIRED = "OCR_RED_JUDGE_TOTALS_REQUIRED"
CHECK_BLUE_JUDGE_TOTALS_REQUIRED = "OCR_BLUE_JUDGE_TOTALS_REQUIRED"
CHECK_JUDGE_COUNT_EQUAL = "OCR_JUDGE_COUNT_EQUAL"
CHECK_JUDGE_SCORES_PARSEABLE = "OCR_JUDGE_SCORES_PARSEABLE"
CHECK_JUDGE_SCORES_IN_RANGE = "OCR_JUDGE_SCORES_IN_RANGE"
CHECK_TOKEN_CONFIDENCE = "OCR_TOKEN_CONFIDENCE"

OCR_CHECK_CODES: tuple[str, ...] = (
    CHECK_PARSE_COMPLETED,
    CHECK_RED_NAME_REQUIRED,
    CHECK_BLUE_NAME_REQUIRED,
    CHECK_DATE_REQUIRED,
    CHECK_DATE_VALID,
    CHECK_RED_JUDGE_TOTALS_REQUIRED,
    CHECK_BLUE_JUDGE_TOTALS_REQUIRED,
    CHECK_JUDGE_COUNT_EQUAL,
    CHECK_JUDGE_SCORES_PARSEABLE,
    CHECK_JUDGE_SCORES_IN_RANGE,
    CHECK_TOKEN_CONFIDENCE,
)
OCR_CHECK_SEVERITIES: dict[str, CheckSeverity] = {
    code: SEVERITY_HARD for code in OCR_CHECK_CODES
}

_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_SCORE_RE = re.compile(r"^(0|[1-9][0-9]*)$")
_LEGACY_DATE_RE = re.compile(r"(\d+\/\d+\/\d+)")


@dataclass(frozen=True)
class OcrToken:
    """One raw OCR token with its engine confidence when available."""

    text: str
    confidence: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "confidence": self.confidence}


@dataclass(frozen=True)
class CheckOutcome:
    """Result of one stable, named validation check."""

    code: str
    severity: CheckSeverity
    result: CheckResult
    reason: Optional[str] = None
    detail: str = ""

    def __post_init__(self) -> None:
        if self.severity not in ("hard", "warning"):
            raise ValueError(f"Unsupported severity: {self.severity!r}")
        if self.result not in ("pass", "fail", "not_checked"):
            raise ValueError(f"Unsupported check result: {self.result!r}")
        if self.result == RESULT_NOT_CHECKED and not self.reason:
            raise ValueError(f"Check {self.code!r} with result=not_checked requires a reason")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "result": self.result,
            "detail": self.detail,
        }
        if self.result == RESULT_NOT_CHECKED:
            payload["reason"] = self.reason
        return payload


@dataclass(frozen=True)
class ScorecardObservation:
    """Scorecard OCR observation with provenance, evidence, and quality state."""

    image_path: str
    parser_version: str
    red_fighter_name: Optional[str]
    blue_fighter_name: Optional[str]
    date: Optional[str]
    raw_red_fighter_name: Optional[str]
    raw_blue_fighter_name: Optional[str]
    raw_date: Optional[str]
    red_judge_totals: tuple[str, ...]
    blue_judge_totals: tuple[str, ...]
    evidence: tuple[OcrToken, ...]
    checks: tuple[CheckOutcome, ...]
    record_state: RecordState
    parse_error: Optional[str] = None
    ocr_engine: str = "paddleocr"

    @property
    def review_required(self) -> bool:
        """Return True when the observation is not trusted analytical input."""

        return self.record_state != STATE_VALID

    @property
    def failed_checks(self) -> tuple[CheckOutcome, ...]:
        return tuple(check for check in self.checks if check.result == RESULT_FAIL)

    @property
    def failed_check_codes(self) -> tuple[str, ...]:
        return tuple(check.code for check in self.failed_checks)

    @property
    def review_reasons(self) -> tuple[CheckOutcome, ...]:
        """Checks requiring review: failed checks and material not_checked checks."""

        return tuple(check for check in self.checks if check.result != RESULT_PASS)

    @property
    def red_judge_scores(self) -> Optional[tuple[int, ...]]:
        """Parsed red totals, or None when any raw total is not parseable."""

        return _parse_score_vector(self.red_judge_totals)

    @property
    def blue_judge_scores(self) -> Optional[tuple[int, ...]]:
        """Parsed blue totals, or None when any raw total is not parseable."""

        return _parse_score_vector(self.blue_judge_totals)

    def get_check(self, code: str) -> Optional[CheckOutcome]:
        for check in self.checks:
            if check.code == code:
                return check
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_path": self.image_path,
            "ocr_engine": self.ocr_engine,
            "parser_version": self.parser_version,
            "raw": {
                "red_fighter_name": self.raw_red_fighter_name,
                "blue_fighter_name": self.raw_blue_fighter_name,
                "date": self.raw_date,
                "red_judge_totals": list(self.red_judge_totals),
                "blue_judge_totals": list(self.blue_judge_totals),
            },
            "normalized": {
                "red_fighter_name": self.red_fighter_name,
                "blue_fighter_name": self.blue_fighter_name,
                "date": self.date,
            },
            "evidence": [token.to_dict() for token in self.evidence],
            "checks": [check.to_dict() for check in self.checks],
            "record_state": self.record_state,
            "review_required": self.review_required,
            "parse_error": self.parse_error,
        }


def normalize_fighter_name(raw_name: Optional[str]) -> Optional[str]:
    """Normalize an OCR fighter name for review and matching."""

    if raw_name is None:
        return None
    normalized = " ".join(raw_name.split())
    if not normalized or normalized == "-":
        return None
    return normalized.upper()


def normalize_scorecard_date(raw_date: Optional[str]) -> Optional[str]:
    """Normalize an MM/DD/YYYY scorecard date into the repository DD/MM/YYYY schema."""

    if raw_date is None:
        return None
    match = _DATE_RE.fullmatch(raw_date.strip())
    if match is None:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        parsed = datetime.date(year, month, day)
    except ValueError:
        return None
    return parsed.strftime("%d/%m/%Y")


def parse_judge_score(raw_score: str) -> Optional[int]:
    """Parse a strict canonical non-negative integer judge total."""

    candidate = raw_score.strip()
    if not _SCORE_RE.fullmatch(candidate):
        return None
    return int(candidate)


def extract_date(text: str) -> Optional[str]:
    """Extract the first numeric date from OCR text using the legacy regex."""

    date_match = _LEGACY_DATE_RE.findall(text)
    return date_match[0] if date_match else None


def is_total_text(text: str) -> bool:
    """Check if OCR text represents 'total' using the legacy fuzzy match."""

    candidate = text.strip().lower()
    return sum(1 for w, t in zip(candidate, "total") if w != t) < 2 and 4 <= len(candidate) <= 5


def derive_record_state(checks: Sequence[CheckOutcome]) -> RecordState:
    """Derive the serialized record state from explicit check outcomes."""

    if any(check.severity == SEVERITY_HARD and check.result == RESULT_FAIL for check in checks):
        return STATE_QUARANTINED
    if any(check.result in (RESULT_FAIL, RESULT_NOT_CHECKED) for check in checks):
        return STATE_WARNING
    return STATE_VALID


def build_observation_from_ocr_result(
    image_path: str,
    raw_result: object,
    *,
    parser_version: str = PARSER_VERSION,
    min_confidence: float = MIN_TOKEN_CONFIDENCE,
    ocr_engine: str = "paddleocr",
) -> ScorecardObservation:
    """Build an auditable observation from deterministic OCR-result evidence."""

    return _build_observation(
        image_path,
        raw_result,
        parser_version=parser_version,
        min_confidence=min_confidence,
        ocr_engine=ocr_engine,
    )


def build_parse_failure_observation(
    image_path: str,
    error_message: str,
    *,
    parser_version: str = PARSER_VERSION,
    ocr_engine: str = "paddleocr",
) -> ScorecardObservation:
    """Build a quarantined observation for an OCR or parse failure."""

    return _build_observation(
        image_path,
        None,
        parser_version=parser_version,
        min_confidence=MIN_TOKEN_CONFIDENCE,
        ocr_engine=ocr_engine,
        parse_error=error_message,
    )


def _parse_score_vector(values: Sequence[str]) -> Optional[tuple[int, ...]]:
    parsed: list[int] = []
    for value in values:
        score = parse_judge_score(value)
        if score is None:
            return None
        parsed.append(score)
    return tuple(parsed)


def _coerce_confidence(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    confidence = float(value)
    if math.isnan(confidence) or math.isinf(confidence):
        return None
    return confidence


def _parse_ocr_item(
    item: object,
    page_index: int,
    item_index: int,
    errors: list[str],
) -> Optional[tuple[str, Optional[float]]]:
    if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) < 2:
        errors.append(f"Malformed OCR item at page {page_index}, index {item_index}.")
        return None
    payload = item[1]
    if isinstance(payload, (str, bytes)) or not isinstance(payload, Sequence) or len(payload) < 1:
        errors.append(f"Malformed OCR text payload at page {page_index}, index {item_index}.")
        return None
    text = payload[0]
    if not isinstance(text, str):
        errors.append(f"Malformed OCR text at page {page_index}, index {item_index}.")
        return None
    confidence = _coerce_confidence(payload[1]) if len(payload) > 1 else None
    return text, confidence


def _extract_raw_pages(
    raw_result: object,
    image_path: str,
) -> tuple[list[list[tuple[str, Optional[float]]]], list[str]]:
    if raw_result is None:
        return [], [f"No OCR results for image: {image_path}"]
    if isinstance(raw_result, (str, bytes)) or not isinstance(raw_result, Iterable):
        return [], [f"Malformed OCR result: expected a sequence of pages, got {type(raw_result).__name__}."]
    try:
        raw_pages = list(raw_result)
    except TypeError:
        return [], [f"Malformed OCR result: expected a sequence of pages, got {type(raw_result).__name__}."]
    if not raw_pages:
        return [], [f"No OCR results for image: {image_path}"]

    errors: list[str] = []
    pages: list[list[tuple[str, Optional[float]]]] = []
    for page_index, page in enumerate(raw_pages):
        if isinstance(page, (str, bytes)) or not isinstance(page, Sequence):
            errors.append(f"Malformed OCR page at index {page_index}: expected a sequence of items.")
            continue
        items: list[tuple[str, Optional[float]]] = []
        for item_index, item in enumerate(page):
            parsed = _parse_ocr_item(item, page_index, item_index, errors)
            if parsed is not None:
                items.append(parsed)
        pages.append(items)

    if not any(pages) and not errors:
        errors.append(f"No OCR results for image: {image_path}")
    return pages, errors


def _pass(code: str, detail: str = "") -> CheckOutcome:
    return CheckOutcome(code=code, severity=SEVERITY_HARD, result=RESULT_PASS, detail=detail)


def _fail(code: str, detail: str = "") -> CheckOutcome:
    return CheckOutcome(code=code, severity=SEVERITY_HARD, result=RESULT_FAIL, detail=detail)


def _not_checked(
    code: str,
    detail: str = "",
    reason: str = REASON_EVIDENCE_UNAVAILABLE,
) -> CheckOutcome:
    return CheckOutcome(
        code=code,
        severity=SEVERITY_HARD,
        result=RESULT_NOT_CHECKED,
        reason=reason,
        detail=detail,
    )


def _required_name_check(
    code: str,
    raw_name: Optional[str],
    normalized_name: Optional[str],
    label: str,
) -> CheckOutcome:
    if normalized_name is not None:
        return _pass(code, f"{label} normalized to {normalized_name!r}.")
    if raw_name is not None:
        return _fail(code, f"{label} contains only a placeholder ({raw_name!r}).")
    return _fail(code, f"{label} was not found in OCR evidence.")


def _evaluate_checks(
    *,
    raw_red_name: Optional[str],
    raw_blue_name: Optional[str],
    raw_date: Optional[str],
    red_fighter_name: Optional[str],
    blue_fighter_name: Optional[str],
    normalized_date: Optional[str],
    red_totals: Sequence[str],
    blue_totals: Sequence[str],
    tokens: Sequence[OcrToken],
    min_confidence: float,
    parse_error: Optional[str],
) -> tuple[CheckOutcome, ...]:
    checks: list[CheckOutcome] = []

    if parse_error:
        checks.append(_fail(CHECK_PARSE_COMPLETED, parse_error))
    else:
        checks.append(_pass(CHECK_PARSE_COMPLETED, f"Parsed {len(tokens)} OCR token(s)."))

    checks.append(
        _required_name_check(CHECK_RED_NAME_REQUIRED, raw_red_name, red_fighter_name, "Red fighter name")
    )
    checks.append(
        _required_name_check(
            CHECK_BLUE_NAME_REQUIRED, raw_blue_name, blue_fighter_name, "Blue fighter name"
        )
    )

    if raw_date is not None:
        checks.append(_pass(CHECK_DATE_REQUIRED, f"Observed raw date {raw_date!r}."))
    else:
        checks.append(_fail(CHECK_DATE_REQUIRED, "Date was not found in OCR evidence."))

    if raw_date is None:
        checks.append(_not_checked(CHECK_DATE_VALID, "No date token was observed."))
    elif normalized_date is not None:
        checks.append(_pass(CHECK_DATE_VALID, f"Date normalized to {normalized_date}."))
    else:
        checks.append(
            _fail(
                CHECK_DATE_VALID,
                f"Date {raw_date!r} is not a valid MM/DD/YYYY calendar date.",
            )
        )

    if red_totals:
        checks.append(
            _pass(CHECK_RED_JUDGE_TOTALS_REQUIRED, f"Observed {len(red_totals)} red judge total(s).")
        )
    else:
        checks.append(_fail(CHECK_RED_JUDGE_TOTALS_REQUIRED, "No red judge totals were observed."))

    if blue_totals:
        checks.append(
            _pass(
                CHECK_BLUE_JUDGE_TOTALS_REQUIRED,
                f"Observed {len(blue_totals)} blue judge total(s).",
            )
        )
    else:
        checks.append(_fail(CHECK_BLUE_JUDGE_TOTALS_REQUIRED, "No blue judge totals were observed."))

    if red_totals or blue_totals:
        if len(red_totals) == len(blue_totals):
            checks.append(
                _pass(
                    CHECK_JUDGE_COUNT_EQUAL,
                    f"Both fighters have {len(red_totals)} judge total(s).",
                )
            )
        else:
            checks.append(
                _fail(
                    CHECK_JUDGE_COUNT_EQUAL,
                    f"Red has {len(red_totals)} judge totals; blue has {len(blue_totals)}; "
                    "refusing to truncate or pad.",
                )
            )
    else:
        checks.append(
            _not_checked(
                CHECK_JUDGE_COUNT_EQUAL,
                "Neither judge-total vector was observed.",
            )
        )

    all_totals = [*red_totals, *blue_totals]
    parsed_entries: list[tuple[str, int]] = []
    unparseable: list[str] = []
    for raw_value in all_totals:
        parsed_value = parse_judge_score(raw_value)
        if parsed_value is None:
            unparseable.append(raw_value)
        else:
            parsed_entries.append((raw_value, parsed_value))

    if not all_totals:
        checks.append(_not_checked(CHECK_JUDGE_SCORES_PARSEABLE, "No judge totals were observed."))
    elif unparseable:
        checks.append(
            _fail(
                CHECK_JUDGE_SCORES_PARSEABLE,
                f"Unparseable judge total(s): {', '.join(repr(value) for value in unparseable)}.",
            )
        )
    else:
        checks.append(
            _pass(
                CHECK_JUDGE_SCORES_PARSEABLE,
                f"Parsed all {len(all_totals)} judge total(s).",
            )
        )

    if not parsed_entries:
        checks.append(
            _not_checked(CHECK_JUDGE_SCORES_IN_RANGE, "No parseable judge totals were available.")
        )
    else:
        out_of_range = [
            (raw_value, score)
            for raw_value, score in parsed_entries
            if not MIN_JUDGE_SCORE <= score <= MAX_JUDGE_SCORE
        ]
        if out_of_range:
            checks.append(
                _fail(
                    CHECK_JUDGE_SCORES_IN_RANGE,
                    f"Judge total(s) outside {MIN_JUDGE_SCORE}..{MAX_JUDGE_SCORE}: "
                    f"{', '.join(repr(raw_value) for raw_value, _ in out_of_range)}.",
                )
            )
        else:
            checks.append(
                _pass(
                    CHECK_JUDGE_SCORES_IN_RANGE,
                    f"All {len(parsed_entries)} parsed judge total(s) are within "
                    f"{MIN_JUDGE_SCORE}..{MAX_JUDGE_SCORE}.",
                )
            )

    confidences: list[float] = []
    for token in tokens:
        if token.confidence is not None:
            confidences.append(token.confidence)
    low_confidences = [confidence for confidence in confidences if confidence < min_confidence]
    missing_confidences = len(tokens) - len(confidences)
    if not confidences:
        checks.append(
            _not_checked(CHECK_TOKEN_CONFIDENCE, "No OCR token confidence values were available.")
        )
    elif low_confidences:
        checks.append(
            _fail(
                CHECK_TOKEN_CONFIDENCE,
                f"{len(low_confidences)} of {len(tokens)} token(s) below minimum confidence "
                f"{min_confidence:.2f} (minimum observed {min(confidences):.3f}).",
            )
        )
    elif missing_confidences:
        checks.append(
            _not_checked(
                CHECK_TOKEN_CONFIDENCE,
                f"Confidence was missing for {missing_confidences} of {len(tokens)} token(s).",
            )
        )
    else:
        checks.append(
            _pass(
                CHECK_TOKEN_CONFIDENCE,
                f"All {len(tokens)} token(s) meet minimum confidence {min_confidence:.2f}.",
            )
        )

    return tuple(checks)


def _build_observation(
    image_path: str,
    raw_result: object,
    *,
    parser_version: str,
    min_confidence: float,
    ocr_engine: str,
    parse_error: Optional[str] = None,
) -> ScorecardObservation:
    if not 0.0 <= min_confidence <= 1.0:
        raise ValueError(f"min_confidence must be between 0 and 1, got {min_confidence!r}")

    pages, extraction_errors = _extract_raw_pages(raw_result, image_path)
    errors: list[str] = []
    if parse_error:
        errors.append(parse_error)
    errors.extend(extraction_errors)

    raw_red_name: Optional[str] = None
    raw_blue_name: Optional[str] = None
    raw_date: Optional[str] = None
    red_totals: list[str] = []
    blue_totals: list[str] = []
    tokens: list[OcrToken] = []

    for page in pages:
        texts = [text for text, _ in page]
        for idx, text in enumerate(texts):
            tokens.append(OcrToken(text=text, confidence=page[idx][1]))
            if text.strip().lower() == "vs.":
                if (
                    raw_red_name is None
                    and raw_blue_name is None
                    and idx > 0
                    and idx + 1 < len(texts)
                ):
                    raw_red_name = texts[idx - 1]
                    raw_blue_name = texts[idx + 1]
            matched_date = extract_date(text)
            if matched_date is not None and raw_date is None:
                raw_date = matched_date
            if is_total_text(text):
                red_value = texts[idx - 1] if idx > 0 else None
                blue_value = texts[idx + 1] if idx + 1 < len(texts) else None
                if red_value is not None and red_value.strip().lower() != "total":
                    red_totals.append(red_value)
                if blue_value is not None and blue_value.strip().lower() != "total":
                    blue_totals.append(blue_value)

    error_message = "; ".join(errors) if errors else None
    red_fighter_name = normalize_fighter_name(raw_red_name)
    blue_fighter_name = normalize_fighter_name(raw_blue_name)
    normalized_date = normalize_scorecard_date(raw_date)
    checks = _evaluate_checks(
        raw_red_name=raw_red_name,
        raw_blue_name=raw_blue_name,
        raw_date=raw_date,
        red_fighter_name=red_fighter_name,
        blue_fighter_name=blue_fighter_name,
        normalized_date=normalized_date,
        red_totals=red_totals,
        blue_totals=blue_totals,
        tokens=tokens,
        min_confidence=min_confidence,
        parse_error=error_message,
    )
    return ScorecardObservation(
        image_path=image_path,
        parser_version=parser_version,
        red_fighter_name=red_fighter_name,
        blue_fighter_name=blue_fighter_name,
        date=normalized_date,
        raw_red_fighter_name=raw_red_name,
        raw_blue_fighter_name=raw_blue_name,
        raw_date=raw_date,
        red_judge_totals=tuple(red_totals),
        blue_judge_totals=tuple(blue_totals),
        evidence=tuple(tokens),
        checks=checks,
        record_state=derive_record_state(checks),
        parse_error=error_message,
        ocr_engine=ocr_engine,
    )


__all__ = [
    "CheckOutcome",
    "CheckResult",
    "CheckSeverity",
    "CHECK_BLUE_JUDGE_TOTALS_REQUIRED",
    "CHECK_BLUE_NAME_REQUIRED",
    "CHECK_DATE_REQUIRED",
    "CHECK_DATE_VALID",
    "CHECK_JUDGE_COUNT_EQUAL",
    "CHECK_JUDGE_SCORES_IN_RANGE",
    "CHECK_JUDGE_SCORES_PARSEABLE",
    "CHECK_PARSE_COMPLETED",
    "CHECK_RED_JUDGE_TOTALS_REQUIRED",
    "CHECK_RED_NAME_REQUIRED",
    "CHECK_TOKEN_CONFIDENCE",
    "MAX_JUDGE_SCORE",
    "MIN_JUDGE_SCORE",
    "OCR_CHECK_CODES",
    "OCR_CHECK_SEVERITIES",
    "OcrToken",
    "PARSER_VERSION",
    "REASON_EVIDENCE_UNAVAILABLE",
    "RecordState",
    "ScorecardObservation",
    "build_observation_from_ocr_result",
    "build_parse_failure_observation",
    "derive_record_state",
    "extract_date",
    "is_total_text",
    "normalize_fighter_name",
    "normalize_scorecard_date",
    "parse_judge_score",
]
