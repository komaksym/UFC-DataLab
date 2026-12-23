"""Cross-grain reconciliation of round sets against fight totals.

An exact additive or decomposition contradiction quarantines both the
fight-total record and the entire round set. A bad total field without a
shared contradiction quarantines only the total and keeps independently valid
rounds, with dependent checks reported as warning-level ``not_checked``.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .fidelity_contract import IDENTITY_CHECK_CODES, CheckCode, is_valid_identifier
from .round_validation import (
    CHECK_FAIL,
    CHECK_NOT_CHECKED,
    CHECK_PASS,
    REASON_EVIDENCE_UNAVAILABLE,
    RECORD_QUARANTINED,
    RECORD_VALID,
    RECORD_WARNING,
    SEVERITY_HARD,
    SEVERITY_WARNING,
    STATUS_INCOMPLETE,
    STATUS_INVALID,
    STATUS_MISMATCH,
    STATUS_RECONCILED,
    STATUS_RECONCILED_WITH_NOT_CHECKED,
    STATUS_UNAVAILABLE,
    Check,
    QuarantineRecord,
    RoundSetValidation,
    ValidatedRound,
    _aggregate_check,
    _check_fail,
    _check_not_checked,
    _check_pass,
    _lookup_required,
    _parse_control_seconds,
    _parse_nonnegative_int,
    _parse_pair,
    _validate_pair_range,
    is_material_not_checked,
)

ROUND_TOTAL_RECONCILIATION = "ROUND_TOTAL_RECONCILIATION"
FIGHT_TOTAL_METRIC_VALID = "FIGHT_TOTAL_METRIC_VALID"
FIGHT_TOTAL_IDENTITY_MATCH = "FIGHT_TOTAL_IDENTITY_MATCH"
FIGHT_IDENTITY_TRUSTED = "FIGHT_IDENTITY_TRUSTED"

_UPSTREAM_IDENTITY_FAILURE_CODES = frozenset(
    {
        *(code.value for code in IDENTITY_CHECK_CODES),
        CheckCode.IDENTITY_STATUS_VALID.value,
        FIGHT_TOTAL_IDENTITY_MATCH,
        FIGHT_IDENTITY_TRUSTED,
    }
)

CERTIFIED_ROUND_STATUSES = frozenset(
    {STATUS_RECONCILED, STATUS_RECONCILED_WITH_NOT_CHECKED}
)

FIELD_METRICS = (
    "knockdowns",
    "sig_str_landed",
    "sig_str_attempted",
    "total_str_landed",
    "total_str_attempted",
    "takedown_landed",
    "takedown_attempted",
    "submission_attempts",
    "reversals",
    "control_seconds",
    "sig_str_head_landed",
    "sig_str_head_attempted",
    "sig_str_body_landed",
    "sig_str_body_attempted",
    "sig_str_leg_landed",
    "sig_str_leg_attempted",
    "sig_str_distance_landed",
    "sig_str_distance_attempted",
    "sig_str_clinch_landed",
    "sig_str_clinch_attempted",
    "sig_str_ground_landed",
    "sig_str_ground_attempted",
)

_TOTAL_COUNT_FIELDS = (
    ("KD", "knockdowns"),
    ("sub_att", "submission_attempts"),
    ("rev", "reversals"),
)
_TOTAL_PAIR_FIELDS = (
    ("sig_str", "sig_str"),
    ("total_str", "total_str"),
    ("TD", "takedown"),
    ("sig_str_head", "sig_str_head"),
    ("sig_str_body", "sig_str_body"),
    ("sig_str_leg", "sig_str_leg"),
    ("sig_str_distance", "sig_str_distance"),
    ("sig_str_clinch", "sig_str_clinch"),
    ("sig_str_ground", "sig_str_ground"),
)


@dataclass(frozen=True)
class FieldReconciliation:
    """One additive or decomposition metric compared across both grains."""

    corner: str
    metric: str
    round_sum: int | None
    fight_total: int | None
    result: str
    reason: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class FightReconciliation:
    """Final per-fight reconciliation decision and certified artifacts."""

    fight_id: str | None
    round_reconciliation_status: str
    fight_total_record_state: str
    round_set_record_state: str
    round_set: RoundSetValidation
    checks: tuple[Check, ...]
    reconciliation_checks: tuple[Check, ...]
    upstream_fight_total_checks: tuple[Check, ...]
    field_reconciliations: tuple[FieldReconciliation, ...]
    certified_rounds: tuple[ValidatedRound, ...]
    raw_fight_total: Mapping[str, Any] | None
    quarantine: tuple[QuarantineRecord, ...]

    @property
    def fight_total_included(self) -> bool:
        return self.fight_total_record_state != RECORD_QUARANTINED

    @property
    def certified_rounds_included(self) -> bool:
        return bool(self.certified_rounds)


def _stable_id(value: object) -> str | None:
    if isinstance(value, str) and is_valid_identifier(value):
        return value.strip()
    return None


def _parse_total_metrics(
    fight_total: Mapping[str, Any],
) -> tuple[dict[tuple[str, str], int], list[str]]:
    metrics: dict[tuple[str, str], int] = {}
    issues: list[str] = []

    for corner in ("red", "blue"):
        for suffix, metric in _TOTAL_COUNT_FIELDS:
            key = f"{corner}_fighter_{suffix}"
            present, raw_value = _lookup_required(fight_total, key)
            if not present:
                issues.append(f"{key} missing")
                continue
            try:
                parsed = _parse_nonnegative_int(raw_value)
            except ValueError:
                issues.append(f"{key} invalid: {raw_value!r}")
                continue
            metrics[(corner, metric)] = parsed

        control_key = f"{corner}_fighter_ctrl"
        present, control_raw = _lookup_required(fight_total, control_key)
        if not present:
            issues.append(f"{control_key} missing")
        else:
            try:
                metrics[(corner, "control_seconds")] = _parse_control_seconds(
                    control_raw
                )
            except ValueError:
                issues.append(f"{control_key} invalid: {control_raw!r}")

        parsed_pairs: dict[str, tuple[int, int]] = {}
        for suffix, metric in _TOTAL_PAIR_FIELDS:
            key = f"{corner}_fighter_{suffix}"
            present, raw_value = _lookup_required(fight_total, key)
            if not present:
                issues.append(f"{key} missing")
                continue
            try:
                landed, attempted = _parse_pair(raw_value)
            except ValueError:
                issues.append(f"{key} malformed pair: {raw_value!r}")
                continue
            try:
                _validate_pair_range(landed, attempted)
            except ValueError as exc:
                issues.append(f"{key}: {exc}")
                continue
            metrics[(corner, f"{metric}_landed")] = landed
            metrics[(corner, f"{metric}_attempted")] = attempted
            parsed_pairs[suffix] = (landed, attempted)

        if "sig_str" in parsed_pairs:
            reference = parsed_pairs["sig_str"]
            decomposition_groups = (
                (
                    "targets",
                    ("sig_str_head", "sig_str_body", "sig_str_leg"),
                ),
                (
                    "positions",
                    (
                        "sig_str_distance",
                        "sig_str_clinch",
                        "sig_str_ground",
                    ),
                ),
            )
            for group_name, suffixes in decomposition_groups:
                if not all(suffix in parsed_pairs for suffix in suffixes):
                    continue
                for index, label in ((0, "landed"), (1, "attempted")):
                    total_parts = sum(
                        parsed_pairs[suffix][index] for suffix in suffixes
                    )
                    if total_parts != reference[index]:
                        issues.append(
                            f"{corner} significant-strike {group_name} {label} "
                            f"sum {total_parts} != sig_str {label} {reference[index]}"
                        )

    return metrics, issues


def _round_sums(
    validated_rounds: tuple[ValidatedRound, ...],
) -> dict[tuple[str, str], int]:
    sums: dict[tuple[str, str], int] = {}
    for round_row in validated_rounds:
        for corner, stats in (("red", round_row.red), ("blue", round_row.blue)):
            values = {
                "knockdowns": stats.knockdowns,
                "sig_str_landed": stats.significant_strikes.landed,
                "sig_str_attempted": stats.significant_strikes.attempted,
                "total_str_landed": stats.total_strikes.landed,
                "total_str_attempted": stats.total_strikes.attempted,
                "takedown_landed": stats.takedowns.landed,
                "takedown_attempted": stats.takedowns.attempted,
                "submission_attempts": stats.submission_attempts,
                "reversals": stats.reversals,
                "control_seconds": stats.control_seconds,
                "sig_str_head_landed": stats.head.landed,
                "sig_str_head_attempted": stats.head.attempted,
                "sig_str_body_landed": stats.body.landed,
                "sig_str_body_attempted": stats.body.attempted,
                "sig_str_leg_landed": stats.leg.landed,
                "sig_str_leg_attempted": stats.leg.attempted,
                "sig_str_distance_landed": stats.distance.landed,
                "sig_str_distance_attempted": stats.distance.attempted,
                "sig_str_clinch_landed": stats.clinch.landed,
                "sig_str_clinch_attempted": stats.clinch.attempted,
                "sig_str_ground_landed": stats.ground.landed,
                "sig_str_ground_attempted": stats.ground.attempted,
            }
            for metric, value in values.items():
                key = (corner, metric)
                sums[key] = sums.get(key, 0) + value
    return sums


def _reconcile_fields(
    validated_rounds: tuple[ValidatedRound, ...],
    total_metrics: Mapping[tuple[str, str], int],
) -> tuple[FieldReconciliation, ...]:
    sums = _round_sums(validated_rounds)
    comparisons: list[FieldReconciliation] = []
    for corner in ("red", "blue"):
        for metric in FIELD_METRICS:
            round_sum = sums.get((corner, metric), 0)
            total_value = total_metrics.get((corner, metric))
            if total_value is None:
                comparisons.append(
                    FieldReconciliation(
                        corner=corner,
                        metric=metric,
                        round_sum=round_sum,
                        fight_total=None,
                        result=CHECK_NOT_CHECKED,
                        reason=REASON_EVIDENCE_UNAVAILABLE,
                        detail=(
                            f"{corner} {metric}: fight-total field unavailable "
                            f"for reconciliation (round sum {round_sum})"
                        ),
                    )
                )
            elif round_sum != total_value:
                comparisons.append(
                    FieldReconciliation(
                        corner=corner,
                        metric=metric,
                        round_sum=round_sum,
                        fight_total=total_value,
                        result=CHECK_FAIL,
                        detail=(
                            f"{corner} {metric}: round sum {round_sum} != "
                            f"fight total {total_value}"
                        ),
                    )
                )
            else:
                comparisons.append(
                    FieldReconciliation(
                        corner=corner,
                        metric=metric,
                        round_sum=round_sum,
                        fight_total=total_value,
                        result=CHECK_PASS,
                    )
                )
    return tuple(comparisons)


def reconcile_fight(
    fight_total: Mapping[str, Any],
    round_set: RoundSetValidation,
    *,
    fight_total_checks: Iterable[Check] = (),
    fight_identity_trusted: bool = True,
    source_provenance: Mapping[str, Any] | None = None,
) -> FightReconciliation:
    """Reconcile one fight total against its complete round set."""

    upstream_checks = tuple(fight_total_checks)
    upstream_identity_failure = any(
        check.result == CHECK_FAIL
        and check.severity == SEVERITY_HARD
        and check.code in _UPSTREAM_IDENTITY_FAILURE_CODES
        for check in upstream_checks
    )
    identity_trusted = fight_identity_trusted and not upstream_identity_failure
    total_mapping: Mapping[str, Any] = (
        fight_total if isinstance(fight_total, Mapping) else {}
    )
    raw_total: Mapping[str, Any] | None = (
        copy.deepcopy(dict(total_mapping)) if isinstance(fight_total, Mapping) else None
    )
    provenance = (
        copy.deepcopy(dict(source_provenance))
        if source_provenance is not None
        else copy.deepcopy(dict(round_set.source_provenance))
    )

    total_key = {"fight_id": total_mapping.get("fight_id")}
    round_key = {"fight_id": round_set.fight_id}

    total_stable_id = _stable_id(total_mapping.get("fight_id"))
    round_stable_id = _stable_id(round_set.fight_id)

    identity_checks: list[Check] = []
    if not identity_trusted:
        identity_checks.append(
            _check_fail(
                FIGHT_IDENTITY_TRUSTED,
                SEVERITY_HARD,
                "fight identity or canonical-outcome failure propagated",
            )
        )
    if total_stable_id is None:
        identity_checks.append(
            _check_fail(
                FIGHT_TOTAL_IDENTITY_MATCH,
                SEVERITY_HARD,
                "fight total lacks stable fight_id",
            )
        )
    elif round_stable_id is None:
        identity_checks.append(
            _check_fail(
                FIGHT_TOTAL_IDENTITY_MATCH,
                SEVERITY_HARD,
                "round set lacks stable fight_id",
            )
        )
    elif total_stable_id != round_stable_id:
        identity_checks.append(
            _check_fail(
                FIGHT_TOTAL_IDENTITY_MATCH,
                SEVERITY_HARD,
                f"fight total fight_id {total_stable_id!r} != "
                f"round set fight_id {round_stable_id!r}",
            )
        )
    else:
        identity_checks.append(_check_pass(FIGHT_TOTAL_IDENTITY_MATCH))

    identity_failed = any(
        check.result == CHECK_FAIL and check.severity == SEVERITY_HARD
        for check in identity_checks
    )
    display_fight_id = (
        total_stable_id if total_stable_id is not None else round_stable_id
    )

    total_metrics, total_metric_issues = _parse_total_metrics(total_mapping)
    total_metric_check = _aggregate_check(
        FIGHT_TOTAL_METRIC_VALID, SEVERITY_HARD, total_metric_issues, []
    )

    field_reconciliations: tuple[FieldReconciliation, ...] = ()
    if identity_failed:
        reconcile_check = _check_not_checked(
            ROUND_TOTAL_RECONCILIATION,
            REASON_EVIDENCE_UNAVAILABLE,
            "fight identity failure prevents cross-grain reconciliation",
        )
    elif round_set.locally_certifiable:
        field_reconciliations = _reconcile_fields(
            round_set.validated_rounds, total_metrics
        )
        field_failures = [
            comparison.detail or f"{comparison.corner} {comparison.metric}"
            for comparison in field_reconciliations
            if comparison.result == CHECK_FAIL
        ]
        field_unavailable = [
            comparison.detail or f"{comparison.corner} {comparison.metric}"
            for comparison in field_reconciliations
            if comparison.result == CHECK_NOT_CHECKED
        ]
        reconcile_check = _aggregate_check(
            ROUND_TOTAL_RECONCILIATION,
            SEVERITY_HARD,
            field_failures,
            field_unavailable,
        )
    else:
        reconcile_check = _check_not_checked(
            ROUND_TOTAL_RECONCILIATION,
            REASON_EVIDENCE_UNAVAILABLE,
            "complete locally valid round set unavailable",
        )

    mismatch = reconcile_check.result == CHECK_FAIL
    reconciliation_checks = tuple(
        [*identity_checks, total_metric_check, reconcile_check]
    )

    if identity_failed:
        final_status = STATUS_INVALID
    elif mismatch:
        final_status = STATUS_MISMATCH
    elif round_set.status in {
        STATUS_INVALID,
        STATUS_INCOMPLETE,
        STATUS_UNAVAILABLE,
    }:
        final_status = round_set.status
    elif (
        round_set.status == STATUS_RECONCILED_WITH_NOT_CHECKED
        or reconcile_check.result == CHECK_NOT_CHECKED
    ):
        final_status = STATUS_RECONCILED_WITH_NOT_CHECKED
    elif round_set.status == STATUS_RECONCILED:
        final_status = STATUS_RECONCILED
    else:
        final_status = round_set.status

    upstream_hard_failures = [
        check
        for check in upstream_checks
        if check.result == CHECK_FAIL and check.severity == SEVERITY_HARD
    ]
    upstream_warning = any(
        (check.result == CHECK_FAIL and check.severity == SEVERITY_WARNING)
        or is_material_not_checked(check)
        for check in upstream_checks
    )

    total_own_hard_failure = (
        identity_failed
        or mismatch
        or total_metric_check.result == CHECK_FAIL
        or bool(upstream_hard_failures)
    )
    if total_own_hard_failure:
        fight_total_record_state = RECORD_QUARANTINED
    elif final_status in {
        STATUS_RECONCILED_WITH_NOT_CHECKED,
        STATUS_UNAVAILABLE,
        STATUS_INCOMPLETE,
        STATUS_INVALID,
    } or upstream_warning:
        fight_total_record_state = RECORD_WARNING
    else:
        fight_total_record_state = RECORD_VALID

    if (
        identity_failed
        or mismatch
        or round_set.record_state == RECORD_QUARANTINED
    ):
        round_set_record_state = RECORD_QUARANTINED
    elif (
        final_status in {STATUS_RECONCILED_WITH_NOT_CHECKED, STATUS_UNAVAILABLE}
        or round_set.record_state == RECORD_WARNING
    ):
        round_set_record_state = RECORD_WARNING
    else:
        round_set_record_state = RECORD_VALID

    if identity_failed or mismatch:
        certified_rounds: tuple[ValidatedRound, ...] = ()
    elif (
        final_status in CERTIFIED_ROUND_STATUSES
        and round_set.validated_rounds
    ):
        certified_rounds = round_set.validated_rounds
    else:
        certified_rounds = ()

    quarantine_records = list(round_set.quarantine)
    seen_round_codes = {record.check_code for record in round_set.quarantine}
    seen_total_codes: set[str] = set()

    def _add_total_quarantine(check: Check) -> None:
        if (
            check.result != CHECK_FAIL
            or check.severity != SEVERITY_HARD
            or check.code in seen_total_codes
        ):
            return
        seen_total_codes.add(check.code)
        quarantine_records.append(
            QuarantineRecord(
                record_type="fight_total",
                grain_key=copy.deepcopy(dict(total_key)),
                check_code=check.code,
                severity=check.severity,
                result=check.result,
                observed={
                    "fight_total": copy.deepcopy(raw_total)
                    if raw_total is not None
                    else {}
                },
                source_provenance=copy.deepcopy(provenance),
                propagation_target="fight_totals",
                detail=check.detail,
            )
        )

    def _add_round_quarantine(check: Check) -> None:
        if (
            check.result != CHECK_FAIL
            or check.severity != SEVERITY_HARD
            or check.code in seen_round_codes
        ):
            return
        seen_round_codes.add(check.code)
        quarantine_records.append(
            QuarantineRecord(
                record_type="round_set",
                grain_key=copy.deepcopy(dict(round_key)),
                check_code=check.code,
                severity=check.severity,
                result=check.result,
                observed={"rounds": copy.deepcopy(list(round_set.raw_rounds))},
                source_provenance=copy.deepcopy(provenance),
                propagation_target="certified_per_round",
                detail=check.detail,
            )
        )

    for check in identity_checks:
        _add_total_quarantine(check)
    _add_total_quarantine(total_metric_check)
    _add_total_quarantine(reconcile_check)
    for check in upstream_hard_failures:
        _add_total_quarantine(check)
    if identity_failed:
        for check in identity_checks:
            _add_round_quarantine(check)
    if mismatch:
        _add_round_quarantine(reconcile_check)

    combined_checks = (
        *round_set.checks,
        *upstream_checks,
        *reconciliation_checks,
    )

    return FightReconciliation(
        fight_id=display_fight_id,
        round_reconciliation_status=final_status,
        fight_total_record_state=fight_total_record_state,
        round_set_record_state=round_set_record_state,
        round_set=round_set,
        checks=combined_checks,
        reconciliation_checks=reconciliation_checks,
        upstream_fight_total_checks=upstream_checks,
        field_reconciliations=field_reconciliations,
        certified_rounds=certified_rounds,
        raw_fight_total=raw_total,
        quarantine=tuple(quarantine_records),
    )


def certified_round_rows(
    results: Iterable[FightReconciliation],
) -> tuple[ValidatedRound, ...]:
    """Return only certified per-round rows from complete allowed sets."""

    rows: list[ValidatedRound] = []
    for result in results:
        if result.round_reconciliation_status in CERTIFIED_ROUND_STATUSES:
            rows.extend(result.certified_rounds)
    return tuple(rows)
