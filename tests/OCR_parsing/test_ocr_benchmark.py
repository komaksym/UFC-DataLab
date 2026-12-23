"""Deterministic tests for the versioned OCR transcription quality benchmark."""

from __future__ import annotations

import csv
import dataclasses
import json
import math
import shutil
from pathlib import Path
from typing import Any, Callable

import pytest

from src.scorecard_OCR.benchmark import (
    BENCHMARK_FIELDS,
    BENCHMARK_FIXTURE_VERSION,
    BENCHMARK_ID,
    BENCHMARK_VERSION,
    CONFIDENCE_LEVEL,
    DEFAULT_BENCHMARK_DIR,
    PARSER_VERSION,
    STRATIFICATION_KEYS,
    SUPPORTED_PARSER_VERSIONS,
    Z_95,
    BenchmarkFixtureError,
    BenchmarkFixtures,
    BenchmarkScorecardObservation,
    ConfidenceInterval,
    evaluate_benchmark,
    load_and_evaluate_benchmark,
    load_benchmark,
    main,
    normalize_field_value,
    wilson_score_interval,
    write_benchmark_report,
)
from src.scorecard_OCR.config import PARSER_VERSION as CONFIG_PARSER_VERSION

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = PROJECT_ROOT / "data/scorecards/benchmark/v1"
IMAGES_ROOT = PROJECT_ROOT / "data/scorecards/scraped_scorecard_images"
SCORECARDS_CSV = PROJECT_ROOT / "data/scorecards/OCR_parsed_scorecards/SCORECARDS.csv"


def _copy_fixtures(tmp_path: Path, name: str) -> Path:
    destination = tmp_path / name
    shutil.copytree(FIXTURE_DIR, destination)
    return destination


def _edit_manifest(directory: Path, mutate: Callable[[dict[str, Any]], None]) -> None:
    path = directory / "manifest.json"
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    mutate(manifest)
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_default_fixture_dir_and_manifest_document_method() -> None:
    assert DEFAULT_BENCHMARK_DIR == FIXTURE_DIR
    fixtures = load_benchmark()
    manifest = fixtures.manifest

    assert manifest.benchmark_id == BENCHMARK_ID
    assert manifest.benchmark_version == BENCHMARK_VERSION == "1.0.0"
    assert manifest.fixture_version == BENCHMARK_FIXTURE_VERSION == "v1"
    assert manifest.parser_version == PARSER_VERSION == "scorecard-ocr-legacy-v1"
    assert CONFIG_PARSER_VERSION == "scorecard-ocr-v1"
    assert SUPPORTED_PARSER_VERSIONS == {
        "scorecard-ocr-legacy-v1",
        "scorecard-ocr-v1",
    }
    assert manifest.fields == BENCHMARK_FIELDS
    assert manifest.sampling["method"]
    assert manifest.sampling["stratification_keys"] == list(STRATIFICATION_KEYS)
    assert manifest.sampling["frame_size"] == 2147
    assert manifest.adjudication["method"]
    assert manifest.adjudication["inputs"]
    assert manifest.confidence_interval["method"] == "wilson_score"
    assert manifest.confidence_interval["confidence_level"] == CONFIDENCE_LEVEL
    assert manifest.confidence_interval["z"] == Z_95
    assert "not a universal error bound" in manifest.confidence_interval["scope"]
    assert len(manifest.limitations) >= 4
    assert len(fixtures.observations) == 16
    assert len(fixtures.adjudications) == 16
    assert len(manifest.strata) == 12
    assert all(
        isinstance(observation, BenchmarkScorecardObservation)
        for observation in fixtures.observations
    )


def test_report_documents_sampling_versions_and_strata() -> None:
    fixtures = load_benchmark()
    payload = load_and_evaluate_benchmark().to_dict()

    assert payload["benchmark"] == {
        "benchmark_id": BENCHMARK_ID,
        "benchmark_version": BENCHMARK_VERSION,
        "fixture_version": BENCHMARK_FIXTURE_VERSION,
        "parser_version": PARSER_VERSION,
        "parser_description": fixtures.manifest.parser_description,
    }
    assert payload["sampling"] == fixtures.manifest.sampling
    assert payload["adjudication"] == fixtures.manifest.adjudication
    assert payload["confidence_interval"] == fixtures.manifest.confidence_interval
    assert payload["limitations"] == list(fixtures.manifest.limitations)

    sample = payload["sample"]
    assert sample["record_count"] == 16
    assert sample["field_observation_count"] == 80
    assert sample["field_count_per_record"] == 5
    assert sample["frame_record_count"] == 2147
    assert sample["fields"] == list(BENCHMARK_FIELDS)
    assert sample["layout_version_counts"] == {
        "new_version_scorecards_v1": 5,
        "new_version_scorecards_v2": 8,
        "old_version_scorecards": 3,
    }
    assert sample["year_counts"] == {"2020": 8, "2022": 7, "2024": 1}
    assert sample["score_pattern_counts"] == {
        "five_round_decision": 6,
        "missing_total_placeholder": 3,
        "split_decision": 4,
        "three_round_decision": 3,
    }
    assert sample["image_naming_version_counts"] == {
        "fighter_pair_event_slug": 14,
        "numeric_index": 2,
    }
    assert set(sample["layout_version_counts"]) == {
        "old_version_scorecards",
        "new_version_scorecards_v1",
        "new_version_scorecards_v2",
    }
    assert set(sample["year_counts"]) == {"2020", "2022", "2024"}
    assert len(sample["score_pattern_counts"]) == 4
    assert len(sample["image_naming_version_counts"]) == 2


def test_field_and_whole_record_agreement() -> None:
    payload = load_and_evaluate_benchmark().to_dict()

    overall = payload["field_agreement"]["overall"]
    assert overall["correct"] == 76
    assert overall["total"] == 80
    assert overall["rate"] == 0.95

    per_field = payload["field_agreement"]["per_field"]
    assert list(per_field) == list(BENCHMARK_FIELDS)
    expected = {
        "red_fighter_name": (15, 16, 0.9375),
        "blue_fighter_name": (16, 16, 1.0),
        "event_date": (13, 16, 0.8125),
        "red_fighter_total_pts": (16, 16, 1.0),
        "blue_fighter_total_pts": (16, 16, 1.0),
    }
    for field_name, (correct, total, rate) in expected.items():
        metric = per_field[field_name]
        assert metric["correct"] == correct
        assert metric["total"] == total
        assert metric["rate"] == rate
        assert metric["ci_95"]["lower"] <= rate <= metric["ci_95"]["upper"]

    whole = payload["whole_record_agreement"]
    assert whole["correct"] == 13
    assert whole["total"] == 16
    assert whole["rate"] == 0.8125
    assert sum(metric["correct"] for metric in per_field.values()) == overall["correct"]
    assert sum(metric["total"] for metric in per_field.values()) == overall["total"]


def test_disagreements_are_explicit_and_not_auto_corrected() -> None:
    disagreements = load_and_evaluate_benchmark().to_dict()["disagreements"]

    assert [(entry["record_id"], entry["field"]) for entry in disagreements] == [
        ("old-2020-01", "event_date"),
        ("old-2020-02", "red_fighter_name"),
        ("old-2020-02", "event_date"),
        ("old-2020-03", "event_date"),
    ]
    assert disagreements[0]["observed"] == "10/05/2020"
    assert disagreements[0]["adjudicated"] == "09/05/2020"
    assert disagreements[1]["observed"] == "DONAL CERRONE"
    assert disagreements[1]["adjudicated"] == "DONALD CERRONE"
    assert all(
        entry["observed"] != entry["adjudicated"] for entry in disagreements
    )
    # Trailing OCR whitespace is normalized for comparison, never auto-corrected.
    observations = {
        observation.record_id: observation for observation in load_benchmark().observations
    }
    assert observations["v1-2020-05"].values["red_fighter_name"] == "JESSICA ANDRADE "
    assert all(
        entry["record_id"] != "v1-2020-05" for entry in disagreements
    )


def test_confidence_interval_metadata_and_wilson_math() -> None:
    payload = load_and_evaluate_benchmark().to_dict()
    interval_meta = payload["confidence_interval"]

    assert interval_meta["method"] == "wilson_score"
    assert interval_meta["confidence_level"] == 0.95
    assert interval_meta["z"] == pytest.approx(Z_95)
    assert "not a universal error bound" in interval_meta["scope"]
    assert payload["ocr_confidence_policy"]["used_as_accuracy_evidence"] is False
    assert payload["ocr_confidence_policy"]["used_for_auto_correction"] is False

    overall = payload["field_agreement"]["overall"]
    whole = payload["whole_record_agreement"]
    z = Z_95
    proportion = 76 / 80
    total = 80
    denominator = 1.0 + z * z / total
    center = (proportion + z * z / (2.0 * total)) / denominator
    spread = (
        z
        * math.sqrt((proportion * (1.0 - proportion) + z * z / (4.0 * total)) / total)
        / denominator
    )
    assert overall["ci_95"]["lower"] == pytest.approx(max(0.0, center - spread), abs=1e-6)
    assert overall["ci_95"]["upper"] == pytest.approx(min(1.0, center + spread), abs=1e-6)
    assert overall["ci_95"]["lower"] == 0.878377
    assert overall["ci_95"]["upper"] == 0.980386

    metrics = [overall, whole, *payload["field_agreement"]["per_field"].values()]
    for metric in metrics:
        lower = metric["ci_95"]["lower"]
        upper = metric["ci_95"]["upper"]
        assert 0.0 <= lower <= metric["rate"] <= upper <= 1.0

    interval = wilson_score_interval(76, 80)
    assert isinstance(interval, ConfidenceInterval)
    assert interval.lower == 0.878377
    assert interval.upper == 0.980386
    zero = wilson_score_interval(0, 10)
    assert zero.lower == 0.0
    assert zero.upper > 0.0
    perfect = wilson_score_interval(10, 10)
    assert perfect.lower < 1.0
    assert perfect.upper == 1.0

    with pytest.raises(ValueError):
        wilson_score_interval(0, 0)
    with pytest.raises(ValueError):
        wilson_score_interval(11, 10)
    with pytest.raises(ValueError):
        wilson_score_interval(1, 2, z=0.0)


def test_strata_coverage_counts_and_accuracy_sum_to_overall() -> None:
    fixtures = load_benchmark()
    payload = load_and_evaluate_benchmark().to_dict()
    strata = payload["sample"]["strata"]
    assert len(strata) == 12
    assert [entry["stratum_id"] for entry in strata] == sorted(
        entry["stratum_id"] for entry in strata
    )
    manifest_by_id = {
        stratum.stratum_id: stratum for stratum in fixtures.manifest.strata
    }

    total_field_correct = 0
    total_field = 0
    total_whole_correct = 0
    total_whole = 0
    for entry in strata:
        declaration = manifest_by_id[entry["stratum_id"]]
        assert entry["layout_version"] == declaration.layout_version
        assert entry["year"] == declaration.year
        assert entry["score_pattern"] == declaration.score_pattern
        assert entry["frame_count"] == declaration.frame_count
        assert entry["sample_count"] == declaration.sample_count
        assert entry["sample_count"] == len(entry["sample_record_ids"]) >= 1
        assert entry["sampled_fraction"] == round(
            declaration.sample_count / declaration.frame_count, 6
        )
        field_metric = entry["field_agreement"]
        whole_metric = entry["whole_record_agreement"]
        assert field_metric["total"] == declaration.sample_count * 5
        assert whole_metric["total"] == declaration.sample_count
        assert (
            0.0
            <= field_metric["ci_95"]["lower"]
            <= field_metric["rate"]
            <= field_metric["ci_95"]["upper"]
            <= 1.0
        )
        assert (
            0.0
            <= whole_metric["ci_95"]["lower"]
            <= whole_metric["rate"]
            <= whole_metric["ci_95"]["upper"]
            <= 1.0
        )
        total_field_correct += field_metric["correct"]
        total_field += field_metric["total"]
        total_whole_correct += whole_metric["correct"]
        total_whole += whole_metric["total"]

    assert total_field_correct == payload["field_agreement"]["overall"]["correct"] == 76
    assert total_field == payload["sample"]["field_observation_count"] == 80
    assert total_whole_correct == payload["whole_record_agreement"]["correct"] == 13
    assert total_whole == payload["sample"]["record_count"] == 16
    assert sum(entry["sample_count"] for entry in strata) == 16
    assert sum(entry["frame_count"] for entry in strata) == 2147

    by_id = {entry["stratum_id"]: entry for entry in strata}
    old_five = by_id["old_version_scorecards__2020__five_round_decision"]
    assert old_five["sample_record_ids"] == ["old-2020-03"]
    assert old_five["field_agreement"]["correct"] == 4
    assert old_five["field_agreement"]["total"] == 5
    assert old_five["field_agreement"]["rate"] == 0.8
    assert old_five["whole_record_agreement"]["correct"] == 0
    assert old_five["whole_record_agreement"]["rate"] == 0.0

    split = by_id["new_version_scorecards_v2__2022__split_decision"]
    assert split["sample_record_ids"] == ["v2-2022-03", "v2-2022-06"]
    assert split["field_agreement"]["correct"] == 10
    assert split["field_agreement"]["total"] == 10
    assert split["field_agreement"]["rate"] == 1.0
    assert split["whole_record_agreement"]["correct"] == 2
    assert split["whole_record_agreement"]["total"] == 2

    placeholders = by_id["new_version_scorecards_v1__2020__missing_total_placeholder"]
    assert placeholders["sample_record_ids"] == ["v1-2020-02"]
    assert placeholders["field_agreement"]["rate"] == 1.0
    assert placeholders["whole_record_agreement"]["rate"] == 1.0

    v1_five = by_id["new_version_scorecards_v1__2020__five_round_decision"]
    assert v1_five["sample_record_ids"] == ["v1-2020-01", "v1-2020-04"]
    assert v1_five["field_agreement"]["rate"] == 1.0
    assert v1_five["whole_record_agreement"]["rate"] == 1.0

    assert {entry["layout_version"] for entry in strata} == {
        "old_version_scorecards",
        "new_version_scorecards_v1",
        "new_version_scorecards_v2",
    }
    assert {entry["year"] for entry in strata} == {2020, 2022, 2024}
    assert {entry["score_pattern"] for entry in strata} == {
        "five_round_decision",
        "missing_total_placeholder",
        "split_decision",
        "three_round_decision",
    }


def test_ocr_confidence_is_not_proof_and_never_used_in_evaluation() -> None:
    fixtures = load_benchmark()
    payload = evaluate_benchmark(fixtures).to_dict()
    assert payload["ocr_confidence_policy"]["used_as_accuracy_evidence"] is False
    assert payload["ocr_confidence_policy"]["used_for_auto_correction"] is False

    observations = {item.record_id: item for item in fixtures.observations}
    high_confidence_wrong = observations["old-2020-02"]
    assert high_confidence_wrong.mean_ocr_confidence == 0.97
    assert high_confidence_wrong.min_ocr_confidence == 0.95
    assert high_confidence_wrong.values["red_fighter_name"] == "DONAL CERRONE"
    disagreement_keys = {
        (entry["record_id"], entry["field"]) for entry in payload["disagreements"]
    }
    assert ("old-2020-02", "red_fighter_name") in disagreement_keys
    assert ("old-2020-02", "event_date") in disagreement_keys

    low_confidence_correct = observations["v1-2020-03"]
    assert low_confidence_correct.mean_ocr_confidence == 0.66
    assert low_confidence_correct.min_ocr_confidence == 0.38
    assert all(
        entry["record_id"] != low_confidence_correct.record_id
        for entry in payload["disagreements"]
    )

    flipped = BenchmarkFixtures(
        manifest=fixtures.manifest,
        observations=tuple(
            dataclasses.replace(
                observation,
                mean_ocr_confidence=1.0 - observation.mean_ocr_confidence,
                min_ocr_confidence=0.0,
            )
            for observation in fixtures.observations
        ),
        adjudications=fixtures.adjudications,
    )
    assert evaluate_benchmark(flipped).to_json() == evaluate_benchmark(fixtures).to_json()


def test_report_is_byte_for_byte_reproducible(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = evaluate_benchmark(load_benchmark())
    second = evaluate_benchmark(load_benchmark())
    assert first.to_dict() == second.to_dict()
    assert first.to_json() == second.to_json()
    assert first.to_json().endswith("\n")

    published = (FIXTURE_DIR / "report.json").read_bytes()
    assert first.to_json().encode("utf-8") == published

    out_a = tmp_path / "a" / "report.json"
    out_b = tmp_path / "b" / "report.json"
    write_benchmark_report(report=first, output_path=out_a)
    assert write_benchmark_report(second, out_b) == out_b
    assert out_a.read_bytes() == out_b.read_bytes() == published

    out_a.unlink()
    assert main(["--fixtures", str(FIXTURE_DIR), "--output", str(out_a)]) == 0
    assert out_a.read_bytes() == published
    assert main(["--fixtures", str(FIXTURE_DIR)]) == 0
    captured = capsys.readouterr()
    assert captured.out == first.to_json()


def test_loading_ignores_row_order_in_fixture_files(tmp_path: Path) -> None:
    fixture_copy = _copy_fixtures(tmp_path, "reordered")
    for name in ("observations.csv", "adjudications.csv"):
        path = fixture_copy / name
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text(
            "\n".join([lines[0], *reversed(lines[1:])]) + "\n",
            encoding="utf-8",
        )

    reordered = load_and_evaluate_benchmark(fixture_copy)
    expected = load_and_evaluate_benchmark()
    assert reordered.to_json() == expected.to_json()


def test_fixture_validation_rejects_inconsistent_metadata(tmp_path: Path) -> None:
    mismatch = _copy_fixtures(tmp_path, "mismatch")
    _edit_manifest(mismatch, lambda m: m["strata"][1].__setitem__("sample_count", 3))
    with pytest.raises(BenchmarkFixtureError, match="declares 3 sample records"):
        load_benchmark(mismatch)

    version = _copy_fixtures(tmp_path, "version")
    _edit_manifest(version, lambda m: m.__setitem__("benchmark_version", "2.0.0"))
    with pytest.raises(BenchmarkFixtureError, match="Unsupported benchmark_version"):
        load_benchmark(version)

    missing_adjudication = _copy_fixtures(tmp_path, "missing")
    adjudication_path = missing_adjudication / "adjudications.csv"
    lines = adjudication_path.read_text(encoding="utf-8").splitlines()
    adjudication_path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(BenchmarkFixtureError, match="record_ids must match"):
        load_benchmark(missing_adjudication)

    duplicate = _copy_fixtures(tmp_path, "duplicate")
    observation_path = duplicate / "observations.csv"
    lines = observation_path.read_text(encoding="utf-8").splitlines()
    observation_path.write_text(
        "\n".join([lines[0], *lines[1:], lines[1]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(BenchmarkFixtureError, match="duplicate observation record_id"):
        load_benchmark(duplicate)


def test_benchmark_accepts_current_config_parser_version(tmp_path: Path) -> None:
    compatible = _copy_fixtures(tmp_path, "current-parser")
    _edit_manifest(
        compatible,
        lambda manifest: manifest.__setitem__("parser_version", CONFIG_PARSER_VERSION),
    )

    fixtures = load_benchmark(compatible)
    assert fixtures.manifest.parser_version == "scorecard-ocr-v1"
    payload = evaluate_benchmark(fixtures).to_dict()
    assert payload["benchmark"]["parser_version"] == "scorecard-ocr-v1"
    assert payload["field_agreement"] == load_and_evaluate_benchmark().to_dict()[
        "field_agreement"
    ]

    unsupported = _copy_fixtures(tmp_path, "unsupported-parser")
    _edit_manifest(
        unsupported,
        lambda manifest: manifest.__setitem__("parser_version", "scorecard-ocr-v999"),
    )
    with pytest.raises(BenchmarkFixtureError, match="Unsupported parser_version"):
        load_benchmark(unsupported)


def test_benchmark_observations_match_tracked_images_and_scorecards() -> None:
    with (FIXTURE_DIR / "observations.csv").open(
        encoding="utf-8", newline=""
    ) as handle:
        observations = list(csv.DictReader(handle))
    with SCORECARDS_CSV.open(encoding="utf-8", newline="") as handle:
        scorecards = list(csv.DictReader(handle, delimiter=";"))

    assert observations
    for observation in observations:
        image_path = IMAGES_ROOT / observation["image_filename"]
        assert image_path.is_file(), f"Missing tracked scorecard image: {image_path}"
        assert observation["image_filename"].startswith(
            f"{observation['layout_version']}/"
        )
        assert any(
            all(scorecard[field] == observation[field] for field in BENCHMARK_FIELDS)
            for scorecard in scorecards
        ), f"Observation {observation['record_id']} does not match SCORECARDS.csv"


def test_normalize_field_value_is_canonical_without_correction() -> None:
    assert normalize_field_value("red_fighter_name", "  TJ   br0wn ") == "TJ BR0WN"
    assert normalize_field_value("event_date", "1/6/2024") == "01/06/2024"
    assert normalize_field_value("event_date", "01/08/2024") == "01/08/2024"
    assert normalize_field_value("red_fighter_total_pts", " 048  -  28 ") == "48 - 28"
    assert normalize_field_value("blue_fighter_total_pts", "29 30 2b") == "29 30 2B"
    assert normalize_field_value("red_fighter_total_pts", "48 48 49") != (
        normalize_field_value("red_fighter_total_pts", "48 49 49")
    )
    with pytest.raises(ValueError, match="Unsupported benchmark field"):
        normalize_field_value("judge_name", "x")
