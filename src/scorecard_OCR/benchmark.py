"""Deterministic, versioned benchmark for scorecard OCR transcription quality.

The benchmark compares frozen OCR observations against manually adjudicated
fields stored under ``data/scorecards/benchmark/<fixture_version>``. It reports
field-level and whole-record agreement with empirical 95% Wilson score
confidence intervals. It never runs OCR inference, reads images, or uses OCR
confidence as evidence of correctness.

Fixture layout:
- ``manifest.json`` documents the benchmark/parser version, sampling method,
  strata, adjudication inputs, confidence-interval method, and limitations.
- ``observations.csv`` holds the frozen OCR field values plus provenance.
- ``adjudications.csv`` holds the manually adjudicated field values.
- ``report.json`` is the deterministic published snapshot of the report.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field as dataclass_field
from pathlib import Path
from typing import Any, Final

try:  # pragma: no cover - import style depends on execution mode
    from .config import PARSER_VERSION as CONFIG_PARSER_VERSION
except ImportError:  # pragma: no cover - direct script execution
    from config import PARSER_VERSION as CONFIG_PARSER_VERSION  # type: ignore[import-not-found,no-redef]

BENCHMARK_ID: Final[str] = "ufc-scorecard-ocr-benchmark"
BENCHMARK_VERSION: Final[str] = "1.0.0"
BENCHMARK_FIXTURE_VERSION: Final[str] = "v1"
PARSER_VERSION: Final[str] = "scorecard-ocr-legacy-v1"
SUPPORTED_PARSER_VERSIONS: Final[frozenset[str]] = frozenset(
    {PARSER_VERSION, CONFIG_PARSER_VERSION}
)
CONFIDENCE_LEVEL: Final[float] = 0.95
Z_95: Final[float] = 1.959963984540054
PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_BENCHMARK_DIR: Final[Path] = (
    PROJECT_ROOT / "data" / "scorecards" / "benchmark" / BENCHMARK_FIXTURE_VERSION
)

BENCHMARK_FIELDS: Final[tuple[str, ...]] = (
    "red_fighter_name",
    "blue_fighter_name",
    "event_date",
    "red_fighter_total_pts",
    "blue_fighter_total_pts",
)
STRATIFICATION_KEYS: Final[tuple[str, ...]] = (
    "layout_version",
    "year",
    "score_pattern",
)
_NAME_FIELDS: Final[frozenset[str]] = frozenset(
    {"red_fighter_name", "blue_fighter_name"}
)
_SCORE_FIELDS: Final[frozenset[str]] = frozenset(
    {"red_fighter_total_pts", "blue_fighter_total_pts"}
)
_DATE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_WHITESPACE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\s+")

OCR_CONFIDENCE_POLICY: Final[dict[str, Any]] = {
    "used_as_accuracy_evidence": False,
    "used_for_auto_correction": False,
    "note": (
        "OCR confidence is provenance metadata only. It is never proof of "
        "correctness, is excluded from agreement rates, and never triggers "
        "auto-correction."
    ),
}

OBSERVATION_REQUIRED_COLUMNS: Final[tuple[str, ...]] = (
    "record_id",
    "image_filename",
    "layout_version",
    "year",
    "score_pattern",
    "image_naming_version",
    "mean_ocr_confidence",
    "min_ocr_confidence",
    *BENCHMARK_FIELDS,
)
ADJUDICATION_REQUIRED_COLUMNS: Final[tuple[str, ...]] = (
    "record_id",
    *BENCHMARK_FIELDS,
    "adjudication_note",
)


class BenchmarkFixtureError(ValueError):
    """Raised when benchmark fixtures are missing, malformed, or inconsistent."""


@dataclass(frozen=True)
class ConfidenceInterval:
    """Closed interval for an agreement rate, rounded to six decimal places."""

    lower: float
    upper: float


@dataclass(frozen=True)
class StratumDefinition:
    """Declared benchmark stratum and its frozen sampling counts."""

    stratum_id: str
    layout_version: str
    year: int
    score_pattern: str
    frame_count: int
    sample_count: int


@dataclass(frozen=True)
class BenchmarkManifest:
    """Versioned metadata and sampling documentation for a benchmark fixture set."""

    benchmark_id: str
    benchmark_version: str
    fixture_version: str
    parser_version: str
    parser_description: str
    fields: tuple[str, ...]
    files: Mapping[str, str]
    sampling: Mapping[str, Any]
    adjudication: Mapping[str, Any]
    confidence_interval: Mapping[str, Any]
    limitations: tuple[str, ...]
    strata: tuple[StratumDefinition, ...]


@dataclass(frozen=True)
class BenchmarkScorecardObservation:
    """Frozen OCR observation for one scorecard record."""

    record_id: str
    image_filename: str
    layout_version: str
    year: int
    score_pattern: str
    image_naming_version: str
    values: Mapping[str, str]
    mean_ocr_confidence: float
    min_ocr_confidence: float


@dataclass(frozen=True)
class ScorecardAdjudication:
    """Manually adjudicated labels for one scorecard record."""

    record_id: str
    values: Mapping[str, str]
    note: str


@dataclass(frozen=True)
class BenchmarkFixtures:
    """Validated benchmark manifest, OCR observations, and adjudications."""

    manifest: BenchmarkManifest
    observations: tuple[BenchmarkScorecardObservation, ...]
    adjudications: tuple[ScorecardAdjudication, ...]


@dataclass(frozen=True)
class BenchmarkReport:
    """Deterministic benchmark report payload with JSON serialization helpers."""

    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a plain dictionary."""

        return self.payload

    def to_json(self) -> str:
        """Serialize the report to deterministic, newline-terminated JSON."""

        return json.dumps(self.payload, indent=2, ensure_ascii=True) + "\n"


@dataclass
class _StratumTally:
    stratum: StratumDefinition
    sample_record_ids: list[str] = dataclass_field(default_factory=list)
    field_correct: int = 0
    field_total: int = 0
    whole_record_correct: int = 0
    whole_record_total: int = 0


def make_stratum_id(layout_version: str, year: int, score_pattern: str) -> str:
    """Build the canonical stratum identifier from the stratification keys."""

    return f"{layout_version}__{year}__{score_pattern}"


def _canonical_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return _WHITESPACE_PATTERN.sub(" ", normalized.strip()).upper()


def _canonical_date(value: str) -> str:
    text = value.strip()
    match = _DATE_PATTERN.match(text)
    if match is None:
        return text
    day, month, year = match.groups()
    return f"{int(day):02d}/{int(month):02d}/{year}"


def _canonical_judge_totals(value: str) -> str:
    tokens: list[str] = []
    for token in _WHITESPACE_PATTERN.split(value.strip()):
        if not token:
            continue
        if token == "-":
            tokens.append(token)
        elif token.isdigit():
            tokens.append(str(int(token)))
        else:
            tokens.append(token.upper())
    return " ".join(tokens)


def normalize_field_value(field_name: str, value: str) -> str:
    """Normalize a field only for comparison; never auto-correct a transcription."""

    if field_name in _NAME_FIELDS:
        return _canonical_name(value)
    if field_name == "event_date":
        return _canonical_date(value)
    if field_name in _SCORE_FIELDS:
        return _canonical_judge_totals(value)
    raise ValueError(f"Unsupported benchmark field: {field_name}")


def wilson_score_interval(
    successes: int, total: int, *, z: float = Z_95
) -> ConfidenceInterval:
    """Compute the Wilson score interval for a binomial agreement rate."""

    if total <= 0:
        raise ValueError("total must be greater than zero")
    if successes < 0 or successes > total:
        raise ValueError("successes must be between 0 and total")
    if not math.isfinite(z) or z <= 0:
        raise ValueError("z must be a positive finite number")

    proportion = successes / total
    z_squared = z * z
    denominator = 1.0 + z_squared / total
    center = (proportion + z_squared / (2.0 * total)) / denominator
    spread = (
        z
        * math.sqrt(
            (proportion * (1.0 - proportion) + z_squared / (4.0 * total)) / total
        )
        / denominator
    )
    lower = max(0.0, center - spread)
    upper = min(1.0, center + spread)
    return ConfidenceInterval(lower=round(lower, 6), upper=round(upper, 6))


def _require_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise BenchmarkFixtureError(f"{label} must be a JSON object")
    return value


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BenchmarkFixtureError(f"{label} must be a non-empty string")
    return value


def _require_str_list(value: Any, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise BenchmarkFixtureError(f"{label} must be a non-empty list")
    return tuple(
        _require_non_empty_str(item, f"{label}[{index}]")
        for index, item in enumerate(value)
    )


def _require_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BenchmarkFixtureError(f"{label} must be an integer")
    return value


def _require_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BenchmarkFixtureError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise BenchmarkFixtureError(f"{label} must be finite")
    return number


def _confidence_z(interval: Mapping[str, Any]) -> float:
    if interval.get("method") != "wilson_score":
        raise BenchmarkFixtureError(
            "confidence_interval.method must be 'wilson_score'"
        )
    level = _require_float(
        interval.get("confidence_level"), "confidence_interval.confidence_level"
    )
    if not math.isclose(level, CONFIDENCE_LEVEL, rel_tol=0.0, abs_tol=1e-12):
        raise BenchmarkFixtureError(
            f"confidence_interval.confidence_level must be {CONFIDENCE_LEVEL}"
        )
    z_value = _require_float(interval.get("z"), "confidence_interval.z")
    if z_value <= 0:
        raise BenchmarkFixtureError("confidence_interval.z must be positive")
    _require_non_empty_str(interval.get("scope"), "confidence_interval.scope")
    return z_value


def _parse_stratum(raw: Any, index: int) -> StratumDefinition:
    label = f"strata[{index}]"
    data = _require_mapping(raw, label)
    layout_version = _require_non_empty_str(
        data.get("layout_version"), f"{label}.layout_version"
    )
    year = _require_int(data.get("year"), f"{label}.year")
    score_pattern = _require_non_empty_str(
        data.get("score_pattern"), f"{label}.score_pattern"
    )
    frame_count = _require_int(data.get("frame_count"), f"{label}.frame_count")
    sample_count = _require_int(data.get("sample_count"), f"{label}.sample_count")
    if sample_count < 1:
        raise BenchmarkFixtureError(f"{label}.sample_count must be at least 1")
    if frame_count < sample_count:
        raise BenchmarkFixtureError(
            f"{label}.frame_count must be at least sample_count"
        )
    stratum_id = _require_non_empty_str(data.get("stratum_id"), f"{label}.stratum_id")
    expected_id = make_stratum_id(layout_version, year, score_pattern)
    if stratum_id != expected_id:
        raise BenchmarkFixtureError(
            f"{label}.stratum_id must be '{expected_id}'"
        )
    return StratumDefinition(
        stratum_id=stratum_id,
        layout_version=layout_version,
        year=year,
        score_pattern=score_pattern,
        frame_count=frame_count,
        sample_count=sample_count,
    )


def _parse_manifest(raw: Any) -> BenchmarkManifest:
    data = _require_mapping(raw, "manifest")
    benchmark_id = _require_non_empty_str(data.get("benchmark_id"), "benchmark_id")
    benchmark_version = _require_non_empty_str(
        data.get("benchmark_version"), "benchmark_version"
    )
    fixture_version = _require_non_empty_str(
        data.get("fixture_version"), "fixture_version"
    )
    parser_version = _require_non_empty_str(data.get("parser_version"), "parser_version")
    parser_description = _require_non_empty_str(
        data.get("parser_description"), "parser_description"
    )
    fields = _require_str_list(data.get("fields"), "fields")
    if fields != BENCHMARK_FIELDS:
        raise BenchmarkFixtureError(
            "manifest fields must match the supported benchmark fields"
        )

    files_raw = _require_mapping(data.get("files"), "files")
    files = {
        "observations": _require_non_empty_str(
            files_raw.get("observations"), "files.observations"
        ),
        "adjudications": _require_non_empty_str(
            files_raw.get("adjudications"), "files.adjudications"
        ),
    }

    sampling = _require_mapping(data.get("sampling"), "sampling")
    for key in ("method", "frame", "allocation", "selection", "representativeness"):
        _require_non_empty_str(sampling.get(key), f"sampling.{key}")
    frame_size = _require_int(sampling.get("frame_size"), "sampling.frame_size")
    if frame_size < 1:
        raise BenchmarkFixtureError("sampling.frame_size must be positive")
    if (
        _require_str_list(
            sampling.get("stratification_keys"), "sampling.stratification_keys"
        )
        != STRATIFICATION_KEYS
    ):
        raise BenchmarkFixtureError(
            "sampling.stratification_keys must match the supported strata keys"
        )

    adjudication = _require_mapping(data.get("adjudication"), "adjudication")
    for key in ("method", "label_source", "confidence_blinding"):
        _require_non_empty_str(adjudication.get(key), f"adjudication.{key}")
    _require_str_list(adjudication.get("inputs"), "adjudication.inputs")

    confidence_interval = _require_mapping(
        data.get("confidence_interval"), "confidence_interval"
    )
    _confidence_z(confidence_interval)

    limitations = _require_str_list(data.get("limitations"), "limitations")

    strata_raw = data.get("strata")
    if not isinstance(strata_raw, list) or not strata_raw:
        raise BenchmarkFixtureError("strata must be a non-empty list")
    strata = tuple(
        _parse_stratum(item, index) for index, item in enumerate(strata_raw)
    )
    stratum_ids = [stratum.stratum_id for stratum in strata]
    if len(set(stratum_ids)) != len(stratum_ids):
        raise BenchmarkFixtureError("strata contain duplicate stratum_id values")
    triples = [
        (stratum.layout_version, stratum.year, stratum.score_pattern)
        for stratum in strata
    ]
    if len(set(triples)) != len(triples):
        raise BenchmarkFixtureError("strata contain duplicate stratification triples")
    if sum(stratum.frame_count for stratum in strata) != frame_size:
        raise BenchmarkFixtureError(
            "sampling.frame_size must equal the sum of stratum frame_count values"
        )

    return BenchmarkManifest(
        benchmark_id=benchmark_id,
        benchmark_version=benchmark_version,
        fixture_version=fixture_version,
        parser_version=parser_version,
        parser_description=parser_description,
        fields=fields,
        files=files,
        sampling=sampling,
        adjudication=adjudication,
        confidence_interval=confidence_interval,
        limitations=limitations,
        strata=tuple(sorted(strata, key=lambda item: item.stratum_id)),
    )


def _read_csv_rows(
    path: Path, required_columns: Sequence[str]
) -> list[dict[str, str]]:
    if not path.is_file():
        raise BenchmarkFixtureError(f"Missing benchmark fixture file: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames
        if header is None:
            raise BenchmarkFixtureError(f"{path.name} is missing a CSV header")
        missing_columns = [
            column for column in required_columns if column not in header
        ]
        if missing_columns:
            raise BenchmarkFixtureError(
                f"{path.name} is missing columns: {', '.join(missing_columns)}"
            )
        rows: list[dict[str, str]] = []
        for line_number, raw_row in enumerate(reader, start=2):
            if None in raw_row:
                raise BenchmarkFixtureError(
                    f"{path.name} line {line_number} has extra columns"
                )
            row: dict[str, str] = {}
            for column in required_columns:
                value = raw_row.get(column)
                if value is None:
                    raise BenchmarkFixtureError(
                        f"{path.name} line {line_number} is missing {column}"
                    )
                row[column] = value
            rows.append(row)
    if not rows:
        raise BenchmarkFixtureError(f"{path.name} contains no records")
    return rows


def _row_text(row: Mapping[str, str], column: str, label: str) -> str:
    value = row.get(column)
    if value is None or not value.strip():
        raise BenchmarkFixtureError(f"{label}.{column} must be non-empty")
    return value.strip()


def _row_float(row: Mapping[str, str], column: str, label: str) -> float:
    text = _row_text(row, column, label)
    try:
        value = float(text)
    except ValueError as exc:
        raise BenchmarkFixtureError(
            f"{label}.{column} must be a number"
        ) from exc
    if not math.isfinite(value):
        raise BenchmarkFixtureError(f"{label}.{column} must be finite")
    return value


def _parse_observation(
    row: Mapping[str, str], index: int
) -> BenchmarkScorecardObservation:
    label = f"observations.csv record {index}"
    year_text = _row_text(row, "year", label)
    try:
        year = int(year_text)
    except ValueError as exc:
        raise BenchmarkFixtureError(f"{label}.year must be an integer") from exc
    mean_confidence = _row_float(row, "mean_ocr_confidence", label)
    min_confidence = _row_float(row, "min_ocr_confidence", label)
    if not 0.0 <= min_confidence <= mean_confidence <= 1.0:
        raise BenchmarkFixtureError(f"{label} has invalid OCR confidence bounds")
    values = {field_name: row[field_name] for field_name in BENCHMARK_FIELDS}
    return BenchmarkScorecardObservation(
        record_id=_row_text(row, "record_id", label),
        image_filename=_row_text(row, "image_filename", label),
        layout_version=_row_text(row, "layout_version", label),
        year=year,
        score_pattern=_row_text(row, "score_pattern", label),
        image_naming_version=_row_text(row, "image_naming_version", label),
        values=values,
        mean_ocr_confidence=mean_confidence,
        min_ocr_confidence=min_confidence,
    )


def _parse_adjudication(
    row: Mapping[str, str], index: int
) -> ScorecardAdjudication:
    label = f"adjudications.csv record {index}"
    values = {field_name: row[field_name] for field_name in BENCHMARK_FIELDS}
    return ScorecardAdjudication(
        record_id=_row_text(row, "record_id", label),
        values=values,
        note=_row_text(row, "adjudication_note", label),
    )


def _validate_manifest_version(manifest: BenchmarkManifest) -> None:
    if manifest.benchmark_id != BENCHMARK_ID:
        raise BenchmarkFixtureError(
            f"Unsupported benchmark_id: {manifest.benchmark_id}"
        )
    if manifest.benchmark_version != BENCHMARK_VERSION:
        raise BenchmarkFixtureError(
            f"Unsupported benchmark_version: {manifest.benchmark_version}"
        )
    if manifest.fixture_version != BENCHMARK_FIXTURE_VERSION:
        raise BenchmarkFixtureError(
            f"Unsupported fixture_version: {manifest.fixture_version}"
        )
    if manifest.parser_version not in SUPPORTED_PARSER_VERSIONS:
        raise BenchmarkFixtureError(
            f"Unsupported parser_version: {manifest.parser_version}"
        )
    if tuple(manifest.fields) != BENCHMARK_FIELDS:
        raise BenchmarkFixtureError(
            "manifest fields must match the supported benchmark fields"
        )
    _confidence_z(manifest.confidence_interval)
    if not manifest.limitations:
        raise BenchmarkFixtureError("manifest must document limitations")
    if not manifest.strata:
        raise BenchmarkFixtureError("manifest must declare benchmark strata")


def _validate_fixtures(fixtures: BenchmarkFixtures) -> None:
    manifest = fixtures.manifest
    _validate_manifest_version(manifest)
    if not fixtures.observations:
        raise BenchmarkFixtureError("benchmark requires at least one observation")

    strata_by_triple: dict[tuple[str, int, str], StratumDefinition] = {}
    for stratum in manifest.strata:
        triple = (stratum.layout_version, stratum.year, stratum.score_pattern)
        if triple in strata_by_triple:
            raise BenchmarkFixtureError(
                "strata contain duplicate stratification triples"
            )
        if stratum.sample_count < 1 or stratum.frame_count < stratum.sample_count:
            raise BenchmarkFixtureError(
                f"stratum {stratum.stratum_id} has invalid sample counts"
            )
        strata_by_triple[triple] = stratum

    observed_counts: dict[str, int] = {
        stratum.stratum_id: 0 for stratum in manifest.strata
    }
    observation_ids: set[str] = set()
    for observation in fixtures.observations:
        if not observation.record_id:
            raise BenchmarkFixtureError("observation record_id must be non-empty")
        if observation.record_id in observation_ids:
            raise BenchmarkFixtureError(
                f"duplicate observation record_id: {observation.record_id}"
            )
        observation_ids.add(observation.record_id)
        missing_fields = [
            field_name
            for field_name in BENCHMARK_FIELDS
            if field_name not in observation.values
        ]
        if missing_fields:
            raise BenchmarkFixtureError(
                f"observation {observation.record_id} is missing fields: "
                f"{', '.join(missing_fields)}"
            )
        if not (
            0.0
            <= observation.min_ocr_confidence
            <= observation.mean_ocr_confidence
            <= 1.0
        ):
            raise BenchmarkFixtureError(
                f"observation {observation.record_id} has invalid confidence bounds"
            )
        triple = (
            observation.layout_version,
            observation.year,
            observation.score_pattern,
        )
        matched_stratum = strata_by_triple.get(triple)
        if matched_stratum is None:
            raise BenchmarkFixtureError(
                f"observation {observation.record_id} uses undeclared stratum {triple}"
            )
        observed_counts[matched_stratum.stratum_id] += 1

    adjudication_ids: set[str] = set()
    for adjudication in fixtures.adjudications:
        if not adjudication.record_id:
            raise BenchmarkFixtureError("adjudication record_id must be non-empty")
        if adjudication.record_id in adjudication_ids:
            raise BenchmarkFixtureError(
                f"duplicate adjudication record_id: {adjudication.record_id}"
            )
        adjudication_ids.add(adjudication.record_id)
        missing_fields = [
            field_name
            for field_name in BENCHMARK_FIELDS
            if field_name not in adjudication.values
        ]
        if missing_fields:
            raise BenchmarkFixtureError(
                f"adjudication {adjudication.record_id} is missing fields: "
                f"{', '.join(missing_fields)}"
            )

    if observation_ids != adjudication_ids:
        missing_labels = sorted(observation_ids - adjudication_ids)
        extra_labels = sorted(adjudication_ids - observation_ids)
        raise BenchmarkFixtureError(
            "observation and adjudication record_ids must match; "
            f"missing adjudications={missing_labels}, extra adjudications={extra_labels}"
        )

    for stratum in manifest.strata:
        actual_count = observed_counts[stratum.stratum_id]
        if actual_count != stratum.sample_count:
            raise BenchmarkFixtureError(
                f"stratum {stratum.stratum_id} declares {stratum.sample_count} "
                f"sample records but fixtures contain {actual_count}"
            )
        if actual_count == 0:
            raise BenchmarkFixtureError(
                f"stratum {stratum.stratum_id} has no adjudicated records"
            )

    frame_size = manifest.sampling.get("frame_size")
    if isinstance(frame_size, int) and not isinstance(frame_size, bool):
        frame_total = sum(stratum.frame_count for stratum in manifest.strata)
        if frame_total != frame_size:
            raise BenchmarkFixtureError(
                "sampling.frame_size must equal the sum of stratum frame_count values"
            )


def load_benchmark(benchmark_dir: Path | None = None) -> BenchmarkFixtures:
    """Load and validate the versioned benchmark fixtures from disk."""

    directory = DEFAULT_BENCHMARK_DIR if benchmark_dir is None else Path(benchmark_dir)
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise BenchmarkFixtureError(f"Missing benchmark manifest: {manifest_path}")
    try:
        raw_manifest: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkFixtureError(
            f"Unable to read benchmark manifest: {manifest_path}"
        ) from exc
    manifest = _parse_manifest(raw_manifest)

    observation_rows = _read_csv_rows(
        directory / manifest.files["observations"], OBSERVATION_REQUIRED_COLUMNS
    )
    adjudication_rows = _read_csv_rows(
        directory / manifest.files["adjudications"], ADJUDICATION_REQUIRED_COLUMNS
    )
    observations = tuple(
        _parse_observation(row, index)
        for index, row in enumerate(observation_rows, start=2)
    )
    adjudications = tuple(
        _parse_adjudication(row, index)
        for index, row in enumerate(adjudication_rows, start=2)
    )
    fixtures = BenchmarkFixtures(
        manifest=manifest,
        observations=observations,
        adjudications=adjudications,
    )
    _validate_fixtures(fixtures)
    return fixtures


def _agreement_metric(correct: int, total: int, z: float) -> dict[str, Any]:
    interval = wilson_score_interval(correct, total, z=z)
    return {
        "correct": correct,
        "total": total,
        "rate": round(correct / total, 6),
        "ci_95": {"lower": interval.lower, "upper": interval.upper},
    }


def _increment(counts: dict[str, int], key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def evaluate_benchmark(fixtures: BenchmarkFixtures) -> BenchmarkReport:
    """Compute field-level and whole-record agreement with 95% Wilson intervals."""

    _validate_fixtures(fixtures)
    manifest = fixtures.manifest
    z = _confidence_z(manifest.confidence_interval)
    fields = BENCHMARK_FIELDS
    adjudications = {
        adjudication.record_id: adjudication
        for adjudication in fixtures.adjudications
    }
    strata_by_triple: dict[tuple[str, int, str], StratumDefinition] = {
        (stratum.layout_version, stratum.year, stratum.score_pattern): stratum
        for stratum in manifest.strata
    }
    tallies: dict[str, _StratumTally] = {
        stratum.stratum_id: _StratumTally(stratum=stratum)
        for stratum in manifest.strata
    }

    field_correct: dict[str, int] = {field_name: 0 for field_name in fields}
    field_total: dict[str, int] = {
        field_name: len(fixtures.observations) for field_name in fields
    }
    whole_record_correct = 0
    disagreements: list[dict[str, Any]] = []
    layout_counts: dict[str, int] = {}
    year_counts: dict[str, int] = {}
    score_pattern_counts: dict[str, int] = {}
    naming_version_counts: dict[str, int] = {}

    for observation in sorted(
        fixtures.observations, key=lambda item: item.record_id
    ):
        adjudication = adjudications[observation.record_id]
        stratum = strata_by_triple[
            (observation.layout_version, observation.year, observation.score_pattern)
        ]
        tally = tallies[stratum.stratum_id]
        tally.sample_record_ids.append(observation.record_id)
        tally.field_total += len(fields)
        tally.whole_record_total += 1
        _increment(layout_counts, observation.layout_version)
        _increment(year_counts, str(observation.year))
        _increment(score_pattern_counts, observation.score_pattern)
        _increment(naming_version_counts, observation.image_naming_version)

        record_matches = True
        for field_name in fields:
            observed_value = observation.values[field_name]
            adjudicated_value = adjudication.values[field_name]
            matches = normalize_field_value(
                field_name, observed_value
            ) == normalize_field_value(field_name, adjudicated_value)
            if matches:
                field_correct[field_name] += 1
                tally.field_correct += 1
            else:
                record_matches = False
                disagreements.append(
                    {
                        "record_id": observation.record_id,
                        "field": field_name,
                        "observed": observed_value,
                        "adjudicated": adjudicated_value,
                    }
                )
        if record_matches:
            whole_record_correct += 1
            tally.whole_record_correct += 1

    per_field_metrics = {
        field_name: _agreement_metric(field_correct[field_name], field_total[field_name], z)
        for field_name in fields
    }
    field_observation_count = len(fixtures.observations) * len(fields)
    overall_field_metric = _agreement_metric(
        sum(field_correct.values()), field_observation_count, z
    )
    whole_record_metric = _agreement_metric(
        whole_record_correct, len(fixtures.observations), z
    )

    strata_payload: list[dict[str, Any]] = []
    for stratum in sorted(manifest.strata, key=lambda item: item.stratum_id):
        tally = tallies[stratum.stratum_id]
        sample_count = len(tally.sample_record_ids)
        strata_payload.append(
            {
                "stratum_id": stratum.stratum_id,
                "layout_version": stratum.layout_version,
                "year": stratum.year,
                "score_pattern": stratum.score_pattern,
                "frame_count": stratum.frame_count,
                "sample_count": sample_count,
                "sampled_fraction": round(sample_count / stratum.frame_count, 6),
                "sample_record_ids": sorted(tally.sample_record_ids),
                "field_agreement": _agreement_metric(
                    tally.field_correct, tally.field_total, z
                ),
                "whole_record_agreement": _agreement_metric(
                    tally.whole_record_correct, tally.whole_record_total, z
                ),
            }
        )

    payload: dict[str, Any] = {
        "benchmark": {
            "benchmark_id": manifest.benchmark_id,
            "benchmark_version": manifest.benchmark_version,
            "fixture_version": manifest.fixture_version,
            "parser_version": manifest.parser_version,
            "parser_description": manifest.parser_description,
        },
        "sampling": manifest.sampling,
        "adjudication": manifest.adjudication,
        "sample": {
            "record_count": len(fixtures.observations),
            "field_observation_count": field_observation_count,
            "field_count_per_record": len(fields),
            "fields": list(fields),
            "frame_record_count": sum(
                stratum.frame_count for stratum in manifest.strata
            ),
            "layout_version_counts": dict(sorted(layout_counts.items())),
            "year_counts": dict(sorted(year_counts.items())),
            "score_pattern_counts": dict(sorted(score_pattern_counts.items())),
            "image_naming_version_counts": dict(
                sorted(naming_version_counts.items())
            ),
            "strata": strata_payload,
        },
        "field_agreement": {
            "overall": overall_field_metric,
            "per_field": per_field_metrics,
        },
        "whole_record_agreement": whole_record_metric,
        "confidence_interval": manifest.confidence_interval,
        "ocr_confidence_policy": dict(OCR_CONFIDENCE_POLICY),
        "limitations": list(manifest.limitations),
        "disagreements": disagreements,
    }
    return BenchmarkReport(payload=payload)


def load_and_evaluate_benchmark(
    benchmark_dir: Path | None = None,
) -> BenchmarkReport:
    """Load the benchmark fixtures from disk and return the evaluated report."""

    return evaluate_benchmark(load_benchmark(benchmark_dir))


def write_benchmark_report(report: BenchmarkReport, output_path: Path) -> Path:
    """Write the deterministic report JSON to disk and return the output path."""

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(report.to_json().encode("utf-8"))
    return destination


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for evaluating fixtures and emitting the report."""

    parser = argparse.ArgumentParser(
        description="Evaluate the versioned OCR scorecard benchmark."
    )
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_BENCHMARK_DIR)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the report JSON to this path; print to stdout when omitted.",
    )
    args = parser.parse_args(argv)
    fixtures_dir: Path = args.fixtures
    report = load_and_evaluate_benchmark(fixtures_dir)
    if args.output is not None:
        output_path: Path = args.output
        write_benchmark_report(report, output_path)
    else:
        print(report.to_json(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
