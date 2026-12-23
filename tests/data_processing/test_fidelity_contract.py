from __future__ import annotations

import json

import pytest

from src.data_processing.fidelity_contract import (
    CHECK_DEFINITIONS,
    QUARANTINE_COLUMNS,
    CheckCode,
    CheckResult,
    IdentityStatus,
    NotCheckedReason,
    PropagationTarget,
    RecordState,
    RecordType,
    RoundReconciliationStatus,
    Severity,
    aggregate_record_state,
    build_quarantine_record,
    check_fail,
    check_not_checked,
    check_pass,
    check_severity,
    combine_record_state,
    derive_fight_outcome,
    deserialize_checks,
    fight_record_key,
    has_hard_failure,
    is_valid_fight_id,
    is_valid_identifier,
    legacy_identity_key,
    merge_check_payload,
    normalize_result_marker,
    quarantine_records_for_failures,
    round_record_key,
    serialize_checks,
)


def test_normative_enum_values_match_issue_14_contract() -> None:
    assert [state.value for state in RecordState] == ["valid", "warning", "quarantined"]
    assert [result.value for result in CheckResult] == ["pass", "fail", "not_checked"]
    assert [severity.value for severity in Severity] == ["hard", "warning"]
    assert [status.value for status in IdentityStatus] == ["stable", "legacy_fallback", "invalid"]
    assert [status.value for status in RoundReconciliationStatus] == [
        "reconciled",
        "reconciled_with_not_checked",
        "unavailable",
        "incomplete",
        "invalid",
        "mismatch",
    ]
    assert [reason.value for reason in NotCheckedReason] == [
        "not_applicable",
        "evidence_unavailable",
    ]
    assert [grain.value for grain in RecordType] == [
        "fight_total",
        "round_set",
        "round",
        "scorecard_attachment",
    ]
    assert PropagationTarget.FIGHT_TOTAL_AND_ROUND_SET.value == "fight_total+round_set"


def test_issue_14_matrix_check_codes_have_exact_severities() -> None:
    assert check_severity(CheckCode.ROUND_TABLE_MISSING) == Severity.WARNING
    assert check_severity(CheckCode.ROUND_SEQUENCE_COMPLETE) == Severity.HARD
    assert check_severity(CheckCode.ROUND_KEY_UNIQUE) == Severity.HARD
    assert check_severity(CheckCode.ROUND_TOTAL_RECONCILIATION) == Severity.HARD
    assert check_severity(CheckCode.METHOD_OUTCOME_CONSISTENT) == Severity.WARNING
    assert check_severity("FIGHT_ID_REQUIRED") == Severity.HARD
    assert check_severity("IDENTITY_LEGACY_FALLBACK") == Severity.WARNING
    assert check_severity("SCHEDULED_ROUNDS_AVAILABLE") == Severity.WARNING
    assert check_severity("ROUND_RECONCILIATION_STATUS_VALID") == Severity.HARD
    assert check_severity("ROUND_SET_INCOMPLETE") == Severity.WARNING
    assert check_severity("ROUND_SET_INVALID") == Severity.WARNING
    assert check_severity("ROUND_RECONCILIATION_NOT_CHECKED") == Severity.WARNING
    assert set(CHECK_DEFINITIONS) == set(CheckCode)


def test_record_state_aggregation_follows_normative_rules() -> None:
    assert aggregate_record_state([check_pass(CheckCode.FIGHT_ID_REQUIRED)]) == RecordState.VALID
    assert (
        aggregate_record_state(
            [
                check_pass(CheckCode.FIGHT_ID_REQUIRED),
                check_fail(CheckCode.ROUND_TABLE_MISSING),
            ]
        )
        == RecordState.WARNING
    )
    assert (
        aggregate_record_state(
            [
                check_not_checked(
                    CheckCode.ROUND_SEQUENCE_COMPLETE,
                    reason=NotCheckedReason.EVIDENCE_UNAVAILABLE,
                )
            ]
        )
        == RecordState.WARNING
    )
    assert (
        aggregate_record_state(
            [
                check_pass(CheckCode.FIGHT_ID_REQUIRED),
                check_not_checked(
                    CheckCode.ROUND_SEQUENCE_COMPLETE,
                    reason=NotCheckedReason.NOT_APPLICABLE,
                ),
            ]
        )
        == RecordState.VALID
    )
    assert (
        aggregate_record_state([check_fail(CheckCode.ROUND_TOTAL_RECONCILIATION)])
        == RecordState.QUARANTINED
    )
    assert (
        aggregate_record_state(
            [
                check_not_checked(
                    CheckCode.SCHEDULED_ROUNDS_AVAILABLE,
                    reason=NotCheckedReason.NOT_APPLICABLE,
                ),
                check_pass(CheckCode.FIGHT_ID_REQUIRED),
            ]
        )
        == RecordState.VALID
    )
    assert combine_record_state(RecordState.WARNING, RecordState.VALID) == RecordState.WARNING
    assert combine_record_state(RecordState.WARNING, RecordState.QUARANTINED) == RecordState.QUARANTINED
    assert has_hard_failure([check_fail(CheckCode.FIGHT_ID_REQUIRED)])
    assert not has_hard_failure([check_fail(CheckCode.ROUND_TABLE_MISSING)])


def test_not_checked_check_requires_reason() -> None:
    with pytest.raises(ValueError, match="requires a reason"):
        make_check_without_reason()
    with pytest.raises(ValueError, match="Unknown check code"):
        check_pass("NOT_A_REAL_CODE")


def make_check_without_reason():
    from src.data_processing.fidelity_contract import CheckRecord

    return CheckRecord(
        code=CheckCode.SCHEDULED_ROUNDS_AVAILABLE.value,
        result=CheckResult.NOT_CHECKED.value,
        severity=Severity.WARNING.value,
    )


def test_check_serialization_and_payload_merge_are_deterministic() -> None:
    checks = [
        check_pass(CheckCode.FIGHT_ID_REQUIRED),
        check_not_checked(
            CheckCode.SCHEDULED_ROUNDS_AVAILABLE,
            reason=NotCheckedReason.EVIDENCE_UNAVAILABLE,
            detail="schedule metadata unavailable",
        ),
    ]
    payload = serialize_checks(checks)
    parsed = deserialize_checks(payload)
    assert parsed == checks
    assert not deserialize_checks("") and not deserialize_checks("-") and not deserialize_checks(None)
    assert not deserialize_checks("not-json")

    merged = merge_check_payload(
        serialize_checks([check_pass(CheckCode.FIGHT_ID_REQUIRED), check_fail(CheckCode.ROUND_KEY_UNIQUE)]),
        [check_fail(CheckCode.FIGHT_ID_REQUIRED, detail="missing")],
    )
    codes = [(check.code, check.result) for check in deserialize_checks(merged)]
    assert ("FIGHT_ID_REQUIRED", "fail") in codes
    assert ("FIGHT_ID_REQUIRED", "pass") not in codes
    assert ("ROUND_KEY_UNIQUE", "fail") in codes


def test_quarantine_record_schema_and_builder() -> None:
    check = check_fail(CheckCode.FIGHT_ID_REQUIRED, detail="missing fight id")
    record = build_quarantine_record(
        record_type=RecordType.FIGHT_TOTAL,
        record_key="legacy:foo",
        check=check,
        propagation_target=PropagationTarget.DEPENDENT_RECORDS,
        observed={"red_fighter_name": "JON JONES", "round": "3"},
        source_row={
            "fight_id": "-",
            "event_id": "daff32bc96d1eabf",
            "red_fighter_id": "07f72a2a7591b409",
            "blue_fighter_id": "d28dee5c705991df",
            "fight_url": "http://ufcstats.com/fight-details/x",
            "event_url": "http://ufcstats.com/event-details/daff32bc96d1eabf",
            "red_fighter_url": "http://ufcstats.com/fighter-details/07f72a2a7591b409",
            "blue_fighter_url": "http://ufcstats.com/fighter-details/d28dee5c705991df",
            "red_corner": "red",
            "blue_corner": "blue",
            "source_provider": "ufcstats",
        },
    )
    row = record.to_row()
    assert list(row.keys()) == list(QUARANTINE_COLUMNS)
    assert row["record_type"] == "fight_total"
    assert row["record_key"] == "legacy:foo"
    assert row["check_code"] == "FIGHT_ID_REQUIRED"
    assert row["severity"] == "hard"
    assert row["check_result"] == "fail"
    assert row["propagation_target"] == "dependent_records"
    assert row["event_id"] == "daff32bc96d1eabf"
    assert row["red_corner"] == "red"
    assert json.loads(row["observed"]) == {"red_fighter_name": "JON JONES", "round": "3"}

    warning = check_fail(CheckCode.ROUND_TABLE_MISSING)
    hard_records = quarantine_records_for_failures(
        [warning, check_fail(CheckCode.ROUND_SEQUENCE_COMPLETE)], record_type=RecordType.ROUND_SET, record_key="f1"
    )
    assert [item.check_code for item in hard_records] == ["ROUND_SEQUENCE_COMPLETE"]
    all_failures = quarantine_records_for_failures(
        [warning, check_pass(CheckCode.ROUND_KEY_UNIQUE)],
        record_type=RecordType.ROUND_SET,
        record_key="f1",
        hard_only=False,
    )
    assert [item.check_code for item in all_failures] == ["ROUND_TABLE_MISSING"]


def test_identity_helpers_and_result_markers() -> None:
    assert is_valid_identifier("abc123def4567890")
    assert is_valid_fight_id("07f72a2a7591b409")
    for missing in (
        None,
        "",
        "-",
        "--",
        "---",
        "nan",
        "None",
        "null",
        "N/A",
        float("nan"),
    ):
        assert not is_valid_identifier(missing)

    row = {
        "fight_id": "f1",
        "red_fighter_name": "Jon Jones",
        "blue_fighter_name": "Stipe Miocic",
        "event_date": "16/11/2024",
        "event_name": "UFC 309",
        "method": "KO/TKO",
        "round": "3",
        "time": "4:29",
    }
    assert legacy_identity_key(row) == (
        "JON JONES",
        "STIPE MIOCIC",
        "16/11/2024",
        "UFC 309",
        "KO/TKO",
        "3",
        "4:29",
    )
    assert fight_record_key(row) == "f1"
    assert fight_record_key({**row, "fight_id": "-"}) == (
        "legacy:JON JONES|STIPE MIOCIC|16/11/2024|UFC 309|KO/TKO|3|4:29"
    )
    assert round_record_key("f1", 3) == "f1:3"

    assert normalize_result_marker("win") == "W"
    assert normalize_result_marker(" n/c ") == "NC"
    assert normalize_result_marker(None) == "-"
    assert derive_fight_outcome("W", "L") == "red_win"
    assert derive_fight_outcome("L", "W") == "blue_win"
    assert derive_fight_outcome("draw", "draw") == "draw"
    assert derive_fight_outcome("no contest", "no-contest") == "no_contest"
    with pytest.raises(ValueError, match="Unsupported fight outcome combination"):
        derive_fight_outcome("W", "W")
    with pytest.raises(ValueError, match="Unsupported result marker"):
        normalize_result_marker("unknown-marker")


def test_all_pipeline_check_codes_are_registered_in_contract() -> None:
    from enum import Enum
    import re

    from src.data_processing import (
        fight_validation,
        reconciliation,
        round_validation,
        scorecard_attachment,
    )
    from src.scorecard_OCR import observations

    code_pattern = re.compile(r"^(?:ROUND|OCR|FIGHT|SCORECARD|QUALITY)_[A-Z0-9_]+$")

    def exported_codes(module: object) -> set[str]:
        codes: set[str] = set()

        def add(value: object) -> None:
            if isinstance(value, Enum):
                value = value.value
            if isinstance(value, str) and code_pattern.fullmatch(value):
                codes.add(value)

        for name, value in vars(module).items():
            if name.startswith("_"):
                continue
            if isinstance(value, dict):
                for key in value:
                    add(key)
            elif isinstance(value, (tuple, list, set, frozenset)):
                for item in value:
                    add(item)
            else:
                add(value)
        return codes

    modules = (
        round_validation,
        reconciliation,
        fight_validation,
        observations,
        scorecard_attachment,
    )
    registered = {code.value for code in CHECK_DEFINITIONS}
    seen_codes: set[str] = set()
    for module in modules:
        codes = exported_codes(module)
        assert codes, f"{module.__name__} exports no check codes"
        missing = sorted(codes - registered)
        assert not missing, (
            f"{module.__name__} exports unregistered check codes: {missing}"
        )
        seen_codes.update(codes)

    payload = json.dumps(
        [
            {"code": code, "result": "pass", "severity": check_severity(code).value}
            for code in sorted(seen_codes)
        ]
    )
    assert {check.code for check in deserialize_checks(payload)} == seen_codes
