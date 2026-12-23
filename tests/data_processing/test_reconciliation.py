from __future__ import annotations

import copy
from typing import Any

import pytest

from src.data_processing.reconciliation import (
    CERTIFIED_ROUND_STATUSES,
    FIGHT_IDENTITY_TRUSTED,
    FIGHT_TOTAL_IDENTITY_MATCH,
    FIGHT_TOTAL_METRIC_VALID,
    ROUND_TOTAL_RECONCILIATION,
    FightReconciliation,
    certified_round_rows,
    reconcile_fight,
)
from src.data_processing.round_validation import (
    CHECK_FAIL,
    CHECK_NOT_CHECKED,
    CHECK_PASS,
    PCT_STATE_RECOMPUTED,
    PCT_STATE_UNAVAILABLE,
    REASON_EVIDENCE_UNAVAILABLE,
    RECORD_QUARANTINED,
    RECORD_VALID,
    RECORD_WARNING,
    ROUND_FIGHT_ID_REQUIRED,
    ROUND_FINISH_WITHIN_SCHEDULE,
    SEVERITY_HARD,
    SEVERITY_WARNING,
    STATUS_INCOMPLETE,
    STATUS_INVALID,
    STATUS_MISMATCH,
    STATUS_RECONCILED,
    STATUS_RECONCILED_WITH_NOT_CHECKED,
    STATUS_UNAVAILABLE,
    Check,
    Percentage,
    RoundSetValidation,
    is_material_not_checked,
    validate_round_set,
)

RED_DEFAULT: dict[str, Any] = {
    "KD": 1,
    "sig_str": "4 of 8",
    "sig_str_pct": 50,
    "total_str": "5 of 10",
    "TD": "1 of 2",
    "TD_pct": 50,
    "sub_att": 1,
    "rev": 1,
    "ctrl": "1:30",
    "sig_str_head": "2 of 4",
    "sig_str_body": "1 of 2",
    "sig_str_leg": "1 of 2",
    "sig_str_distance": "1 of 2",
    "sig_str_clinch": "1 of 2",
    "sig_str_ground": "2 of 4",
}
BLUE_DEFAULT: dict[str, Any] = {
    "KD": 0,
    "sig_str": "2 of 6",
    "sig_str_pct": 33,
    "total_str": "3 of 8",
    "TD": "0 of 2",
    "TD_pct": 0,
    "sub_att": 0,
    "rev": 0,
    "ctrl": "0:45",
    "sig_str_head": "1 of 3",
    "sig_str_body": "1 of 2",
    "sig_str_leg": "0 of 1",
    "sig_str_distance": "1 of 2",
    "sig_str_clinch": "0 of 2",
    "sig_str_ground": "1 of 2",
}
PAIR_SUFFIXES = (
    "sig_str",
    "total_str",
    "TD",
    "sig_str_head",
    "sig_str_body",
    "sig_str_leg",
    "sig_str_distance",
    "sig_str_clinch",
    "sig_str_ground",
)


def _parse_pair(value: str) -> tuple[int, int]:
    left, right = value.split(" of ")
    return int(left), int(right)


def _parse_control(value: str) -> int:
    minutes, seconds = value.split(":")
    return int(minutes) * 60 + int(seconds)


def _format_control(total_seconds: int) -> str:
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


def _corner_fields(corner: str, spec: dict[str, Any] | None) -> dict[str, Any]:
    values = dict(RED_DEFAULT if corner == "red" else BLUE_DEFAULT)
    values.update(spec or {})
    return {f"{corner}_fighter_{key}": value for key, value in values.items()}


def make_round_row(
    round_number: int,
    *,
    fight_id: str = "fight-1",
    red: dict[str, Any] | None = None,
    blue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"fight_id": fight_id, "round_number": round_number}
    row.update(_corner_fields("red", red))
    row.update(_corner_fields("blue", blue))
    return row


def make_rounds(
    count: int = 3,
    *,
    fight_id: str = "fight-1",
    red_by_round: dict[int, dict[str, Any]] | None = None,
    blue_by_round: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for round_number in range(1, count + 1):
        rows.append(
            make_round_row(
                round_number,
                fight_id=fight_id,
                red=(red_by_round or {}).get(round_number),
                blue=(blue_by_round or {}).get(round_number),
            )
        )
    return rows


def make_fight_total(
    rows: list[dict[str, Any]],
    *,
    fight_id: str = "fight-1",
    finish_round: int = 3,
    time_format: str | None = "3 Rnd (5-5-5)",
    method: str = "Decision - Unanimous",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    total: dict[str, Any] = {
        "fight_id": fight_id,
        "round": finish_round,
        "time_format": time_format,
        "method": method,
    }
    for corner in ("red", "blue"):
        total[f"{corner}_fighter_KD"] = sum(
            int(row[f"{corner}_fighter_KD"]) for row in rows
        )
        total[f"{corner}_fighter_sub_att"] = sum(
            int(row[f"{corner}_fighter_sub_att"]) for row in rows
        )
        total[f"{corner}_fighter_rev"] = sum(
            int(row[f"{corner}_fighter_rev"]) for row in rows
        )
        total[f"{corner}_fighter_ctrl"] = _format_control(
            sum(_parse_control(row[f"{corner}_fighter_ctrl"]) for row in rows)
        )
        for suffix in PAIR_SUFFIXES:
            landed = sum(
                _parse_pair(row[f"{corner}_fighter_{suffix}"])[0]
                for row in rows
            )
            attempted = sum(
                _parse_pair(row[f"{corner}_fighter_{suffix}"])[1]
                for row in rows
            )
            total[f"{corner}_fighter_{suffix}"] = f"{landed} of {attempted}"
        sig_landed, sig_attempted = _parse_pair(
            total[f"{corner}_fighter_sig_str"]
        )
        total[f"{corner}_fighter_sig_str_pct"] = (
            (100 * sig_landed) // sig_attempted if sig_attempted > 0 else 0
        )
        td_landed, td_attempted = _parse_pair(total[f"{corner}_fighter_TD"])
        total[f"{corner}_fighter_TD_pct"] = (
            (100 * td_landed) // td_attempted if td_attempted > 0 else "---"
        )
    total.update(overrides or {})
    return total


def make_valid_round_set(rows: list[dict[str, Any]] | None = None) -> RoundSetValidation:
    source_rows = rows if rows is not None else make_rounds(3)
    return validate_round_set(
        "fight-1",
        source_rows,
        finish_round=len(source_rows),
        scheduled_rounds=len(source_rows),
        finish_method="Decision - Unanimous",
    )


def _check(checks: tuple[Check, ...], code: str) -> Check:
    matched = [check for check in checks if check.code == code]
    assert len(matched) == 1, f"expected one {code} check, got {matched}"
    return matched[0]


def _field_map(
    result: FightReconciliation,
) -> dict[tuple[str, str], Any]:
    return {
        (comparison.corner, comparison.metric): comparison
        for comparison in result.field_reconciliations
    }


def test_complete_reconciling_rounds_certify_set_and_keep_total_valid() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    assert round_set.status == STATUS_RECONCILED
    total = make_fight_total(rows)

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED
    assert result.fight_total_record_state == RECORD_VALID
    assert result.round_set_record_state == RECORD_VALID
    assert result.certified_rounds == round_set.validated_rounds
    assert len(result.certified_rounds) == 3
    assert result.fight_total_included
    assert result.certified_rounds_included
    assert result.quarantine == ()
    check = _check(result.checks, ROUND_TOTAL_RECONCILIATION)
    assert check.result == CHECK_PASS
    assert check.severity == SEVERITY_HARD
    assert _check(result.checks, FIGHT_TOTAL_METRIC_VALID).result == CHECK_PASS
    assert len(result.field_reconciliations) == 44
    assert all(
        comparison.result == CHECK_PASS
        for comparison in result.field_reconciliations
    )
    fields = _field_map(result)
    assert fields[("red", "knockdowns")].round_sum == 3
    assert fields[("red", "knockdowns")].fight_total == 3
    assert fields[("red", "sig_str_landed")].round_sum == 12
    assert fields[("red", "sig_str_landed")].fight_total == 12
    assert fields[("blue", "sig_str_attempted")].round_sum == 18
    assert fields[("blue", "sig_str_attempted")].fight_total == 18
    assert fields[("red", "control_seconds")].round_sum == 270
    assert fields[("red", "control_seconds")].fight_total == 270
    assert result.round_set is round_set
    assert result.raw_fight_total == total


def test_five_round_complete_set_reconciles() -> None:
    rows = make_rounds(5)
    round_set = validate_round_set(
        "fight-1",
        rows,
        finish_round=5,
        time_format="5 Rnd (5-5-5-5-5)",
        finish_method="Decision - Split",
    )
    assert round_set.status == STATUS_RECONCILED
    total = make_fight_total(
        rows, finish_round=5, method="Decision - Split"
    )

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED
    assert result.fight_total_record_state == RECORD_VALID
    assert result.round_set_record_state == RECORD_VALID
    assert len(result.certified_rounds) == 5
    assert result.quarantine == ()


@pytest.mark.parametrize(
    ("overrides", "corner", "metric", "round_sum", "total_value"),
    [
        ({"red_fighter_KD": 4}, "red", "knockdowns", 3, 4),
        (
            {"red_fighter_sig_str": "11 of 24"},
            "red",
            "sig_str_landed",
            12,
            11,
        ),
        (
            {"red_fighter_sig_str": "12 of 25"},
            "red",
            "sig_str_attempted",
            24,
            25,
        ),
        (
            {"red_fighter_total_str": "14 of 30"},
            "red",
            "total_str_landed",
            15,
            14,
        ),
        (
            {"red_fighter_total_str": "15 of 31"},
            "red",
            "total_str_attempted",
            30,
            31,
        ),
        (
            {"red_fighter_TD": "2 of 6"},
            "red",
            "takedown_landed",
            3,
            2,
        ),
        (
            {"red_fighter_TD": "3 of 7"},
            "red",
            "takedown_attempted",
            6,
            7,
        ),
        (
            {"red_fighter_sub_att": 4},
            "red",
            "submission_attempts",
            3,
            4,
        ),
        ({"red_fighter_rev": 4}, "red", "reversals", 3, 4),
        (
            {"red_fighter_ctrl": "4:31"},
            "red",
            "control_seconds",
            270,
            271,
        ),
        (
            {"red_fighter_sig_str_head": "5 of 12"},
            "red",
            "sig_str_head_landed",
            6,
            5,
        ),
        (
            {"red_fighter_sig_str_distance": "3 of 7"},
            "red",
            "sig_str_distance_attempted",
            6,
            7,
        ),
        (
            {"blue_fighter_ctrl": "2:16"},
            "blue",
            "control_seconds",
            135,
            136,
        ),
        ({"blue_fighter_KD": 1}, "blue", "knockdowns", 0, 1),
    ],
)
def test_exact_additive_contradiction_quarantines_both_grains(
    overrides: dict[str, Any],
    corner: str,
    metric: str,
    round_sum: int,
    total_value: int,
) -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, overrides=overrides)

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_MISMATCH
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.certified_rounds == ()
    assert not result.fight_total_included
    assert not result.certified_rounds_included
    check = _check(result.checks, ROUND_TOTAL_RECONCILIATION)
    assert check.result == CHECK_FAIL
    assert check.severity == SEVERITY_HARD
    comparison = _field_map(result)[(corner, metric)]
    assert comparison.result == CHECK_FAIL
    assert comparison.round_sum == round_sum
    assert comparison.fight_total == total_value
    record_types = {record.record_type for record in result.quarantine}
    assert record_types == {"fight_total", "round_set"}
    reconciliation_records = [
        record
        for record in result.quarantine
        if record.check_code == ROUND_TOTAL_RECONCILIATION
    ]
    assert {record.record_type for record in reconciliation_records} == {
        "fight_total",
        "round_set",
    }
    assert certified_round_rows([result]) == ()


def test_symmetric_mismatch_preserves_both_observations_and_provenance() -> None:
    rows = make_rounds(3)
    round_set = validate_round_set(
        "fight-1",
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
        source_provenance={"round_source": "https://ufcstats.example/fight-1"},
    )
    assert round_set.status == STATUS_RECONCILED
    total = make_fight_total(
        rows, overrides={"red_fighter_KD": 4}
    )

    result = reconcile_fight(
        total,
        round_set,
        source_provenance={"fight_source": "https://ufcstats.example/fight-1"},
    )

    assert result.round_reconciliation_status == STATUS_MISMATCH
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.certified_rounds == ()
    # The local round-set verdict is retained unchanged for audit.
    assert result.round_set.status == STATUS_RECONCILED
    assert len(result.round_set.validated_rounds) == 3
    comparison = _field_map(result)[("red", "knockdowns")]
    assert comparison.result == CHECK_FAIL
    assert comparison.round_sum == 3
    assert comparison.fight_total == 4
    check = _check(result.checks, ROUND_TOTAL_RECONCILIATION)
    assert check.result == CHECK_FAIL
    assert check.severity == SEVERITY_HARD
    assert "3" in (check.detail or "") and "4" in (check.detail or "")

    total_records = [
        record for record in result.quarantine if record.record_type == "fight_total"
    ]
    round_records = [
        record for record in result.quarantine if record.record_type == "round_set"
    ]
    assert len(total_records) == 1
    assert len(round_records) == 1

    total_record = total_records[0]
    assert dict(total_record.grain_key) == {"fight_id": "fight-1"}
    assert total_record.check_code == ROUND_TOTAL_RECONCILIATION
    assert total_record.severity == SEVERITY_HARD
    assert total_record.result == CHECK_FAIL
    assert dict(total_record.observed) == {"fight_total": total}
    assert dict(total_record.source_provenance) == {
        "fight_source": "https://ufcstats.example/fight-1"
    }
    assert total_record.propagation_target == "fight_totals"

    round_record = round_records[0]
    assert dict(round_record.grain_key) == {"fight_id": "fight-1"}
    assert round_record.check_code == ROUND_TOTAL_RECONCILIATION
    assert round_record.severity == SEVERITY_HARD
    assert round_record.result == CHECK_FAIL
    assert dict(round_record.observed) == {"rounds": rows}
    assert dict(round_record.source_provenance) == {
        "fight_source": "https://ufcstats.example/fight-1"
    }
    assert round_record.propagation_target == "certified_per_round"
    assert result.raw_fight_total == total


def test_invalid_total_with_shared_contradiction_uses_symmetric_mismatch() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(
        rows,
        overrides={
            "red_fighter_KD": "bad",
            "red_fighter_sig_str": "13 of 24",
        },
    )

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_MISMATCH
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.certified_rounds == ()
    assert _check(result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_FAIL
    assert _check(result.checks, FIGHT_TOTAL_METRIC_VALID).result == CHECK_FAIL
    fields = _field_map(result)
    assert fields[("red", "knockdowns")].result == CHECK_NOT_CHECKED
    assert fields[("red", "sig_str_landed")].result == CHECK_FAIL
    total_codes = {
        record.check_code
        for record in result.quarantine
        if record.record_type == "fight_total"
    }
    assert {ROUND_TOTAL_RECONCILIATION, FIGHT_TOTAL_METRIC_VALID} <= total_codes
    round_codes = {
        record.check_code
        for record in result.quarantine
        if record.record_type == "round_set"
    }
    assert ROUND_TOTAL_RECONCILIATION in round_codes


@pytest.mark.parametrize(
    ("overrides", "affected"),
    [
        (
            {"red_fighter_KD": "bad"},
            [("red", "knockdowns")],
        ),
        (
            {"red_fighter_sig_str": "oops"},
            [("red", "sig_str_landed"), ("red", "sig_str_attempted")],
        ),
        (
            {"red_fighter_TD": "4 of 2"},
            [("red", "takedown_landed"), ("red", "takedown_attempted")],
        ),
        (
            {"red_fighter_ctrl": "bad"},
            [("red", "control_seconds")],
        ),
        (
            {"red_fighter_sig_str_head": "oops"},
            [
                ("red", "sig_str_head_landed"),
                ("red", "sig_str_head_attempted"),
            ],
        ),
        (
            {"blue_fighter_rev": -1},
            [("blue", "reversals")],
        ),
    ],
)
def test_bad_total_field_without_contradiction_keeps_independently_valid_rounds(
    overrides: dict[str, Any],
    affected: list[tuple[str, str]],
) -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, overrides=overrides)

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_WARNING
    assert not result.fight_total_included
    assert result.certified_rounds == round_set.validated_rounds
    assert len(result.certified_rounds) == 3
    assert result.certified_rounds_included
    assert certified_round_rows([result]) == round_set.validated_rounds

    total_metric = _check(result.checks, FIGHT_TOTAL_METRIC_VALID)
    assert total_metric.result == CHECK_FAIL
    assert total_metric.severity == SEVERITY_HARD
    reconciliation = _check(result.checks, ROUND_TOTAL_RECONCILIATION)
    assert reconciliation.result == CHECK_NOT_CHECKED
    assert reconciliation.severity == SEVERITY_WARNING
    assert reconciliation.reason == REASON_EVIDENCE_UNAVAILABLE
    assert is_material_not_checked(reconciliation)

    fields = _field_map(result)
    for key in affected:
        comparison = fields[key]
        assert comparison.result == CHECK_NOT_CHECKED
        assert comparison.reason == REASON_EVIDENCE_UNAVAILABLE
        assert comparison.fight_total is None
    passing = [
        comparison
        for comparison in result.field_reconciliations
        if comparison.result == CHECK_PASS
    ]
    assert passing
    assert all(record.record_type == "fight_total" for record in result.quarantine)
    assert any(
        record.check_code == FIGHT_TOTAL_METRIC_VALID
        for record in result.quarantine
    )
    round_records = [
        record for record in result.quarantine if record.record_type == "round_set"
    ]
    assert round_records == []


def test_missing_total_field_is_invalid_total_without_discarding_rounds() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows)
    del total["red_fighter_ctrl"]

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_WARNING
    assert result.certified_rounds == round_set.validated_rounds
    assert _check(result.checks, FIGHT_TOTAL_METRIC_VALID).result == CHECK_FAIL
    assert _check(result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_NOT_CHECKED
    comparison = _field_map(result)[("red", "control_seconds")]
    assert comparison.result == CHECK_NOT_CHECKED
    metric_check = _check(result.checks, FIGHT_TOTAL_METRIC_VALID)
    assert metric_check.result == CHECK_FAIL
    assert "missing" in (metric_check.detail or "")


def test_upstream_bad_or_warning_total_check_keeps_rounds_certified() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows)

    hard_upstream = (
        Check(
            code="FIGHT_PERCENTAGE_VALID",
            severity=SEVERITY_HARD,
            result=CHECK_FAIL,
            detail="invalid total percentage outside 0..100",
        ),
    )
    hard_result = reconcile_fight(
        total, round_set, fight_total_checks=hard_upstream
    )
    assert hard_result.round_reconciliation_status == STATUS_RECONCILED
    assert hard_result.fight_total_record_state == RECORD_QUARANTINED
    assert hard_result.round_set_record_state == RECORD_VALID
    assert hard_result.certified_rounds == round_set.validated_rounds
    assert not hard_result.fight_total_included
    assert _check(hard_result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_PASS
    assert any(
        record.record_type == "fight_total"
        and record.check_code == "FIGHT_PERCENTAGE_VALID"
        for record in hard_result.quarantine
    )

    warning_upstream = (
        Check(
            code="FIGHT_METADATA_WARNING",
            severity=SEVERITY_WARNING,
            result=CHECK_FAIL,
            detail="non-fatal total metadata issue",
        ),
    )
    warning_result = reconcile_fight(
        total, round_set, fight_total_checks=warning_upstream
    )
    assert warning_result.round_reconciliation_status == STATUS_RECONCILED
    assert warning_result.fight_total_record_state == RECORD_WARNING
    assert warning_result.round_set_record_state == RECORD_VALID
    assert warning_result.fight_total_included
    assert warning_result.certified_rounds == round_set.validated_rounds
    assert warning_result.quarantine == ()


@pytest.mark.parametrize("case", ["incomplete", "invalid", "duplicate"])
def test_local_round_failure_keeps_valid_fight_total_warning_only(
    case: str,
) -> None:
    total_rows = make_rounds(3)
    total = make_fight_total(total_rows)
    if case == "incomplete":
        local_rows = make_rounds(2)
        expected_status = STATUS_INCOMPLETE
    elif case == "invalid":
        local_rows = make_rounds(3)
        local_rows[1]["red_fighter_sig_str"] = "9 of 4"
        expected_status = STATUS_INVALID
    else:
        local_rows = make_rounds(3)
        local_rows.append(make_round_row(2, red={"KD": 9}))
        expected_status = STATUS_INVALID

    round_set = validate_round_set(
        "fight-1",
        local_rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    assert round_set.status == expected_status
    assert round_set.record_state == RECORD_QUARANTINED

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == expected_status
    assert result.fight_total_record_state == RECORD_WARNING
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.fight_total_included
    assert not result.certified_rounds_included
    assert result.certified_rounds == ()
    assert result.raw_fight_total == total
    reconciliation = _check(result.checks, ROUND_TOTAL_RECONCILIATION)
    assert reconciliation.result == CHECK_NOT_CHECKED
    assert reconciliation.severity == SEVERITY_WARNING
    assert reconciliation.reason == REASON_EVIDENCE_UNAVAILABLE
    assert is_material_not_checked(reconciliation)
    assert all(record.record_type == "round_set" for record in result.quarantine)
    assert result.quarantine
    assert not any(
        record.record_type == "fight_total" for record in result.quarantine
    )


def test_unavailable_schedule_keeps_both_grains_warning_and_certifies_rounds() -> None:
    rows = make_rounds(3)
    round_set = validate_round_set(
        "fight-1",
        rows,
        finish_round=3,
        finish_method="Decision - Unanimous",
    )
    assert round_set.status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert round_set.record_state == RECORD_WARNING
    total = make_fight_total(rows)

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert result.fight_total_record_state == RECORD_WARNING
    assert result.round_set_record_state == RECORD_WARNING
    assert result.fight_total_included
    assert result.certified_rounds == round_set.validated_rounds
    assert len(result.certified_rounds) == 3
    assert result.certified_rounds_included
    assert result.quarantine == ()
    assert _check(result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_PASS
    schedule = _check(result.checks, ROUND_FINISH_WITHIN_SCHEDULE)
    assert schedule.result == CHECK_NOT_CHECKED
    assert schedule.reason == REASON_EVIDENCE_UNAVAILABLE
    assert schedule.severity == SEVERITY_WARNING


def test_control_time_is_reconciled_with_zero_tolerance() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, overrides={"red_fighter_ctrl": "4:31"})

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_MISMATCH
    comparison = _field_map(result)[("red", "control_seconds")]
    assert comparison.result == CHECK_FAIL
    assert comparison.round_sum == 270
    assert comparison.fight_total == 271
    assert "270" in (comparison.detail or "")
    assert "271" in (comparison.detail or "")


def test_percentages_are_recomputed_from_counts_and_never_summed() -> None:
    rows = make_rounds(
        3,
        red_by_round={
            1: {
                "sig_str": "1 of 3",
                "sig_str_pct": 33,
                "sig_str_head": "1 of 1",
                "sig_str_body": "0 of 1",
                "sig_str_leg": "0 of 1",
                "sig_str_distance": "1 of 1",
                "sig_str_clinch": "0 of 1",
                "sig_str_ground": "0 of 1",
            },
            2: {
                "sig_str": "2 of 3",
                "sig_str_pct": 66,
                "sig_str_head": "1 of 1",
                "sig_str_body": "1 of 1",
                "sig_str_leg": "0 of 1",
                "sig_str_distance": "1 of 1",
                "sig_str_clinch": "1 of 1",
                "sig_str_ground": "0 of 1",
            },
            3: {
                "sig_str": "1 of 2",
                "sig_str_pct": 50,
                "sig_str_head": "1 of 1",
                "sig_str_body": "0 of 1",
                "sig_str_leg": "0 of 0",
                "sig_str_distance": "1 of 1",
                "sig_str_clinch": "0 of 1",
                "sig_str_ground": "0 of 0",
            },
        },
        blue_by_round={
            2: {"TD": "0 of 0", "TD_pct": "---"},
        },
    )
    round_set = make_valid_round_set(rows)
    total = make_fight_total(
        rows,
        overrides={
            "red_fighter_sig_str_pct": 99,
            "blue_fighter_TD_pct": 999,
        },
    )

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED
    assert result.fight_total_record_state == RECORD_VALID
    assert result.round_set_record_state == RECORD_VALID
    assert len(result.certified_rounds) == 3
    assert [row.red.significant_strike_pct.value for row in result.certified_rounds] == [
        33,
        66,
        50,
    ]
    assert [
        row.red.significant_strike_pct for row in result.certified_rounds
    ] == [
        Percentage(33, PCT_STATE_RECOMPUTED),
        Percentage(66, PCT_STATE_RECOMPUTED),
        Percentage(50, PCT_STATE_RECOMPUTED),
    ]
    certified_round_two = result.certified_rounds[1]
    assert certified_round_two.blue.takedown_pct == Percentage(
        None, PCT_STATE_UNAVAILABLE
    )
    assert sum(
        row.red.significant_strike_pct.value or 0
        for row in result.certified_rounds
    ) == 149
    assert _check(result.checks, FIGHT_TOTAL_METRIC_VALID).result == CHECK_PASS
    assert _check(result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_PASS
    assert all(
        comparison.metric not in {"sig_str_pct", "TD_pct"}
        for comparison in result.field_reconciliations
    )


def test_fight_identity_failure_propagates_to_round_set_and_quarantines_both() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, fight_id="fight-2")

    mismatched = reconcile_fight(
        total, round_set, source_provenance={"fight_url": "https://example/f"}
    )
    assert mismatched.round_reconciliation_status == STATUS_INVALID
    assert mismatched.fight_total_record_state == RECORD_QUARANTINED
    assert mismatched.round_set_record_state == RECORD_QUARANTINED
    assert mismatched.certified_rounds == ()
    assert not mismatched.fight_total_included
    assert not mismatched.certified_rounds_included
    check = _check(mismatched.checks, FIGHT_TOTAL_IDENTITY_MATCH)
    assert check.result == CHECK_FAIL
    assert check.severity == SEVERITY_HARD
    assert {record.record_type for record in mismatched.quarantine} == {
        "fight_total",
        "round_set",
    }
    round_records = [
        record
        for record in mismatched.quarantine
        if record.record_type == "round_set"
        and record.check_code == FIGHT_TOTAL_IDENTITY_MATCH
    ]
    assert len(round_records) == 1
    assert dict(round_records[0].observed) == {"rounds": rows}
    assert dict(round_records[0].source_provenance) == {
        "fight_url": "https://example/f"
    }
    assert round_records[0].propagation_target == "certified_per_round"

    untrusted = reconcile_fight(
        make_fight_total(rows), round_set, fight_identity_trusted=False
    )
    assert untrusted.round_reconciliation_status == STATUS_INVALID
    assert untrusted.fight_total_record_state == RECORD_QUARANTINED
    assert untrusted.round_set_record_state == RECORD_QUARANTINED
    assert untrusted.certified_rounds == ()
    assert _check(untrusted.checks, FIGHT_IDENTITY_TRUSTED).result == CHECK_FAIL
    assert {record.record_type for record in untrusted.quarantine} == {
        "fight_total",
        "round_set",
    }
    assert {
        record.check_code
        for record in untrusted.quarantine
        if record.record_type == "round_set"
    } == {FIGHT_IDENTITY_TRUSTED}

    missing_id = make_fight_total(rows)
    missing_id.pop("fight_id")
    empty_id = reconcile_fight(missing_id, round_set)
    assert empty_id.round_reconciliation_status == STATUS_INVALID
    assert empty_id.fight_total_record_state == RECORD_QUARANTINED
    assert empty_id.round_set_record_state == RECORD_QUARANTINED
    assert empty_id.certified_rounds == ()
    assert _check(empty_id.checks, FIGHT_TOTAL_IDENTITY_MATCH).result == CHECK_FAIL


@pytest.mark.parametrize(
    "placeholder_fight_id",
    ["nan", "None", "null", "-", "--", "N/A", "", "   "],
)
def test_placeholder_total_fight_id_quarantines_both_grains(
    placeholder_fight_id: str,
) -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, fight_id=placeholder_fight_id)

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_INVALID
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.fight_id == "fight-1"
    assert result.certified_rounds == ()
    assert certified_round_rows([result]) == ()
    assert not result.fight_total_included
    assert not result.certified_rounds_included
    identity = _check(result.checks, FIGHT_TOTAL_IDENTITY_MATCH)
    assert identity.result == CHECK_FAIL
    assert identity.severity == SEVERITY_HARD
    assert "lacks stable fight_id" in (identity.detail or "")
    assert {
        record.record_type
        for record in result.quarantine
        if record.check_code == FIGHT_TOTAL_IDENTITY_MATCH
    } == {"fight_total", "round_set"}


@pytest.mark.parametrize(
    "placeholder_fight_id",
    ["nan", "None", "null", "-", "--", "N/A", "", "   "],
)
def test_placeholder_round_set_fight_id_is_rejected_and_never_certified(
    placeholder_fight_id: str,
) -> None:
    rows = make_rounds(3, fight_id=placeholder_fight_id)
    round_set = validate_round_set(
        placeholder_fight_id,
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )

    result = reconcile_fight(
        make_fight_total(rows, fight_id=placeholder_fight_id), round_set
    )

    assert result.round_reconciliation_status == STATUS_INVALID
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.fight_id is None
    assert result.certified_rounds == ()
    assert certified_round_rows([result]) == ()
    assert not result.fight_total_included
    assert not result.certified_rounds_included
    identity = _check(result.checks, FIGHT_TOTAL_IDENTITY_MATCH)
    assert identity.result == CHECK_FAIL
    assert identity.severity == SEVERITY_HARD
    assert {
        record.record_type
        for record in result.quarantine
        if record.check_code == FIGHT_TOTAL_IDENTITY_MATCH
    } == {"fight_total", "round_set"}
    assert any(
        record.record_type == "round_set"
        and record.check_code == ROUND_FIGHT_ID_REQUIRED
        for record in result.quarantine
    )

    matched_result = reconcile_fight(
        make_fight_total(rows, fight_id="fight-1"), round_set
    )

    assert matched_result.round_reconciliation_status == STATUS_INVALID
    assert matched_result.fight_total_record_state == RECORD_QUARANTINED
    assert matched_result.round_set_record_state == RECORD_QUARANTINED
    assert matched_result.certified_rounds == ()
    assert not matched_result.certified_rounds_included
    assert "round set lacks stable fight_id" in (
        _check(matched_result.checks, FIGHT_TOTAL_IDENTITY_MATCH).detail or ""
    )


@pytest.mark.parametrize(
    "code",
    [
        "FIGHT_ID_REQUIRED",
        "FIGHT_ID_CONFLICT",
        "EVENT_ID_REQUIRED",
        "IDENTITY_STATUS_VALID",
    ],
)
def test_upstream_identity_hard_failure_untrusts_identity(
    code: str,
) -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows)
    upstream = (
        Check(
            code=code,
            severity=SEVERITY_HARD,
            result=CHECK_FAIL,
            detail="upstream identity failure",
        ),
    )

    result = reconcile_fight(total, round_set, fight_total_checks=upstream)

    assert result.round_reconciliation_status == STATUS_INVALID
    assert result.fight_total_record_state == RECORD_QUARANTINED
    assert result.round_set_record_state == RECORD_QUARANTINED
    assert result.certified_rounds == ()
    assert certified_round_rows([result]) == ()
    assert not result.fight_total_included
    assert not result.certified_rounds_included
    trusted = _check(result.checks, FIGHT_IDENTITY_TRUSTED)
    assert trusted.result == CHECK_FAIL
    assert trusted.severity == SEVERITY_HARD
    assert _check(result.checks, FIGHT_TOTAL_IDENTITY_MATCH).result == CHECK_PASS
    round_codes = {
        record.check_code
        for record in result.quarantine
        if record.record_type == "round_set"
    }
    assert FIGHT_IDENTITY_TRUSTED in round_codes
    total_codes = {
        record.check_code
        for record in result.quarantine
        if record.record_type == "fight_total"
    }
    assert {FIGHT_IDENTITY_TRUSTED, code} <= total_codes
    assert FIGHT_TOTAL_METRIC_VALID not in total_codes


def test_warning_identity_upstream_check_does_not_untrust_identity() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    warning = (
        Check(
            code="IDENTITY_LEGACY_FALLBACK",
            severity=SEVERITY_WARNING,
            result=CHECK_FAIL,
            detail="legacy fallback requires review",
        ),
    )

    result = reconcile_fight(
        make_fight_total(rows), round_set, fight_total_checks=warning
    )

    assert result.round_reconciliation_status == STATUS_RECONCILED
    assert result.fight_total_record_state == RECORD_WARNING
    assert result.round_set_record_state == RECORD_VALID
    assert result.certified_rounds == round_set.validated_rounds
    assert all(check.code != FIGHT_IDENTITY_TRUSTED for check in result.checks)


def test_control_time_hh_mm_ss_reconciles_with_round_sums() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(
        rows,
        overrides={
            "red_fighter_ctrl": "0:04:30",
            "blue_fighter_ctrl": "0:02:15",
        },
    )

    result = reconcile_fight(total, round_set)

    assert result.round_reconciliation_status == STATUS_RECONCILED
    assert result.fight_total_record_state == RECORD_VALID
    assert result.round_set_record_state == RECORD_VALID
    assert result.certified_rounds == round_set.validated_rounds
    assert _check(result.checks, FIGHT_TOTAL_METRIC_VALID).result == CHECK_PASS
    assert _check(result.checks, ROUND_TOTAL_RECONCILIATION).result == CHECK_PASS
    assert result.quarantine == ()


def test_certified_round_output_excludes_incomplete_invalid_and_mismatched_sets() -> None:
    valid_rows = make_rounds(3)
    valid_round_set = make_valid_round_set(valid_rows)
    valid_result = reconcile_fight(
        make_fight_total(valid_rows), valid_round_set
    )

    unavailable_round_set = validate_round_set(
        "fight-1",
        None,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    unavailable_result = reconcile_fight(
        make_fight_total(valid_rows), unavailable_round_set
    )

    incomplete_round_set = validate_round_set(
        "fight-1",
        make_rounds(2),
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    incomplete_result = reconcile_fight(
        make_fight_total(valid_rows), incomplete_round_set
    )

    invalid_rows = make_rounds(3)
    invalid_rows[1]["red_fighter_sig_str"] = "9 of 4"
    invalid_round_set = validate_round_set(
        "fight-1",
        invalid_rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    invalid_result = reconcile_fight(
        make_fight_total(valid_rows), invalid_round_set
    )

    mismatch_result = reconcile_fight(
        make_fight_total(valid_rows, overrides={"red_fighter_KD": 99}),
        valid_round_set,
    )

    schedule_unavailable_round_set = validate_round_set(
        "fight-1",
        valid_rows,
        finish_round=3,
        finish_method="Decision - Unanimous",
    )
    schedule_unavailable_result = reconcile_fight(
        make_fight_total(valid_rows), schedule_unavailable_round_set
    )

    bad_total_result = reconcile_fight(
        make_fight_total(valid_rows, overrides={"red_fighter_KD": "bad"}),
        valid_round_set,
    )

    results = [
        valid_result,
        unavailable_result,
        incomplete_result,
        invalid_result,
        mismatch_result,
        schedule_unavailable_result,
        bad_total_result,
    ]

    assert valid_result.round_reconciliation_status == STATUS_RECONCILED
    assert schedule_unavailable_result.round_reconciliation_status == (
        STATUS_RECONCILED_WITH_NOT_CHECKED
    )
    assert bad_total_result.round_reconciliation_status == (
        STATUS_RECONCILED_WITH_NOT_CHECKED
    )
    assert unavailable_result.round_reconciliation_status == STATUS_UNAVAILABLE
    assert incomplete_result.round_reconciliation_status == STATUS_INCOMPLETE
    assert invalid_result.round_reconciliation_status == STATUS_INVALID
    assert mismatch_result.round_reconciliation_status == STATUS_MISMATCH

    for excluded in (
        unavailable_result,
        incomplete_result,
        invalid_result,
    ):
        assert excluded.certified_rounds == ()
        assert excluded.round_set.validated_rounds == ()
    assert mismatch_result.certified_rounds == ()
    # Mismatch keeps locally validated evidence for audit but certifies none.
    assert len(mismatch_result.round_set.validated_rounds) == 3

    assert unavailable_result.fight_total_record_state == RECORD_WARNING
    assert unavailable_result.fight_total_included
    assert incomplete_result.fight_total_record_state == RECORD_WARNING
    assert incomplete_result.fight_total_included
    assert invalid_result.fight_total_record_state == RECORD_WARNING
    assert invalid_result.fight_total_included
    assert mismatch_result.fight_total_record_state == RECORD_QUARANTINED
    assert not mismatch_result.fight_total_included
    assert valid_result.fight_total_record_state == RECORD_VALID
    assert schedule_unavailable_result.fight_total_record_state == RECORD_WARNING
    assert schedule_unavailable_result.fight_total_included
    assert bad_total_result.fight_total_record_state == RECORD_QUARANTINED

    output = certified_round_rows(results)
    assert len(output) == 9
    assert all(
        result.round_reconciliation_status in CERTIFIED_ROUND_STATUSES
        for result in (valid_result, schedule_unavailable_result, bad_total_result)
    )
    assert [row.round_number for row in output] == [
        1,
        2,
        3,
        1,
        2,
        3,
        1,
        2,
        3,
    ]
    assert output == (
        valid_round_set.validated_rounds
        + schedule_unavailable_round_set.validated_rounds
        + valid_round_set.validated_rounds
    )


def test_raw_observations_are_copied_for_quarantine_and_result() -> None:
    rows = make_rounds(3)
    round_set = make_valid_round_set(rows)
    total = make_fight_total(rows, overrides={"red_fighter_KD": "bad"})
    original_total = copy.deepcopy(total)
    original_rows = copy.deepcopy(round_set.raw_rounds)

    result = reconcile_fight(total, round_set)
    total["mutated"] = True

    assert result.raw_fight_total == original_total
    assert round_set.raw_rounds == original_rows
    total_record = next(
        record for record in result.quarantine if record.record_type == "fight_total"
    )
    assert dict(total_record.observed) == {"fight_total": original_total}
    assert dict(total_record.grain_key) == {"fight_id": "fight-1"}
    assert total_record.propagation_target == "fight_totals"
