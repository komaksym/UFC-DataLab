"""Shared fidelity, identity, and provenance contract for the UFC dataset pipeline.

This module is the single normative vocabulary for source identity, quality
states, check codes, and quarantine rows.  Scrapers should emit the identity and
provenance column names below; dataset processing should emit the quality
columns below; downstream workers should import enums/check codes/helpers rather
than redefining string literals.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from typing import Any, Iterable, Mapping, Sequence


class Severity(str, Enum):
    """How strongly a failed check affects trust in a record."""

    HARD = "hard"
    WARNING = "warning"


class CheckResult(str, Enum):
    """Result of one validation check."""

    PASS = "pass"
    FAIL = "fail"
    NOT_CHECKED = "not_checked"


class RecordState(str, Enum):
    """Externally serialized trust state at one validation grain."""

    VALID = "valid"
    WARNING = "warning"
    QUARANTINED = "quarantined"


class IdentityStatus(str, Enum):
    """How a row's fight identity was established."""

    STABLE = "stable"
    LEGACY_FALLBACK = "legacy_fallback"
    INVALID = "invalid"


class RoundReconciliationStatus(str, Enum):
    """Normative fight-level status for round-to-total reconciliation."""

    RECONCILED = "reconciled"
    RECONCILED_WITH_NOT_CHECKED = "reconciled_with_not_checked"
    UNAVAILABLE = "unavailable"
    INCOMPLETE = "incomplete"
    INVALID = "invalid"
    MISMATCH = "mismatch"


class FightOutcome(str, Enum):
    """Canonical fight-level outcome values."""

    RED_WIN = "red_win"
    BLUE_WIN = "blue_win"
    DRAW = "draw"
    NO_CONTEST = "no_contest"


class RecordType(str, Enum):
    """Grain types used by quality and quarantine records."""

    FIGHT_TOTAL = "fight_total"
    ROUND_SET = "round_set"
    ROUND = "round"
    SCORECARD_ATTACHMENT = "scorecard_attachment"


class NotCheckedReason(str, Enum):
    """Mandatory reason attached to a ``not_checked`` check result."""

    NOT_APPLICABLE = "not_applicable"
    EVIDENCE_UNAVAILABLE = "evidence_unavailable"


class PropagationTarget(str, Enum):
    """Grain(s) affected when a quarantine decision propagates."""

    SELF = "self"
    FIGHT_TOTAL = "fight_total"
    ROUND_SET = "round_set"
    ROUND = "round"
    SCORECARD_ATTACHMENT = "scorecard_attachment"
    FIGHT_TOTAL_AND_ROUND_SET = "fight_total+round_set"
    DEPENDENT_RECORDS = "dependent_records"


class CheckCode(str, Enum):
    """Stable machine-readable check codes."""

    # Identity, provenance, and structural requiredness.
    FIGHT_ID_REQUIRED = "FIGHT_ID_REQUIRED"
    FIGHT_ID_CONFLICT = "FIGHT_ID_CONFLICT"
    LEGACY_KEY_CONFLICT = "LEGACY_KEY_CONFLICT"
    IDENTITY_STATUS_VALID = "IDENTITY_STATUS_VALID"
    IDENTITY_LEGACY_FALLBACK = "IDENTITY_LEGACY_FALLBACK"
    EVENT_ID_REQUIRED = "EVENT_ID_REQUIRED"
    RED_FIGHTER_ID_REQUIRED = "RED_FIGHTER_ID_REQUIRED"
    BLUE_FIGHTER_ID_REQUIRED = "BLUE_FIGHTER_ID_REQUIRED"
    FIGHTER_IDS_DISTINCT = "FIGHTER_IDS_DISTINCT"
    FIGHTER_NAMES_REQUIRED = "FIGHTER_NAMES_REQUIRED"
    EVENT_DATE_REQUIRED = "EVENT_DATE_REQUIRED"
    LEGACY_FALLBACK_KEY_REQUIRED = "LEGACY_FALLBACK_KEY_REQUIRED"
    REQUIRED_FIELD_PRESENT = "REQUIRED_FIELD_PRESENT"

    # Result markers and canonical outcome.
    RESULT_MARKER_SUPPORTED = "RESULT_MARKER_SUPPORTED"
    FIGHT_OUTCOME_SUPPORTED = "FIGHT_OUTCOME_SUPPORTED"
    FIGHT_OUTCOME_CONSISTENT = "FIGHT_OUTCOME_CONSISTENT"
    METHOD_PRESENT = "METHOD_PRESENT"

    # Domain numeric invariants.
    RATIO_SYNTAX_VALID = "RATIO_SYNTAX_VALID"
    COUNT_INTEGER_VALID = "COUNT_INTEGER_VALID"
    VALUE_NON_NEGATIVE = "VALUE_NON_NEGATIVE"
    LANDED_LE_ATTEMPTED = "LANDED_LE_ATTEMPTED"
    PERCENTAGE_IN_RANGE = "PERCENTAGE_IN_RANGE"
    PERCENTAGE_PARSEABLE = "PERCENTAGE_PARSEABLE"
    PERCENTAGE_MATCHES_COUNTS = "PERCENTAGE_MATCHES_COUNTS"
    ZERO_DENOMINATOR_PERCENTAGE = "ZERO_DENOMINATOR_PERCENTAGE"
    FIGHT_TOTAL_METRIC_PRESENT = "FIGHT_TOTAL_METRIC_PRESENT"
    SIG_STR_TARGET_RECONCILIATION = "SIG_STR_TARGET_RECONCILIATION"
    SIG_STR_POSITION_RECONCILIATION = "SIG_STR_POSITION_RECONCILIATION"

    # Round set validation and cross-grain reconciliation.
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
    ROUND_STRUCTURE_VALID = "ROUND_STRUCTURE_VALID"
    ROUND_VALUE_VALID = "ROUND_VALUE_VALID"
    ROUND_TOTAL_RECONCILIATION = "ROUND_TOTAL_RECONCILIATION"
    FIGHT_TOTAL_METRIC_VALID = "FIGHT_TOTAL_METRIC_VALID"
    FIGHT_TOTAL_IDENTITY_MATCH = "FIGHT_TOTAL_IDENTITY_MATCH"
    FIGHT_IDENTITY_TRUSTED = "FIGHT_IDENTITY_TRUSTED"
    ROUND_RECONCILIATION_STATUS_VALID = "ROUND_RECONCILIATION_STATUS_VALID"
    ROUND_SET_INCOMPLETE = "ROUND_SET_INCOMPLETE"
    ROUND_SET_INVALID = "ROUND_SET_INVALID"
    ROUND_RECONCILIATION_NOT_CHECKED = "ROUND_RECONCILIATION_NOT_CHECKED"
    FINISH_ROUND_PRESENT = "FINISH_ROUND_PRESENT"
    FINISH_ROUND_VALID = "FINISH_ROUND_VALID"
    SCHEDULED_ROUNDS_AVAILABLE = "SCHEDULED_ROUNDS_AVAILABLE"
    ROUND_WITHIN_SCHEDULE = "ROUND_WITHIN_SCHEDULE"
    ELAPSED_TIME_PRESENT = "ELAPSED_TIME_PRESENT"
    ELAPSED_TIME_VALID = "ELAPSED_TIME_VALID"
    ELAPSED_TIME_WITHIN_ROUND = "ELAPSED_TIME_WITHIN_ROUND"
    DECISION_FINISH_ROUND = "DECISION_FINISH_ROUND"
    CONTROL_TIME_VALID = "CONTROL_TIME_VALID"
    CONTROL_TIME_WITHIN_DURATION = "CONTROL_TIME_WITHIN_DURATION"
    METHOD_OUTCOME_CONSISTENT = "METHOD_OUTCOME_CONSISTENT"

    # Scorecard OCR and match quality.
    OCR_PARSE_COMPLETED = "OCR_PARSE_COMPLETED"
    OCR_RED_NAME_REQUIRED = "OCR_RED_NAME_REQUIRED"
    OCR_BLUE_NAME_REQUIRED = "OCR_BLUE_NAME_REQUIRED"
    OCR_DATE_REQUIRED = "OCR_DATE_REQUIRED"
    OCR_DATE_VALID = "OCR_DATE_VALID"
    OCR_RED_JUDGE_TOTALS_REQUIRED = "OCR_RED_JUDGE_TOTALS_REQUIRED"
    OCR_BLUE_JUDGE_TOTALS_REQUIRED = "OCR_BLUE_JUDGE_TOTALS_REQUIRED"
    OCR_JUDGE_COUNT_EQUAL = "OCR_JUDGE_COUNT_EQUAL"
    OCR_JUDGE_SCORES_PARSEABLE = "OCR_JUDGE_SCORES_PARSEABLE"
    OCR_JUDGE_SCORES_IN_RANGE = "OCR_JUDGE_SCORES_IN_RANGE"
    OCR_TOKEN_CONFIDENCE = "OCR_TOKEN_CONFIDENCE"
    SCORECARD_OCR_STRUCTURE = "SCORECARD_OCR_STRUCTURE"
    SCORECARD_JUDGE_TOTALS_VALID = "SCORECARD_JUDGE_TOTALS_VALID"
    SCORECARD_MATCH_UNIQUE = "SCORECARD_MATCH_UNIQUE"
    SCORECARD_MATCH_MISMATCH = "SCORECARD_MATCH_MISMATCH"
    SCORECARD_OCR_CONFIDENCE = "SCORECARD_OCR_CONFIDENCE"

    # Release/quality accounting.
    QUALITY_ACCOUNTING_RECONCILES = "QUALITY_ACCOUNTING_RECONCILES"


@dataclass(frozen=True)
class CheckDefinition:
    """Normative metadata for a stable check code."""

    code: CheckCode
    severity: Severity
    description: str


def _check_def(code: CheckCode, severity: Severity, description: str) -> tuple[CheckCode, CheckDefinition]:
    return code, CheckDefinition(code=code, severity=severity, description=description)


CHECK_DEFINITIONS: dict[CheckCode, CheckDefinition] = dict(
    [
        _check_def(
            CheckCode.FIGHT_ID_REQUIRED,
            Severity.HARD,
            "A new record must carry a valid UFCStats fight identifier.",
        ),
        _check_def(
            CheckCode.FIGHT_ID_CONFLICT,
            Severity.HARD,
            "Conflicting observations share one stable fight identifier.",
        ),
        _check_def(
            CheckCode.LEGACY_KEY_CONFLICT,
            Severity.HARD,
            "Conflicting observations share one legacy fallback identity key.",
        ),
        _check_def(
            CheckCode.IDENTITY_STATUS_VALID,
            Severity.HARD,
            "Declared identity status must agree with the stable fight identifier.",
        ),
        _check_def(
            CheckCode.IDENTITY_LEGACY_FALLBACK,
            Severity.WARNING,
            "A pre-ID historical row relies on the documented legacy fallback key.",
        ),
        _check_def(CheckCode.EVENT_ID_REQUIRED, Severity.HARD, "A record must carry an event identifier."),
        _check_def(
            CheckCode.RED_FIGHTER_ID_REQUIRED,
            Severity.HARD,
            "A record must carry the red-corner fighter identifier.",
        ),
        _check_def(
            CheckCode.BLUE_FIGHTER_ID_REQUIRED,
            Severity.HARD,
            "A record must carry the blue-corner fighter identifier.",
        ),
        _check_def(
            CheckCode.FIGHTER_IDS_DISTINCT,
            Severity.HARD,
            "Red and blue corner fighter identifiers must differ.",
        ),
        _check_def(
            CheckCode.FIGHTER_NAMES_REQUIRED,
            Severity.HARD,
            "Both fighter names must be present.",
        ),
        _check_def(
            CheckCode.EVENT_DATE_REQUIRED,
            Severity.HARD,
            "The event date must be present.",
        ),
        _check_def(
            CheckCode.LEGACY_FALLBACK_KEY_REQUIRED,
            Severity.HARD,
            "A legacy fallback row must carry all documented fallback key components.",
        ),
        _check_def(
            CheckCode.REQUIRED_FIELD_PRESENT,
            Severity.HARD,
            "A required source field is missing or a placeholder.",
        ),
        _check_def(
            CheckCode.RESULT_MARKER_SUPPORTED,
            Severity.HARD,
            "Result markers must normalize into the supported canonical set.",
        ),
        _check_def(
            CheckCode.FIGHT_OUTCOME_SUPPORTED,
            Severity.HARD,
            "Fight outcome must be red_win, blue_win, draw, or no_contest.",
        ),
        _check_def(
            CheckCode.FIGHT_OUTCOME_CONSISTENT,
            Severity.HARD,
            "Fight outcome must agree with the red and blue result markers.",
        ),
        _check_def(
            CheckCode.METHOD_PRESENT,
            Severity.WARNING,
            "The fight method should be present.",
        ),
        _check_def(
            CheckCode.RATIO_SYNTAX_VALID,
            Severity.HARD,
            "Landed-of-attempted ratio text must be parseable.",
        ),
        _check_def(
            CheckCode.COUNT_INTEGER_VALID,
            Severity.HARD,
            "Integer count fields must parse as whole numbers.",
        ),
        _check_def(CheckCode.VALUE_NON_NEGATIVE, Severity.HARD, "Counts and percentages cannot be negative."),
        _check_def(
            CheckCode.LANDED_LE_ATTEMPTED,
            Severity.HARD,
            "Landed count must be less than or equal to attempted count.",
        ),
        _check_def(
            CheckCode.PERCENTAGE_IN_RANGE,
            Severity.HARD,
            "Source percentages must lie in the inclusive 0-100 range.",
        ),
        _check_def(
            CheckCode.PERCENTAGE_PARSEABLE,
            Severity.HARD,
            "Source percentage fields must be parseable numbers.",
        ),
        _check_def(
            CheckCode.PERCENTAGE_MATCHES_COUNTS,
            Severity.HARD,
            "A percentage must match floor(100 * landed / attempted) when applicable.",
        ),
        _check_def(
            CheckCode.ZERO_DENOMINATOR_PERCENTAGE,
            Severity.HARD,
            "Zero-denominator ratios must preserve a zero or unavailable percentage state.",
        ),
        _check_def(
            CheckCode.FIGHT_TOTAL_METRIC_PRESENT,
            Severity.WARNING,
            "One or more fight-total metric fields are unavailable placeholders.",
        ),
        _check_def(
            CheckCode.SIG_STR_TARGET_RECONCILIATION,
            Severity.HARD,
            "Head, body, and leg significant strikes must sum to significant strikes.",
        ),
        _check_def(
            CheckCode.SIG_STR_POSITION_RECONCILIATION,
            Severity.HARD,
            "Distance, clinch, and ground significant strikes must sum to significant strikes.",
        ),
        _check_def(
            CheckCode.ROUND_FIGHT_ID_REQUIRED,
            Severity.HARD,
            "A validated round set must carry a stable fight identifier and trusted identity.",
        ),
        _check_def(
            CheckCode.ROUND_ROW_FIGHT_ID_MATCH,
            Severity.HARD,
            "Every per-round row must carry the same fight identifier as its round set.",
        ),
        _check_def(
            CheckCode.ROUND_TABLE_MISSING,
            Severity.WARNING,
            "No per-round source table was available for the fight.",
        ),
        _check_def(
            CheckCode.ROUND_ROW_MALFORMED,
            Severity.HARD,
            "Each per-round observation must be a mapping row.",
        ),
        _check_def(
            CheckCode.ROUND_NUMBER_VALID,
            Severity.HARD,
            "Round numbers must be valid positive integers within the finish round.",
        ),
        _check_def(
            CheckCode.ROUND_STRUCTURE_VALID,
            Severity.HARD,
            "A per-round row must be structurally complete for both corners.",
        ),
        _check_def(
            CheckCode.ROUND_VALUE_VALID,
            Severity.HARD,
            "A per-round value must be parseable and domain-valid.",
        ),
        _check_def(
            CheckCode.ROUND_REQUIRED_FIELDS,
            Severity.HARD,
            "Every per-round row must include both corners' required strike and control fields.",
        ),
        _check_def(
            CheckCode.ROUND_COUNT_VALID,
            Severity.HARD,
            "Per-round integer count fields must be parseable non-negative whole numbers.",
        ),
        _check_def(
            CheckCode.ROUND_PAIR_PARSE,
            Severity.HARD,
            "Per-round landed-of-attempted pairs must be parseable.",
        ),
        _check_def(
            CheckCode.ROUND_PAIR_RANGE,
            Severity.HARD,
            "Per-round landed counts cannot exceed attempted counts.",
        ),
        _check_def(
            CheckCode.ROUND_CONTROL_TIME_VALID,
            Severity.HARD,
            "Per-round control time must be parseable and non-negative.",
        ),
        _check_def(
            CheckCode.ROUND_PERCENTAGE_VALID,
            Severity.HARD,
            "Per-round percentages must be domain-valid and agree with recomputed counts.",
        ),
        _check_def(
            CheckCode.ROUND_SIG_STR_DECOMPOSITION,
            Severity.HARD,
            "Per-round significant-strike breakdowns must sum to significant strikes.",
        ),
        _check_def(
            CheckCode.ROUND_FINISH_WITHIN_SCHEDULE,
            Severity.HARD,
            "The finish round must lie within the scheduled round count.",
        ),
        _check_def(
            CheckCode.ROUND_DECISION_FINISH_ROUND,
            Severity.HARD,
            "A standard decision must finish at the scheduled regulation round.",
        ),
        _check_def(
            CheckCode.ROUND_SEQUENCE_COMPLETE,
            Severity.HARD,
            "Observed round numbers must cover exactly 1..F for finish round F.",
        ),
        _check_def(
            CheckCode.ROUND_KEY_UNIQUE,
            Severity.HARD,
            "Only one observation may exist for each (fight_id, round_number).",
        ),
        _check_def(
            CheckCode.ROUND_TOTAL_RECONCILIATION,
            Severity.HARD,
            "Additive round sums must equal fight totals exactly.",
        ),
        _check_def(
            CheckCode.FIGHT_TOTAL_METRIC_VALID,
            Severity.HARD,
            "Fight-total metric fields must be parseable, complete, and domain-valid.",
        ),
        _check_def(
            CheckCode.FIGHT_TOTAL_IDENTITY_MATCH,
            Severity.HARD,
            "Fight total and round set must share one stable fight identifier.",
        ),
        _check_def(
            CheckCode.FIGHT_IDENTITY_TRUSTED,
            Severity.HARD,
            "Reconciled fight identity and outcome must be trusted by upstream validation.",
        ),
        _check_def(
            CheckCode.ROUND_RECONCILIATION_STATUS_VALID,
            Severity.HARD,
            "The fight round reconciliation status must be a normative status value.",
        ),
        _check_def(
            CheckCode.ROUND_SET_INCOMPLETE,
            Severity.WARNING,
            "The fight reports an incomplete round set but keeps otherwise valid totals with a warning.",
        ),
        _check_def(
            CheckCode.ROUND_SET_INVALID,
            Severity.WARNING,
            "The fight reports a locally invalid round set while its totals remain independently usable with a warning.",
        ),
        _check_def(
            CheckCode.ROUND_RECONCILIATION_NOT_CHECKED,
            Severity.WARNING,
            "At least one round reconciliation check could not be evaluated.",
        ),
        _check_def(
            CheckCode.FINISH_ROUND_PRESENT,
            Severity.WARNING,
            "The source-reported finish round is present.",
        ),
        _check_def(
            CheckCode.FINISH_ROUND_VALID,
            Severity.HARD,
            "Finish round must be parseable and within the scheduled bounds.",
        ),
        _check_def(
            CheckCode.SCHEDULED_ROUNDS_AVAILABLE,
            Severity.WARNING,
            "Scheduled round metadata is unavailable or not safely interpretable.",
        ),
        _check_def(
            CheckCode.ROUND_WITHIN_SCHEDULE,
            Severity.HARD,
            "Observed rounds must fit within the scheduled round count.",
        ),
        _check_def(
            CheckCode.ELAPSED_TIME_PRESENT,
            Severity.WARNING,
            "The source-reported elapsed time is present.",
        ),
        _check_def(
            CheckCode.ELAPSED_TIME_VALID,
            Severity.HARD,
            "Elapsed time must be parseable and consistent with round metadata.",
        ),
        _check_def(
            CheckCode.ELAPSED_TIME_WITHIN_ROUND,
            Severity.HARD,
            "Elapsed time cannot exceed the round time limit.",
        ),
        _check_def(
            CheckCode.DECISION_FINISH_ROUND,
            Severity.WARNING,
            "A decision normally finishes at the scheduled regulation round.",
        ),
        _check_def(
            CheckCode.CONTROL_TIME_VALID,
            Severity.HARD,
            "Control time must be parseable, non-negative, and internally consistent.",
        ),
        _check_def(
            CheckCode.CONTROL_TIME_WITHIN_DURATION,
            Severity.HARD,
            "Control time cannot exceed the elapsed fight duration.",
        ),
        _check_def(
            CheckCode.METHOD_OUTCOME_CONSISTENT,
            Severity.WARNING,
            "Method and canonical outcome should be a plausible combination.",
        ),
        _check_def(
            CheckCode.OCR_PARSE_COMPLETED,
            Severity.HARD,
            "OCR parsing must complete without a parse error.",
        ),
        _check_def(
            CheckCode.OCR_RED_NAME_REQUIRED,
            Severity.HARD,
            "The red corner fighter name must be observed and normalize.",
        ),
        _check_def(
            CheckCode.OCR_BLUE_NAME_REQUIRED,
            Severity.HARD,
            "The blue corner fighter name must be observed and normalize.",
        ),
        _check_def(
            CheckCode.OCR_DATE_REQUIRED,
            Severity.HARD,
            "The event date must be observed in OCR evidence.",
        ),
        _check_def(
            CheckCode.OCR_DATE_VALID,
            Severity.HARD,
            "The observed event date must normalize to a valid calendar date.",
        ),
        _check_def(
            CheckCode.OCR_RED_JUDGE_TOTALS_REQUIRED,
            Severity.HARD,
            "At least one red corner judge total must be observed.",
        ),
        _check_def(
            CheckCode.OCR_BLUE_JUDGE_TOTALS_REQUIRED,
            Severity.HARD,
            "At least one blue corner judge total must be observed.",
        ),
        _check_def(
            CheckCode.OCR_JUDGE_COUNT_EQUAL,
            Severity.HARD,
            "Red and blue judge-total vectors must contain equal counts.",
        ),
        _check_def(
            CheckCode.OCR_JUDGE_SCORES_PARSEABLE,
            Severity.HARD,
            "Every observed judge total must parse as an integer score.",
        ),
        _check_def(
            CheckCode.OCR_JUDGE_SCORES_IN_RANGE,
            Severity.HARD,
            "Every parsed judge total must lie within 0..50.",
        ),
        _check_def(
            CheckCode.OCR_TOKEN_CONFIDENCE,
            Severity.HARD,
            "All OCR tokens must meet the minimum confidence threshold.",
        ),
        _check_def(
            CheckCode.SCORECARD_OCR_STRUCTURE,
            Severity.HARD,
            "Parsed scorecard record must carry complete OCR structure.",
        ),
        _check_def(
            CheckCode.SCORECARD_JUDGE_TOTALS_VALID,
            Severity.HARD,
            "Judge totals must have equal length for both corners and valid values.",
        ),
        _check_def(
            CheckCode.SCORECARD_MATCH_UNIQUE,
            Severity.HARD,
            "A scorecard must match exactly one candidate fight.",
        ),
        _check_def(
            CheckCode.SCORECARD_MATCH_MISMATCH,
            Severity.HARD,
            "A matched scorecard must not contradict its fight.",
        ),
        _check_def(
            CheckCode.SCORECARD_OCR_CONFIDENCE,
            Severity.HARD,
            "Scorecard OCR confidence must meet the review threshold.",
        ),
        _check_def(
            CheckCode.QUALITY_ACCOUNTING_RECONCILES,
            Severity.HARD,
            "Quality summary counts must reconcile across inputs and outputs.",
        ),
    ]
)

HARD_CHECK_CODES: frozenset[CheckCode] = frozenset(
    code for code, definition in CHECK_DEFINITIONS.items() if definition.severity is Severity.HARD
)
WARNING_CHECK_CODES: frozenset[CheckCode] = frozenset(
    code for code, definition in CHECK_DEFINITIONS.items() if definition.severity is Severity.WARNING
)
IDENTITY_CHECK_CODES: frozenset[CheckCode] = frozenset(
    {
        CheckCode.FIGHT_ID_REQUIRED,
        CheckCode.FIGHT_ID_CONFLICT,
        CheckCode.LEGACY_KEY_CONFLICT,
        CheckCode.IDENTITY_LEGACY_FALLBACK,
        CheckCode.EVENT_ID_REQUIRED,
        CheckCode.RED_FIGHTER_ID_REQUIRED,
        CheckCode.BLUE_FIGHTER_ID_REQUIRED,
        CheckCode.FIGHTER_IDS_DISTINCT,
    }
)


def _value(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


def _coerce_check_code(code: CheckCode | str) -> CheckCode:
    if isinstance(code, CheckCode):
        return code
    try:
        return CheckCode(str(code))
    except ValueError as exc:
        raise ValueError(f"Unknown check code: {code}") from exc


def check_severity(code: CheckCode | str) -> Severity:
    """Return the normative severity for ``code``."""

    return CHECK_DEFINITIONS[_coerce_check_code(code)].severity


@dataclass(frozen=True)
class CheckRecord:
    """One externally serializable check outcome on a record."""

    code: str
    result: str
    severity: str
    detail: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if self.result == CheckResult.NOT_CHECKED.value and not self.reason:
            raise ValueError(f"not_checked check {self.code} requires a reason")

    def to_dict(self) -> dict[str, str]:
        payload = {
            "code": self.code,
            "result": self.result,
            "severity": self.severity,
            "detail": self.detail,
        }
        if self.result == CheckResult.NOT_CHECKED.value:
            payload["reason"] = self.reason
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "CheckRecord":
        code = _coerce_check_code(str(data["code"]))
        result = _value(data["result"])
        severity = data.get("severity")
        if severity is None:
            severity = check_severity(code).value
        return cls(
            code=code.value,
            result=str(result),
            severity=str(_value(severity)),
            detail=str(data.get("detail", "") or ""),
            reason=str(data.get("reason", "") or ""),
        )


# A descriptive alias used by callers that name individual check evaluations.
CheckOutcome = CheckRecord


def make_check(
    code: CheckCode | str,
    result: CheckResult | str,
    *,
    detail: str = "",
    reason: NotCheckedReason | str | None = None,
) -> CheckRecord:
    """Build a check record, looking up severity from the registry."""

    code_value = _coerce_check_code(code)
    definition = CHECK_DEFINITIONS[code_value]
    result_value = str(_value(result))
    if result_value not in {item.value for item in CheckResult}:
        raise ValueError(f"Unknown check result: {result}")
    reason_value = "" if reason is None else str(_value(reason))
    return CheckRecord(
        code=code_value.value,
        result=result_value,
        severity=definition.severity.value,
        detail=str(detail or ""),
        reason=reason_value,
    )


def check_pass(code: CheckCode | str, detail: str = "") -> CheckRecord:
    return make_check(code, CheckResult.PASS, detail=detail)


def check_fail(code: CheckCode | str, detail: str = "") -> CheckRecord:
    return make_check(code, CheckResult.FAIL, detail=detail)


def check_not_checked(
    code: CheckCode | str,
    *,
    reason: NotCheckedReason | str = NotCheckedReason.EVIDENCE_UNAVAILABLE,
    detail: str = "",
) -> CheckRecord:
    return make_check(code, CheckResult.NOT_CHECKED, detail=detail, reason=reason)


def has_hard_failure(checks: Iterable[CheckRecord]) -> bool:
    return any(
        check.result == CheckResult.FAIL.value and check.severity == Severity.HARD.value
        for check in checks
    )


def aggregate_record_state(checks: Iterable[CheckRecord]) -> RecordState:
    """Derive the normative record state from a set of check outcomes.

    ``warning`` requires a non-hard failure or a material ``not_checked``
    result (one whose reason is not ``not_applicable``).
    """

    checks = list(checks)
    if has_hard_failure(checks):
        return RecordState.QUARANTINED
    if any(check.result == CheckResult.FAIL.value for check in checks):
        return RecordState.WARNING
    if any(
        check.result == CheckResult.NOT_CHECKED.value
        and check.reason != NotCheckedReason.NOT_APPLICABLE.value
        for check in checks
    ):
        return RecordState.WARNING
    return RecordState.VALID


_RECORD_STATE_RANK = {
    RecordState.VALID.value: 0,
    RecordState.WARNING.value: 1,
    RecordState.QUARANTINED.value: 2,
}


def combine_record_state(existing: RecordState | str | None, new: RecordState | str) -> RecordState:
    """Return the stricter of two record states."""

    existing_value = _value(existing)
    new_value = str(_value(new))
    if existing_value not in _RECORD_STATE_RANK:
        return RecordState(new_value)
    if new_value not in _RECORD_STATE_RANK:
        new_value = RecordState(new_value).value
    if _RECORD_STATE_RANK[str(existing_value)] >= _RECORD_STATE_RANK[new_value]:
        return RecordState(str(existing_value))
    return RecordState(new_value)


def stricter_record_state(*states: RecordState | str | None) -> RecordState:
    result = RecordState.VALID
    for state in states:
        if state is None:
            continue
        result = combine_record_state(result, state)
    return result


def serialize_checks(checks: Sequence[CheckRecord]) -> str:
    """Serialize checks to deterministic compact JSON for CSV columns."""

    return json.dumps([check.to_dict() for check in checks], sort_keys=True, separators=(",", ":"))


def deserialize_checks(payload: object) -> list[CheckRecord]:
    """Parse a ``check_results`` CSV payload; tolerate blanks and malformed values."""

    if is_missing_value(payload):
        return []
    if isinstance(payload, (list, tuple)):
        items: Any = payload
    elif isinstance(payload, str):
        text = payload.strip()
        if not text or text in {"-", "--", "---", "nan", "None"}:
            return []
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return []
        items = parsed if isinstance(parsed, list) else []
    else:
        return []

    records: list[CheckRecord] = []
    for item in items:
        if isinstance(item, Mapping) and "code" in item and "result" in item:
            try:
                records.append(CheckRecord.from_dict(item))
            except (KeyError, TypeError, ValueError):
                continue
    return records


def merge_check_payload(existing_payload: object, new_checks: Sequence[CheckRecord]) -> str:
    """Replace same-code checks in an existing payload and append new ones."""

    replaced_codes = {check.code for check in new_checks}
    merged = [check for check in deserialize_checks(existing_payload) if check.code not in replaced_codes]
    merged.extend(new_checks)
    return serialize_checks(merged)


# ---------------------------------------------------------------------------
# Identity and provenance column contract
# ---------------------------------------------------------------------------

FIGHT_ID_COLUMN = "fight_id"
EVENT_ID_COLUMN = "event_id"
RED_FIGHTER_ID_COLUMN = "red_fighter_id"
BLUE_FIGHTER_ID_COLUMN = "blue_fighter_id"
FIGHT_URL_COLUMN = "fight_url"
EVENT_URL_COLUMN = "event_url"
RED_FIGHTER_URL_COLUMN = "red_fighter_url"
BLUE_FIGHTER_URL_COLUMN = "blue_fighter_url"
RED_CORNER_COLUMN = "red_corner"
BLUE_CORNER_COLUMN = "blue_corner"
SOURCE_PROVIDER_COLUMN = "source_provider"
IDENTITY_STATUS_COLUMN = "identity_status"
RECORD_STATE_COLUMN = "record_state"
CHECK_RESULTS_COLUMN = "check_results"
ROUND_RECONCILIATION_STATUS_COLUMN = "round_reconciliation_status"

IDENTITY_COLUMNS: tuple[str, ...] = (
    FIGHT_ID_COLUMN,
    EVENT_ID_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
)
SOURCE_URL_COLUMNS: tuple[str, ...] = (
    FIGHT_URL_COLUMN,
    EVENT_URL_COLUMN,
    RED_FIGHTER_URL_COLUMN,
    BLUE_FIGHTER_URL_COLUMN,
)
CORNER_ORIENTATION_COLUMNS: tuple[str, ...] = (RED_CORNER_COLUMN, BLUE_CORNER_COLUMN)
PROVENANCE_COLUMNS: tuple[str, ...] = (
    SOURCE_URL_COLUMNS + CORNER_ORIENTATION_COLUMNS + (SOURCE_PROVIDER_COLUMN,)
)
IDENTITY_PROVENANCE_COLUMNS: tuple[str, ...] = IDENTITY_COLUMNS + PROVENANCE_COLUMNS
QUALITY_COLUMNS: tuple[str, ...] = (
    IDENTITY_STATUS_COLUMN,
    RECORD_STATE_COLUMN,
    CHECK_RESULTS_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
)
#: Deterministic append order for all-bouts and merged outputs.
OUTPUT_IDENTITY_COLUMN_ORDER: tuple[str, ...] = IDENTITY_PROVENANCE_COLUMNS + QUALITY_COLUMNS
#: Deterministic append order for decisive-only outputs (corner IDs are explicit).
DECISIVE_IDENTITY_COLUMN_ORDER: tuple[str, ...] = (
    FIGHT_ID_COLUMN,
    EVENT_ID_COLUMN,
    "red_corner_id",
    "blue_corner_id",
    "winner_id",
    "loser_id",
    FIGHT_URL_COLUMN,
    EVENT_URL_COLUMN,
    "red_corner_url",
    "blue_corner_url",
    "winner_url",
    "loser_url",
    RED_CORNER_COLUMN,
    BLUE_CORNER_COLUMN,
    SOURCE_PROVIDER_COLUMN,
    IDENTITY_STATUS_COLUMN,
    RECORD_STATE_COLUMN,
    CHECK_RESULTS_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
)

CORNER_RED = "red"
CORNER_BLUE = "blue"
DEFAULT_CORNER_ORIENTATION: dict[str, str] = {
    RED_CORNER_COLUMN: CORNER_RED,
    BLUE_CORNER_COLUMN: CORNER_BLUE,
}
SOURCE_PROVIDER_UFCSTATS = "ufcstats"

#: Documented fallback key for genuinely pre-ID historical rows.
LEGACY_IDENTITY_COLUMNS: tuple[str, ...] = (
    "red_fighter_name",
    "blue_fighter_name",
    "event_date",
    "event_name",
    "method",
    "round",
    "time",
)

#: Result aliases accepted from UFCStats source markers.
RESULT_ALIASES: dict[str, str] = {
    "W": "W",
    "WIN": "W",
    "L": "L",
    "LOSS": "L",
    "D": "D",
    "DRAW": "D",
    "NC": "NC",
    "N/C": "NC",
    "NO CONTEST": "NC",
    "NO-CONTEST": "NC",
}

MISSING_IDENTIFIERS = frozenset(
    {"", "-", "--", "---", "none", "nan", "null", "n/a", "na", "<na>"}
)


def is_missing_value(value: object) -> bool:
    """Return True for None/NaN/NA-like scalar values without importing pandas."""

    if value is None:
        return True
    if type(value).__name__ in {"NAType", "NaTType"}:
        return True
    try:
        if bool(value != value):
            return True
    except Exception:
        return True
    return False


def is_valid_identifier(value: object) -> bool:
    """Return True when a source identifier is present and not a placeholder."""

    if is_missing_value(value):
        return False
    text = str(value).strip()
    if not text:
        return False
    return text.lower() not in MISSING_IDENTIFIERS


is_valid_fight_id = is_valid_identifier


def normalize_result_marker(value: object) -> str:
    """Normalize raw result markers into the small canonical set W/L/D/NC."""

    if is_missing_value(value):
        return "-"
    normalized = RESULT_ALIASES.get(str(value).strip().upper())
    if normalized is None:
        raise ValueError(f"Unsupported result marker: {value}")
    return normalized


def derive_fight_outcome(red_result: object, blue_result: object) -> str:
    """Derive the canonical fight-level outcome from red/blue result markers."""

    red = normalize_result_marker(red_result)
    blue = normalize_result_marker(blue_result)

    if red == "W" and blue == "L":
        return FightOutcome.RED_WIN.value
    if red == "L" and blue == "W":
        return FightOutcome.BLUE_WIN.value
    if red == "D" and blue == "D":
        return FightOutcome.DRAW.value
    if red == "NC" and blue == "NC":
        return FightOutcome.NO_CONTEST.value

    raise ValueError(f"Unsupported fight outcome combination: {red}/{blue}")


def _key_component(value: object) -> str:
    if is_missing_value(value):
        return ""
    return str(value).strip().upper()


def legacy_identity_key(row: Mapping[str, Any] | Any) -> tuple[str, ...]:
    """Return the documented composite fallback key for a pre-ID row."""

    getter = row.get
    return tuple(_key_component(getter(column)) for column in LEGACY_IDENTITY_COLUMNS)


def legacy_identity_key_string(row: Mapping[str, Any] | Any) -> str:
    """Serialize the legacy fallback key for quarantine grain keys."""

    return "|".join(legacy_identity_key(row))


def fight_record_key(row: Mapping[str, Any] | Any) -> str:
    """Return the stable or legacy grain key for a fight-total row."""

    fight_id = row.get(FIGHT_ID_COLUMN)
    if is_valid_fight_id(fight_id):
        return str(fight_id).strip()
    return f"legacy:{legacy_identity_key_string(row)}"


def round_record_key(fight_id: object, round_number: object) -> str:
    """Return the grain key for a per-round observation."""

    return f"{fight_id}:{round_number}"


# ---------------------------------------------------------------------------
# Quarantine schema and builders
# ---------------------------------------------------------------------------

QUARANTINE_COLUMNS: tuple[str, ...] = (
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


@dataclass(frozen=True)
class QuarantineRecord:
    """One failed check retained for repair and audit."""

    record_type: str
    record_key: str
    check_code: str
    severity: str
    check_result: str
    propagation_target: str
    detail: str = ""
    observed_json: str = "{}"
    fight_id: str = ""
    event_id: str = ""
    red_fighter_id: str = ""
    blue_fighter_id: str = ""
    source_provider: str = ""
    fight_url: str = ""
    event_url: str = ""
    red_fighter_url: str = ""
    blue_fighter_url: str = ""
    red_corner: str = ""
    blue_corner: str = ""

    def to_row(self) -> dict[str, Any]:
        """Flatten to the normative CSV/dict quarantine row schema."""

        return {
            "record_type": self.record_type,
            "record_key": self.record_key,
            "fight_id": self.fight_id,
            "event_id": self.event_id,
            "red_fighter_id": self.red_fighter_id,
            "blue_fighter_id": self.blue_fighter_id,
            "source_provider": self.source_provider,
            "fight_url": self.fight_url,
            "event_url": self.event_url,
            "red_fighter_url": self.red_fighter_url,
            "blue_fighter_url": self.blue_fighter_url,
            "red_corner": self.red_corner,
            "blue_corner": self.blue_corner,
            "check_code": self.check_code,
            "severity": self.severity,
            "check_result": self.check_result,
            "propagation_target": self.propagation_target,
            "detail": self.detail,
            "observed": self.observed_json,
        }


def _text(value: object) -> str:
    if is_missing_value(value):
        return ""
    return str(value).strip()


def build_quarantine_record(
    *,
    record_type: RecordType | str,
    record_key: str,
    check: CheckRecord,
    propagation_target: PropagationTarget | str = PropagationTarget.SELF,
    observed: Mapping[str, Any] | None = None,
    detail: str = "",
    source_row: Mapping[str, Any] | None = None,
    **provenance: Any,
) -> QuarantineRecord:
    """Build one quarantine row from a check outcome and observed values."""

    source = source_row or {}
    provenance_values: dict[str, Any] = {
        "fight_id": source.get(FIGHT_ID_COLUMN, ""),
        "event_id": source.get(EVENT_ID_COLUMN, ""),
        "red_fighter_id": source.get(RED_FIGHTER_ID_COLUMN, ""),
        "blue_fighter_id": source.get(BLUE_FIGHTER_ID_COLUMN, ""),
        "source_provider": source.get(SOURCE_PROVIDER_COLUMN, ""),
        "fight_url": source.get(FIGHT_URL_COLUMN, ""),
        "event_url": source.get(EVENT_URL_COLUMN, ""),
        "red_fighter_url": source.get(RED_FIGHTER_URL_COLUMN, ""),
        "blue_fighter_url": source.get(BLUE_FIGHTER_URL_COLUMN, ""),
        "red_corner": source.get(RED_CORNER_COLUMN, ""),
        "blue_corner": source.get(BLUE_CORNER_COLUMN, ""),
    }
    for key, value in provenance.items():
        if key in provenance_values:
            provenance_values[key] = value
    provenance_values = {key: _text(value) for key, value in provenance_values.items()}

    observed_payload = {
        _text(key): _plain_value(value) for key, value in (observed or {}).items()
    }
    return QuarantineRecord(
        record_type=str(_value(record_type)),
        record_key=str(record_key),
        check_code=check.code,
        severity=check.severity,
        check_result=check.result,
        propagation_target=str(_value(propagation_target)),
        detail=str(detail or check.detail),
        observed_json=json.dumps(observed_payload, sort_keys=True, separators=(",", ":"), default=str),
        **provenance_values,
    )


def _plain_value(value: Any) -> Any:
    if is_missing_value(value):
        return None
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value


def quarantine_records_for_failures(
    checks: Sequence[CheckRecord],
    *,
    record_type: RecordType | str,
    record_key: str,
    propagation_target: PropagationTarget | str = PropagationTarget.SELF,
    observed: Mapping[str, Any] | None = None,
    detail: str = "",
    source_row: Mapping[str, Any] | None = None,
    hard_only: bool = True,
    **provenance: Any,
) -> list[QuarantineRecord]:
    """Build quarantine rows for failed hard (or all failed) checks."""

    records: list[QuarantineRecord] = []
    for check in checks:
        if check.result != CheckResult.FAIL.value:
            continue
        if hard_only and check.severity != Severity.HARD.value:
            continue
        records.append(
            build_quarantine_record(
                record_type=record_type,
                record_key=record_key,
                check=check,
                propagation_target=propagation_target,
                observed=observed,
                detail=detail,
                source_row=source_row,
                **provenance,
            )
        )
    return records


__all__ = [
    "CHECK_DEFINITIONS",
    "CHECK_RESULTS_COLUMN",
    "BLUE_CORNER_COLUMN",
    "BLUE_FIGHTER_ID_COLUMN",
    "BLUE_FIGHTER_URL_COLUMN",
    "CORNER_BLUE",
    "CORNER_ORIENTATION_COLUMNS",
    "CORNER_RED",
    "CheckCode",
    "CheckDefinition",
    "CheckOutcome",
    "CheckRecord",
    "CheckResult",
    "DEFAULT_CORNER_ORIENTATION",
    "DECISIVE_IDENTITY_COLUMN_ORDER",
    "EVENT_ID_COLUMN",
    "EVENT_URL_COLUMN",
    "FIGHT_ID_COLUMN",
    "FIGHT_URL_COLUMN",
    "FightOutcome",
    "HARD_CHECK_CODES",
    "IDENTITY_CHECK_CODES",
    "IDENTITY_COLUMNS",
    "IDENTITY_PROVENANCE_COLUMNS",
    "IDENTITY_STATUS_COLUMN",
    "IdentityStatus",
    "LEGACY_IDENTITY_COLUMNS",
    "MISSING_IDENTIFIERS",
    "NotCheckedReason",
    "OUTPUT_IDENTITY_COLUMN_ORDER",
    "PROVENANCE_COLUMNS",
    "PropagationTarget",
    "QUALITY_COLUMNS",
    "QUARANTINE_COLUMNS",
    "QuarantineRecord",
    "RECORD_STATE_COLUMN",
    "RED_CORNER_COLUMN",
    "RED_FIGHTER_ID_COLUMN",
    "RED_FIGHTER_URL_COLUMN",
    "RESULT_ALIASES",
    "ROUND_RECONCILIATION_STATUS_COLUMN",
    "RecordState",
    "RecordType",
    "RoundReconciliationStatus",
    "SOURCE_PROVIDER_COLUMN",
    "SOURCE_PROVIDER_UFCSTATS",
    "SOURCE_URL_COLUMNS",
    "Severity",
    "WARNING_CHECK_CODES",
    "aggregate_record_state",
    "build_quarantine_record",
    "check_fail",
    "check_not_checked",
    "check_pass",
    "check_severity",
    "combine_record_state",
    "derive_fight_outcome",
    "deserialize_checks",
    "fight_record_key",
    "has_hard_failure",
    "is_missing_value",
    "is_valid_fight_id",
    "is_valid_identifier",
    "legacy_identity_key",
    "legacy_identity_key_string",
    "make_check",
    "merge_check_payload",
    "normalize_result_marker",
    "quarantine_records_for_failures",
    "round_record_key",
    "serialize_checks",
    "stricter_record_state",
]
