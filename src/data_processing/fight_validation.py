"""Central validation boundary for normalized fight totals (Issue #17).

This module turns normalized UFCStats fight-total observations into:

- machine-readable per-check results with stable codes, severity, and an
  explicit reason for every ``not_checked`` result;
- exactly one ``record_state`` per fight total: ``valid``, ``warning`` or
  ``quarantined`` (``not_checked`` is only a check result);
- a trusted all-bouts frame that retains warning records, excludes
  quarantined records, and preserves all four canonical outcomes;
- quarantine records that retain the source key, provenance, failed checks,
  observed values, and propagation target;
- the untouched raw input frame for audit and repair.

No source value is clipped, imputed, or silently corrected.  Placeholder
values stay placeholders and invalid observations remain visible in the
quarantine/raw evidence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import numbers
import re
from typing import Any, Literal, Mapping, Sequence, cast

import pandas as pd  # type: ignore[import-untyped]

from .fidelity_contract import (
    CHECK_DEFINITIONS,
    CHECK_RESULTS_COLUMN,
    CORNER_BLUE,
    CORNER_RED,
    EVENT_ID_COLUMN,
    FIGHT_ID_COLUMN,
    FIGHT_URL_COLUMN,
    IDENTITY_PROVENANCE_COLUMNS,
    IDENTITY_STATUS_COLUMN,
    LEGACY_IDENTITY_COLUMNS,
    QUALITY_COLUMNS,
    QUARANTINE_COLUMNS,
    RECORD_STATE_COLUMN,
    RED_CORNER_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    BLUE_CORNER_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
    SOURCE_PROVIDER_COLUMN,
    CheckCode,
    CheckRecord,
    CheckResult,
    FightOutcome,
    IdentityStatus,
    NotCheckedReason,
    PropagationTarget,
    QuarantineRecord,
    RecordState,
    RecordType,
    RoundReconciliationStatus,
    Severity as ContractSeverity,
    aggregate_record_state,
    build_quarantine_record,
    fight_record_key,
    is_missing_value,
    is_valid_identifier,
    normalize_result_marker,
    serialize_checks,
)


# ---------------------------------------------------------------------------
# Normative vocabularies (derived from the shared fidelity contract)
# ---------------------------------------------------------------------------

CANONICAL_OUTCOMES: frozenset[str] = frozenset(outcome.value for outcome in FightOutcome)
CHECK_RESULTS: tuple[str, ...] = tuple(result.value for result in CheckResult)
SEVERITIES: tuple[str, ...] = tuple(severity.value for severity in ContractSeverity)
RECORD_STATES: tuple[str, ...] = tuple(state.value for state in RecordState)
NOT_CHECKED_REASONS: tuple[str, ...] = tuple(reason.value for reason in NotCheckedReason)
ROUND_RECONCILIATION_STATUSES: tuple[str, ...] = tuple(
    status.value for status in RoundReconciliationStatus
)

CheckResultValue = Literal["pass", "fail", "not_checked"]
Severity = Literal["hard", "warning"]
RecordStateValue = Literal["valid", "warning", "quarantined"]
NotCheckedReasonValue = Literal["not_applicable", "evidence_unavailable"]

STABLE_IDENTITY_STATUS = IdentityStatus.STABLE.value
LEGACY_FALLBACK_STATUS = IdentityStatus.LEGACY_FALLBACK.value
INVALID_IDENTITY_STATUS = IdentityStatus.INVALID.value
VALID_IDENTITY_STATUSES: frozenset[str] = frozenset(
    {STABLE_IDENTITY_STATUS, LEGACY_FALLBACK_STATUS}
)

DECISIVE_OUTCOMES: frozenset[str] = frozenset({"red_win", "blue_win"})

SUPPORTED_RESULT_PAIRS: dict[tuple[str, str], str] = {
    ("W", "L"): "red_win",
    ("L", "W"): "blue_win",
    ("D", "D"): "draw",
    ("NC", "NC"): "no_contest",
}

PROVENANCE_FIELDS: tuple[str, ...] = IDENTITY_PROVENANCE_COLUMNS + (
    "source",
    "red_fighter_name",
    "blue_fighter_name",
    "event_date",
    "event_name",
    "event_location",
)

_BREAKDOWN_PARTS: tuple[str, ...] = (
    "head",
    "body",
    "leg",
    "distance",
    "clinch",
    "ground",
)
_TARGET_PARTS: tuple[str, ...] = ("head", "body", "leg")
_POSITION_PARTS: tuple[str, ...] = ("distance", "clinch", "ground")
_CORNERS: tuple[str, ...] = ("red", "blue")

RATIO_FIELDS: tuple[str, ...] = tuple(
    f"{corner}_fighter_{suffix}"
    for corner in _CORNERS
    for suffix in (
        ("sig_str", "total_str", "TD")
        + tuple(f"sig_str_{part}" for part in _BREAKDOWN_PARTS)
    )
)
COUNT_FIELDS: tuple[str, ...] = tuple(
    f"{corner}_fighter_{suffix}"
    for corner in _CORNERS
    for suffix in ("KD", "sub_att", "rev")
)
CONTROL_FIELDS: tuple[str, ...] = tuple(f"{corner}_fighter_ctrl" for corner in _CORNERS)
PERCENTAGE_FIELDS: tuple[str, ...] = tuple(
    f"{corner}_fighter_{suffix}"
    for corner in _CORNERS
    for suffix in (
        ("sig_str_pct", "TD_pct")
        + tuple(f"sig_str_{part}_pct" for part in _BREAKDOWN_PARTS)
    )
)

# ---------------------------------------------------------------------------
# Stable check codes and their fixed severities (single source: contract)
# ---------------------------------------------------------------------------

CHECK_SEVERITIES: dict[str, Severity] = {
    code.value: ContractSeverity(definition.severity.value).value
    for code, definition in CHECK_DEFINITIONS.items()
}

# Hard failures in this set are identity/canonical-outcome defects and
# propagate to dependent round sets as well as derived fight-total outputs.
IDENTITY_OR_OUTCOME_CODES: frozenset[str] = frozenset(
    {
        CheckCode.FIGHT_ID_REQUIRED.value,
        CheckCode.IDENTITY_STATUS_VALID.value,
        CheckCode.EVENT_ID_REQUIRED.value,
        CheckCode.RED_FIGHTER_ID_REQUIRED.value,
        CheckCode.BLUE_FIGHTER_ID_REQUIRED.value,
        CheckCode.FIGHTER_IDS_DISTINCT.value,
        CheckCode.FIGHTER_NAMES_REQUIRED.value,
        CheckCode.EVENT_DATE_REQUIRED.value,
        CheckCode.LEGACY_FALLBACK_KEY_REQUIRED.value,
        CheckCode.FIGHT_ID_CONFLICT.value,
        CheckCode.FIGHT_OUTCOME_SUPPORTED.value,
        CheckCode.RESULT_MARKER_SUPPORTED.value,
        CheckCode.FIGHT_OUTCOME_CONSISTENT.value,
    }
)

PROPAGATION_TARGET_FIGHT_TOTAL = PropagationTarget.FIGHT_TOTAL.value
PROPAGATION_TARGET_IDENTITY = PropagationTarget.DEPENDENT_RECORDS.value
PROPAGATION_TARGET_MISMATCH = PropagationTarget.FIGHT_TOTAL_AND_ROUND_SET.value
PROPAGATION_TARGETS_FIGHT_TOTAL: tuple[str, ...] = (
    "all_bouts_fight_totals",
    "decisive_only",
    "merged_scorecards",
)
PROPAGATION_TARGETS_IDENTITY: tuple[str, ...] = (
    "all_bouts_fight_totals",
    "decisive_only",
    "merged_scorecards",
    "dependent_round_sets",
    "certified_per_round",
)
PROPAGATION_TARGETS_MISMATCH: tuple[str, ...] = PROPAGATION_TARGETS_IDENTITY

_MISSING_TOKENS: frozenset[str] = frozenset(
    {"", "-", "--", "---", "none", "nan", "null", "<na>"}
)
_RATIO_PATTERN = re.compile(r"([+-]?\d+)\s+of\s+([+-]?\d+)", re.IGNORECASE)
_INTEGER_PATTERN = re.compile(r"[+-]?\d+")
_NUMBER_PATTERN = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_TIME_MMSS_PATTERN = re.compile(r"(\d+):(\d{2})")
_TIME_HHMMSS_PATTERN = re.compile(r"(\d+):(\d{2}):(\d{2})")
_SCHEDULE_PATTERN = re.compile(
    r"(\d+)\s+Rnd(?:\s*\+\s*(\d*)\s*OT)?\s*\(([\d-]+)\)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FightTotalCheck:
    """One machine-readable fight-total check result."""

    check_code: str
    check_result: CheckResultValue
    severity: Severity
    reason: str | None = None
    observed_values: Mapping[str, Any] = field(default_factory=dict)
    message: str | None = None

    @property
    def code(self) -> str:
        return self.check_code

    @property
    def result(self) -> str:
        return self.check_result

    def to_contract_record(self) -> CheckRecord:
        """Return the canonical fidelity-contract check record."""

        return CheckRecord(
            code=self.check_code,
            result=self.check_result,
            severity=self.severity,
            detail=self.message or "",
            reason=self.reason or "",
        )

    def to_dict(self) -> dict[str, str]:
        """Serialize in the canonical ``fidelity_contract.CheckRecord`` payload shape."""

        return self.to_contract_record().to_dict()


@dataclass(frozen=True)
class FightTotalAssessment:
    """Validation outcome for one fight-total record."""

    source_index: Any
    grain_key: str
    source_key: Mapping[str, Any]
    provenance: Mapping[str, Any]
    identity_status: str
    record_state: RecordStateValue
    round_reconciliation_status: str
    checks: tuple[FightTotalCheck, ...]
    failed_check_codes: tuple[str, ...]
    hard_failure_codes: tuple[str, ...]
    warning_failure_codes: tuple[str, ...]
    not_checked_codes: tuple[str, ...]
    propagation_target: str | None
    propagation_targets: tuple[str, ...]
    observed_values: Mapping[str, Any]

    @property
    def check_results(self) -> str:
        """Canonical serialized ``check_results`` payload for CSV columns."""

        return serialize_checks(
            [check.to_contract_record() for check in self.checks]
        )

    def checks_with_code(self, check_code: str) -> tuple[FightTotalCheck, ...]:
        return tuple(check for check in self.checks if check.check_code == check_code)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_index": _json_safe(self.source_index),
            "grain_key": self.grain_key,
            "source_key": _json_safe(dict(self.source_key)),
            "provenance": _json_safe(dict(self.provenance)),
            "identity_status": self.identity_status,
            "record_state": self.record_state,
            "round_reconciliation_status": self.round_reconciliation_status,
            "check_results": self.check_results,
            "checks": [check.to_dict() for check in self.checks],
            "failed_check_codes": list(self.failed_check_codes),
            "hard_failure_codes": list(self.hard_failure_codes),
            "warning_failure_codes": list(self.warning_failure_codes),
            "not_checked_codes": list(self.not_checked_codes),
            "propagation_target": self.propagation_target,
            "propagation_targets": list(self.propagation_targets),
            "observed_values": _json_safe(dict(self.observed_values)),
        }


@dataclass(frozen=True)
class FightTotalsValidationResult:
    """Result of validating a normalized fight-totals frame."""

    raw: pd.DataFrame
    annotated: pd.DataFrame
    trusted_all_bouts: pd.DataFrame
    quarantined: pd.DataFrame
    assessments: tuple[FightTotalAssessment, ...]
    quarantine_records: tuple[QuarantineRecord, ...]

    @property
    def all_bouts(self) -> pd.DataFrame:
        return self.trusted_all_bouts

    @property
    def valid(self) -> pd.DataFrame:
        return self.trusted_all_bouts.loc[
            self.trusted_all_bouts["record_state"] == "valid"
        ].copy()

    @property
    def warning(self) -> pd.DataFrame:
        return self.trusted_all_bouts.loc[
            self.trusted_all_bouts["record_state"] == "warning"
        ].copy()

    @property
    def counts(self) -> dict[str, int]:
        return {
            "raw_count": len(self.raw),
            "annotated_count": len(self.annotated),
            "trusted_count": len(self.trusted_all_bouts),
            "valid_count": int(
                (self.trusted_all_bouts["record_state"] == "valid").sum()
            ),
            "warning_count": int(
                (self.trusted_all_bouts["record_state"] == "warning").sum()
            ),
            "quarantined_count": int(
                (self.annotated["record_state"] == "quarantined").sum()
            ),
            "coalesced_identical_duplicates": len(self.raw) - len(self.annotated),
            "quarantine_record_count": len(self.quarantine_records),
        }

    def quarantined_records_for(
        self, grain_key: str
    ) -> tuple[QuarantineRecord, ...]:
        return tuple(
            record
            for record in self.quarantine_records
            if record.record_key == grain_key
        )


# ---------------------------------------------------------------------------
# Small parsing and formatting helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Parsed:
    status: Literal["ok", "missing", "malformed"]
    value: Any = None
    extra: Any = None


@dataclass(frozen=True)
class _Schedule:
    regulation_rounds: int
    round_limits_seconds: tuple[int, ...]
    time_format: str

    @property
    def max_rounds(self) -> int:
        return len(self.round_limits_seconds)


def _is_missing(value: Any) -> bool:
    if is_missing_value(value):
        return True
    if isinstance(value, str):
        return value.strip().lower() in _MISSING_TOKENS
    return False


def _is_null(value: Any) -> bool:
    """Return True only for null/NaN sentinels, never for source placeholders."""

    return is_missing_value(value)


def _plain_value(value: Any) -> Any:
    if is_missing_value(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _plain_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_value(item) for item in value]
    if hasattr(value, "item"):
        try:
            return value.item()
        except (TypeError, ValueError):
            pass
    return value


def _json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return _plain_value(value)


def _text_value(value: Any) -> str | None:
    if _is_missing(value):
        return None
    return str(value).strip()


def _identifier_value(value: Any) -> str | None:
    """Return a normalized identifier only when it is present and non-placeholder."""

    if not is_valid_identifier(value):
        return None
    return str(value).strip()


def _parse_integer(value: Any) -> _Parsed:
    if _is_missing(value):
        return _Parsed("missing")
    if isinstance(value, bool):
        return _Parsed("malformed")
    if isinstance(value, numbers.Integral):
        return _Parsed("ok", int(value))
    if isinstance(value, numbers.Real):
        numeric = float(value)
        if math.isfinite(numeric) and numeric.is_integer():
            return _Parsed("ok", int(numeric))
        return _Parsed("malformed")
    if isinstance(value, str):
        text = value.strip()
        if _INTEGER_PATTERN.fullmatch(text):
            return _Parsed("ok", int(text))
    return _Parsed("malformed")


def _parse_ratio(value: Any) -> _Parsed:
    if _is_missing(value):
        return _Parsed("missing")
    if not isinstance(value, str):
        return _Parsed("malformed")
    match = _RATIO_PATTERN.fullmatch(value.strip())
    if match is None:
        return _Parsed("malformed")
    landed = int(match.group(1))
    attempted = int(match.group(2))
    return _Parsed("ok", landed, attempted)


def _parse_number(value: Any) -> _Parsed:
    if _is_missing(value):
        return _Parsed("missing")
    if isinstance(value, bool):
        return _Parsed("malformed")
    if isinstance(value, numbers.Real):
        numeric = float(value)
        if math.isfinite(numeric):
            return _Parsed("ok", numeric)
        return _Parsed("malformed")
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            text = text[:-1].strip()
        if _NUMBER_PATTERN.fullmatch(text):
            return _Parsed("ok", float(text))
    return _Parsed("malformed")


def _parse_time_seconds(value: Any) -> _Parsed:
    if _is_missing(value):
        return _Parsed("missing")
    if isinstance(value, bool):
        return _Parsed("malformed")
    if isinstance(value, numbers.Integral):
        return _Parsed("ok", int(value))
    if isinstance(value, numbers.Real):
        numeric = float(value)
        if math.isfinite(numeric) and numeric.is_integer():
            return _Parsed("ok", int(numeric))
        return _Parsed("malformed")
    if isinstance(value, str):
        text = value.strip()
        mmss = _TIME_MMSS_PATTERN.fullmatch(text)
        if mmss is not None:
            minutes = int(mmss.group(1))
            seconds = int(mmss.group(2))
            if seconds >= 60:
                return _Parsed("malformed")
            return _Parsed("ok", minutes * 60 + seconds)
        hhmmss = _TIME_HHMMSS_PATTERN.fullmatch(text)
        if hhmmss is not None:
            hours = int(hhmmss.group(1))
            minutes = int(hhmmss.group(2))
            seconds = int(hhmmss.group(3))
            if minutes >= 60 or seconds >= 60:
                return _Parsed("malformed")
            return _Parsed("ok", hours * 3600 + minutes * 60 + seconds)
    return _Parsed("malformed")


def _parse_schedule(value: Any) -> _Schedule | None:
    if _is_missing(value):
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    match = _SCHEDULE_PATTERN.fullmatch(text)
    if match is None:
        return None
    regulation = int(match.group(1))
    if regulation < 1:
        return None
    ot_group = match.group(2)
    if ot_group is None:
        ot_rounds = 0
    else:
        ot_rounds = int(ot_group) if ot_group else 1
    if ot_rounds < 0:
        return None
    raw_limits = match.group(3).split("-")
    if any(not part.isdigit() for part in raw_limits):
        return None
    limits_minutes = tuple(int(part) for part in raw_limits)
    if any(limit <= 0 for limit in limits_minutes):
        return None
    if len(limits_minutes) != regulation + ot_rounds:
        return None
    return _Schedule(
        regulation_rounds=regulation,
        round_limits_seconds=tuple(limit * 60 for limit in limits_minutes),
        time_format=text,
    )


def _normalize_result_marker(value: Any) -> str | None:
    if _is_missing(value):
        return None
    try:
        return normalize_result_marker(value)
    except ValueError:
        return None


def _parse_boolish(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, numbers.Integral):
        if int(value) in (0, 1):
            return bool(int(value))
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "1", "y"}:
            return True
        if text in {"false", "no", "0", "n"}:
            return False
    return None


def _is_decision_method(method: str) -> bool:
    return "decision" in method.strip().lower()


def _method_category(method: str) -> str:
    normalized = method.strip().lower()
    if "decision" in normalized:
        return "decision"
    if normalized in {"ko/tko", "submission", "tko - doctor's stoppage"}:
        return "stoppage"
    if normalized == "dq":
        return "disqualification"
    if normalized == "could not continue":
        return "could_not_continue"
    if normalized in {"overturned", "other"}:
        return "administrative"
    return "unknown"


def _make_check(
    check_code: str,
    check_result: CheckResultValue,
    *,
    reason: str | None = None,
    observed_values: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> FightTotalCheck:
    if check_code not in CHECK_SEVERITIES:
        raise ValueError(f"Unknown check code: {check_code}")
    if check_result not in CHECK_RESULTS:
        raise ValueError(f"{check_code}: unknown check result {check_result}")
    if check_result == "not_checked" and reason is None:
        raise ValueError(f"{check_code}: not_checked requires a reason")
    if check_result != "not_checked" and reason is not None:
        raise ValueError(f"{check_code}: reason is only valid for not_checked")
    if reason is not None and reason not in NOT_CHECKED_REASONS:
        raise ValueError(f"{check_code}: unsupported not_checked reason {reason}")
    return FightTotalCheck(
        check_code=check_code,
        check_result=check_result,
        severity=CHECK_SEVERITIES[check_code],
        reason=reason,
        observed_values=dict(observed_values or {}),
        message=message,
    )


def _pass(
    check_code: str,
    *,
    observed_values: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> FightTotalCheck:
    return _make_check(
        check_code, "pass", observed_values=observed_values, message=message
    )


def _fail(
    check_code: str,
    *,
    observed_values: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> FightTotalCheck:
    return _make_check(
        check_code, "fail", observed_values=observed_values, message=message
    )


def _not_checked(
    check_code: str,
    reason: str,
    *,
    observed_values: Mapping[str, Any] | None = None,
    message: str | None = None,
) -> FightTotalCheck:
    return _make_check(
        check_code,
        "not_checked",
        reason=reason,
        observed_values=observed_values,
        message=message,
    )


def _row_mapping(row: Mapping[str, Any] | pd.Series) -> dict[str, Any]:
    if isinstance(row, pd.Series):
        return {str(key): value for key, value in row.to_dict().items()}
    return {str(key): value for key, value in row.items()}


def _legacy_key_mapping(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        column: _plain_value(raw.get(column))
        for column in LEGACY_IDENTITY_COLUMNS
    }


def _grain_key(raw: Mapping[str, Any], fight_id: str | None) -> str:
    if fight_id is not None:
        return fight_id
    return fight_record_key(raw)


def _source_key(
    raw: Mapping[str, Any],
    *,
    fight_id: str | None,
    effective_identity_status: str | None,
) -> dict[str, Any]:
    key: dict[str, Any] = {
        "fight_id": fight_id,
        "identity_status": effective_identity_status,
        "event_id": _identifier_value(raw.get("event_id")),
        "red_fighter_id": _identifier_value(raw.get("red_fighter_id")),
        "blue_fighter_id": _identifier_value(raw.get("blue_fighter_id")),
    }
    key.update(_legacy_key_mapping(raw))
    return key


def _source_provider_value(raw: Mapping[str, Any]) -> str:
    for key in (SOURCE_PROVIDER_COLUMN, "source"):
        value = _text_value(raw.get(key))
        if value is not None:
            return value
    return ""


def _provenance(raw: Mapping[str, Any]) -> dict[str, Any]:
    provenance: dict[str, Any] = {}
    for field_name in PROVENANCE_FIELDS:
        if field_name in (SOURCE_PROVIDER_COLUMN, "source"):
            provenance[field_name] = _source_provider_value(raw)
        elif field_name == RED_CORNER_COLUMN:
            provenance[field_name] = _text_value(raw.get(field_name)) or CORNER_RED
        elif field_name == BLUE_CORNER_COLUMN:
            provenance[field_name] = _text_value(raw.get(field_name)) or CORNER_BLUE
        else:
            provenance[field_name] = _plain_value(raw.get(field_name))
    return provenance


def _quarantine_source_row(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize source provenance for ``build_quarantine_record``."""

    row = dict(raw)
    row[FIGHT_ID_COLUMN] = _identifier_value(raw.get(FIGHT_ID_COLUMN)) or ""
    row[EVENT_ID_COLUMN] = _identifier_value(raw.get(EVENT_ID_COLUMN)) or ""
    row[RED_FIGHTER_ID_COLUMN] = _identifier_value(raw.get(RED_FIGHTER_ID_COLUMN)) or ""
    row[BLUE_FIGHTER_ID_COLUMN] = _identifier_value(raw.get(BLUE_FIGHTER_ID_COLUMN)) or ""
    row[SOURCE_PROVIDER_COLUMN] = _source_provider_value(raw)
    row[FIGHT_URL_COLUMN] = _text_value(raw.get(FIGHT_URL_COLUMN)) or ""
    row["event_url"] = _text_value(raw.get("event_url")) or ""
    row["red_fighter_url"] = _text_value(raw.get("red_fighter_url")) or ""
    row["blue_fighter_url"] = _text_value(raw.get("blue_fighter_url")) or ""
    row[RED_CORNER_COLUMN] = _text_value(raw.get(RED_CORNER_COLUMN)) or CORNER_RED
    row[BLUE_CORNER_COLUMN] = _text_value(raw.get(BLUE_CORNER_COLUMN)) or CORNER_BLUE
    return row


def _percent_placeholder_allowed(
    percentage_field: str, ratio_parses: Mapping[str, _Parsed]
) -> bool:
    corner = percentage_field.split("_fighter_", 1)[0]
    if percentage_field.endswith("_sig_str_pct"):
        ratio = ratio_parses.get(f"{corner}_fighter_sig_str")
        return (
            ratio is not None
            and ratio.status == "ok"
            and ratio.extra is not None
            and int(ratio.extra) == 0
        )
    if percentage_field.endswith("_TD_pct"):
        ratio = ratio_parses.get(f"{corner}_fighter_TD")
        return (
            ratio is not None
            and ratio.status == "ok"
            and ratio.extra is not None
            and int(ratio.extra) == 0
        )
    if percentage_field.endswith("_pct") and "_sig_str_" in percentage_field:
        ratio = ratio_parses.get(f"{corner}_fighter_sig_str")
        return (
            ratio is not None
            and ratio.status == "ok"
            and ratio.value is not None
            and int(ratio.value) == 0
        )
    return False


# ---------------------------------------------------------------------------
# Single-record validation
# ---------------------------------------------------------------------------


def validate_fight_total(
    row: Mapping[str, Any] | pd.Series,
    *,
    source_index: Any = None,
) -> FightTotalAssessment:
    """Validate one normalized fight-total record without cross-row context.

    Duplicate stable ``fight_id`` conflicts are a batch concern; use
    :func:`validate_fight_totals` for frames so conflicts are detected and
    every conflicting version is quarantined.
    """

    return _validate_row(_row_mapping(row), source_index=source_index, conflict=False)


def _validate_row(
    raw: Mapping[str, Any],
    *,
    source_index: Any,
    conflict: bool,
) -> FightTotalAssessment:
    checks: list[FightTotalCheck] = []

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------
    fight_id_raw = raw.get("fight_id")
    fight_id = _identifier_value(fight_id_raw)
    fight_id_present = fight_id is not None

    status_raw = raw.get("identity_status")
    status_text = _text_value(status_raw)
    identity_violations: dict[str, Any] = {}
    if status_text is None:
        if fight_id_present:
            effective_status: str | None = STABLE_IDENTITY_STATUS
        else:
            effective_status = None
            identity_violations["identity_status"] = _plain_value(status_raw)
    elif status_text not in VALID_IDENTITY_STATUSES:
        effective_status = status_text
        identity_violations["identity_status"] = status_text
    else:
        effective_status = status_text
        if status_text == STABLE_IDENTITY_STATUS and not fight_id_present:
            identity_violations["fight_id"] = "stable identity requires fight_id"
        if status_text == LEGACY_FALLBACK_STATUS and fight_id_present:
            identity_violations["fight_id"] = (
                "legacy_fallback is reserved for pre-ID rows without fight_id"
            )

    is_legacy_fallback = (
        effective_status == LEGACY_FALLBACK_STATUS and not fight_id_present
    )
    if identity_violations or effective_status is None:
        resolved_identity_status = INVALID_IDENTITY_STATUS
    elif is_legacy_fallback:
        resolved_identity_status = LEGACY_FALLBACK_STATUS
    elif effective_status == STABLE_IDENTITY_STATUS and fight_id_present:
        resolved_identity_status = STABLE_IDENTITY_STATUS
    else:
        resolved_identity_status = INVALID_IDENTITY_STATUS
    grain_key = _grain_key(raw, fight_id)

    if identity_violations:
        checks.append(
            _fail(
                "IDENTITY_STATUS_VALID",
                observed_values={
                    "identity_status": _plain_value(status_raw),
                    "fight_id": _plain_value(fight_id_raw),
                    "violations": identity_violations,
                },
            )
        )
    else:
        checks.append(
            _pass(
                "IDENTITY_STATUS_VALID",
                observed_values={
                    "identity_status": effective_status,
                    "fight_id": fight_id,
                },
            )
        )

    if is_legacy_fallback:
        checks.append(
            _not_checked(
                "FIGHT_ID_REQUIRED",
                "not_applicable",
                observed_values={
                    "fight_id": None,
                    "identity_status": LEGACY_FALLBACK_STATUS,
                },
            )
        )
    elif fight_id_present:
        checks.append(
            _pass("FIGHT_ID_REQUIRED", observed_values={"fight_id": fight_id})
        )
    else:
        checks.append(
            _fail(
                "FIGHT_ID_REQUIRED",
                observed_values={"fight_id": _plain_value(fight_id_raw)},
            )
        )

    def _required_id_check(field_name: str, check_code: str) -> None:
        value = _identifier_value(raw.get(field_name))
        if is_legacy_fallback:
            checks.append(
                _not_checked(
                    check_code,
                    "not_applicable",
                    observed_values={
                        field_name: _plain_value(raw.get(field_name)),
                        "identity_status": LEGACY_FALLBACK_STATUS,
                    },
                )
            )
        elif value is not None:
            checks.append(_pass(check_code, observed_values={field_name: value}))
        else:
            checks.append(
                _fail(
                    check_code,
                    observed_values={field_name: _plain_value(raw.get(field_name))},
                )
            )

    _required_id_check("event_id", "EVENT_ID_REQUIRED")
    _required_id_check("red_fighter_id", "RED_FIGHTER_ID_REQUIRED")
    _required_id_check("blue_fighter_id", "BLUE_FIGHTER_ID_REQUIRED")

    red_id = _identifier_value(raw.get("red_fighter_id"))
    blue_id = _identifier_value(raw.get("blue_fighter_id"))
    if red_id is not None and blue_id is not None:
        if red_id == blue_id:
            checks.append(
                _fail(
                    "FIGHTER_IDS_DISTINCT",
                    observed_values={
                        "red_fighter_id": red_id,
                        "blue_fighter_id": blue_id,
                    },
                )
            )
        else:
            checks.append(
                _pass(
                    "FIGHTER_IDS_DISTINCT",
                    observed_values={
                        "red_fighter_id": red_id,
                        "blue_fighter_id": blue_id,
                    },
                )
            )
    elif is_legacy_fallback:
        checks.append(
            _not_checked(
                "FIGHTER_IDS_DISTINCT",
                "not_applicable",
                observed_values={"identity_status": LEGACY_FALLBACK_STATUS},
            )
        )
    else:
        checks.append(
            _not_checked(
                "FIGHTER_IDS_DISTINCT",
                "evidence_unavailable",
                observed_values={
                    "red_fighter_id": red_id,
                    "blue_fighter_id": blue_id,
                },
            )
        )

    missing_names = {
        field_name: _plain_value(raw.get(field_name))
        for field_name in ("red_fighter_name", "blue_fighter_name")
        if _is_missing(raw.get(field_name))
    }
    if missing_names:
        checks.append(
            _fail("FIGHTER_NAMES_REQUIRED", observed_values=missing_names)
        )
    else:
        checks.append(
            _pass(
                "FIGHTER_NAMES_REQUIRED",
                observed_values={
                    "red_fighter_name": raw.get("red_fighter_name"),
                    "blue_fighter_name": raw.get("blue_fighter_name"),
                },
            )
        )

    if _is_missing(raw.get("event_date")):
        checks.append(
            _fail(
                "EVENT_DATE_REQUIRED",
                observed_values={"event_date": _plain_value(raw.get("event_date"))},
            )
        )
    else:
        checks.append(
            _pass(
                "EVENT_DATE_REQUIRED",
                observed_values={"event_date": raw.get("event_date")},
            )
        )

    if not is_legacy_fallback:
        checks.append(
            _not_checked(
                "LEGACY_FALLBACK_KEY_REQUIRED",
                "not_applicable",
                observed_values={"identity_status": effective_status},
            )
        )
        checks.append(
            _not_checked(
                "IDENTITY_LEGACY_FALLBACK",
                "not_applicable",
                observed_values={"identity_status": effective_status},
            )
        )
    else:
        missing_legacy = {
            column: _plain_value(raw.get(column))
            for column in LEGACY_IDENTITY_COLUMNS
            if not is_valid_identifier(raw.get(column))
        }
        if missing_legacy:
            checks.append(
                _fail(
                    "LEGACY_FALLBACK_KEY_REQUIRED",
                    observed_values={
                        "missing_fields": missing_legacy,
                        "legacy_key": _legacy_key_mapping(raw),
                    },
                )
            )
        else:
            checks.append(
                _pass(
                    "LEGACY_FALLBACK_KEY_REQUIRED",
                    observed_values={"legacy_key": _legacy_key_mapping(raw)},
                )
            )
        checks.append(
            _fail(
                "IDENTITY_LEGACY_FALLBACK",
                observed_values={
                    "grain_key": grain_key,
                    "identity_status": LEGACY_FALLBACK_STATUS,
                },
            )
        )

    if conflict:
        checks.append(
            _fail(
                "FIGHT_ID_CONFLICT",
                observed_values={"fight_id": fight_id},
            )
        )
    elif is_legacy_fallback:
        checks.append(
            _not_checked(
                "FIGHT_ID_CONFLICT",
                "not_applicable",
                observed_values={"identity_status": LEGACY_FALLBACK_STATUS},
            )
        )
    elif fight_id is not None:
        checks.append(
            _pass("FIGHT_ID_CONFLICT", observed_values={"fight_id": fight_id})
        )
    else:
        checks.append(
            _not_checked(
                "FIGHT_ID_CONFLICT",
                "evidence_unavailable",
                observed_values={"fight_id": None},
            )
        )

    # ------------------------------------------------------------------
    # Outcome and method
    # ------------------------------------------------------------------
    outcome_raw = raw.get("fight_outcome")
    outcome = _text_value(outcome_raw)
    outcome_is_canonical = outcome in CANONICAL_OUTCOMES
    if outcome_is_canonical:
        checks.append(
            _pass(
                "FIGHT_OUTCOME_SUPPORTED",
                observed_values={"fight_outcome": outcome},
            )
        )
    else:
        checks.append(
            _fail(
                "FIGHT_OUTCOME_SUPPORTED",
                observed_values={"fight_outcome": _plain_value(outcome_raw)},
            )
        )

    red_marker_norm = _normalize_result_marker(raw.get("red_fighter_result"))
    blue_marker_norm = _normalize_result_marker(raw.get("blue_fighter_result"))
    marker_violations: dict[str, Any] = {}
    if red_marker_norm is None:
        marker_violations["red_fighter_result"] = _plain_value(
            raw.get("red_fighter_result")
        )
    if blue_marker_norm is None:
        marker_violations["blue_fighter_result"] = _plain_value(
            raw.get("blue_fighter_result")
        )
    derived_outcome: str | None = None
    if not marker_violations:
        assert red_marker_norm is not None and blue_marker_norm is not None
        derived_outcome = SUPPORTED_RESULT_PAIRS.get(
            (red_marker_norm, blue_marker_norm)
        )
        if derived_outcome is None:
            marker_violations["pair"] = f"{red_marker_norm}/{blue_marker_norm}"

    markers_valid = not marker_violations
    if marker_violations:
        checks.append(
            _fail(
                "RESULT_MARKER_SUPPORTED",
                observed_values={
                    "red_fighter_result": _plain_value(
                        raw.get("red_fighter_result")
                    ),
                    "blue_fighter_result": _plain_value(
                        raw.get("blue_fighter_result")
                    ),
                    "violations": marker_violations,
                },
            )
        )
    else:
        checks.append(
            _pass(
                "RESULT_MARKER_SUPPORTED",
                observed_values={
                    "red_fighter_result": red_marker_norm,
                    "blue_fighter_result": blue_marker_norm,
                    "derived_outcome": derived_outcome,
                },
            )
        )

    if markers_valid and outcome_is_canonical:
        assert derived_outcome is not None and outcome is not None
        if derived_outcome == outcome:
            checks.append(
                _pass(
                    "FIGHT_OUTCOME_CONSISTENT",
                    observed_values={
                        "derived_outcome": derived_outcome,
                        "fight_outcome": outcome,
                    },
                )
            )
        else:
            checks.append(
                _fail(
                    "FIGHT_OUTCOME_CONSISTENT",
                    observed_values={
                        "derived_outcome": derived_outcome,
                        "fight_outcome": outcome,
                    },
                )
            )
    else:
        checks.append(
            _not_checked(
                "FIGHT_OUTCOME_CONSISTENT",
                "evidence_unavailable",
                observed_values={
                    "derived_outcome": derived_outcome,
                    "fight_outcome": outcome,
                },
            )
        )

    method_raw = raw.get("method")
    method = _text_value(method_raw)
    if method is None:
        checks.append(
            _fail(
                "METHOD_PRESENT",
                observed_values={"method": _plain_value(method_raw)},
            )
        )
    else:
        checks.append(_pass("METHOD_PRESENT", observed_values={"method": method}))

    if method is None or not outcome_is_canonical:
        checks.append(
            _not_checked(
                "METHOD_OUTCOME_CONSISTENT",
                "evidence_unavailable",
                observed_values={
                    "method": method,
                    "fight_outcome": outcome,
                },
            )
        )
    else:
        category = _method_category(method)
        if category == "unknown":
            checks.append(
                _not_checked(
                    "METHOD_OUTCOME_CONSISTENT",
                    "evidence_unavailable",
                    observed_values={
                        "method": method,
                        "fight_outcome": outcome,
                        "method_category": category,
                    },
                )
            )
        else:
            assert outcome is not None
            incompatible = (
                outcome == "draw" and category == "stoppage"
            ) or (
                outcome in DECISIVE_OUTCOMES
                and category == "could_not_continue"
            )
            observed = {
                "method": method,
                "fight_outcome": outcome,
                "method_category": category,
            }
            if incompatible:
                checks.append(
                    _fail("METHOD_OUTCOME_CONSISTENT", observed_values=observed)
                )
            else:
                checks.append(
                    _pass("METHOD_OUTCOME_CONSISTENT", observed_values=observed)
                )

    # ------------------------------------------------------------------
    # Metrics and percentages
    # ------------------------------------------------------------------
    ratio_parses: dict[str, _Parsed] = {
        field_name: _parse_ratio(raw.get(field_name))
        for field_name in RATIO_FIELDS
    }
    count_parses: dict[str, _Parsed] = {
        field_name: _parse_integer(raw.get(field_name))
        for field_name in COUNT_FIELDS
    }
    control_parses: dict[str, _Parsed] = {
        field_name: _parse_time_seconds(raw.get(field_name))
        for field_name in CONTROL_FIELDS
    }
    percentage_parses: dict[str, _Parsed] = {
        field_name: _parse_number(raw.get(field_name))
        for field_name in PERCENTAGE_FIELDS
    }
    round_parse = _parse_integer(raw.get("round"))
    elapsed_parse = _parse_time_seconds(raw.get("time"))
    schedule = _parse_schedule(raw.get("time_format"))

    malformed_ratios = {
        field_name: _plain_value(raw.get(field_name))
        for field_name, parsed in ratio_parses.items()
        if parsed.status == "malformed"
    }
    missing_ratios = [
        field_name
        for field_name, parsed in ratio_parses.items()
        if parsed.status == "missing"
    ]
    if malformed_ratios:
        checks.append(
            _fail("RATIO_SYNTAX_VALID", observed_values=malformed_ratios)
        )
    elif missing_ratios:
        checks.append(
            _not_checked(
                "RATIO_SYNTAX_VALID",
                "evidence_unavailable",
                observed_values={
                    "missing_fields": {
                        field_name: _plain_value(raw.get(field_name))
                        for field_name in missing_ratios
                    }
                },
            )
        )
    else:
        checks.append(
            _pass(
                "RATIO_SYNTAX_VALID",
                observed_values={"validated_fields": len(RATIO_FIELDS)},
            )
        )

    malformed_counts = {
        field_name: _plain_value(raw.get(field_name))
        for field_name, parsed in count_parses.items()
        if parsed.status == "malformed"
    }
    missing_counts = [
        field_name
        for field_name, parsed in count_parses.items()
        if parsed.status == "missing"
    ]
    if malformed_counts:
        checks.append(
            _fail("COUNT_INTEGER_VALID", observed_values=malformed_counts)
        )
    elif missing_counts:
        checks.append(
            _not_checked(
                "COUNT_INTEGER_VALID",
                "evidence_unavailable",
                observed_values={
                    "missing_fields": {
                        field_name: _plain_value(raw.get(field_name))
                        for field_name in missing_counts
                    }
                },
            )
        )
    else:
        checks.append(
            _pass(
                "COUNT_INTEGER_VALID",
                observed_values={"validated_fields": len(COUNT_FIELDS)},
            )
        )

    legitimate_pct_placeholders: dict[str, Any] = {}
    missing_pct_fields: dict[str, Any] = {}
    malformed_pct_fields: dict[str, Any] = {}
    for field_name, parsed in percentage_parses.items():
        if parsed.status == "ok":
            continue
        raw_value = _plain_value(raw.get(field_name))
        if parsed.status == "missing" and _percent_placeholder_allowed(
            field_name, ratio_parses
        ):
            legitimate_pct_placeholders[field_name] = raw_value
        elif parsed.status == "missing":
            missing_pct_fields[field_name] = raw_value
        else:
            malformed_pct_fields[field_name] = raw_value

    missing_metric_fields: dict[str, Any] = {}
    for field_name in missing_ratios:
        missing_metric_fields[field_name] = _plain_value(raw.get(field_name))
    for field_name in missing_counts:
        missing_metric_fields[field_name] = _plain_value(raw.get(field_name))
    for field_name, parsed in control_parses.items():
        if parsed.status == "missing":
            missing_metric_fields[field_name] = _plain_value(raw.get(field_name))
    missing_metric_fields.update(missing_pct_fields)

    if missing_metric_fields:
        checks.append(
            _fail(
                "FIGHT_TOTAL_METRIC_PRESENT",
                observed_values={
                    "missing_fields": missing_metric_fields,
                    "zero_denominator_placeholders": legitimate_pct_placeholders,
                },
            )
        )
    else:
        checks.append(
            _pass(
                "FIGHT_TOTAL_METRIC_PRESENT",
                observed_values={
                    "zero_denominator_placeholders": legitimate_pct_placeholders
                },
            )
        )

    # Non-negative numeric values across ratios, counts, percentages,
    # control time, elapsed time, and finish round.
    numeric_values: dict[str, int | float] = {}
    numeric_unavailable: list[str] = []
    for field_name, parsed in ratio_parses.items():
        if parsed.status == "ok":
            numeric_values[f"{field_name}:landed"] = int(parsed.value)
            numeric_values[f"{field_name}:attempted"] = int(parsed.extra)
        else:
            numeric_unavailable.append(field_name)
    for field_name, parsed in count_parses.items():
        if parsed.status == "ok":
            numeric_values[field_name] = int(parsed.value)
        else:
            numeric_unavailable.append(field_name)
    for field_name, parsed in percentage_parses.items():
        if parsed.status == "ok":
            numeric_values[field_name] = float(parsed.value)
        elif field_name not in legitimate_pct_placeholders:
            numeric_unavailable.append(field_name)
    for field_name, parsed in control_parses.items():
        if parsed.status == "ok":
            numeric_values[field_name] = int(parsed.value)
        else:
            numeric_unavailable.append(field_name)
    if round_parse.status == "ok":
        numeric_values["round"] = int(round_parse.value)
    else:
        numeric_unavailable.append("round")
    if elapsed_parse.status == "ok":
        numeric_values["time"] = int(elapsed_parse.value)
    else:
        numeric_unavailable.append("time")

    negatives = {
        field_name: value
        for field_name, value in numeric_values.items()
        if value < 0
    }
    if negatives:
        checks.append(
            _fail("VALUE_NON_NEGATIVE", observed_values={"negative_values": negatives})
        )
    elif numeric_unavailable:
        checks.append(
            _not_checked(
                "VALUE_NON_NEGATIVE",
                "evidence_unavailable",
                observed_values={"unavailable_fields": sorted(set(numeric_unavailable))},
            )
        )
    else:
        checks.append(
            _pass(
                "VALUE_NON_NEGATIVE",
                observed_values={"validated_values": len(numeric_values)},
            )
        )

    # Landed <= attempted for every ratio pair.
    landed_violations: dict[str, Any] = {}
    ratio_unavailable: list[str] = []
    for field_name, parsed in ratio_parses.items():
        if parsed.status != "ok":
            ratio_unavailable.append(field_name)
            continue
        landed = int(parsed.value)
        attempted = int(parsed.extra)
        if landed > attempted:
            landed_violations[field_name] = {
                "observed": _plain_value(raw.get(field_name)),
                "landed": landed,
                "attempted": attempted,
            }
    if landed_violations:
        checks.append(
            _fail("LANDED_LE_ATTEMPTED", observed_values=landed_violations)
        )
    elif ratio_unavailable:
        checks.append(
            _not_checked(
                "LANDED_LE_ATTEMPTED",
                "evidence_unavailable",
                observed_values={"unavailable_fields": sorted(ratio_unavailable)},
            )
        )
    else:
        checks.append(
            _pass(
                "LANDED_LE_ATTEMPTED",
                observed_values={"validated_pairs": len(ratio_parses)},
            )
        )

    def _decomposition_check(
        check_code: str, parts: Sequence[str]
    ) -> FightTotalCheck:
        violations: dict[str, Any] = {}
        unavailable: list[str] = []
        evaluated = 0
        for corner in _CORNERS:
            sig_field = f"{corner}_fighter_sig_str"
            sig_parse = ratio_parses[sig_field]
            part_fields = [f"{corner}_fighter_sig_str_{part}" for part in parts]
            part_parses = [ratio_parses[field_name] for field_name in part_fields]
            if sig_parse.status != "ok" or any(
                parsed.status != "ok" for parsed in part_parses
            ):
                unavailable.append(corner)
                continue
            assert sig_parse.value is not None and sig_parse.extra is not None
            sig_landed = int(sig_parse.value)
            sig_attempted = int(sig_parse.extra)
            part_landed = sum(int(parsed.value) for parsed in part_parses)
            part_attempted = sum(int(parsed.extra) for parsed in part_parses)
            observed = {
                "corner": corner,
                "significant_strikes": {
                    "landed": sig_landed,
                    "attempted": sig_attempted,
                },
                "components": {
                    "landed": part_landed,
                    "attempted": part_attempted,
                },
            }
            if sig_landed != part_landed:
                violations.setdefault(corner, []).append(
                    {**observed, "kind": "landed"}
                )
            if sig_attempted != part_attempted:
                violations.setdefault(corner, []).append(
                    {**observed, "kind": "attempted"}
                )
            evaluated += 1
        if violations:
            return _fail(check_code, observed_values=violations)
        if unavailable:
            return _not_checked(
                check_code,
                "evidence_unavailable",
                observed_values={"unavailable_corners": unavailable},
            )
        if evaluated == 0:
            return _not_checked(
                check_code, "evidence_unavailable", observed_values={}
            )
        return _pass(
            check_code, observed_values={"evaluated_corners": evaluated}
        )

    checks.append(
        _decomposition_check("SIG_STR_TARGET_RECONCILIATION", _TARGET_PARTS)
    )
    checks.append(
        _decomposition_check("SIG_STR_POSITION_RECONCILIATION", _POSITION_PARTS)
    )

    # Control time parse and non-negative already covered; validate syntax.
    malformed_control = {
        field_name: _plain_value(raw.get(field_name))
        for field_name, parsed in control_parses.items()
        if parsed.status == "malformed"
    }
    missing_control = [
        field_name
        for field_name, parsed in control_parses.items()
        if parsed.status == "missing"
    ]
    if malformed_control:
        checks.append(
            _fail("CONTROL_TIME_VALID", observed_values=malformed_control)
        )
    elif missing_control:
        checks.append(
            _not_checked(
                "CONTROL_TIME_VALID",
                "evidence_unavailable",
                observed_values={
                    "missing_fields": {
                        field_name: _plain_value(raw.get(field_name))
                        for field_name in missing_control
                    }
                },
            )
        )
    else:
        checks.append(
            _pass(
                "CONTROL_TIME_VALID",
                observed_values={
                    f"{field_name}_seconds": int(parsed.value)
                    for field_name, parsed in control_parses.items()
                },
            )
        )

    # Percentage parseability.
    if malformed_pct_fields:
        checks.append(
            _fail("PERCENTAGE_PARSEABLE", observed_values=malformed_pct_fields)
        )
    elif missing_pct_fields:
        checks.append(
            _not_checked(
                "PERCENTAGE_PARSEABLE",
                "evidence_unavailable",
                observed_values={"missing_fields": missing_pct_fields},
            )
        )
    else:
        checks.append(
            _pass(
                "PERCENTAGE_PARSEABLE",
                observed_values={
                    "zero_denominator_placeholders": legitimate_pct_placeholders
                },
            )
        )

    # Percentage range.
    pct_violations = {
        field_name: float(parsed.value)
        for field_name, parsed in percentage_parses.items()
        if parsed.status == "ok"
        and not (0.0 <= float(parsed.value) <= 100.0)
    }
    numeric_pct_count = sum(
        1
        for parsed in percentage_parses.values()
        if parsed.status == "ok"
    )
    if pct_violations:
        checks.append(
            _fail("PERCENTAGE_IN_RANGE", observed_values=pct_violations)
        )
    elif missing_pct_fields or malformed_pct_fields:
        checks.append(
            _not_checked(
                "PERCENTAGE_IN_RANGE",
                "evidence_unavailable",
                observed_values={
                    "missing_fields": missing_pct_fields,
                    "malformed_fields": malformed_pct_fields,
                },
            )
        )
    elif numeric_pct_count == 0:
        checks.append(
            _not_checked(
                "PERCENTAGE_IN_RANGE",
                "not_applicable",
                observed_values={
                    "zero_denominator_placeholders": legitimate_pct_placeholders
                },
            )
        )
    else:
        checks.append(
            _pass(
                "PERCENTAGE_IN_RANGE",
                observed_values={"validated_percentages": numeric_pct_count},
            )
        )

    # Zero-denominator percentage semantics for sig_str_pct and TD_pct.
    zero_denom_pairs: tuple[tuple[str, str], ...] = (
        ("red_fighter_sig_str", "red_fighter_sig_str_pct"),
        ("blue_fighter_sig_str", "blue_fighter_sig_str_pct"),
        ("red_fighter_TD", "red_fighter_TD_pct"),
        ("blue_fighter_TD", "blue_fighter_TD_pct"),
    )
    zero_denom_violations: dict[str, Any] = {}
    zero_denom_observed: dict[str, Any] = {}
    zero_denom_evaluated = 0
    zero_denom_unavailable = False
    for ratio_field, pct_field in zero_denom_pairs:
        ratio_parse = ratio_parses[ratio_field]
        pct_parse = percentage_parses[pct_field]
        if ratio_parse.status != "ok":
            zero_denom_unavailable = True
            continue
        landed = int(ratio_parse.value)
        attempted = int(ratio_parse.extra)
        if attempted != 0:
            continue
        zero_denom_evaluated += 1
        if landed != 0:
            zero_denom_violations[ratio_field] = {
                "observed": _plain_value(raw.get(ratio_field)),
                "landed": landed,
                "attempted": attempted,
            }
            continue
        if pct_parse.status == "missing":
            zero_denom_observed[pct_field] = {
                "observed": _plain_value(raw.get(pct_field)),
                "percentage_state": "unavailable_placeholder",
            }
        elif pct_parse.status == "ok":
            if float(pct_parse.value) != 0.0:
                zero_denom_violations[pct_field] = {
                    "observed": _plain_value(raw.get(pct_field)),
                    "landed": landed,
                    "attempted": attempted,
                    "expected_percentage": 0,
                }
            else:
                zero_denom_observed[pct_field] = {
                    "observed": _plain_value(raw.get(pct_field)),
                    "percentage_state": "reported_zero",
                }
        else:
            zero_denom_unavailable = True
    if zero_denom_violations:
        checks.append(
            _fail(
                "ZERO_DENOMINATOR_PERCENTAGE",
                observed_values=zero_denom_violations,
            )
        )
    elif zero_denom_unavailable:
        checks.append(
            _not_checked(
                "ZERO_DENOMINATOR_PERCENTAGE",
                "evidence_unavailable",
                observed_values={"observed_zero_denominator": zero_denom_observed},
            )
        )
    elif zero_denom_evaluated == 0:
        checks.append(
            _not_checked(
                "ZERO_DENOMINATOR_PERCENTAGE",
                "not_applicable",
                observed_values={},
            )
        )
    else:
        checks.append(
            _pass(
                "ZERO_DENOMINATOR_PERCENTAGE",
                observed_values={"zero_denominator_values": zero_denom_observed},
            )
        )

    # Percentage recomputation from counts using floor(100 * landed / attempted).
    recompute_violations: dict[str, Any] = {}
    recompute_evaluated = 0
    recompute_unavailable = False
    for corner in _CORNERS:
        for ratio_suffix, pct_field in (
            ("sig_str", f"{corner}_fighter_sig_str_pct"),
            ("TD", f"{corner}_fighter_TD_pct"),
        ):
            ratio_field = f"{corner}_fighter_{ratio_suffix}"
            ratio_parse = ratio_parses[ratio_field]
            pct_parse = percentage_parses[pct_field]
            if ratio_parse.status != "ok":
                recompute_unavailable = True
                continue
            landed = int(ratio_parse.value)
            attempted = int(ratio_parse.extra)
            if attempted <= 0:
                continue
            if pct_parse.status != "ok":
                recompute_unavailable = True
                continue
            expected = (100 * landed) // attempted
            observed_pct = float(pct_parse.value)
            if abs(observed_pct - expected) > 1e-9:
                recompute_violations[pct_field] = {
                    "observed": _plain_value(raw.get(pct_field)),
                    "expected": expected,
                    "landed": landed,
                    "attempted": attempted,
                }
            recompute_evaluated += 1

        sig_field = f"{corner}_fighter_sig_str"
        sig_parse = ratio_parses[sig_field]
        if sig_parse.status != "ok":
            recompute_unavailable = True
        else:
            sig_landed = int(sig_parse.value)
            for part in _BREAKDOWN_PARTS:
                part_field = f"{corner}_fighter_sig_str_{part}"
                pct_field = f"{corner}_fighter_sig_str_{part}_pct"
                part_parse = ratio_parses[part_field]
                pct_parse = percentage_parses[pct_field]
                if sig_landed <= 0:
                    continue
                if part_parse.status != "ok":
                    recompute_unavailable = True
                    continue
                if pct_parse.status != "ok":
                    recompute_unavailable = True
                    continue
                part_landed = int(part_parse.value)
                expected = (100 * part_landed) // sig_landed
                observed_pct = float(pct_parse.value)
                if abs(observed_pct - expected) > 1e-9:
                    recompute_violations[pct_field] = {
                        "observed": _plain_value(raw.get(pct_field)),
                        "expected": expected,
                        "landed": part_landed,
                        "significant_strikes_landed": sig_landed,
                    }
                recompute_evaluated += 1

    if recompute_violations:
        checks.append(
            _fail(
                "PERCENTAGE_MATCHES_COUNTS",
                observed_values=recompute_violations,
            )
        )
    elif recompute_unavailable:
        checks.append(
            _not_checked(
                "PERCENTAGE_MATCHES_COUNTS",
                "evidence_unavailable",
                observed_values={},
            )
        )
    elif recompute_evaluated == 0:
        checks.append(
            _not_checked(
                "PERCENTAGE_MATCHES_COUNTS",
                "not_applicable",
                observed_values={},
            )
        )
    else:
        checks.append(
            _pass(
                "PERCENTAGE_MATCHES_COUNTS",
                observed_values={"evaluated_percentages": recompute_evaluated},
            )
        )

    # ------------------------------------------------------------------
    # Finish round, elapsed time, schedule, control duration
    # ------------------------------------------------------------------
    if round_parse.status == "missing":
        checks.append(
            _fail(
                "FINISH_ROUND_PRESENT",
                observed_values={"round": _plain_value(raw.get("round"))},
            )
        )
    else:
        checks.append(
            _pass(
                "FINISH_ROUND_PRESENT",
                observed_values={"round": _plain_value(raw.get("round"))},
            )
        )

    if round_parse.status == "missing":
        checks.append(
            _not_checked(
                "FINISH_ROUND_VALID",
                "evidence_unavailable",
                observed_values={"round": _plain_value(raw.get("round"))},
            )
        )
    elif round_parse.status == "malformed":
        checks.append(
            _fail(
                "FINISH_ROUND_VALID",
                observed_values={"round": _plain_value(raw.get("round"))},
            )
        )
    else:
        finish_round = int(round_parse.value)
        if finish_round < 1:
            checks.append(
                _fail(
                    "FINISH_ROUND_VALID",
                    observed_values={"round": finish_round},
                )
            )
        else:
            checks.append(
                _pass(
                    "FINISH_ROUND_VALID",
                    observed_values={"round": finish_round},
                )
            )

    if elapsed_parse.status == "missing":
        checks.append(
            _fail(
                "ELAPSED_TIME_PRESENT",
                observed_values={"time": _plain_value(raw.get("time"))},
            )
        )
    else:
        checks.append(
            _pass(
                "ELAPSED_TIME_PRESENT",
                observed_values={"time": _plain_value(raw.get("time"))},
            )
        )

    if elapsed_parse.status == "missing":
        checks.append(
            _not_checked(
                "ELAPSED_TIME_VALID",
                "evidence_unavailable",
                observed_values={"time": _plain_value(raw.get("time"))},
            )
        )
    elif elapsed_parse.status == "malformed":
        checks.append(
            _fail(
                "ELAPSED_TIME_VALID",
                observed_values={"time": _plain_value(raw.get("time"))},
            )
        )
    else:
        elapsed_seconds = int(elapsed_parse.value)
        if elapsed_seconds < 0:
            checks.append(
                _fail(
                    "ELAPSED_TIME_VALID",
                    observed_values={"time_seconds": elapsed_seconds},
                )
            )
        else:
            checks.append(
                _pass(
                    "ELAPSED_TIME_VALID",
                    observed_values={"time_seconds": elapsed_seconds},
                )
            )

    if schedule is None:
        checks.append(
            _not_checked(
                "SCHEDULED_ROUNDS_AVAILABLE",
                "evidence_unavailable",
                observed_values={"time_format": _plain_value(raw.get("time_format"))},
            )
        )
    else:
        checks.append(
            _pass(
                "SCHEDULED_ROUNDS_AVAILABLE",
                observed_values={
                    "time_format": schedule.time_format,
                    "regulation_rounds": schedule.regulation_rounds,
                    "max_rounds": schedule.max_rounds,
                    "round_limits_seconds": list(schedule.round_limits_seconds),
                },
            )
        )

    finish_round_value: int | None = (
        int(round_parse.value) if round_parse.status == "ok" else None
    )
    elapsed_seconds_value: int | None = (
        int(elapsed_parse.value)
        if elapsed_parse.status == "ok" and int(elapsed_parse.value) >= 0
        else None
    )

    if schedule is not None and finish_round_value is not None:
        if 1 <= finish_round_value <= schedule.max_rounds:
            checks.append(
                _pass(
                    "ROUND_WITHIN_SCHEDULE",
                    observed_values={
                        "round": finish_round_value,
                        "max_rounds": schedule.max_rounds,
                        "time_format": schedule.time_format,
                    },
                )
            )
        else:
            checks.append(
                _fail(
                    "ROUND_WITHIN_SCHEDULE",
                    observed_values={
                        "round": finish_round_value,
                        "max_rounds": schedule.max_rounds,
                        "time_format": schedule.time_format,
                    },
                )
            )
    else:
        checks.append(
            _not_checked(
                "ROUND_WITHIN_SCHEDULE",
                "evidence_unavailable",
                observed_values={
                    "round": finish_round_value,
                    "time_format": _plain_value(raw.get("time_format")),
                },
            )
        )

    if (
        schedule is not None
        and finish_round_value is not None
        and 1 <= finish_round_value <= schedule.max_rounds
        and elapsed_seconds_value is not None
    ):
        round_limit = schedule.round_limits_seconds[finish_round_value - 1]
        if elapsed_seconds_value <= round_limit:
            checks.append(
                _pass(
                    "ELAPSED_TIME_WITHIN_ROUND",
                    observed_values={
                        "elapsed_seconds": elapsed_seconds_value,
                        "round_limit_seconds": round_limit,
                        "round": finish_round_value,
                    },
                )
            )
        else:
            checks.append(
                _fail(
                    "ELAPSED_TIME_WITHIN_ROUND",
                    observed_values={
                        "elapsed_seconds": elapsed_seconds_value,
                        "round_limit_seconds": round_limit,
                        "round": finish_round_value,
                    },
                )
            )
    else:
        checks.append(
            _not_checked(
                "ELAPSED_TIME_WITHIN_ROUND",
                "evidence_unavailable",
                observed_values={
                    "elapsed_seconds": elapsed_seconds_value,
                    "round": finish_round_value,
                    "time_format": _plain_value(raw.get("time_format")),
                },
            )
        )

    if (
        schedule is not None
        and finish_round_value is not None
        and 1 <= finish_round_value <= schedule.max_rounds
        and elapsed_seconds_value is not None
        and all(parsed.status == "ok" for parsed in control_parses.values())
    ):
        total_duration = (
            sum(schedule.round_limits_seconds[: finish_round_value - 1])
            + elapsed_seconds_value
        )
        red_control = int(control_parses["red_fighter_ctrl"].value)
        blue_control = int(control_parses["blue_fighter_ctrl"].value)
        duration_violations: dict[str, Any] = {}
        if red_control > total_duration:
            duration_violations["red_fighter_ctrl"] = red_control
        if blue_control > total_duration:
            duration_violations["blue_fighter_ctrl"] = blue_control
        if red_control + blue_control > total_duration:
            duration_violations["combined_control_time"] = red_control + blue_control
        if duration_violations:
            checks.append(
                _fail(
                    "CONTROL_TIME_WITHIN_DURATION",
                    observed_values={
                        "violations": duration_violations,
                        "total_duration_seconds": total_duration,
                        "red_control_seconds": red_control,
                        "blue_control_seconds": blue_control,
                    },
                )
            )
        else:
            checks.append(
                _pass(
                    "CONTROL_TIME_WITHIN_DURATION",
                    observed_values={
                        "total_duration_seconds": total_duration,
                        "red_control_seconds": red_control,
                        "blue_control_seconds": blue_control,
                    },
                )
            )
    else:
        checks.append(
            _not_checked(
                "CONTROL_TIME_WITHIN_DURATION",
                "evidence_unavailable",
                observed_values={
                    "control_time_available": all(
                        parsed.status == "ok" for parsed in control_parses.values()
                    ),
                    "elapsed_seconds": elapsed_seconds_value,
                    "round": finish_round_value,
                },
            )
        )

    if method is None:
        checks.append(
            _not_checked(
                "DECISION_FINISH_ROUND",
                "evidence_unavailable",
                observed_values={"method": None},
            )
        )
    elif not _is_decision_method(method):
        checks.append(
            _not_checked(
                "DECISION_FINISH_ROUND",
                "not_applicable",
                observed_values={"method": method},
            )
        )
    elif schedule is None or finish_round_value is None:
        checks.append(
            _not_checked(
                "DECISION_FINISH_ROUND",
                "evidence_unavailable",
                observed_values={
                    "method": method,
                    "round": finish_round_value,
                    "time_format": _plain_value(raw.get("time_format")),
                },
            )
        )
    else:
        decision_observed: dict[str, Any] = {
            "method": method,
            "finish_round": finish_round_value,
            "regulation_rounds": schedule.regulation_rounds,
            "time_format": schedule.time_format,
        }
        if finish_round_value == schedule.regulation_rounds:
            checks.append(
                _pass("DECISION_FINISH_ROUND", observed_values=decision_observed)
            )
        else:
            checks.append(
                _fail("DECISION_FINISH_ROUND", observed_values=decision_observed)
            )

    # ------------------------------------------------------------------
    # Optional round-layer integration
    # ------------------------------------------------------------------
    has_status_column = "round_reconciliation_status" in raw
    explicit_status_value = raw.get("round_reconciliation_status") if has_status_column else None
    explicit_status_present = (
        has_status_column and not _is_missing(explicit_status_value)
    )
    explicit_status_valid = False
    round_status = "unavailable"
    if explicit_status_present:
        status_candidate = str(explicit_status_value).strip()
        if status_candidate in ROUND_RECONCILIATION_STATUSES:
            round_status = status_candidate
            explicit_status_valid = True
            checks.append(
                _pass(
                    "ROUND_RECONCILIATION_STATUS_VALID",
                    observed_values={
                        "round_reconciliation_status": status_candidate
                    },
                )
            )
            status_observed = {
                "round_reconciliation_status": status_candidate
            }
            if status_candidate == "mismatch":
                checks.append(
                    _fail(
                        "ROUND_TOTAL_RECONCILIATION",
                        observed_values=status_observed,
                        message="round-to-total reconciliation reported an exact mismatch",
                    )
                )
            elif status_candidate == "incomplete":
                checks.append(
                    _fail(
                        "ROUND_SET_INCOMPLETE",
                        observed_values=status_observed,
                        message="round set is incomplete; fight totals remain usable with warning",
                    )
                )
            elif status_candidate == "invalid":
                checks.append(
                    _fail(
                        "ROUND_SET_INVALID",
                        observed_values=status_observed,
                        message="round set is invalid; fight totals remain usable with warning",
                    )
                )
            elif status_candidate == "reconciled_with_not_checked":
                checks.append(
                    _not_checked(
                        "ROUND_RECONCILIATION_NOT_CHECKED",
                        "evidence_unavailable",
                        observed_values=status_observed,
                        message="at least one round reconciliation check could not be evaluated",
                    )
                )
        else:
            round_status = "unavailable"
            checks.append(
                _fail(
                    "ROUND_RECONCILIATION_STATUS_VALID",
                    observed_values={
                        "round_reconciliation_status": _plain_value(
                            explicit_status_value
                        )
                    },
                )
            )

    table_available: bool | None = None
    round_table_check_added = False
    if "round_table_available" in raw and not _is_missing(
        raw.get("round_table_available")
    ):
        table_raw = raw.get("round_table_available")
        table_available = _parse_boolish(table_raw)
        if table_available is None:
            checks.append(
                _not_checked(
                    "ROUND_TABLE_MISSING",
                    "evidence_unavailable",
                    observed_values={"round_table_available": _plain_value(table_raw)},
                )
            )
            round_table_check_added = True
            if not explicit_status_valid or round_status in {
                "reconciled",
                "reconciled_with_not_checked",
            }:
                round_status = "unavailable"
        elif table_available is False:
            if not explicit_status_valid or round_status in {
                "reconciled",
                "reconciled_with_not_checked",
            }:
                round_status = "unavailable"

    if (
        not round_table_check_added
        and (
            table_available is False
            or (explicit_status_valid and round_status == "unavailable")
        )
    ):
        checks.append(
            _fail(
                "ROUND_TABLE_MISSING",
                observed_values={
                    "round_reconciliation_status": "unavailable",
                },
            )
        )

    # ------------------------------------------------------------------
    # Record state, codes, and propagation
    # ------------------------------------------------------------------
    hard_failures = tuple(
        check.check_code
        for check in checks
        if check.check_result == "fail" and check.severity == "hard"
    )
    warning_failures = tuple(
        check.check_code
        for check in checks
        if check.check_result == "fail" and check.severity == "warning"
    )
    not_checked_codes = tuple(
        check.check_code
        for check in checks
        if check.check_result == "not_checked"
    )
    contract_checks = [check.to_contract_record() for check in checks]
    record_state = cast(
        RecordStateValue, aggregate_record_state(contract_checks).value
    )

    identity_failure_codes = {
        CheckCode.FIGHT_ID_REQUIRED.value,
        CheckCode.IDENTITY_STATUS_VALID.value,
        CheckCode.EVENT_ID_REQUIRED.value,
        CheckCode.RED_FIGHTER_ID_REQUIRED.value,
        CheckCode.BLUE_FIGHTER_ID_REQUIRED.value,
        CheckCode.FIGHTER_IDS_DISTINCT.value,
        CheckCode.FIGHTER_NAMES_REQUIRED.value,
        CheckCode.EVENT_DATE_REQUIRED.value,
        CheckCode.LEGACY_FALLBACK_KEY_REQUIRED.value,
        CheckCode.FIGHT_ID_CONFLICT.value,
    }
    if any(
        check.check_result == "fail"
        and check.severity == "hard"
        and check.check_code in identity_failure_codes
        for check in checks
    ):
        resolved_identity_status = INVALID_IDENTITY_STATUS

    propagation_target: str | None = None
    propagation_targets: tuple[str, ...] = ()
    if record_state == "quarantined":
        hard_codes_set = set(hard_failures)
        if hard_codes_set & IDENTITY_OR_OUTCOME_CODES:
            propagation_target = PROPAGATION_TARGET_IDENTITY
            propagation_targets = PROPAGATION_TARGETS_IDENTITY
        elif "ROUND_TOTAL_RECONCILIATION" in hard_codes_set:
            propagation_target = PROPAGATION_TARGET_MISMATCH
            propagation_targets = PROPAGATION_TARGETS_MISMATCH
        else:
            propagation_target = PROPAGATION_TARGET_FIGHT_TOTAL
            propagation_targets = PROPAGATION_TARGETS_FIGHT_TOTAL

    source_key = _source_key(
        raw,
        fight_id=fight_id,
        effective_identity_status=resolved_identity_status,
    )
    provenance = _provenance(raw)
    observed_values = {
        key: _plain_value(value) for key, value in raw.items()
    }

    return FightTotalAssessment(
        source_index=source_index,
        grain_key=grain_key,
        source_key=source_key,
        provenance=provenance,
        identity_status=resolved_identity_status,
        record_state=record_state,
        round_reconciliation_status=round_status,
        checks=tuple(checks),
        failed_check_codes=tuple(
            check.check_code for check in checks if check.check_result == "fail"
        ),
        hard_failure_codes=hard_failures,
        warning_failure_codes=warning_failures,
        not_checked_codes=not_checked_codes,
        propagation_target=propagation_target,
        propagation_targets=propagation_targets,
        observed_values=observed_values,
    )


# ---------------------------------------------------------------------------
# Batch validation and frames
# ---------------------------------------------------------------------------


def _signature_value(value: Any) -> Any:
    if value is None:
        return ("__missing__",)
    if isinstance(value, float) and math.isnan(value):
        return ("__missing__",)
    try:
        if not isinstance(value, (list, tuple, dict)) and pd.isna(value):
            return ("__missing__",)
    except (TypeError, ValueError):
        pass
    if isinstance(value, (list, tuple, dict)):
        return ("__container__", repr(value))
    return (type(value).__name__, value)


def _row_signature(row: pd.Series, columns: Sequence[str]) -> tuple[Any, ...]:
    return tuple(_signature_value(row[column]) for column in columns)


def _annotate_frame(
    frame: pd.DataFrame,
    assessments: Sequence[FightTotalAssessment],
) -> pd.DataFrame:
    annotated = frame.copy(deep=True)
    annotated[IDENTITY_STATUS_COLUMN] = [
        assessment.identity_status for assessment in assessments
    ]
    annotated[RECORD_STATE_COLUMN] = [
        assessment.record_state for assessment in assessments
    ]
    annotated[CHECK_RESULTS_COLUMN] = [
        assessment.check_results for assessment in assessments
    ]
    annotated[ROUND_RECONCILIATION_STATUS_COLUMN] = [
        assessment.round_reconciliation_status for assessment in assessments
    ]
    return annotated


def validate_fight_totals(fight_totals: pd.DataFrame) -> FightTotalsValidationResult:
    """Validate normalized fight totals into trusted, warning, and quarantine.

    Identical duplicate stable-``fight_id`` observations are deterministically
    coalesced to the first version while every raw observation remains in
    ``result.raw``.  Conflicting versions sharing a stable ``fight_id`` are all
    quarantined with ``FIGHT_ID_CONFLICT``.
    """

    if not isinstance(fight_totals, pd.DataFrame):
        raise TypeError("validate_fight_totals expects a pandas DataFrame")

    raw = fight_totals.copy(deep=True)
    if raw.empty:
        annotated = raw.copy(deep=True)
        for column in QUALITY_COLUMNS:
            annotated[column] = pd.Series(dtype=object, index=raw.index)
        return FightTotalsValidationResult(
            raw=raw,
            annotated=annotated.copy(deep=True),
            trusted_all_bouts=annotated.copy(deep=True),
            quarantined=annotated.iloc[0:0].copy(deep=True),
            assessments=(),
            quarantine_records=(),
        )

    columns = [str(column) for column in raw.columns]
    row_count = len(raw)
    fight_ids: list[str | None] = []
    for position in range(row_count):
        row = raw.iloc[position]
        fight_id_value = row.get("fight_id") if "fight_id" in raw.columns else None
        fight_ids.append(_identifier_value(fight_id_value))

    groups: dict[str, list[int]] = {}
    for position, fight_id in enumerate(fight_ids):
        if fight_id is not None:
            groups.setdefault(fight_id, []).append(position)

    conflict_ids: set[str] = set()
    coalesced_positions: set[int] = set()
    for fight_id, positions in groups.items():
        if len(positions) <= 1:
            continue
        signatures = {
            _row_signature(raw.iloc[position], columns)
            for position in positions
        }
        if len(signatures) == 1:
            for position in positions[1:]:
                coalesced_positions.add(position)
        else:
            conflict_ids.add(fight_id)

    kept_positions = [
        position
        for position in range(row_count)
        if position not in coalesced_positions
    ]
    kept_frame = raw.iloc[kept_positions].copy(deep=True)

    assessments: list[FightTotalAssessment] = []
    for position in kept_positions:
        row = raw.iloc[position]
        fight_id = fight_ids[position]
        assessments.append(
            _validate_row(
                _row_mapping(row),
                source_index=raw.index[position],
                conflict=fight_id in conflict_ids if fight_id is not None else False,
            )
        )

    annotated = _annotate_frame(kept_frame, assessments)
    trusted_all_bouts = annotated.loc[
        annotated["record_state"] != "quarantined"
    ].copy(deep=True)
    quarantined = annotated.loc[
        annotated["record_state"] == "quarantined"
    ].copy(deep=True)

    quarantine_records: list[QuarantineRecord] = []
    for position, assessment in zip(kept_positions, assessments):
        if assessment.record_state != "quarantined":
            continue
        source_row = _quarantine_source_row(_row_mapping(raw.iloc[position]))
        failed_hard_checks = [
            check
            for check in assessment.checks
            if check.check_result == "fail" and check.severity == "hard"
        ]
        for check in failed_hard_checks:
            quarantine_records.append(
                build_quarantine_record(
                    record_type=RecordType.FIGHT_TOTAL,
                    record_key=assessment.grain_key,
                    check=check.to_contract_record(),
                    propagation_target=assessment.propagation_target
                    or PROPAGATION_TARGET_FIGHT_TOTAL,
                    observed=assessment.observed_values,
                    detail=check.message or "",
                    source_row=source_row,
                )
            )

    return FightTotalsValidationResult(
        raw=raw,
        annotated=annotated,
        trusted_all_bouts=trusted_all_bouts,
        quarantined=quarantined,
        assessments=tuple(assessments),
        quarantine_records=tuple(quarantine_records),
    )


def quarantine_records_to_frame(
    records: Sequence[QuarantineRecord],
) -> pd.DataFrame:
    """Flatten quarantine records into the shared normative schema."""

    rows = [record.to_row() for record in records]
    if not rows:
        return pd.DataFrame(
            {column: pd.Series(dtype=object) for column in QUARANTINE_COLUMNS}
        )
    return pd.DataFrame(rows, columns=list(QUARANTINE_COLUMNS))


def checks_to_frame(checks: Sequence[FightTotalCheck]) -> pd.DataFrame:
    """Flatten check results into a tabular artifact."""

    rows = [
        {
            "check_code": check.check_code,
            "check_result": check.check_result,
            "severity": check.severity,
            "reason": check.reason,
            "observed_values": _json_safe(dict(check.observed_values)),
            "message": check.message,
        }
        for check in checks
    ]
    columns = [
        "check_code",
        "check_result",
        "severity",
        "reason",
        "observed_values",
        "message",
    ]
    if not rows:
        return pd.DataFrame(
            {column: pd.Series(dtype=object) for column in columns}
        )
    return pd.DataFrame(rows, columns=columns)
