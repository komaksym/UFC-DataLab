from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from src.data_processing.fidelity_contract import deserialize_checks
from src.data_processing.stats_update import (
    IdentityConflictError,
    IdentityValidationError,
    merge_incremental_fights,
    merge_incremental_fights_with_report,
)


def _fight(
    method: str = "KO/TKO",
    round_: str = "2",
    time: str = "3:20",
    *,
    fight_id: str | None = None,
    event_id: str | None = None,
    red_fighter_id: str | None = None,
    blue_fighter_id: str | None = None,
    red_fighter_name: str = "KAZUSHI SAKURABA",
    blue_fighter_name: str = "MARCUS SILVEIRA",
    event_date: str = "21/12/1997",
    event_name: str = "UFC - Ultimate Japan",
    red_result: str = "W",
    blue_result: str = "L",
    **extra: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "red_fighter_name": red_fighter_name,
        "blue_fighter_name": blue_fighter_name,
        "event_date": event_date,
        "event_name": event_name,
        "red_fighter_result": red_result,
        "blue_fighter_result": blue_result,
        "method": method,
        "round": round_,
        "time": time,
    }
    if fight_id is not None:
        record["fight_id"] = fight_id
    if event_id is not None:
        record["event_id"] = event_id
    if red_fighter_id is not None:
        record["red_fighter_id"] = red_fighter_id
    if blue_fighter_id is not None:
        record["blue_fighter_id"] = blue_fighter_id
    record.update(extra)
    return record


def _fight_frame(*records: dict[str, Any]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame(
            columns=[
                "red_fighter_name",
                "blue_fighter_name",
                "event_date",
                "event_name",
                "red_fighter_result",
                "blue_fighter_result",
                "method",
                "round",
                "time",
                "fight_id",
                "event_id",
                "red_fighter_id",
                "blue_fighter_id",
            ]
        )
    return pd.DataFrame(list(records))


def _stable_fight(
    fight_id: str,
    *,
    method: str = "Submission",
    round_: str = "1",
    time: str = "3:44",
    red_result: str = "W",
    blue_result: str = "L",
    red_fighter_id: str = "red000000000001",
    blue_fighter_id: str = "blue00000000001",
    **extra: Any,
) -> dict[str, Any]:
    return _fight(
        method,
        round_,
        time,
        fight_id=fight_id,
        event_id="daff32bc96d1eabf",
        red_fighter_id=red_fighter_id,
        blue_fighter_id=blue_fighter_id,
        red_result=red_result,
        blue_result=blue_result,
        **extra,
    )


def test_merge_incremental_fights_preserves_same_event_rematches_by_fight_id() -> None:
    """Two fights between the same pair on one card stay distinct via fight_id."""

    first = _stable_fight(
        "fight00000000001",
        method="Overturned",
        round_="1",
        time="1:51",
        red_result="NC",
        blue_result="NC",
    )
    rematch = _stable_fight("fight00000000002", method="Submission", round_="1", time="3:44")
    existing = _fight_frame(first, rematch)
    incremental = _fight_frame(rematch)

    merged = merge_incremental_fights(existing, incremental)

    assert len(merged) == 2
    assert set(merged["fight_id"]) == {"fight00000000001", "fight00000000002"}
    assert set(merged["fight_outcome"]) == {"no_contest", "red_win"}
    assert set(merged["method"]) == {"Overturned", "Submission"}
    assert set(merged["record_state"]) == {"valid"}
    assert set(merged["identity_status"]) == {"stable"}

    # Re-running the same incremental input is idempotent on stable fight_id.
    rerun = merge_incremental_fights(merged, incremental)
    assert len(rerun) == 2
    assert rerun["fight_id"].tolist() == merged["fight_id"].tolist()


def test_existing_legacy_rows_keep_legacy_fallback_warning() -> None:
    """Pre-ID historical rows are retained visibly as warning-level fallbacks."""

    legacy = _fight("Submission", "1", "3:44")
    existing = _fight_frame(legacy)
    incremental = _fight_frame()

    report = merge_incremental_fights_with_report(existing, incremental)

    assert len(report.merged) == 1
    row = report.merged.iloc[0]
    assert row["identity_status"] == "legacy_fallback"
    assert row["record_state"] == "warning"
    checks = deserialize_checks(row["check_results"])
    legacy_checks = [check for check in checks if check.code == "IDENTITY_LEGACY_FALLBACK"]
    assert len(legacy_checks) == 1
    assert legacy_checks[0].result == "fail"
    assert legacy_checks[0].severity == "warning"
    assert report.invalid_incremental.empty


def test_legacy_existing_frames_without_identity_columns_are_supported() -> None:
    """Old tracked DataFrames lacking fight_id still merge as legacy warnings."""

    existing = pd.DataFrame([_fight("Submission", "1", "3:44")])
    incremental = pd.DataFrame(columns=existing.columns)

    report = merge_incremental_fights_with_report(existing, incremental)

    assert len(report.merged) == 1
    assert report.merged.loc[0, "identity_status"] == "legacy_fallback"
    assert report.merged.loc[0, "record_state"] == "warning"
    assert "fight_id" in report.merged.columns


def test_new_incremental_record_missing_fight_id_is_hard_identity_failure() -> None:
    """A new scraped/ingested row without fight_id must never be accepted."""

    existing = _fight_frame(_stable_fight("fight00000000001"))
    incremental = _fight_frame(_fight("KO/TKO", "2", "1:00"))

    with pytest.raises(IdentityValidationError, match="missing a valid fight_id"):
        merge_incremental_fights(existing, incremental)

    report = merge_incremental_fights_with_report(existing, incremental)
    assert len(report.merged) == 1
    assert report.merged.loc[0, "fight_id"] == "fight00000000001"
    assert len(report.invalid_incremental) == 1
    rejected = report.invalid_incremental.iloc[0]
    assert rejected["identity_status"] == "invalid"
    assert rejected["record_state"] == "quarantined"
    checks = deserialize_checks(rejected["check_results"])
    failed = [check for check in checks if check.code == "FIGHT_ID_REQUIRED" and check.result == "fail"]
    assert len(failed) == 1
    assert failed[0].severity == "hard"
    # Original observed values remain available for quarantine/repair.
    assert rejected["method"] == "KO/TKO"
    assert rejected["time"] == "1:00"


def test_new_incremental_placeholder_fight_id_is_hard_identity_failure() -> None:
    """Placeholders like '-' are not valid fight IDs on new records."""

    incremental = _fight_frame(_fight(fight_id="-"))
    report = merge_incremental_fights_with_report(_fight_frame(), incremental)

    assert report.merged.empty
    assert len(report.invalid_incremental) == 1
    assert report.invalid_incremental.loc[0, "identity_status"] == "invalid"
    assert report.invalid_incremental.loc[0, "record_state"] == "quarantined"


def test_legacy_incremental_import_requires_explicit_opt_in() -> None:
    """Historical legacy imports can opt in, and remain visibly warning-level."""

    incremental = _fight_frame(_fight("Submission", "1", "3:44"))

    report = merge_incremental_fights_with_report(
        _fight_frame(),
        incremental,
        allow_legacy_incremental=True,
    )

    assert len(report.merged) == 1
    assert report.merged.loc[0, "identity_status"] == "legacy_fallback"
    assert report.merged.loc[0, "record_state"] == "warning"
    assert report.invalid_incremental.empty


def test_identical_stable_id_duplicates_coalesce_and_remain_visible() -> None:
    """Identical observations sharing a fight_id coalesce deterministically."""

    fight = _stable_fight("fight00000000001")
    existing = _fight_frame(fight)
    incremental = _fight_frame(dict(fight))

    report = merge_incremental_fights_with_report(existing, incremental)

    assert len(report.merged) == 1
    assert report.merged.loc[0, "fight_id"] == "fight00000000001"
    assert report.quarantined.empty
    assert len(report.coalesced) == 1
    assert report.coalesced.loc[0, "fight_id"] == "fight00000000001"
    assert report.coalesced.loc[0, "method"] == "Submission"

    # Reversing input order yields the same merged record deterministically.
    reversed_report = merge_incremental_fights_with_report(incremental, existing)
    assert len(reversed_report.merged) == 1
    assert reversed_report.merged.loc[0, "fight_id"] == "fight00000000001"

    # The simple API also accepts identical duplicates without raising.
    assert len(merge_incremental_fights(existing, incremental)) == 1


def test_conflicting_stable_id_versions_preserve_every_version_and_quarantine() -> None:
    """Conflicting shared-ID observations are never silently dropped/overwritten."""

    good = _stable_fight("fight00000000002")
    existing = _fight_frame(_stable_fight("fight00000000001", method="KO/TKO", time="2:10"))
    incremental = _fight_frame(_stable_fight("fight00000000001", method="Submission", time="4:30"), good)

    with pytest.raises(IdentityConflictError):
        merge_incremental_fights(existing, incremental)

    report = merge_incremental_fights_with_report(existing, incremental)

    assert report.merged["fight_id"].tolist() == ["fight00000000002"]
    assert len(report.quarantined) == 2
    assert set(report.quarantined["fight_id"]) == {"fight00000000001"}
    assert set(report.quarantined["method"]) == {"KO/TKO", "Submission"}
    assert set(report.quarantined["time"]) == {"2:10", "4:30"}
    assert set(report.quarantined["record_state"]) == {"quarantined"}
    assert set(report.quarantined["identity_status"]) == {"stable"}
    for payload in report.quarantined["check_results"]:
        checks = deserialize_checks(payload)
        conflict_checks = [check for check in checks if check.code == "FIGHT_ID_CONFLICT"]
        assert len(conflict_checks) == 1
        assert conflict_checks[0].result == "fail"
        assert conflict_checks[0].severity == "hard"
    # Distinct valid fight remains trusted.
    assert report.merged.loc[0, "record_state"] == "valid"


def test_conflict_detection_is_idempotent_across_repeated_input() -> None:
    """Repeated conflicting observations keep quarantining every version."""

    first = _stable_fight("fight00000000001", method="KO/TKO", time="2:10")
    second = _stable_fight("fight00000000001", method="Submission", time="4:30")
    report_one = merge_incremental_fights_with_report(_fight_frame(first), _fight_frame(second))
    report_two = merge_incremental_fights_with_report(_fight_frame(first), _fight_frame(first))

    assert report_one.merged.empty
    assert len(report_one.quarantined) == 2
    assert len(report_two.merged) == 1
    assert report_two.quarantined.empty
    assert len(report_two.coalesced) == 1


def test_legacy_existing_row_is_upgraded_by_unique_stable_observation() -> None:
    """A stable-ID observation replaces the matching legacy row's fallback identity."""

    legacy = _fight("Submission", "1", "3:44")
    stable = _stable_fight("fight00000000001", method="Submission", round_="1", time="3:44")

    report = merge_incremental_fights_with_report(_fight_frame(legacy), _fight_frame(stable))

    assert len(report.merged) == 1
    row = report.merged.iloc[0]
    assert row["fight_id"] == "fight00000000001"
    assert row["identity_status"] == "stable"
    assert row["record_state"] == "valid"
    assert len(report.superseded_legacy) == 1
    assert report.superseded_legacy.loc[0, "identity_status"] == "legacy_fallback"
    assert report.quarantined.empty


def test_stable_ids_names_results_and_outcomes_stay_corner_aligned() -> None:
    """IDs, names, result markers, and outcomes remain aligned with corners."""

    cases = [
        ("red_win", "W", "L"),
        ("blue_win", "L", "W"),
        ("draw", "D", "D"),
        ("no_contest", "NC", "NC"),
    ]
    existing_records = []
    for index, (_, red_result, blue_result) in enumerate(cases, start=1):
        existing_records.append(
            _stable_fight(
                f"fight0000000000{index}",
                red_result=red_result,
                blue_result=blue_result,
            )
        )
    existing_records.append(
        _stable_fight("fight00000000009", red_result="win", blue_result="loss")
    )
    report = merge_incremental_fights_with_report(_fight_frame(*existing_records), _fight_frame())

    by_id = report.merged.set_index("fight_id")
    assert len(report.merged) == 5
    assert by_id.loc["fight00000000001", "fight_outcome"] == "red_win"
    assert by_id.loc["fight00000000001", "red_fighter_result"] == "W"
    assert by_id.loc["fight00000000001", "blue_fighter_result"] == "L"
    assert by_id.loc["fight00000000001", "red_fighter_id"] == "red000000000001"
    assert by_id.loc["fight00000000001", "blue_fighter_id"] == "blue00000000001"
    assert by_id.loc["fight00000000002", "fight_outcome"] == "blue_win"
    assert by_id.loc["fight00000000003", "fight_outcome"] == "draw"
    assert by_id.loc["fight00000000004", "fight_outcome"] == "no_contest"
    assert by_id.loc["fight00000000009", "fight_outcome"] == "red_win"
    assert set(report.merged["red_fighter_name"]) == {"KAZUSHI SAKURABA"}
    assert set(report.merged["blue_fighter_name"]) == {"MARCUS SILVEIRA"}


def test_identical_fighter_ids_on_one_fight_are_hard_failure() -> None:
    """Red and blue corner fighter IDs must be distinct."""

    bad = _stable_fight("fight00000000001", blue_fighter_id="red000000000001")
    report = merge_incremental_fights_with_report(_fight_frame(), _fight_frame(bad))

    assert report.merged.empty
    assert len(report.invalid_incremental) == 1
    rejected = report.invalid_incremental.iloc[0]
    assert rejected["record_state"] == "quarantined"
    assert rejected["identity_status"] == "invalid"
    codes = {
        check.code for check in deserialize_checks(rejected["check_results"]) if check.result == "fail"
    }
    assert "FIGHTER_IDS_DISTINCT" in codes
