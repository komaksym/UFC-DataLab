from __future__ import annotations

from typing import Any

import pytest

from src.data_processing.round_validation import (
    CHECK_FAIL,
    CHECK_NOT_CHECKED,
    CHECK_PASS,
    METHOD_EARLY_FINISH_ALLOWED,
    METHOD_STANDARD_DECISION,
    PCT_STATE_RECOMPUTED,
    PCT_STATE_REPORTED_ZERO,
    PCT_STATE_UNAVAILABLE,
    REASON_EVIDENCE_UNAVAILABLE,
    REASON_NOT_APPLICABLE,
    RECORD_QUARANTINED,
    RECORD_VALID,
    RECORD_WARNING,
    ROUND_CONTROL_TIME_VALID,
    ROUND_COUNT_VALID,
    ROUND_DECISION_FINISH_ROUND,
    ROUND_FIGHT_ID_REQUIRED,
    ROUND_FINISH_WITHIN_SCHEDULE,
    ROUND_KEY_UNIQUE,
    ROUND_NUMBER_VALID,
    ROUND_PAIR_PARSE,
    ROUND_PAIR_RANGE,
    ROUND_PERCENTAGE_VALID,
    ROUND_REQUIRED_FIELDS,
    ROUND_ROW_FIGHT_ID_MATCH,
    ROUND_ROW_MALFORMED,
    ROUND_SEQUENCE_COMPLETE,
    ROUND_SIG_STR_DECOMPOSITION,
    ROUND_TABLE_MISSING,
    SEVERITY_HARD,
    SEVERITY_WARNING,
    STATUS_INCOMPLETE,
    STATUS_INVALID,
    STATUS_RECONCILED,
    STATUS_RECONCILED_WITH_NOT_CHECKED,
    STATUS_UNAVAILABLE,
    Check,
    Percentage,
    RoundSetValidation,
    classify_finish_method,
    derive_scheduled_rounds,
    is_material_not_checked,
    validate_round_set,
)

DEFAULT_RED: dict[str, Any] = {
    "KD": 1,
    "sig_str": "4 of 8",
    "sig_str_pct": 50,
    "total_str": "5 of 10",
    "TD": "1 of 2",
    "TD_pct": 50,
    "sub_att": 0,
    "rev": 0,
    "ctrl": "1:00",
    "sig_str_head": "2 of 4",
    "sig_str_body": "1 of 2",
    "sig_str_leg": "1 of 2",
    "sig_str_distance": "1 of 2",
    "sig_str_clinch": "1 of 2",
    "sig_str_ground": "2 of 4",
}
DEFAULT_BLUE: dict[str, Any] = dict(DEFAULT_RED)


def _corner_fields(corner: str, spec: dict[str, Any] | None) -> dict[str, Any]:
    values = dict(DEFAULT_RED if corner == "red" else DEFAULT_BLUE)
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


def zero_activity(
    *,
    sig_str_pct: object = "---",
    td_pct: object = "---",
) -> dict[str, Any]:
    zeros: dict[str, Any] = {
        "KD": 0,
        "sig_str": "0 of 0",
        "sig_str_pct": sig_str_pct,
        "total_str": "0 of 0",
        "TD": "0 of 0",
        "TD_pct": td_pct,
        "sub_att": 0,
        "rev": 0,
        "ctrl": "0:00",
        "sig_str_head": "0 of 0",
        "sig_str_body": "0 of 0",
        "sig_str_leg": "0 of 0",
        "sig_str_distance": "0 of 0",
        "sig_str_clinch": "0 of 0",
        "sig_str_ground": "0 of 0",
    }
    return zeros


def _check(checks: tuple[Check, ...], code: str) -> Check:
    matched = [check for check in checks if check.code == code]
    assert len(matched) == 1, f"expected one {code} check, got {matched}"
    return matched[0]


def _validate(
    rows: Any,
    **overrides: Any,
) -> RoundSetValidation:
    params: dict[str, Any] = {
        "finish_round": 3,
        "scheduled_rounds": 3,
        "finish_method": "Decision - Unanimous",
    }
    params.update(overrides)
    return validate_round_set("fight-1", rows, **params)


def test_unavailable_when_round_table_is_missing() -> None:
    missing_tables: list[Any] = [None, []]
    for rows in missing_tables:
        result = validate_round_set(
            "fight-1",
            rows,
            finish_round=3,
            scheduled_rounds=3,
            finish_method="Decision - Unanimous",
            source_provenance={"source_url": "https://ufcstats.example/fight-1"},
        )

        assert result.status == STATUS_UNAVAILABLE
        assert result.record_state == RECORD_WARNING
        assert result.validated_rounds == ()
        assert result.raw_rounds == ()
        assert result.quarantine == ()
        assert result.source_provenance == {
            "source_url": "https://ufcstats.example/fight-1"
        }
        assert _check(result.checks, ROUND_FIGHT_ID_REQUIRED).result == CHECK_PASS
        table_check = _check(result.checks, ROUND_TABLE_MISSING)
        assert table_check.result == CHECK_FAIL
        assert table_check.severity == SEVERITY_WARNING
        for code in (
            ROUND_SEQUENCE_COMPLETE,
            ROUND_KEY_UNIQUE,
            ROUND_PAIR_RANGE,
            ROUND_SIG_STR_DECOMPOSITION,
            ROUND_FINISH_WITHIN_SCHEDULE,
            ROUND_DECISION_FINISH_ROUND,
        ):
            check = _check(result.checks, code)
            assert check.result == CHECK_NOT_CHECKED
            assert check.severity == SEVERITY_WARNING
            assert check.reason == REASON_EVIDENCE_UNAVAILABLE
            assert is_material_not_checked(check)


def test_incomplete_when_expected_round_is_missing() -> None:
    rows = make_rounds(2)
    result = validate_round_set(
        "fight-1",
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
        source_provenance={"source_url": "https://ufcstats.example/fight-1"},
    )

    assert result.status == STATUS_INCOMPLETE
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    assert result.raw_rounds == tuple(rows)
    sequence = _check(result.checks, ROUND_SEQUENCE_COMPLETE)
    assert sequence.result == CHECK_FAIL
    assert sequence.severity == SEVERITY_HARD
    assert "missing expected rounds [3]" in (sequence.detail or "")
    assert len(result.quarantine) == 1
    record = result.quarantine[0]
    assert record.record_type == "round_set"
    assert dict(record.grain_key) == {"fight_id": "fight-1"}
    assert record.check_code == ROUND_SEQUENCE_COMPLETE
    assert record.severity == SEVERITY_HARD
    assert record.result == CHECK_FAIL
    assert record.check_result == CHECK_FAIL
    assert dict(record.observed) == {"rounds": rows}
    assert dict(record.source_provenance) == {
        "source_url": "https://ufcstats.example/fight-1"
    }
    assert record.propagation_target == "certified_per_round"


def test_conflicting_duplicate_key_invalidates_and_preserves_every_row() -> None:
    rows = make_rounds(3)
    conflicting = make_round_row(2, red={"KD": 9})
    rows.append(conflicting)

    result = validate_round_set(
        "fight-1",
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    unique = _check(result.checks, ROUND_KEY_UNIQUE)
    assert unique.result == CHECK_FAIL
    assert unique.severity == SEVERITY_HARD
    assert "round 2" in (unique.detail or "")
    assert _check(result.checks, ROUND_SEQUENCE_COMPLETE).result == CHECK_PASS
    assert len(result.quarantine) == 1
    record = result.quarantine[0]
    assert record.check_code == ROUND_KEY_UNIQUE
    observed_rounds = record.observed["rounds"]
    assert observed_rounds == rows
    assert observed_rounds[1] != observed_rounds[3]


def test_identical_duplicate_key_is_coalesced_in_raw_evidence() -> None:
    rows = make_rounds(3)
    rows.append(dict(rows[1]))

    result = _validate(rows)

    assert result.status == STATUS_RECONCILED
    assert result.record_state == RECORD_VALID
    assert len(result.raw_rounds) == 4
    assert len(result.validated_rounds) == 3
    assert [round_row.round_number for round_row in result.validated_rounds] == [
        1,
        2,
        3,
    ]
    unique = _check(result.checks, ROUND_KEY_UNIQUE)
    assert unique.result == CHECK_PASS
    assert "coalesced" in (unique.detail or "")


def test_missing_or_untrusted_fight_id_quarantines_without_surviving_rows() -> None:
    rows = make_rounds(3)

    missing_id = validate_round_set(
        None,
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    assert missing_id.status == STATUS_INVALID
    assert missing_id.record_state == RECORD_QUARANTINED
    assert missing_id.validated_rounds == ()
    identity = _check(missing_id.checks, ROUND_FIGHT_ID_REQUIRED)
    assert identity.result == CHECK_FAIL
    assert identity.severity == SEVERITY_HARD
    identity_records = [
        record
        for record in missing_id.quarantine
        if record.check_code == ROUND_FIGHT_ID_REQUIRED
    ]
    assert len(identity_records) == 1
    assert identity_records[0].observed["rounds"] == rows
    assert identity_records[0].propagation_target == "certified_per_round"

    untrusted = validate_round_set(
        "fight-1",
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
        identity_trusted=False,
    )
    assert untrusted.status == STATUS_INVALID
    assert untrusted.validated_rounds == ()
    identity_untrusted = _check(untrusted.checks, ROUND_FIGHT_ID_REQUIRED)
    assert identity_untrusted.result == CHECK_FAIL
    assert "propagated" in (identity_untrusted.detail or "")


@pytest.mark.parametrize(
    "placeholder_fight_id",
    ["nan", "None", "null", "-", "--", "N/A", "", "   "],
)
def test_placeholder_fight_id_is_rejected_and_never_certified(
    placeholder_fight_id: str,
) -> None:
    rows = make_rounds(3, fight_id=placeholder_fight_id)

    result = validate_round_set(
        placeholder_fight_id,
        rows,
        finish_round=3,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    identity = _check(result.checks, ROUND_FIGHT_ID_REQUIRED)
    assert identity.result == CHECK_FAIL
    assert identity.severity == SEVERITY_HARD
    assert "stable fight_id is required" in (identity.detail or "")
    assert len(result.quarantine) == 1
    assert result.quarantine[0].check_code == ROUND_FIGHT_ID_REQUIRED
    assert result.quarantine[0].observed["rounds"] == rows


def test_row_fight_id_mismatch_is_a_hard_identity_failure() -> None:
    rows = make_rounds(3)
    rows[1]["fight_id"] = "fight-2"

    result = _validate(rows)

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    row_identity = _check(result.checks, ROUND_ROW_FIGHT_ID_MATCH)
    assert row_identity.result == CHECK_FAIL
    assert row_identity.severity == SEVERITY_HARD
    assert "row 1" in (row_identity.detail or "")
    assert result.quarantine[0].observed["rounds"] == rows


def test_local_arithmetic_checks_and_percentage_recomputation() -> None:
    red = {
        "sig_str": "2 of 3",
        "sig_str_pct": 66,
        "TD": "1 of 3",
        "TD_pct": 33,
        "sig_str_head": "1 of 1",
        "sig_str_body": "1 of 1",
        "sig_str_leg": "0 of 1",
        "sig_str_distance": "1 of 1",
        "sig_str_clinch": "1 of 1",
        "sig_str_ground": "0 of 1",
    }
    blue = {
        "sig_str": "1 of 3",
        "sig_str_pct": 33,
        "TD": "0 of 0",
        "TD_pct": "---",
        "sig_str_head": "1 of 1",
        "sig_str_body": "0 of 1",
        "sig_str_leg": "0 of 1",
        "sig_str_distance": "1 of 1",
        "sig_str_clinch": "0 of 1",
        "sig_str_ground": "0 of 1",
    }
    row = make_round_row(1, red=red, blue=blue)

    result = validate_round_set(
        "fight-1",
        [row],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_RECONCILED
    assert result.record_state == RECORD_VALID
    assert len(result.validated_rounds) == 1
    validated = result.validated_rounds[0]
    assert validated.red.significant_strike_pct == Percentage(
        66, PCT_STATE_RECOMPUTED
    )
    assert validated.red.takedown_pct == Percentage(33, PCT_STATE_RECOMPUTED)
    assert validated.blue.significant_strike_pct == Percentage(
        33, PCT_STATE_RECOMPUTED
    )
    assert validated.blue.takedown_pct == Percentage(
        None, PCT_STATE_UNAVAILABLE
    )
    assert validated.red.significant_strikes.landed == 2
    assert validated.red.significant_strikes.attempted == 3
    assert _check(result.checks, ROUND_PERCENTAGE_VALID).result == CHECK_PASS
    assert _check(result.checks, ROUND_SIG_STR_DECOMPOSITION).result == CHECK_PASS
    decision = _check(result.checks, ROUND_DECISION_FINISH_ROUND)
    assert decision.check_result == CHECK_NOT_CHECKED
    assert decision.result == CHECK_NOT_CHECKED
    assert decision.reason == REASON_NOT_APPLICABLE
    assert decision.severity == SEVERITY_WARNING
    assert not is_material_not_checked(decision)


def test_source_percentage_rounding_is_accepted_while_output_uses_floor() -> None:
    red = {
        "sig_str": "122 of 249",
        "sig_str_pct": 49,
        "sig_str_head": "122 of 249",
        "sig_str_body": "0 of 0",
        "sig_str_leg": "0 of 0",
        "sig_str_distance": "122 of 249",
        "sig_str_clinch": "0 of 0",
        "sig_str_ground": "0 of 0",
    }
    row = make_round_row(1, red=red)

    result = validate_round_set(
        "fight-1",
        [row],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_RECONCILED
    assert result.record_state == RECORD_VALID
    validated = result.validated_rounds[0]
    assert validated.red.significant_strike_pct == Percentage(
        48, PCT_STATE_RECOMPUTED
    )
    assert _check(result.checks, ROUND_PERCENTAGE_VALID).result == CHECK_PASS


def test_zero_activity_preserves_reported_zero_and_unavailable_placeholder() -> None:
    row = make_round_row(
        1,
        red=zero_activity(sig_str_pct="---", td_pct="0%"),
        blue=zero_activity(sig_str_pct="0", td_pct="---"),
    )

    result = validate_round_set(
        "fight-1",
        [row],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_RECONCILED
    assert result.record_state == RECORD_VALID
    validated = result.validated_rounds[0]
    assert validated.red.significant_strike_pct == Percentage(
        None, PCT_STATE_UNAVAILABLE
    )
    assert validated.red.takedown_pct == Percentage(
        0, PCT_STATE_REPORTED_ZERO
    )
    assert validated.blue.significant_strike_pct == Percentage(
        0, PCT_STATE_REPORTED_ZERO
    )
    assert validated.blue.takedown_pct == Percentage(
        None, PCT_STATE_UNAVAILABLE
    )

    invalid_zero = make_round_row(
        1, red=zero_activity(sig_str_pct="50")
    )
    invalid_result = validate_round_set(
        "fight-1",
        [invalid_zero],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )
    assert invalid_result.status == STATUS_INVALID
    pct_check = _check(invalid_result.checks, ROUND_PERCENTAGE_VALID)
    assert pct_check.result == CHECK_FAIL
    assert "must be 0 for 0 of 0" in (pct_check.detail or "")


@pytest.mark.parametrize(
    ("corner_patch", "expected_code"),
    [
        ({"red": {"sig_str": "6 of 4"}}, ROUND_PAIR_RANGE),
        ({"red": {"sig_str": "six of 8"}}, ROUND_PAIR_PARSE),
        ({"red": {"KD": -1}}, ROUND_COUNT_VALID),
        ({"red": {"sub_att": "1.5"}}, ROUND_COUNT_VALID),
        ({"red": {"ctrl": "1:75"}}, ROUND_CONTROL_TIME_VALID),
        ({"red": {"ctrl": "1:60:00"}}, ROUND_CONTROL_TIME_VALID),
        ({"red": {"ctrl": "1:00:60"}}, ROUND_CONTROL_TIME_VALID),
        ({"red": {"ctrl": "1:02:3"}}, ROUND_CONTROL_TIME_VALID),
        ({"red": {"ctrl": 12.5}}, ROUND_CONTROL_TIME_VALID),
        ({"red": {"sig_str_pct": 75}}, ROUND_PERCENTAGE_VALID),
        ({"red": {"TD_pct": 150}}, ROUND_PERCENTAGE_VALID),
        ({"red": {"sig_str_head": "1 of 4"}}, ROUND_SIG_STR_DECOMPOSITION),
        ({"red": {"sig_str_distance": "1 of 1"}}, ROUND_SIG_STR_DECOMPOSITION),
    ],
)
def test_impossible_or_malformed_round_values_invalidate_the_set(
    corner_patch: dict[str, dict[str, Any]],
    expected_code: str,
) -> None:
    row = make_round_row(1, red=corner_patch.get("red"))
    rows = [row]

    result = validate_round_set(
        "fight-1",
        rows,
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    failed = _check(result.checks, expected_code)
    assert failed.result == CHECK_FAIL
    assert failed.severity == SEVERITY_HARD
    assert any(record.check_code == expected_code for record in result.quarantine)
    assert all(record.observed["rounds"] == rows for record in result.quarantine)


@pytest.mark.parametrize(
    ("control", "expected_seconds"),
    [
        ("1:02:03", 3723),
        ("0:00:59", 59),
        ("2:03", 123),
        ("90", 90),
    ],
)
def test_control_time_accepts_hh_mm_ss_and_mm_ss(
    control: str,
    expected_seconds: int,
) -> None:
    row = make_round_row(1, red={"ctrl": control}, blue={"ctrl": "0:00"})

    result = validate_round_set(
        "fight-1",
        [row],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_RECONCILED
    assert result.record_state == RECORD_VALID
    assert result.validated_rounds[0].red.control_seconds == expected_seconds
    assert _check(result.checks, ROUND_CONTROL_TIME_VALID).result == CHECK_PASS


def test_missing_required_round_field_is_a_structural_hard_failure() -> None:
    row = make_round_row(1)
    del row["red_fighter_ctrl"]

    result = validate_round_set(
        "fight-1",
        [row],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    required = _check(result.checks, ROUND_REQUIRED_FIELDS)
    assert required.result == CHECK_FAIL
    assert required.severity == SEVERITY_HARD
    assert "red_fighter_ctrl" in (required.detail or "")
    control = _check(result.checks, ROUND_CONTROL_TIME_VALID)
    assert control.result == CHECK_NOT_CHECKED
    assert control.reason == REASON_EVIDENCE_UNAVAILABLE
    assert result.quarantine[0].observed["rounds"] == [row]


def test_malformed_round_number_and_non_mapping_row_are_invalid() -> None:
    malformed_round = make_round_row(1)
    malformed_round["round_number"] = "abc"

    result = validate_round_set(
        "fight-1",
        [malformed_round],
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    number_check = _check(result.checks, ROUND_NUMBER_VALID)
    assert number_check.result == CHECK_FAIL
    assert number_check.severity == SEVERITY_HARD
    sequence = _check(result.checks, ROUND_SEQUENCE_COMPLETE)
    assert sequence.result == CHECK_NOT_CHECKED
    assert sequence.reason == REASON_EVIDENCE_UNAVAILABLE

    malformed_rows: list[Any] = make_rounds(1)
    malformed_rows.append("not-a-mapping-row")
    malformed_row_result = validate_round_set(
        "fight-1",
        malformed_rows,
        finish_round=1,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )
    assert malformed_row_result.status == STATUS_INVALID
    assert malformed_row_result.record_state == RECORD_QUARANTINED
    assert malformed_row_result.validated_rounds == ()
    row_check = _check(malformed_row_result.checks, ROUND_ROW_MALFORMED)
    assert row_check.result == CHECK_FAIL
    assert row_check.severity == SEVERITY_HARD
    assert malformed_row_result.quarantine[0].observed["rounds"] == malformed_rows


def test_extra_round_beyond_finish_round_is_invalid_not_incomplete() -> None:
    rows = make_rounds(3)

    result = validate_round_set(
        "fight-1",
        rows,
        finish_round=2,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_INVALID
    assert result.record_state == RECORD_QUARANTINED
    assert result.validated_rounds == ()
    number_check = _check(result.checks, ROUND_NUMBER_VALID)
    assert number_check.result == CHECK_FAIL
    assert "exceeds finish round 2" in (number_check.detail or "")
    sequence = _check(result.checks, ROUND_SEQUENCE_COMPLETE)
    assert sequence.result == CHECK_FAIL
    assert "unexpected rounds [3]" in (sequence.detail or "")


def test_early_finish_three_round_and_five_round_sets() -> None:
    early = _validate(
        make_rounds(2),
        finish_round=2,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )
    assert early.status == STATUS_RECONCILED
    assert early.record_state == RECORD_VALID
    assert [row.round_number for row in early.validated_rounds] == [1, 2]
    assert _check(early.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_PASS
    early_decision = _check(early.checks, ROUND_DECISION_FINISH_ROUND)
    assert early_decision.result == CHECK_NOT_CHECKED
    assert early_decision.reason == REASON_NOT_APPLICABLE
    assert not is_material_not_checked(early_decision)

    three = validate_round_set(
        "fight-1",
        make_rounds(3),
        finish_round=3,
        time_format="3 Rnd (5-5-5)",
        finish_method="Decision - Unanimous",
    )
    assert three.status == STATUS_RECONCILED
    assert three.record_state == RECORD_VALID
    assert len(three.validated_rounds) == 3
    assert _check(three.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_PASS
    assert _check(three.checks, ROUND_DECISION_FINISH_ROUND).result == CHECK_PASS

    five = validate_round_set(
        "fight-1",
        make_rounds(5),
        finish_round=5,
        time_format="5 Rnd (5-5-5-5-5)",
        finish_method="Decision - Split",
    )
    assert five.status == STATUS_RECONCILED
    assert five.record_state == RECORD_VALID
    assert [row.round_number for row in five.validated_rounds] == [
        1,
        2,
        3,
        4,
        5,
    ]
    assert _check(five.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_PASS
    assert _check(five.checks, ROUND_DECISION_FINISH_ROUND).result == CHECK_PASS

    technical = _validate(
        make_rounds(2),
        finish_round=2,
        scheduled_rounds=3,
        finish_method="Technical Decision",
    )
    assert technical.status == STATUS_RECONCILED
    technical_decision = _check(technical.checks, ROUND_DECISION_FINISH_ROUND)
    assert technical_decision.result == CHECK_NOT_CHECKED
    assert technical_decision.reason == REASON_NOT_APPLICABLE


def test_schedule_checks_are_not_checked_when_metadata_is_uninterpretable() -> None:
    result = validate_round_set(
        "fight-1",
        make_rounds(3),
        finish_round=3,
        finish_method="Decision - Unanimous",
    )

    assert result.status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert result.record_state == RECORD_WARNING
    assert len(result.validated_rounds) == 3
    assert result.quarantine == ()
    assert _check(result.checks, ROUND_SEQUENCE_COMPLETE).result == CHECK_PASS
    assert _check(result.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_NOT_CHECKED
    for code in (
        ROUND_FINISH_WITHIN_SCHEDULE,
        ROUND_DECISION_FINISH_ROUND,
    ):
        check = _check(result.checks, code)
        assert check.result == CHECK_NOT_CHECKED
        assert check.severity == SEVERITY_WARNING
        assert check.reason == REASON_EVIDENCE_UNAVAILABLE
        assert is_material_not_checked(check)

    for bad_format in ("No Time Limit", "1 Rnd + OT (12-3)", "not a format"):
        fallback = validate_round_set(
            "fight-1",
            make_rounds(3),
            finish_round=3,
            time_format=bad_format,
            finish_method="Decision - Unanimous",
        )
        assert fallback.status == STATUS_RECONCILED_WITH_NOT_CHECKED
        assert fallback.record_state == RECORD_WARNING
        assert (
            _check(fallback.checks, ROUND_FINISH_WITHIN_SCHEDULE).result
            == CHECK_NOT_CHECKED
        )

    invalid_explicit = validate_round_set(
        "fight-1",
        make_rounds(3),
        finish_round=3,
        scheduled_rounds=0,
        finish_method="Decision - Unanimous",
    )
    assert invalid_explicit.status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert (
        _check(invalid_explicit.checks, ROUND_FINISH_WITHIN_SCHEDULE).reason
        == REASON_EVIDENCE_UNAVAILABLE
    )


def test_schedule_parse_and_method_classification_helpers() -> None:
    assert derive_scheduled_rounds("3 Rnd (5-5-5)") == 3
    assert derive_scheduled_rounds("5 Rnd (5-5-5-5-5)") == 5
    assert derive_scheduled_rounds("No Time Limit") is None
    assert derive_scheduled_rounds("1 Rnd + OT (12-3)") is None
    assert derive_scheduled_rounds(None) is None
    assert classify_finish_method("Decision - Unanimous") == METHOD_STANDARD_DECISION
    assert classify_finish_method("Decision - Majority") == METHOD_STANDARD_DECISION
    assert classify_finish_method("Technical Decision") == METHOD_EARLY_FINISH_ALLOWED
    assert classify_finish_method("KO/TKO") == METHOD_EARLY_FINISH_ALLOWED
    assert classify_finish_method(None) == "unknown"


def test_interpretable_schedule_enforces_finish_round_and_decision_rules() -> None:
    beyond_schedule = _validate(
        make_rounds(4),
        finish_round=4,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )
    assert beyond_schedule.status == STATUS_INVALID
    assert beyond_schedule.record_state == RECORD_QUARANTINED
    assert beyond_schedule.validated_rounds == ()
    within = _check(beyond_schedule.checks, ROUND_FINISH_WITHIN_SCHEDULE)
    assert within.result == CHECK_FAIL
    assert within.severity == SEVERITY_HARD
    assert "outside 1..3" in (within.detail or "")

    early_decision = _validate(
        make_rounds(2),
        finish_round=2,
        scheduled_rounds=3,
        finish_method="Decision - Unanimous",
    )
    assert early_decision.status == STATUS_INVALID
    assert early_decision.record_state == RECORD_QUARANTINED
    assert early_decision.validated_rounds == ()
    assert _check(early_decision.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_PASS
    decision = _check(early_decision.checks, ROUND_DECISION_FINISH_ROUND)
    assert decision.result == CHECK_FAIL
    assert decision.severity == SEVERITY_HARD
    assert "instead of scheduled round 3" in (decision.detail or "")

    unknown_method = _validate(
        make_rounds(2),
        finish_round=2,
        scheduled_rounds=3,
        finish_method=None,
    )
    assert unknown_method.status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert unknown_method.record_state == RECORD_WARNING
    assert len(unknown_method.validated_rounds) == 2
    assert _check(unknown_method.checks, ROUND_FINISH_WITHIN_SCHEDULE).result == CHECK_PASS
    decision_unknown = _check(unknown_method.checks, ROUND_DECISION_FINISH_ROUND)
    assert decision_unknown.result == CHECK_NOT_CHECKED
    assert decision_unknown.reason == REASON_EVIDENCE_UNAVAILABLE
    assert is_material_not_checked(decision_unknown)


@pytest.mark.parametrize("finish_round", [None, 0, "bad"])
def test_invalid_finish_round_leaves_sequence_not_checked(
    finish_round: object,
) -> None:
    result = validate_round_set(
        "fight-1",
        make_rounds(2),
        finish_round=finish_round,
        scheduled_rounds=3,
        finish_method="KO/TKO",
    )

    assert result.status == STATUS_RECONCILED_WITH_NOT_CHECKED
    assert result.record_state == RECORD_WARNING
    assert len(result.validated_rounds) == 2
    sequence = _check(result.checks, ROUND_SEQUENCE_COMPLETE)
    assert sequence.result == CHECK_NOT_CHECKED
    assert sequence.severity == SEVERITY_WARNING
    assert sequence.reason == REASON_EVIDENCE_UNAVAILABLE
    assert is_material_not_checked(sequence)
    schedule_check = _check(result.checks, ROUND_FINISH_WITHIN_SCHEDULE)
    assert schedule_check.result == CHECK_NOT_CHECKED
    assert schedule_check.reason == REASON_EVIDENCE_UNAVAILABLE
