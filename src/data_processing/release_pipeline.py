"""Reproducible auditable dataset release regeneration (Issue #23).

Public entry points
-------------------
``python -m src.data_processing.release_pipeline``
    Rebuild every tracked analytical output plus the raw evidence snapshots,
    unified quarantine artifact, quality summary, and OCR benchmark report.

``regenerate_release(paths)``
    Path-based programmatic entry point used by the CLI and smoke tests.

``build_release_artifacts(...)``
    Pure in-memory seam used by focused tests.

The release boundary wires the already-verified identity/outcome validation,
round-set reconciliation, audited scorecard attachment, and deterministic OCR
benchmark modules.  It adds no second validation or acceptance policy for
derived views: decisive-only rows are filtered from trusted all-bouts rows,
and merged scorecards start from the trusted fight totals.
"""

from __future__ import annotations

import argparse
from collections import Counter
import copy
from dataclasses import dataclass
from datetime import date, datetime
import json
from pathlib import Path
import shutil
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd  # type: ignore[import-untyped]

from .fidelity_contract import (
    BLUE_CORNER_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
    BLUE_FIGHTER_URL_COLUMN,
    CHECK_RESULTS_COLUMN,
    EVENT_ID_COLUMN,
    FIGHT_ID_COLUMN,
    FIGHT_URL_COLUMN,
    IDENTITY_STATUS_COLUMN,
    QUALITY_COLUMNS,
    QUARANTINE_COLUMNS,
    RECORD_STATE_COLUMN,
    RED_CORNER_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    RED_FIGHTER_URL_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
    SOURCE_PROVIDER_COLUMN,
    CheckCode,
    CheckRecord,
    NotCheckedReason,
    PropagationTarget,
    RecordState,
    RecordType,
    RoundReconciliationStatus,
    Severity,
    build_quarantine_record,
    check_fail,
    check_not_checked,
    combine_record_state,
    fight_record_key,
    is_missing_value,
    is_valid_fight_id,
    is_valid_identifier,
    legacy_identity_key_string,
    serialize_checks,
)
from .fight_validation import (
    IDENTITY_OR_OUTCOME_CODES,
    FightTotalAssessment,
    validate_fight_totals,
)
from .reconciliation import (
    CERTIFIED_ROUND_STATUSES,
    FIGHT_TOTAL_METRIC_VALID,
    FightReconciliation,
    reconcile_fight,
)
from .round_validation import (
    CHECK_FAIL,
    CHECK_NOT_CHECKED,
    CHECK_PASS,
    ROUND_CHECK_ORDER,
    STATUS_INVALID,
    STATUS_RECONCILED,
    STATUS_RECONCILED_WITH_NOT_CHECKED,
    STATUS_UNAVAILABLE,
    Check as RoundCheck,
    CornerRoundStats,
    QuarantineRecord as RoundQuarantineRecord,
    RoundSetValidation,
    ValidatedRound,
    validate_round_set,
)
from .scorecard_attachment import (
    MATCH_STATUS_AMBIGUOUS,
    MATCH_STATUS_UNAVAILABLE,
    MATCH_STATUS_UNIQUE,
    MATCH_STATUS_UNMATCHED,
    QUARANTINE_COLUMNS as UNIFIED_QUARANTINE_COLUMNS,
    SCORECARD_MATCH_UNIQUE,
    ScorecardAttachmentResult,
    attach_scorecards_to_trusted_fights,
)
from .stats_processing import (
    DatasetPaths,
    build_processed_all_bouts_from_trusted,
    build_processed_decisive_only,
    normalize_event_date_value,
    prepare_fights_for_validation,
)
from ..scorecard_OCR.benchmark import (
    BenchmarkReport,
    evaluate_benchmark,
    load_benchmark,
    write_benchmark_report,
)


RELEASE_SCHEMA_VERSION = "release-quality-v1"

ROUND_SOURCE_COLUMNS: tuple[str, ...] = (
    "fight_id",
    "round_number",
    "round_label",
    "round_table_status",
    "event_id",
    "event_name",
    "event_date",
    "red_fighter_id",
    "blue_fighter_id",
    "red_fighter_name",
    "blue_fighter_name",
    "fight_url",
    "event_url",
    "red_fighter_url",
    "blue_fighter_url",
    "red_corner",
    "blue_corner",
    "source_provider",
    "red_fighter_KD",
    "blue_fighter_KD",
    "red_fighter_sig_str",
    "blue_fighter_sig_str",
    "red_fighter_sig_str_pct",
    "blue_fighter_sig_str_pct",
    "red_fighter_total_str",
    "blue_fighter_total_str",
    "red_fighter_TD",
    "blue_fighter_TD",
    "red_fighter_TD_pct",
    "blue_fighter_TD_pct",
    "red_fighter_sub_att",
    "blue_fighter_sub_att",
    "red_fighter_rev",
    "blue_fighter_rev",
    "red_fighter_ctrl",
    "blue_fighter_ctrl",
    "red_fighter_sig_str_head",
    "blue_fighter_sig_str_head",
    "red_fighter_sig_str_body",
    "blue_fighter_sig_str_body",
    "red_fighter_sig_str_leg",
    "blue_fighter_sig_str_leg",
    "red_fighter_sig_str_distance",
    "blue_fighter_sig_str_distance",
    "red_fighter_sig_str_clinch",
    "blue_fighter_sig_str_clinch",
    "red_fighter_sig_str_ground",
    "blue_fighter_sig_str_ground",
)

CERTIFIED_ROUND_CONTEXT_COLUMNS: tuple[str, ...] = (
    "fight_id",
    "round_number",
    "event_id",
    "event_name",
    "event_date",
    "red_fighter_id",
    "blue_fighter_id",
    "red_fighter_name",
    "blue_fighter_name",
    "fight_url",
    "event_url",
    "red_fighter_url",
    "blue_fighter_url",
    "red_corner",
    "blue_corner",
    "source_provider",
)

_BREAKDOWN_METRICS: tuple[str, ...] = (
    "sig_str_head",
    "sig_str_body",
    "sig_str_leg",
    "sig_str_distance",
    "sig_str_clinch",
    "sig_str_ground",
)


def _corner_metric_columns(corner: str) -> tuple[str, ...]:
    prefix = f"{corner}_fighter_"
    base = (
        f"{prefix}KD",
        f"{prefix}sig_str_landed",
        f"{prefix}sig_str_attempted",
        f"{prefix}sig_str_pct",
        f"{prefix}sig_str_pct_state",
        f"{prefix}total_str_landed",
        f"{prefix}total_str_attempted",
        f"{prefix}TD_landed",
        f"{prefix}TD_attempted",
        f"{prefix}TD_pct",
        f"{prefix}TD_pct_state",
        f"{prefix}sub_att",
        f"{prefix}rev",
        f"{prefix}ctrl",
    )
    breakdown = tuple(
        f"{prefix}{metric}_{suffix}"
        for metric in _BREAKDOWN_METRICS
        for suffix in ("landed", "attempted")
    )
    return base + breakdown


CERTIFIED_ROUND_COLUMNS: tuple[str, ...] = (
    CERTIFIED_ROUND_CONTEXT_COLUMNS
    + _corner_metric_columns("red")
    + _corner_metric_columns("blue")
    + QUALITY_COLUMNS
)

_EXTRA_SCORECARD_QUARANTINE_COLUMNS: tuple[str, ...] = tuple(
    column
    for column in UNIFIED_QUARANTINE_COLUMNS
    if column not in QUARANTINE_COLUMNS
)

_PROVENANCE_EXPORT_COLUMNS: tuple[str, ...] = (
    FIGHT_ID_COLUMN,
    EVENT_ID_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
    SOURCE_PROVIDER_COLUMN,
    FIGHT_URL_COLUMN,
    "event_url",
    RED_FIGHTER_URL_COLUMN,
    BLUE_FIGHTER_URL_COLUMN,
    RED_CORNER_COLUMN,
    BLUE_CORNER_COLUMN,
)

_ARTIFACT_KEYS: tuple[str, ...] = (
    "all_bouts_fight_totals",
    "decisive_only",
    "certified_per_round",
    "merged_scorecards",
    "raw_fight_totals",
    "raw_rounds",
    "raw_scorecards",
    "quarantine",
    "quality_summary",
    "ocr_benchmark_report",
)


class QualityAccountingError(ValueError):
    """Raised when quality-summary counts or coverage checks do not reconcile."""

    def __init__(self, failures: Sequence[str]) -> None:
        self.failures = tuple(failures)
        detail = "; ".join(self.failures) if self.failures else "unknown mismatch"
        super().__init__(f"Release quality accounting mismatch: {detail}")


@dataclass(frozen=True)
class ReleaseFightOutcome:
    """Per-fight release decision combining validation and reconciliation."""

    position: int
    raw_row: Mapping[str, Any]
    assessment: FightTotalAssessment
    reconciliation: FightReconciliation | None
    round_set: RoundSetValidation | None
    stable_fight_id: str | None
    record_state: str
    round_reconciliation_status: str
    row_checks: tuple[CheckRecord, ...]
    fight_grain_checks: tuple[CheckRecord, ...]
    round_grain_checks: tuple[CheckRecord, ...]
    round_row_checks: tuple[CheckRecord, ...]
    certified_rounds: tuple[ValidatedRound, ...]
    round_set_record_state: str
    quarantine_rows: tuple[dict[str, Any], ...]
    fight_total_included: bool
    raw_round_row_count: int = 0
    raw_round_non_marker_count: int = 0


@dataclass(frozen=True)
class ReleaseResult:
    """All generated release artifacts held in memory."""

    trusted_all_bouts: pd.DataFrame
    decisive_only: pd.DataFrame
    certified_per_round: pd.DataFrame
    merged_scorecards: pd.DataFrame
    quarantine: pd.DataFrame
    quality_summary: dict[str, Any]
    benchmark_report: dict[str, Any]
    raw_fight_totals: pd.DataFrame
    raw_rounds: pd.DataFrame
    raw_scorecards: pd.DataFrame
    fight_outcomes: tuple[ReleaseFightOutcome, ...]
    scorecard_result: ScorecardAttachmentResult

    @property
    def all_bouts(self) -> pd.DataFrame:
        return self.trusted_all_bouts

    @property
    def processed_all_bouts(self) -> pd.DataFrame:
        return self.trusted_all_bouts

    @property
    def processed_decisive(self) -> pd.DataFrame:
        return self.decisive_only

    @property
    def certified_rounds(self) -> pd.DataFrame:
        return self.certified_per_round

    @property
    def merged(self) -> pd.DataFrame:
        return self.merged_scorecards


def _plain_text(value: Any) -> str:
    if is_missing_value(value):
        return ""
    return str(value).strip()


def _is_round_table_missing_marker(row: Mapping[str, Any]) -> bool:
    return _plain_text(row.get("round_table_status")).lower() == "missing"


def _json_safe(value: Any) -> Any:
    if is_missing_value(value):
        return None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return value
    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except (TypeError, ValueError):
            pass
    return str(value)


def _json_dumps(value: Any) -> str:
    return json.dumps(
        _json_safe(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def _contract_check(check: Any) -> CheckRecord:
    """Convert a fight/round check object into the shared contract record."""

    return CheckRecord(
        code=str(check.code),
        result=str(check.result),
        severity=str(check.severity),
        detail=str(check.detail or ""),
        reason=str(check.reason or ""),
    )


def _total_check_to_round_check(check: Any) -> RoundCheck:
    record = check.to_contract_record()
    severity = (
        Severity.WARNING.value
        if record.result == CHECK_NOT_CHECKED
        else record.severity
    )
    return RoundCheck(
        code=record.code,
        severity=severity,
        result=record.result,
        reason=record.reason or None,
        detail=record.detail or None,
    )


def _dedupe_checks(checks: Iterable[CheckRecord]) -> tuple[CheckRecord, ...]:
    by_code: dict[str, CheckRecord] = {}
    order: list[str] = []
    for check in checks:
        if check.code not in by_code:
            order.append(check.code)
        by_code[check.code] = check
    return tuple(by_code[code] for code in order)


def _merge_checks(
    first: Sequence[CheckRecord], second: Sequence[CheckRecord]
) -> tuple[CheckRecord, ...]:
    return _dedupe_checks([*first, *second])


def _provenance_values(mapping: Mapping[str, Any]) -> dict[str, str]:
    return {
        column: _plain_text(mapping.get(column))
        for column in _PROVENANCE_EXPORT_COLUMNS
    }


def _unified_quarantine_row(
    *,
    record_type: str,
    record_key: str,
    check_code: str,
    severity: str,
    check_result: str,
    propagation_target: str,
    detail: str,
    observed: Mapping[str, Any] | Sequence[Any] | None,
    provenance: Mapping[str, Any],
    scorecard_id: str = "",
    source_image: str = "",
    source_url: str = "",
    parser_version: str = "",
    ocr_confidence: Any = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "record_type": record_type,
        "record_key": record_key,
        "fight_id": _plain_text(provenance.get(FIGHT_ID_COLUMN)),
        "event_id": _plain_text(provenance.get(EVENT_ID_COLUMN)),
        "red_fighter_id": _plain_text(provenance.get(RED_FIGHTER_ID_COLUMN)),
        "blue_fighter_id": _plain_text(provenance.get(BLUE_FIGHTER_ID_COLUMN)),
        "source_provider": _plain_text(provenance.get(SOURCE_PROVIDER_COLUMN)),
        "fight_url": _plain_text(provenance.get(FIGHT_URL_COLUMN)),
        "event_url": _plain_text(provenance.get("event_url")),
        "red_fighter_url": _plain_text(provenance.get(RED_FIGHTER_URL_COLUMN)),
        "blue_fighter_url": _plain_text(provenance.get(BLUE_FIGHTER_URL_COLUMN)),
        "red_corner": _plain_text(provenance.get(RED_CORNER_COLUMN)),
        "blue_corner": _plain_text(provenance.get(BLUE_CORNER_COLUMN)),
        "check_code": check_code,
        "severity": severity,
        "check_result": check_result,
        "propagation_target": propagation_target,
        "detail": str(detail or ""),
        "observed": _json_dumps(observed if observed is not None else {}),
        "scorecard_id": scorecard_id,
        "source_image": source_image,
        "source_url": source_url,
        "parser_version": parser_version,
        "ocr_confidence": _json_safe(ocr_confidence),
    }
    return row


def _round_quarantine_to_unified(
    record: RoundQuarantineRecord,
    *,
    raw_total: Mapping[str, Any] | None,
    fallback_fight_id: str | None = None,
    fallback_record_key: str | None = None,
) -> dict[str, Any]:
    grain = dict(record.grain_key or {})
    grain_fight_id = _plain_text(grain.get("fight_id")) or (
        fallback_fight_id or ""
    )
    if record.record_type == RecordType.FIGHT_TOTAL.value:
        if raw_total is not None:
            record_key = fight_record_key(raw_total)
        else:
            record_key = grain_fight_id or fallback_record_key or "legacy:"
    else:
        if grain_fight_id:
            record_key = grain_fight_id
        elif fallback_record_key:
            record_key = fallback_record_key
        elif raw_total is not None:
            record_key = fight_record_key(raw_total)
        else:
            record_key = "legacy:"

    provenance = dict(record.source_provenance)
    if not _plain_text(provenance.get(FIGHT_ID_COLUMN)) and grain_fight_id:
        provenance[FIGHT_ID_COLUMN] = grain_fight_id
    if not _plain_text(provenance.get(RED_CORNER_COLUMN)):
        provenance[RED_CORNER_COLUMN] = "red"
    if not _plain_text(provenance.get(BLUE_CORNER_COLUMN)):
        provenance[BLUE_CORNER_COLUMN] = "blue"

    observed: Mapping[str, Any] | Sequence[Any]
    if isinstance(record.observed, Mapping):
        observed = record.observed
    elif isinstance(record.observed, Sequence) and not isinstance(
        record.observed, (str, bytes)
    ):
        observed = list(record.observed)
    else:
        observed = {"value": record.observed}

    return _unified_quarantine_row(
        record_type=str(record.record_type),
        record_key=record_key,
        check_code=record.check_code,
        severity=record.severity,
        check_result=record.result,
        propagation_target=record.propagation_target,
        detail=record.detail or "",
        observed=observed,
        provenance=provenance,
    )


def _assessment_quarantine_rows(
    row_mapping: Mapping[str, Any],
    assessment: FightTotalAssessment,
) -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    provenance = _provenance_values(row_mapping)
    for check in assessment.checks:
        if check.check_result != CHECK_FAIL or check.severity != Severity.HARD.value:
            continue
        record = build_quarantine_record(
            record_type=RecordType.FIGHT_TOTAL,
            record_key=assessment.grain_key,
            check=check.to_contract_record(),
            propagation_target=(
                assessment.propagation_target
                or PropagationTarget.FIGHT_TOTAL.value
            ),
            observed=assessment.observed_values,
            detail=check.message or "",
            source_row=row_mapping,
        )
        built = record.to_row()
        rows.append(
            _unified_quarantine_row(
                record_type=str(built["record_type"]),
                record_key=str(built["record_key"]),
                check_code=str(built["check_code"]),
                severity=str(built["severity"]),
                check_result=str(built["check_result"]),
                propagation_target=str(built["propagation_target"]),
                detail=str(built["detail"]),
                observed=_json_loads_or_raw(str(built["observed"])),
                provenance=provenance,
            )
        )
    return tuple(rows)


def _json_loads_or_raw(payload: str) -> Any:
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return payload


def _legacy_unavailable_checks() -> tuple[CheckRecord, ...]:
    checks: list[CheckRecord] = [
        check_fail(
            CheckCode.ROUND_TABLE_MISSING,
            detail="no per-round table available for legacy fallback fight",
        )
    ]
    for code_value in ROUND_CHECK_ORDER:
        if code_value == CheckCode.ROUND_TABLE_MISSING.value:
            continue
        code = CheckCode(code_value)
        if code is CheckCode.ROUND_FIGHT_ID_REQUIRED:
            checks.append(
                check_not_checked(
                    code,
                    reason=NotCheckedReason.NOT_APPLICABLE,
                    detail="legacy fallback record has no stable fight_id",
                )
            )
        else:
            checks.append(
                check_not_checked(
                    code,
                    reason=NotCheckedReason.EVIDENCE_UNAVAILABLE,
                    detail="per-round table unavailable",
                )
            )
    checks.append(
        check_not_checked(
            CheckCode.ROUND_TOTAL_RECONCILIATION,
            reason=NotCheckedReason.EVIDENCE_UNAVAILABLE,
            detail="per-round table unavailable",
        )
    )
    return tuple(checks)


def _identity_is_trusted(assessment: FightTotalAssessment) -> bool:
    if assessment.identity_status == "invalid":
        return False
    return not any(
        code in IDENTITY_OR_OUTCOME_CODES for code in assessment.hard_failure_codes
    )


def _certified_round_checks(result: FightReconciliation) -> tuple[CheckRecord, ...]:
    checks: list[CheckRecord] = [
        _contract_check(check) for check in result.round_set.checks
    ]
    for check in result.reconciliation_checks:
        if check.code == FIGHT_TOTAL_METRIC_VALID:
            continue
        if check.result == CHECK_FAIL and check.severity == Severity.HARD.value:
            continue
        checks.append(_contract_check(check))
    return _dedupe_checks(checks)


def _finish_round_argument(value: object) -> object:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if hasattr(value, "item"):
        try:
            native = value.item()
        except (TypeError, ValueError):
            return value
        if isinstance(native, float) and native.is_integer():
            return int(native)
        return native
    return value


def _build_fight_outcomes(
    annotated: pd.DataFrame,
    assessments: Sequence[FightTotalAssessment],
    raw_round_rows: Sequence[Mapping[str, Any]],
) -> tuple[
    list[ReleaseFightOutcome],
    list[dict[str, Any]],
    list[CheckRecord],
    int,
    int,
]:
    """Validate/reconcile every fight total and collect orphan round evidence."""

    if len(annotated) != len(assessments):
        raise QualityAccountingError(
            ["annotated fight-total rows do not match validation assessments"]
        )

    stable_round_rows: dict[str, list[dict[str, Any]]] = {}
    unstable_round_rows: list[dict[str, Any]] = []
    for raw in raw_round_rows:
        row = dict(raw)
        fid_raw = row.get(FIGHT_ID_COLUMN)
        if is_valid_fight_id(fid_raw):
            stable_round_rows.setdefault(str(fid_raw).strip(), []).append(row)
        else:
            unstable_round_rows.append(row)

    outcomes: list[ReleaseFightOutcome] = []
    extra_quarantine: list[dict[str, Any]] = []
    extra_round_checks: list[CheckRecord] = []

    for position, (assessment, annotated_index) in enumerate(
        zip(assessments, annotated.index)
    ):
        row = dict(annotated.loc[annotated_index].to_dict())
        fight_id_value = row.get(FIGHT_ID_COLUMN)
        stable_id = (
            str(fight_id_value).strip() if is_valid_fight_id(fight_id_value) else None
        )
        raw_rows_for_fight: list[dict[str, Any]] = []
        non_marker_rows: list[dict[str, Any]] = []
        if stable_id is not None:
            raw_rows_for_fight = stable_round_rows.pop(stable_id, [])
            non_marker_rows = [
                item
                for item in raw_rows_for_fight
                if not _is_round_table_missing_marker(item)
            ]

        assessment_checks = tuple(
            check.to_contract_record() for check in assessment.checks
        )
        identity_trusted = _identity_is_trusted(assessment)

        if stable_id is not None and is_valid_identifier(stable_id):
            validation_rows: list[Mapping[str, Any]] | None = (
                list(non_marker_rows) if non_marker_rows else None
            )
            round_set = validate_round_set(
                stable_id,
                validation_rows,
                finish_round=_finish_round_argument(row.get("round")),
                scheduled_rounds=None,
                time_format=row.get("time_format"),
                finish_method=row.get("method"),
                identity_trusted=identity_trusted,
                source_provenance=_provenance_values(row),
            )
            upstream_checks = tuple(
                _total_check_to_round_check(check) for check in assessment.checks
            )
            reconciliation = reconcile_fight(
                row,
                round_set,
                fight_total_checks=upstream_checks,
                fight_identity_trusted=identity_trusted,
                source_provenance=_provenance_values(row),
            )
            row_checks = _dedupe_checks(
                _contract_check(check) for check in reconciliation.checks
            )
            fight_grain_checks = _merge_checks(
                assessment_checks,
                tuple(
                    _contract_check(check)
                    for check in reconciliation.reconciliation_checks
                ),
            )
            round_grain_checks = tuple(
                _contract_check(check) for check in round_set.checks
            )
            round_row_checks = _certified_round_checks(reconciliation)
            quarantine_rows = tuple(
                _round_quarantine_to_unified(
                    record,
                    raw_total=reconciliation.raw_fight_total,
                    fallback_fight_id=stable_id,
                )
                for record in reconciliation.quarantine
            )
            outcomes.append(
                ReleaseFightOutcome(
                    position=position,
                    raw_row=row,
                    assessment=assessment,
                    reconciliation=reconciliation,
                    round_set=round_set,
                    stable_fight_id=stable_id,
                    record_state=reconciliation.fight_total_record_state,
                    round_reconciliation_status=(
                        reconciliation.round_reconciliation_status
                    ),
                    row_checks=row_checks,
                    fight_grain_checks=fight_grain_checks,
                    round_grain_checks=round_grain_checks,
                    round_row_checks=round_row_checks,
                    certified_rounds=reconciliation.certified_rounds,
                    round_set_record_state=reconciliation.round_set_record_state,
                    quarantine_rows=quarantine_rows,
                    fight_total_included=reconciliation.fight_total_included,
                    raw_round_row_count=len(raw_rows_for_fight),
                    raw_round_non_marker_count=len(non_marker_rows),
                )
            )
            continue

        if not identity_trusted:
            hard_quarantine = _assessment_quarantine_rows(row, assessment)
            outcomes.append(
                ReleaseFightOutcome(
                    position=position,
                    raw_row=row,
                    assessment=assessment,
                    reconciliation=None,
                    round_set=None,
                    stable_fight_id=None,
                    record_state=RecordState.QUARANTINED.value,
                    round_reconciliation_status=STATUS_INVALID,
                    row_checks=assessment_checks,
                    fight_grain_checks=assessment_checks,
                    round_grain_checks=(),
                    round_row_checks=(),
                    certified_rounds=(),
                    round_set_record_state=RecordState.QUARANTINED.value,
                    quarantine_rows=hard_quarantine,
                    fight_total_included=False,
                    raw_round_row_count=len(raw_rows_for_fight),
                    raw_round_non_marker_count=len(non_marker_rows),
                )
            )
            continue

        synthetic_round_checks = _legacy_unavailable_checks()
        final_state = combine_record_state(
            _plain_text(assessment.record_state) if assessment.record_state else None,
            RecordState.WARNING,
        ).value
        row_checks = _merge_checks(assessment_checks, synthetic_round_checks)
        assessment_quarantine = (
            _assessment_quarantine_rows(row, assessment)
            if final_state == RecordState.QUARANTINED.value
            else ()
        )
        outcomes.append(
            ReleaseFightOutcome(
                position=position,
                raw_row=row,
                assessment=assessment,
                reconciliation=None,
                round_set=None,
                stable_fight_id=None,
                record_state=final_state,
                round_reconciliation_status=STATUS_UNAVAILABLE,
                row_checks=row_checks,
                fight_grain_checks=assessment_checks,
                round_grain_checks=synthetic_round_checks,
                round_row_checks=(),
                certified_rounds=(),
                round_set_record_state=RecordState.WARNING.value,
                quarantine_rows=assessment_quarantine,
                fight_total_included=final_state != RecordState.QUARANTINED.value,
                raw_round_row_count=len(raw_rows_for_fight),
                raw_round_non_marker_count=len(non_marker_rows),
            )
        )

    # Any stable round observations left over have no trusted fight total.
    orphan_round_rows = 0
    orphan_round_sets = 0
    for fid, rows in sorted(stable_round_rows.items()):
        orphan_round_sets += 1
        orphan_round_rows += len(rows)
        provenance = _provenance_values(rows[0] if rows else {})
        provenance[FIGHT_ID_COLUMN] = fid
        check = check_fail(
            CheckCode.FIGHT_TOTAL_IDENTITY_MATCH,
            detail=f"round set fight_id={fid} has no matching fight total",
        )
        extra_quarantine.append(
            _unified_quarantine_row(
                record_type=RecordType.ROUND_SET.value,
                record_key=fid,
                check_code=check.code,
                severity=check.severity,
                check_result=check.result,
                propagation_target=PropagationTarget.ROUND_SET.value,
                detail=check.detail,
                observed={"rounds": rows},
                provenance=provenance,
            )
        )
        extra_round_checks.append(check)

    if unstable_round_rows:
        orphan_round_sets += 1
        orphan_round_rows += len(unstable_round_rows)
        first_row = unstable_round_rows[0]
        provenance = _provenance_values(first_row)
        fallback_key = f"legacy:{legacy_identity_key_string(first_row)}"
        unstable_set = validate_round_set(
            None,
            unstable_round_rows,
            finish_round=None,
            time_format=None,
            finish_method=None,
            identity_trusted=True,
            source_provenance=provenance,
        )
        for round_check in unstable_set.checks:
            extra_round_checks.append(_contract_check(round_check))
        for record in unstable_set.quarantine:
            extra_quarantine.append(
                _round_quarantine_to_unified(
                    record,
                    raw_total=None,
                    fallback_fight_id=None,
                    fallback_record_key=fallback_key,
                )
            )

    return (
        outcomes,
        extra_quarantine,
        extra_round_checks,
        orphan_round_rows,
        orphan_round_sets,
    )


def _metric_values(
    corner: str, stats: CornerRoundStats
) -> dict[str, Any]:
    prefix = f"{corner}_fighter_"
    values: dict[str, Any] = {
        f"{prefix}KD": stats.knockdowns,
        f"{prefix}sig_str_landed": stats.significant_strikes.landed,
        f"{prefix}sig_str_attempted": stats.significant_strikes.attempted,
        f"{prefix}sig_str_pct": stats.significant_strike_pct.value,
        f"{prefix}sig_str_pct_state": stats.significant_strike_pct.source_state,
        f"{prefix}total_str_landed": stats.total_strikes.landed,
        f"{prefix}total_str_attempted": stats.total_strikes.attempted,
        f"{prefix}TD_landed": stats.takedowns.landed,
        f"{prefix}TD_attempted": stats.takedowns.attempted,
        f"{prefix}TD_pct": stats.takedown_pct.value,
        f"{prefix}TD_pct_state": stats.takedown_pct.source_state,
        f"{prefix}sub_att": stats.submission_attempts,
        f"{prefix}rev": stats.reversals,
        f"{prefix}ctrl": stats.control_seconds,
    }
    breakdown: tuple[tuple[str, Any], ...] = (
        ("sig_str_head", stats.head),
        ("sig_str_body", stats.body),
        ("sig_str_leg", stats.leg),
        ("sig_str_distance", stats.distance),
        ("sig_str_clinch", stats.clinch),
        ("sig_str_ground", stats.ground),
    )
    for metric, pair in breakdown:
        values[f"{prefix}{metric}_landed"] = pair.landed
        values[f"{prefix}{metric}_attempted"] = pair.attempted
    return values


def _context_value(
    raw_round: Mapping[str, Any],
    raw_total: Mapping[str, Any] | None,
    column: str,
) -> Any:
    total_value = raw_total.get(column) if raw_total is not None else None
    if not is_missing_value(total_value) and _plain_text(total_value):
        return _json_safe(total_value)
    round_value = raw_round.get(column)
    if is_missing_value(round_value):
        return None
    return _json_safe(round_value)


def _certified_round_frame(
    outcomes: Sequence[ReleaseFightOutcome],
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for outcome in outcomes:
        if outcome.reconciliation is None:
            continue
        if (
            outcome.round_reconciliation_status not in CERTIFIED_ROUND_STATUSES
            or not outcome.certified_rounds
        ):
            continue
        result = outcome.reconciliation
        raw_total = result.raw_fight_total or outcome.raw_row
        checks_payload = serialize_checks(outcome.round_row_checks)
        for validated in outcome.certified_rounds:
            raw_round = dict(validated.raw)
            row: dict[str, Any] = {}
            for column in CERTIFIED_ROUND_CONTEXT_COLUMNS:
                if column == "fight_id":
                    row[column] = validated.fight_id
                elif column == "round_number":
                    row[column] = validated.round_number
                else:
                    row[column] = _context_value(raw_round, raw_total, column)
            row.update(_metric_values("red", validated.red))
            row.update(_metric_values("blue", validated.blue))
            row[IDENTITY_STATUS_COLUMN] = "stable"
            row[RECORD_STATE_COLUMN] = outcome.round_set_record_state
            row[CHECK_RESULTS_COLUMN] = checks_payload
            row[ROUND_RECONCILIATION_STATUS_COLUMN] = (
                outcome.round_reconciliation_status
            )
            rows.append(row)
    if not rows:
        return pd.DataFrame(columns=list(CERTIFIED_ROUND_COLUMNS))
    frame = pd.DataFrame(rows)
    for column in CERTIFIED_ROUND_COLUMNS:
        if column not in frame.columns:
            frame[column] = None
    return frame.loc[:, list(CERTIFIED_ROUND_COLUMNS)]


def _period_checks_for_grain(
    checks: Sequence[CheckRecord],
) -> tuple[Counter[tuple[str, str]], Counter[str]]:
    failures: Counter[tuple[str, str]] = Counter()
    not_checked: Counter[str] = Counter()
    for check in checks:
        if check.result == CHECK_FAIL:
            failures[(check.code, check.severity)] += 1
        elif check.result == CHECK_NOT_CHECKED:
            not_checked[check.code] += 1
    return failures, not_checked


def _failure_map(
    counter: Counter[tuple[str, str]],
) -> dict[str, dict[str, int]]:
    payload: dict[str, dict[str, int]] = {}
    for (code, severity), count in sorted(counter.items()):
        bucket = payload.setdefault(code, {"hard": 0, "warning": 0, "total": 0})
        if severity == Severity.HARD.value:
            bucket["hard"] += count
        else:
            bucket["warning"] += count
        bucket["total"] += count
    return payload


def _build_checks_summary(
    outcomes: Sequence[ReleaseFightOutcome],
    scorecard_checks: pd.DataFrame,
    extra_round_checks: Sequence[CheckRecord],
) -> tuple[
    dict[str, Any],
    Counter[tuple[str, str]],
    Counter[str],
]:
    by_grain_failures: dict[str, Counter[tuple[str, str]]] = {
        "fight_total": Counter(),
        "round_set": Counter(),
        "scorecard_attachment": Counter(),
    }
    by_grain_not_checked: dict[str, Counter[str]] = {
        "fight_total": Counter(),
        "round_set": Counter(),
        "scorecard_attachment": Counter(),
    }

    for outcome in outcomes:
        f_fail, f_not = _period_checks_for_grain(outcome.fight_grain_checks)
        by_grain_failures["fight_total"].update(f_fail)
        by_grain_not_checked["fight_total"].update(f_not)
        r_fail, r_not = _period_checks_for_grain(outcome.round_grain_checks)
        by_grain_failures["round_set"].update(r_fail)
        by_grain_not_checked["round_set"].update(r_not)

    orphan_fail, orphan_not = _period_checks_for_grain(extra_round_checks)
    by_grain_failures["round_set"].update(orphan_fail)
    by_grain_not_checked["round_set"].update(orphan_not)

    for record in scorecard_checks.to_dict(orient="records"):
        code = _plain_text(record.get("check_code"))
        severity = _plain_text(record.get("severity"))
        result = _plain_text(record.get("check_result"))
        if not code:
            continue
        if result == CHECK_FAIL:
            by_grain_failures["scorecard_attachment"][(code, severity)] += 1
        elif result == CHECK_NOT_CHECKED:
            by_grain_not_checked["scorecard_attachment"][code] += 1

    by_grain_payload: dict[str, dict[str, Any]] = {}
    aggregate_failures: Counter[tuple[str, str]] = Counter()
    aggregate_not_checked: Counter[str] = Counter()
    for grain in ("fight_total", "round_set", "scorecard_attachment"):
        failures = by_grain_failures[grain]
        not_checked = by_grain_not_checked[grain]
        aggregate_failures.update(failures)
        aggregate_not_checked.update(not_checked)
        by_grain_payload[grain] = {
            "failures_by_code": _failure_map(failures),
            "not_checked_by_code": {
                code: count for code, count in sorted(not_checked.items())
            },
        }

    summary = {
        "failures_by_code": _failure_map(aggregate_failures),
        "not_checked_by_code": {
            code: count for code, count in sorted(aggregate_not_checked.items())
        },
        "by_grain": by_grain_payload,
    }
    return summary, aggregate_failures, aggregate_not_checked


def _parse_dates_for_coverage(
    values: Iterable[Any],
) -> tuple[str | None, str | None, int]:
    parsed_dates: list[date] = []
    event_keys: set[str] = set()
    for value in values:
        if is_missing_value(value):
            continue
        text = str(value).strip()
        if not text:
            continue
        parsed: date | None = None
        try:
            normalized = normalize_event_date_value(text)
            if isinstance(normalized, str):
                parsed = datetime.strptime(normalized, "%d/%m/%Y").date()
        except (TypeError, ValueError):
            parsed = None
        if parsed is not None:
            parsed_dates.append(parsed)
            event_keys.add(parsed.isoformat())
        else:
            event_keys.add(text.upper())
    if not parsed_dates:
        return None, None, len(event_keys)
    return (
        min(parsed_dates).strftime("%d/%m/%Y"),
        max(parsed_dates).strftime("%d/%m/%Y"),
        len(event_keys),
    )


def _count_missing_source_ids(raw_fight_totals: pd.DataFrame) -> dict[str, int]:
    counts: dict[str, int] = {}
    for column in (
        FIGHT_ID_COLUMN,
        EVENT_ID_COLUMN,
        RED_FIGHTER_ID_COLUMN,
        BLUE_FIGHTER_ID_COLUMN,
    ):
        if column not in raw_fight_totals.columns:
            counts[column] = len(raw_fight_totals)
            continue
        counts[column] = int(
            sum(
                1
                for value in raw_fight_totals[column].tolist()
                if not is_valid_identifier(value)
            )
        )
    return counts


def _duplicate_fight_id_stats(
    raw_fight_totals: pd.DataFrame,
) -> tuple[int, int]:
    if FIGHT_ID_COLUMN not in raw_fight_totals.columns:
        return 0, 0
    counts: Counter[str] = Counter()
    for value in raw_fight_totals[FIGHT_ID_COLUMN].tolist():
        if is_valid_identifier(value):
            counts[str(value).strip()] += 1
    duplicate_groups = [fid for fid, count in counts.items() if count > 1]
    duplicate_observations = sum(counts[fid] for fid in duplicate_groups)
    return duplicate_observations, len(duplicate_groups)


def _artifact_relative_path(path: Path, project_root: Path) -> str:
    try:
        return str(path.resolve().relative_to(project_root.resolve()))
    except (ValueError, OSError):
        return str(path)


def _default_artifact_labels(paths: DatasetPaths) -> dict[str, str]:
    root = paths.project_root
    return {
        "all_bouts_fight_totals": _artifact_relative_path(
            paths.processed_all_bouts, root
        ),
        "decisive_only": _artifact_relative_path(paths.processed_stats, root),
        "certified_per_round": _artifact_relative_path(
            paths.processed_rounds, root
        ),
        "merged_scorecards": _artifact_relative_path(
            paths.merged_stats_scorecards, root
        ),
        "raw_fight_totals": _artifact_relative_path(
            paths.raw_fight_totals_snapshot, root
        ),
        "raw_rounds": _artifact_relative_path(paths.raw_rounds_snapshot, root),
        "raw_scorecards": _artifact_relative_path(
            paths.raw_scorecards_snapshot, root
        ),
        "quarantine": _artifact_relative_path(paths.quarantine, root),
        "quality_summary": _artifact_relative_path(paths.quality_summary, root),
        "ocr_benchmark_report": _artifact_relative_path(
            paths.benchmark_report, root
        ),
    }


def _scorecard_match_status_counts(
    raw_count: int, checks: pd.DataFrame
) -> dict[str, int]:
    counts = {
        MATCH_STATUS_UNIQUE: 0,
        MATCH_STATUS_UNMATCHED: 0,
        MATCH_STATUS_AMBIGUOUS: 0,
        MATCH_STATUS_UNAVAILABLE: 0,
    }
    if raw_count == 0:
        return counts
    by_scorecard: dict[str, list[dict[str, Any]]] = {}
    for record in checks.to_dict(orient="records"):
        sid = _plain_text(record.get("scorecard_id"))
        by_scorecard.setdefault(sid, []).append(record)
    for records in by_scorecard.values():
        match_rows = [
            record
            for record in records
            if _plain_text(record.get("check_code")) == SCORECARD_MATCH_UNIQUE
        ]
        if not match_rows:
            counts[MATCH_STATUS_UNAVAILABLE] += 1
            continue
        row = match_rows[0]
        result = _plain_text(row.get("check_result"))
        detail = _plain_text(row.get("detail"))
        if result == CHECK_PASS:
            counts[MATCH_STATUS_UNIQUE] += 1
        elif result == CHECK_NOT_CHECKED:
            counts[MATCH_STATUS_UNAVAILABLE] += 1
        elif "match_status=ambiguous" in detail:
            counts[MATCH_STATUS_AMBIGUOUS] += 1
        elif "match_status=unmatched" in detail:
            counts[MATCH_STATUS_UNMATCHED] += 1
        else:
            counts[MATCH_STATUS_UNAVAILABLE] += 1
    return counts


def _coalesced_scorecard_count(attachments: pd.DataFrame) -> int:
    if attachments.empty or "coalesced_scorecard_ids" not in attachments.columns:
        return 0
    total = 0
    for value in attachments["coalesced_scorecard_ids"].tolist():
        text = _plain_text(value)
        if not text:
            continue
        total += len([part for part in text.split(";") if part.strip()])
    return total


def _ocr_benchmark_summary(
    payload: Mapping[str, Any],
    report_label: str,
) -> dict[str, Any]:
    benchmark = payload["benchmark"]
    sample = payload["sample"]
    confidence = payload["confidence_interval"]
    field_agreement = payload["field_agreement"]
    return {
        "report_path": report_label,
        "benchmark_id": benchmark["benchmark_id"],
        "benchmark_version": benchmark["benchmark_version"],
        "fixture_version": benchmark["fixture_version"],
        "parser_version": benchmark["parser_version"],
        "parser_description": benchmark["parser_description"],
        "sample_record_count": sample["record_count"],
        "field_observation_count": sample["field_observation_count"],
        "field_count_per_record": sample["field_count_per_record"],
        "strata_count": len(sample["strata"]),
        "sampling_method": payload["sampling"]["method"],
        "sampling": payload["sampling"],
        "adjudication": payload["adjudication"],
        "confidence_interval": confidence,
        "overall_field_agreement": field_agreement["overall"],
        "per_field_agreement": field_agreement["per_field"],
        "whole_record_agreement": payload["whole_record_agreement"],
        "ocr_confidence_policy": payload["ocr_confidence_policy"],
        "limitations": payload["limitations"],
    }


def _aggregate_failure_maps(
    by_grain: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    failures: dict[str, dict[str, int]] = {}
    not_checked: Counter[str] = Counter()
    for grain_payload in by_grain.values():
        for code, bucket in grain_payload.get("failures_by_code", {}).items():
            target = failures.setdefault(
                code, {"hard": 0, "warning": 0, "total": 0}
            )
            target["hard"] += int(bucket.get("hard", 0))
            target["warning"] += int(bucket.get("warning", 0))
            target["total"] += int(bucket.get("total", 0))
        for code, count in grain_payload.get("not_checked_by_code", {}).items():
            not_checked[code] += int(count)
    sorted_failures = {
        code: failures[code] for code in sorted(failures)
    }
    sorted_not_checked = {
        code: not_checked[code] for code in sorted(not_checked)
    }
    return sorted_failures, sorted_not_checked


def _accounting_checks(summary: Mapping[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    try:
        ft = summary["fight_totals"]
        rs = summary["round_sets"]
        sc = summary["scorecards"]
        q = summary["quarantine"]
        ck = summary["checks"]
        ob = summary["ocr_benchmark"]

        add(
            "fight_raw_observations_reconcile",
            ft["raw_observations"]
            == ft["coalesced_identical_duplicates"] + ft["annotated_records"],
            "raw_observations == coalesced_identical_duplicates + annotated_records",
        )
        add(
            "fight_record_states_reconcile",
            ft["annotated_records"]
            == ft["valid_records"] + ft["warning_records"] + ft["quarantined_records"],
            "annotated_records == valid_records + warning_records + quarantined_records",
        )
        add(
            "fight_trusted_reconcile",
            ft["trusted_records"] == ft["valid_records"] + ft["warning_records"],
            "trusted_records == valid_records + warning_records",
        )
        add(
            "fight_trusted_equals_annotated_minus_quarantined",
            ft["trusted_records"]
            == ft["annotated_records"] - ft["quarantined_records"],
            "trusted_records == annotated_records - quarantined_records",
        )
        add(
            "all_bouts_rows_reconcile",
            ft["output_all_bouts_rows"] == ft["trusted_records"],
            "output_all_bouts_rows == trusted_records",
        )
        outcome_counts = ft["outcome_counts"]
        decisive_from_outcomes = (
            int(outcome_counts.get("red_win", 0))
            + int(outcome_counts.get("blue_win", 0))
        )
        add(
            "decisive_rows_reconcile",
            ft["output_decisive_rows"] == decisive_from_outcomes
            and ft["output_decisive_rows"] <= ft["trusted_records"],
            "output_decisive_rows == red_win + blue_win trusted outcomes",
        )
        add(
            "fight_outcomes_reconcile",
            sum(int(value) for value in outcome_counts.values())
            == ft["trusted_records"],
            "sum(outcome_counts) == trusted_records",
        )
        add(
            "fight_identity_status_reconcile",
            sum(int(value) for value in ft["identity_status_counts"].values())
            == ft["annotated_records"],
            "sum(identity_status_counts) == annotated_records",
        )
        add(
            "merged_rows_reconcile",
            ft["output_merged_rows"] == ft["trusted_records"],
            "output_merged_rows == trusted_records",
        )

        attachment_counts = sc["attachment_status_counts"]
        add(
            "merged_attachment_status_reconcile",
            sum(int(value) for value in attachment_counts.values())
            == ft["output_merged_rows"],
            "sum(attachment_status_counts) == output_merged_rows",
        )
        add(
            "scorecard_raw_observations_reconcile",
            sc["raw_observations"]
            == sc["accepted_attached"]
            + sc["coalesced_identical_duplicates"]
            + sc["quarantined_observations"],
            "raw_observations == accepted_attached + coalesced_identical_duplicates + quarantined_observations",
        )
        add(
            "scorecard_match_status_reconcile",
            sum(int(value) for value in sc["match_status_counts"].values())
            == sc["raw_observations"],
            "sum(match_status_counts) == raw_observations",
        )
        add(
            "scorecard_merged_state_reconcile",
            sc["accepted_attached"] == attachment_counts.get("attached", 0)
            and sc["merged_attached_fights"] == attachment_counts.get("attached", 0)
            and sc["merged_absent_fights"] == attachment_counts.get("absent", 0)
            and sc["merged_quarantined_fights"]
            == attachment_counts.get("quarantined", 0),
            "scorecard accepted/merged attachment counts agree",
        )
        add(
            "scorecard_orientation_reconcile",
            sum(int(value) for value in sc["orientation_counts"].values())
            == attachment_counts.get("attached", 0),
            "sum(orientation_counts) == attached merged rows",
        )

        status_counts = rs["round_reconciliation_status_counts"]
        add(
            "round_status_reconcile",
            sum(int(value) for value in status_counts.values())
            == ft["annotated_records"],
            "sum(round_reconciliation_status_counts) == annotated_records",
        )
        certified_statuses = int(status_counts.get(STATUS_RECONCILED, 0)) + int(
            status_counts.get(STATUS_RECONCILED_WITH_NOT_CHECKED, 0)
        )
        add(
            "round_certified_sets_reconcile",
            rs["certified_round_sets"] == certified_statuses,
            "certified_round_sets == reconciled + reconciled_with_not_checked",
        )
        add(
            "round_raw_rows_reconcile",
            rs["raw_round_observations"]
            == rs["certified_round_rows"]
            + rs["coalesced_identical_round_duplicates"]
            + rs["uncertified_round_rows"],
            "raw_round_observations == certified_round_rows + coalesced_identical_round_duplicates + uncertified_round_rows",
        )
        add(
            "round_certified_output_reconcile",
            rs["certified_output_rows"] == rs["certified_round_rows"],
            "certified_output_rows == certified_round_rows",
        )
        add(
            "round_optional_counts_non_negative",
            all(
                int(rs[key]) >= 0
                for key in (
                    "raw_round_observations",
                    "certified_round_rows",
                    "coalesced_identical_round_duplicates",
                    "uncertified_round_rows",
                    "orphan_round_rows",
                )
            ),
            "all round coverage counts are non-negative",
        )

        entries_by_type = q["entries_by_record_type"]
        entries_by_severity = q["entries_by_severity"]
        add(
            "quarantine_type_entries_reconcile",
            sum(int(value) for value in entries_by_type.values()) == q["entries_total"],
            "sum(entries_by_record_type) == entries_total",
        )
        add(
            "quarantine_severity_entries_reconcile",
            sum(int(value) for value in entries_by_severity.values())
            == q["entries_total"],
            "sum(entries_by_severity) == entries_total",
        )
        fight_q_entries = int(entries_by_type.get("fight_total", 0))
        add(
            "quarantine_fight_coverage",
            fight_q_entries >= int(ft["quarantined_records"])
            and q["distinct_fight_total_keys"] == ft["quarantined_records"]
            and (ft["quarantined_records"] == 0) == (fight_q_entries == 0),
            "quarantine covers every quarantined fight total and nothing else",
        )
        round_q_entries = int(entries_by_type.get("round_set", 0))
        add(
            "quarantine_round_coverage",
            round_q_entries >= int(q["distinct_round_set_keys"])
            and q["distinct_round_set_keys"] == rs["quarantined_round_sets"]
            and round_q_entries >= int(rs["orphan_round_sets"])
            and (q["distinct_round_set_keys"] == 0)
            == (round_q_entries == 0),
            "quarantine covers every quarantined or excluded round set",
        )
        scorecard_q_entries = int(entries_by_type.get("scorecard_attachment", 0))
        add(
            "quarantine_scorecard_coverage",
            scorecard_q_entries >= int(q["distinct_scorecard_ids"])
            and q["distinct_scorecard_ids"] == sc["quarantined_observations"]
            and (sc["quarantined_observations"] == 0)
            == (scorecard_q_entries == 0),
            "quarantine covers every quarantined scorecard observation",
        )

        recomputed_failures, recomputed_not_checked = _aggregate_failure_maps(
            ck["by_grain"]
        )
        add(
            "check_failures_aggregate_reconcile",
            recomputed_failures == ck["failures_by_code"]
            and all(
                int(bucket.get("total", 0))
                == int(bucket.get("hard", 0)) + int(bucket.get("warning", 0))
                for bucket in ck["failures_by_code"].values()
            ),
            "failures_by_code reconciles with by_grain and severity totals",
        )
        add(
            "check_not_checked_aggregate_reconcile",
            recomputed_not_checked == ck["not_checked_by_code"],
            "not_checked_by_code reconciles with by_grain",
        )

        overall_field = ob["overall_field_agreement"]
        whole_record = ob["whole_record_agreement"]
        sample_records = int(ob["sample_record_count"])
        field_obs = int(ob["field_observation_count"])
        field_count = int(ob["field_count_per_record"])
        per_field = ob["per_field_agreement"]
        rate_checks = True
        for metric in (overall_field, whole_record):
            total = int(metric.get("total", 0))
            correct = int(metric.get("correct", 0))
            rate = float(metric.get("rate", 0.0))
            expected_rate = round(correct / total, 6) if total else 0.0
            ci = metric.get("ci_95", {})
            if abs(rate - expected_rate) > 1e-9:
                rate_checks = False
            if not (0.0 <= float(ci.get("lower", 0.0)) <= rate <= float(ci.get("upper", 0.0)) <= 1.0):
                rate_checks = False
        add(
            "ocr_benchmark_counts_reconcile",
            field_obs == sample_records * field_count
            and int(overall_field.get("total", 0)) == field_obs
            and int(whole_record.get("total", 0)) == sample_records
            and int(ob["strata_count"]) >= 1
            and len(per_field) == field_count
            and all(
                int(metric.get("total", 0)) == sample_records
                for metric in per_field.values()
            )
            and rate_checks,
            "benchmark sample, field, whole-record, and CI metrics reconcile",
        )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [
            {
                "name": "summary_structure",
                "passed": False,
                "detail": f"invalid quality summary structure: {exc}",
            }
        ]
    return checks


def validate_quality_summary(summary: Mapping[str, Any]) -> None:
    """Fail when quality-summary accounting does not reconcile."""

    if not isinstance(summary, Mapping):
        raise QualityAccountingError(["quality summary must be a JSON object"])
    computed = _accounting_checks(summary)
    failed = [
        f"{check['name']}: {check['detail']}"
        for check in computed
        if not check.get("passed")
    ]
    accounting = summary.get("accounting")
    if not isinstance(accounting, Mapping):
        raise QualityAccountingError([*failed, "missing accounting section"])
    if accounting.get("reconciled") is not True:
        raise QualityAccountingError(
            [*failed, "accounting.reconciled must be true"]
        )
    stored_checks = accounting.get("checks")
    if stored_checks != computed:
        failed.append("accounting.checks do not match recomputed checks")
    if failed:
        raise QualityAccountingError(failed)


def validate_quality_summary_file(path: Path) -> dict[str, Any]:
    """Load a quality-summary JSON file and validate its accounting."""

    try:
        parsed = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise QualityAccountingError(
            [f"unable to read quality summary {path}: {exc}"]
        ) from exc
    if not isinstance(parsed, dict):
        raise QualityAccountingError(["quality summary must be a JSON object"])
    validate_quality_summary(parsed)
    return parsed


def _coverage_summary(
    raw_fight_totals: pd.DataFrame,
    trusted_all_bouts: pd.DataFrame,
) -> dict[str, Any]:
    raw_min, raw_max, raw_events = _parse_dates_for_coverage(
        raw_fight_totals["event_date"].tolist()
        if "event_date" in raw_fight_totals.columns
        else []
    )
    trusted_min, trusted_max, trusted_events = _parse_dates_for_coverage(
        trusted_all_bouts["event_date"].tolist()
        if "event_date" in trusted_all_bouts.columns
        else []
    )
    return {
        "raw_event_date_min": raw_min,
        "raw_event_date_max": raw_max,
        "raw_event_count": raw_events,
        "trusted_event_date_min": trusted_min,
        "trusted_event_date_max": trusted_max,
        "trusted_event_count": trusted_events,
    }


def build_release_artifacts(
    raw_fight_totals: pd.DataFrame,
    raw_rounds: pd.DataFrame | None,
    raw_scorecards: pd.DataFrame,
    athlete_stats: pd.DataFrame,
    *,
    benchmark_dir: Path | None = None,
    artifact_labels: Mapping[str, str] | None = None,
) -> ReleaseResult:
    """Build every release artifact in memory from normalized source frames."""

    raw_fight_totals = raw_fight_totals.copy(deep=True)
    raw_rounds_frame = (
        raw_rounds.copy(deep=True)
        if raw_rounds is not None
        else pd.DataFrame(columns=list(ROUND_SOURCE_COLUMNS))
    )
    raw_scorecards = raw_scorecards.copy(deep=True)

    prepared = prepare_fights_for_validation(raw_fight_totals)
    validation = validate_fight_totals(prepared)
    annotated = validation.annotated.reset_index(drop=True)

    raw_round_rows = [
        dict(row) for row in raw_rounds_frame.to_dict(orient="records")
    ]
    (
        outcomes,
        extra_quarantine,
        extra_round_checks,
        orphan_round_rows,
        orphan_round_sets,
    ) = _build_fight_outcomes(annotated, validation.assessments, raw_round_rows)

    final_rows: list[dict[str, Any]] = []
    for outcome in outcomes:
        row = dict(outcome.raw_row)
        row[IDENTITY_STATUS_COLUMN] = outcome.assessment.identity_status
        row[RECORD_STATE_COLUMN] = outcome.record_state
        row[CHECK_RESULTS_COLUMN] = serialize_checks(outcome.row_checks)
        row[ROUND_RECONCILIATION_STATUS_COLUMN] = (
            outcome.round_reconciliation_status
        )
        final_rows.append(row)

    final_annotated = pd.DataFrame(final_rows, columns=annotated.columns)
    trust_mask = [outcome.fight_total_included for outcome in outcomes]
    trusted_annotated = final_annotated.loc[trust_mask].reset_index(drop=True)

    all_bouts = build_processed_all_bouts_from_trusted(
        trusted_annotated, athlete_stats
    )
    decisive_only = build_processed_decisive_only(all_bouts)
    certified_per_round = _certified_round_frame(outcomes)

    scorecard_result = attach_scorecards_to_trusted_fights(
        trusted_annotated, raw_scorecards
    )
    merged = scorecard_result.merged

    quarantine_rows: list[dict[str, Any]] = []
    for outcome in outcomes:
        quarantine_rows.extend(outcome.quarantine_rows)
    quarantine_rows.extend(extra_quarantine)
    if not scorecard_result.quarantine.empty:
        for record in scorecard_result.quarantine.to_dict(orient="records"):
            quarantine_row: dict[str, Any] = {
                column: _json_safe(record.get(column))
                for column in UNIFIED_QUARANTINE_COLUMNS
            }
            quarantine_row["observed"] = (
                _plain_text(record.get("observed")) or "{}"
            )
            quarantine_rows.append(quarantine_row)

    if quarantine_rows:
        quarantine = pd.DataFrame(quarantine_rows)
        for column in UNIFIED_QUARANTINE_COLUMNS:
            if column not in quarantine.columns:
                quarantine[column] = None
        quarantine = quarantine.loc[:, list(UNIFIED_QUARANTINE_COLUMNS)]
        quarantine = quarantine.sort_values(
            ["record_type", "record_key", "check_code", "detail"],
            kind="mergesort",
        ).reset_index(drop=True)
    else:
        quarantine = pd.DataFrame(columns=list(UNIFIED_QUARANTINE_COLUMNS))

    benchmark_report = evaluate_benchmark(load_benchmark(benchmark_dir))
    benchmark_payload = benchmark_report.to_dict()

    if artifact_labels is None:
        defaults = DatasetPaths()
        labels = _default_artifact_labels(defaults)
    else:
        labels = {key: str(value) for key, value in artifact_labels.items()}
    for key in _ARTIFACT_KEYS:
        labels.setdefault(key, key)

    checks_summary, _agg_fail, _agg_not = _build_checks_summary(
        outcomes, scorecard_result.checks, extra_round_checks
    )

    # Raw record-state and identity counts are derived after reconciliation.
    states = [outcome.record_state for outcome in outcomes]
    identity_statuses = [
        outcome.assessment.identity_status for outcome in outcomes
    ]
    identity_counts = {
        "stable": sum(1 for value in identity_statuses if value == "stable"),
        "legacy_fallback": sum(
            1 for value in identity_statuses if value == "legacy_fallback"
        ),
        "invalid": sum(1 for value in identity_statuses if value == "invalid"),
    }
    trusted_state_counts = {
        "valid": sum(1 for state in states if state == "valid"),
        "warning": sum(1 for state in states if state == "warning"),
        "quarantined": sum(1 for state in states if state == "quarantined"),
    }
    outcome_counts = {
        outcome_name: int(
            sum(
                1
                for value in trusted_annotated["fight_outcome"].tolist()
                if _plain_text(value) == outcome_name
            )
        )
        for outcome_name in ("red_win", "blue_win", "draw", "no_contest")
    }

    duplicate_fight_obs, duplicate_fight_groups = _duplicate_fight_id_stats(
        raw_fight_totals
    )
    conflicting_fight_ids = {
        str(value).strip()
        for outcome in outcomes
        if "FIGHT_ID_CONFLICT" in outcome.assessment.hard_failure_codes
        and is_valid_identifier(outcome.raw_row.get(FIGHT_ID_COLUMN))
        for value in [outcome.raw_row.get(FIGHT_ID_COLUMN)]
    }

    round_status_counts = {
        status.value: sum(
            1
            for outcome in outcomes
            if outcome.round_reconciliation_status == status.value
        )
        for status in RoundReconciliationStatus
    }
    certified_round_sets = int(round_status_counts.get("reconciled", 0)) + int(
        round_status_counts.get("reconciled_with_not_checked", 0)
    )

    certified_round_rows = int(len(certified_per_round))
    coalesced_round_duplicates = sum(
        max(
            outcome.raw_round_non_marker_count - len(outcome.certified_rounds),
            0,
        )
        for outcome in outcomes
        if outcome.certified_rounds
    )
    raw_round_observations = int(len(raw_rounds_frame))
    uncertified_round_rows = (
        raw_round_observations
        - certified_round_rows
        - coalesced_round_duplicates
    )
    fight_grains_with_round_rows = sum(
        1 for outcome in outcomes if outcome.raw_round_row_count > 0
    )
    distinct_round_keys = {
        _plain_text(row.get("record_key"))
        for row in quarantine_rows
        if _plain_text(row.get("record_type")) == RecordType.ROUND_SET.value
    }
    distinct_fight_q_keys = {
        _plain_text(row.get("record_key"))
        for row in quarantine_rows
        if _plain_text(row.get("record_type")) == RecordType.FIGHT_TOTAL.value
    }
    distinct_scorecard_q_ids = {
        _plain_text(row.get("scorecard_id"))
        for row in quarantine_rows
        if _plain_text(row.get("record_type"))
        == RecordType.SCORECARD_ATTACHMENT.value
        and _plain_text(row.get("scorecard_id"))
    }

    entries_by_type = {
        record_type: int(
            sum(
                1
                for row in quarantine_rows
                if _plain_text(row.get("record_type")) == record_type
            )
        )
        for record_type in (
            RecordType.FIGHT_TOTAL.value,
            RecordType.ROUND_SET.value,
            RecordType.SCORECARD_ATTACHMENT.value,
        )
    }
    entries_by_severity = {
        severity: int(
            sum(
                1
                for row in quarantine_rows
                if _plain_text(row.get("severity")) == severity
            )
        )
        for severity in (Severity.HARD.value, Severity.WARNING.value)
    }

    scorecard_match_counts = _scorecard_match_status_counts(
        len(raw_scorecards), scorecard_result.checks
    )
    if "scorecard_attachment_status" in merged.columns:
        merged_statuses = [
            _plain_text(value)
            for value in merged["scorecard_attachment_status"].tolist()
        ]
    else:
        merged_statuses = []
    attachment_status_counts = {
        "attached": sum(1 for value in merged_statuses if value == "attached"),
        "absent": sum(1 for value in merged_statuses if value == "absent"),
        "quarantined": sum(
            1 for value in merged_statuses if value == "quarantined"
        ),
    }
    if "scorecard_orientation" in merged.columns:
        orientations = [
            _plain_text(value)
            for value, status_value in zip(
                merged["scorecard_orientation"].tolist(), merged_statuses
            )
            if status_value == "attached"
        ]
    else:
        orientations = []
    orientation_counts = {
        "direct": sum(1 for value in orientations if value == "direct"),
        "reversed": sum(1 for value in orientations if value == "reversed"),
    }
    coalesced_scorecards = _coalesced_scorecard_count(scorecard_result.attachments)
    quarantined_scorecards = len(distinct_scorecard_q_ids)

    summary: dict[str, Any] = {
        "schema_version": RELEASE_SCHEMA_VERSION,
        "release": {"artifacts": labels},
        "source_coverage": _coverage_summary(raw_fight_totals, all_bouts),
        "fight_totals": {
            "raw_observations": int(len(raw_fight_totals)),
            "coalesced_identical_duplicates": int(
                len(raw_fight_totals) - len(annotated)
            ),
            "annotated_records": int(len(annotated)),
            "trusted_records": int(len(trusted_annotated)),
            "valid_records": trusted_state_counts["valid"],
            "warning_records": trusted_state_counts["warning"],
            "quarantined_records": trusted_state_counts["quarantined"],
            "output_all_bouts_rows": int(len(all_bouts)),
            "output_decisive_rows": int(len(decisive_only)),
            "output_merged_rows": int(len(merged)),
            "outcome_counts": outcome_counts,
            "identity_status_counts": identity_counts,
            "duplicate_fight_id_observations": duplicate_fight_obs,
            "duplicate_fight_id_groups": duplicate_fight_groups,
            "conflicting_fight_id_groups": len(conflicting_fight_ids),
            "missing_source_id_observations": _count_missing_source_ids(
                raw_fight_totals
            ),
        },
        "round_sets": {
            "fight_total_grains": int(len(outcomes)),
            "fights_with_round_rows": fight_grains_with_round_rows,
            "raw_round_observations": raw_round_observations,
            "raw_round_set_groups": int(
                fight_grains_with_round_rows + orphan_round_sets
            ),
            "certified_round_sets": certified_round_sets,
            "certified_round_rows": certified_round_rows,
            "certified_output_rows": int(len(certified_per_round)),
            "coalesced_identical_round_duplicates": int(
                coalesced_round_duplicates
            ),
            "uncertified_round_rows": int(uncertified_round_rows),
            "orphan_round_sets": int(orphan_round_sets),
            "orphan_round_rows": int(orphan_round_rows),
            "round_table_missing_count": int(
                round_status_counts.get(STATUS_UNAVAILABLE, 0)
            ),
            "round_reconciliation_status_counts": round_status_counts,
            "quarantined_round_sets": len(distinct_round_keys),
        },
        "scorecards": {
            "raw_observations": int(len(raw_scorecards)),
            "accepted_attached": int(len(scorecard_result.attachments)),
            "coalesced_identical_duplicates": coalesced_scorecards,
            "quarantined_observations": quarantined_scorecards,
            "match_status_counts": scorecard_match_counts,
            "attachment_status_counts": attachment_status_counts,
            "orientation_counts": orientation_counts,
            "merged_attached_fights": attachment_status_counts["attached"],
            "merged_absent_fights": attachment_status_counts["absent"],
            "merged_quarantined_fights": attachment_status_counts["quarantined"],
            "quarantine_entries": int(len(scorecard_result.quarantine)),
        },
        "quarantine": {
            "entries_total": int(len(quarantine_rows)),
            "entries_by_record_type": entries_by_type,
            "entries_by_severity": entries_by_severity,
            "distinct_fight_total_keys": len(distinct_fight_q_keys),
            "distinct_round_set_keys": len(distinct_round_keys),
            "distinct_scorecard_ids": quarantined_scorecards,
        },
        "checks": checks_summary,
        "ocr_benchmark": _ocr_benchmark_summary(
            benchmark_payload, labels["ocr_benchmark_report"]
        ),
    }
    summary["accounting"] = {
        "reconciled": True,
        "checks": _accounting_checks(summary),
    }
    summary["accounting"]["reconciled"] = all(
        check["passed"] for check in summary["accounting"]["checks"]
    )
    validate_quality_summary(summary)

    return ReleaseResult(
        trusted_all_bouts=all_bouts,
        decisive_only=decisive_only,
        certified_per_round=certified_per_round,
        merged_scorecards=merged,
        quarantine=quarantine,
        quality_summary=summary,
        benchmark_report=copy.deepcopy(benchmark_payload),
        raw_fight_totals=raw_fight_totals,
        raw_rounds=raw_rounds_frame,
        raw_scorecards=raw_scorecards,
        fight_outcomes=tuple(outcomes),
        scorecard_result=scorecard_result,
    )


def _load_release_inputs(
    paths: DatasetPaths,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    if not paths.raw_stats.is_file():
        raise FileNotFoundError(f"Missing raw fight totals input: {paths.raw_stats}")
    if not paths.fighter_details.is_file():
        raise FileNotFoundError(
            f"Missing fighter details input: {paths.fighter_details}"
        )
    scorecards_path = paths.scorecards
    if not scorecards_path.is_file():
        raise FileNotFoundError(
            f"Missing scorecard observations input: {scorecards_path}"
        )
    raw_fight_totals = pd.read_csv(paths.raw_stats, sep=";")
    athlete_stats = pd.read_csv(paths.fighter_details, sep=",")
    raw_scorecards = pd.read_csv(scorecards_path, sep=";")
    if paths.raw_rounds.is_file():
        raw_rounds = pd.read_csv(paths.raw_rounds, sep=";")
    else:
        raw_rounds = pd.DataFrame(columns=list(ROUND_SOURCE_COLUMNS))
    return raw_fight_totals, raw_rounds, raw_scorecards, athlete_stats


def _write_csv(frame: pd.DataFrame, path: Path, *, sep: str = ";") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(
        path,
        sep=sep,
        index=False,
        lineterminator="\n",
    )


def _write_json(payload: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path.write_bytes(text.encode("utf-8"))


def regenerate_release(
    paths: DatasetPaths | None = None,
    *,
    benchmark_dir: Path | None = None,
) -> ReleaseResult:
    """Regenerate and validate every tracked release artifact on disk."""

    resolved_paths = paths or DatasetPaths()
    raw_fight_totals, raw_rounds, raw_scorecards, athlete_stats = (
        _load_release_inputs(resolved_paths)
    )
    effective_benchmark_dir = (
        Path(benchmark_dir)
        if benchmark_dir is not None
        else resolved_paths.benchmark_dir
    )
    labels = _default_artifact_labels(resolved_paths)
    if effective_benchmark_dir != resolved_paths.benchmark_dir:
        labels["ocr_benchmark_report"] = _artifact_relative_path(
            resolved_paths.benchmark_report, resolved_paths.project_root
        )

    result = build_release_artifacts(
        raw_fight_totals,
        raw_rounds,
        raw_scorecards,
        athlete_stats,
        benchmark_dir=effective_benchmark_dir,
        artifact_labels=labels,
    )

    # Write trusted analytical outputs.
    _write_csv(result.trusted_all_bouts, resolved_paths.processed_all_bouts, sep=";")
    _write_csv(result.decisive_only, resolved_paths.processed_stats, sep=";")
    _write_csv(
        result.certified_per_round, resolved_paths.processed_rounds, sep=";"
    )
    _write_csv(
        result.merged_scorecards,
        resolved_paths.merged_stats_scorecards,
        sep=",",
    )

    # Preserve raw source observations byte-for-byte when path-backed.
    quality_dir = resolved_paths.quality_dir
    quality_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(resolved_paths.raw_stats, resolved_paths.raw_fight_totals_snapshot)
    shutil.copyfile(
        resolved_paths.scorecards, resolved_paths.raw_scorecards_snapshot
    )
    if resolved_paths.raw_rounds.is_file():
        shutil.copyfile(
            resolved_paths.raw_rounds, resolved_paths.raw_rounds_snapshot
        )
    else:
        _write_csv(
            pd.DataFrame(columns=list(ROUND_SOURCE_COLUMNS)),
            resolved_paths.raw_rounds_snapshot,
            sep=";",
        )

    _write_csv(result.quarantine, resolved_paths.quarantine, sep=";")
    _write_json(result.quality_summary, resolved_paths.quality_summary)
    validate_quality_summary_file(resolved_paths.quality_summary)

    write_benchmark_report(
        BenchmarkReport(payload=result.benchmark_report),
        resolved_paths.benchmark_report,
    )
    return result


def write_release_outputs(
    paths: DatasetPaths | None = None,
    *,
    benchmark_dir: Path | None = None,
) -> ReleaseResult:
    """Backwards-friendly alias for :func:`regenerate_release`."""

    return regenerate_release(paths, benchmark_dir=benchmark_dir)


# Keep the public spelling easy to discover for callers and tests.
run_release_pipeline = regenerate_release


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point: rebuild the auditable dataset release."""

    parser = argparse.ArgumentParser(
        description=(
            "Regenerate trusted UFC fight totals, decisive-only output, "
            "certified per-round data, merged scorecards, raw evidence, "
            "quarantine, quality summary, and OCR benchmark report."
        )
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Repository root containing data/ inputs and outputs.",
    )
    parser.add_argument(
        "--benchmark-dir",
        type=Path,
        default=None,
        help="Alternative frozen OCR benchmark fixture directory.",
    )
    args = parser.parse_args(argv)
    paths = DatasetPaths(project_root=args.project_root)
    result = regenerate_release(paths, benchmark_dir=args.benchmark_dir)
    summary = result.quality_summary
    print(
        json.dumps(
            {
                "all_bouts_rows": summary["fight_totals"]["output_all_bouts_rows"],
                "decisive_rows": summary["fight_totals"]["output_decisive_rows"],
                "certified_round_rows": summary["round_sets"][
                    "certified_output_rows"
                ],
                "quarantine_entries": summary["quarantine"]["entries_total"],
                "accounting_reconciled": summary["accounting"]["reconciled"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
