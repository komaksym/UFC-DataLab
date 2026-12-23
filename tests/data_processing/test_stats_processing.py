from pathlib import Path

import pandas as pd
import pytest

from src.data_processing.fidelity_contract import (
    CHECK_DEFINITIONS,
    IDENTITY_PROVENANCE_COLUMNS,
    QUALITY_COLUMNS,
    check_severity,
    deserialize_checks,
)
from src.data_processing.stats_processing import (
    DatasetPaths,
    build_merged_stats_scorecards,
    build_processed_all_bouts,
    build_processed_all_bouts_with_quality,
    build_processed_decisive_only,
    normalize_event_date_value,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_sample_raw_stats() -> pd.DataFrame:
    """Load a small pre-ID raw-stats sample with decisive/draw/NC variants.

    The tracked raw file is now a mixed frame containing refreshed stable-ID
    rows plus legacy rows.  These focused unit tests exercise the legacy raw
    schema and build their own synthetic identity columns via ``_with_identity``,
    so select the first three legacy rows and drop appended contract columns.
    """

    raw_stats = pd.read_csv(
        PROJECT_ROOT / "data/stats/stats_raw.csv", sep=";", nrows=3
    ).copy()
    contract_columns = [
        *IDENTITY_PROVENANCE_COLUMNS,
        "identity_status",
    ]
    raw_stats = raw_stats.drop(columns=contract_columns, errors="ignore")
    raw_stats.loc[0, ["red_fighter_result", "blue_fighter_result"]] = ["W", "L"]
    raw_stats.loc[1, ["red_fighter_result", "blue_fighter_result"]] = ["D", "D"]
    raw_stats.loc[1, ["method", "round", "time"]] = ["Decision - Split", 3, "5:00"]
    raw_stats.loc[2, ["red_fighter_result", "blue_fighter_result"]] = ["NC", "NC"]
    raw_stats = raw_stats.drop(columns=["fight_outcome"], errors="ignore")
    return raw_stats


def load_athlete_stats() -> pd.DataFrame:
    """Load the tracked fighter-details dataset used in processed outputs."""

    return pd.read_csv(PROJECT_ROOT / "data/external_data/raw_fighter_details.csv")


def test_build_processed_all_bouts_preserves_non_decisive_rows() -> None:
    """The all-bouts processed output must keep draw/no-contest fights representable."""

    processed = build_processed_all_bouts(load_sample_raw_stats(), load_athlete_stats())

    assert processed["fight_outcome"].tolist() == ["red_win", "draw", "no_contest"]
    assert processed.loc[0, "winner"] == "red"
    assert pd.isna(processed.loc[1, "winner"])
    assert pd.isna(processed.loc[2, "winner"])
    assert "red_fighter_name" in processed.columns
    assert "winner_name" not in processed.columns


def test_normalize_event_date_value_handles_scraped_month_names() -> None:
    """Freshly scraped UFC Stats dates should normalize into the tracked date format."""

    assert normalize_event_date_value("September 13, 2025") == "13/09/2025"
    assert normalize_event_date_value("1/2/2025") == "01/02/2025"


def test_build_processed_decisive_only_filters_non_decisive_rows() -> None:
    """The decisive analytical output must exclude draw/no-contest fights."""

    processed = build_processed_all_bouts(load_sample_raw_stats(), load_athlete_stats())
    decisive = build_processed_decisive_only(processed)

    assert len(decisive) == 1
    assert decisive.loc[0, "winner"] == "red"
    assert decisive.loc[0, "winner_name"] == processed.loc[0, "red_fighter_name"]
    assert "fight_outcome" not in decisive.columns
    assert not any(column.startswith("red_fighter_") for column in decisive.columns)
    assert not any(column.startswith("blue_fighter_") for column in decisive.columns)


def test_build_merged_stats_scorecards_carries_fight_outcome() -> None:
    """Merged scorecards output should preserve the normalized fight outcome field."""

    raw_stats = load_sample_raw_stats()
    scorecards = pd.DataFrame(
        [
            {
                "red_fighter_name": raw_stats.loc[0, "red_fighter_name"],
                "blue_fighter_name": raw_stats.loc[0, "blue_fighter_name"],
                "event_date": raw_stats.loc[0, "event_date"],
                "red_fighter_total_pts": "49 48 48",
                "blue_fighter_total_pts": "46 47 47",
            }
        ]
    )

    merged = build_merged_stats_scorecards(raw_stats, scorecards)

    assert "fight_outcome" in merged.columns
    assert merged.loc[0, "fight_outcome"] == "red_win"
    assert merged.loc[1, "fight_outcome"] == "draw"
    assert merged.loc[2, "fight_outcome"] == "no_contest"
    assert merged.loc[0, "red_fighter_total_pts"] == "49 48 48"


def test_decisive_processed_schema_matches_tracked_output() -> None:
    """The scripted decisive output should preserve the tracked schema contract."""

    paths = DatasetPaths(project_root=PROJECT_ROOT)
    raw_stats = pd.read_csv(paths.raw_stats, sep=";")
    athlete_stats = pd.read_csv(paths.fighter_details)
    tracked = pd.read_csv(paths.processed_stats, sep=";")

    generated = build_processed_decisive_only(build_processed_all_bouts(raw_stats, athlete_stats))

    assert generated.columns.tolist() == tracked.columns.tolist()


def _with_identity(raw_stats: pd.DataFrame) -> pd.DataFrame:
    raw = raw_stats.copy().reset_index(drop=True)
    raw["fight_id"] = [f"fight0000000000{index}" for index in range(len(raw))]
    raw["event_id"] = ["daff32bc96d1eabf"] * len(raw)
    raw["red_fighter_id"] = [f"red00000000000{index}" for index in range(len(raw))]
    raw["blue_fighter_id"] = [f"blue0000000000{index}" for index in range(len(raw))]
    raw["fight_url"] = [f"http://ufcstats.com/fight-details/fight0000000000{index}" for index in range(len(raw))]
    raw["event_url"] = "http://ufcstats.com/event-details/daff32bc96d1eabf"
    raw["red_fighter_url"] = [f"http://ufcstats.com/fighter-details/red00000000000{index}" for index in range(len(raw))]
    raw["blue_fighter_url"] = [f"http://ufcstats.com/fighter-details/blue0000000000{index}" for index in range(len(raw))]
    raw["red_corner"] = "red"
    raw["blue_corner"] = "blue"
    raw["source_provider"] = "ufcstats"
    return raw


def test_build_processed_all_bouts_preserves_stable_identity_and_provenance() -> None:
    """Stable source IDs, provenance, quality state, and outcomes flow through."""

    raw_stats = _with_identity(load_sample_raw_stats())
    processed = build_processed_all_bouts(raw_stats, load_athlete_stats())

    assert processed["fight_id"].tolist() == raw_stats["fight_id"].tolist()
    assert processed["event_id"].tolist() == ["daff32bc96d1eabf"] * 3
    assert processed["red_fighter_id"].tolist() == raw_stats["red_fighter_id"].tolist()
    assert processed["blue_fighter_id"].tolist() == raw_stats["blue_fighter_id"].tolist()
    assert processed["fight_url"].tolist() == raw_stats["fight_url"].tolist()
    assert processed["red_fighter_url"].tolist() == raw_stats["red_fighter_url"].tolist()
    assert processed["blue_fighter_url"].tolist() == raw_stats["blue_fighter_url"].tolist()
    assert (processed["red_corner"] == "red").all()
    assert (processed["blue_corner"] == "blue").all()
    assert (processed["source_provider"] == "ufcstats").all()
    assert (processed["identity_status"] == "stable").all()
    assert (processed["record_state"] == "valid").all()
    assert processed["fight_outcome"].tolist() == ["red_win", "draw", "no_contest"]
    assert processed["red_fighter_result"].tolist() == ["W", "D", "NC"]
    assert processed["blue_fighter_result"].tolist() == ["L", "D", "NC"]
    for payload in processed["check_results"]:
        checks = deserialize_checks(payload)
        assert any(check.code == "FIGHT_ID_REQUIRED" and check.result == "pass" for check in checks)


def test_build_processed_all_bouts_excludes_missing_fight_id_and_returns_quarantine() -> None:
    """A new row missing fight_id is a hard failure excluded from trusted output."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[1, "fight_id"] = "-"
    quarantine_fight_name = raw_stats.loc[1, "red_fighter_name"]

    processed, quarantined = build_processed_all_bouts_with_quality(raw_stats, load_athlete_stats())

    assert processed["fight_id"].tolist() == ["fight00000000000"]
    assert len(processed) == 1
    assert len(quarantined) == 1
    rejected = quarantined.iloc[0]
    assert rejected["red_fighter_name"] == quarantine_fight_name
    assert rejected["identity_status"] == "invalid"
    assert rejected["record_state"] == "quarantined"
    checks = deserialize_checks(rejected["check_results"])
    assert any(
        check.code == "FIGHT_ID_REQUIRED" and check.result == "fail" and check.severity == "hard"
        for check in checks
    )
    # The trusted convenience wrapper excludes the same row.
    trusted_only = build_processed_all_bouts(raw_stats, load_athlete_stats())
    assert trusted_only["fight_id"].tolist() == ["fight00000000000"]


def test_build_processed_all_bouts_quarantines_identical_corner_ids() -> None:
    """Red and blue corner IDs must remain distinct in fight totals."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(1).copy()
    raw_stats.loc[0, "blue_fighter_id"] = raw_stats.loc[0, "red_fighter_id"]

    processed, quarantined = build_processed_all_bouts_with_quality(raw_stats, load_athlete_stats())

    assert processed.empty
    assert len(quarantined) == 1
    assert quarantined.loc[0, "identity_status"] == "invalid"
    assert quarantined.loc[0, "record_state"] == "quarantined"
    checks = deserialize_checks(quarantined.loc[0, "check_results"])
    assert any(check.code == "FIGHTER_IDS_DISTINCT" and check.result == "fail" for check in checks)


def test_build_processed_all_bouts_marks_pre_id_legacy_rows_warning() -> None:
    """Tracked pre-ID raw rows remain usable but visibly legacy_fallback warning-level."""

    processed = build_processed_all_bouts(load_sample_raw_stats(), load_athlete_stats())

    assert (processed["identity_status"] == "legacy_fallback").all()
    assert (processed["record_state"] == "warning").all()
    assert processed["fight_outcome"].tolist() == ["red_win", "draw", "no_contest"]
    checks = deserialize_checks(processed.loc[0, "check_results"])
    legacy_checks = [check for check in checks if check.code == "IDENTITY_LEGACY_FALLBACK"]
    assert len(legacy_checks) == 1
    assert legacy_checks[0].result == "fail"
    assert legacy_checks[0].severity == "warning"


def test_build_processed_all_bouts_accepts_explicit_legacy_fallback_in_mixed_frame() -> None:
    """A frame with identity columns may carry explicitly marked historical rows."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[1, "fight_id"] = "-"
    raw_stats.loc[1, "identity_status"] = "legacy_fallback"

    processed, quarantined = build_processed_all_bouts_with_quality(raw_stats, load_athlete_stats())

    assert quarantined.empty
    assert len(processed) == 2
    assert processed["identity_status"].tolist() == ["stable", "legacy_fallback"]
    assert processed["record_state"].tolist() == ["valid", "warning"]
    legacy_checks = deserialize_checks(processed.loc[1, "check_results"])
    assert any(check.code == "IDENTITY_LEGACY_FALLBACK" for check in legacy_checks)


def test_build_processed_decisive_only_carries_fight_and_corner_ids() -> None:
    """Decisive view preserves stable fight IDs and both source corner IDs."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    # Row 0: red wins. Row 1: make it a blue win to test corner orientation.
    raw_stats.loc[1, ["red_fighter_result", "blue_fighter_result"]] = ["L", "W"]
    ath = load_athlete_stats()
    all_bouts = build_processed_all_bouts(raw_stats, ath)
    decisive = build_processed_decisive_only(all_bouts)

    assert "fight_id" in decisive.columns
    assert "event_id" in decisive.columns
    assert "red_corner_id" in decisive.columns
    assert "blue_corner_id" in decisive.columns
    assert "winner_id" in decisive.columns
    assert "loser_id" in decisive.columns
    assert "red_corner" in decisive.columns and "blue_corner" in decisive.columns
    assert "identity_status" in decisive.columns and "record_state" in decisive.columns
    assert "check_results" in decisive.columns
    assert not any(column.startswith("red_fighter_") for column in decisive.columns)
    assert not any(column.startswith("blue_fighter_") for column in decisive.columns)

    red_win_row = decisive.loc[decisive["fight_id"] == "fight00000000000"].iloc[0]
    assert red_win_row["winner"] == "red"
    assert red_win_row["winner_id"] == "red000000000000"
    assert red_win_row["loser_id"] == "blue00000000000"
    assert red_win_row["red_corner_id"] == "red000000000000"
    assert red_win_row["blue_corner_id"] == "blue00000000000"
    assert red_win_row["winner_name"] == raw_stats.loc[0, "red_fighter_name"]
    assert red_win_row["identity_status"] == "stable"

    blue_win_row = decisive.loc[decisive["fight_id"] == "fight00000000001"].iloc[0]
    assert blue_win_row["winner"] == "blue"
    assert blue_win_row["winner_id"] == "blue00000000001"
    assert blue_win_row["loser_id"] == "red000000000001"
    # Source corner IDs stay in original red/blue orientation.
    assert blue_win_row["red_corner_id"] == "red000000000001"
    assert blue_win_row["blue_corner_id"] == "blue00000000001"
    assert blue_win_row["winner_name"] == raw_stats.loc[1, "blue_fighter_name"]


def test_build_merged_stats_scorecards_carries_fight_id_and_excludes_quarantined() -> None:
    """Merged output keeps the stats-side fight_id and drops identity-quarantined rows."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[1, "fight_id"] = ""
    scorecards = pd.DataFrame(
        [
            {
                "red_fighter_name": raw_stats.loc[0, "red_fighter_name"],
                "blue_fighter_name": raw_stats.loc[0, "blue_fighter_name"],
                "event_date": raw_stats.loc[0, "event_date"],
                "red_fighter_total_pts": "49 48 48",
                "blue_fighter_total_pts": "46 47 47",
            }
        ]
    )

    merged = build_merged_stats_scorecards(raw_stats, scorecards)

    assert merged["fight_id"].tolist() == ["fight00000000000"]
    assert merged.loc[0, "event_id"] == "daff32bc96d1eabf"
    assert merged.loc[0, "red_fighter_id"] == "red000000000000"
    assert merged.loc[0, "blue_fighter_id"] == "blue00000000000"
    assert merged.loc[0, "identity_status"] == "stable"
    assert merged.loc[0, "record_state"] == "valid"
    assert merged.loc[0, "red_fighter_total_pts"] == "49 48 48"


def test_processed_outputs_are_deterministic_on_repeated_runs() -> None:
    """Repeated regeneration from the same normalized inputs is stable."""

    raw_stats = _with_identity(load_sample_raw_stats())
    athlete_stats = load_athlete_stats()

    first = build_processed_all_bouts(raw_stats, athlete_stats)
    second = build_processed_all_bouts(raw_stats, athlete_stats)
    pd.testing.assert_frame_equal(first, second)
    pd.testing.assert_frame_equal(
        build_processed_decisive_only(first),
        build_processed_decisive_only(second),
    )


def test_digit_only_fight_and_fighter_ids_are_not_coerced_to_numbers() -> None:
    """Numeric standardization must never mangle source identifiers."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(1).copy()
    raw_stats.loc[0, "fight_id"] = "1234567890123456"
    raw_stats.loc[0, "red_fighter_id"] = "1111111111111111"
    raw_stats.loc[0, "blue_fighter_id"] = "2222222222222222"

    processed = build_processed_all_bouts(raw_stats, load_athlete_stats())

    assert processed.loc[0, "fight_id"] == "1234567890123456"
    assert processed.loc[0, "red_fighter_id"] == "1111111111111111"
    assert processed.loc[0, "blue_fighter_id"] == "2222222222222222"


def test_build_processed_all_bouts_quarantines_impossible_stats() -> None:
    """Impossible landed/attempted and percentage values leave trusted output."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[0, "red_fighter_sig_str"] = "99 of 12"
    raw_stats.loc[0, "red_fighter_sig_str_pct"] = "150"

    processed, quarantined = build_processed_all_bouts_with_quality(
        raw_stats, load_athlete_stats()
    )

    assert processed["fight_id"].tolist() == ["fight00000000001"]
    assert len(quarantined) == 1
    rejected = quarantined.iloc[0]
    assert rejected["fight_id"] == "fight00000000000"
    assert rejected["record_state"] == "quarantined"
    assert rejected["identity_status"] == "stable"
    assert rejected["red_fighter_sig_str"] == "99 of 12"
    assert rejected["red_fighter_sig_str_pct"] == "150"
    checks = deserialize_checks(rejected["check_results"])
    failed = {check.code for check in checks if check.result == "fail"}
    assert {"LANDED_LE_ATTEMPTED", "PERCENTAGE_IN_RANGE"}.issubset(failed)
    for check in checks:
        assert check.code in CHECK_DEFINITIONS
        assert check.severity == check_severity(check.code).value


def test_build_processed_all_bouts_quarantines_invalid_outcome_markers_without_raising() -> None:
    """Unsupported result pairs become machine-readable quarantine rows."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[0, ["red_fighter_result", "blue_fighter_result"]] = ["W", "W"]

    processed, quarantined = build_processed_all_bouts_with_quality(
        raw_stats, load_athlete_stats()
    )

    assert processed["fight_id"].tolist() == ["fight00000000001"]
    assert len(quarantined) == 1
    rejected = quarantined.iloc[0]
    assert rejected["identity_status"] == "stable"
    assert rejected["record_state"] == "quarantined"
    assert rejected["red_fighter_result"] == "W"
    assert rejected["blue_fighter_result"] == "W"
    checks = deserialize_checks(rejected["check_results"])
    failed = {check.code for check in checks if check.result == "fail"}
    assert "RESULT_MARKER_SUPPORTED" in failed
    assert any(check.code == "RESULT_MARKER_SUPPORTED" and check.severity == "hard" for check in checks)

    conflicting = _with_identity(load_sample_raw_stats()).head(1).copy()
    conflicting["fight_outcome"] = "red_win"
    conflicting.loc[0, ["red_fighter_result", "blue_fighter_result"]] = ["W", "W"]
    processed_conflict, quarantined_conflict = build_processed_all_bouts_with_quality(
        conflicting, load_athlete_stats()
    )
    assert processed_conflict.empty
    assert len(quarantined_conflict) == 1
    conflict_checks = deserialize_checks(
        quarantined_conflict.iloc[0]["check_results"]
    )
    assert any(
        check.code == "RESULT_MARKER_SUPPORTED" and check.result == "fail"
        for check in conflict_checks
    )


@pytest.mark.parametrize("placeholder", ["nan", "None", "null"])
def test_build_processed_all_bouts_rejects_placeholder_ids_on_new_rows(
    placeholder: str,
) -> None:
    """New rows with placeholder string IDs are quarantined, never trusted."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(1).copy()
    raw_stats.loc[0, "fight_id"] = placeholder

    processed, quarantined = build_processed_all_bouts_with_quality(
        raw_stats, load_athlete_stats()
    )

    assert processed.empty
    assert len(quarantined) == 1
    rejected = quarantined.iloc[0]
    assert rejected["identity_status"] == "invalid"
    assert rejected["record_state"] == "quarantined"
    checks = deserialize_checks(rejected["check_results"])
    assert any(
        check.code == "FIGHT_ID_REQUIRED"
        and check.result == "fail"
        and check.severity == "hard"
        for check in checks
    )


def test_build_processed_all_bouts_publishes_canonical_quality_columns() -> None:
    """Published and quarantined frames use the shared fidelity_contract schema."""

    raw_stats = _with_identity(load_sample_raw_stats()).head(2).copy()
    raw_stats.loc[0, "red_fighter_sig_str"] = "99 of 12"
    raw_stats.loc[0, "red_fighter_sig_str_pct"] = "150"

    processed, quarantined = build_processed_all_bouts_with_quality(
        raw_stats, load_athlete_stats()
    )

    assert not processed.empty
    assert not quarantined.empty
    for frame in (processed, quarantined):
        for column in QUALITY_COLUMNS:
            assert column in frame.columns
        for payload in frame["check_results"]:
            checks = deserialize_checks(payload)
            assert checks
            for check in checks:
                assert check.code in CHECK_DEFINITIONS
                assert check.severity == check_severity(check.code).value
    assert set(processed["record_state"]) <= {"valid", "warning"}
    assert set(quarantined["record_state"]) == {"quarantined"}
