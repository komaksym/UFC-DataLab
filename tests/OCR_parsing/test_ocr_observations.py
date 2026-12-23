"""Deterministic parser-boundary tests for auditable OCR observations.

These tests never start PaddleOCR. They feed OCR-result fixtures directly into
the observation builder and assert provenance, evidence, check results, record
state, and review routing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

import pytest

from src.scorecard_OCR.config import MIN_TOKEN_CONFIDENCE, PARSER_VERSION
from src.scorecard_OCR.ocr import (
    FightData,
    parse_image,
    parse_image_observation,
    process_scorecard_observations,
    save_observations,
)
from src.scorecard_OCR.observations import (
    CHECK_BLUE_JUDGE_TOTALS_REQUIRED,
    CHECK_BLUE_NAME_REQUIRED,
    CHECK_DATE_REQUIRED,
    CHECK_DATE_VALID,
    CHECK_JUDGE_COUNT_EQUAL,
    CHECK_JUDGE_SCORES_IN_RANGE,
    CHECK_JUDGE_SCORES_PARSEABLE,
    CHECK_PARSE_COMPLETED,
    CHECK_RED_JUDGE_TOTALS_REQUIRED,
    CHECK_RED_NAME_REQUIRED,
    CHECK_TOKEN_CONFIDENCE,
    OCR_CHECK_CODES,
    OCR_CHECK_SEVERITIES,
    REASON_EVIDENCE_UNAVAILABLE,
    SEVERITY_HARD,
    STATE_QUARANTINED,
    STATE_VALID,
    STATE_WARNING,
    CheckOutcome,
    ScorecardObservation,
    build_observation_from_ocr_result,
    build_parse_failure_observation,
    derive_record_state,
    extract_date,
    is_total_text,
    normalize_fighter_name,
    normalize_scorecard_date,
    parse_judge_score,
)

IMAGE_PATH = "data/scorecards/scraped_scorecard_images/new_version_scorecards_v1/0.jpg"
RED_NAME = "BRANDON MORENO"
BLUE_NAME = "AMIR ALBAZI"
RAW_DATE = "11/02/2024"
NORMALIZED_DATE = "02/11/2024"
GOOD_RED = ["49", "50", "50"]
GOOD_BLUE = ["46", "45", "45"]

Token = Tuple[str, Optional[float]]


def _item(text: str, confidence: Optional[float] = 0.99) -> List[Any]:
    payload: List[Any] = [text]
    if confidence is not None:
        payload.append(confidence)
    return [[[0, 0], [10, 0], [10, 10], [0, 10]], tuple(payload)]


def _result(tokens: Sequence[Token]) -> List[List[List[Any]]]:
    return [[_item(text, confidence) for text, confidence in tokens]]


def _scorecard_tokens(
    red_totals: Sequence[str],
    blue_totals: Sequence[str],
    *,
    red_name: Optional[str] = RED_NAME,
    blue_name: Optional[str] = BLUE_NAME,
    date_text: Optional[str] = RAW_DATE,
    default_confidence: Optional[float] = 0.99,
    overrides: Optional[dict[str, Optional[float]]] = None,
) -> List[Token]:
    tokens: List[Token] = []
    confidence_by_text = overrides or {}

    def add(text: str) -> None:
        tokens.append((text, confidence_by_text.get(text, default_confidence)))

    if red_name is not None:
        add(red_name)
    add("vs.")
    if blue_name is not None:
        add(blue_name)
    if date_text is not None:
        add(date_text)
    for index in range(max(len(red_totals), len(blue_totals))):
        if index < len(red_totals):
            add(red_totals[index])
        add("Total")
        if index < len(blue_totals):
            add(blue_totals[index])
    return tokens


def _obs(tokens: Sequence[Token], **kwargs: Any) -> ScorecardObservation:
    return build_observation_from_ocr_result(IMAGE_PATH, _result(tokens), **kwargs)


def _check(observation: ScorecardObservation, code: str) -> CheckOutcome:
    check = observation.get_check(code)
    assert check is not None, f"Missing check {code}"
    return check


def test_valid_scorecard_observation_preserves_provenance_and_evidence() -> None:
    tokens = _scorecard_tokens(GOOD_RED, GOOD_BLUE)
    observation = _obs(tokens)

    assert observation.record_state == STATE_VALID == "valid"
    assert observation.review_required is False
    assert observation.failed_checks == ()
    assert observation.review_reasons == ()
    assert observation.failed_check_codes == ()
    assert observation.image_path == IMAGE_PATH
    assert observation.parser_version == PARSER_VERSION
    assert observation.ocr_engine == "paddleocr"
    assert observation.parse_error is None

    assert observation.red_fighter_name == RED_NAME
    assert observation.blue_fighter_name == BLUE_NAME
    assert observation.date == NORMALIZED_DATE
    assert observation.raw_red_fighter_name == RED_NAME
    assert observation.raw_blue_fighter_name == BLUE_NAME
    assert observation.raw_date == RAW_DATE

    assert observation.red_judge_totals == ("49", "50", "50")
    assert observation.blue_judge_totals == ("46", "45", "45")
    assert observation.red_judge_scores == (49, 50, 50)
    assert observation.blue_judge_scores == (46, 45, 45)

    assert len(observation.evidence) == len(tokens)
    assert observation.evidence[0].text == RED_NAME
    assert observation.evidence[0].confidence == 0.99
    assert all(token.confidence == 0.99 for token in observation.evidence)

    assert all(check.result == "pass" for check in observation.checks)
    assert _check(observation, CHECK_PARSE_COMPLETED).result == "pass"
    assert _check(observation, CHECK_DATE_VALID).detail == f"Date normalized to {NORMALIZED_DATE}."


@pytest.mark.parametrize(
    ("red_totals", "blue_totals"),
    [
        (["49", "49"], ["46", "46"]),
        (["49", "50", "50", "48"], ["46", "45", "45", "44"]),
        (["50", "49", "49", "49", "50"], ["45", "46", "45", "45", "44"]),
    ],
)
def test_variable_length_judge_vectors_are_preserved(
    red_totals: List[str], blue_totals: List[str]
) -> None:
    observation = _obs(_scorecard_tokens(red_totals, blue_totals))

    assert observation.record_state == STATE_VALID
    assert observation.red_judge_totals == tuple(red_totals)
    assert observation.blue_judge_totals == tuple(blue_totals)
    assert len(observation.red_judge_totals) == len(blue_totals)
    assert len(observation.blue_judge_totals) == len(red_totals)
    count_check = _check(observation, CHECK_JUDGE_COUNT_EQUAL)
    assert count_check.result == "pass"
    assert count_check.severity == "hard"


def test_missing_blue_judge_score_is_quarantined_without_truncation_or_padding() -> None:
    observation = _obs(_scorecard_tokens(["49", "50", "50"], ["46", "45"]))

    assert observation.red_judge_totals == ("49", "50", "50")
    assert observation.blue_judge_totals == ("46", "45")
    assert observation.record_state == STATE_QUARANTINED
    assert observation.review_required is True
    count_check = _check(observation, CHECK_JUDGE_COUNT_EQUAL)
    assert count_check.result == "fail"
    assert count_check.severity == "hard"
    assert count_check.detail == (
        "Red has 3 judge totals; blue has 2; refusing to truncate or pad."
    )
    assert CHECK_JUDGE_COUNT_EQUAL in observation.failed_check_codes


def test_missing_red_judge_score_is_not_padded_to_match_blue() -> None:
    raw_result = [
        [_item(RED_NAME), _item("vs."), _item(BLUE_NAME), _item(RAW_DATE)],
        [_item("Total"), _item("46"), _item("49"), _item("Total"), _item("45")],
    ]
    observation = build_observation_from_ocr_result(IMAGE_PATH, raw_result)

    assert observation.red_judge_totals == ("49",)
    assert observation.blue_judge_totals == ("46", "45")
    assert observation.record_state == STATE_QUARANTINED
    assert _check(observation, CHECK_JUDGE_COUNT_EQUAL).result == "fail"
    assert CHECK_JUDGE_COUNT_EQUAL in observation.failed_check_codes


def test_extra_judge_score_for_one_fighter_is_quarantined_without_truncation() -> None:
    observation = _obs(_scorecard_tokens(["49", "50", "50", "48"], ["46", "45", "45"]))

    assert observation.red_judge_totals == ("49", "50", "50", "48")
    assert observation.blue_judge_totals == ("46", "45", "45")
    assert observation.record_state == STATE_QUARANTINED
    count_check = _check(observation, CHECK_JUDGE_COUNT_EQUAL)
    assert count_check.result == "fail"
    assert "Red has 4 judge totals; blue has 3" in count_check.detail


def test_transposed_digit_is_flagged_and_not_corrected() -> None:
    observation = _obs(_scorecard_tokens(["94", "50", "50"], GOOD_BLUE))

    assert observation.red_judge_totals == ("94", "50", "50")
    assert observation.red_judge_scores == (94, 50, 50)
    assert observation.record_state == STATE_QUARANTINED
    assert observation.review_required is True
    parseable_check = _check(observation, CHECK_JUDGE_SCORES_PARSEABLE)
    range_check = _check(observation, CHECK_JUDGE_SCORES_IN_RANGE)
    assert parseable_check.result == "pass"
    assert range_check.result == "fail"
    assert range_check.severity == "hard"
    assert "'94'" in range_check.detail
    assert CHECK_JUDGE_SCORES_IN_RANGE in observation.failed_check_codes


@pytest.mark.parametrize("invalid_score", ["4O", "abc", "-5", "10-9", "05", "49.5"])
def test_invalid_score_text_is_quarantined_and_raw_value_retained(invalid_score: str) -> None:
    observation = _obs(_scorecard_tokens([invalid_score, "50", "50"], GOOD_BLUE))

    assert observation.red_judge_totals == (invalid_score, "50", "50")
    assert observation.red_judge_scores is None
    assert observation.record_state == STATE_QUARANTINED
    parseable_check = _check(observation, CHECK_JUDGE_SCORES_PARSEABLE)
    assert parseable_check.result == "fail"
    assert parseable_check.severity == "hard"
    assert repr(invalid_score) in parseable_check.detail
    assert CHECK_JUDGE_SCORES_PARSEABLE in observation.failed_check_codes


def test_unparseable_vectors_leave_range_check_not_checked() -> None:
    observation = _obs(_scorecard_tokens(["abc", "def", "ghi"], ["j", "k", "l"]))

    assert observation.record_state == STATE_QUARANTINED
    assert _check(observation, CHECK_JUDGE_SCORES_PARSEABLE).result == "fail"
    range_check = _check(observation, CHECK_JUDGE_SCORES_IN_RANGE)
    assert range_check.result == "not_checked"
    assert range_check.reason == REASON_EVIDENCE_UNAVAILABLE
    assert range_check.severity == "hard"


def test_missing_names_and_date_are_quarantined_with_requiredness_checks() -> None:
    observation = _obs(
        _scorecard_tokens(
            GOOD_RED,
            GOOD_BLUE,
            red_name=None,
            blue_name=None,
            date_text=None,
        )
    )

    assert observation.raw_red_fighter_name is None
    assert observation.raw_blue_fighter_name is None
    assert observation.raw_date is None
    assert observation.red_fighter_name is None
    assert observation.blue_fighter_name is None
    assert observation.date is None
    assert observation.red_judge_totals == ("49", "50", "50")
    assert observation.blue_judge_totals == ("46", "45", "45")
    assert len(observation.evidence) > 0

    assert _check(observation, CHECK_PARSE_COMPLETED).result == "pass"
    for code in (
        CHECK_RED_NAME_REQUIRED,
        CHECK_BLUE_NAME_REQUIRED,
        CHECK_DATE_REQUIRED,
    ):
        check = _check(observation, code)
        assert check.result == "fail"
        assert check.severity == "hard"
    date_valid = _check(observation, CHECK_DATE_VALID)
    assert date_valid.result == "not_checked"
    assert date_valid.reason == REASON_EVIDENCE_UNAVAILABLE
    assert observation.record_state == STATE_QUARANTINED
    assert observation.review_required is True
    assert CHECK_PARSE_COMPLETED not in observation.failed_check_codes
    for code in (
        CHECK_RED_JUDGE_TOTALS_REQUIRED,
        CHECK_BLUE_JUDGE_TOTALS_REQUIRED,
        CHECK_JUDGE_SCORES_PARSEABLE,
        CHECK_JUDGE_SCORES_IN_RANGE,
        CHECK_TOKEN_CONFIDENCE,
    ):
        assert _check(observation, code).result == "pass"


def test_placeholder_name_and_missing_scores_are_requiredness_failures() -> None:
    tokens: List[Token] = [("-", 0.99), ("vs.", 0.99), ("AMIR ALBAZI", 0.99), (RAW_DATE, 0.99)]
    observation = _obs(tokens)

    assert observation.raw_red_fighter_name == "-"
    assert observation.red_fighter_name is None
    red_name_check = _check(observation, CHECK_RED_NAME_REQUIRED)
    assert red_name_check.result == "fail"
    assert "placeholder" in red_name_check.detail
    assert _check(observation, CHECK_BLUE_NAME_REQUIRED).result == "pass"
    assert _check(observation, CHECK_RED_JUDGE_TOTALS_REQUIRED).result == "fail"
    assert _check(observation, CHECK_BLUE_JUDGE_TOTALS_REQUIRED).result == "fail"
    count_check = _check(observation, CHECK_JUDGE_COUNT_EQUAL)
    assert count_check.result == "not_checked"
    assert count_check.reason == REASON_EVIDENCE_UNAVAILABLE
    assert _check(observation, CHECK_JUDGE_SCORES_PARSEABLE).result == "not_checked"
    assert _check(observation, CHECK_JUDGE_SCORES_IN_RANGE).result == "not_checked"
    assert observation.record_state == STATE_QUARANTINED


def test_invalid_calendar_date_is_quarantined_with_raw_date_preserved() -> None:
    observation = _obs(_scorecard_tokens(GOOD_RED, GOOD_BLUE, date_text="13/40/2024"))

    assert observation.raw_date == "13/40/2024"
    assert observation.date is None
    assert _check(observation, CHECK_DATE_REQUIRED).result == "pass"
    date_valid = _check(observation, CHECK_DATE_VALID)
    assert date_valid.result == "fail"
    assert date_valid.severity == "hard"
    assert "13/40/2024" in date_valid.detail
    assert observation.record_state == STATE_QUARANTINED
    assert CHECK_DATE_VALID in observation.failed_check_codes


def test_low_confidence_token_quarantined_with_confidence_evidence() -> None:
    observation = _obs(_scorecard_tokens(GOOD_RED, GOOD_BLUE, overrides={RAW_DATE: 0.42}))

    assert observation.record_state == STATE_QUARANTINED
    assert observation.review_required is True
    confidence_check = _check(observation, CHECK_TOKEN_CONFIDENCE)
    assert confidence_check.result == "fail"
    assert confidence_check.severity == "hard"
    assert f"{MIN_TOKEN_CONFIDENCE:.2f}" in confidence_check.detail
    assert "0.42" in confidence_check.detail
    date_tokens = [token for token in observation.evidence if token.text == RAW_DATE]
    assert len(date_tokens) == 1
    assert date_tokens[0].confidence == 0.42
    assert observation.raw_date == RAW_DATE
    assert observation.date == NORMALIZED_DATE
    assert CHECK_TOKEN_CONFIDENCE in observation.failed_check_codes


def test_configured_confidence_threshold_is_honored() -> None:
    observation = _obs(
        _scorecard_tokens(GOOD_RED, GOOD_BLUE, overrides={RAW_DATE: 0.42}),
        min_confidence=0.30,
    )

    assert observation.record_state == STATE_VALID
    assert _check(observation, CHECK_TOKEN_CONFIDENCE).result == "pass"


@pytest.mark.parametrize(
    "overrides",
    [
        None,
        {RAW_DATE: None},
    ],
)
def test_unavailable_confidence_is_not_checked_warning(
    overrides: Optional[dict[str, Optional[float]]],
) -> None:
    tokens = _scorecard_tokens(
        GOOD_RED,
        GOOD_BLUE,
        default_confidence=None if overrides is None else 0.99,
        overrides=overrides,
    )
    observation = _obs(tokens)

    assert observation.record_state == STATE_WARNING
    assert observation.review_required is True
    assert observation.failed_check_codes == ()
    assert [check.code for check in observation.review_reasons] == [CHECK_TOKEN_CONFIDENCE]
    confidence_check = _check(observation, CHECK_TOKEN_CONFIDENCE)
    assert confidence_check.result == "not_checked"
    assert confidence_check.reason == REASON_EVIDENCE_UNAVAILABLE
    assert confidence_check.severity == "hard"
    assert all(
        check.result == "pass" for check in observation.checks if check.code != CHECK_TOKEN_CONFIDENCE
    )


@pytest.mark.parametrize(
    "raw_result",
    [
        None,
        [],
        "not-a-result",
        [None],
        [["not-an-item"]],
        [[["missing-box-and-payload"]]],
    ],
)
def test_malformed_and_empty_ocr_results_become_quarantined_observations(
    raw_result: object,
) -> None:
    observation = build_observation_from_ocr_result(IMAGE_PATH, raw_result)

    assert observation.image_path == IMAGE_PATH
    assert observation.parser_version == PARSER_VERSION
    assert observation.record_state == STATE_QUARANTINED
    assert observation.review_required is True
    assert observation.evidence == ()
    assert observation.parse_error is not None
    parse_check = _check(observation, CHECK_PARSE_COMPLETED)
    assert parse_check.result == "fail"
    assert parse_check.severity == "hard"
    assert CHECK_PARSE_COMPLETED in observation.failed_check_codes
    assert _check(observation, CHECK_RED_NAME_REQUIRED).result == "fail"
    assert _check(observation, CHECK_BLUE_NAME_REQUIRED).result == "fail"
    assert _check(observation, CHECK_DATE_REQUIRED).result == "fail"
    assert _check(observation, CHECK_DATE_VALID).result == "not_checked"
    assert _check(observation, CHECK_RED_JUDGE_TOTALS_REQUIRED).result == "fail"
    assert _check(observation, CHECK_BLUE_JUDGE_TOTALS_REQUIRED).result == "fail"
    assert _check(observation, CHECK_JUDGE_COUNT_EQUAL).result == "not_checked"
    assert _check(observation, CHECK_JUDGE_SCORES_PARSEABLE).result == "not_checked"
    assert _check(observation, CHECK_JUDGE_SCORES_IN_RANGE).result == "not_checked"
    assert _check(observation, CHECK_TOKEN_CONFIDENCE).result == "not_checked"
    for check in observation.checks:
        if check.result == "not_checked":
            assert check.reason == REASON_EVIDENCE_UNAVAILABLE


def test_malformed_item_preserves_valid_evidence_while_quarantining() -> None:
    raw_result = [
        [
            _item(RED_NAME),
            _item("vs."),
            _item(BLUE_NAME),
            _item(RAW_DATE),
            "malformed-item",
            _item("49"),
            _item("Total"),
            _item("46"),
        ]
    ]
    observation = build_observation_from_ocr_result(IMAGE_PATH, raw_result)

    assert observation.record_state == STATE_QUARANTINED
    assert observation.raw_red_fighter_name == RED_NAME
    assert observation.raw_blue_fighter_name == BLUE_NAME
    assert observation.raw_date == RAW_DATE
    assert observation.red_judge_totals == ("49",)
    assert observation.blue_judge_totals == ("46",)
    assert [token.text for token in observation.evidence] == [
        RED_NAME,
        "vs.",
        BLUE_NAME,
        RAW_DATE,
        "49",
        "Total",
        "46",
    ]
    assert observation.parse_error is not None
    assert "Malformed OCR item" in observation.parse_error
    assert _check(observation, CHECK_PARSE_COMPLETED).result == "fail"


def test_parse_failure_observation_and_runner_failure_stay_reviewable() -> None:
    failure = build_parse_failure_observation(IMAGE_PATH, "OCR engine unavailable")
    assert failure.image_path == IMAGE_PATH
    assert failure.record_state == STATE_QUARANTINED
    assert failure.parse_error is not None
    assert "OCR engine unavailable" in failure.parse_error
    assert CHECK_PARSE_COMPLETED in failure.failed_check_codes
    assert failure.evidence == ()

    def _failing_runner(image_path: str) -> object:
        raise OSError(f"engine unavailable for {image_path}")

    observed_failure = parse_image_observation(IMAGE_PATH, ocr_runner=_failing_runner)
    assert observed_failure.image_path == IMAGE_PATH
    assert observed_failure.record_state == STATE_QUARANTINED
    assert observed_failure.parse_error is not None
    assert "OSError" in observed_failure.parse_error
    assert "engine unavailable" in observed_failure.parse_error
    assert CHECK_PARSE_COMPLETED in observed_failure.failed_check_codes

    def _fixture_runner(image_path: str) -> object:
        assert image_path == IMAGE_PATH
        return _result(_scorecard_tokens(GOOD_RED, GOOD_BLUE))

    observed_valid = parse_image_observation(IMAGE_PATH, ocr_runner=_fixture_runner)
    assert observed_valid.record_state == STATE_VALID
    assert observed_valid.red_judge_totals == ("49", "50", "50")
    assert observed_valid.raw_date == RAW_DATE


def test_legacy_parse_image_wraps_observations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.scorecard_OCR.ocr._run_paddleocr",
        lambda image_path: _result(_scorecard_tokens(GOOD_RED, GOOD_BLUE)),
    )
    legacy = parse_image(IMAGE_PATH)

    assert legacy == FightData(
        red_fighter_name=RED_NAME,
        blue_fighter_name=BLUE_NAME,
        date=RAW_DATE,
        red_fighter_total_pts=["49", "50", "50"],
        blue_fighter_total_pts=["46", "45", "45"],
    )
    assert legacy.validate() is True

    monkeypatch.setattr(
        "src.scorecard_OCR.ocr._run_paddleocr",
        lambda image_path: _result(_scorecard_tokens(["94", "50", "50"], GOOD_BLUE)),
    )
    with pytest.raises(ValueError, match="OCR_JUDGE_SCORES_IN_RANGE"):
        parse_image(IMAGE_PATH)


def test_fight_data_validates_variable_length_and_placeholders() -> None:
    valid = FightData(
        red_fighter_name="A",
        blue_fighter_name="B",
        date="11/02/2024",
        red_fighter_total_pts=["49", "49"],
        blue_fighter_total_pts=["46", "46"],
    )
    assert valid.validate() is True

    uneven = FightData(
        red_fighter_name="A",
        blue_fighter_name="B",
        date="11/02/2024",
        red_fighter_total_pts=["49", "49", "49"],
        blue_fighter_total_pts=["46", "46"],
    )
    assert uneven.validate() is False

    placeholder = FightData(
        red_fighter_name="A",
        blue_fighter_name="B",
        date="11/02/2024",
        red_fighter_total_pts=["49", "-", "49"],
        blue_fighter_total_pts=["46", "-", "46"],
    )
    assert placeholder.validate() is False

    missing_name = FightData(
        red_fighter_name="-",
        blue_fighter_name="B",
        date="11/02/2024",
        red_fighter_total_pts=["49", "49"],
        blue_fighter_total_pts=["46", "46"],
    )
    assert missing_name.validate() is False


def test_check_outcome_requires_reason_for_not_checked_and_derives_states() -> None:
    with pytest.raises(ValueError, match="requires a reason"):
        CheckOutcome(code="OCR_TEST", severity="hard", result="not_checked")

    not_checked = CheckOutcome(
        code="OCR_TEST",
        severity="hard",
        result="not_checked",
        reason=REASON_EVIDENCE_UNAVAILABLE,
    )
    warning_fail = CheckOutcome(code="OCR_WARN", severity="warning", result="fail")
    hard_fail = CheckOutcome(code="OCR_HARD", severity="hard", result="fail")
    passed = CheckOutcome(code="OCR_PASS", severity="hard", result="pass")

    assert derive_record_state([passed]) == "valid"
    assert derive_record_state([passed, warning_fail]) == "warning"
    assert derive_record_state([passed, not_checked]) == "warning"
    assert derive_record_state([passed, hard_fail]) == "quarantined"
    assert derive_record_state([not_checked, hard_fail]) == "quarantined"


def test_check_outcome_to_dict_omits_reason_unless_not_checked() -> None:
    passed = CheckOutcome(
        code="OCR_TEST",
        severity="hard",
        result="pass",
        detail="ok",
    )
    failed = CheckOutcome(
        code="OCR_TEST",
        severity="hard",
        result="fail",
        detail="bad",
    )
    not_checked = CheckOutcome(
        code="OCR_TEST",
        severity="hard",
        result="not_checked",
        reason=REASON_EVIDENCE_UNAVAILABLE,
        detail="missing",
    )

    assert passed.to_dict() == {
        "code": "OCR_TEST",
        "severity": "hard",
        "result": "pass",
        "detail": "ok",
    }
    assert "reason" not in passed.to_dict()
    assert failed.to_dict() == {
        "code": "OCR_TEST",
        "severity": "hard",
        "result": "fail",
        "detail": "bad",
    }
    assert "reason" not in failed.to_dict()
    assert not_checked.to_dict() == {
        "code": "OCR_TEST",
        "severity": "hard",
        "result": "not_checked",
        "reason": REASON_EVIDENCE_UNAVAILABLE,
        "detail": "missing",
    }

    observation = _obs(_scorecard_tokens(GOOD_RED, GOOD_BLUE))
    assert all("reason" not in check for check in observation.to_dict()["checks"])
    warning_observation = _obs(
        _scorecard_tokens(GOOD_RED, GOOD_BLUE, default_confidence=None)
    )
    serialized_checks = warning_observation.to_dict()["checks"]
    not_checked_payloads = [
        check for check in serialized_checks if check["result"] == "not_checked"
    ]
    assert not_checked_payloads
    assert all(
        check["reason"] == REASON_EVIDENCE_UNAVAILABLE
        for check in not_checked_payloads
    )


def test_observations_export_check_code_registry() -> None:
    expected_codes = (
        CHECK_PARSE_COMPLETED,
        CHECK_RED_NAME_REQUIRED,
        CHECK_BLUE_NAME_REQUIRED,
        CHECK_DATE_REQUIRED,
        CHECK_DATE_VALID,
        CHECK_RED_JUDGE_TOTALS_REQUIRED,
        CHECK_BLUE_JUDGE_TOTALS_REQUIRED,
        CHECK_JUDGE_COUNT_EQUAL,
        CHECK_JUDGE_SCORES_PARSEABLE,
        CHECK_JUDGE_SCORES_IN_RANGE,
        CHECK_TOKEN_CONFIDENCE,
    )
    assert OCR_CHECK_CODES == expected_codes
    assert OCR_CHECK_SEVERITIES == {
        code: SEVERITY_HARD for code in expected_codes
    }


def test_normalization_and_parsing_helpers() -> None:
    assert normalize_fighter_name("  brandon   moreno ") == "BRANDON MORENO"
    assert normalize_fighter_name("-") is None
    assert normalize_fighter_name(None) is None
    assert normalize_scorecard_date("11/02/2024") == "02/11/2024"
    assert normalize_scorecard_date("13/40/2024") is None
    assert normalize_scorecard_date(None) is None
    assert parse_judge_score(" 49 ") == 49
    assert parse_judge_score("05") is None
    assert parse_judge_score("-") is None
    assert parse_judge_score("4O") is None
    assert extract_date("UFC 306 11/02/2024") == "11/02/2024"
    assert extract_date("no date here") is None
    assert is_total_text("Totai") is True
    assert is_total_text("Total Score") is False


def test_observation_to_dict_and_jsonl_save(tmp_path: Path) -> None:
    valid_observation = _obs(_scorecard_tokens(GOOD_RED, GOOD_BLUE))
    invalid_observation = _obs(_scorecard_tokens(["94", "50", "50"], GOOD_BLUE))

    payload = valid_observation.to_dict()
    assert payload["image_path"] == IMAGE_PATH
    assert payload["parser_version"] == PARSER_VERSION
    assert payload["ocr_engine"] == "paddleocr"
    assert payload["normalized"] == {
        "red_fighter_name": RED_NAME,
        "blue_fighter_name": BLUE_NAME,
        "date": NORMALIZED_DATE,
    }
    assert payload["raw"]["red_judge_totals"] == GOOD_RED
    assert payload["raw"]["blue_judge_totals"] == GOOD_BLUE
    assert payload["raw"]["date"] == RAW_DATE
    assert payload["record_state"] == "valid"
    assert payload["review_required"] is False
    assert payload["evidence"][0] == {"text": RED_NAME, "confidence": 0.99}
    assert len(payload["checks"]) == len(valid_observation.checks)
    json.dumps(payload)

    output_path = tmp_path / "nested" / "observations.jsonl"
    saved_path = save_observations([valid_observation, invalid_observation], output_path)
    assert saved_path == output_path
    lines = output_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == valid_observation.to_dict()
    assert json.loads(lines[1]) == invalid_observation.to_dict()
    assert json.loads(lines[1])["record_state"] == "quarantined"
    assert json.loads(lines[1])["review_required"] is True


def test_process_scorecard_observations_without_live_ocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    input_path = tmp_path / "images"
    input_path.mkdir()
    (input_path / "a.jpg").write_bytes(b"")
    (input_path / "b.jpg").write_bytes(b"")
    output_path = tmp_path / "observations.jsonl"

    def _fake_parse(image_path: str) -> ScorecardObservation:
        if image_path.endswith("a.jpg"):
            raw_result = _result(_scorecard_tokens(GOOD_RED, GOOD_BLUE))
        else:
            raw_result = _result(_scorecard_tokens(["94", "50", "50"], GOOD_BLUE))
        return build_observation_from_ocr_result(image_path, raw_result)

    monkeypatch.setattr("src.scorecard_OCR.ocr.parse_image_observation", _fake_parse)
    observations = process_scorecard_observations(
        input_path, output_path=output_path, num_workers=1
    )

    assert len(observations) == 2
    assert {observation.record_state for observation in observations} == {
        "valid",
        "quarantined",
    }
    lines = output_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(json.loads(line)["image_path"].startswith(str(input_path)) for line in lines)
