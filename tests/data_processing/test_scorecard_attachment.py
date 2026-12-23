"""Fixture tests for the audited scorecard attachment boundary (Issue #21)."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pandas as pd  # type: ignore[import-untyped]
import pytest

from src.data_processing.scorecard_attachment import (
    ATTACHMENT_COLUMNS,
    ATTACHMENT_STATUS_ABSENT,
    ATTACHMENT_STATUS_ATTACHED,
    ATTACHMENT_STATUS_QUARANTINED,
    CHECK_COLUMNS,
    CHECK_RESULT_FAIL,
    CHECK_RESULT_PASS,
    MERGED_SCORECARD_COLUMNS,
    NORMATIVE_QUARANTINE_COLUMNS,
    ORIENTATION_DIRECT,
    ORIENTATION_REVERSED,
    PROPAGATION_TARGET_SCORECARD_ATTACHMENT,
    QUARANTINE_COLUMNS,
    RECORD_STATE_QUARANTINED,
    RECORD_STATE_VALID,
    RECORD_STATE_WARNING,
    RECORD_TYPE_SCORECARD_ATTACHMENT,
    SCORECARD_JUDGE_TOTALS_VALID,
    SCORECARD_MATCH_MISMATCH,
    SCORECARD_MATCH_UNIQUE,
    SCORECARD_OCR_CONFIDENCE,
    SCORECARD_OCR_STRUCTURE,
    ScorecardAttachmentResult,
    attach_scorecards_to_trusted_fights,
    derive_scorecard_outcome,
    format_judge_totals,
    normalize_event_date,
    normalize_fighter_name,
    normalize_judge_totals,
)
from src.scorecard_OCR.config import PARSER_VERSION
from src.scorecard_OCR.observations import (
    build_observation_from_ocr_result,
    parse_judge_score,
)


def make_fight(
    fight_id: str = "fight-1",
    *,
    red_name: str = "ALEXANDER VOLKANOVSKI",
    blue_name: str = "MAX HOLLOWAY",
    event_date: str = "27/01/2019",
    fight_outcome: str | None = "red_win",
    record_state: str = "valid",
    red_fighter_id: str = "red-fighter-1",
    blue_fighter_id: str = "blue-fighter-1",
    event_id: str = "event-1",
    prefix: str = "one",
    **overrides: Any,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "fight_id": fight_id,
        "event_id": event_id,
        "red_fighter_id": red_fighter_id,
        "blue_fighter_id": blue_fighter_id,
        "red_fighter_name": red_name,
        "blue_fighter_name": blue_name,
        "event_date": event_date,
        "fight_outcome": fight_outcome,
        "record_state": record_state,
        "round_reconciliation_status": "reconciled",
        "source_provider": "ufcstats",
        "fight_url": f"http://ufcstats.com/fight-details/{fight_id}",
        "event_url": "http://ufcstats.com/event-details/event-1",
        "red_fighter_url": f"http://ufcstats.com/fighter-details/{red_fighter_id}",
        "blue_fighter_url": f"http://ufcstats.com/fighter-details/{blue_fighter_id}",
        "red_corner": "red",
        "blue_corner": "blue",
        "source_image": f"images/{prefix}-{fight_id}.jpg",
    }
    row.update(overrides)
    return row


def make_scorecard(
    scorecard_id: str = "sc-1",
    *,
    red_name: str = "ALEXANDER VOLKANOVSKI",
    blue_name: str = "MAX HOLLOWAY",
    event_date: str = "27/01/2019",
    red_pts: Any = "49 48 48",
    blue_pts: Any = "46 47 47",
    source_image: str = "images/sc-1.jpg",
    source_url: str = "https://www.ufc.com/scorecards/sc-1.jpg",
    parser_version: str = "ocr-v1",
    **overrides: Any,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "scorecard_id": scorecard_id,
        "red_fighter_name": red_name,
        "blue_fighter_name": blue_name,
        "event_date": event_date,
        "red_fighter_total_pts": red_pts,
        "blue_fighter_total_pts": blue_pts,
        "source_image": source_image,
        "source_url": source_url,
        "parser_version": parser_version,
    }
    row.update(overrides)
    return row


def make_rounds() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "fight_id": "fight-1",
                "round_number": 1,
                "record_state": "valid",
                "red_fighter_sig_str_landed": 12,
                "blue_fighter_sig_str_landed": 8,
            },
            {
                "fight_id": "fight-1",
                "round_number": 2,
                "record_state": "valid",
                "red_fighter_sig_str_landed": 10,
                "blue_fighter_sig_str_landed": 9,
            },
        ]
    )


def checks_for(result: ScorecardAttachmentResult, scorecard_id: str) -> pd.DataFrame:
    return result.checks.loc[result.checks["scorecard_id"] == scorecard_id]


def check_codes_with_results(
    result: ScorecardAttachmentResult,
    scorecard_id: str,
    *,
    result_value: str | None = None,
) -> set[tuple[str, str]]:
    frame = checks_for(result, scorecard_id)
    if result_value is not None:
        frame = frame.loc[frame["check_result"] == result_value]
    return set(zip(frame["check_code"].tolist(), frame["check_result"].tolist()))


def assert_single_outcome_per_check_code(
    result: ScorecardAttachmentResult, scorecard_id: str
) -> None:
    frame = checks_for(result, scorecard_id)
    assert frame["check_code"].is_unique, (
        f"duplicate check codes for {scorecard_id}: "
        f"{frame['check_code'].tolist()}"
    )


def _ocr_item(text: str, confidence: float = 0.95) -> list[Any]:
    return [[[0, 0], [10, 0], [10, 10], [0, 10]], (text, confidence)]


def _make_observation() -> Any:
    tokens = [
        "BRANDON MORENO",
        "vs.",
        "AMIR ALBAZI",
        "11/02/2024",
        "49",
        "Total",
        "46",
        "50",
        "Total",
        "45",
        "50",
        "Total",
        "45",
    ]
    raw_result = [[_ocr_item(text) for text in tokens]]
    return build_observation_from_ocr_result(
        "data/scorecards/scraped_scorecard_images/new_version_scorecards_v2/0.jpg",
        raw_result,
    )


# ---------------------------------------------------------------------------
# Normalization contract
# ---------------------------------------------------------------------------


def test_name_date_and_judge_totals_normalization_are_deterministic() -> None:
    assert normalize_fighter_name("  José  O'Malley ") == "JOSE O MALLEY"
    assert normalize_fighter_name("Jose O’Malley") == "JOSE O MALLEY"
    assert normalize_fighter_name("Jean-Paul") == "JEAN PAUL"
    assert normalize_fighter_name("-") is None
    assert normalize_fighter_name(None) is None
    assert normalize_fighter_name(pd.NA) is None

    assert normalize_event_date("27/01/2019") == "2019-01-27"
    assert normalize_event_date("1/5/2021") == "2021-05-01"
    assert normalize_event_date("2019-01-27") == "2019-01-27"
    assert normalize_event_date("January 27, 2019") == "2019-01-27"
    assert normalize_event_date("27 January 2019") == "2019-01-27"
    assert normalize_event_date("31/02/2020") is None
    assert normalize_event_date("not-a-date") is None
    assert normalize_event_date(None) is None

    assert normalize_judge_totals("49 48 48") == (49, 48, 48)
    assert normalize_judge_totals("49, 48, 48") == (49, 48, 48)
    assert normalize_judge_totals(["49", "48", "48"]) == (49, 48, 48)
    assert normalize_judge_totals("-") is None
    assert normalize_judge_totals("51 48 48") is None
    assert normalize_judge_totals("49 abc 48") is None
    assert format_judge_totals((49, 48, 48)) == "49 48 48"

    assert derive_scorecard_outcome((49, 48, 48), (46, 47, 47)) == "red_win"
    assert derive_scorecard_outcome((46, 47, 47), (49, 48, 48)) == "blue_win"
    assert derive_scorecard_outcome((49, 47, 48), (48, 48, 48)) == "draw"
    # Majority draw: one judge for red, two tied cards is still a draw.
    assert derive_scorecard_outcome((49, 48, 48), (48, 48, 48)) == "draw"


# ---------------------------------------------------------------------------
# Unique match and orientation
# ---------------------------------------------------------------------------


def test_unique_match_attaches_scorecard_and_records_fight_id() -> None:
    trusted = pd.DataFrame(
        [
            make_fight("fight-1"),
            make_fight(
                "fight-2",
                red_name="JOSE ALDO",
                blue_name="RENATO MOICANO",
                event_date="01/05/2021",
                fight_outcome="blue_win",
                record_state="warning",
                red_fighter_id="red-fighter-2",
                blue_fighter_id="blue-fighter-2",
                event_id="event-2",
                prefix="two",
            ),
        ]
    )
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-1",
                red_name="  Alexander Volkanovski ",
                blue_name="max holloway",
                event_date="January 27, 2019",
                red_pts="49 48 48",
                blue_pts="46 47 47",
                ocr_confidence=0.95,
            )
        ]
    )
    trusted_before = trusted.copy(deep=True)
    scorecards_before = scorecards.copy(deep=True)

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert trusted.equals(trusted_before)
    assert scorecards.equals(scorecards_before)

    assert len(result.attachments) == 1
    attachment = result.attachments.iloc[0]
    assert attachment["record_type"] == RECORD_TYPE_SCORECARD_ATTACHMENT
    assert attachment["record_key"] == "sc-1"
    assert attachment["fight_id"] == "fight-1"
    assert attachment["record_state"] == RECORD_STATE_VALID
    assert attachment["scorecard_id"] == "sc-1"
    assert attachment["scorecard_match_status"] == "unique"
    assert attachment["scorecard_orientation"] == ORIENTATION_DIRECT
    assert attachment["fight_red_fighter_name"] == "ALEXANDER VOLKANOVSKI"
    assert attachment["fight_blue_fighter_name"] == "MAX HOLLOWAY"
    assert attachment["scorecard_red_fighter_name"] == "  Alexander Volkanovski "
    assert attachment["scorecard_blue_fighter_name"] == "max holloway"
    assert attachment["normalized_event_date"] == "2019-01-27"
    assert attachment["original_red_fighter_total_pts"] == "49 48 48"
    assert attachment["original_blue_fighter_total_pts"] == "46 47 47"
    assert attachment["red_fighter_total_pts"] == "49 48 48"
    assert attachment["blue_fighter_total_pts"] == "46 47 47"
    assert attachment["scorecard_outcome"] == "red_win"
    assert attachment["source_image"] == "images/sc-1.jpg"
    assert attachment["source_url"] == "https://www.ufc.com/scorecards/sc-1.jpg"
    assert attachment["parser_version"] == "ocr-v1"
    assert attachment["ocr_confidence"] == pytest.approx(0.95)
    assert attachment["coalesced_scorecard_ids"] == ""

    evidence = json.loads(attachment["orientation_evidence"])
    assert evidence["orientation"] == ORIENTATION_DIRECT
    assert evidence["reversed"] is False
    assert evidence["fight_id"] == "fight-1"
    assert evidence["normalized_scorecard_red_fighter_name"] == "ALEXANDER VOLKANOVSKI"
    assert evidence["normalized_scorecard_blue_fighter_name"] == "MAX HOLLOWAY"
    assert evidence["aligned_red_fighter_total_pts"] == "49 48 48"
    assert evidence["aligned_blue_fighter_total_pts"] == "46 47 47"
    assert evidence["scorecard_outcome"] == "red_win"

    serialized_checks = json.loads(attachment["check_results"])
    passed_codes = {item["code"] for item in serialized_checks}
    assert SCORECARD_OCR_STRUCTURE in passed_codes
    assert SCORECARD_JUDGE_TOTALS_VALID in passed_codes
    assert SCORECARD_MATCH_UNIQUE in passed_codes
    assert SCORECARD_MATCH_MISMATCH in passed_codes
    assert SCORECARD_OCR_CONFIDENCE in passed_codes
    assert all(item["result"] == CHECK_RESULT_PASS for item in serialized_checks)
    assert all(item["severity"] == "hard" for item in serialized_checks)

    assert len(result.quarantine) == 0
    assert list(result.quarantine.columns) == list(QUARANTINE_COLUMNS)
    assert result.certified_rounds is None

    merged = result.merged
    assert len(merged) == 2
    # The merged output preserves the trusted fight columns and order.
    assert list(merged.columns[: len(trusted.columns)]) == list(trusted.columns)
    assert merged.loc[:, trusted.columns].equals(trusted.reset_index(drop=True))

    attached_row = merged.iloc[0]
    assert attached_row["fight_id"] == "fight-1"
    assert attached_row["record_state"] == "valid"
    assert attached_row["scorecard_id"] == "sc-1"
    assert attached_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_ATTACHED
    assert attached_row["scorecard_match_status"] == "unique"
    assert attached_row["scorecard_record_state"] == RECORD_STATE_VALID
    assert attached_row["scorecard_orientation"] == ORIENTATION_DIRECT
    assert attached_row["scorecard_source_image"] == "images/sc-1.jpg"
    assert attached_row["scorecard_source_url"] == "https://www.ufc.com/scorecards/sc-1.jpg"
    assert attached_row["scorecard_parser_version"] == "ocr-v1"
    assert attached_row["scorecard_ocr_confidence"] == pytest.approx(0.95)
    assert attached_row["red_fighter_total_pts"] == "49 48 48"
    assert attached_row["blue_fighter_total_pts"] == "46 47 47"
    assert json.loads(attached_row["scorecard_orientation_evidence"])["orientation"] == "direct"
    assert pd.isna(attached_row["scorecard_quarantine_ids"])
    assert pd.isna(attached_row["scorecard_quarantine_codes"])

    # A fight with no scorecard stays in the merged output with explicit state.
    absent_row = merged.iloc[1]
    assert absent_row["fight_id"] == "fight-2"
    assert absent_row["record_state"] == RECORD_STATE_WARNING
    assert absent_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_ABSENT
    assert absent_row["scorecard_match_status"] == "none"
    assert pd.isna(absent_row["scorecard_id"])
    assert pd.isna(absent_row["scorecard_record_state"])
    assert pd.isna(absent_row["scorecard_orientation"])
    assert pd.isna(absent_row["red_fighter_total_pts"])
    assert pd.isna(absent_row["blue_fighter_total_pts"])
    assert absent_row["scorecard_check_results"] == ""
    for column in MERGED_SCORECARD_COLUMNS:
        assert column in merged.columns


def test_reversed_orientation_reorients_scores_and_records_evidence() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="27/01/2019",
                fight_outcome="red_win",
            )
        ]
    )
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-reversed",
                red_name="Max Holloway",
                blue_name="Alexander Volkanovski",
                event_date="January 27, 2019",
                red_pts="46, 47, 47",
                blue_pts="49, 48, 48",
            )
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.quarantine) == 0
    assert len(result.attachments) == 1
    attachment = result.attachments.iloc[0]
    assert attachment["fight_id"] == "fight-1"
    assert attachment["scorecard_orientation"] == ORIENTATION_REVERSED
    assert attachment["red_fighter_total_pts"] == "49 48 48"
    assert attachment["blue_fighter_total_pts"] == "46 47 47"
    assert attachment["original_red_fighter_total_pts"] == "46, 47, 47"
    assert attachment["original_blue_fighter_total_pts"] == "49, 48, 48"
    assert attachment["scorecard_red_fighter_name"] == "Max Holloway"
    assert attachment["scorecard_blue_fighter_name"] == "Alexander Volkanovski"
    assert attachment["fight_red_fighter_name"] == "ALEXANDER VOLKANOVSKI"
    assert attachment["fight_blue_fighter_name"] == "MAX HOLLOWAY"
    assert attachment["scorecard_outcome"] == "red_win"
    assert attachment["record_state"] == RECORD_STATE_VALID

    evidence = json.loads(attachment["orientation_evidence"])
    assert evidence["orientation"] == ORIENTATION_REVERSED
    assert evidence["reversed"] is True
    assert evidence["scorecard_red_fighter_name"] == "Max Holloway"
    assert evidence["fight_red_fighter_name"] == "ALEXANDER VOLKANOVSKI"
    assert evidence["normalized_scorecard_red_fighter_name"] == "MAX HOLLOWAY"
    assert evidence["normalized_fight_blue_fighter_name"] == "MAX HOLLOWAY"
    assert evidence["aligned_red_fighter_total_pts"] == "49 48 48"
    assert evidence["aligned_blue_fighter_total_pts"] == "46 47 47"
    assert evidence["scorecard_outcome"] == "red_win"

    merged = result.merged
    assert merged.loc[0, "scorecard_attachment_status"] == ATTACHMENT_STATUS_ATTACHED
    assert merged.loc[0, "scorecard_orientation"] == ORIENTATION_REVERSED
    assert merged.loc[0, "red_fighter_total_pts"] == "49 48 48"
    assert merged.loc[0, "blue_fighter_total_pts"] == "46 47 47"
    assert json.loads(merged.loc[0, "scorecard_orientation_evidence"])["reversed"] is True


# ---------------------------------------------------------------------------
# Rejected attachments: unmatched, ambiguous, malformed, conflicting
# ---------------------------------------------------------------------------


def test_no_match_quarantines_only_scorecard_with_explicit_code() -> None:
    trusted = pd.DataFrame([make_fight("fight-1")])
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-unmatched",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="02/05/2021",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            )
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0
    assert list(result.attachments.columns) == list(ATTACHMENT_COLUMNS)
    assert len(result.merged) == 1
    merged_row = result.merged.iloc[0]
    assert merged_row["fight_id"] == "fight-1"
    assert merged_row["record_state"] == RECORD_STATE_VALID
    assert merged_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_ABSENT
    assert merged_row["scorecard_match_status"] == "none"
    assert pd.isna(merged_row["red_fighter_total_pts"])

    assert set(checks_for(result, "sc-unmatched")["check_code"]) >= {
        SCORECARD_OCR_STRUCTURE,
        SCORECARD_JUDGE_TOTALS_VALID,
        SCORECARD_MATCH_UNIQUE,
    }
    assert (
        SCORECARD_MATCH_UNIQUE,
        CHECK_RESULT_FAIL,
    ) in check_codes_with_results(result, "sc-unmatched")
    match_check = checks_for(result, "sc-unmatched").loc[
        checks_for(result, "sc-unmatched")["check_code"] == SCORECARD_MATCH_UNIQUE
    ].iloc[0]
    assert "match_status=unmatched" in match_check["detail"]
    assert "candidate_count=0" in match_check["detail"]

    assert len(result.quarantine) == 1
    quarantine = result.quarantine.iloc[0]
    assert set(NORMATIVE_QUARANTINE_COLUMNS).issubset(result.quarantine.columns)
    assert quarantine["record_type"] == RECORD_TYPE_SCORECARD_ATTACHMENT
    assert quarantine["record_key"] == "sc-unmatched"
    assert quarantine["scorecard_id"] == "sc-unmatched"
    assert quarantine["fight_id"] == ""
    assert quarantine["check_code"] == SCORECARD_MATCH_UNIQUE
    assert quarantine["severity"] == "hard"
    assert quarantine["check_result"] == CHECK_RESULT_FAIL
    assert quarantine["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    assert "match_status=unmatched" in quarantine["detail"]
    assert quarantine["source_image"] == "images/sc-1.jpg"
    assert quarantine["source_url"] == "https://www.ufc.com/scorecards/sc-1.jpg"
    assert quarantine["parser_version"] == "ocr-v1"

    observed = json.loads(quarantine["observed"])
    assert observed["red_fighter_name"] == "ALEXANDER VOLKANOVSKI"
    assert observed["blue_fighter_name"] == "MAX HOLLOWAY"
    assert observed["event_date"] == "02/05/2021"
    assert observed["red_fighter_total_pts"] == "49 48 48"
    assert observed["blue_fighter_total_pts"] == "46 47 47"
    assert observed["match_status"] == "unmatched"
    assert observed["candidate_fight_ids"] == []
    assert observed["scorecard_id"] == "sc-unmatched"


def test_multiple_candidate_fights_are_ambiguous_and_only_scorecard_is_quarantined() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="27/01/2019",
                fight_outcome="red_win",
                record_state="valid",
            ),
            make_fight(
                "fight-2",
                red_name="MAX HOLLOWAY",
                blue_name="ALEXANDER VOLKANOVSKI",
                event_date="27/01/2019",
                fight_outcome="red_win",
                record_state="warning",
                red_fighter_id="red-fighter-2",
                blue_fighter_id="blue-fighter-2",
                event_id="event-2",
                prefix="two",
            ),
        ]
    )
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-ambiguous",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="January 27, 2019",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            )
        ]
    )
    rounds = make_rounds()
    rounds_before = rounds.copy(deep=True)

    result = attach_scorecards_to_trusted_fights(trusted, scorecards, rounds)

    assert len(result.attachments) == 0
    assert len(result.merged) == 2
    assert result.merged["fight_id"].tolist() == ["fight-1", "fight-2"]
    assert result.merged["record_state"].tolist() == ["valid", "warning"]
    assert result.merged["scorecard_attachment_status"].tolist() == [
        ATTACHMENT_STATUS_QUARANTINED,
        ATTACHMENT_STATUS_QUARANTINED,
    ]
    assert result.merged["scorecard_match_status"].tolist() == ["ambiguous", "ambiguous"]
    assert result.merged["scorecard_record_state"].tolist() == [
        RECORD_STATE_QUARANTINED,
        RECORD_STATE_QUARANTINED,
    ]
    assert result.merged["scorecard_quarantine_ids"].tolist() == [
        "sc-ambiguous",
        "sc-ambiguous",
    ]
    assert result.merged["scorecard_quarantine_codes"].tolist() == [
        SCORECARD_MATCH_UNIQUE,
        SCORECARD_MATCH_UNIQUE,
    ]
    assert result.merged["red_fighter_total_pts"].isna().all()
    assert result.merged["blue_fighter_total_pts"].isna().all()

    assert len(result.quarantine) == 1
    quarantine = result.quarantine.iloc[0]
    assert quarantine["check_code"] == SCORECARD_MATCH_UNIQUE
    assert quarantine["fight_id"] == ""
    assert quarantine["severity"] == "hard"
    assert quarantine["check_result"] == CHECK_RESULT_FAIL
    assert quarantine["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    assert "match_status=ambiguous" in quarantine["detail"]
    assert "candidate_count=2" in quarantine["detail"]
    assert "fight-1" in quarantine["detail"]
    assert "fight-2" in quarantine["detail"]

    observed = json.loads(quarantine["observed"])
    assert observed["candidate_fight_ids"] == ["fight-1", "fight-2"]
    assert observed["match_status"] == "ambiguous"
    assert observed["matched_fight_id"] is None
    assert observed["orientation"] is None

    match_checks = checks_for(result, "sc-ambiguous")
    fail_match = match_checks.loc[
        (match_checks["check_code"] == SCORECARD_MATCH_UNIQUE)
        & (match_checks["check_result"] == CHECK_RESULT_FAIL)
    ]
    assert len(fail_match) == 1

    assert result.certified_rounds is not None
    assert result.certified_rounds.equals(rounds)
    assert rounds.equals(rounds_before)
    assert result.certified_rounds is not rounds


@pytest.mark.parametrize(
    ("case_name", "overrides", "drop_columns", "expected_merged_status"),
    [
        (
            "missing_red_name",
            {"red_fighter_name": "-"},
            (),
            ATTACHMENT_STATUS_ABSENT,
        ),
        (
            "missing_event_date",
            {"event_date": pd.NA},
            (),
            ATTACHMENT_STATUS_ABSENT,
        ),
        (
            "unparseable_event_date",
            {"event_date": "not-a-date"},
            (),
            ATTACHMENT_STATUS_ABSENT,
        ),
        (
            "identical_corners",
            {"blue_fighter_name": "Alexander Volkanovski"},
            (),
            ATTACHMENT_STATUS_ABSENT,
        ),
        (
            "missing_score_column",
            {},
            ("red_fighter_total_pts",),
            ATTACHMENT_STATUS_QUARANTINED,
        ),
        (
            "missing_score_value",
            {"blue_fighter_total_pts": None},
            (),
            ATTACHMENT_STATUS_QUARANTINED,
        ),
    ],
)
def test_malformed_ocr_structure_is_quarantined_without_removing_fight(
    case_name: str,
    overrides: dict[str, Any],
    drop_columns: tuple[str, ...],
    expected_merged_status: str,
) -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                record_state="warning",
            )
        ]
    )
    scorecard = make_scorecard("sc-malformed", **overrides)
    for column in drop_columns:
        scorecard.pop(column)
    scorecards = pd.DataFrame([scorecard])

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0, case_name
    assert len(result.merged) == 1, case_name
    merged_row = result.merged.iloc[0]
    assert merged_row["fight_id"] == "fight-1"
    assert merged_row["record_state"] == RECORD_STATE_WARNING
    assert merged_row["scorecard_attachment_status"] == expected_merged_status
    assert pd.isna(merged_row["red_fighter_total_pts"])
    assert pd.isna(merged_row["blue_fighter_total_pts"])

    assert (
        SCORECARD_OCR_STRUCTURE,
        CHECK_RESULT_FAIL,
    ) in check_codes_with_results(result, "sc-malformed")
    structure_check = checks_for(result, "sc-malformed").loc[
        checks_for(result, "sc-malformed")["check_code"] == SCORECARD_OCR_STRUCTURE
    ].iloc[0]
    assert structure_check["severity"] == "hard"
    assert structure_check["detail"]

    assert len(result.quarantine) == 1, case_name
    quarantine = result.quarantine.iloc[0]
    assert quarantine["check_code"] == SCORECARD_OCR_STRUCTURE
    assert quarantine["severity"] == "hard"
    assert quarantine["check_result"] == CHECK_RESULT_FAIL
    assert quarantine["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    observed = json.loads(quarantine["observed"])
    assert observed["scorecard_id"] == "sc-malformed"
    assert observed["match_status"] in {"unavailable", "unique"}

    if expected_merged_status == ATTACHMENT_STATUS_ABSENT:
        assert pd.isna(merged_row["scorecard_id"])
        assert merged_row["scorecard_match_status"] == "none"
        assert (
            SCORECARD_MATCH_UNIQUE,
            "not_checked",
        ) in check_codes_with_results(result, "sc-malformed")
    else:
        assert merged_row["scorecard_quarantine_codes"] == SCORECARD_OCR_STRUCTURE
        assert merged_row["scorecard_match_status"] == "unique"


@pytest.mark.parametrize(
    ("case_name", "red_pts", "blue_pts"),
    [
        ("unequal_length", "49 48 48", "46 47"),
        ("non_numeric", "49 abc 48", "46 47 47"),
        ("placeholder", "-", "-"),
        ("impossible_value", "51 48 48", "46 47 47"),
        ("negative_value", "-1 48 48", "46 47 47"),
        ("empty_list", [], []),
    ],
)
def test_malformed_judge_totals_quarantine_only_attachment(
    case_name: str,
    red_pts: Any,
    blue_pts: Any,
) -> None:
    trusted = pd.DataFrame([make_fight("fight-1", record_state="warning")])
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-judge-bad",
                red_pts=red_pts,
                blue_pts=blue_pts,
            )
        ]
    )
    rounds = make_rounds()

    result = attach_scorecards_to_trusted_fights(trusted, scorecards, rounds)

    assert len(result.attachments) == 0, case_name
    assert len(result.merged) == 1
    merged_row = result.merged.iloc[0]
    assert merged_row["fight_id"] == "fight-1"
    assert merged_row["record_state"] == RECORD_STATE_WARNING
    assert merged_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_QUARANTINED
    assert merged_row["scorecard_match_status"] == "unique"
    assert merged_row["scorecard_record_state"] == RECORD_STATE_QUARANTINED
    assert merged_row["scorecard_quarantine_codes"] == SCORECARD_JUDGE_TOTALS_VALID
    assert pd.isna(merged_row["red_fighter_total_pts"])
    assert pd.isna(merged_row["blue_fighter_total_pts"])

    assert (
        SCORECARD_JUDGE_TOTALS_VALID,
        CHECK_RESULT_FAIL,
    ) in check_codes_with_results(result, "sc-judge-bad")
    judge_check = checks_for(result, "sc-judge-bad").loc[
        checks_for(result, "sc-judge-bad")["check_code"] == SCORECARD_JUDGE_TOTALS_VALID
    ].iloc[0]
    assert judge_check["severity"] == "hard"
    assert judge_check["detail"]

    assert len(result.quarantine) == 1
    quarantine = result.quarantine.iloc[0]
    assert quarantine["check_code"] == SCORECARD_JUDGE_TOTALS_VALID
    assert quarantine["fight_id"] == "fight-1"
    assert quarantine["severity"] == "hard"
    assert quarantine["check_result"] == CHECK_RESULT_FAIL
    assert quarantine["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    # Matched fight provenance is carried for repair.
    assert quarantine["event_id"] == "event-1"
    assert quarantine["red_fighter_id"] == "red-fighter-1"
    assert quarantine["blue_fighter_id"] == "blue-fighter-1"
    assert quarantine["source_provider"] == "ufcstats"
    assert quarantine["fight_url"] == "http://ufcstats.com/fight-details/fight-1"
    assert quarantine["red_corner"] == "red"
    assert quarantine["blue_corner"] == "blue"

    observed = json.loads(quarantine["observed"])
    assert observed["red_fighter_total_pts"] == red_pts
    assert observed["blue_fighter_total_pts"] == blue_pts
    assert observed["scorecard_id"] == "sc-judge-bad"

    assert result.certified_rounds is not None
    assert result.certified_rounds.equals(rounds)


def test_conflicting_scorecard_against_valid_stats_is_quarantined_only() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                fight_outcome="red_win",
                record_state="valid",
            )
        ]
    )
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-conflict",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="27/01/2019",
                red_pts="28 28 28",
                blue_pts="29 29 29",
            )
        ]
    )
    rounds = make_rounds()
    rounds_before = rounds.copy(deep=True)

    result = attach_scorecards_to_trusted_fights(trusted, scorecards, rounds)

    assert len(result.attachments) == 0
    assert len(result.merged) == 1
    merged_row = result.merged.iloc[0]
    assert merged_row["fight_id"] == "fight-1"
    assert merged_row["record_state"] == RECORD_STATE_VALID
    assert merged_row["fight_outcome"] == "red_win"
    assert merged_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_QUARANTINED
    assert merged_row["scorecard_match_status"] == "unique"
    assert merged_row["scorecard_record_state"] == RECORD_STATE_QUARANTINED
    assert merged_row["scorecard_quarantine_ids"] == "sc-conflict"
    assert merged_row["scorecard_quarantine_codes"] == SCORECARD_MATCH_MISMATCH
    assert pd.isna(merged_row["red_fighter_total_pts"])
    assert pd.isna(merged_row["blue_fighter_total_pts"])

    fail_checks = checks_for(result, "sc-conflict").loc[
        checks_for(result, "sc-conflict")["check_result"] == CHECK_RESULT_FAIL
    ]
    assert fail_checks["check_code"].tolist() == [SCORECARD_MATCH_MISMATCH]
    detail = fail_checks.iloc[0]["detail"]
    assert "scorecard_outcome=blue_win" in detail
    assert "fight_outcome=red_win" in detail

    assert len(result.quarantine) == 1
    quarantine = result.quarantine.iloc[0]
    assert quarantine["check_code"] == SCORECARD_MATCH_MISMATCH
    assert quarantine["severity"] == "hard"
    assert quarantine["check_result"] == CHECK_RESULT_FAIL
    assert quarantine["fight_id"] == "fight-1"
    assert quarantine["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    assert quarantine["event_id"] == "event-1"
    observed = json.loads(quarantine["observed"])
    assert observed["scorecard_outcome"] == "blue_win"
    assert observed["fight_outcome"] == "red_win"
    assert observed["orientation"] == "direct"
    assert observed["aligned_red_fighter_total_pts"] == "28 28 28"
    assert observed["aligned_blue_fighter_total_pts"] == "29 29 29"

    assert result.certified_rounds is not None
    assert result.certified_rounds.equals(rounds)
    assert rounds.equals(rounds_before)


def test_conflicting_duplicate_scorecards_for_same_fight_quarantine_every_version() -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-a",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            ),
            make_scorecard(
                "sc-b",
                red_name="Alexander Volkanovski",
                blue_name="Max Holloway",
                event_date="January 27, 2019",
                red_pts="48 47 47",
                blue_pts="46 47 46",
            ),
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0
    assert len(result.merged) == 1
    merged_row = result.merged.iloc[0]
    assert merged_row["record_state"] == RECORD_STATE_VALID
    assert merged_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_QUARANTINED
    assert merged_row["scorecard_record_state"] == RECORD_STATE_QUARANTINED
    assert merged_row["scorecard_quarantine_ids"] == "sc-a;sc-b"
    assert merged_row["scorecard_quarantine_codes"] == SCORECARD_MATCH_MISMATCH
    assert pd.isna(merged_row["red_fighter_total_pts"])

    assert len(result.quarantine) == 2
    assert result.quarantine["scorecard_id"].tolist() == ["sc-a", "sc-b"]
    assert result.quarantine["check_code"].tolist() == [
        SCORECARD_MATCH_MISMATCH,
        SCORECARD_MATCH_MISMATCH,
    ]
    for _position, row in result.quarantine.iterrows():
        assert row["severity"] == "hard"
        assert row["check_result"] == CHECK_RESULT_FAIL
        assert row["propagation_target"] == PROPAGATION_TARGET_SCORECARD_ATTACHMENT
        assert "conflicting scorecard observations" in row["detail"]
        assert json.loads(row["observed"])["matched_fight_id"] == "fight-1"


def test_identical_duplicate_scorecards_coalesce_deterministically() -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    scorecards = pd.DataFrame(
        [
            make_scorecard("sc-b", red_pts="49 48 48", blue_pts="46 47 47"),
            make_scorecard(
                "sc-a",
                red_name="Alexander Volkanovski",
                blue_name="Max Holloway",
                event_date="27/01/2019",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            ),
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 1
    attachment = result.attachments.iloc[0]
    assert attachment["scorecard_id"] == "sc-a"
    assert attachment["coalesced_scorecard_ids"] == "sc-b"
    assert len(result.quarantine) == 0
    assert result.merged.loc[0, "scorecard_id"] == "sc-a"
    assert result.merged.loc[0, "scorecard_attachment_status"] == ATTACHMENT_STATUS_ATTACHED
    assert result.merged.loc[0, "red_fighter_total_pts"] == "49 48 48"


# ---------------------------------------------------------------------------
# Isolation from trusted fight totals and certified round rows
# ---------------------------------------------------------------------------


def test_scorecard_failures_preserve_trusted_and_warning_fights_and_rounds() -> None:
    trusted = pd.DataFrame(
        [
            make_fight("fight-1", record_state="valid"),
            make_fight(
                "fight-2",
                red_name="JOSE ALDO",
                blue_name="RENATO MOICANO",
                event_date="01/05/2021",
                fight_outcome="blue_win",
                record_state="warning",
                red_fighter_id="red-fighter-2",
                blue_fighter_id="blue-fighter-2",
                event_id="event-2",
                prefix="two",
            ),
            make_fight(
                "fight-3",
                red_name="ISRAEL ADESANYA",
                blue_name="SEAN STRICKLAND",
                event_date="10/09/2023",
                fight_outcome="blue_win",
                record_state="quarantined",
                red_fighter_id="red-fighter-3",
                blue_fighter_id="blue-fighter-3",
                event_id="event-3",
                prefix="three",
            ),
        ]
    )
    rounds = make_rounds()
    scorecards = pd.DataFrame(
        [
            # Unmatched scorecard.
            make_scorecard(
                "sc-unmatched",
                red_name="UNKNOWN FIGHTER",
                blue_name="OTHER FIGHTER",
                event_date="27/01/2019",
            ),
            # Valid unique match for the warning fight.
            make_scorecard(
                "sc-valid-warning-fight",
                red_name="JOSE ALDO",
                blue_name="RENATO MOICANO",
                event_date="01/05/2021",
                red_pts="28 28 29",
                blue_pts="29 29 28",
            ),
            # Malformed vector for the warning fight.
            make_scorecard(
                "sc-malformed",
                red_name="JOSE ALDO",
                blue_name="RENATO MOICANO",
                event_date="01/05/2021",
                red_pts="28 28",
                blue_pts="29 29 28",
            ),
            # Scorecard aimed at the quarantined trusted fight must not match it.
            make_scorecard(
                "sc-quarantined-fight",
                red_name="ISRAEL ADESANYA",
                blue_name="SEAN STRICKLAND",
                event_date="10/09/2023",
                red_pts="46 47 47",
                blue_pts="49 48 48",
            ),
        ]
    )
    trusted_before = trusted.copy(deep=True)
    rounds_before = rounds.copy(deep=True)

    result = attach_scorecards_to_trusted_fights(trusted, scorecards, rounds)

    # Quarantined trusted fights never enter merged output; valid/warning stay.
    assert result.merged["fight_id"].tolist() == ["fight-1", "fight-2"]
    assert result.merged["record_state"].tolist() == ["valid", "warning"]
    assert result.merged.loc[:, trusted.columns[: len(trusted.columns)]].equals(
        trusted.loc[trusted["record_state"] != "quarantined"].reset_index(drop=True)
    )
    # fight-1 has no scorecard -> kept with absent state.
    assert result.merged.loc[0, "fight_id"] == "fight-1"
    assert result.merged.loc[0, "scorecard_attachment_status"] == ATTACHMENT_STATUS_ABSENT
    # fight-2 has one accepted scorecard despite malformed duplicate for it:
    # malformed vector failed judge totals and cannot conflict with valid scores.
    assert result.merged.loc[1, "fight_id"] == "fight-2"
    assert result.merged.loc[1, "record_state"] == "warning"
    assert result.merged.loc[1, "scorecard_attachment_status"] == ATTACHMENT_STATUS_ATTACHED
    assert result.merged.loc[1, "scorecard_id"] == "sc-valid-warning-fight"
    assert result.merged.loc[1, "red_fighter_total_pts"] == "28 28 29"
    assert result.merged.loc[1, "blue_fighter_total_pts"] == "29 29 28"

    assert len(result.quarantine) == 3
    assert set(result.quarantine["record_type"]) == {RECORD_TYPE_SCORECARD_ATTACHMENT}
    assert set(result.quarantine["propagation_target"]) == {
        PROPAGATION_TARGET_SCORECARD_ATTACHMENT
    }
    assert set(result.quarantine["severity"]) == {"hard"}
    assert set(result.quarantine["check_result"]) == {CHECK_RESULT_FAIL}
    assert not any(
        target in {"fight_total", "round_set", "fight_total+round_set"}
        for target in result.quarantine["propagation_target"].tolist()
    )
    quarantine_by_id = {
        row["scorecard_id"]: row for _position, row in result.quarantine.iterrows()
    }
    assert quarantine_by_id["sc-unmatched"]["check_code"] == SCORECARD_MATCH_UNIQUE
    assert (
        quarantine_by_id["sc-malformed"]["check_code"]
        == SCORECARD_JUDGE_TOTALS_VALID
    )
    assert (
        quarantine_by_id["sc-quarantined-fight"]["check_code"]
        == SCORECARD_MATCH_UNIQUE
    )

    assert trusted.equals(trusted_before)
    assert result.certified_rounds is not None
    assert result.certified_rounds.equals(rounds)
    assert rounds.equals(rounds_before)


def test_ocr_confidence_and_parser_quality_state_are_exposed() -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    low_confidence = pd.DataFrame(
        [make_scorecard("sc-low", ocr_confidence=0.42)]
    )
    low_result = attach_scorecards_to_trusted_fights(trusted, low_confidence)
    assert len(low_result.attachments) == 0
    assert len(low_result.quarantine) == 1
    assert low_result.quarantine.iloc[0]["check_code"] == SCORECARD_OCR_CONFIDENCE
    assert "below review threshold" in low_result.quarantine.iloc[0]["detail"]
    assert low_result.merged.loc[0, "record_state"] == RECORD_STATE_VALID
    assert (
        low_result.merged.loc[0, "scorecard_attachment_status"]
        == ATTACHMENT_STATUS_QUARANTINED
    )

    high_confidence = pd.DataFrame(
        [make_scorecard("sc-high", ocr_confidence=0.95)]
    )
    high_result = attach_scorecards_to_trusted_fights(trusted, high_confidence)
    assert len(high_result.attachments) == 1
    assert len(high_result.quarantine) == 0
    assert high_result.merged.loc[0, "scorecard_ocr_confidence"] == pytest.approx(0.95)
    assert (
        SCORECARD_OCR_CONFIDENCE,
        CHECK_RESULT_PASS,
    ) in check_codes_with_results(high_result, "sc-high")

    parser_quarantined = pd.DataFrame(
        [
            make_scorecard(
                "sc-parser-bad",
                record_state=RECORD_STATE_QUARANTINED,
                ocr_confidence=0.95,
            )
        ]
    )
    parser_bad_result = attach_scorecards_to_trusted_fights(trusted, parser_quarantined)
    assert len(parser_bad_result.attachments) == 0
    assert len(parser_bad_result.quarantine) == 1
    assert (
        parser_bad_result.quarantine.iloc[0]["check_code"]
        == SCORECARD_OCR_STRUCTURE
    )
    assert "quarantined" in parser_bad_result.quarantine.iloc[0]["detail"]
    assert_single_outcome_per_check_code(parser_bad_result, "sc-parser-bad")
    assert (
        SCORECARD_OCR_CONFIDENCE,
        CHECK_RESULT_PASS,
    ) in check_codes_with_results(parser_bad_result, "sc-parser-bad")
    assert (
        SCORECARD_OCR_CONFIDENCE,
        CHECK_RESULT_FAIL,
    ) not in check_codes_with_results(parser_bad_result, "sc-parser-bad")

    parser_warning = pd.DataFrame(
        [make_scorecard("sc-parser-warn", record_state=RECORD_STATE_WARNING)]
    )
    parser_warn_result = attach_scorecards_to_trusted_fights(trusted, parser_warning)
    assert len(parser_warn_result.attachments) == 1
    attachment = parser_warn_result.attachments.iloc[0]
    assert attachment["record_state"] == RECORD_STATE_WARNING
    assert attachment["source_record_state"] == RECORD_STATE_WARNING
    assert len(parser_warn_result.quarantine) == 0
    assert parser_warn_result.merged.loc[0, "scorecard_attachment_status"] == (
        ATTACHMENT_STATUS_ATTACHED
    )
    assert parser_warn_result.merged.loc[0, "scorecard_record_state"] == RECORD_STATE_WARNING


def test_no_scorecards_keeps_all_fights_with_explicit_absent_state() -> None:
    trusted = pd.DataFrame(
        [
            make_fight("fight-1", record_state="valid"),
            make_fight(
                "fight-2",
                red_name="JOSE ALDO",
                blue_name="RENATO MOICANO",
                event_date="01/05/2021",
                fight_outcome="blue_win",
                record_state="warning",
                red_fighter_id="red-fighter-2",
                blue_fighter_id="blue-fighter-2",
                event_id="event-2",
                prefix="two",
            ),
        ]
    )
    empty_scorecards = pd.DataFrame(
        columns=[
            "scorecard_id",
            "red_fighter_name",
            "blue_fighter_name",
            "event_date",
            "red_fighter_total_pts",
            "blue_fighter_total_pts",
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, empty_scorecards)

    assert len(result.merged) == 2
    assert result.merged.loc[:, trusted.columns].equals(trusted)
    assert result.merged["scorecard_attachment_status"].tolist() == [
        ATTACHMENT_STATUS_ABSENT,
        ATTACHMENT_STATUS_ABSENT,
    ]
    assert result.merged["scorecard_match_status"].tolist() == ["none", "none"]
    assert result.merged["scorecard_record_state"].isna().all()
    assert len(result.attachments) == 0
    assert list(result.attachments.columns) == list(ATTACHMENT_COLUMNS)
    assert len(result.quarantine) == 0
    assert list(result.quarantine.columns) == list(QUARANTINE_COLUMNS)
    assert len(result.checks) == 0
    assert list(result.checks.columns) == list(CHECK_COLUMNS)


def test_fight_outcome_absent_yields_attached_warning_not_quarantine() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                fight_outcome=None,
            )
        ]
    )
    scorecards = pd.DataFrame([make_scorecard("sc-1")])

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.quarantine) == 0
    assert len(result.attachments) == 1
    attachment = result.attachments.iloc[0]
    assert attachment["record_state"] == RECORD_STATE_WARNING
    assert (
        SCORECARD_MATCH_MISMATCH,
        "not_checked",
    ) in check_codes_with_results(result, "sc-1")
    mismatch_check = checks_for(result, "sc-1").loc[
        checks_for(result, "sc-1")["check_code"] == SCORECARD_MATCH_MISMATCH
    ].iloc[0]
    assert mismatch_check["reason"] == "evidence_unavailable"
    assert result.merged.loc[0, "scorecard_attachment_status"] == ATTACHMENT_STATUS_ATTACHED
    assert result.merged.loc[0, "scorecard_record_state"] == RECORD_STATE_WARNING


def test_no_contest_scorecard_does_not_fail_outcome_consistency() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                fight_outcome="no_contest",
                record_state="warning",
            )
        ]
    )
    scorecards = pd.DataFrame(
        [make_scorecard("sc-nc", red_pts="49 48 48", blue_pts="46 47 47")]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.quarantine) == 0
    assert len(result.attachments) == 1
    assert result.attachments.iloc[0]["record_state"] == RECORD_STATE_VALID
    assert result.merged.loc[0, "fight_outcome"] == "no_contest"
    assert result.merged.loc[0, "record_state"] == RECORD_STATE_WARNING


def test_attach_accepts_scorecard_observation_dict_and_asdict() -> None:
    trusted = pd.DataFrame(
        [
            make_fight(
                "fight-1",
                red_name="BRANDON MORENO",
                blue_name="AMIR ALBAZI",
                event_date="02/11/2024",
                fight_outcome="red_win",
            )
        ]
    )
    observation = _make_observation()
    assert observation.record_state == RECORD_STATE_VALID
    payloads: list[tuple[str, Any]] = [
        ("observation", observation),
        ("to_dict", observation.to_dict()),
        ("asdict", dataclasses.asdict(observation)),
    ]

    for label, payload in payloads:
        result = attach_scorecards_to_trusted_fights(trusted, payload)
        assert len(result.attachments) == 1, label
        attachment = result.attachments.iloc[0]
        assert attachment["scorecard_match_status"] == "unique"
        assert attachment["fight_id"] == "fight-1"
        assert attachment["scorecard_red_fighter_name"] == "BRANDON MORENO"
        assert attachment["scorecard_blue_fighter_name"] == "AMIR ALBAZI"
        assert attachment["normalized_event_date"] == "2024-11-02"
        assert attachment["red_fighter_total_pts"] == "49 50 50"
        assert attachment["blue_fighter_total_pts"] == "46 45 45"
        assert attachment["source_image"] == (
            "data/scorecards/scraped_scorecard_images/"
            "new_version_scorecards_v2/0.jpg"
        )
        assert attachment["parser_version"] == PARSER_VERSION
        assert attachment["ocr_confidence"] == pytest.approx(0.95)
        assert attachment["record_state"] == RECORD_STATE_VALID
        assert (
            result.merged.loc[0, "scorecard_attachment_status"]
            == ATTACHMENT_STATUS_ATTACHED
        )
        assert len(result.quarantine) == 0
        assert_single_outcome_per_check_code(result, attachment["scorecard_id"])


@pytest.mark.parametrize(
    ("overrides", "expected_result", "expected_status", "expected_confidence"),
    [
        (
            {"evidence": {"min_confidence": 0.95}},
            CHECK_RESULT_PASS,
            ATTACHMENT_STATUS_ATTACHED,
            0.95,
        ),
        (
            {"evidence": {"min_confidence": 0.42}},
            CHECK_RESULT_FAIL,
            ATTACHMENT_STATUS_QUARANTINED,
            0.42,
        ),
        (
            {"evidence.min_confidence": 0.95},
            CHECK_RESULT_PASS,
            ATTACHMENT_STATUS_ATTACHED,
            0.95,
        ),
        (
            {"evidence.min_confidence": 0.42},
            CHECK_RESULT_FAIL,
            ATTACHMENT_STATUS_QUARANTINED,
            0.42,
        ),
        (
            {"evidence": [{"text": "balanced", "confidence": 0.95}]},
            CHECK_RESULT_PASS,
            ATTACHMENT_STATUS_ATTACHED,
            0.95,
        ),
        (
            {
                "evidence": [
                    {"text": "balanced", "confidence": 0.95},
                    {"text": "low", "confidence": 0.42},
                ]
            },
            CHECK_RESULT_FAIL,
            ATTACHMENT_STATUS_QUARANTINED,
            0.42,
        ),
        (
            {"ocr_confidence_min": 0.95},
            CHECK_RESULT_PASS,
            ATTACHMENT_STATUS_ATTACHED,
            0.95,
        ),
        (
            {"ocr_confidence_min": 0.42},
            CHECK_RESULT_FAIL,
            ATTACHMENT_STATUS_QUARANTINED,
            0.42,
        ),
    ],
)
def test_attachment_reads_confidence_from_nested_and_flat_shapes(
    overrides: dict[str, Any],
    expected_result: str,
    expected_status: str,
    expected_confidence: float,
) -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    scorecards = pd.DataFrame([make_scorecard("sc-conf", **overrides)])

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert result.merged.loc[0, "scorecard_attachment_status"] == expected_status
    assert result.merged.loc[0, "scorecard_ocr_confidence"] == pytest.approx(
        expected_confidence
    )
    assert (
        SCORECARD_OCR_CONFIDENCE,
        expected_result,
    ) in check_codes_with_results(result, "sc-conf")
    assert_single_outcome_per_check_code(result, "sc-conf")


def test_leading_zero_judge_totals_rejected_consistently() -> None:
    assert parse_judge_score("05") is None
    assert normalize_judge_totals("05 48 48") is None
    assert normalize_judge_totals(["05", "48", "48"]) is None
    assert normalize_judge_totals("0 48 48") == (0, 48, 48)

    trusted = pd.DataFrame([make_fight("fight-1")])
    scorecards = pd.DataFrame(
        [make_scorecard("sc-leading-zero", red_pts="05 48 48")]
    )
    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0
    assert len(result.quarantine) == 1
    assert result.quarantine.iloc[0]["check_code"] == SCORECARD_JUDGE_TOTALS_VALID
    assert "invalid judge total token '05'" in result.quarantine.iloc[0]["detail"]
    assert_single_outcome_per_check_code(result, "sc-leading-zero")


@pytest.mark.parametrize("legacy_fight_id", ["", pd.NA])
def test_legacy_fallback_warning_fight_preserved_without_attaching(
    legacy_fight_id: Any,
) -> None:
    trusted = pd.DataFrame(
        [
            make_fight("fight-1"),
            make_fight(
                legacy_fight_id,
                red_name="BRYCE MITCHELL",
                blue_name="CHARLES ROSA",
                event_date="09/05/2020",
                fight_outcome="red_win",
                record_state="warning",
                identity_status="legacy_fallback",
                red_fighter_id="",
                blue_fighter_id="",
                event_id="",
                prefix="legacy",
                event_name="UFC 249",
                method="Decision",
                round=3,
                time="5:00",
            ),
        ]
    )
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-stable",
                red_name="ALEXANDER VOLKANOVSKI",
                blue_name="MAX HOLLOWAY",
                event_date="27/01/2019",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            ),
            make_scorecard(
                "sc-legacy",
                red_name="BRYCE MITCHELL",
                blue_name="CHARLES ROSA",
                event_date="09/05/2020",
                red_pts="30 30 30",
                blue_pts="27 27 27",
            ),
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.merged) == 2
    assert len(result.attachments) == 1
    assert result.attachments.iloc[0]["scorecard_id"] == "sc-stable"
    assert result.attachments.iloc[0]["fight_id"] == "fight-1"
    legacy_row = result.merged.iloc[1]
    for column in trusted.columns:
        expected = trusted.iloc[1][column]
        actual = legacy_row[column]
        if pd.isna(expected):
            assert pd.isna(actual), column
        else:
            assert actual == expected, column
    assert legacy_row["identity_status"] == "legacy_fallback"
    assert legacy_row["record_state"] == RECORD_STATE_WARNING
    assert legacy_row["scorecard_attachment_status"] == ATTACHMENT_STATUS_ABSENT
    assert legacy_row["scorecard_match_status"] == "none"
    assert pd.isna(legacy_row["scorecard_id"])
    assert pd.isna(legacy_row["red_fighter_total_pts"])
    assert len(result.quarantine) == 1
    assert result.quarantine.iloc[0]["scorecard_id"] == "sc-legacy"
    assert result.quarantine.iloc[0]["check_code"] == SCORECARD_MATCH_UNIQUE

    invalid_missing_id = pd.DataFrame(
        [make_fight("", record_state="warning")]
    )
    with pytest.raises(ValueError, match="missing or invalid fight_id"):
        attach_scorecards_to_trusted_fights(
            invalid_missing_id, pd.DataFrame([make_scorecard("sc-1")])
        )
    invalid_stable = pd.DataFrame(
        [make_fight("", identity_status="stable", record_state="warning")]
    )
    with pytest.raises(ValueError, match="missing or invalid fight_id"):
        attach_scorecards_to_trusted_fights(
            invalid_stable, pd.DataFrame([make_scorecard("sc-1")])
        )


def test_parser_quarantine_high_confidence_does_not_fail_ocr_confidence() -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    scorecards = pd.DataFrame(
        [
            make_scorecard(
                "sc-parser-high",
                record_state=RECORD_STATE_QUARANTINED,
                ocr_confidence=0.95,
            )
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0
    assert len(result.quarantine) == 1
    assert result.quarantine.iloc[0]["check_code"] == SCORECARD_OCR_STRUCTURE
    assert "quarantined" in result.quarantine.iloc[0]["detail"]
    assert_single_outcome_per_check_code(result, "sc-parser-high")
    assert (
        SCORECARD_OCR_CONFIDENCE,
        CHECK_RESULT_PASS,
    ) in check_codes_with_results(result, "sc-parser-high")
    assert (
        SCORECARD_OCR_CONFIDENCE,
        CHECK_RESULT_FAIL,
    ) not in check_codes_with_results(result, "sc-parser-high")


def test_conflicting_duplicate_scorecards_replace_outcome_pass_with_fail() -> None:
    trusted = pd.DataFrame([make_fight("fight-1", fight_outcome="red_win")])
    scorecards = pd.DataFrame(
        [
            make_scorecard("sc-a", red_pts="49 48 48", blue_pts="46 47 47"),
            make_scorecard("sc-b", red_pts="50 49 49", blue_pts="45 46 46"),
            make_scorecard(
                "sc-claimed",
                fight_id="fight-other",
                red_pts="49 48 48",
                blue_pts="46 47 47",
            ),
        ]
    )

    result = attach_scorecards_to_trusted_fights(trusted, scorecards)

    assert len(result.attachments) == 0
    for scorecard_id in ("sc-a", "sc-b", "sc-claimed"):
        assert_single_outcome_per_check_code(result, scorecard_id)
        codes = check_codes_with_results(result, scorecard_id)
        assert (SCORECARD_MATCH_MISMATCH, CHECK_RESULT_PASS) not in codes
        assert (SCORECARD_MATCH_MISMATCH, CHECK_RESULT_FAIL) in codes
    conflict_ids = set(
        result.quarantine.loc[
            result.quarantine["check_code"] == SCORECARD_MATCH_MISMATCH,
            "scorecard_id",
        ].tolist()
    )
    assert conflict_ids == {"sc-a", "sc-b", "sc-claimed"}
    claimed_detail = result.quarantine.loc[
        result.quarantine["scorecard_id"] == "sc-claimed", "detail"
    ].iloc[0]
    assert "claimed fight_id=fight-other" in claimed_detail
    assert "scorecard_outcome=red_win agrees with fight_outcome=red_win" in claimed_detail


def test_invalid_trusted_fights_raise_value_errors() -> None:
    scorecards = pd.DataFrame([make_scorecard("sc-1")])

    missing_columns = pd.DataFrame([{"fight_id": "fight-1"}])
    with pytest.raises(ValueError, match="missing required columns"):
        attach_scorecards_to_trusted_fights(missing_columns, scorecards)

    missing_id = pd.DataFrame([make_fight(fight_id="-")])
    with pytest.raises(ValueError, match="missing or invalid fight_id"):
        attach_scorecards_to_trusted_fights(missing_id, scorecards)

    duplicate_ids = pd.DataFrame(
        [make_fight("fight-1"), make_fight("fight-1", prefix="two")]
    )
    with pytest.raises(ValueError, match="duplicate fight_id"):
        attach_scorecards_to_trusted_fights(duplicate_ids, scorecards)

    unknown_state = pd.DataFrame([make_fight("fight-1", record_state="mystery")])
    with pytest.raises(ValueError, match="unknown record_state"):
        attach_scorecards_to_trusted_fights(unknown_state, scorecards)

    with pytest.raises(TypeError, match="scorecards must be"):
        attach_scorecards_to_trusted_fights(
            pd.DataFrame([make_fight("fight-1")]),
            [make_scorecard("sc-1")],  # type: ignore[arg-type]
        )

    with pytest.raises(TypeError, match="certified_rounds must be"):
        attach_scorecards_to_trusted_fights(
            pd.DataFrame([make_fight("fight-1")]),
            scorecards,
            certified_rounds=[],  # type: ignore[arg-type]
        )
