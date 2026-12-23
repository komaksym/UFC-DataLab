"""Audited scorecard-to-fight attachment boundary (Issue #21).

Attach an OCR scorecard observation to a trusted UFCStats fight-total record
only when deterministic name/date normalization yields exactly one candidate
fight and the red/blue orientation is known.  Reversed orientation is explicit:
attached judge totals are re-oriented to the fight's red/blue corners and the
original orientation is preserved as evidence.

Every scorecard check uses the shared fidelity-contract check codes and
severities.  Any malformed OCR structure, invalid judge totals, non-unique
match, cross-source contradiction, or low-confidence observation quarantines
only the ``scorecard_attachment`` grain.  Trusted fight totals and certified
per-round data are never modified or removed by a scorecard failure.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
import json
import math
import numbers
import re
from typing import Any, Mapping, Sequence
import unicodedata

import pandas as pd  # type: ignore[import-untyped]

try:  # pragma: no cover - import style depends on execution mode
    from .fidelity_contract import legacy_identity_key_string
except ImportError:  # pragma: no cover - direct script execution
    from fidelity_contract import legacy_identity_key_string  # type: ignore[import-not-found,no-redef]


# ---------------------------------------------------------------------------
# Normative vocabulary (aligned with src/data_processing/fidelity_contract.py)
# ---------------------------------------------------------------------------

SCORECARD_OCR_STRUCTURE = "SCORECARD_OCR_STRUCTURE"
SCORECARD_JUDGE_TOTALS_VALID = "SCORECARD_JUDGE_TOTALS_VALID"
SCORECARD_MATCH_UNIQUE = "SCORECARD_MATCH_UNIQUE"
SCORECARD_MATCH_MISMATCH = "SCORECARD_MATCH_MISMATCH"
SCORECARD_OCR_CONFIDENCE = "SCORECARD_OCR_CONFIDENCE"

SCORECARD_CHECK_CODES: tuple[str, ...] = (
    SCORECARD_OCR_STRUCTURE,
    SCORECARD_JUDGE_TOTALS_VALID,
    SCORECARD_MATCH_UNIQUE,
    SCORECARD_MATCH_MISMATCH,
    SCORECARD_OCR_CONFIDENCE,
)
SCORECARD_CHECK_SEVERITY: dict[str, str] = {
    code: "hard" for code in SCORECARD_CHECK_CODES
}

RECORD_TYPE_SCORECARD_ATTACHMENT = "scorecard_attachment"
PROPAGATION_TARGET_SCORECARD_ATTACHMENT = "scorecard_attachment"

CHECK_RESULT_PASS = "pass"
CHECK_RESULT_FAIL = "fail"
CHECK_RESULT_NOT_CHECKED = "not_checked"

NOT_APPLICABLE = "not_applicable"
EVIDENCE_UNAVAILABLE = "evidence_unavailable"

RECORD_STATE_VALID = "valid"
RECORD_STATE_WARNING = "warning"
RECORD_STATE_QUARANTINED = "quarantined"

ATTACHMENT_STATUS_ATTACHED = "attached"
ATTACHMENT_STATUS_ABSENT = "absent"
ATTACHMENT_STATUS_QUARANTINED = "quarantined"

MATCH_STATUS_UNIQUE = "unique"
MATCH_STATUS_UNMATCHED = "unmatched"
MATCH_STATUS_AMBIGUOUS = "ambiguous"
MATCH_STATUS_UNAVAILABLE = "unavailable"
MATCH_STATUS_NONE = "none"

ORIENTATION_DIRECT = "direct"
ORIENTATION_REVERSED = "reversed"

DEFAULT_MIN_OCR_CONFIDENCE = 0.8
MAX_JUDGE_TOTAL = 50

REQUIRED_TRUSTED_FIGHT_COLUMNS: tuple[str, ...] = (
    "fight_id",
    "red_fighter_name",
    "blue_fighter_name",
    "event_date",
)
_RED_SCORE_COLUMNS: tuple[str, ...] = (
    "red_fighter_total_pts",
    "red_total_pts",
    "red_scores",
    "red_judge_totals",
)
_BLUE_SCORE_COLUMNS: tuple[str, ...] = (
    "blue_fighter_total_pts",
    "blue_total_pts",
    "blue_scores",
    "blue_judge_totals",
)
_DATE_COLUMNS: tuple[str, ...] = ("event_date", "date")
_PROVENANCE_COLUMNS: tuple[str, ...] = (
    "event_id",
    "red_fighter_id",
    "blue_fighter_id",
    "source_provider",
    "fight_url",
    "event_url",
    "red_fighter_url",
    "blue_fighter_url",
    "red_corner",
    "blue_corner",
)
_SOURCE_IMAGE_COLUMNS: tuple[str, ...] = (
    "source_image",
    "image_path",
    "scorecard_image",
    "source_file",
)
_SOURCE_URL_COLUMNS: tuple[str, ...] = ("source_url", "image_url")
_CONFIDENCE_COLUMNS: tuple[str, ...] = (
    "ocr_confidence_min",
    "min_ocr_confidence",
    "ocr_confidence",
    "evidence.min_confidence",
    "evidence_min_confidence",
)
_SOURCE_STATE_COLUMNS: tuple[str, ...] = (
    "scorecard_record_state",
    "ocr_record_state",
    "record_state",
    "quality_state",
)

_MISSING_TEXT_TOKENS = frozenset(
    {"", "-", "--", "---", "nan", "none", "null", "<na>", "nat", "n/a", "na"}
)
_MISSING_IDENTIFIER_TOKENS = frozenset(
    {"", "-", "--", "---", "nan", "none", "null", "<na>"}
)
_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# Normative quarantine columns from the shared fidelity contract, followed by
# scorecard-specific provenance columns.
NORMATIVE_QUARANTINE_COLUMNS: tuple[str, ...] = (
    "record_type",
    "record_key",
    "fight_id",
    "event_id",
    "red_fighter_id",
    "blue_fighter_id",
    "source_provider",
    "fight_url",
    "event_url",
    "red_fighter_url",
    "blue_fighter_url",
    "red_corner",
    "blue_corner",
    "check_code",
    "severity",
    "check_result",
    "propagation_target",
    "detail",
    "observed",
)
SCORECARD_QUARANTINE_EXTRA_COLUMNS: tuple[str, ...] = (
    "scorecard_id",
    "source_image",
    "source_url",
    "parser_version",
    "ocr_confidence",
)
QUARANTINE_COLUMNS: tuple[str, ...] = (
    NORMATIVE_QUARANTINE_COLUMNS + SCORECARD_QUARANTINE_EXTRA_COLUMNS
)

CHECK_COLUMNS: tuple[str, ...] = (
    "scorecard_id",
    "record_type",
    "check_code",
    "severity",
    "check_result",
    "detail",
    "reason",
)

ATTACHMENT_COLUMNS: tuple[str, ...] = (
    "record_type",
    "record_key",
    "fight_id",
    "record_state",
    "check_results",
    "scorecard_id",
    "scorecard_match_status",
    "scorecard_orientation",
    "orientation_evidence",
    "fight_red_fighter_name",
    "fight_blue_fighter_name",
    "fight_event_date",
    "normalized_event_date",
    "fight_outcome",
    "scorecard_red_fighter_name",
    "scorecard_blue_fighter_name",
    "scorecard_event_date",
    "original_red_fighter_total_pts",
    "original_blue_fighter_total_pts",
    "red_fighter_total_pts",
    "blue_fighter_total_pts",
    "scorecard_outcome",
    "source_image",
    "source_url",
    "parser_version",
    "benchmark_version",
    "ocr_confidence",
    "source_record_state",
    "coalesced_scorecard_ids",
)

MERGED_SCORECARD_COLUMNS: tuple[str, ...] = (
    "scorecard_id",
    "scorecard_attachment_status",
    "scorecard_match_status",
    "scorecard_record_state",
    "scorecard_orientation",
    "scorecard_orientation_evidence",
    "scorecard_quarantine_ids",
    "scorecard_quarantine_codes",
    "scorecard_check_results",
    "scorecard_source_image",
    "scorecard_source_url",
    "scorecard_parser_version",
    "scorecard_ocr_confidence",
    "red_fighter_total_pts",
    "blue_fighter_total_pts",
)


# ---------------------------------------------------------------------------
# Public dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScorecardCheck:
    """One stable-code check outcome at the scorecard-attachment grain."""

    code: str
    result: str
    severity: str
    detail: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if self.code not in SCORECARD_CHECK_SEVERITY:
            raise ValueError(f"Unknown scorecard check code: {self.code}")
        if self.result not in {
            CHECK_RESULT_PASS,
            CHECK_RESULT_FAIL,
            CHECK_RESULT_NOT_CHECKED,
        }:
            raise ValueError(f"Unknown check result: {self.result}")
        if self.result == CHECK_RESULT_NOT_CHECKED and not self.reason:
            raise ValueError(f"not_checked check {self.code} requires a reason")
        if self.severity != SCORECARD_CHECK_SEVERITY[self.code]:
            raise ValueError(f"Severity mismatch for {self.code}: {self.severity}")

    def to_payload(self) -> dict[str, str]:
        """Serialize as a fidelity-contract ``CheckRecord`` payload."""

        payload = {
            "code": self.code,
            "result": self.result,
            "severity": self.severity,
            "detail": self.detail,
        }
        if self.result == CHECK_RESULT_NOT_CHECKED:
            payload["reason"] = self.reason
        return payload


@dataclass(frozen=True)
class ScorecardAttachmentResult:
    """Audited outputs of the scorecard-attachment boundary."""

    merged: pd.DataFrame
    attachments: pd.DataFrame
    quarantine: pd.DataFrame
    checks: pd.DataFrame
    certified_rounds: pd.DataFrame | None = None


@dataclass(frozen=True)
class _FightRef:
    row_index: int
    fight_id: str
    red_name_raw: Any
    blue_name_raw: Any
    event_date_raw: Any
    red_name_norm: str | None
    blue_name_norm: str | None
    event_date_norm: str | None
    row: dict[str, Any]
    identity_status: str = ""
    legacy_key: str = ""

    @property
    def is_legacy_fallback(self) -> bool:
        return self.identity_status == "legacy_fallback" and not self.fight_id


@dataclass
class _EvaluatedScorecard:
    scorecard_id: str
    position: int
    row: dict[str, Any]
    raw_red_name: Any
    raw_blue_name: Any
    raw_date: Any
    raw_red_scores: Any
    raw_blue_scores: Any
    norm_red: str | None
    norm_blue: str | None
    norm_date: str | None
    red_col_present: bool
    blue_col_present: bool
    red_totals: tuple[int, ...] | None = None
    blue_totals: tuple[int, ...] | None = None
    aligned_red_totals: tuple[int, ...] | None = None
    aligned_blue_totals: tuple[int, ...] | None = None
    scorecard_outcome: str | None = None
    fight_outcome: Any = None
    fight_outcome_normalized: str | None = None
    checks: list[ScorecardCheck] = field(default_factory=list)
    match_status: str = MATCH_STATUS_UNAVAILABLE
    candidate_fight_ids: list[str] = field(default_factory=list)
    matched_fight_id: str | None = None
    matched_fight_row_index: int | None = None
    orientation: str | None = None
    orientation_evidence: dict[str, Any] | None = None
    source_record_state: str | None = None
    source_image: str = ""
    source_url: str = ""
    parser_version: str = ""
    benchmark_version: str = ""
    ocr_confidence: float | None = None
    coalesced_into: str | None = None
    coalesced_scorecard_ids: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if type(value).__name__ in {"NAType", "NaTType", "NaT"}:
        return True
    try:
        if bool(value != value):
            return True
    except Exception:
        return True
    return False


def _is_blank(value: Any) -> bool:
    if _is_missing(value):
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _is_placeholded_text(value: Any) -> bool:
    if _is_missing(value):
        return True
    if isinstance(value, str) and value.strip().lower() in _MISSING_TEXT_TOKENS:
        return True
    return False


def _text(value: Any) -> str:
    if _is_missing(value):
        return ""
    return str(value).strip()


def _plain_json(value: Any) -> Any:
    """Convert pandas/numpy scalars to deterministic JSON-serializable values."""

    if _is_missing(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _plain_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain_json(item) for item in value]
    if isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if hasattr(value, "item"):
        try:
            return _plain_json(value.item())
        except Exception:
            pass
    return str(value)


def _json_dumps(value: Any) -> str:
    return json.dumps(
        _plain_json(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def _serialize_checks(checks: Sequence[ScorecardCheck]) -> str:
    return json.dumps(
        [check.to_payload() for check in checks],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _check(
    code: str,
    result: str,
    detail: str = "",
    *,
    reason: str = "",
) -> ScorecardCheck:
    return ScorecardCheck(
        code=code,
        result=result,
        severity=SCORECARD_CHECK_SEVERITY[code],
        detail=detail,
        reason=reason,
    )


_CHECK_RESULT_PRIORITY: dict[str, int] = {
    CHECK_RESULT_PASS: 0,
    CHECK_RESULT_NOT_CHECKED: 1,
    CHECK_RESULT_FAIL: 2,
}


def _merge_checks(first: ScorecardCheck, second: ScorecardCheck) -> ScorecardCheck:
    if _CHECK_RESULT_PRIORITY[second.result] > _CHECK_RESULT_PRIORITY[first.result]:
        winner, other = second, first
    else:
        winner, other = first, second
    details: list[str] = []
    for detail in (first.detail, second.detail):
        text = detail.strip()
        if text and text not in details:
            details.append(text)
    reason = winner.reason if winner.result == CHECK_RESULT_NOT_CHECKED else ""
    if winner.result == CHECK_RESULT_NOT_CHECKED and not reason:
        reason = other.reason
    return ScorecardCheck(
        code=winner.code,
        result=winner.result,
        severity=SCORECARD_CHECK_SEVERITY[winner.code],
        detail="; ".join(details),
        reason=reason,
    )


def _dedupe_checks(checks: Sequence[ScorecardCheck]) -> list[ScorecardCheck]:
    merged: dict[str, ScorecardCheck] = {}
    order: list[str] = []
    for check in checks:
        if check.code not in merged:
            merged[check.code] = check
            order.append(check.code)
        else:
            merged[check.code] = _merge_checks(merged[check.code], check)
    return [merged[code] for code in order]


# ---------------------------------------------------------------------------
# Public deterministic normalization helpers
# ---------------------------------------------------------------------------


def normalize_fighter_name(value: object) -> str | None:
    """Normalize a fighter name into a deterministic matching key.

    Unicode accents and combining marks are removed, punctuation becomes word
    separation, whitespace collapses, and text is uppercased.  No fuzzy
    similarity matching is performed.
    """

    if _is_placeholded_text(value):
        return None
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.upper()
    text = "".join(char if char.isalnum() else " " for char in text)
    normalized = " ".join(text.split())
    if not normalized:
        return None
    return normalized


def _validated_iso_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def normalize_event_date(value: object) -> str | None:
    """Normalize repository/UFC date text or objects into ISO ``YYYY-MM-DD``.

    The repository's tracked schema is ``dd/mm/YYYY``; ISO ``YYYY-MM-DD`` and
    month-name spellings are also accepted.  Ambiguous formats are never guessed.
    """

    if _is_placeholded_text(value):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        text = str(value).strip()
    else:
        text = value.strip()
    if not text:
        return None

    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        return _validated_iso_date(year, month, day)

    match = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", text)
    if match:
        day, month, year = (int(part) for part in match.groups())
        return _validated_iso_date(year, month, day)

    match = re.fullmatch(
        r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        month_number = _MONTHS.get(match.group(1).lower())
        if month_number is not None:
            return _validated_iso_date(int(match.group(3)), month_number, int(match.group(2)))

    match = re.fullmatch(
        r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?\s*,?\s*(\d{4})",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        month_number = _MONTHS.get(match.group(2).lower())
        if month_number is not None:
            return _validated_iso_date(int(match.group(3)), month_number, int(match.group(1)))

    return None


def _parse_judge_totals(value: object) -> tuple[tuple[int, ...] | None, str | None]:
    if _is_missing(value):
        return None, "judge totals value is missing"
    tokens: list[Any]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None, "judge totals value is blank"
        tokens = [token for token in re.split(r"[\s,;|]+", text) if token]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        tokens = list(value)
    elif isinstance(value, numbers.Integral) and not isinstance(value, bool):
        tokens = [value]
    else:
        return None, f"unsupported judge totals value: {value!r}"

    if not tokens:
        return None, "judge totals value is empty"

    parsed: list[int] = []
    for token in tokens:
        number: int
        if isinstance(token, bool):
            return None, f"invalid judge total {token!r}"
        if isinstance(token, numbers.Integral):
            number = int(token)
        elif isinstance(token, str):
            token_text = token.strip()
            if not re.fullmatch(r"0|[1-9][0-9]*", token_text):
                return None, f"invalid judge total token {token!r}"
            number = int(token_text)
        else:
            return None, f"invalid judge total {token!r}"
        if number < 0 or number > MAX_JUDGE_TOTAL:
            return None, f"judge total {number} outside 0..{MAX_JUDGE_TOTAL}"
        parsed.append(number)
    return tuple(parsed), None


def normalize_judge_totals(value: object) -> tuple[int, ...] | None:
    """Parse a scorecard judge-total vector into a canonical tuple of ints."""

    parsed, _error = _parse_judge_totals(value)
    return parsed


def format_judge_totals(totals: Sequence[int]) -> str:
    """Format judge totals in the repository's canonical space-separated form."""

    return " ".join(str(int(value)) for value in totals)


def derive_scorecard_outcome(
    red_totals: Sequence[int], blue_totals: Sequence[int]
) -> str:
    """Derive the canonical outcome implied by a multi-judge scorecard vector.

    A fighter needs a majority of judges (strictly more than half) to win.
    Without a majority of judges favoring one corner, the scorecard is a draw.
    """

    if not red_totals or len(red_totals) != len(blue_totals):
        raise ValueError("red and blue judge totals must be non-empty and equal length")
    majority = len(red_totals) // 2 + 1
    red_votes = sum(1 for red, blue in zip(red_totals, blue_totals) if red > blue)
    blue_votes = sum(1 for red, blue in zip(red_totals, blue_totals) if blue > red)
    if red_votes >= majority:
        return "red_win"
    if blue_votes >= majority:
        return "blue_win"
    return "draw"


# ---------------------------------------------------------------------------
# Scorecard extraction helpers
# ---------------------------------------------------------------------------


def _is_scorecard_observation(value: Any) -> bool:
    if isinstance(value, (Mapping, pd.DataFrame, pd.Series, str, bytes, bytearray)):
        return False
    if hasattr(value, "__dataclass_fields__"):
        fields = set(getattr(value, "__dataclass_fields__"))
        return {
            "image_path",
            "parser_version",
            "red_judge_totals",
            "blue_judge_totals",
            "record_state",
        }.issubset(fields)
    return all(
        hasattr(value, name)
        for name in (
            "image_path",
            "parser_version",
            "red_judge_totals",
            "blue_judge_totals",
            "record_state",
        )
    )


def _is_observation_mapping(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if isinstance(value.get("raw"), Mapping) or isinstance(value.get("normalized"), Mapping):
        return True
    return (
        "image_path" in value
        and "record_state" in value
        and any(
            key in value
            for key in ("red_judge_totals", "blue_judge_totals", "raw_red_fighter_name")
        )
    )


def _coerce_scorecard_mapping(record: Any) -> dict[str, Any]:
    if isinstance(record, Mapping):
        return dict(record)
    if isinstance(record, pd.Series):
        return {str(key): value for key, value in record.to_dict().items()}
    if hasattr(record, "__dataclass_fields__"):
        try:
            return dict(asdict(record))
        except (TypeError, ValueError):
            pass
    data: dict[str, Any] = {}
    for name in (
        "scorecard_id",
        "record_key",
        "image_path",
        "source_image",
        "source_url",
        "parser_version",
        "benchmark_version",
        "red_fighter_name",
        "blue_fighter_name",
        "date",
        "event_date",
        "raw_red_fighter_name",
        "raw_blue_fighter_name",
        "raw_date",
        "red_judge_totals",
        "blue_judge_totals",
        "red_fighter_total_pts",
        "blue_fighter_total_pts",
        "evidence",
        "checks",
        "record_state",
        "parse_error",
        "ocr_engine",
        "ocr_confidence",
        "ocr_confidence_min",
        "min_ocr_confidence",
        "evidence.min_confidence",
    ):
        if hasattr(record, name):
            data[name] = getattr(record, name)
    return data


def _flatten_scorecard_row(record: Any) -> dict[str, Any]:
    data = _coerce_scorecard_mapping(record)
    raw = data.get("raw")
    normalized = data.get("normalized")
    raw_mapping = raw if isinstance(raw, Mapping) else {}
    normalized_mapping = normalized if isinstance(normalized, Mapping) else {}
    nested_observation = isinstance(raw, Mapping) or isinstance(normalized, Mapping)
    flat_observation = any(
        key in data
        for key in (
            "raw_red_fighter_name",
            "raw_blue_fighter_name",
            "raw_date",
            "red_judge_totals",
            "blue_judge_totals",
        )
    )
    if not nested_observation and not flat_observation:
        return dict(data)

    flat = dict(data)
    raw_red = data.get("raw_red_fighter_name", raw_mapping.get("red_fighter_name"))
    raw_blue = data.get("raw_blue_fighter_name", raw_mapping.get("blue_fighter_name"))
    norm_red = data.get("red_fighter_name", normalized_mapping.get("red_fighter_name"))
    norm_blue = data.get("blue_fighter_name", normalized_mapping.get("blue_fighter_name"))
    flat["red_fighter_name"] = raw_red if raw_red is not None else norm_red
    flat["blue_fighter_name"] = raw_blue if raw_blue is not None else norm_blue

    normalized_date = normalized_mapping.get("date", data.get("date"))
    raw_date = data.get("raw_date", raw_mapping.get("date"))
    if normalized_date is not None:
        event_date = normalized_date
    elif raw_date is not None:
        event_date = raw_date
    else:
        event_date = flat.get("event_date")
    flat["event_date"] = event_date
    if "date" in flat:
        flat["date"] = event_date

    red_totals = data.get("red_judge_totals", raw_mapping.get("red_judge_totals"))
    blue_totals = data.get("blue_judge_totals", raw_mapping.get("blue_judge_totals"))
    if red_totals is not None:
        flat["red_fighter_total_pts"] = red_totals
    if blue_totals is not None:
        flat["blue_fighter_total_pts"] = blue_totals
    return flat


def _normalize_scorecards_input(scorecards: Any) -> list[dict[str, Any]]:
    if isinstance(scorecards, pd.DataFrame):
        return [
            _flatten_scorecard_row(record)
            for record in scorecards.to_dict(orient="records")
        ]
    if isinstance(scorecards, pd.Series):
        return [_flatten_scorecard_row(scorecards.to_dict())]
    if isinstance(scorecards, Mapping):
        return [_flatten_scorecard_row(scorecards)]
    if _is_scorecard_observation(scorecards):
        return [_flatten_scorecard_row(scorecards)]
    if isinstance(scorecards, Sequence) and not isinstance(
        scorecards, (str, bytes, bytearray)
    ):
        items = list(scorecards)
        if items and all(
            _is_scorecard_observation(item) or _is_observation_mapping(item)
            for item in items
        ):
            return [_flatten_scorecard_row(item) for item in items]
    raise TypeError(
        "scorecards must be a pandas DataFrame, mapping, ScorecardObservation, "
        "or sequence of ScorecardObservation records"
    )


def _confidence_from_evidence(evidence: Any) -> Any:
    if evidence is None or isinstance(evidence, (str, bytes, bytearray)):
        return None
    if isinstance(evidence, Mapping):
        min_confidence = evidence.get("min_confidence")
        if not _is_blank(min_confidence):
            return min_confidence
        if "tokens" in evidence:
            return _confidence_from_evidence(evidence["tokens"])
        token_values = [
            value
            for value in evidence.values()
            if isinstance(value, Mapping) or hasattr(value, "confidence")
        ]
        if not token_values:
            return None
        return _confidence_from_evidence(token_values)
    if not isinstance(evidence, Sequence):
        return None
    confidences: list[Any] = []
    for token in evidence:
        if isinstance(token, Mapping):
            confidence = token.get("confidence")
        else:
            confidence = getattr(token, "confidence", None)
        if confidence is not None and not _is_blank(confidence):
            confidences.append(confidence)
    if not confidences:
        return None
    return confidences


def _first_text_value(row: Mapping[str, Any], columns: Sequence[str]) -> str:
    for column in columns:
        if column in row and not _is_blank(row[column]):
            text = _text(row[column])
            if text:
                return text
    return ""


def _extract_score_value(
    row: Mapping[str, Any], aliases: Sequence[str]
) -> tuple[bool, Any]:
    for alias in aliases:
        if alias in row:
            return True, row[alias]
    return False, None


def _extract_scorecard_date(row: Mapping[str, Any]) -> tuple[Any, str | None, list[str]]:
    errors: list[str] = []
    present: list[tuple[str, Any]] = []
    for column in _DATE_COLUMNS:
        if column in row and not _is_placeholded_text(row[column]):
            present.append((column, row[column]))
    first_raw: Any = None
    for column in _DATE_COLUMNS:
        if column in row and not _is_missing(row[column]):
            first_raw = row[column]
            break
    if not present:
        errors.append("missing event_date")
        return first_raw, None, errors
    parsed_dates: list[tuple[str, Any, str]] = []
    for column, raw_value in present:
        normalized = normalize_event_date(raw_value)
        if normalized is None:
            errors.append(f"unparseable {column}={raw_value!r}")
        else:
            parsed_dates.append((column, raw_value, normalized))
    if errors:
        return parsed_dates[0][1] if parsed_dates else first_raw, None, errors
    distinct_dates = {item[2] for item in parsed_dates}
    if len(distinct_dates) > 1:
        errors.append("conflicting event_date and date values")
        return parsed_dates[0][1], None, errors
    chosen_column, chosen_raw, chosen_norm = parsed_dates[0]
    return chosen_raw, chosen_norm, errors


def _parse_confidence_value(raw_value: Any) -> tuple[float | None, str | None]:
    if _is_blank(raw_value):
        return None, None
    if isinstance(raw_value, (list, tuple)):
        values: list[float] = []
        for item in raw_value:
            parsed, error = _parse_confidence_value(item)
            if error is not None:
                return None, error
            if parsed is not None:
                values.append(parsed)
        if not values:
            return None, "empty confidence values"
        return min(values), None
    if isinstance(raw_value, bool):
        return None, f"invalid ocr_confidence {raw_value!r}"
    if isinstance(raw_value, (int, float)):
        value = float(raw_value)
    elif isinstance(raw_value, str):
        text = raw_value.strip().removesuffix("%").strip()
        if not text:
            return None, None
        try:
            value = float(text)
        except ValueError:
            return None, f"invalid ocr_confidence {raw_value!r}"
    else:
        return None, f"invalid ocr_confidence {raw_value!r}"
    if math.isnan(value) or math.isinf(value):
        return None, f"invalid ocr_confidence {raw_value!r}"
    if value < 0:
        return None, f"ocr_confidence {value} cannot be negative"
    if value > 1.0:
        if value <= 100.0:
            value = value / 100.0
        else:
            return None, f"ocr_confidence {value} outside 0..1 or 0..100"
    return value, None


def _extract_raw_confidence(row: Mapping[str, Any]) -> Any:
    for column in _CONFIDENCE_COLUMNS:
        if column in row and not _is_blank(row[column]):
            return row[column]
    if "evidence" in row:
        return _confidence_from_evidence(row["evidence"])
    return None


def _extract_source_quality_state(row: Mapping[str, Any]) -> str | None:
    for column in _SOURCE_STATE_COLUMNS:
        if column in row and not _is_blank(row[column]):
            candidate = _text(row[column]).lower()
            if candidate in {
                RECORD_STATE_VALID,
                RECORD_STATE_WARNING,
                RECORD_STATE_QUARANTINED,
            }:
                return candidate
    for flag in ("ocr_quarantined", "quarantined"):
        if flag in row and row[flag] is True:
            return RECORD_STATE_QUARANTINED
    for flag in ("ocr_warning", "low_confidence"):
        if flag in row and row[flag] is True:
            return RECORD_STATE_WARNING
    return None


def _build_scorecard_id(
    row: Mapping[str, Any], position: int, seen_ids: set[str]
) -> str:
    base = ""
    for column in ("scorecard_id", "record_key"):
        if column in row and not _is_placeholded_text(row[column]):
            candidate = _text(row[column])
            if candidate:
                base = candidate
                break
    if not base:
        base = f"scorecard-{position}"
    candidate = base
    if candidate in seen_ids:
        candidate = f"{base}#row{position}"
    seen_ids.add(candidate)
    return candidate


# ---------------------------------------------------------------------------
# Input validation and trusted fight preparation
# ---------------------------------------------------------------------------


def _prepare_trusted_fights(trusted_fights: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(trusted_fights, pd.DataFrame):
        raise TypeError("trusted_fights must be a pandas DataFrame")
    missing = [
        column
        for column in REQUIRED_TRUSTED_FIGHT_COLUMNS
        if column not in trusted_fights.columns
    ]
    if missing:
        raise ValueError(
            f"trusted_fights missing required columns: {', '.join(missing)}"
        )

    if "record_state" in trusted_fights.columns:
        states = trusted_fights["record_state"].tolist()
        keep_mask: list[bool] = []
        for position, raw_state in enumerate(states):
            if _is_missing(raw_state):
                keep_mask.append(True)
                continue
            state = str(raw_state).strip().lower()
            if state not in {
                RECORD_STATE_VALID,
                RECORD_STATE_WARNING,
                RECORD_STATE_QUARANTINED,
            }:
                raise ValueError(
                    f"trusted_fights has unknown record_state {raw_state!r} at row {position}"
                )
            keep_mask.append(state != RECORD_STATE_QUARANTINED)
        trusted = trusted_fights.loc[keep_mask].copy()
    else:
        trusted = trusted_fights.copy()

    trusted = trusted.reset_index(drop=True)
    identity_statuses = (
        trusted["identity_status"].tolist()
        if "identity_status" in trusted.columns
        else [None] * len(trusted)
    )
    seen_fight_ids: set[str] = set()
    for position, (raw_fight_id, raw_identity_status) in enumerate(
        zip(trusted["fight_id"].tolist(), identity_statuses)
    ):
        identity_status = (
            ""
            if _is_blank(raw_identity_status)
            else _text(raw_identity_status).lower()
        )
        if _is_placeholded_text(raw_fight_id):
            if identity_status == "legacy_fallback":
                continue
            raise ValueError(
                f"trusted_fights has missing or invalid fight_id at row {position}"
            )
        fight_id = str(raw_fight_id).strip()
        if fight_id.lower() in _MISSING_IDENTIFIER_TOKENS:
            if identity_status == "legacy_fallback":
                continue
            raise ValueError(
                f"trusted_fights has missing or invalid fight_id at row {position}"
            )
        if fight_id in seen_fight_ids:
            raise ValueError(f"trusted_fights has duplicate fight_id: {fight_id}")
        seen_fight_ids.add(fight_id)
    return trusted


def _build_fight_refs(trusted: pd.DataFrame) -> list[_FightRef]:
    refs: list[_FightRef] = []
    for row_index, row in enumerate(trusted.to_dict(orient="records")):
        row_dict = dict(row)
        raw_fight_id = row_dict.get("fight_id")
        raw_identity_status = row_dict.get("identity_status")
        identity_status = (
            "" if _is_blank(raw_identity_status) else _text(raw_identity_status).lower()
        )
        fight_id = "" if _is_placeholded_text(raw_fight_id) else str(raw_fight_id).strip()
        is_legacy_fallback = identity_status == "legacy_fallback" and not fight_id
        refs.append(
            _FightRef(
                row_index=row_index,
                fight_id=fight_id,
                red_name_raw=row_dict.get("red_fighter_name"),
                blue_name_raw=row_dict.get("blue_fighter_name"),
                event_date_raw=row_dict.get("event_date"),
                red_name_norm=normalize_fighter_name(row_dict.get("red_fighter_name")),
                blue_name_norm=normalize_fighter_name(row_dict.get("blue_fighter_name")),
                event_date_norm=normalize_event_date(row_dict.get("event_date")),
                row=row_dict,
                identity_status=identity_status,
                legacy_key=(
                    legacy_identity_key_string(row_dict) if is_legacy_fallback else ""
                ),
            )
        )
    return refs


def _empty_provenance() -> dict[str, str]:
    return {column: "" for column in _PROVENANCE_COLUMNS}


def _fight_provenance(fight_row: Mapping[str, Any] | None) -> dict[str, str]:
    provenance = _empty_provenance()
    if fight_row is None:
        return provenance
    for column in _PROVENANCE_COLUMNS:
        provenance[column] = _text(fight_row.get(column))
    if not provenance["red_corner"]:
        provenance["red_corner"] = "red"
    if not provenance["blue_corner"]:
        provenance["blue_corner"] = "blue"
    return provenance


# ---------------------------------------------------------------------------
# Scorecard evaluation
# ---------------------------------------------------------------------------


def _find_candidates(
    norm_red: str,
    norm_blue: str,
    norm_date: str,
    fight_refs: Sequence[_FightRef],
) -> list[tuple[_FightRef, str]]:
    candidates: list[tuple[_FightRef, str]] = []
    for ref in fight_refs:
        if ref.is_legacy_fallback or not ref.fight_id:
            continue
        if ref.red_name_norm is None or ref.blue_name_norm is None:
            continue
        if ref.red_name_norm == ref.blue_name_norm:
            continue
        if ref.event_date_norm != norm_date:
            continue
        if norm_red == ref.red_name_norm and norm_blue == ref.blue_name_norm:
            candidates.append((ref, ORIENTATION_DIRECT))
        elif norm_red == ref.blue_name_norm and norm_blue == ref.red_name_norm:
            candidates.append((ref, ORIENTATION_REVERSED))
    return candidates


def _evaluate_scorecard(
    position: int,
    scorecard_id: str,
    row: dict[str, Any],
    fight_refs: Sequence[_FightRef],
) -> _EvaluatedScorecard:
    raw_red_name = row.get("red_fighter_name")
    raw_blue_name = row.get("blue_fighter_name")
    raw_date, norm_date, date_errors = _extract_scorecard_date(row)
    red_col_present, raw_red_scores = _extract_score_value(row, _RED_SCORE_COLUMNS)
    blue_col_present, raw_blue_scores = _extract_score_value(row, _BLUE_SCORE_COLUMNS)

    norm_red = normalize_fighter_name(raw_red_name)
    norm_blue = normalize_fighter_name(raw_blue_name)
    evaluated = _EvaluatedScorecard(
        scorecard_id=scorecard_id,
        position=position,
        row=row,
        raw_red_name=raw_red_name,
        raw_blue_name=raw_blue_name,
        raw_date=raw_date,
        raw_red_scores=raw_red_scores,
        raw_blue_scores=raw_blue_scores,
        norm_red=norm_red,
        norm_blue=norm_blue,
        norm_date=norm_date,
        red_col_present=red_col_present,
        blue_col_present=blue_col_present,
        source_image=_first_text_value(row, _SOURCE_IMAGE_COLUMNS),
        source_url=_first_text_value(row, _SOURCE_URL_COLUMNS),
        parser_version=_first_text_value(row, ("parser_version",)),
        benchmark_version=_first_text_value(row, ("benchmark_version",)),
        source_record_state=_extract_source_quality_state(row),
    )

    # 1. Required OCR structure: names, date, distinct corners, score fields.
    structure_errors: list[str] = []
    if "red_fighter_name" not in row or _is_placeholded_text(raw_red_name):
        structure_errors.append("missing red_fighter_name")
    elif norm_red is None:
        structure_errors.append(f"invalid red_fighter_name={raw_red_name!r}")
    if "blue_fighter_name" not in row or _is_placeholded_text(raw_blue_name):
        structure_errors.append("missing blue_fighter_name")
    elif norm_blue is None:
        structure_errors.append(f"invalid blue_fighter_name={raw_blue_name!r}")
    if norm_red is not None and norm_blue is not None and norm_red == norm_blue:
        structure_errors.append("red and blue fighter names normalize to the same key")
    structure_errors.extend(date_errors)
    if not red_col_present:
        structure_errors.append("missing red_fighter_total_pts column")
    elif _is_blank(raw_red_scores):
        structure_errors.append("missing red_fighter_total_pts value")
    if not blue_col_present:
        structure_errors.append("missing blue_fighter_total_pts column")
    elif _is_blank(raw_blue_scores):
        structure_errors.append("missing blue_fighter_total_pts value")

    if structure_errors:
        evaluated.checks.append(
            _check(
                SCORECARD_OCR_STRUCTURE,
                CHECK_RESULT_FAIL,
                "; ".join(structure_errors),
            )
        )
    else:
        evaluated.checks.append(
            _check(
                SCORECARD_OCR_STRUCTURE,
                CHECK_RESULT_PASS,
                "fighter names, event date, and judge total fields are present and valid",
            )
        )

    # 2. Judge total validity: equal-length vectors of plausible integers.
    judge_missing: list[str] = []
    if not red_col_present:
        judge_missing.append("red_fighter_total_pts column unavailable")
    elif _is_blank(raw_red_scores):
        judge_missing.append("red_fighter_total_pts value unavailable")
    if not blue_col_present:
        judge_missing.append("blue_fighter_total_pts column unavailable")
    elif _is_blank(raw_blue_scores):
        judge_missing.append("blue_fighter_total_pts value unavailable")
    if judge_missing:
        evaluated.checks.append(
            _check(
                SCORECARD_JUDGE_TOTALS_VALID,
                CHECK_RESULT_NOT_CHECKED,
                "; ".join(judge_missing),
                reason=EVIDENCE_UNAVAILABLE,
            )
        )
    else:
        red_parsed, red_error = _parse_judge_totals(raw_red_scores)
        blue_parsed, blue_error = _parse_judge_totals(raw_blue_scores)
        judge_errors: list[str] = []
        if red_error is not None:
            judge_errors.append(f"red_fighter_total_pts: {red_error}")
        if blue_error is not None:
            judge_errors.append(f"blue_fighter_total_pts: {blue_error}")
        if not judge_errors and red_parsed is not None and blue_parsed is not None:
            if len(red_parsed) != len(blue_parsed):
                judge_errors.append(
                    "red and blue judge totals must have equal length "
                    f"(red={len(red_parsed)}, blue={len(blue_parsed)})"
                )
        if judge_errors:
            evaluated.checks.append(
                _check(
                    SCORECARD_JUDGE_TOTALS_VALID,
                    CHECK_RESULT_FAIL,
                    "; ".join(judge_errors),
                )
            )
        elif red_parsed is not None and blue_parsed is not None:
            evaluated.red_totals = red_parsed
            evaluated.blue_totals = blue_parsed
            evaluated.checks.append(
                _check(
                    SCORECARD_JUDGE_TOTALS_VALID,
                    CHECK_RESULT_PASS,
                    f"red={format_judge_totals(red_parsed)}; "
                    f"blue={format_judge_totals(blue_parsed)}",
                )
            )

    # 3. Unique cross-source match and orientation.
    if (
        norm_red is None
        or norm_blue is None
        or norm_red == norm_blue
        or norm_date is None
    ):
        evaluated.match_status = MATCH_STATUS_UNAVAILABLE
        evaluated.checks.append(
            _check(
                SCORECARD_MATCH_UNIQUE,
                CHECK_RESULT_NOT_CHECKED,
                "identity fields unavailable for cross-source matching",
                reason=EVIDENCE_UNAVAILABLE,
            )
        )
    else:
        candidates = _find_candidates(norm_red, norm_blue, norm_date, fight_refs)
        if len(candidates) == 0:
            evaluated.match_status = MATCH_STATUS_UNMATCHED
            evaluated.checks.append(
                _check(
                    SCORECARD_MATCH_UNIQUE,
                    CHECK_RESULT_FAIL,
                    "match_status=unmatched candidate_count=0",
                )
            )
        elif len(candidates) > 1:
            evaluated.match_status = MATCH_STATUS_AMBIGUOUS
            evaluated.candidate_fight_ids = [ref.fight_id for ref, _ in candidates]
            evaluated.checks.append(
                _check(
                    SCORECARD_MATCH_UNIQUE,
                    CHECK_RESULT_FAIL,
                    "match_status=ambiguous "
                    f"candidate_count={len(candidates)} "
                    "candidate_fight_ids="
                    f"{json.dumps(evaluated.candidate_fight_ids, separators=(',', ':'))}",
                )
            )
        else:
            ref, orientation = candidates[0]
            evaluated.match_status = MATCH_STATUS_UNIQUE
            evaluated.candidate_fight_ids = [ref.fight_id]
            evaluated.matched_fight_id = ref.fight_id
            evaluated.matched_fight_row_index = ref.row_index
            evaluated.orientation = orientation
            evaluated.orientation_evidence = {
                "fight_id": ref.fight_id,
                "orientation": orientation,
                "reversed": orientation == ORIENTATION_REVERSED,
                "scorecard_red_fighter_name": _plain_json(raw_red_name),
                "scorecard_blue_fighter_name": _plain_json(raw_blue_name),
                "fight_red_fighter_name": _plain_json(ref.red_name_raw),
                "fight_blue_fighter_name": _plain_json(ref.blue_name_raw),
                "normalized_scorecard_red_fighter_name": norm_red,
                "normalized_scorecard_blue_fighter_name": norm_blue,
                "normalized_fight_red_fighter_name": ref.red_name_norm,
                "normalized_fight_blue_fighter_name": ref.blue_name_norm,
                "scorecard_event_date": _plain_json(raw_date),
                "fight_event_date": _plain_json(ref.event_date_raw),
                "normalized_event_date": norm_date,
            }
            evaluated.checks.append(
                _check(
                    SCORECARD_MATCH_UNIQUE,
                    CHECK_RESULT_PASS,
                    "match_status=unique "
                    f"fight_id={ref.fight_id} orientation={orientation} candidate_count=1",
                )
            )
            evaluated.fight_outcome = ref.row.get("fight_outcome")
            if _is_placeholded_text(evaluated.fight_outcome):
                evaluated.fight_outcome_normalized = None
            else:
                evaluated.fight_outcome_normalized = (
                    _text(evaluated.fight_outcome).lower()
                )

            claimed_fight_id = ""
            if "fight_id" in row and not _is_placeholded_text(row["fight_id"]):
                claimed_fight_id = _text(row["fight_id"])
            if claimed_fight_id and claimed_fight_id != ref.fight_id:
                evaluated.checks.append(
                    _check(
                        SCORECARD_MATCH_MISMATCH,
                        CHECK_RESULT_FAIL,
                        f"claimed fight_id={claimed_fight_id} differs from "
                        f"normalized unique match fight_id={ref.fight_id}",
                    )
                )

    # 4. Optional OCR confidence and parser quality state.
    raw_confidence = _extract_raw_confidence(row)
    if raw_confidence is not None:
        confidence_value, confidence_error = _parse_confidence_value(raw_confidence)
        if confidence_error is not None:
            evaluated.checks.append(
                _check(
                    SCORECARD_OCR_CONFIDENCE,
                    CHECK_RESULT_FAIL,
                    confidence_error,
                )
            )
        elif confidence_value is not None:
            evaluated.ocr_confidence = confidence_value
            if confidence_value < DEFAULT_MIN_OCR_CONFIDENCE:
                evaluated.checks.append(
                    _check(
                        SCORECARD_OCR_CONFIDENCE,
                        CHECK_RESULT_FAIL,
                        f"ocr_confidence={confidence_value:.3f} below review "
                        f"threshold={DEFAULT_MIN_OCR_CONFIDENCE:.3f}",
                    )
                )
            else:
                evaluated.checks.append(
                    _check(
                        SCORECARD_OCR_CONFIDENCE,
                        CHECK_RESULT_PASS,
                        f"ocr_confidence={confidence_value:.3f} meets review "
                        f"threshold={DEFAULT_MIN_OCR_CONFIDENCE:.3f}",
                    )
                )
    if (
        evaluated.source_record_state == RECORD_STATE_QUARANTINED
        and not _has_hard_failure(evaluated.checks)
    ):
        # A parser quarantine that is not explained by a field-level check
        # still quarantines the attachment, without blaming OCR confidence.
        source_detail = "source scorecard quality state=quarantined"
        parse_error = row.get("parse_error")
        if isinstance(parse_error, str) and parse_error.strip():
            source_detail = f"{source_detail}; parse_error={parse_error.strip()}"
        evaluated.checks.append(
            _check(SCORECARD_OCR_STRUCTURE, CHECK_RESULT_FAIL, source_detail)
        )

    # 5. Align scores to the fight's red/blue corners and check outcome consistency.
    if (
        evaluated.orientation is not None
        and evaluated.red_totals is not None
        and evaluated.blue_totals is not None
    ):
        if evaluated.orientation == ORIENTATION_REVERSED:
            evaluated.aligned_red_totals = evaluated.blue_totals
            evaluated.aligned_blue_totals = evaluated.red_totals
        else:
            evaluated.aligned_red_totals = evaluated.red_totals
            evaluated.aligned_blue_totals = evaluated.blue_totals
        if evaluated.aligned_red_totals is not None and evaluated.aligned_blue_totals is not None:
            evaluated.scorecard_outcome = derive_scorecard_outcome(
                evaluated.aligned_red_totals, evaluated.aligned_blue_totals
            )
        if evaluated.orientation_evidence is not None:
            evaluated.orientation_evidence["aligned_red_fighter_total_pts"] = (
                format_judge_totals(evaluated.aligned_red_totals)
                if evaluated.aligned_red_totals is not None
                else None
            )
            evaluated.orientation_evidence["aligned_blue_fighter_total_pts"] = (
                format_judge_totals(evaluated.aligned_blue_totals)
                if evaluated.aligned_blue_totals is not None
                else None
            )
            evaluated.orientation_evidence["scorecard_outcome"] = evaluated.scorecard_outcome

    if (
        evaluated.matched_fight_id is not None
        and evaluated.aligned_red_totals is not None
        and evaluated.aligned_blue_totals is not None
        and evaluated.scorecard_outcome is not None
    ):
        if evaluated.fight_outcome_normalized is None:
            evaluated.checks.append(
                _check(
                    SCORECARD_MATCH_MISMATCH,
                    CHECK_RESULT_NOT_CHECKED,
                    "fight_outcome unavailable on matched trusted fight",
                    reason=EVIDENCE_UNAVAILABLE,
                )
            )
        elif evaluated.fight_outcome_normalized == "no_contest":
            # Scorecards do not contradict an overturned no-contest result.
            pass
        elif evaluated.fight_outcome_normalized in {"red_win", "blue_win", "draw"}:
            if evaluated.scorecard_outcome == evaluated.fight_outcome_normalized:
                evaluated.checks.append(
                    _check(
                        SCORECARD_MATCH_MISMATCH,
                        CHECK_RESULT_PASS,
                        f"scorecard_outcome={evaluated.scorecard_outcome} agrees with "
                        f"fight_outcome={evaluated.fight_outcome_normalized}",
                    )
                )
            else:
                evaluated.checks.append(
                    _check(
                        SCORECARD_MATCH_MISMATCH,
                        CHECK_RESULT_FAIL,
                        f"scorecard_outcome={evaluated.scorecard_outcome} contradicts "
                        f"fight_outcome={evaluated.fight_outcome_normalized}",
                    )
                )
        else:
            evaluated.checks.append(
                _check(
                    SCORECARD_MATCH_MISMATCH,
                    CHECK_RESULT_NOT_CHECKED,
                    f"unsupported fight_outcome={evaluated.fight_outcome!r}",
                    reason=EVIDENCE_UNAVAILABLE,
                )
            )

    evaluated.checks = _dedupe_checks(evaluated.checks)
    return evaluated


def _has_hard_failure(checks: Sequence[ScorecardCheck]) -> bool:
    return any(
        check.result == CHECK_RESULT_FAIL and check.severity == "hard"
        for check in checks
    )


def _record_state_for(evaluated: _EvaluatedScorecard) -> str:
    if _has_hard_failure(evaluated.checks):
        return RECORD_STATE_QUARANTINED
    if any(
        check.result in {CHECK_RESULT_FAIL, CHECK_RESULT_NOT_CHECKED}
        for check in evaluated.checks
    ):
        return RECORD_STATE_WARNING
    if evaluated.source_record_state == RECORD_STATE_WARNING:
        return RECORD_STATE_WARNING
    return RECORD_STATE_VALID


def _resolve_duplicate_attachments(evaluated: Sequence[_EvaluatedScorecard]) -> None:
    eligible_by_fight: dict[str, list[_EvaluatedScorecard]] = {}
    for record in evaluated:
        if (
            record.match_status == MATCH_STATUS_UNIQUE
            and record.matched_fight_id is not None
            and record.aligned_red_totals is not None
            and record.aligned_blue_totals is not None
            and not _has_hard_failure(record.checks)
        ):
            eligible_by_fight.setdefault(record.matched_fight_id, []).append(record)

    for fight_id, group in eligible_by_fight.items():
        group.sort(key=lambda record: record.scorecard_id)
        distinct_payloads = {
            (record.aligned_red_totals, record.aligned_blue_totals)
            for record in group
        }
        if len(group) > 1 and len(distinct_payloads) > 1:
            scorecard_ids = [record.scorecard_id for record in group]
            detail = (
                f"conflicting scorecard observations for fight_id={fight_id}: "
                f"scorecard_count={len(group)} "
                f"distinct_score_vectors={len(distinct_payloads)} "
                f"scorecard_ids={json.dumps(scorecard_ids, separators=(',', ':'))}"
            )
            for record in group:
                record.checks = _dedupe_checks(
                    [
                        *record.checks,
                        _check(SCORECARD_MATCH_MISMATCH, CHECK_RESULT_FAIL, detail),
                    ]
                )
        elif len(group) > 1:
            canonical = group[0]
            for duplicate in group[1:]:
                duplicate.coalesced_into = canonical.scorecard_id
                canonical.coalesced_scorecard_ids.append(duplicate.scorecard_id)


# ---------------------------------------------------------------------------
# Output builders
# ---------------------------------------------------------------------------


def _observed_payload(evaluated: _EvaluatedScorecard) -> dict[str, Any]:
    raw_row = {
        str(key): _plain_json(value) for key, value in evaluated.row.items()
    }
    payload: dict[str, Any] = {
        "scorecard_id": evaluated.scorecard_id,
        "red_fighter_name": _plain_json(evaluated.raw_red_name),
        "blue_fighter_name": _plain_json(evaluated.raw_blue_name),
        "event_date": _plain_json(evaluated.raw_date),
        "red_fighter_total_pts": _plain_json(evaluated.raw_red_scores),
        "blue_fighter_total_pts": _plain_json(evaluated.raw_blue_scores),
        "normalized_red_fighter_name": evaluated.norm_red,
        "normalized_blue_fighter_name": evaluated.norm_blue,
        "normalized_event_date": evaluated.norm_date,
        "match_status": evaluated.match_status,
        "candidate_fight_ids": list(evaluated.candidate_fight_ids),
        "matched_fight_id": evaluated.matched_fight_id,
        "orientation": evaluated.orientation,
        "orientation_evidence": evaluated.orientation_evidence,
        "aligned_red_fighter_total_pts": (
            format_judge_totals(evaluated.aligned_red_totals)
            if evaluated.aligned_red_totals is not None
            else None
        ),
        "aligned_blue_fighter_total_pts": (
            format_judge_totals(evaluated.aligned_blue_totals)
            if evaluated.aligned_blue_totals is not None
            else None
        ),
        "scorecard_outcome": evaluated.scorecard_outcome,
        "fight_outcome": _plain_json(evaluated.fight_outcome),
        "source_record_state": evaluated.source_record_state,
        "source_image": evaluated.source_image,
        "source_url": evaluated.source_url,
        "parser_version": evaluated.parser_version,
        "ocr_confidence": evaluated.ocr_confidence,
        "observed_row": raw_row,
    }
    return payload


def _build_quarantine_row(
    evaluated: _EvaluatedScorecard,
    check: ScorecardCheck,
    observed_json: str,
    provenance: Mapping[str, str],
) -> dict[str, Any]:
    return {
        "record_type": RECORD_TYPE_SCORECARD_ATTACHMENT,
        "record_key": evaluated.scorecard_id,
        "fight_id": evaluated.matched_fight_id or "",
        "event_id": provenance.get("event_id", ""),
        "red_fighter_id": provenance.get("red_fighter_id", ""),
        "blue_fighter_id": provenance.get("blue_fighter_id", ""),
        "source_provider": provenance.get("source_provider", ""),
        "fight_url": provenance.get("fight_url", ""),
        "event_url": provenance.get("event_url", ""),
        "red_fighter_url": provenance.get("red_fighter_url", ""),
        "blue_fighter_url": provenance.get("blue_fighter_url", ""),
        "red_corner": provenance.get("red_corner", ""),
        "blue_corner": provenance.get("blue_corner", ""),
        "check_code": check.code,
        "severity": check.severity,
        "check_result": check.result,
        "propagation_target": PROPAGATION_TARGET_SCORECARD_ATTACHMENT,
        "detail": check.detail,
        "observed": observed_json,
        "scorecard_id": evaluated.scorecard_id,
        "source_image": evaluated.source_image,
        "source_url": evaluated.source_url,
        "parser_version": evaluated.parser_version,
        "ocr_confidence": evaluated.ocr_confidence,
    }


def _build_attachment_row(
    evaluated: _EvaluatedScorecard,
    fight_ref: _FightRef,
    record_state: str,
) -> dict[str, Any]:
    aligned_red = evaluated.aligned_red_totals
    aligned_blue = evaluated.aligned_blue_totals
    return {
        "record_type": RECORD_TYPE_SCORECARD_ATTACHMENT,
        "record_key": evaluated.scorecard_id,
        "fight_id": evaluated.matched_fight_id,
        "record_state": record_state,
        "check_results": _serialize_checks(evaluated.checks),
        "scorecard_id": evaluated.scorecard_id,
        "scorecard_match_status": MATCH_STATUS_UNIQUE,
        "scorecard_orientation": evaluated.orientation,
        "orientation_evidence": _json_dumps(evaluated.orientation_evidence or {}),
        "fight_red_fighter_name": _plain_json(fight_ref.red_name_raw),
        "fight_blue_fighter_name": _plain_json(fight_ref.blue_name_raw),
        "fight_event_date": _plain_json(fight_ref.event_date_raw),
        "normalized_event_date": evaluated.norm_date,
        "fight_outcome": _plain_json(evaluated.fight_outcome),
        "scorecard_red_fighter_name": _plain_json(evaluated.raw_red_name),
        "scorecard_blue_fighter_name": _plain_json(evaluated.raw_blue_name),
        "scorecard_event_date": _plain_json(evaluated.raw_date),
        "original_red_fighter_total_pts": _plain_json(evaluated.raw_red_scores),
        "original_blue_fighter_total_pts": _plain_json(evaluated.raw_blue_scores),
        "red_fighter_total_pts": (
            format_judge_totals(aligned_red) if aligned_red is not None else ""
        ),
        "blue_fighter_total_pts": (
            format_judge_totals(aligned_blue) if aligned_blue is not None else ""
        ),
        "scorecard_outcome": evaluated.scorecard_outcome,
        "source_image": evaluated.source_image,
        "source_url": evaluated.source_url,
        "parser_version": evaluated.parser_version,
        "benchmark_version": evaluated.benchmark_version,
        "ocr_confidence": evaluated.ocr_confidence,
        "source_record_state": evaluated.source_record_state or "",
        "coalesced_scorecard_ids": ";".join(evaluated.coalesced_scorecard_ids),
    }


def _empty_frame(columns: Sequence[str]) -> pd.DataFrame:
    return pd.DataFrame(columns=list(columns))


# ---------------------------------------------------------------------------
# Public boundary
# ---------------------------------------------------------------------------


def attach_scorecards_to_trusted_fights(
    trusted_fights: pd.DataFrame,
    scorecards: Any,
    certified_rounds: pd.DataFrame | None = None,
) -> ScorecardAttachmentResult:
    """Attach uniquely matched, audited scorecards to trusted fight totals.

    Parameters
    ----------
    trusted_fights:
        Trusted fight-total records with ``fight_id``, ``red_fighter_name``,
        ``blue_fighter_name``, and ``event_date``.  If ``record_state`` exists,
        ``valid`` and ``warning`` rows are kept and ``quarantined`` rows are
        excluded from candidate matching and merged output.
    scorecards:
        Normalized/parsed OCR scorecard data as a DataFrame, flat mapping,
        ``ScorecardObservation``, ``dataclasses.asdict(observation)``,
        ``observation.to_dict()``, or a sequence of observations.  Nested
        ``raw``/``normalized``/``evidence`` payloads and judge-total aliases
        are flattened; missing or malformed fields are quarantined rather than
        raised when records are processed.
    certified_rounds:
        Optional certified per-round frame.  Scorecard failures never alter it;
        it is returned unchanged as a passthrough convenience.

    Returns
    -------
    ScorecardAttachmentResult
        ``merged`` starts from the trusted fights and adds scorecard attachment
        columns; ``attachments`` holds accepted audited match rows;
        ``quarantine`` holds scorecard-attachment-only quarantine rows;
        ``checks`` holds every emitted check outcome.
    """

    if certified_rounds is not None and not isinstance(certified_rounds, pd.DataFrame):
        raise TypeError("certified_rounds must be a pandas DataFrame or None")

    scorecard_rows = _normalize_scorecards_input(scorecards)
    trusted = _prepare_trusted_fights(trusted_fights)
    fight_refs = _build_fight_refs(trusted)
    fight_refs_by_index: dict[int, _FightRef] = {
        ref.row_index: ref for ref in fight_refs
    }

    evaluated: list[_EvaluatedScorecard] = []
    seen_scorecard_ids: set[str] = set()
    for position, row_dict in enumerate(scorecard_rows):
        scorecard_id = _build_scorecard_id(row_dict, position, seen_scorecard_ids)
        evaluated.append(
            _evaluate_scorecard(position, scorecard_id, row_dict, fight_refs)
        )

    _resolve_duplicate_attachments(evaluated)

    # Build checks, quarantine, and accepted rows in deterministic input order.
    check_rows: list[dict[str, Any]] = []
    quarantine_rows: list[dict[str, Any]] = []
    accepted_by_fight_id: dict[str, dict[str, Any]] = {}
    rejected_by_fight_id: dict[str, list[tuple[_EvaluatedScorecard, str]]] = {}

    for record in evaluated:
        record_state = _record_state_for(record)
        for check in record.checks:
            check_rows.append(
                {
                    "scorecard_id": record.scorecard_id,
                    "record_type": RECORD_TYPE_SCORECARD_ATTACHMENT,
                    "check_code": check.code,
                    "severity": check.severity,
                    "check_result": check.result,
                    "detail": check.detail,
                    "reason": check.reason,
                }
            )

        if record_state == RECORD_STATE_QUARANTINED:
            failed_checks = [
                check
                for check in record.checks
                if check.result == CHECK_RESULT_FAIL
            ]
            observed_json = _json_dumps(_observed_payload(record))
            provenance = _empty_provenance()
            if (
                record.matched_fight_id is not None
                and record.matched_fight_row_index is not None
            ):
                matched_ref = fight_refs_by_index.get(record.matched_fight_row_index)
                provenance = _fight_provenance(matched_ref.row if matched_ref else None)
            for check in failed_checks:
                quarantine_rows.append(
                    _build_quarantine_row(record, check, observed_json, provenance)
                )
            if record.matched_fight_id is not None:
                rejected_by_fight_id.setdefault(record.matched_fight_id, []).append(
                    (record, MATCH_STATUS_UNIQUE)
                )
            elif record.match_status == MATCH_STATUS_AMBIGUOUS:
                for candidate_fight_id in record.candidate_fight_ids:
                    rejected_by_fight_id.setdefault(candidate_fight_id, []).append(
                        (record, MATCH_STATUS_AMBIGUOUS)
                    )
        elif record.coalesced_into is not None:
            # Identical duplicate observation was deterministically coalesced
            # into another accepted scorecard for the same unique fight.
            continue
        elif record.match_status == MATCH_STATUS_UNIQUE and record.matched_fight_id is not None:
            if record.matched_fight_row_index is None:
                continue
            fight_ref = fight_refs_by_index[record.matched_fight_row_index]
            accepted_by_fight_id[record.matched_fight_id] = _build_attachment_row(
                record, fight_ref, record_state
            )

    # Start merged output from trusted fight totals and attach explicit states.
    merged = trusted.copy()
    merged_row_count = len(merged)
    merge_values: dict[str, list[Any]] = {
        column: [] for column in MERGED_SCORECARD_COLUMNS
    }

    for row_index in range(merged_row_count):
        fight_ref = fight_refs_by_index[row_index]
        fight_id = fight_ref.fight_id
        base: dict[str, Any] = {
            "scorecard_id": None,
            "scorecard_attachment_status": ATTACHMENT_STATUS_ABSENT,
            "scorecard_match_status": MATCH_STATUS_NONE,
            "scorecard_record_state": None,
            "scorecard_orientation": None,
            "scorecard_orientation_evidence": None,
            "scorecard_quarantine_ids": None,
            "scorecard_quarantine_codes": None,
            "scorecard_check_results": "",
            "scorecard_source_image": None,
            "scorecard_source_url": None,
            "scorecard_parser_version": None,
            "scorecard_ocr_confidence": None,
            "red_fighter_total_pts": None,
            "blue_fighter_total_pts": None,
        }

        accepted = (
            None
            if fight_ref.is_legacy_fallback
            else accepted_by_fight_id.get(fight_id)
        )
        if accepted is not None:
            base.update(
                {
                    "scorecard_id": accepted["scorecard_id"],
                    "scorecard_attachment_status": ATTACHMENT_STATUS_ATTACHED,
                    "scorecard_match_status": accepted["scorecard_match_status"],
                    "scorecard_record_state": accepted["record_state"],
                    "scorecard_orientation": accepted["scorecard_orientation"],
                    "scorecard_orientation_evidence": accepted["orientation_evidence"],
                    "scorecard_check_results": accepted["check_results"],
                    "scorecard_source_image": accepted["source_image"] or None,
                    "scorecard_source_url": accepted["source_url"] or None,
                    "scorecard_parser_version": accepted["parser_version"] or None,
                    "scorecard_ocr_confidence": accepted["ocr_confidence"],
                    "red_fighter_total_pts": accepted["red_fighter_total_pts"],
                    "blue_fighter_total_pts": accepted["blue_fighter_total_pts"],
                }
            )
        else:
            rejected = (
                None
                if fight_ref.is_legacy_fallback
                else rejected_by_fight_id.get(fight_id)
            )
            if rejected:
                rejected_sorted = sorted(
                    rejected, key=lambda item: item[0].scorecard_id
                )
                quarantine_ids = sorted(
                    {record.scorecard_id for record, _ in rejected_sorted}
                )
                rejected_failed_checks: list[ScorecardCheck] = []
                quarantine_codes: set[str] = set()
                orientation: str | None = None
                orientation_evidence_json: str | None = None
                for record, _match_status in rejected_sorted:
                    for check in record.checks:
                        if check.result == CHECK_RESULT_FAIL:
                            rejected_failed_checks.append(check)
                            quarantine_codes.add(check.code)
                    if orientation is None and record.orientation is not None:
                        orientation = record.orientation
                        orientation_evidence_json = _json_dumps(
                            record.orientation_evidence or {}
                        )
                match_statuses = [
                    status for _record, status in rejected_sorted
                ]
                match_status = (
                    MATCH_STATUS_UNIQUE
                    if MATCH_STATUS_UNIQUE in match_statuses
                    else MATCH_STATUS_AMBIGUOUS
                )
                first_record = rejected_sorted[0][0]
                base.update(
                    {
                        "scorecard_attachment_status": ATTACHMENT_STATUS_QUARANTINED,
                        "scorecard_match_status": match_status,
                        "scorecard_record_state": RECORD_STATE_QUARANTINED,
                        "scorecard_orientation": orientation,
                        "scorecard_orientation_evidence": orientation_evidence_json,
                        "scorecard_quarantine_ids": ";".join(quarantine_ids),
                        "scorecard_quarantine_codes": ";".join(sorted(quarantine_codes)),
                        "scorecard_check_results": _serialize_checks(
                            rejected_failed_checks
                        ),
                        "scorecard_source_image": first_record.source_image or None,
                        "scorecard_source_url": first_record.source_url or None,
                        "scorecard_parser_version": first_record.parser_version or None,
                        "scorecard_ocr_confidence": first_record.ocr_confidence,
                    }
                )

        for column in MERGED_SCORECARD_COLUMNS:
            merge_values[column].append(base[column])

    if merged_row_count == 0:
        for column in MERGED_SCORECARD_COLUMNS:
            merged[column] = pd.Series(index=merged.index, dtype="object")
    else:
        for column in MERGED_SCORECARD_COLUMNS:
            merged[column] = merge_values[column]

    accepted_rows = [
        accepted_by_fight_id[fight_refs_by_index[index].fight_id]
        for index in range(merged_row_count)
        if fight_refs_by_index[index].fight_id in accepted_by_fight_id
    ]
    attachments_frame = (
        pd.DataFrame(accepted_rows, columns=list(ATTACHMENT_COLUMNS))
        if accepted_rows
        else _empty_frame(ATTACHMENT_COLUMNS)
    )
    quarantine_frame = (
        pd.DataFrame(quarantine_rows, columns=list(QUARANTINE_COLUMNS))
        if quarantine_rows
        else _empty_frame(QUARANTINE_COLUMNS)
    )
    checks_frame = (
        pd.DataFrame(check_rows, columns=list(CHECK_COLUMNS))
        if check_rows
        else _empty_frame(CHECK_COLUMNS)
    )

    return ScorecardAttachmentResult(
        merged=merged,
        attachments=attachments_frame,
        quarantine=quarantine_frame,
        checks=checks_frame,
        certified_rounds=(
            certified_rounds.copy() if certified_rounds is not None else None
        ),
    )


__all__ = [
    "ATTACHMENT_COLUMNS",
    "ATTACHMENT_STATUS_ABSENT",
    "ATTACHMENT_STATUS_ATTACHED",
    "ATTACHMENT_STATUS_QUARANTINED",
    "CHECK_COLUMNS",
    "CHECK_RESULT_FAIL",
    "CHECK_RESULT_NOT_CHECKED",
    "CHECK_RESULT_PASS",
    "DEFAULT_MIN_OCR_CONFIDENCE",
    "MAX_JUDGE_TOTAL",
    "MATCH_STATUS_AMBIGUOUS",
    "MATCH_STATUS_NONE",
    "MATCH_STATUS_UNAVAILABLE",
    "MATCH_STATUS_UNIQUE",
    "MATCH_STATUS_UNMATCHED",
    "MERGED_SCORECARD_COLUMNS",
    "NORMATIVE_QUARANTINE_COLUMNS",
    "ORIENTATION_DIRECT",
    "ORIENTATION_REVERSED",
    "PROPAGATION_TARGET_SCORECARD_ATTACHMENT",
    "QUARANTINE_COLUMNS",
    "RECORD_STATE_QUARANTINED",
    "RECORD_STATE_VALID",
    "RECORD_STATE_WARNING",
    "RECORD_TYPE_SCORECARD_ATTACHMENT",
    "SCORECARD_CHECK_CODES",
    "SCORECARD_CHECK_SEVERITY",
    "SCORECARD_JUDGE_TOTALS_VALID",
    "SCORECARD_MATCH_MISMATCH",
    "SCORECARD_MATCH_UNIQUE",
    "SCORECARD_OCR_CONFIDENCE",
    "SCORECARD_OCR_STRUCTURE",
    "ScorecardAttachmentResult",
    "ScorecardCheck",
    "attach_scorecards_to_trusted_fights",
    "derive_scorecard_outcome",
    "format_judge_totals",
    "normalize_event_date",
    "normalize_fighter_name",
    "normalize_judge_totals",
]
