"""Fixture tests for fight-total validation (Issue #17)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
import pytest

from src.data_processing.fidelity_contract import (
    CHECK_DEFINITIONS,
    QUARANTINE_COLUMNS,
    CheckRecord,
    PropagationTarget,
    Severity,
    aggregate_record_state,
    check_severity,
    deserialize_checks,
)
from src.data_processing.fight_validation import (
    CANONICAL_OUTCOMES,
    CHECK_RESULTS,
    CHECK_SEVERITIES,
    IDENTITY_OR_OUTCOME_CODES,
    NOT_CHECKED_REASONS,
    PROPAGATION_TARGET_FIGHT_TOTAL,
    PROPAGATION_TARGET_IDENTITY,
    PROPAGATION_TARGETS_FIGHT_TOTAL,
    PROPAGATION_TARGETS_IDENTITY,
    QUALITY_COLUMNS,
    RECORD_STATES,
    ROUND_RECONCILIATION_STATUSES,
    SEVERITIES,
    FightTotalAssessment,
    FightTotalCheck,
    QuarantineRecord,
    checks_to_frame,
    quarantine_records_to_frame,
    validate_fight_total,
    validate_fight_totals,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def make_row(**overrides: Any) -> dict[str, Any]:
    """Build one normalized fight-total row with valid defaults."""

    row: dict[str, Any] = {
        "fight_id": "fight-001",
        "event_id": "event-001",
        "red_fighter_id": "red-001",
        "blue_fighter_id": "blue-001",
        "fight_url": "http://ufcstats.com/fight-details/abc123",
        "event_url": "http://ufcstats.com/event-details/def456",
        "red_fighter_url": "http://ufcstats.com/fighter-details/r1",
        "blue_fighter_url": "http://ufcstats.com/fighter-details/b1",
        "source": "ufcstats",
        "identity_status": "stable",
        "red_fighter_name": "RED FIGHTER",
        "blue_fighter_name": "BLUE FIGHTER",
        "event_date": "01/01/2026",
        "event_name": "UFC Test",
        "event_location": "Test City",
        "method": "Decision - Unanimous",
        "round": "3",
        "time": "5:00",
        "time_format": "3 Rnd (5-5-5)",
        "fight_outcome": "red_win",
        "red_fighter_result": "W",
        "blue_fighter_result": "L",
        "red_fighter_KD": "1",
        "blue_fighter_KD": "0",
        "red_fighter_sig_str": "10 of 20",
        "blue_fighter_sig_str": "5 of 10",
        "red_fighter_sig_str_pct": "50",
        "blue_fighter_sig_str_pct": "50",
        "red_fighter_total_str": "10 of 20",
        "blue_fighter_total_str": "5 of 10",
        "red_fighter_TD": "2 of 4",
        "blue_fighter_TD": "0 of 0",
        "red_fighter_TD_pct": "50",
        "blue_fighter_TD_pct": "---",
        "red_fighter_sub_att": "1",
        "blue_fighter_sub_att": "0",
        "red_fighter_rev": "0",
        "blue_fighter_rev": "0",
        "red_fighter_ctrl": "1:00",
        "blue_fighter_ctrl": "0:30",
        "red_fighter_sig_str_head": "6 of 10",
        "blue_fighter_sig_str_head": "2 of 5",
        "red_fighter_sig_str_body": "2 of 4",
        "blue_fighter_sig_str_body": "2 of 3",
        "red_fighter_sig_str_leg": "2 of 6",
        "blue_fighter_sig_str_leg": "1 of 2",
        "red_fighter_sig_str_distance": "5 of 10",
        "blue_fighter_sig_str_distance": "3 of 6",
        "red_fighter_sig_str_clinch": "3 of 5",
        "blue_fighter_sig_str_clinch": "1 of 2",
        "red_fighter_sig_str_ground": "2 of 5",
        "blue_fighter_sig_str_ground": "1 of 2",
        "red_fighter_sig_str_head_pct": "60",
        "blue_fighter_sig_str_head_pct": "40",
        "red_fighter_sig_str_body_pct": "20",
        "blue_fighter_sig_str_body_pct": "40",
        "red_fighter_sig_str_leg_pct": "20",
        "blue_fighter_sig_str_leg_pct": "20",
        "red_fighter_sig_str_distance_pct": "50",
        "blue_fighter_sig_str_distance_pct": "60",
        "red_fighter_sig_str_clinch_pct": "30",
        "blue_fighter_sig_str_clinch_pct": "20",
        "red_fighter_sig_str_ground_pct": "20",
        "blue_fighter_sig_str_ground_pct": "20",
    }
    row.update(overrides)
    return row


def frame(*rows: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame(list(rows))


def assess(row: dict[str, Any]) -> FightTotalAssessment:
    return validate_fight_totals(frame(row)).assessments[0]


def check_map(assessment: FightTotalAssessment) -> dict[str, FightTotalCheck]:
    return {check.check_code: check for check in assessment.checks}


def test_valid_row_is_valid_and_emits_well_formed_checks() -> None:
    row = make_row()
    original = frame(row)
    snapshot = original.copy(deep=True)

    result = validate_fight_totals(original)

    assert result.counts == {
        "raw_count": 1,
        "annotated_count": 1,
        "trusted_count": 1,
        "valid_count": 1,
        "warning_count": 0,
        "quarantined_count": 0,
        "coalesced_identical_duplicates": 0,
        "quarantine_record_count": 0,
    }
    assessment = result.assessments[0]
    assert assessment.record_state == "valid"
    assert assessment.record_state in RECORD_STATES
    assert assessment.record_state != "not_checked"
    assert assessment.round_reconciliation_status == "unavailable"
    assert assessment.round_reconciliation_status in ROUND_RECONCILIATION_STATUSES
    assert assessment.failed_check_codes == ()
    assert assessment.hard_failure_codes == ()
    assert assessment.warning_failure_codes == ()
    assert assessment.propagation_target is None
    assert assessment.propagation_targets == ()
    assert result.quarantine_records == ()
    assert result.trusted_all_bouts.equals(result.all_bouts)
    assert result.trusted_all_bouts.loc[0, "record_state"] == "valid"
    assert result.trusted_all_bouts.loc[0, "fight_outcome"] == "red_win"
    assert result.quarantined.empty

    # Input frame is not mutated and raw evidence is retained verbatim.
    pd.testing.assert_frame_equal(original, snapshot)
    assert original.loc[0, "blue_fighter_TD_pct"] == "---"
    pd.testing.assert_frame_equal(result.raw, snapshot)
    for column in QUALITY_COLUMNS:
        assert column in result.trusted_all_bouts.columns
        assert column in result.annotated.columns

    # Every check has a registered code, valid result/severity and reason rules.
    codes = [check.check_code for check in assessment.checks]
    assert len(codes) == len(set(codes))
    for check in assessment.checks:
        assert check.check_code in CHECK_SEVERITIES
        assert check.severity == CHECK_SEVERITIES[check.check_code]
        assert check.severity in SEVERITIES
        assert check.check_result in CHECK_RESULTS
        if check.check_result == "not_checked":
            assert check.reason in NOT_CHECKED_REASONS
        else:
            assert check.reason is None

    checks = check_map(assessment)
    for passing_code in (
        "FIGHT_ID_REQUIRED",
        "IDENTITY_STATUS_VALID",
        "EVENT_ID_REQUIRED",
        "RED_FIGHTER_ID_REQUIRED",
        "BLUE_FIGHTER_ID_REQUIRED",
        "FIGHTER_IDS_DISTINCT",
        "FIGHTER_NAMES_REQUIRED",
        "EVENT_DATE_REQUIRED",
        "FIGHT_ID_CONFLICT",
        "FIGHT_OUTCOME_SUPPORTED",
        "RESULT_MARKER_SUPPORTED",
        "FIGHT_OUTCOME_CONSISTENT",
        "METHOD_PRESENT",
        "METHOD_OUTCOME_CONSISTENT",
        "FIGHT_TOTAL_METRIC_PRESENT",
        "RATIO_SYNTAX_VALID",
        "COUNT_INTEGER_VALID",
        "VALUE_NON_NEGATIVE",
        "LANDED_LE_ATTEMPTED",
        "SIG_STR_TARGET_RECONCILIATION",
        "SIG_STR_POSITION_RECONCILIATION",
        "CONTROL_TIME_VALID",
        "CONTROL_TIME_WITHIN_DURATION",
        "PERCENTAGE_PARSEABLE",
        "PERCENTAGE_IN_RANGE",
        "PERCENTAGE_MATCHES_COUNTS",
        "ZERO_DENOMINATOR_PERCENTAGE",
        "FINISH_ROUND_PRESENT",
        "FINISH_ROUND_VALID",
        "ELAPSED_TIME_PRESENT",
        "ELAPSED_TIME_VALID",
        "SCHEDULED_ROUNDS_AVAILABLE",
        "ROUND_WITHIN_SCHEDULE",
        "ELAPSED_TIME_WITHIN_ROUND",
        "DECISION_FINISH_ROUND",
    ):
        assert checks[passing_code].check_result == "pass"
    assert checks["LEGACY_FALLBACK_KEY_REQUIRED"].check_result == "not_checked"
    assert checks["LEGACY_FALLBACK_KEY_REQUIRED"].reason == "not_applicable"
    assert checks["IDENTITY_LEGACY_FALLBACK"].check_result == "not_checked"
    assert checks["IDENTITY_LEGACY_FALLBACK"].reason == "not_applicable"

    # Legitimate zero-denominator placeholder is preserved, not imputed.
    metric_present = checks["FIGHT_TOTAL_METRIC_PRESENT"]
    assert metric_present.observed_values["zero_denominator_placeholders"] == {
        "blue_fighter_TD_pct": "---"
    }
    zero_denom = checks["ZERO_DENOMINATOR_PERCENTAGE"]
    assert zero_denom.observed_values["zero_denominator_values"] == {
        "blue_fighter_TD_pct": {
            "observed": "---",
            "percentage_state": "unavailable_placeholder",
        }
    }
    assert result.trusted_all_bouts.loc[0, "blue_fighter_TD_pct"] == "---"


@pytest.mark.parametrize(
    ("outcome", "red_marker", "blue_marker"),
    [
        ("red_win", "W", "L"),
        ("red_win", "WIN", "LOSS"),
        ("blue_win", "L", "W"),
        ("blue_win", "loss", "win"),
        ("draw", "D", "D"),
        ("draw", "DRAW", "draw"),
        ("no_contest", "NC", "NC"),
        ("no_contest", "N/C", "no contest"),
        ("no_contest", "NO-CONTEST", "NC"),
    ],
)
def test_outcome_and_result_aliases_are_preserved(
    outcome: str, red_marker: str, blue_marker: str
) -> None:
    row = make_row(
        fight_outcome=outcome,
        red_fighter_result=red_marker,
        blue_fighter_result=blue_marker,
    )
    result = validate_fight_totals(frame(row))

    assert result.counts["trusted_count"] == 1
    assessment = result.assessments[0]
    assert assessment.record_state == "valid"
    assert assessment.failed_check_codes == ()
    assert result.trusted_all_bouts.loc[0, "fight_outcome"] == outcome
    assert outcome in CANONICAL_OUTCOMES


def test_trusted_all_bouts_preserves_all_four_outcomes() -> None:
    rows = [
        make_row(
            fight_id="fight-red",
            fight_outcome="red_win",
            red_fighter_result="W",
            blue_fighter_result="L",
        ),
        make_row(
            fight_id="fight-blue",
            fight_outcome="blue_win",
            red_fighter_result="L",
            blue_fighter_result="W",
        ),
        make_row(
            fight_id="fight-draw",
            fight_outcome="draw",
            red_fighter_result="D",
            blue_fighter_result="D",
        ),
        make_row(
            fight_id="fight-nc",
            fight_outcome="no_contest",
            red_fighter_result="NC",
            blue_fighter_result="NC",
        ),
    ]

    result = validate_fight_totals(frame(*rows))

    assert result.counts["trusted_count"] == 4
    assert result.trusted_all_bouts["fight_outcome"].tolist() == [
        "red_win",
        "blue_win",
        "draw",
        "no_contest",
    ]
    assert list(result.trusted_all_bouts["record_state"]) == ["valid"] * 4
    assert result.quarantined.empty


@pytest.mark.parametrize(
    ("percentage_value", "expected_state"),
    [("---", "unavailable_placeholder"), ("0", "reported_zero")],
)
def test_zero_activity_placeholders_are_preserved_without_imputation(
    percentage_value: str, expected_state: str
) -> None:
    ratio_overrides = {
        "red_fighter_sig_str": "0 of 0",
        "blue_fighter_sig_str": "0 of 0",
        "red_fighter_total_str": "0 of 0",
        "blue_fighter_total_str": "0 of 0",
        "red_fighter_TD": "0 of 0",
        "blue_fighter_TD": "0 of 0",
    }
    breakdown_overrides: dict[str, Any] = {}
    for corner in ("red", "blue"):
        breakdown_overrides[f"{corner}_fighter_sig_str_head"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_body"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_leg"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_distance"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_clinch"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_ground"] = "0 of 0"
        breakdown_overrides[f"{corner}_fighter_sig_str_head_pct"] = "33.0"
        breakdown_overrides[f"{corner}_fighter_sig_str_body_pct"] = "34.0"
        breakdown_overrides[f"{corner}_fighter_sig_str_leg_pct"] = "33.0"
        breakdown_overrides[f"{corner}_fighter_sig_str_distance_pct"] = "33.0"
        breakdown_overrides[f"{corner}_fighter_sig_str_clinch_pct"] = "34.0"
        breakdown_overrides[f"{corner}_fighter_sig_str_ground_pct"] = "33.0"
    row = make_row(
        red_fighter_sig_str_pct=percentage_value,
        blue_fighter_sig_str_pct=percentage_value,
        red_fighter_TD_pct=percentage_value,
        blue_fighter_TD_pct=percentage_value,
        red_fighter_KD="0",
        blue_fighter_KD="0",
        red_fighter_sub_att="0",
        blue_fighter_sub_att="0",
        red_fighter_rev="0",
        blue_fighter_rev="0",
        red_fighter_ctrl="0:00",
        blue_fighter_ctrl="0:00",
        **ratio_overrides,
        **breakdown_overrides,
    )

    result = validate_fight_totals(frame(row))

    assessment = result.assessments[0]
    assert assessment.record_state == "valid"
    assert assessment.failed_check_codes == ()
    checks = check_map(assessment)
    assert checks["FIGHT_TOTAL_METRIC_PRESENT"].check_result == "pass"
    assert checks["ZERO_DENOMINATOR_PERCENTAGE"].check_result == "pass"
    observed = checks["ZERO_DENOMINATOR_PERCENTAGE"].observed_values[
        "zero_denominator_values"
    ]
    for field_name in (
        "red_fighter_sig_str_pct",
        "blue_fighter_sig_str_pct",
        "red_fighter_TD_pct",
        "blue_fighter_TD_pct",
    ):
        assert observed[field_name]["percentage_state"] == expected_state
    assert checks["PERCENTAGE_MATCHES_COUNTS"].check_result == "not_checked"
    assert checks["PERCENTAGE_MATCHES_COUNTS"].reason == "not_applicable"
    assert checks["SIG_STR_TARGET_RECONCILIATION"].check_result == "pass"
    assert checks["SIG_STR_POSITION_RECONCILIATION"].check_result == "pass"
    assert checks["CONTROL_TIME_WITHIN_DURATION"].check_result == "pass"
    assert result.trusted_all_bouts.loc[0, "red_fighter_sig_str_pct"] == (
        percentage_value
    )
    assert result.trusted_all_bouts.loc[0, "blue_fighter_TD"] == "0 of 0"


def test_zero_denominator_nonzero_percentage_quarantines() -> None:
    row = make_row(red_fighter_TD="0 of 0", red_fighter_TD_pct="50")
    result = validate_fight_totals(frame(row))

    assessment = result.assessments[0]
    assert assessment.record_state == "quarantined"
    assert "ZERO_DENOMINATOR_PERCENTAGE" in assessment.hard_failure_codes
    assert result.trusted_all_bouts.empty
    quarantine = result.quarantine_records[0]
    assert json.loads(quarantine.observed_json)["red_fighter_TD_pct"] == "50"
    zero_denom = check_map(assessment)["ZERO_DENOMINATOR_PERCENTAGE"]
    assert zero_denom.check_result == "fail"
    assert zero_denom.observed_values["red_fighter_TD_pct"]["expected_percentage"] == 0


def test_zero_denominator_with_landed_count_quarantines() -> None:
    row = make_row(red_fighter_TD="2 of 0", red_fighter_TD_pct="100")
    assessment = assess(row)

    assert assessment.record_state == "quarantined"
    assert "LANDED_LE_ATTEMPTED" in assessment.hard_failure_codes
    assert "ZERO_DENOMINATOR_PERCENTAGE" in assessment.hard_failure_codes


def test_legacy_fallback_row_is_warning_and_uses_legacy_key() -> None:
    row = make_row(
        fight_id=None,
        event_id=None,
        red_fighter_id=None,
        blue_fighter_id=None,
        fight_url=None,
        event_url=None,
        red_fighter_url=None,
        blue_fighter_url=None,
        source=None,
        identity_status="legacy_fallback",
    )
    result = validate_fight_totals(frame(row))

    assessment = result.assessments[0]
    assert assessment.record_state == "warning"
    assert assessment.failed_check_codes == ("IDENTITY_LEGACY_FALLBACK",)
    assert assessment.hard_failure_codes == ()
    assert assessment.propagation_target is None
    assert assessment.propagation_targets == ()
    assert assessment.grain_key == (
        "legacy:RED FIGHTER|BLUE FIGHTER|01/01/2026|UFC TEST|"
        "DECISION - UNANIMOUS|3|5:00"
    )
    assert assessment.source_key["fight_id"] is None
    assert assessment.source_key["identity_status"] == "legacy_fallback"
    assert assessment.source_key["red_fighter_name"] == "RED FIGHTER"
    assert assessment.provenance["event_name"] == "UFC Test"
    assert assessment.provenance["event_date"] == "01/01/2026"
    assert result.counts["trusted_count"] == 1
    assert result.counts["warning_count"] == 1
    assert result.quarantined.empty

    checks = check_map(assessment)
    for code in (
        "FIGHT_ID_REQUIRED",
        "EVENT_ID_REQUIRED",
        "RED_FIGHTER_ID_REQUIRED",
        "BLUE_FIGHTER_ID_REQUIRED",
        "FIGHTER_IDS_DISTINCT",
        "FIGHT_ID_CONFLICT",
    ):
        assert checks[code].check_result == "not_checked"
        assert checks[code].reason == "not_applicable"
    assert checks["IDENTITY_LEGACY_FALLBACK"].check_result == "fail"
    assert checks["IDENTITY_LEGACY_FALLBACK"].severity == "warning"
    assert checks["LEGACY_FALLBACK_KEY_REQUIRED"].check_result == "pass"


def test_legacy_fallback_row_missing_fallback_key_field_quarantines() -> None:
    row = make_row(
        fight_id=None,
        event_id=None,
        red_fighter_id=None,
        blue_fighter_id=None,
        identity_status="legacy_fallback",
        event_name=None,
    )
    assessment = assess(row)

    assert assessment.record_state == "quarantined"
    assert "LEGACY_FALLBACK_KEY_REQUIRED" in assessment.hard_failure_codes
    assert assessment.propagation_target == PROPAGATION_TARGET_IDENTITY
    assert "dependent_round_sets" in assessment.propagation_targets
    assert "certified_per_round" in assessment.propagation_targets


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"fight_id": None}, "FIGHT_ID_REQUIRED"),
        ({"event_id": None}, "EVENT_ID_REQUIRED"),
        ({"red_fighter_id": None}, "RED_FIGHTER_ID_REQUIRED"),
        ({"blue_fighter_id": None}, "BLUE_FIGHTER_ID_REQUIRED"),
        (
            {"blue_fighter_id": "red-001"},
            "FIGHTER_IDS_DISTINCT",
        ),
        ({"red_fighter_name": None}, "FIGHTER_NAMES_REQUIRED"),
        ({"event_date": None}, "EVENT_DATE_REQUIRED"),
        (
            {"fight_id": None, "identity_status": None},
            "IDENTITY_STATUS_VALID",
        ),
        (
            {"fight_id": "fight-001", "identity_status": "legacy_fallback"},
            "IDENTITY_STATUS_VALID",
        ),
        ({"identity_status": "mystery"}, "IDENTITY_STATUS_VALID"),
    ],
)
def test_missing_or_invalid_identity_fields_quarantine(
    overrides: dict[str, Any], expected_code: str
) -> None:
    result = validate_fight_totals(frame(make_row(**overrides)))

    assessment = result.assessments[0]
    assert assessment.record_state == "quarantined"
    assert expected_code in assessment.hard_failure_codes
    assert result.trusted_all_bouts.empty
    assert result.quarantine_records
    assert {record.check_code for record in result.quarantine_records} == set(
        assessment.hard_failure_codes
    )
    for record in result.quarantine_records:
        assert record.record_type == "fight_total"
        assert record.severity == "hard"
        assert record.check_result == "fail"
        assert record.propagation_target == PROPAGATION_TARGET_IDENTITY
    assert set(record.check_code for record in result.quarantine_records) & IDENTITY_OR_OUTCOME_CODES
    assert assessment.propagation_target == PROPAGATION_TARGET_IDENTITY
    assert assessment.propagation_targets == PROPAGATION_TARGETS_IDENTITY
    assert "dependent_round_sets" in assessment.propagation_targets
    assert "certified_per_round" in assessment.propagation_targets


def test_missing_fight_id_without_legacy_status_is_hard_identity_failure() -> None:
    row = make_row(fight_id=None)
    assessment = assess(row)

    assert assessment.record_state == "quarantined"
    assert "FIGHT_ID_REQUIRED" in assessment.hard_failure_codes
    assert "IDENTITY_STATUS_VALID" in assessment.hard_failure_codes
    assert assessment.grain_key.startswith("legacy:")
    assert assessment.source_key["fight_id"] is None


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"red_fighter_sig_str": "6/8"}, "RATIO_SYNTAX_VALID"),
        ({"red_fighter_sig_str": "six of eight"}, "RATIO_SYNTAX_VALID"),
        ({"red_fighter_sig_str": "6 of"}, "RATIO_SYNTAX_VALID"),
        ({"red_fighter_KD": "abc"}, "COUNT_INTEGER_VALID"),
        ({"red_fighter_ctrl": "12:99"}, "CONTROL_TIME_VALID"),
        ({"red_fighter_ctrl": "abc"}, "CONTROL_TIME_VALID"),
        ({"time": "5:99"}, "ELAPSED_TIME_VALID"),
        ({"round": "abc"}, "FINISH_ROUND_VALID"),
        ({"red_fighter_sig_str_pct": "abc"}, "PERCENTAGE_PARSEABLE"),
    ],
)
def test_malformed_values_quarantine_without_clipping(
    overrides: dict[str, Any], expected_code: str
) -> None:
    row = make_row(**overrides)
    result = validate_fight_totals(frame(row))

    assessment = result.assessments[0]
    assert assessment.record_state == "quarantined"
    assert expected_code in assessment.hard_failure_codes
    assert result.trusted_all_bouts.empty
    quarantine = result.quarantine_records[0]
    observed = json.loads(quarantine.observed_json)
    for key, value in overrides.items():
        assert observed[key] == value
    assert assessment.propagation_target == PROPAGATION_TARGET_FIGHT_TOTAL
    assert assessment.propagation_targets == PROPAGATION_TARGETS_FIGHT_TOTAL
    assert "dependent_round_sets" not in assessment.propagation_targets


def test_malformed_ratio_keeps_dependent_checks_not_checked_with_reasons() -> None:
    row = make_row(red_fighter_sig_str="6/8")
    assessment = assess(row)
    checks = check_map(assessment)

    for code in (
        "VALUE_NON_NEGATIVE",
        "LANDED_LE_ATTEMPTED",
        "SIG_STR_TARGET_RECONCILIATION",
        "SIG_STR_POSITION_RECONCILIATION",
        "PERCENTAGE_MATCHES_COUNTS",
    ):
        assert checks[code].check_result == "not_checked"
        assert checks[code].reason == "evidence_unavailable"
    assert checks["RATIO_SYNTAX_VALID"].check_result == "fail"
    assert checks["RATIO_SYNTAX_VALID"].severity == "hard"
    assert checks["RATIO_SYNTAX_VALID"].observed_values == {
        "red_fighter_sig_str": "6/8"
    }
    # The raw observation stays exactly as supplied in quarantine evidence.
    assert assessment.observed_values["red_fighter_sig_str"] == "6/8"


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"red_fighter_sig_str": "11 of 10"}, "LANDED_LE_ATTEMPTED"),
        ({"red_fighter_sig_str_head": "7 of 5"}, "LANDED_LE_ATTEMPTED"),
        ({"red_fighter_KD": "-1"}, "VALUE_NON_NEGATIVE"),
        ({"red_fighter_sig_str": "-1 of 5"}, "VALUE_NON_NEGATIVE"),
        ({"red_fighter_sig_str_pct": "-5"}, "PERCENTAGE_IN_RANGE"),
        ({"red_fighter_sig_str_pct": "-5"}, "VALUE_NON_NEGATIVE"),
        ({"red_fighter_sig_str_pct": "150"}, "PERCENTAGE_IN_RANGE"),
        ({"red_fighter_sig_str_pct": "51"}, "PERCENTAGE_MATCHES_COUNTS"),
        ({"red_fighter_KD": "1.5"}, "COUNT_INTEGER_VALID"),
        ({"red_fighter_sub_att": "-2"}, "VALUE_NON_NEGATIVE"),
        ({"red_fighter_rev": "2.0"}, "COUNT_INTEGER_VALID"),
    ],
)
def test_impossible_counts_and_percentage_range_fail_hard(
    overrides: dict[str, Any], expected_code: str
) -> None:
    assessment = assess(make_row(**overrides))

    assert assessment.record_state == "quarantined"
    assert expected_code in assessment.hard_failure_codes
    assert assessment.propagation_target == PROPAGATION_TARGET_FIGHT_TOTAL


def test_percentage_recomputation_uses_floor_source_rule() -> None:
    valid_floor = make_row(
        red_fighter_sig_str="5 of 8",
        red_fighter_sig_str_pct="62",
        red_fighter_total_str="5 of 8",
        red_fighter_sig_str_head="5 of 8",
        red_fighter_sig_str_body="0 of 0",
        red_fighter_sig_str_leg="0 of 0",
        red_fighter_sig_str_head_pct="100",
        red_fighter_sig_str_body_pct="0",
        red_fighter_sig_str_leg_pct="0",
        red_fighter_sig_str_distance="5 of 8",
        red_fighter_sig_str_clinch="0 of 0",
        red_fighter_sig_str_ground="0 of 0",
        red_fighter_sig_str_distance_pct="100",
        red_fighter_sig_str_clinch_pct="0",
        red_fighter_sig_str_ground_pct="0",
    )
    valid_assessment = assess(valid_floor)
    assert valid_assessment.record_state == "valid"
    assert check_map(valid_assessment)["PERCENTAGE_MATCHES_COUNTS"].check_result == "pass"

    rounded_up = dict(valid_floor)
    rounded_up["red_fighter_sig_str_pct"] = "63"
    rounded_assessment = assess(rounded_up)
    assert rounded_assessment.record_state == "quarantined"
    assert "PERCENTAGE_MATCHES_COUNTS" in rounded_assessment.hard_failure_codes
    recomputation = check_map(rounded_assessment)["PERCENTAGE_MATCHES_COUNTS"]
    assert recomputation.observed_values["red_fighter_sig_str_pct"]["expected"] == 62


def test_source_exception_above_floor_is_quarantined() -> None:
    row = make_row(
        red_fighter_sig_str="122 of 249",
        red_fighter_sig_str_pct="49",
        red_fighter_total_str="122 of 249",
        red_fighter_sig_str_head="122 of 249",
        red_fighter_sig_str_body="0 of 0",
        red_fighter_sig_str_leg="0 of 0",
        red_fighter_sig_str_head_pct="100",
        red_fighter_sig_str_body_pct="0",
        red_fighter_sig_str_leg_pct="0",
        red_fighter_sig_str_distance="122 of 249",
        red_fighter_sig_str_clinch="0 of 0",
        red_fighter_sig_str_ground="0 of 0",
        red_fighter_sig_str_distance_pct="100",
        red_fighter_sig_str_clinch_pct="0",
        red_fighter_sig_str_ground_pct="0",
        red_fighter_ctrl="0:30",
    )
    assessment = assess(row)

    assert assessment.record_state == "quarantined"
    assert "PERCENTAGE_MATCHES_COUNTS" in assessment.hard_failure_codes
    observed = check_map(assessment)["PERCENTAGE_MATCHES_COUNTS"].observed_values
    assert observed["red_fighter_sig_str_pct"] == {
        "observed": "49",
        "expected": 48,
        "landed": 122,
        "attempted": 249,
    }


def test_breakdown_decomposition_mismatches_fail_hard() -> None:
    target_bad = make_row(
        red_fighter_sig_str_head="7 of 10",
        red_fighter_sig_str_body="2 of 4",
        red_fighter_sig_str_leg="2 of 6",
        red_fighter_sig_str_head_pct="70",
        red_fighter_sig_str_body_pct="20",
        red_fighter_sig_str_leg_pct="20",
    )
    target_assessment = assess(target_bad)
    assert target_assessment.record_state == "quarantined"
    assert "SIG_STR_TARGET_RECONCILIATION" in target_assessment.hard_failure_codes
    assert "SIG_STR_POSITION_RECONCILIATION" not in target_assessment.hard_failure_codes

    position_bad = make_row(
        red_fighter_sig_str_distance="6 of 10",
        red_fighter_sig_str_clinch="3 of 5",
        red_fighter_sig_str_ground="2 of 5",
        red_fighter_sig_str_distance_pct="60",
        red_fighter_sig_str_clinch_pct="30",
        red_fighter_sig_str_ground_pct="20",
    )
    position_assessment = assess(position_bad)
    assert position_assessment.record_state == "quarantined"
    assert "SIG_STR_POSITION_RECONCILIATION" in position_assessment.hard_failure_codes
    assert (
        "SIG_STR_TARGET_RECONCILIATION"
        not in position_assessment.hard_failure_codes
    )


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"red_fighter_ctrl": "20:00"}, "CONTROL_TIME_WITHIN_DURATION"),
        ({"time": "5:01"}, "ELAPSED_TIME_WITHIN_ROUND"),
        (
            {"round": "4", "time": "5:00"},
            "ROUND_WITHIN_SCHEDULE",
        ),
        ({"round": "0"}, "FINISH_ROUND_VALID"),
    ],
)
def test_control_elapsed_and_schedule_bounds_fail_hard(
    overrides: dict[str, Any], expected_code: str
) -> None:
    assessment = assess(make_row(**overrides))

    assert assessment.record_state == "quarantined"
    assert expected_code in assessment.hard_failure_codes


@pytest.mark.parametrize(
    ("overrides", "expected_failed", "expected_not_checked"),
    [
        (
            {
                "fight_outcome": "red_win",
                "red_fighter_result": "L",
                "blue_fighter_result": "W",
            },
            "FIGHT_OUTCOME_CONSISTENT",
            None,
        ),
        (
            {"fight_outcome": "decision"},
            "FIGHT_OUTCOME_SUPPORTED",
            "FIGHT_OUTCOME_CONSISTENT",
        ),
        (
            {
                "red_fighter_result": "W",
                "blue_fighter_result": "W",
            },
            "RESULT_MARKER_SUPPORTED",
            "FIGHT_OUTCOME_CONSISTENT",
        ),
        (
            {
                "red_fighter_result": "XYZ",
                "blue_fighter_result": "L",
            },
            "RESULT_MARKER_SUPPORTED",
            "FIGHT_OUTCOME_CONSISTENT",
        ),
        (
            {
                "red_fighter_result": None,
                "blue_fighter_result": "L",
            },
            "RESULT_MARKER_SUPPORTED",
            "FIGHT_OUTCOME_CONSISTENT",
        ),
    ],
)
def test_conflicting_or_unsupported_outcomes_quarantine(
    overrides: dict[str, Any],
    expected_failed: str,
    expected_not_checked: str | None,
) -> None:
    result = validate_fight_totals(frame(make_row(**overrides)))
    assessment = result.assessments[0]

    assert assessment.record_state == "quarantined"
    assert expected_failed in assessment.hard_failure_codes
    checks = check_map(assessment)
    if expected_not_checked is not None:
        assert checks[expected_not_checked].check_result == "not_checked"
        assert checks[expected_not_checked].reason == "evidence_unavailable"
    assert assessment.propagation_target == PROPAGATION_TARGET_IDENTITY
    assert "dependent_round_sets" in assessment.propagation_targets
    assert result.trusted_all_bouts.empty
    quarantine = result.quarantine_records[0]
    observed = json.loads(quarantine.observed_json)
    for key in overrides:
        assert key in observed


@pytest.mark.parametrize(
    "time_format",
    [None, "No Time Limit", "Unknown format", "3 Rnd (5-5-x)"],
)
def test_unavailable_schedule_warns_with_not_checked_reasons(
    time_format: str | None,
) -> None:
    row = make_row(time_format=time_format)
    result = validate_fight_totals(frame(row))
    assessment = result.assessments[0]

    assert assessment.record_state == "warning"
    assert assessment.hard_failure_codes == ()
    assert assessment.propagation_target is None
    assert result.counts["trusted_count"] == 1
    assert result.counts["warning_count"] == 1
    assert result.quarantined.empty

    checks = check_map(assessment)
    for code in (
        "SCHEDULED_ROUNDS_AVAILABLE",
        "ROUND_WITHIN_SCHEDULE",
        "ELAPSED_TIME_WITHIN_ROUND",
        "CONTROL_TIME_WITHIN_DURATION",
        "DECISION_FINISH_ROUND",
    ):
        assert checks[code].check_result == "not_checked"
        assert checks[code].reason == "evidence_unavailable"
        assert checks[code].severity in SEVERITIES
    assert checks["FINISH_ROUND_VALID"].check_result == "pass"
    assert checks["ELAPSED_TIME_VALID"].check_result == "pass"


@pytest.mark.parametrize(
    ("overrides", "expected_state", "expected_decision_result"),
    [
        (
            {"time_format": "3 Rnd + OT (5-5-5-5)", "round": "3"},
            "valid",
            "pass",
        ),
        (
            {
                "time_format": "1 Rnd + OT (12-3)",
                "round": "2",
                "time": "3:00",
                "method": "Decision - Split",
            },
            "warning",
            "fail",
        ),
        (
            {"time_format": "5 Rnd (5-5-5-5-5)", "round": "3"},
            "warning",
            "fail",
        ),
        (
            {"time_format": "5 Rnd (5-5-5-5-5)", "round": "5"},
            "valid",
            "pass",
        ),
        (
            {
                "time_format": "1 Rnd (20)",
                "round": "1",
                "time": "12:00",
                "method": "KO/TKO",
            },
            "valid",
            "not_checked",
        ),
    ],
)
def test_schedule_overtime_and_decision_finish_round_rules(
    overrides: dict[str, Any],
    expected_state: str,
    expected_decision_result: str,
) -> None:
    assessment = assess(make_row(**overrides))
    checks = check_map(assessment)

    assert assessment.record_state == expected_state
    assert checks["ROUND_WITHIN_SCHEDULE"].check_result == "pass"
    if overrides.get("method") == "KO/TKO":
        assert checks["DECISION_FINISH_ROUND"].check_result == "not_checked"
        assert checks["DECISION_FINISH_ROUND"].reason == "not_applicable"
    else:
        assert (
            checks["DECISION_FINISH_ROUND"].check_result
            == expected_decision_result
        )
    if expected_decision_result == "fail":
        assert "DECISION_FINISH_ROUND" in assessment.warning_failure_codes
        assert assessment.hard_failure_codes == ()
        assert assessment.record_state == "warning"


@pytest.mark.parametrize(
    ("overrides", "expected_compat_result"),
    [
        ({"method": "KO/TKO", "fight_outcome": "draw", "red_fighter_result": "D", "blue_fighter_result": "D"}, "fail"),
        ({"method": "Could Not Continue", "fight_outcome": "red_win", "red_fighter_result": "W", "blue_fighter_result": "L"}, "fail"),
        ({"method": "Could Not Continue", "fight_outcome": "no_contest", "red_fighter_result": "NC", "blue_fighter_result": "NC"}, "pass"),
        ({"method": "Decision - Split", "fight_outcome": "draw", "red_fighter_result": "D", "blue_fighter_result": "D"}, "pass"),
    ],
)
def test_method_outcome_compatibility_warns_without_quarantine(
    overrides: dict[str, Any], expected_compat_result: str
) -> None:
    assessment = assess(make_row(**overrides))
    checks = check_map(assessment)

    assert checks["METHOD_OUTCOME_CONSISTENT"].check_result == expected_compat_result
    if expected_compat_result == "fail":
        assert assessment.record_state == "warning"
        assert "METHOD_OUTCOME_CONSISTENT" in assessment.warning_failure_codes
    else:
        assert assessment.record_state in {"valid", "warning"}
        assert "METHOD_OUTCOME_CONSISTENT" not in assessment.failed_check_codes
    assert assessment.hard_failure_codes == ()


def test_missing_method_is_warning_and_not_quarantined() -> None:
    result = validate_fight_totals(frame(make_row(method=None)))
    assessment = result.assessments[0]

    assert assessment.record_state == "warning"
    assert assessment.hard_failure_codes == ()
    checks = check_map(assessment)
    assert checks["METHOD_PRESENT"].check_result == "fail"
    assert checks["METHOD_PRESENT"].severity == "warning"
    assert checks["METHOD_OUTCOME_CONSISTENT"].check_result == "not_checked"
    assert checks["METHOD_OUTCOME_CONSISTENT"].reason == "evidence_unavailable"
    assert checks["DECISION_FINISH_ROUND"].check_result == "not_checked"
    assert checks["DECISION_FINISH_ROUND"].reason == "evidence_unavailable"
    assert result.counts["trusted_count"] == 1
    assert result.counts["warning_count"] == 1
    assert result.quarantined.empty


@pytest.mark.parametrize(
    ("overrides", "missing_fields"),
    [
        (
            {"red_fighter_ctrl": "--", "blue_fighter_ctrl": "--"},
            {"red_fighter_ctrl": "--", "blue_fighter_ctrl": "--"},
        ),
        (
            {"blue_fighter_sig_str": "---"},
            {"blue_fighter_sig_str": "---"},
        ),
        (
            {"red_fighter_sig_str_pct": "---"},
            {"red_fighter_sig_str_pct": "---"},
        ),
        (
            {"red_fighter_KD": "---"},
            {"red_fighter_KD": "---"},
        ),
    ],
)
def test_metric_placeholders_warn_without_imputation(
    overrides: dict[str, Any], missing_fields: dict[str, Any]
) -> None:
    result = validate_fight_totals(frame(make_row(**overrides)))
    assessment = result.assessments[0]

    assert assessment.record_state == "warning"
    assert assessment.hard_failure_codes == ()
    assert assessment.record_state != "not_checked"
    assert result.counts["trusted_count"] == 1
    assert result.counts["quarantined_count"] == 0
    checks = check_map(assessment)
    metric_present = checks["FIGHT_TOTAL_METRIC_PRESENT"]
    assert metric_present.check_result == "fail"
    assert metric_present.severity == "warning"
    for field_name, expected_value in missing_fields.items():
        assert metric_present.observed_values["missing_fields"][field_name] == (
            expected_value
        )
        assert (
            result.trusted_all_bouts.loc[0, field_name] == expected_value
        )
    assert assessment.not_checked_codes
    for code in assessment.not_checked_codes:
        check = checks[code]
        assert check.reason in NOT_CHECKED_REASONS


def test_control_time_placeholder_marks_dependent_checks_not_checked() -> None:
    assessment = assess(
        make_row(red_fighter_ctrl="--", blue_fighter_ctrl="--")
    )
    checks = check_map(assessment)

    assert assessment.record_state == "warning"
    for code in (
        "CONTROL_TIME_VALID",
        "CONTROL_TIME_WITHIN_DURATION",
        "VALUE_NON_NEGATIVE",
    ):
        assert checks[code].check_result == "not_checked"
        assert checks[code].reason == "evidence_unavailable"


def test_duplicate_identical_stable_ids_coalesce_and_keep_raw_evidence() -> None:
    row = make_row()
    result = validate_fight_totals(frame(row, dict(row)))

    assert result.counts["raw_count"] == 2
    assert result.counts["annotated_count"] == 1
    assert result.counts["trusted_count"] == 1
    assert result.counts["valid_count"] == 1
    assert result.counts["coalesced_identical_duplicates"] == 1
    assert result.counts["quarantined_count"] == 0
    assert len(result.raw) == 2
    assert len(result.trusted_all_bouts) == 1
    assert result.trusted_all_bouts.iloc[0]["record_state"] == "valid"
    assessment = result.assessments[0]
    assert "FIGHT_ID_CONFLICT" not in assessment.failed_check_codes
    assert check_map(assessment)["FIGHT_ID_CONFLICT"].check_result == "pass"
    assert result.quarantine_records == ()


def test_conflicting_duplicate_stable_ids_quarantine_every_version() -> None:
    first = make_row(
        fight_id="fight-dupe",
        fight_outcome="red_win",
        red_fighter_result="W",
        blue_fighter_result="L",
        method="Decision - Unanimous",
    )
    second = make_row(
        fight_id="fight-dupe",
        fight_outcome="blue_win",
        red_fighter_result="L",
        blue_fighter_result="W",
        method="KO/TKO",
        round="2",
        time="3:00",
    )
    result = validate_fight_totals(frame(first, second))

    assert result.counts["raw_count"] == 2
    assert result.counts["annotated_count"] == 2
    assert result.counts["trusted_count"] == 0
    assert result.counts["quarantined_count"] == 2
    assert result.counts["quarantine_record_count"] == 2
    assert result.trusted_all_bouts.empty
    assert len(result.quarantined) == 2
    assert len(result.quarantine_records) == 2

    for assessment in result.assessments:
        assert assessment.record_state == "quarantined"
        assert "FIGHT_ID_CONFLICT" in assessment.hard_failure_codes
        assert assessment.propagation_target == PROPAGATION_TARGET_IDENTITY
        assert assessment.grain_key == "fight-dupe"
    for record in result.quarantine_records:
        assert record.record_key == "fight-dupe"
        assert record.check_code == "FIGHT_ID_CONFLICT"
        assert record.severity == "hard"
        assert record.check_result == "fail"
        assert record.propagation_target == PROPAGATION_TARGET_IDENTITY
    assert {
        json.loads(record.observed_json)["fight_outcome"]
        for record in result.quarantine_records
    } == {"red_win", "blue_win"}
    assert {
        json.loads(record.observed_json)["method"]
        for record in result.quarantine_records
    } == {"Decision - Unanimous", "KO/TKO"}


def test_conflicting_metric_duplicate_stable_ids_quarantine_every_version() -> None:
    first = make_row(fight_id="fight-dupe")
    second = make_row(fight_id="fight-dupe", red_fighter_KD="2")
    result = validate_fight_totals(frame(first, second))

    assert result.counts["trusted_count"] == 0
    assert result.counts["quarantined_count"] == 2
    for assessment in result.assessments:
        assert assessment.record_state == "quarantined"
        assert "FIGHT_ID_CONFLICT" in assessment.hard_failure_codes


def test_round_status_and_missing_round_table_integration() -> None:
    reconciled = assess(make_row(round_reconciliation_status="reconciled"))
    assert reconciled.round_reconciliation_status == "reconciled"
    assert reconciled.record_state == "valid"
    assert check_map(reconciled)["ROUND_RECONCILIATION_STATUS_VALID"].check_result == "pass"

    not_checked_status = assess(
        make_row(round_reconciliation_status="reconciled_with_not_checked")
    )
    assert (
        not_checked_status.round_reconciliation_status
        == "reconciled_with_not_checked"
    )
    assert not_checked_status.record_state in RECORD_STATES

    invalid_status = assess(make_row(round_reconciliation_status="great"))
    assert invalid_status.record_state == "quarantined"
    assert "ROUND_RECONCILIATION_STATUS_VALID" in invalid_status.hard_failure_codes
    assert invalid_status.round_reconciliation_status in ROUND_RECONCILIATION_STATUSES
    assert invalid_status.round_reconciliation_status == "unavailable"

    missing_table = assess(make_row(round_table_available=False))
    assert missing_table.record_state == "warning"
    assert missing_table.round_reconciliation_status == "unavailable"
    assert "ROUND_TABLE_MISSING" in missing_table.warning_failure_codes
    assert check_map(missing_table)["ROUND_TABLE_MISSING"].severity == "warning"

    explicit_unavailable = assess(
        make_row(round_reconciliation_status="unavailable")
    )
    assert explicit_unavailable.record_state == "warning"
    assert "ROUND_TABLE_MISSING" in explicit_unavailable.warning_failure_codes

    explicit_unavailable_with_flag = assess(
        make_row(
            round_reconciliation_status="unavailable",
            round_table_available=True,
        )
    )
    assert explicit_unavailable_with_flag.record_state == "warning"
    assert "ROUND_TABLE_MISSING" in explicit_unavailable_with_flag.warning_failure_codes

    available = assess(
        make_row(
            round_table_available=True,
            round_reconciliation_status="reconciled",
        )
    )
    assert available.record_state == "valid"
    assert "ROUND_TABLE_MISSING" not in available.failed_check_codes


def test_quarantine_record_structure_and_flattening() -> None:
    row = make_row(event_id=None, red_fighter_KD="-1")
    result = validate_fight_totals(frame(row))

    assert len(result.quarantine_records) == 2
    assert {record.check_code for record in result.quarantine_records} == {
        "EVENT_ID_REQUIRED",
        "VALUE_NON_NEGATIVE",
    }
    for record in result.quarantine_records:
        assert isinstance(record, QuarantineRecord)
        assert record.record_type == "fight_total"
        assert record.record_key == "fight-001"
        assert record.check_result == "fail"
        assert record.severity == "hard"
        assert record.propagation_target == PROPAGATION_TARGET_IDENTITY
        assert record.fight_id == "fight-001"
        assert record.event_id == ""
        assert record.red_fighter_id == "red-001"
        assert record.blue_fighter_id == "blue-001"
        assert record.source_provider == "ufcstats"
        assert record.fight_url == row["fight_url"]
        assert record.event_url == row["event_url"]
        assert record.red_fighter_url == row["red_fighter_url"]
        assert record.blue_fighter_url == row["blue_fighter_url"]
        assert record.red_corner == "red"
        assert record.blue_corner == "blue"
        observed = json.loads(record.observed_json)
        assert observed["event_id"] is None
        assert observed["red_fighter_KD"] == "-1"
        assert observed["red_fighter_sig_str"] == "10 of 20"
        assert list(record.to_row().keys()) == list(QUARANTINE_COLUMNS)
        assert check_severity(record.check_code) == Severity.HARD

    quarantine_frame = quarantine_records_to_frame(
        result.quarantine_records
    )
    assert quarantine_frame.columns.tolist() == list(QUARANTINE_COLUMNS)
    assert len(quarantine_frame) == 2
    assert set(quarantine_frame["record_key"]) == {"fight-001"}
    assert set(quarantine_frame["severity"]) == {"hard"}
    assert set(quarantine_frame["check_code"]) == {
        "EVENT_ID_REQUIRED",
        "VALUE_NON_NEGATIVE",
    }

    assessment = result.assessments[0]
    checks_frame = checks_to_frame(assessment.checks)
    assert checks_frame.columns.tolist() == [
        "check_code",
        "check_result",
        "severity",
        "reason",
        "observed_values",
        "message",
    ]
    assert len(checks_frame) == len(assessment.checks)


def test_metric_only_hard_failure_propagation_target_excludes_round_sets() -> None:
    result = validate_fight_totals(frame(make_row(red_fighter_KD="-1")))
    record = result.quarantine_records[0]
    assessment = result.assessments[0]

    assert record.propagation_target == PROPAGATION_TARGET_FIGHT_TOTAL
    assert assessment.propagation_targets == PROPAGATION_TARGETS_FIGHT_TOTAL
    assert "dependent_round_sets" not in assessment.propagation_targets
    assert "certified_per_round" not in assessment.propagation_targets


def test_validate_fight_total_single_record_matches_batch() -> None:
    row = make_row(red_fighter_KD="-1")
    single = validate_fight_total(row)
    batch = validate_fight_totals(frame(row)).assessments[0]

    assert single.record_state == batch.record_state == "quarantined"
    assert single.failed_check_codes == batch.failed_check_codes
    assert single.hard_failure_codes == batch.hard_failure_codes
    assert single.propagation_target == batch.propagation_target
    assert single.grain_key == batch.grain_key
    assert [c.check_code for c in single.checks] == [
        c.check_code for c in batch.checks
    ]


def test_empty_input_returns_empty_outputs() -> None:
    empty = pd.DataFrame(columns=list(make_row().keys()))
    result = validate_fight_totals(empty)

    assert result.counts == {
        "raw_count": 0,
        "annotated_count": 0,
        "trusted_count": 0,
        "valid_count": 0,
        "warning_count": 0,
        "quarantined_count": 0,
        "coalesced_identical_duplicates": 0,
        "quarantine_record_count": 0,
    }
    assert result.assessments == ()
    assert result.quarantine_records == ()
    assert result.trusted_all_bouts.empty
    assert result.quarantined.empty
    for column in QUALITY_COLUMNS:
        assert column in result.annotated.columns
        assert column in result.trusted_all_bouts.columns
    assert quarantine_records_to_frame([]).empty
    assert checks_to_frame([]).empty


def test_invariant_checks_hold_across_mixed_fixture_frame() -> None:
    rows = [
        make_row(fight_id="valid-1"),
        make_row(
            fight_id=None,
            event_id=None,
            red_fighter_id=None,
            blue_fighter_id=None,
            identity_status="legacy_fallback",
        ),
        make_row(fight_id="warning-schedule", time_format=None),
        make_row(
            fight_id="warning-placeholder",
            red_fighter_ctrl="--",
            blue_fighter_ctrl="--",
        ),
        make_row(fight_id="quarantine-ratio", red_fighter_sig_str="6/8"),
        make_row(fight_id="quarantine-outcome", fight_outcome="red_win", red_fighter_result="L", blue_fighter_result="W"),
        make_row(fight_id="quarantine-id", event_id=None),
        make_row(fight_id="quarantine-dup", red_fighter_KD="1"),
        make_row(fight_id="quarantine-dup", red_fighter_KD="2"),
        make_row(fight_id="same-1"),
        make_row(fight_id="same-1"),
    ]
    frame_input = frame(*rows)
    result = validate_fight_totals(frame_input)

    counts = result.counts
    assert counts["raw_count"] == len(rows)
    assert counts["annotated_count"] == counts["raw_count"] - counts[
        "coalesced_identical_duplicates"
    ]
    assert counts["trusted_count"] == counts["valid_count"] + counts["warning_count"]
    assert counts["annotated_count"] == counts["trusted_count"] + counts[
        "quarantined_count"
    ]
    assert counts["quarantine_record_count"] == len(result.quarantine_records)
    assert counts["quarantine_record_count"] >= counts["quarantined_count"]
    assert result.counts["coalesced_identical_duplicates"] == 1

    for assessment in result.assessments:
        assert assessment.record_state in RECORD_STATES
        assert assessment.record_state != "not_checked"
        assert assessment.round_reconciliation_status in (
            ROUND_RECONCILIATION_STATUSES
        )
        codes = [check.check_code for check in assessment.checks]
        assert len(codes) == len(set(codes))
        for check in assessment.checks:
            assert check.check_code in CHECK_SEVERITIES
            assert check.severity == CHECK_SEVERITIES[check.check_code]
            assert check.severity in SEVERITIES
            assert check.check_result in CHECK_RESULTS
            if check.check_result == "not_checked":
                assert check.reason in NOT_CHECKED_REASONS
            else:
                assert check.reason is None
        failed = tuple(
            check.check_code
            for check in assessment.checks
            if check.check_result == "fail"
        )
        hard = tuple(
            check.check_code
            for check in assessment.checks
            if check.check_result == "fail" and check.severity == "hard"
        )
        warning_fail = tuple(
            check.check_code
            for check in assessment.checks
            if check.check_result == "fail" and check.severity == "warning"
        )
        material_not_checked = any(
            check.check_result == "not_checked"
            and check.reason != "not_applicable"
            for check in assessment.checks
        )
        assert assessment.failed_check_codes == failed
        assert assessment.hard_failure_codes == hard
        assert assessment.warning_failure_codes == warning_fail
        if assessment.record_state == "valid":
            assert not failed
            assert not material_not_checked
            assert assessment.propagation_target is None
            assert assessment.propagation_targets == ()
        elif assessment.record_state == "warning":
            assert not hard
            assert bool(warning_fail) or material_not_checked
            assert assessment.propagation_target is None
            assert assessment.propagation_targets == ()
        else:
            assert hard
            assert assessment.propagation_target in (
                PROPAGATION_TARGET_FIGHT_TOTAL,
                PROPAGATION_TARGET_IDENTITY,
            )
            assert assessment.propagation_targets
            if set(hard) & IDENTITY_OR_OUTCOME_CODES:
                assert assessment.propagation_target == PROPAGATION_TARGET_IDENTITY
                assert "dependent_round_sets" in assessment.propagation_targets
            else:
                assert assessment.propagation_target == PROPAGATION_TARGET_FIGHT_TOTAL
                assert "dependent_round_sets" not in assessment.propagation_targets

    trusted_states = set(result.trusted_all_bouts["record_state"])
    assert trusted_states <= {"valid", "warning"}
    assert "quarantined" not in trusted_states
    assert set(result.quarantined["record_state"]) <= {"quarantined"}
    assert len(result.annotated) == len(result.assessments)


def test_tracked_legacy_rows_smoke_without_identity_columns() -> None:
    raw = pd.read_csv(
        PROJECT_ROOT / "data/stats/stats_raw.csv", sep=";", dtype=str
    ).head(25)
    raw["identity_status"] = "legacy_fallback"
    snapshot = raw.copy(deep=True)

    result = validate_fight_totals(raw)

    assert result.counts["raw_count"] == 25
    assert result.counts["trusted_count"] == 25
    assert result.counts["quarantined_count"] == 0
    assert set(result.trusted_all_bouts["fight_outcome"]) <= set(
        CANONICAL_OUTCOMES
    )
    # Raw evidence is untouched and placeholders survive in trusted output.
    pd.testing.assert_frame_equal(result.raw[snapshot.columns], snapshot)
    for column in ("red_fighter_sig_str", "blue_fighter_sig_str"):
        assert (
            result.trusted_all_bouts[column].tolist()
            == raw[column].tolist()
        )
    for assessment in result.assessments:
        assert assessment.record_state in {"valid", "warning"}
        for check in assessment.checks:
            assert check.check_code in CHECK_SEVERITIES


@pytest.mark.parametrize(
    ("status", "expected_code", "expected_bucket"),
    [
        ("incomplete", "ROUND_SET_INCOMPLETE", "warning"),
        ("invalid", "ROUND_SET_INVALID", "warning"),
        ("unavailable", "ROUND_TABLE_MISSING", "warning"),
        (
            "reconciled_with_not_checked",
            "ROUND_RECONCILIATION_NOT_CHECKED",
            "not_checked",
        ),
    ],
)
def test_explicit_round_status_propagates_warning_state(
    status: str, expected_code: str, expected_bucket: str
) -> None:
    assessment = assess(make_row(round_reconciliation_status=status))

    assert assessment.round_reconciliation_status == status
    assert assessment.record_state == "warning"
    assert assessment.hard_failure_codes == ()
    assert assessment.warning_failure_codes or assessment.not_checked_codes
    assert assessment.propagation_target is None
    checks = check_map(assessment)
    if expected_bucket == "warning":
        assert expected_code in assessment.warning_failure_codes
        assert checks[expected_code].check_result == "fail"
    else:
        assert expected_code in assessment.not_checked_codes
        assert checks[expected_code].check_result == "not_checked"
        assert checks[expected_code].reason == "evidence_unavailable"


def test_explicit_round_status_mismatch_quarantines_fight_total_symmetrically() -> None:
    assessment = assess(make_row(round_reconciliation_status="mismatch"))

    assert assessment.round_reconciliation_status == "mismatch"
    assert assessment.record_state == "quarantined"
    assert "ROUND_TOTAL_RECONCILIATION" in assessment.hard_failure_codes
    check = check_map(assessment)["ROUND_TOTAL_RECONCILIATION"]
    assert check.check_result == "fail"
    assert check.severity == "hard"
    assert assessment.propagation_target == (
        PropagationTarget.FIGHT_TOTAL_AND_ROUND_SET.value
    )
    assert "dependent_round_sets" in assessment.propagation_targets
    assert "certified_per_round" in assessment.propagation_targets


@pytest.mark.parametrize("placeholder", ["nan", "None", "null", "<NA>"])
@pytest.mark.parametrize(
    ("field_name", "expected_code"),
    [
        ("fight_id", "FIGHT_ID_REQUIRED"),
        ("event_id", "EVENT_ID_REQUIRED"),
        ("red_fighter_id", "RED_FIGHTER_ID_REQUIRED"),
        ("blue_fighter_id", "BLUE_FIGHTER_ID_REQUIRED"),
    ],
)
def test_placeholder_string_ids_are_rejected(
    field_name: str, expected_code: str, placeholder: str
) -> None:
    assessment = assess(make_row(**{field_name: placeholder}))

    assert assessment.record_state == "quarantined"
    assert expected_code in assessment.hard_failure_codes
    assert assessment.identity_status == "invalid"


def test_quarantine_record_preserves_explicit_contract_provenance() -> None:
    row = make_row(
        red_fighter_KD="-1",
        source_provider="ufcstats",
        red_corner="red",
        blue_corner="blue",
        fight_url="http://ufcstats.com/fight-details/explicit",
        event_url="http://ufcstats.com/event-details/explicit",
        red_fighter_url="http://ufcstats.com/fighter-details/explicit-red",
        blue_fighter_url="http://ufcstats.com/fighter-details/explicit-blue",
    )
    result = validate_fight_totals(frame(row))

    assert len(result.quarantine_records) == 1
    record = result.quarantine_records[0]
    assert record.to_row()["record_type"] == "fight_total"
    assert record.to_row()["record_key"] == "fight-001"
    assert record.to_row()["fight_id"] == "fight-001"
    assert record.to_row()["event_id"] == "event-001"
    assert record.to_row()["red_fighter_id"] == "red-001"
    assert record.to_row()["blue_fighter_id"] == "blue-001"
    assert record.to_row()["source_provider"] == "ufcstats"
    assert record.to_row()["red_corner"] == "red"
    assert record.to_row()["blue_corner"] == "blue"
    assert record.to_row()["fight_url"].endswith("/explicit")
    assert record.to_row()["event_url"].endswith("/explicit")
    assert record.to_row()["red_fighter_url"].endswith("/explicit-red")
    assert record.to_row()["blue_fighter_url"].endswith("/explicit-blue")
    assert record.to_row()["check_code"] == "VALUE_NON_NEGATIVE"
    assert record.to_row()["severity"] == "hard"
    assert record.to_row()["check_result"] == "fail"


def test_cross_module_contract_alignment_for_serialization_states_and_quarantine() -> None:
    rows = [
        make_row(fight_id="valid-1"),
        make_row(
            fight_id=None,
            identity_status="legacy_fallback",
            event_id=None,
            red_fighter_id=None,
            blue_fighter_id=None,
        ),
        make_row(fight_id="warn-schedule", time_format=None),
        make_row(
            fight_id="warn-placeholder",
            red_fighter_ctrl="--",
            blue_fighter_ctrl="--",
        ),
        make_row(
            fight_id="warn-method",
            method="KO/TKO",
            fight_outcome="draw",
            red_fighter_result="D",
            blue_fighter_result="D",
        ),
        make_row(fight_id="mismatch", round_reconciliation_status="mismatch"),
        make_row(fight_id="incomplete", round_reconciliation_status="incomplete"),
        make_row(fight_id="invalid-round", round_reconciliation_status="invalid"),
        make_row(fight_id="unavailable", round_reconciliation_status="unavailable"),
        make_row(
            fight_id="not-checked",
            round_reconciliation_status="reconciled_with_not_checked",
        ),
        make_row(
            fight_id="hard-metric",
            red_fighter_sig_str="99 of 12",
            red_fighter_sig_str_pct="150",
        ),
        make_row(fight_id="nan", red_fighter_id="None"),
    ]
    result = validate_fight_totals(frame(*rows))

    assert result.counts["trusted_count"] + result.counts["quarantined_count"] == len(
        result.assessments
    )
    valid_targets = {target.value for target in PropagationTarget}
    for assessment in result.assessments:
        assert assessment.identity_status in {"stable", "legacy_fallback", "invalid"}
        assert assessment.record_state in RECORD_STATES
        for check in assessment.checks:
            assert check.check_code in CHECK_DEFINITIONS
            assert check.severity == check_severity(check.check_code).value
        parsed = deserialize_checks(assessment.check_results)
        assert [record.code for record in parsed] == [
            check.check_code for check in assessment.checks
        ]
        assert [record.result for record in parsed] == [
            check.check_result for check in assessment.checks
        ]
        assert [record.severity for record in parsed] == [
            check.severity for check in assessment.checks
        ]
        for parsed_check, check in zip(parsed, assessment.checks):
            if check.check_result == "not_checked":
                assert parsed_check.reason == check.reason
        assert assessment.record_state == aggregate_record_state(parsed).value
        if assessment.record_state == "valid":
            assert all(
                not (
                    check.check_result == "not_checked"
                    and check.reason != "not_applicable"
                )
                for check in assessment.checks
            )
        if assessment.record_state == "warning":
            assert assessment.hard_failure_codes == ()
            assert assessment.warning_failure_codes or any(
                check.check_result == "not_checked"
                and check.reason != "not_applicable"
                for check in assessment.checks
            )
        if assessment.record_state == "quarantined":
            assert assessment.hard_failure_codes
            assert assessment.propagation_target in valid_targets
        elif assessment.propagation_target is not None:
            pytest.fail("non-quarantined assessment must not have propagation target")

    for column in QUALITY_COLUMNS:
        assert column in result.annotated.columns
        assert column in result.trusted_all_bouts.columns
        assert column in result.quarantined.columns
    assert set(result.annotated.columns) == set(result.raw.columns) | set(
        QUALITY_COLUMNS
    )
    for payload in list(result.annotated["check_results"]) + list(
        result.quarantined["check_results"]
    ):
        parsed_payload = deserialize_checks(payload)
        assert parsed_payload
        assert all(isinstance(item, CheckRecord) for item in parsed_payload)

    quarantine_frame = quarantine_records_to_frame(result.quarantine_records)
    assert quarantine_frame.columns.tolist() == list(QUARANTINE_COLUMNS)
    assert not quarantine_frame.empty
    grain_keys = {assessment.grain_key for assessment in result.assessments}
    for record in result.quarantine_records:
        row = record.to_row()
        assert list(row.keys()) == list(QUARANTINE_COLUMNS)
        assert row["record_type"] == "fight_total"
        assert row["record_key"] in grain_keys
        assert row["check_code"] in CHECK_DEFINITIONS
        assert row["severity"] == check_severity(row["check_code"]).value
        assert row["check_result"] == "fail"
        assert row["severity"] == "hard"
        assert json.loads(row["observed"])
    assert set(quarantine_frame["check_code"]) <= set(CHECK_DEFINITIONS)
    assert all(
        check_severity(code).value == "hard"
        for code in quarantine_frame["check_code"]
    )
