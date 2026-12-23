"""End-to-end fixture tests for the auditable dataset release pipeline."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
import pytest

from src.data_processing.fidelity_contract import (
    QUARANTINE_COLUMNS,
    RECORD_STATE_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
)
from src.data_processing.release_pipeline import (
    CERTIFIED_ROUND_COLUMNS,
    ROUND_SOURCE_COLUMNS,
    UNIFIED_QUARANTINE_COLUMNS,
    QualityAccountingError,
    ReleaseResult,
    regenerate_release,
    validate_quality_summary,
    validate_quality_summary_file,
)
from src.data_processing.stats_processing import DatasetPaths


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_DIR = PROJECT_ROOT / "data/scorecards/benchmark/v1"

RED_ROUND_DEFAULT: dict[str, Any] = {
    "KD": 1,
    "sig_str": "4 of 8",
    "sig_str_pct": "50",
    "total_str": "5 of 10",
    "TD": "1 of 2",
    "TD_pct": "50",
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
BLUE_ROUND_DEFAULT: dict[str, Any] = {
    "KD": 0,
    "sig_str": "2 of 6",
    "sig_str_pct": "33",
    "total_str": "3 of 8",
    "TD": "0 of 2",
    "TD_pct": "0",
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
BREAKDOWN_PARTS = ("head", "body", "leg", "distance", "clinch", "ground")


def _parse_pair(value: str) -> tuple[int, int]:
    landed, attempted = value.split(" of ")
    return int(landed), int(attempted)


def _parse_control(value: str) -> int:
    minutes, seconds = value.split(":")
    return int(minutes) * 60 + int(seconds)


def _format_control(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _round_metrics(
    round_number: int,
    fight_id: str,
    context: dict[str, Any],
    *,
    red: dict[str, Any] | None = None,
    blue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "fight_id": fight_id,
        "round_number": round_number,
        "round_label": f"Round {round_number}",
        "round_table_status": "present",
        **context,
    }
    for corner, defaults, overrides in (
        ("red", RED_ROUND_DEFAULT, red),
        ("blue", BLUE_ROUND_DEFAULT, blue),
    ):
        values = dict(defaults)
        values.update(overrides or {})
        for key, value in values.items():
            row[f"{corner}_fighter_{key}"] = value
    return row


def _fight_context(
    fight_id: str,
    red_name: str,
    blue_name: str,
    *,
    event_date: str = "01/05/2021",
    prefix: str | None = None,
) -> dict[str, Any]:
    slug = prefix or fight_id
    return {
        "fight_id": fight_id,
        "event_id": "event-001",
        "red_fighter_id": f"red-{slug}",
        "blue_fighter_id": f"blue-{slug}",
        "fight_url": f"http://ufcstats.com/fight-details/{fight_id}",
        "event_url": "http://ufcstats.com/event-details/event-001",
        "red_fighter_url": f"http://ufcstats.com/fighter-details/red-{slug}",
        "blue_fighter_url": f"http://ufcstats.com/fighter-details/blue-{slug}",
        "red_corner": "red",
        "blue_corner": "blue",
        "source_provider": "ufcstats",
        "event_name": "UFC Test Event",
        "event_date": event_date,
        "event_location": "Test City, USA",
        "red_fighter_name": red_name,
        "blue_fighter_name": blue_name,
        "red_fighter_nickname": "",
        "blue_fighter_nickname": "",
        "referee": "Test Referee",
        "details": "",
        "bout_type": "Lightweight Bout",
        "bonus": "-",
    }


def _fight_total_from_rounds(
    context: dict[str, Any],
    round_rows: list[dict[str, Any]],
    *,
    red_result: str = "W",
    blue_result: str = "L",
    fight_outcome: str = "red_win",
    method: str = "Decision - Unanimous",
    finish_round: int = 3,
    time: str = "5:00",
    time_format: str = "3 Rnd (5-5-5)",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        **context,
        "identity_status": "",
        "red_fighter_result": red_result,
        "blue_fighter_result": blue_result,
        "fight_outcome": fight_outcome,
        "method": method,
        "round": finish_round,
        "time": time,
        "time_format": time_format,
    }
    for corner in ("red", "blue"):
        prefix = f"{corner}_fighter_"
        row[f"{prefix}KD"] = sum(
            int(round_row[f"{prefix}KD"]) for round_row in round_rows
        )
        row[f"{prefix}sub_att"] = sum(
            int(round_row[f"{prefix}sub_att"]) for round_row in round_rows
        )
        row[f"{prefix}rev"] = sum(
            int(round_row[f"{prefix}rev"]) for round_row in round_rows
        )
        row[f"{prefix}ctrl"] = _format_control(
            sum(
                _parse_control(round_row[f"{prefix}ctrl"])
                for round_row in round_rows
            )
        )
        for suffix in PAIR_SUFFIXES:
            landed = sum(
                _parse_pair(round_row[f"{prefix}{suffix}"])[0]
                for round_row in round_rows
            )
            attempted = sum(
                _parse_pair(round_row[f"{prefix}{suffix}"])[1]
                for round_row in round_rows
            )
            row[f"{prefix}{suffix}"] = f"{landed} of {attempted}"
        sig_landed, sig_attempted = _parse_pair(row[f"{prefix}sig_str"])
        row[f"{prefix}sig_str_pct"] = (
            str((100 * sig_landed) // sig_attempted) if sig_attempted else "0"
        )
        td_landed, td_attempted = _parse_pair(row[f"{prefix}TD"])
        row[f"{prefix}TD_pct"] = (
            str((100 * td_landed) // td_attempted) if td_attempted else "0"
        )
        for part in BREAKDOWN_PARTS:
            part_landed, _ = _parse_pair(row[f"{prefix}sig_str_{part}"])
            row[f"{prefix}sig_str_{part}_pct"] = (
                str((100 * part_landed) // sig_landed) if sig_landed else "-"
            )
    row.update(overrides or {})
    return row


def _make_three_round_fight(
    fight_id: str,
    red_name: str,
    blue_name: str,
    *,
    round_count: int = 3,
    overrides: dict[str, Any] | None = None,
    red_result: str = "W",
    blue_result: str = "L",
    fight_outcome: str = "red_win",
    method: str = "Decision - Unanimous",
    finish_round: int = 3,
    time: str = "5:00",
    time_format: str = "3 Rnd (5-5-5)",
    red_round_overrides: dict[str, Any] | None = None,
    blue_round_overrides: dict[str, Any] | None = None,
    emitted_round_count: int | None = None,
    event_date: str = "01/05/2021",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    context_source = _fight_context(
        fight_id, red_name, blue_name, event_date=event_date
    )
    round_context = {
        key: context_source[key]
        for key in (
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
    }
    all_rounds = [
        _round_metrics(
            round_number,
            fight_id,
            round_context,
            red=red_round_overrides,
            blue=blue_round_overrides,
        )
        for round_number in range(1, round_count + 1)
    ]
    emitted = (
        all_rounds[:emitted_round_count]
        if emitted_round_count is not None
        else all_rounds
    )
    total = _fight_total_from_rounds(
        context_source,
        all_rounds,
        red_result=red_result,
        blue_result=blue_result,
        fight_outcome=fight_outcome,
        method=method,
        finish_round=finish_round,
        time=time,
        time_format=time_format,
        overrides=overrides,
    )
    return total, emitted


def _make_scorecard(
    scorecard_id: str,
    red_name: str,
    blue_name: str,
    red_pts: str,
    blue_pts: str,
    *,
    event_date: str = "01/05/2021",
) -> dict[str, Any]:
    return {
        "scorecard_id": scorecard_id,
        "red_fighter_name": red_name,
        "blue_fighter_name": blue_name,
        "event_date": event_date,
        "red_fighter_total_pts": red_pts,
        "blue_fighter_total_pts": blue_pts,
        "source_image": f"images/{scorecard_id}.jpg",
        "source_url": f"https://www.ufc.com/scorecards/{scorecard_id}.jpg",
        "parser_version": "test-ocr-v1",
    }


def _athlete_details(names: set[str]) -> pd.DataFrame:
    rows = [
        {
            "fighter_name": name.title(),
            "Height": "6' 0\"",
            "Weight": "155 lbs.",
            "Reach": "72\"",
            "Stance": "Orthodox",
            "DOB": "Jan 01, 1990",
            "SLpM": "0",
            "Str_Acc": "0%",
            "SApM": "0",
            "Str_Def": "0%",
            "TD_Avg": "0",
            "TD_Acc": "0%",
            "TD_Def": "0%",
            "Sub_Avg": "0",
        }
        for name in sorted(names)
    ]
    return pd.DataFrame(rows)


def _build_fixture_inputs() -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
]:
    fight_totals: list[dict[str, Any]] = []
    round_rows: list[dict[str, Any]] = []

    # 1. Valid complete 3-round decision + direct scorecard.
    total, rounds = _make_three_round_fight(
        "fight-valid", "ALPHA RED", "BETA BLUE"
    )
    fight_totals.append(total)
    round_rows.extend(rounds)

    # 2. Valid early finish (1 observed round), blue win, reversed scorecard.
    early_context = _fight_context("fight-early", "GAMMA RED", "DELTA BLUE")
    early_round_ctx = {
        key: early_context[key]
        for key in (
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
    }
    early_rounds = [_round_metrics(1, "fight-early", early_round_ctx)]
    early_total = _fight_total_from_rounds(
        early_context,
        early_rounds,
        red_result="L",
        blue_result="W",
        fight_outcome="blue_win",
        method="KO/TKO",
        finish_round=1,
        time="3:20",
        time_format="3 Rnd (5-5-5)",
    )
    fight_totals.append(early_total)
    round_rows.extend(early_rounds)

    # 3. Invalid fight-total metric with independently valid round evidence.
    bad_total, bad_rounds = _make_three_round_fight(
        "fight-bad-total",
        "EPSILON RED",
        "ZETA BLUE",
        overrides={"red_fighter_KD": "bad"},
    )
    fight_totals.append(bad_total)
    round_rows.extend(bad_rounds)

    # 4. Exact round-to-total contradiction: symmetric quarantine.
    mismatch_total, mismatch_rounds = _make_three_round_fight(
        "fight-mismatch",
        "ETA RED",
        "THETA BLUE",
        overrides={"red_fighter_KD": 99},
    )
    fight_totals.append(mismatch_total)
    round_rows.extend(mismatch_rounds)

    # 5. Incomplete round set (missing expected round 3); malformed scorecard.
    incomplete_total, incomplete_rounds = _make_three_round_fight(
        "fight-incomplete",
        "IOTA RED",
        "KAPPA BLUE",
        emitted_round_count=2,
    )
    fight_totals.append(incomplete_total)
    round_rows.extend(incomplete_rounds)

    # 6. Locally invalid round row: whole set excluded, fight total warning.
    invalid_round_total, invalid_rounds = _make_three_round_fight(
        "fight-invalid-round",
        "LAMBDA RED",
        "MU BLUE",
    )
    invalid_rounds[1]["red_fighter_TD"] = "3 of 1"
    fight_totals.append(invalid_round_total)
    round_rows.extend(invalid_rounds)

    # 7. No per-round table for stable fight -> warning/unavailable.
    no_table_total, _ = _make_three_round_fight(
        "fight-no-table", "NU RED", "XI BLUE"
    )
    fight_totals.append(no_table_total)

    # 8. Draw preserved in all-bouts, excluded from decisive-only.
    draw_total, _ = _make_three_round_fight(
        "fight-draw",
        "OMICRON RED",
        "PI BLUE",
        red_result="D",
        blue_result="D",
        fight_outcome="draw",
    )
    fight_totals.append(draw_total)

    # 9. No-contest preserved; identical duplicate coalesces in processed view.
    no_contest_total, _ = _make_three_round_fight(
        "fight-no-contest",
        "RHO RED",
        "SIGMA BLUE",
        red_result="NC",
        blue_result="NC",
        fight_outcome="no_contest",
        method="Could Not Continue",
    )
    fight_totals.append(no_contest_total)
    fight_totals.append(copy.deepcopy(no_contest_total))

    # 10. Explicit pre-ID legacy fallback row stays visible with warning.
    legacy_total, _ = _make_three_round_fight(
        "fight-legacy", "TAU RED", "UPSILON BLUE"
    )
    legacy_total.update(
        {
            "fight_id": "",
            "event_id": "",
            "red_fighter_id": "",
            "blue_fighter_id": "",
            "fight_url": "",
            "event_url": "",
            "red_fighter_url": "",
            "blue_fighter_url": "",
            "identity_status": "legacy_fallback",
        }
    )
    fight_totals.append(legacy_total)

    # 11. New row missing a valid stable fight_id -> hard quarantine.
    missing_id_total, _ = _make_three_round_fight(
        "fight-missing-id", "PHI RED", "CHI BLUE"
    )
    missing_id_total["fight_id"] = ""
    missing_id_total["identity_status"] = ""
    fight_totals.append(missing_id_total)

    raw_fights = pd.DataFrame(fight_totals)
    raw_rounds = pd.DataFrame(round_rows)
    # Preserve every CANONICAL round input column where the fixture uses it.
    for column in ROUND_SOURCE_COLUMNS:
        if column not in raw_rounds.columns:
            raw_rounds[column] = None
    raw_rounds = raw_rounds.loc[:, list(ROUND_SOURCE_COLUMNS)]

    scorecards = pd.DataFrame(
        [
            _make_scorecard(
                "sc-valid-direct",
                "ALPHA RED",
                "BETA BLUE",
                "49 48 48",
                "46 47 47",
            ),
            _make_scorecard(
                "sc-early-reversed",
                "DELTA BLUE",
                "GAMMA RED",
                "49 48 48",
                "46 47 47",
            ),
            _make_scorecard(
                "sc-incomplete-malformed",
                "IOTA RED",
                "KAPPA BLUE",
                "49 abc 48",
                "46 47 47",
            ),
            _make_scorecard(
                "sc-unmatched",
                "NOBODY ONE",
                "NOBODY TWO",
                "49 48 48",
                "46 47 47",
            ),
        ]
    )
    athlete_names = set(raw_fights["red_fighter_name"]).union(
        raw_fights["blue_fighter_name"]
    )
    athlete_names.discard("")
    details = _athlete_details(athlete_names)
    return raw_fights, raw_rounds, scorecards, details


def _write_fixture_project(root: Path) -> None:
    raw_fights, raw_rounds, scorecards, details = _build_fixture_inputs()
    stats_dir = root / "data/stats"
    stats_dir.mkdir(parents=True, exist_ok=True)
    raw_fights.to_csv(stats_dir / "stats_raw.csv", sep=";", index=False)
    raw_rounds.to_csv(stats_dir / "stats_rounds_raw.csv", sep=";", index=False)

    external_dir = root / "data/external_data"
    external_dir.mkdir(parents=True, exist_ok=True)
    details.to_csv(
        external_dir / "raw_fighter_details.csv", sep=",", index=False
    )

    scorecards_dir = root / "data/scorecards/OCR_parsed_scorecards"
    scorecards_dir.mkdir(parents=True, exist_ok=True)
    scorecards.to_csv(scorecards_dir / "SCORECARDS.csv", sep=";", index=False)

    shutil.copytree(
        BENCHMARK_DIR,
        root / "data/scorecards/benchmark/v1",
    )


@pytest.fixture(scope="module")
def fixture_release(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, ReleaseResult]:
    root = tmp_path_factory.mktemp("release-fixture")
    _write_fixture_project(root)
    result = regenerate_release(DatasetPaths(project_root=root))
    return root, result


def _output_files(root: Path) -> dict[str, bytes]:
    paths = DatasetPaths(project_root=root)
    files = {
        "all_bouts": paths.processed_all_bouts,
        "decisive": paths.processed_stats,
        "per_round": paths.processed_rounds,
        "merged": paths.merged_stats_scorecards,
        "raw_fight_totals": paths.raw_fight_totals_snapshot,
        "raw_rounds": paths.raw_rounds_snapshot,
        "raw_scorecards": paths.raw_scorecards_snapshot,
        "quarantine": paths.quarantine,
        "quality_summary": paths.quality_summary,
        "benchmark_report": paths.benchmark_report,
    }
    return {name: path.read_bytes() for name, path in files.items()}


def test_release_pipeline_regenerates_every_artifact_and_reconciles(
    fixture_release: tuple[Path, ReleaseResult],
) -> None:
    root, result = fixture_release
    paths = DatasetPaths(project_root=root)

    expected_paths = [
        paths.processed_all_bouts,
        paths.processed_stats,
        paths.processed_rounds,
        paths.merged_stats_scorecards,
        paths.raw_fight_totals_snapshot,
        paths.raw_rounds_snapshot,
        paths.raw_scorecards_snapshot,
        paths.quarantine,
        paths.quality_summary,
        paths.benchmark_report,
    ]
    assert all(path.is_file() for path in expected_paths)

    # Raw source evidence is copied byte-for-byte.
    assert paths.raw_fight_totals_snapshot.read_bytes() == paths.raw_stats.read_bytes()
    assert (
        paths.raw_rounds_snapshot.read_bytes() == paths.raw_rounds.read_bytes()
    )
    assert (
        paths.raw_scorecards_snapshot.read_bytes()
        == paths.scorecards.read_bytes()
    )
    summary = json.loads(paths.quality_summary.read_text(encoding="utf-8"))
    validate_quality_summary_file(paths.quality_summary)
    assert summary["accounting"]["reconciled"] is True
    validate_quality_summary(summary)

    all_bouts = pd.read_csv(
        paths.processed_all_bouts, sep=";", keep_default_na=False
    )
    decisive = pd.read_csv(paths.processed_stats, sep=";", keep_default_na=False)
    per_round = pd.read_csv(
        paths.processed_rounds, sep=";", keep_default_na=False
    )
    merged = pd.read_csv(paths.merged_stats_scorecards, keep_default_na=False)
    quarantine = pd.read_csv(paths.quarantine, sep=";", keep_default_na=False)

    assert list(per_round.columns) == list(CERTIFIED_ROUND_COLUMNS)
    assert list(quarantine.columns) == list(UNIFIED_QUARANTINE_COLUMNS)
    assert set(QUARANTINE_COLUMNS).issubset(quarantine.columns)

    # Trusted all-bouts: warning and valid rows ship; hard failures do not.
    trusted_ids = set(all_bouts["fight_id"])
    assert "fight-valid" in trusted_ids
    assert "fight-early" in trusted_ids
    assert "fight-incomplete" in trusted_ids
    assert "fight-invalid-round" in trusted_ids
    assert "fight-no-table" in trusted_ids
    assert "fight-draw" in trusted_ids
    assert "fight-no-contest" in trusted_ids
    assert "fight-bad-total" not in trusted_ids
    assert "fight-mismatch" not in trusted_ids
    assert "fight-missing-id" not in trusted_ids
    assert len(all_bouts) == 8
    assert len(decisive) == 6

    # Warning fight totals remain visible with causes and round status.
    incomplete_row = all_bouts.loc[all_bouts["fight_id"] == "fight-incomplete"].iloc[0]
    assert incomplete_row[RECORD_STATE_COLUMN] == "warning"
    assert (
        incomplete_row[ROUND_RECONCILIATION_STATUS_COLUMN] == "incomplete"
    )
    no_table_row = all_bouts.loc[all_bouts["fight_id"] == "fight-no-table"].iloc[0]
    assert no_table_row[RECORD_STATE_COLUMN] == "warning"
    assert no_table_row[ROUND_RECONCILIATION_STATUS_COLUMN] == "unavailable"
    assert "ROUND_TABLE_MISSING" in no_table_row["check_results"]
    legacy_rows = all_bouts.loc[all_bouts["fight_id"] == ""]
    assert len(legacy_rows) == 1
    assert legacy_rows.iloc[0]["identity_status"] == "legacy_fallback"
    assert legacy_rows.iloc[0][RECORD_STATE_COLUMN] == "warning"
    assert set(all_bouts["fight_outcome"]) == {
        "red_win",
        "blue_win",
        "draw",
        "no_contest",
    }

    # Certified per-round output: only complete reconciled sets; local bad
    # total keeps independently valid rounds with warning.
    assert set(per_round["fight_id"]) == {
        "fight-valid",
        "fight-early",
        "fight-bad-total",
    }
    assert len(per_round) == 7
    assert "fight-incomplete" not in set(per_round["fight_id"])
    assert "fight-invalid-round" not in set(per_round["fight_id"])
    assert "fight-mismatch" not in set(per_round["fight_id"])
    bad_total_rounds = per_round.loc[per_round["fight_id"] == "fight-bad-total"]
    assert set(bad_total_rounds[ROUND_RECONCILIATION_STATUS_COLUMN]) == {
        "reconciled_with_not_checked"
    }
    assert set(bad_total_rounds[RECORD_STATE_COLUMN]) == {"warning"}
    valid_round = per_round.loc[
        (per_round["fight_id"] == "fight-valid")
        & (per_round["round_number"] == 1)
    ].iloc[0]
    assert int(valid_round["red_fighter_sig_str_landed"]) == 4
    assert int(valid_round["red_fighter_ctrl"]) == 90
    assert valid_round["red_fighter_sig_str_pct_state"] == "recomputed"
    early_round = per_round.loc[per_round["fight_id"] == "fight-early"]
    assert len(early_round) == 1
    assert int(early_round.iloc[0]["round_number"]) == 1

    # Merged scorecards: all trusted fights kept; accepted, reversed, and
    # quarantined attachment states are explicit.
    assert len(merged) == len(all_bouts) == 8
    merged_by_id = merged.set_index("fight_id")
    assert merged_by_id.loc["fight-valid", "scorecard_attachment_status"] == "attached"
    assert merged_by_id.loc["fight-valid", "scorecard_orientation"] == "direct"
    assert merged_by_id.loc["fight-valid", "red_fighter_total_pts"] == "49 48 48"
    assert merged_by_id.loc["fight-valid", "blue_fighter_total_pts"] == "46 47 47"
    assert merged_by_id.loc["fight-early", "scorecard_attachment_status"] == "attached"
    assert merged_by_id.loc["fight-early", "scorecard_orientation"] == "reversed"
    assert merged_by_id.loc["fight-early", "red_fighter_total_pts"] == "46 47 47"
    assert merged_by_id.loc["fight-early", "blue_fighter_total_pts"] == "49 48 48"
    assert (
        merged_by_id.loc["fight-incomplete", "scorecard_attachment_status"]
        == "quarantined"
    )
    assert merged_by_id.loc["fight-incomplete", "scorecard_match_status"] == "unique"
    assert "SCORECARD_JUDGE_TOTALS_VALID" in (
        merged_by_id.loc["fight-incomplete", "scorecard_quarantine_codes"]
    )
    assert merged_by_id.loc["fight-no-table", "scorecard_attachment_status"] == "absent"
    # Malformed/unmatched scorecard failures never removed trusted stats rows.
    assert "fight-incomplete" in trusted_ids

    # Unified quarantine preserves fight totals, every round in a bad set,
    # originating provenance, stable codes, and propagation targets.
    record_types = set(quarantine["record_type"])
    assert record_types == {"fight_total", "round_set", "scorecard_attachment"}
    mismatch_round_entries = quarantine.loc[
        (quarantine["record_type"] == "round_set")
        & (quarantine["record_key"] == "fight-mismatch")
    ]
    assert len(mismatch_round_entries) >= 1
    assert {
        entry["check_code"] for entry in mismatch_round_entries.to_dict("records")
    } >= {"ROUND_TOTAL_RECONCILIATION"}
    mismatch_observed = json.loads(
        mismatch_round_entries.iloc[0]["observed"]
    )
    assert len(mismatch_observed["rounds"]) == 3
    mismatch_total_entries = quarantine.loc[
        (quarantine["record_type"] == "fight_total")
        & (quarantine["record_key"] == "fight-mismatch")
    ]
    assert len(mismatch_total_entries) == 1
    assert "ROUND_TOTAL_RECONCILIATION" in set(
        mismatch_total_entries["check_code"]
    )
    mismatch_total_observed = json.loads(
        mismatch_total_entries.iloc[0]["observed"]
    )
    assert str(mismatch_total_observed["fight_total"]["red_fighter_KD"]) == "99"

    incomplete_entries = quarantine.loc[
        (quarantine["record_type"] == "round_set")
        & (quarantine["record_key"] == "fight-incomplete")
    ]
    assert len(incomplete_entries) == 1
    assert len(json.loads(incomplete_entries.iloc[0]["observed"])["rounds"]) == 2
    invalid_round_entries = quarantine.loc[
        (quarantine["record_type"] == "round_set")
        & (quarantine["record_key"] == "fight-invalid-round")
    ]
    assert len(json.loads(invalid_round_entries.iloc[0]["observed"])["rounds"]) == 3
    assert invalid_round_entries.iloc[0]["propagation_target"] == "certified_per_round"
    scorecard_entries = quarantine.loc[
        quarantine["record_type"] == "scorecard_attachment"
    ]
    assert set(scorecard_entries["scorecard_id"]) == {
        "sc-incomplete-malformed",
        "sc-unmatched",
    }
    assert all(bool(value) for value in scorecard_entries["source_image"])
    assert all(bool(value) for value in scorecard_entries["source_url"])

    # Quality summary reconciles every grain and reports coverage.
    ft = summary["fight_totals"]
    assert ft["raw_observations"] == 12
    assert ft["coalesced_identical_duplicates"] == 1
    assert ft["annotated_records"] == 11
    assert ft["trusted_records"] == 8
    assert ft["valid_records"] == 2
    assert ft["warning_records"] == 6
    assert ft["quarantined_records"] == 3
    assert ft["output_all_bouts_rows"] == 8
    assert ft["output_decisive_rows"] == 6
    assert ft["output_merged_rows"] == 8
    assert ft["duplicate_fight_id_observations"] == 2
    assert ft["duplicate_fight_id_groups"] == 1
    assert ft["identity_status_counts"]["legacy_fallback"] == 1
    assert ft["identity_status_counts"]["invalid"] == 1

    rs = summary["round_sets"]
    assert rs["raw_round_observations"] == 15
    assert rs["certified_round_rows"] == 7
    assert rs["certified_output_rows"] == 7
    assert rs["certified_round_sets"] == 3
    assert rs["coalesced_identical_round_duplicates"] == 0
    assert rs["uncertified_round_rows"] == 8
    assert rs["round_reconciliation_status_counts"] == {
        "reconciled": 2,
        "reconciled_with_not_checked": 1,
        "unavailable": 4,
        "incomplete": 1,
        "invalid": 2,
        "mismatch": 1,
    }

    sc = summary["scorecards"]
    assert sc["raw_observations"] == 4
    assert sc["accepted_attached"] == 2
    assert sc["quarantined_observations"] == 2
    assert sc["coalesced_identical_duplicates"] == 0
    assert sc["match_status_counts"] == {
        "unique": 3,
        "unmatched": 1,
        "ambiguous": 0,
        "unavailable": 0,
    }
    assert sc["attachment_status_counts"] == {
        "attached": 2,
        "absent": 5,
        "quarantined": 1,
    }
    assert sc["orientation_counts"] == {"direct": 1, "reversed": 1}

    q = summary["quarantine"]
    assert q["entries_by_record_type"] == {
        "fight_total": 5,
        "round_set": 3,
        "scorecard_attachment": 2,
    }
    assert q["entries_total"] == 10
    assert q["distinct_fight_total_keys"] == 3
    assert q["distinct_round_set_keys"] == 3
    assert q["distinct_scorecard_ids"] == 2

    checks = summary["checks"]
    assert checks["failures_by_code"]["ROUND_TABLE_MISSING"] == {
        "hard": 0,
        "warning": 4,
        "total": 4,
    }
    assert checks["failures_by_code"]["ROUND_TOTAL_RECONCILIATION"]["hard"] >= 1
    assert checks["failures_by_code"]["ROUND_SEQUENCE_COMPLETE"]["hard"] == 1
    assert checks["failures_by_code"]["SCORECARD_MATCH_UNIQUE"]["hard"] == 1

    # OCR benchmark is evaluated from the versioned fixtures and matches the
    # tracked deterministic report bytes.
    benchmark = summary["ocr_benchmark"]
    assert benchmark["sample_record_count"] == 16
    assert benchmark["field_observation_count"] == 80
    assert benchmark["overall_field_agreement"]["total"] == 80
    assert benchmark["whole_record_agreement"]["total"] == 16
    assert benchmark["confidence_interval"]["method"] == "wilson_score"
    assert paths.benchmark_report.read_bytes() == (
        BENCHMARK_DIR / "report.json"
    ).read_bytes()


def test_repeated_release_regeneration_is_byte_stable(
    fixture_release: tuple[Path, ReleaseResult],
) -> None:
    root, _result = fixture_release
    before = _output_files(root)
    regenerate_release(DatasetPaths(project_root=root))
    after = _output_files(root)
    assert after == before


def test_decisive_only_is_derived_from_trusted_all_bouts_with_ids(
    fixture_release: tuple[Path, ReleaseResult],
) -> None:
    root, result = fixture_release
    all_bouts = result.trusted_all_bouts
    decisive = result.decisive_only

    expected_rows = all_bouts.loc[
        all_bouts["fight_outcome"].isin({"red_win", "blue_win"})
    ]
    assert len(decisive) == len(expected_rows) == 6
    expected_stable_ids = set(expected_rows["fight_id"].dropna()) - {None}
    assert set(decisive["fight_id"].dropna()) == expected_stable_ids
    assert "fight-bad-total" not in set(decisive["fight_id"])
    assert "fight-mismatch" not in set(decisive["fight_id"])
    assert "fight-draw" not in set(decisive["fight_id"])
    assert "fight-no-contest" not in set(decisive["fight_id"])

    for column in (
        "fight_id",
        "event_id",
        "red_corner_id",
        "blue_corner_id",
        "winner_id",
        "loser_id",
    ):
        assert column in decisive.columns
    row = decisive.loc[decisive["fight_id"] == "fight-early"].iloc[0]
    assert row["winner"] == "blue"
    assert row["winner_id"] == "blue-fight-early"
    assert row["loser_id"] == "red-fight-early"
    assert row["red_corner_id"] == "red-fight-early"
    assert row["blue_corner_id"] == "blue-fight-early"
    # Warning identities still flow through the same decisive projection.
    warning_ids = set(decisive["fight_id"]) & set(
        all_bouts.loc[all_bouts["record_state"] == "warning", "fight_id"]
    )
    assert "fight-incomplete" in warning_ids
    assert set(decisive["record_state"]) <= {"valid", "warning"}


def test_quality_accounting_mismatch_fails_release_validation(
    fixture_release: tuple[Path, ReleaseResult],
) -> None:
    _root, result = fixture_release
    summary = copy.deepcopy(result.quality_summary)
    validate_quality_summary(summary)

    corrupted = copy.deepcopy(summary)
    corrupted["fight_totals"]["trusted_records"] += 1
    with pytest.raises(QualityAccountingError, match="trusted_records"):
        validate_quality_summary(corrupted)

    corrupted_quarantine = copy.deepcopy(summary)
    corrupted_quarantine["quarantine"]["entries_total"] += 1
    with pytest.raises(QualityAccountingError, match="quarantine"):
        validate_quality_summary(corrupted_quarantine)

    corrupted_benchmark = copy.deepcopy(summary)
    corrupted_benchmark["ocr_benchmark"]["sample_record_count"] = 17
    with pytest.raises(QualityAccountingError, match="ocr_benchmark"):
        validate_quality_summary(corrupted_benchmark)

    corrupted_accounting = copy.deepcopy(summary)
    corrupted_accounting["accounting"]["reconciled"] = False
    with pytest.raises(QualityAccountingError, match="reconciled"):
        validate_quality_summary(corrupted_accounting)


def test_quality_summary_file_validation_rejects_corrupted_file(
    fixture_release: tuple[Path, ReleaseResult],
    tmp_path: Path,
) -> None:
    root, _result = fixture_release
    summary = json.loads(
        DatasetPaths(project_root=root).quality_summary.read_text(encoding="utf-8")
    )
    summary["scorecards"]["raw_observations"] = 999
    bad_path = tmp_path / "quality_summary.json"
    bad_path.write_text(json.dumps(summary), encoding="utf-8")
    with pytest.raises(QualityAccountingError):
        validate_quality_summary_file(bad_path)


def test_dataset_paths_scorecards_supports_lowercase_fallback(
    tmp_path: Path,
) -> None:
    paths = DatasetPaths(project_root=tmp_path)
    assert paths.raw_stats == tmp_path / "data/stats/stats_raw.csv"
    assert paths.processed_all_bouts == (
        tmp_path / "data/stats/stats_processed_all_bouts.csv"
    )
    assert paths.scorecards.name == "SCORECARDS.csv"
    assert paths.scorecards.parent == (
        tmp_path / "data/scorecards/OCR_parsed_scorecards"
    )

    lowercase = tmp_path / "data/scorecards/OCR_parsed_scorecards/scorecards.csv"
    lowercase.parent.mkdir(parents=True, exist_ok=True)
    lowercase.write_text(
        "red_fighter_name;blue_fighter_name;event_date;"
        "red_fighter_total_pts;blue_fighter_total_pts\n",
        encoding="utf-8",
    )
    resolved = paths.scorecards
    assert resolved.is_file()
    assert resolved.read_text(encoding="utf-8").startswith("red_fighter_name")
