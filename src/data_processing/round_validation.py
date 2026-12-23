"""Validate complete per-round fight sets and local round invariants.

A round set is evaluated as the complete observed set of round rows for one
stable ``fight_id``. Individual row success is never enough: sequence,
duplicate-key, local arithmetic, and schedule checks all contribute to one
set-level decision.
"""

from __future__ import annotations

import copy
import math
import numbers
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .fidelity_contract import is_valid_identifier

CHECK_PASS = "pass"
CHECK_FAIL = "fail"
CHECK_NOT_CHECKED = "not_checked"
VALID_CHECK_RESULTS = frozenset({CHECK_PASS, CHECK_FAIL, CHECK_NOT_CHECKED})

SEVERITY_HARD = "hard"
SEVERITY_WARNING = "warning"
VALID_SEVERITIES = frozenset({SEVERITY_HARD, SEVERITY_WARNING})

RECORD_VALID = "valid"
RECORD_WARNING = "warning"
RECORD_QUARANTINED = "quarantined"

STATUS_RECONCILED = "reconciled"
STATUS_RECONCILED_WITH_NOT_CHECKED = "reconciled_with_not_checked"
STATUS_UNAVAILABLE = "unavailable"
STATUS_INCOMPLETE = "incomplete"
STATUS_INVALID = "invalid"
STATUS_MISMATCH = "mismatch"

REASON_NOT_APPLICABLE = "not_applicable"
REASON_EVIDENCE_UNAVAILABLE = "evidence_unavailable"
NOT_CHECKED_REASONS = frozenset({REASON_NOT_APPLICABLE, REASON_EVIDENCE_UNAVAILABLE})

ROUND_FIGHT_ID_REQUIRED = "ROUND_FIGHT_ID_REQUIRED"
ROUND_ROW_FIGHT_ID_MATCH = "ROUND_ROW_FIGHT_ID_MATCH"
ROUND_TABLE_MISSING = "ROUND_TABLE_MISSING"
ROUND_ROW_MALFORMED = "ROUND_ROW_MALFORMED"
ROUND_NUMBER_VALID = "ROUND_NUMBER_VALID"
ROUND_KEY_UNIQUE = "ROUND_KEY_UNIQUE"
ROUND_SEQUENCE_COMPLETE = "ROUND_SEQUENCE_COMPLETE"
ROUND_REQUIRED_FIELDS = "ROUND_REQUIRED_FIELDS"
ROUND_COUNT_VALID = "ROUND_COUNT_VALID"
ROUND_PAIR_PARSE = "ROUND_PAIR_PARSE"
ROUND_PAIR_RANGE = "ROUND_PAIR_RANGE"
ROUND_CONTROL_TIME_VALID = "ROUND_CONTROL_TIME_VALID"
ROUND_PERCENTAGE_VALID = "ROUND_PERCENTAGE_VALID"
ROUND_SIG_STR_DECOMPOSITION = "ROUND_SIG_STR_DECOMPOSITION"
ROUND_FINISH_WITHIN_SCHEDULE = "ROUND_FINISH_WITHIN_SCHEDULE"
ROUND_DECISION_FINISH_ROUND = "ROUND_DECISION_FINISH_ROUND"

ROUND_CHECK_ORDER = (
    ROUND_FIGHT_ID_REQUIRED,
    ROUND_ROW_FIGHT_ID_MATCH,
    ROUND_TABLE_MISSING,
    ROUND_ROW_MALFORMED,
    ROUND_NUMBER_VALID,
    ROUND_KEY_UNIQUE,
    ROUND_SEQUENCE_COMPLETE,
    ROUND_REQUIRED_FIELDS,
    ROUND_COUNT_VALID,
    ROUND_PAIR_PARSE,
    ROUND_PAIR_RANGE,
    ROUND_CONTROL_TIME_VALID,
    ROUND_PERCENTAGE_VALID,
    ROUND_SIG_STR_DECOMPOSITION,
    ROUND_FINISH_WITHIN_SCHEDULE,
    ROUND_DECISION_FINISH_ROUND,
)

PCT_STATE_RECOMPUTED = "recomputed"
PCT_STATE_REPORTED_ZERO = "reported_zero"
PCT_STATE_UNAVAILABLE = "unavailable"

METHOD_STANDARD_DECISION = "standard_decision"
METHOD_EARLY_FINISH_ALLOWED = "early_finish_allowed"
METHOD_UNKNOWN = "unknown"

_PLACEHOLDERS = frozenset({"", "-", "--", "---"})
_PCT_SOURCE_NUMERIC = "numeric"
_PCT_SOURCE_UNAVAILABLE = "unavailable"

_COUNT_FIELDS = (
    ("KD", "knockdowns"),
    ("sub_att", "submission_attempts"),
    ("rev", "reversals"),
)
_PAIR_FIELDS = (
    ("sig_str", "sig_str"),
    ("total_str", "total_str"),
    ("TD", "takedowns"),
    ("sig_str_head", "head"),
    ("sig_str_body", "body"),
    ("sig_str_leg", "leg"),
    ("sig_str_distance", "distance"),
    ("sig_str_clinch", "clinch"),
    ("sig_str_ground", "ground"),
)


@dataclass(frozen=True)
class Check:
    """A single stable-code quality check result."""

    code: str
    severity: str
    result: str
    reason: str | None = None
    detail: str | None = None

    @property
    def check_result(self) -> str:
        """Externally serialized check_result alias."""

        return self.result

    def __post_init__(self) -> None:
        if not self.code:
            raise ValueError("check code is required")
        if self.result not in VALID_CHECK_RESULTS:
            raise ValueError(f"unsupported check result: {self.result}")
        if self.severity not in VALID_SEVERITIES:
            raise ValueError(f"unsupported check severity: {self.severity}")
        if self.result == CHECK_NOT_CHECKED:
            if self.reason not in NOT_CHECKED_REASONS:
                raise ValueError(
                    "not_checked requires a reason of not_applicable or evidence_unavailable"
                )
            if self.severity != SEVERITY_WARNING:
                raise ValueError("not_checked checks are warning-level")
        elif self.reason is not None:
            raise ValueError("only not_checked checks carry a reason")


def is_material_not_checked(check: Check) -> bool:
    """Return whether a check is a material not_checked result."""

    return check.result == CHECK_NOT_CHECKED and check.reason == REASON_EVIDENCE_UNAVAILABLE


def _check_pass(
    code: str,
    severity: str = SEVERITY_HARD,
    detail: str | None = None,
) -> Check:
    return Check(code=code, severity=severity, result=CHECK_PASS, detail=detail)


def _check_fail(
    code: str,
    severity: str = SEVERITY_HARD,
    detail: str | None = None,
) -> Check:
    return Check(code=code, severity=severity, result=CHECK_FAIL, detail=detail)


def _check_not_checked(
    code: str,
    reason: str = REASON_EVIDENCE_UNAVAILABLE,
    detail: str | None = None,
) -> Check:
    return Check(
        code=code,
        severity=SEVERITY_WARNING,
        result=CHECK_NOT_CHECKED,
        reason=reason,
        detail=detail,
    )


def _aggregate_check(
    code: str,
    severity: str,
    failures: list[str],
    unavailable: list[str],
    pass_detail: str | None = None,
) -> Check:
    if failures:
        return _check_fail(code, severity, "; ".join(failures))
    if unavailable:
        return _check_not_checked(
            code, REASON_EVIDENCE_UNAVAILABLE, "; ".join(unavailable)
        )
    return _check_pass(code, severity, pass_detail)


@dataclass(frozen=True)
class QuarantineRecord:
    """Auditable quarantine entry for a single grain and failed check code."""

    record_type: str
    grain_key: Mapping[str, Any]
    check_code: str
    severity: str
    result: str
    observed: Mapping[str, Any]
    source_provenance: Mapping[str, Any]
    propagation_target: str
    detail: str | None = None

    @property
    def check_result(self) -> str:
        """Externally serialized check_result alias."""

        return self.result


@dataclass(frozen=True)
class LandedAttempted:
    """Validated non-negative landed/attempted pair."""

    landed: int
    attempted: int


@dataclass(frozen=True)
class Percentage:
    """Percentage recomputed from counts, preserving 0-of-0 source state."""

    value: int | None
    source_state: str


@dataclass(frozen=True)
class CornerRoundStats:
    """Validated per-round metrics for one fighter corner."""

    knockdowns: int
    significant_strikes: LandedAttempted
    significant_strike_pct: Percentage
    total_strikes: LandedAttempted
    takedowns: LandedAttempted
    takedown_pct: Percentage
    submission_attempts: int
    reversals: int
    control_seconds: int
    head: LandedAttempted
    body: LandedAttempted
    leg: LandedAttempted
    distance: LandedAttempted
    clinch: LandedAttempted
    ground: LandedAttempted


@dataclass(frozen=True)
class ValidatedRound:
    """Locally validated round observation awaiting cross-grain certification."""

    fight_id: str
    round_number: int
    red: CornerRoundStats
    blue: CornerRoundStats
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class RoundSetValidation:
    """Set-level local validation result for one stable fight's round rows."""

    fight_id: str | None
    status: str
    record_state: str
    checks: tuple[Check, ...]
    validated_rounds: tuple[ValidatedRound, ...]
    raw_rounds: tuple[Any, ...]
    quarantine: tuple[QuarantineRecord, ...]
    source_provenance: Mapping[str, Any] = field(default_factory=dict)

    @property
    def hard_failures(self) -> tuple[Check, ...]:
        return tuple(
            check
            for check in self.checks
            if check.result == CHECK_FAIL and check.severity == SEVERITY_HARD
        )

    @property
    def warning_failures(self) -> tuple[Check, ...]:
        return tuple(
            check
            for check in self.checks
            if check.result == CHECK_FAIL and check.severity == SEVERITY_WARNING
        )

    @property
    def material_not_checked(self) -> tuple[Check, ...]:
        return tuple(
            check for check in self.checks if is_material_not_checked(check)
        )

    @property
    def is_quarantined(self) -> bool:
        return self.record_state == RECORD_QUARANTINED

    @property
    def locally_certifiable(self) -> bool:
        return (
            self.status
            in {STATUS_RECONCILED, STATUS_RECONCILED_WITH_NOT_CHECKED}
            and bool(self.validated_rounds)
        )


def _coerce_int(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer value")
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
    raise ValueError(f"not an integer: {value!r}")


def _parse_nonnegative_int(value: object) -> int:
    parsed = _coerce_int(value)
    if parsed < 0:
        raise ValueError(f"negative value: {parsed}")
    return parsed


def _try_positive_int(value: object) -> int | None:
    try:
        parsed = _coerce_int(value)
    except ValueError:
        return None
    if parsed < 1:
        return None
    return parsed


def _parse_pair(value: object) -> tuple[int, int]:
    if isinstance(value, LandedAttempted):
        return value.landed, value.attempted
    if isinstance(value, Mapping):
        if "landed" in value and "attempted" in value:
            return _coerce_int(value["landed"]), _coerce_int(value["attempted"])
        raise ValueError("pair mapping requires landed and attempted")
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return _coerce_int(value[0]), _coerce_int(value[1])
    if isinstance(value, str):
        match = re.fullmatch(
            r"\s*([+-]?\d+)\s+of\s+([+-]?\d+)\s*", value, re.IGNORECASE
        )
        if match:
            return int(match.group(1)), int(match.group(2))
    raise ValueError(f"malformed landed of attempted pair: {value!r}")


def _validate_pair_range(landed: int, attempted: int) -> None:
    if landed < 0 or attempted < 0:
        raise ValueError(f"negative landed/attempted pair: {landed} of {attempted}")
    if landed > attempted:
        raise ValueError(f"landed exceeds attempted: {landed} of {attempted}")


def _parse_control_seconds(value: object) -> int:
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d+", text):
            seconds = int(text)
        else:
            hhmmss = re.fullmatch(r"(\d+):(\d{2}):(\d{2})", text)
            if hhmmss is not None:
                hours = int(hhmmss.group(1))
                minutes = int(hhmmss.group(2))
                secs = int(hhmmss.group(3))
                if minutes >= 60 or secs >= 60:
                    raise ValueError(f"malformed control time: {value!r}")
                seconds = hours * 3600 + minutes * 60 + secs
            else:
                match = re.fullmatch(r"(\d+):([0-5]\d)", text)
                if not match:
                    raise ValueError(f"malformed control time: {value!r}")
                seconds = int(match.group(1)) * 60 + int(match.group(2))
    else:
        seconds = _coerce_int(value)
    if seconds < 0:
        raise ValueError(f"negative control seconds: {seconds}")
    return seconds


def _parse_percentage_source(value: object) -> tuple[str, float | None]:
    if value is None:
        return _PCT_SOURCE_UNAVAILABLE, None
    if isinstance(value, str):
        text = value.strip()
        if text in _PLACEHOLDERS:
            return _PCT_SOURCE_UNAVAILABLE, None
        if text.endswith("%"):
            text = text[:-1].strip()
        try:
            numeric = float(text)
        except ValueError as exc:
            raise ValueError(f"malformed percentage: {value!r}") from exc
        if not math.isfinite(numeric):
            raise ValueError(f"non-finite percentage: {value!r}")
        return _PCT_SOURCE_NUMERIC, numeric
    if isinstance(value, bool):
        raise ValueError(f"malformed percentage: {value!r}")
    if isinstance(value, numbers.Real):
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError(f"non-finite percentage: {value!r}")
        return _PCT_SOURCE_NUMERIC, numeric
    raise ValueError(f"malformed percentage: {value!r}")


def _lookup_required(
    raw: Mapping[str, Any], key: str
) -> tuple[bool, Any]:
    if key not in raw:
        return False, None
    value = raw[key]
    if value is None:
        return False, None
    if isinstance(value, str) and value.strip() in _PLACEHOLDERS:
        return False, None
    return True, value


def _evaluate_percentage(
    pair: LandedAttempted | None,
    raw_value: object,
    label: str,
) -> tuple[Percentage | None, list[str], list[str]]:
    failures: list[str] = []
    unavailable: list[str] = []
    source_kind = _PCT_SOURCE_UNAVAILABLE
    source_value: float | None = None
    try:
        source_kind, source_value = _parse_percentage_source(raw_value)
    except ValueError:
        failures.append(f"{label} source percentage malformed: {raw_value!r}")

    source_in_range = True
    if source_kind == _PCT_SOURCE_NUMERIC and source_value is not None:
        if source_value < 0 or source_value > 100:
            failures.append(
                f"{label} source percentage out of range: {source_value:g}"
            )
            source_in_range = False

    if pair is None:
        if not failures:
            unavailable.append(f"{label} cannot recompute percentage: counts unavailable")
        return None, failures, unavailable

    if pair.attempted > 0:
        derived = (100 * pair.landed) // pair.attempted
        # The published percentage always uses the documented floor rule. A
        # source cell may use nearest-integer rounding instead, so accept
        # either representation when validating the raw source percentage.
        nearest = (200 * pair.landed + pair.attempted) // (2 * pair.attempted)
        if (
            source_kind == _PCT_SOURCE_NUMERIC
            and source_in_range
            and source_value is not None
            and source_value not in {derived, nearest}
        ):
            failures.append(
                f"{label} source percentage {source_value:g} inconsistent "
                f"with counts (recomputed floor {derived})"
            )
        return (
            Percentage(value=derived, source_state=PCT_STATE_RECOMPUTED),
            failures,
            unavailable,
        )

    if source_kind == _PCT_SOURCE_NUMERIC and source_in_range:
        if source_value != 0:
            failures.append(
                f"{label} source percentage {source_value:g} must be 0 for 0 of 0"
            )
            return (
                Percentage(value=None, source_state=PCT_STATE_UNAVAILABLE),
                failures,
                unavailable,
            )
        return (
            Percentage(value=0, source_state=PCT_STATE_REPORTED_ZERO),
            failures,
            unavailable,
        )
    return (
        Percentage(value=None, source_state=PCT_STATE_UNAVAILABLE),
        failures,
        unavailable,
    )


@dataclass
class _CornerValues:
    knockdowns: int | None = None
    sig_str: LandedAttempted | None = None
    significant_strike_pct: Percentage | None = None
    total_str: LandedAttempted | None = None
    takedowns: LandedAttempted | None = None
    takedown_pct: Percentage | None = None
    submission_attempts: int | None = None
    reversals: int | None = None
    control_seconds: int | None = None
    head: LandedAttempted | None = None
    body: LandedAttempted | None = None
    leg: LandedAttempted | None = None
    distance: LandedAttempted | None = None
    clinch: LandedAttempted | None = None
    ground: LandedAttempted | None = None


@dataclass
class _RowParseResult:
    round_number: int | None
    round_number_issue: str | None
    red: _CornerValues = field(default_factory=_CornerValues)
    blue: _CornerValues = field(default_factory=_CornerValues)
    required_issues: list[str] = field(default_factory=list)
    count_issues: list[str] = field(default_factory=list)
    count_unavailable: list[str] = field(default_factory=list)
    pair_parse_issues: list[str] = field(default_factory=list)
    pair_range_issues: list[str] = field(default_factory=list)
    pair_unavailable: list[str] = field(default_factory=list)
    control_issues: list[str] = field(default_factory=list)
    control_unavailable: list[str] = field(default_factory=list)
    percentage_issues: list[str] = field(default_factory=list)
    percentage_unavailable: list[str] = field(default_factory=list)
    decomposition_issues: list[str] = field(default_factory=list)
    decomposition_unavailable: list[str] = field(default_factory=list)


def _parse_round_row(raw: Mapping[str, Any], index: int) -> _RowParseResult:
    raw_round = raw.get("round_number")
    if "round_number" not in raw:
        raw_round = raw.get("round")
    round_number = _try_positive_int(raw_round)
    if round_number is None:
        round_issue: str | None = (
            f"row {index} has invalid or missing round_number: {raw_round!r}"
        )
        label = f"row {index}"
    else:
        round_issue = None
        label = f"round {round_number}"

    result = _RowParseResult(
        round_number=round_number, round_number_issue=round_issue
    )

    for corner in ("red", "blue"):
        values = result.red if corner == "red" else result.blue
        for suffix, attr_name in _COUNT_FIELDS:
            key = f"{corner}_fighter_{suffix}"
            present, value = _lookup_required(raw, key)
            if not present:
                result.required_issues.append(f"{label} {key} missing")
                result.count_unavailable.append(f"{label} {key} missing")
                continue
            try:
                setattr(values, attr_name, _parse_nonnegative_int(value))
            except ValueError:
                result.count_issues.append(f"{label} {key} invalid: {value!r}")

        control_key = f"{corner}_fighter_ctrl"
        present, control_raw = _lookup_required(raw, control_key)
        if not present:
            result.required_issues.append(f"{label} {control_key} missing")
            result.control_unavailable.append(f"{label} {control_key} missing")
        else:
            try:
                values.control_seconds = _parse_control_seconds(control_raw)
            except ValueError:
                result.control_issues.append(
                    f"{label} {control_key} invalid: {control_raw!r}"
                )

        for suffix, attr_name in _PAIR_FIELDS:
            key = f"{corner}_fighter_{suffix}"
            present, value = _lookup_required(raw, key)
            if not present:
                result.required_issues.append(f"{label} {key} missing")
                result.pair_unavailable.append(f"{label} {key} missing")
                continue
            try:
                landed, attempted = _parse_pair(value)
            except ValueError:
                result.pair_parse_issues.append(
                    f"{label} {key} malformed pair: {value!r}"
                )
                continue
            try:
                _validate_pair_range(landed, attempted)
            except ValueError as exc:
                result.pair_range_issues.append(f"{label} {key}: {exc}")
                continue
            setattr(values, attr_name, LandedAttempted(landed, attempted))

        sig_pct, sig_failures, sig_unavailable = _evaluate_percentage(
            values.sig_str,
            raw.get(f"{corner}_fighter_sig_str_pct"),
            f"{label} {corner} sig_str_pct",
        )
        values.significant_strike_pct = sig_pct
        result.percentage_issues.extend(sig_failures)
        result.percentage_unavailable.extend(sig_unavailable)

        td_pct, td_failures, td_unavailable = _evaluate_percentage(
            values.takedowns,
            raw.get(f"{corner}_fighter_TD_pct"),
            f"{label} {corner} TD_pct",
        )
        values.takedown_pct = td_pct
        result.percentage_issues.extend(td_failures)
        result.percentage_unavailable.extend(td_unavailable)

        required_pairs = (
            values.sig_str,
            values.head,
            values.body,
            values.leg,
            values.distance,
            values.clinch,
            values.ground,
        )
        if any(pair is None for pair in required_pairs):
            result.decomposition_unavailable.append(
                f"{label} {corner} significant-strike decomposition unavailable"
            )
            continue

        assert values.sig_str is not None
        assert values.head is not None
        assert values.body is not None
        assert values.leg is not None
        assert values.distance is not None
        assert values.clinch is not None
        assert values.ground is not None

        landed_groups = (
            ("head/body/leg", values.head, values.body, values.leg),
            ("distance/clinch/ground", values.distance, values.clinch, values.ground),
        )
        for group_name, first, second, third in landed_groups:
            for field_name in ("landed", "attempted"):
                group_sum = (
                    getattr(first, field_name)
                    + getattr(second, field_name)
                    + getattr(third, field_name)
                )
                reference = getattr(values.sig_str, field_name)
                if group_sum != reference:
                    result.decomposition_issues.append(
                        f"{label} {corner} {group_name} {field_name} sum "
                        f"{group_sum} != sig_str {field_name} {reference}"
                    )

    return result


def derive_scheduled_rounds(time_format: object) -> int | None:
    """Return scheduled rounds only for a safely interpretable format."""

    if not isinstance(time_format, str):
        return None
    text = time_format.strip()
    if not text or "+" in text or "OT" in text.upper():
        return None
    match = re.fullmatch(
        r"([1-9]\d*)\s+Rnd(?:\s*\([^)]*\))?", text, re.IGNORECASE
    )
    if not match:
        return None
    scheduled = int(match.group(1))
    if scheduled < 1 or scheduled > 5:
        return None
    return scheduled


def _resolve_scheduled_rounds(
    scheduled_rounds: object, time_format: object
) -> int | None:
    if scheduled_rounds is not None:
        if isinstance(scheduled_rounds, bool):
            return None
        try:
            scheduled = _coerce_int(scheduled_rounds)
        except ValueError:
            return None
        if scheduled < 1 or scheduled > 5:
            return None
        return scheduled
    return derive_scheduled_rounds(time_format)


def classify_finish_method(method: object) -> str:
    """Classify whether a finish method is a standard decision or early finish."""

    if not isinstance(method, str):
        return METHOD_UNKNOWN
    text = " ".join(method.strip().lower().split())
    if text in _PLACEHOLDERS or text in {"unknown", "n/a", "na"}:
        return METHOD_UNKNOWN
    if "decision" in text:
        if "technical decision" in text:
            return METHOD_EARLY_FINISH_ALLOWED
        return METHOD_STANDARD_DECISION
    return METHOD_EARLY_FINISH_ALLOWED


def _mappings_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    try:
        return bool(left == right)
    except Exception:
        return False


def _build_corner_stats(values: _CornerValues) -> CornerRoundStats:
    required = (
        values.knockdowns,
        values.sig_str,
        values.significant_strike_pct,
        values.total_str,
        values.takedowns,
        values.takedown_pct,
        values.submission_attempts,
        values.reversals,
        values.control_seconds,
        values.head,
        values.body,
        values.leg,
        values.distance,
        values.clinch,
        values.ground,
    )
    if any(value is None for value in required):
        raise ValueError("cannot build corner stats from incomplete values")
    assert values.knockdowns is not None
    assert values.sig_str is not None
    assert values.significant_strike_pct is not None
    assert values.total_str is not None
    assert values.takedowns is not None
    assert values.takedown_pct is not None
    assert values.submission_attempts is not None
    assert values.reversals is not None
    assert values.control_seconds is not None
    assert values.head is not None
    assert values.body is not None
    assert values.leg is not None
    assert values.distance is not None
    assert values.clinch is not None
    assert values.ground is not None
    return CornerRoundStats(
        knockdowns=values.knockdowns,
        significant_strikes=values.sig_str,
        significant_strike_pct=values.significant_strike_pct,
        total_strikes=values.total_str,
        takedowns=values.takedowns,
        takedown_pct=values.takedown_pct,
        submission_attempts=values.submission_attempts,
        reversals=values.reversals,
        control_seconds=values.control_seconds,
        head=values.head,
        body=values.body,
        leg=values.leg,
        distance=values.distance,
        clinch=values.clinch,
        ground=values.ground,
    )


def validate_round_set(
    fight_id: str | None,
    round_rows: Iterable[Mapping[str, Any]] | None,
    *,
    finish_round: object = None,
    scheduled_rounds: object = None,
    time_format: object = None,
    finish_method: object = None,
    identity_trusted: bool = True,
    source_provenance: Mapping[str, Any] | None = None,
) -> RoundSetValidation:
    """Validate one complete-fight round set before total reconciliation."""

    provenance = copy.deepcopy(dict(source_provenance or {}))
    if round_rows is None:
        raw_items: list[Any] = []
    else:
        raw_items = [copy.deepcopy(item) for item in round_rows]

    stable_id = (
        fight_id.strip()
        if isinstance(fight_id, str) and is_valid_identifier(fight_id)
        else None
    )

    checks_by_code: dict[str, Check] = {}

    identity_failures: list[str] = []
    if stable_id is None:
        identity_failures.append("stable fight_id is required")
    if not identity_trusted:
        identity_failures.append("fight identity/outcome failure propagated")
    checks_by_code[ROUND_FIGHT_ID_REQUIRED] = _aggregate_check(
        ROUND_FIGHT_ID_REQUIRED, SEVERITY_HARD, identity_failures, []
    )

    row_id_failures: list[str] = []
    for index, item in enumerate(raw_items):
        if not isinstance(item, Mapping) or "fight_id" not in item:
            continue
        row_fight_id = item.get("fight_id")
        if row_fight_id is None:
            row_id_failures.append(f"row {index} carries missing fight_id")
        elif str(row_fight_id) != str(fight_id):
            row_id_failures.append(
                f"row {index} fight_id {row_fight_id!r} != {fight_id!r}"
            )
    checks_by_code[ROUND_ROW_FIGHT_ID_MATCH] = _aggregate_check(
        ROUND_ROW_FIGHT_ID_MATCH, SEVERITY_HARD, row_id_failures, []
    )

    table_missing = len(raw_items) == 0
    if table_missing:
        checks_by_code[ROUND_TABLE_MISSING] = _check_fail(
            ROUND_TABLE_MISSING,
            SEVERITY_WARNING,
            "no per-round table rows were provided",
        )
        for code in ROUND_CHECK_ORDER:
            if code in checks_by_code:
                continue
            checks_by_code[code] = _check_not_checked(
                code,
                REASON_EVIDENCE_UNAVAILABLE,
                "per-round table unavailable",
            )
        checks = tuple(checks_by_code[code] for code in ROUND_CHECK_ORDER)
        hard_failures = [
            check
            for check in checks
            if check.result == CHECK_FAIL and check.severity == SEVERITY_HARD
        ]
        if hard_failures:
            status = STATUS_INVALID
            record_state = RECORD_QUARANTINED
        else:
            status = STATUS_UNAVAILABLE
            record_state = RECORD_WARNING
        quarantine = tuple(
            QuarantineRecord(
                record_type="round_set",
                grain_key={"fight_id": fight_id},
                check_code=check.code,
                severity=check.severity,
                result=check.result,
                observed={"rounds": copy.deepcopy(raw_items)},
                source_provenance=copy.deepcopy(provenance),
                propagation_target="certified_per_round",
                detail=check.detail,
            )
            for check in hard_failures
        )
        return RoundSetValidation(
            fight_id=fight_id,
            status=status,
            record_state=record_state,
            checks=checks,
            validated_rounds=(),
            raw_rounds=tuple(raw_items),
            quarantine=quarantine,
            source_provenance=provenance,
        )

    checks_by_code[ROUND_TABLE_MISSING] = _check_pass(
        ROUND_TABLE_MISSING, SEVERITY_WARNING
    )

    non_mapping_issues: list[str] = []
    parsed_rows: list[tuple[Mapping[str, Any], _RowParseResult]] = []
    by_round: dict[int, list[tuple[Mapping[str, Any], _RowParseResult]]] = {}
    for index, item in enumerate(raw_items):
        if not isinstance(item, Mapping):
            non_mapping_issues.append(f"row {index} is not a mapping")
            continue
        parsed = _parse_round_row(item, index)
        parsed_rows.append((item, parsed))
        if parsed.round_number is not None:
            by_round.setdefault(parsed.round_number, []).append((item, parsed))

    checks_by_code[ROUND_ROW_MALFORMED] = _aggregate_check(
        ROUND_ROW_MALFORMED, SEVERITY_HARD, non_mapping_issues, []
    )

    duplicate_failures: list[str] = []
    coalesced_notes: list[str] = []
    canonical_by_round: dict[int, tuple[Mapping[str, Any], _RowParseResult]] = {}
    for round_number in sorted(by_round):
        group = by_round[round_number]
        first_item, first_parsed = group[0]
        canonical_by_round[round_number] = (first_item, first_parsed)
        if len(group) > 1:
            if all(
                _mappings_equal(first_item, other_item)
                for other_item, _ in group[1:]
            ):
                coalesced_notes.append(
                    f"round {round_number}: {len(group)} identical observations coalesced"
                )
            else:
                duplicate_failures.append(
                    f"round {round_number}: {len(group)} conflicting observations"
                )
    checks_by_code[ROUND_KEY_UNIQUE] = _aggregate_check(
        ROUND_KEY_UNIQUE,
        SEVERITY_HARD,
        duplicate_failures,
        [],
        pass_detail="; ".join(coalesced_notes) if coalesced_notes else None,
    )

    finish_valid = _try_positive_int(finish_round)
    round_number_failures = [
        parsed.round_number_issue
        for _, parsed in parsed_rows
        if parsed.round_number_issue is not None
    ]
    if finish_valid is not None:
        for round_number in sorted(by_round):
            if round_number > finish_valid:
                round_number_failures.append(
                    f"round {round_number} exceeds finish round {finish_valid}"
                )
    checks_by_code[ROUND_NUMBER_VALID] = _aggregate_check(
        ROUND_NUMBER_VALID, SEVERITY_HARD, round_number_failures, []
    )

    malformed_round_numbers = any(
        parsed.round_number is None for _, parsed in parsed_rows
    )
    if malformed_round_numbers:
        checks_by_code[ROUND_SEQUENCE_COMPLETE] = _check_not_checked(
            ROUND_SEQUENCE_COMPLETE,
            REASON_EVIDENCE_UNAVAILABLE,
            "malformed round numbers prevent sequence evaluation",
        )
    elif finish_valid is None:
        checks_by_code[ROUND_SEQUENCE_COMPLETE] = _check_not_checked(
            ROUND_SEQUENCE_COMPLETE,
            REASON_EVIDENCE_UNAVAILABLE,
            "finish round unavailable or invalid",
        )
    else:
        expected_keys = set(range(1, finish_valid + 1))
        observed_keys = set(by_round)
        missing = sorted(expected_keys - observed_keys)
        extra = sorted(observed_keys - expected_keys)
        sequence_failures: list[str] = []
        if missing:
            sequence_failures.append(f"missing expected rounds {missing}")
        if extra:
            sequence_failures.append(f"unexpected rounds {extra}")
        checks_by_code[ROUND_SEQUENCE_COMPLETE] = _aggregate_check(
            ROUND_SEQUENCE_COMPLETE, SEVERITY_HARD, sequence_failures, []
        )

    def _collect(attr_name: str) -> list[str]:
        collected: list[str] = []
        for _, parsed in parsed_rows:
            collected.extend(getattr(parsed, attr_name))
        return collected

    checks_by_code[ROUND_REQUIRED_FIELDS] = _aggregate_check(
        ROUND_REQUIRED_FIELDS, SEVERITY_HARD, _collect("required_issues"), []
    )
    checks_by_code[ROUND_COUNT_VALID] = _aggregate_check(
        ROUND_COUNT_VALID,
        SEVERITY_HARD,
        _collect("count_issues"),
        _collect("count_unavailable"),
    )
    checks_by_code[ROUND_PAIR_PARSE] = _aggregate_check(
        ROUND_PAIR_PARSE,
        SEVERITY_HARD,
        _collect("pair_parse_issues"),
        [],
    )
    checks_by_code[ROUND_PAIR_RANGE] = _aggregate_check(
        ROUND_PAIR_RANGE,
        SEVERITY_HARD,
        _collect("pair_range_issues"),
        [],
    )
    checks_by_code[ROUND_CONTROL_TIME_VALID] = _aggregate_check(
        ROUND_CONTROL_TIME_VALID,
        SEVERITY_HARD,
        _collect("control_issues"),
        _collect("control_unavailable"),
    )
    checks_by_code[ROUND_PERCENTAGE_VALID] = _aggregate_check(
        ROUND_PERCENTAGE_VALID,
        SEVERITY_HARD,
        _collect("percentage_issues"),
        _collect("percentage_unavailable"),
    )
    checks_by_code[ROUND_SIG_STR_DECOMPOSITION] = _aggregate_check(
        ROUND_SIG_STR_DECOMPOSITION,
        SEVERITY_HARD,
        _collect("decomposition_issues"),
        _collect("decomposition_unavailable"),
    )

    scheduled = _resolve_scheduled_rounds(scheduled_rounds, time_format)
    if finish_valid is None or scheduled is None:
        schedule_detail = (
            "finish round unavailable or invalid"
            if finish_valid is None
            else "scheduled round format unavailable or uninterpretable"
        )
        checks_by_code[ROUND_FINISH_WITHIN_SCHEDULE] = _check_not_checked(
            ROUND_FINISH_WITHIN_SCHEDULE,
            REASON_EVIDENCE_UNAVAILABLE,
            schedule_detail,
        )
        checks_by_code[ROUND_DECISION_FINISH_ROUND] = _check_not_checked(
            ROUND_DECISION_FINISH_ROUND,
            REASON_EVIDENCE_UNAVAILABLE,
            schedule_detail,
        )
    else:
        if 1 <= finish_valid <= scheduled:
            checks_by_code[ROUND_FINISH_WITHIN_SCHEDULE] = _check_pass(
                ROUND_FINISH_WITHIN_SCHEDULE
            )
        else:
            checks_by_code[ROUND_FINISH_WITHIN_SCHEDULE] = _check_fail(
                ROUND_FINISH_WITHIN_SCHEDULE,
                SEVERITY_HARD,
                f"finish round {finish_valid} outside 1..{scheduled}",
            )
        method_kind = classify_finish_method(finish_method)
        if method_kind == METHOD_STANDARD_DECISION:
            if finish_valid == scheduled:
                checks_by_code[ROUND_DECISION_FINISH_ROUND] = _check_pass(
                    ROUND_DECISION_FINISH_ROUND
                )
            else:
                checks_by_code[ROUND_DECISION_FINISH_ROUND] = _check_fail(
                    ROUND_DECISION_FINISH_ROUND,
                    SEVERITY_HARD,
                    f"standard decision finished at round {finish_valid} "
                    f"instead of scheduled round {scheduled}",
                )
        elif method_kind == METHOD_EARLY_FINISH_ALLOWED:
            checks_by_code[ROUND_DECISION_FINISH_ROUND] = _check_not_checked(
                ROUND_DECISION_FINISH_ROUND,
                REASON_NOT_APPLICABLE,
                f"{finish_method!r} may finish before scheduled round {scheduled}",
            )
        else:
            checks_by_code[ROUND_DECISION_FINISH_ROUND] = _check_not_checked(
                ROUND_DECISION_FINISH_ROUND,
                REASON_EVIDENCE_UNAVAILABLE,
                "finish method unavailable or unrecognized",
            )

    checks = tuple(checks_by_code[code] for code in ROUND_CHECK_ORDER)
    hard_failures = [
        check
        for check in checks
        if check.result == CHECK_FAIL and check.severity == SEVERITY_HARD
    ]
    warning_failures = [
        check
        for check in checks
        if check.result == CHECK_FAIL and check.severity == SEVERITY_WARNING
    ]
    material_not_checked = [
        check for check in checks if is_material_not_checked(check)
    ]

    if hard_failures:
        record_state = RECORD_QUARANTINED
        hard_codes = {check.code for check in hard_failures}
        if hard_codes == {ROUND_SEQUENCE_COMPLETE}:
            status = STATUS_INCOMPLETE
        else:
            status = STATUS_INVALID
    else:
        has_warning = bool(material_not_checked or warning_failures)
        record_state = RECORD_WARNING if has_warning else RECORD_VALID
        status = (
            STATUS_RECONCILED_WITH_NOT_CHECKED
            if has_warning
            else STATUS_RECONCILED
        )

    validated_rounds: tuple[ValidatedRound, ...] = ()
    if not hard_failures and stable_id is not None:
        rounds: list[ValidatedRound] = []
        for round_number in sorted(canonical_by_round):
            raw_row, parsed = canonical_by_round[round_number]
            rounds.append(
                ValidatedRound(
                    fight_id=stable_id,
                    round_number=round_number,
                    red=_build_corner_stats(parsed.red),
                    blue=_build_corner_stats(parsed.blue),
                    raw=copy.deepcopy(dict(raw_row)),
                )
            )
        validated_rounds = tuple(rounds)

    quarantine = tuple(
        QuarantineRecord(
            record_type="round_set",
            grain_key={"fight_id": fight_id},
            check_code=check.code,
            severity=check.severity,
            result=check.result,
            observed={"rounds": copy.deepcopy(raw_items)},
            source_provenance=copy.deepcopy(provenance),
            propagation_target="certified_per_round",
            detail=check.detail,
        )
        for check in hard_failures
    )

    return RoundSetValidation(
        fight_id=fight_id,
        status=status,
        record_state=record_state,
        checks=checks,
        validated_rounds=validated_rounds,
        raw_rounds=tuple(raw_items),
        quarantine=quarantine,
        source_provenance=provenance,
    )
