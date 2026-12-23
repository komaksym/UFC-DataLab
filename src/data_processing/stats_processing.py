from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Iterable

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from pandas.api.types import is_numeric_dtype  # type: ignore[import-untyped]

from .fidelity_contract import (
    BLUE_CORNER_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
    CHECK_RESULTS_COLUMN,
    CORNER_BLUE,
    CORNER_RED,
    DECISIVE_IDENTITY_COLUMN_ORDER,
    FIGHT_ID_COLUMN,
    IDENTITY_COLUMNS,
    IDENTITY_PROVENANCE_COLUMNS,
    IDENTITY_STATUS_COLUMN,
    OUTPUT_IDENTITY_COLUMN_ORDER,
    PROVENANCE_COLUMNS,
    QUALITY_COLUMNS,
    RECORD_STATE_COLUMN,
    RED_CORNER_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    RESULT_ALIASES as RESULT_ALIASES,
    SOURCE_PROVIDER_COLUMN,
    SOURCE_PROVIDER_UFCSTATS,
    CheckCode,
    CheckRecord,
    IdentityStatus,
    RecordState,
    aggregate_record_state,
    check_fail,
    check_pass,
    combine_record_state,
    derive_fight_outcome,
    is_valid_fight_id,
    is_valid_identifier,
    is_missing_value,
    merge_check_payload,
    normalize_result_marker,
    serialize_checks,
)
from .fight_validation import validate_fight_totals


DECISIVE_OUTCOMES = {"red_win", "blue_win"}
NAN_PLACEHOLDERS = ["-", "--", "---"]
ZERO_PCT_COLUMNS = {
    "red_fighter_sig_str_pct",
    "blue_fighter_sig_str_pct",
    "red_fighter_TD_pct",
    "blue_fighter_TD_pct",
}
NON_NUMERIC_CONTRACT_COLUMNS = set(IDENTITY_PROVENANCE_COLUMNS) | set(QUALITY_COLUMNS)
RAW_STATS_COLUMN_ORDER = [
    "red_fighter_name",
    "blue_fighter_name",
    "event_date",
    "red_fighter_nickname",
    "blue_fighter_nickname",
    "red_fighter_result",
    "blue_fighter_result",
    "fight_outcome",
    "method",
    "round",
    "time",
    "time_format",
    "referee",
    "details",
    "bout_type",
    "bonus",
    "event_name",
    "event_location",
    "red_fighter_KD",
    "blue_fighter_KD",
    "red_fighter_sig_str",
    "blue_fighter_sig_str",
    "red_fighter_sig_str_pct",
    "blue_fighter_sig_str_pct",
    "red_fighter_total_str",
    "blue_fighter_total_str",
    "red_fighter_TD",
    "blue_fighter_TD",
    "red_fighter_TD_pct",
    "blue_fighter_TD_pct",
    "red_fighter_sub_att",
    "blue_fighter_sub_att",
    "red_fighter_rev",
    "blue_fighter_rev",
    "red_fighter_ctrl",
    "blue_fighter_ctrl",
    "red_fighter_sig_str_head",
    "blue_fighter_sig_str_head",
    "red_fighter_sig_str_body",
    "blue_fighter_sig_str_body",
    "red_fighter_sig_str_leg",
    "blue_fighter_sig_str_leg",
    "red_fighter_sig_str_distance",
    "blue_fighter_sig_str_distance",
    "red_fighter_sig_str_clinch",
    "blue_fighter_sig_str_clinch",
    "red_fighter_sig_str_ground",
    "blue_fighter_sig_str_ground",
    "red_fighter_sig_str_head_pct",
    "blue_fighter_sig_str_head_pct",
    "red_fighter_sig_str_body_pct",
    "blue_fighter_sig_str_body_pct",
    "red_fighter_sig_str_leg_pct",
    "blue_fighter_sig_str_leg_pct",
    "red_fighter_sig_str_distance_pct",
    "blue_fighter_sig_str_distance_pct",
    "red_fighter_sig_str_clinch_pct",
    "blue_fighter_sig_str_clinch_pct",
    "red_fighter_sig_str_ground_pct",
    "blue_fighter_sig_str_ground_pct",
]
LEGACY_PROCESSED_COLUMN_ORDER = [
    "winner_name",
    "loser_name",
    "event_date",
    "method",
    "round",
    "time",
    "time_format",
    "bout_type",
    "event_name",
    "event_location",
    "winner_stance",
    "loser_stance",
    "winner",
    "delta_KD",
    "delta_sig_str_pct",
    "delta_total_str_pct",
    "delta_TD_pct",
    "delta_sub_att",
    "delta_rev",
    "delta_ctrl",
    "delta_sig_str_head_acc_pct",
    "delta_sig_str_body_acc_pct",
    "delta_sig_str_leg_acc_pct",
    "delta_sig_str_distance_acc_pct",
    "delta_sig_str_clinch_acc_pct",
    "delta_sig_str_ground_acc_pct",
    "delta_sig_str_head_tar_pct",
    "delta_sig_str_body_tar_pct",
    "delta_sig_str_leg_tar_pct",
    "delta_sig_str_distance_pos_pct",
    "delta_sig_str_clinch_pos_pct",
    "delta_sig_str_ground_pos_pct",
    "delta_height",
    "delta_reach",
    "delta_slpm_cs",
    "delta_str_acc_cs",
    "delta_sapm_cs",
    "delta_str_def_cs",
    "delta_td_avg_cs",
    "delta_td_acc_cs",
    "delta_td_def_cs",
    "delta_sub_avg_cs",
]


@dataclass(frozen=True, init=False)
class DatasetPaths:
    """Default repository paths for tracked dataset artifacts.

    Paths derive from ``project_root`` so fixture workspaces work without
    mutating module-level constants.  The scorecard input accepts both the
    tracked ``SCORECARDS.csv`` casing and a lowercase ``scorecards.csv``
    fallback for case-sensitive filesystems.
    """

    _project_root: Path
    _raw_stats: Path | None = None
    _processed_stats: Path | None = None
    _processed_all_bouts: Path | None = None
    _fighter_details: Path | None = None
    _scorecards: Path | None = None
    _merged_stats_scorecards: Path | None = None
    _raw_rounds: Path | None = None
    _processed_rounds: Path | None = None
    _quality_dir: Path | None = None
    _benchmark_dir: Path | None = None

    def __init__(
        self,
        project_root: Path | None = None,
        *,
        raw_stats: Path | None = None,
        processed_stats: Path | None = None,
        processed_all_bouts: Path | None = None,
        fighter_details: Path | None = None,
        scorecards: Path | None = None,
        merged_stats_scorecards: Path | None = None,
        raw_rounds: Path | None = None,
        processed_rounds: Path | None = None,
        quality_dir: Path | None = None,
        benchmark_dir: Path | None = None,
    ) -> None:
        root = (
            Path(project_root)
            if project_root is not None
            else Path(__file__).resolve().parents[2]
        )
        object.__setattr__(self, "_project_root", root)
        object.__setattr__(self, "_raw_stats", raw_stats)
        object.__setattr__(self, "_processed_stats", processed_stats)
        object.__setattr__(self, "_processed_all_bouts", processed_all_bouts)
        object.__setattr__(self, "_fighter_details", fighter_details)
        object.__setattr__(self, "_scorecards", scorecards)
        object.__setattr__(
            self, "_merged_stats_scorecards", merged_stats_scorecards
        )
        object.__setattr__(self, "_raw_rounds", raw_rounds)
        object.__setattr__(self, "_processed_rounds", processed_rounds)
        object.__setattr__(self, "_quality_dir", quality_dir)
        object.__setattr__(self, "_benchmark_dir", benchmark_dir)

    @property
    def project_root(self) -> Path:
        return self._project_root

    @property
    def raw_stats(self) -> Path:
        return self._raw_stats or self._project_root / "data/stats/stats_raw.csv"

    @property
    def processed_stats(self) -> Path:
        return (
            self._processed_stats
            or self._project_root / "data/stats/stats_processed.csv"
        )

    @property
    def processed_all_bouts(self) -> Path:
        return (
            self._processed_all_bouts
            or self._project_root / "data/stats/stats_processed_all_bouts.csv"
        )

    @property
    def fighter_details(self) -> Path:
        return (
            self._fighter_details
            or self._project_root / "data/external_data/raw_fighter_details.csv"
        )

    @property
    def scorecards(self) -> Path:
        if self._scorecards is not None:
            return Path(self._scorecards)
        directory = self._project_root / "data/scorecards/OCR_parsed_scorecards"
        uppercase = directory / "SCORECARDS.csv"
        lowercase = directory / "scorecards.csv"
        if uppercase.exists() or not lowercase.exists():
            return uppercase
        return lowercase

    @property
    def merged_stats_scorecards(self) -> Path:
        return (
            self._merged_stats_scorecards
            or self._project_root
            / "data/merged_stats_n_scorecards/merged_stats_n_scorecards.csv"
        )

    @property
    def raw_rounds(self) -> Path:
        return self._raw_rounds or self._project_root / "data/stats/stats_rounds_raw.csv"

    @property
    def processed_rounds(self) -> Path:
        return (
            self._processed_rounds
            or self._project_root / "data/stats/stats_per_round.csv"
        )

    @property
    def quality_dir(self) -> Path:
        return self._quality_dir or self._project_root / "data/quality"

    @property
    def quarantine(self) -> Path:
        return self.quality_dir / "quarantine.csv"

    @property
    def quality_summary(self) -> Path:
        return self.quality_dir / "quality_summary.json"

    @property
    def raw_fight_totals_snapshot(self) -> Path:
        return self.quality_dir / "raw_fight_totals.csv"

    @property
    def raw_rounds_snapshot(self) -> Path:
        return self.quality_dir / "raw_rounds.csv"

    @property
    def raw_scorecards_snapshot(self) -> Path:
        return self.quality_dir / "raw_scorecards.csv"

    @property
    def benchmark_dir(self) -> Path:
        return (
            self._benchmark_dir
            or self._project_root / "data/scorecards/benchmark/v1"
        )

    @property
    def benchmark_report(self) -> Path:
        return self.benchmark_dir / "report.json"


def normalize_event_date_value(value: object) -> object:
    """Normalize event dates into the repository's `dd/mm/YYYY` schema."""

    if pd.isna(value):
        return value
    if not isinstance(value, str):
        return value

    text = value.strip()
    if not text:
        return text

    if "/" in text:
        day, month, year = [part.strip() for part in text.split("/")]
        return f"{int(day):02d}/{int(month):02d}/{year}"

    return pd.to_datetime(text, errors="raise").strftime("%d/%m/%Y")


def reorder_columns(frame: pd.DataFrame, preferred_order: list[str]) -> pd.DataFrame:
    """Return a frame with the preferred columns first and all remaining columns after."""

    ordered = [column for column in preferred_order if column in frame.columns]
    trailing = [column for column in frame.columns if column not in ordered]
    return frame.loc[:, ordered + trailing]


def _append_contract_columns(
    frame: pd.DataFrame,
    preferred_order: list[str],
) -> pd.DataFrame:
    """Keep existing columns in order and append contract columns at the end."""

    ordered = [column for column in preferred_order if column in frame.columns]
    leading = [column for column in frame.columns if column not in ordered]
    return frame.loc[:, leading + ordered]


def _merge_identity_checks(
    existing_payload: object,
    new_checks: list[CheckRecord],
) -> str:
    return merge_check_payload(existing_payload, new_checks)


def assess_fight_identity(
    stats: pd.DataFrame,
    *,
    allow_legacy_fallback: bool = True,
) -> pd.DataFrame:
    """Annotate fight rows with authoritative identity status and quality state.

    * A valid ``fight_id`` yields ``identity_status=stable``.
    * A genuinely pre-ID historical row (a legacy schema without identity
      columns, or a row explicitly marked ``identity_status=legacy_fallback``)
      yields ``identity_status=legacy_fallback`` with a warning-level check.
    * Any other row missing/invalid ``fight_id`` is a hard identity failure:
      ``identity_status=invalid``, ``record_state=quarantined``.  Callers must
      exclude quarantined rows from trusted analytical outputs.
    """

    stats = stats.copy()
    had_identity_columns = any(column in stats.columns for column in IDENTITY_COLUMNS) or (
        IDENTITY_STATUS_COLUMN in stats.columns
    )

    for column in IDENTITY_COLUMNS:
        if column not in stats.columns:
            stats[column] = None
    for column in PROVENANCE_COLUMNS:
        if column not in stats.columns:
            if column == RED_CORNER_COLUMN:
                stats[column] = CORNER_RED
            elif column == BLUE_CORNER_COLUMN:
                stats[column] = CORNER_BLUE
            elif column == SOURCE_PROVIDER_COLUMN:
                stats[column] = SOURCE_PROVIDER_UFCSTATS
            else:
                stats[column] = None

    row_count = len(stats)
    if row_count == 0:
        if IDENTITY_STATUS_COLUMN not in stats.columns:
            stats[IDENTITY_STATUS_COLUMN] = pd.Series(dtype="object")
        if RECORD_STATE_COLUMN not in stats.columns:
            stats[RECORD_STATE_COLUMN] = pd.Series(dtype="object")
        if CHECK_RESULTS_COLUMN not in stats.columns:
            stats[CHECK_RESULTS_COLUMN] = pd.Series(dtype="object")
        return stats

    existing_checks = (
        stats[CHECK_RESULTS_COLUMN].tolist()
        if CHECK_RESULTS_COLUMN in stats.columns
        else [None] * row_count
    )
    existing_states = (
        stats[RECORD_STATE_COLUMN].tolist()
        if RECORD_STATE_COLUMN in stats.columns
        else [None] * row_count
    )
    existing_identity_statuses = (
        stats[IDENTITY_STATUS_COLUMN].tolist()
        if IDENTITY_STATUS_COLUMN in stats.columns
        else [None] * row_count
    )

    legacy_check = check_fail(
        CheckCode.IDENTITY_LEGACY_FALLBACK,
        detail="pre-ID historical row uses documented legacy fallback key",
    )

    identity_statuses: list[str] = []
    record_states: list[str] = []
    check_payloads: list[str] = []

    if not had_identity_columns and allow_legacy_fallback:
        constant_payload = serialize_checks([legacy_check])
        for index in range(row_count):
            payload = existing_checks[index]
            if payload is None or (isinstance(payload, float) and pd.isna(payload)):
                check_payloads.append(constant_payload)
            else:
                check_payloads.append(_merge_identity_checks(payload, [legacy_check]))
            identity_statuses.append(IdentityStatus.LEGACY_FALLBACK.value)
            record_states.append(
                combine_record_state(
                    existing_states[index] if isinstance(existing_states[index], str) else None,
                    RecordState.WARNING,
                ).value
            )
        stats[IDENTITY_STATUS_COLUMN] = identity_statuses
        stats[RECORD_STATE_COLUMN] = record_states
        stats[CHECK_RESULTS_COLUMN] = check_payloads
        return stats

    fight_ids = stats[FIGHT_ID_COLUMN].tolist()
    red_ids = stats[RED_FIGHTER_ID_COLUMN].tolist()
    blue_ids = stats[BLUE_FIGHTER_ID_COLUMN].tolist()

    for index in range(row_count):
        fid = fight_ids[index]
        red_id = red_ids[index]
        blue_id = blue_ids[index]
        existing_status = existing_identity_statuses[index]
        previous_payload = existing_checks[index]
        previous_state = existing_states[index]

        new_checks: list[CheckRecord] = []
        if is_valid_fight_id(fid):
            identity_status = IdentityStatus.STABLE.value
            new_checks.append(check_pass(CheckCode.FIGHT_ID_REQUIRED))
            if is_valid_identifier(red_id) and is_valid_identifier(blue_id):
                if str(red_id).strip() == str(blue_id).strip():
                    identity_status = IdentityStatus.INVALID.value
                    new_checks.append(
                        check_fail(
                            CheckCode.FIGHTER_IDS_DISTINCT,
                            detail="red and blue fighter IDs are identical",
                        )
                    )
                else:
                    new_checks.append(check_pass(CheckCode.FIGHTER_IDS_DISTINCT))
        elif allow_legacy_fallback and existing_status == IdentityStatus.LEGACY_FALLBACK.value:
            identity_status = IdentityStatus.LEGACY_FALLBACK.value
            new_checks.append(legacy_check)
        else:
            identity_status = IdentityStatus.INVALID.value
            new_checks.append(
                check_fail(
                    CheckCode.FIGHT_ID_REQUIRED,
                    detail="missing or invalid UFCStats fight_id",
                )
            )

        new_state = aggregate_record_state(new_checks)
        previous_state_value = (
            previous_state
            if isinstance(previous_state, str)
            and previous_state in {item.value for item in RecordState}
            else None
        )
        final_state = combine_record_state(previous_state_value, new_state)
        payload = _merge_identity_checks(previous_payload, new_checks)

        identity_statuses.append(identity_status)
        record_states.append(final_state.value)
        check_payloads.append(payload)

    stats[IDENTITY_STATUS_COLUMN] = identity_statuses
    stats[RECORD_STATE_COLUMN] = record_states
    stats[CHECK_RESULTS_COLUMN] = check_payloads
    return stats


def ensure_fight_outcome(stats: pd.DataFrame) -> pd.DataFrame:
    """Normalize result columns and ensure the raw stats frame has fight outcomes."""

    stats = stats.copy()
    stats["event_date"] = stats["event_date"].apply(normalize_event_date_value)
    for fighter_name_col in ("red_fighter_name", "blue_fighter_name"):
        stats[fighter_name_col] = stats[fighter_name_col].apply(
            lambda value: value.upper() if isinstance(value, str) else value
        )
    stats["red_fighter_result"] = stats["red_fighter_result"].apply(normalize_result_marker)
    stats["blue_fighter_result"] = stats["blue_fighter_result"].apply(normalize_result_marker)

    fight_outcomes = [
        derive_fight_outcome(red_result, blue_result)
        for red_result, blue_result in zip(
            stats["red_fighter_result"],
            stats["blue_fighter_result"],
        )
    ]

    if "fight_outcome" in stats.columns:
        stats["fight_outcome"] = fight_outcomes
        return reorder_columns(stats, RAW_STATS_COLUMN_ORDER)

    insert_at = stats.columns.get_loc("blue_fighter_result") + 1
    stats.insert(insert_at, "fight_outcome", fight_outcomes)
    return reorder_columns(stats, RAW_STATS_COLUMN_ORDER)


def add_winner_column(stats: pd.DataFrame) -> pd.DataFrame:
    """Add an optional winner column derived from decisive outcomes only."""

    stats = stats.copy()
    winners = stats["fight_outcome"].map({"red_win": "red", "blue_win": "blue"})
    stats["winner"] = winners
    return stats


def rename_significant_strike_columns(fights_stats: pd.DataFrame) -> pd.DataFrame:
    """Mirror the notebook renames for sig strike accuracy/target/position columns."""

    fights_stats = fights_stats.copy()
    sig_str_acc_cols = [
        "fighter_sig_str_head",
        "fighter_sig_str_body",
        "fighter_sig_str_leg",
        "fighter_sig_str_distance",
        "fighter_sig_str_clinch",
        "fighter_sig_str_ground",
    ]
    sig_str_tar_cols = [
        "fighter_sig_str_head_pct",
        "fighter_sig_str_body_pct",
        "fighter_sig_str_leg_pct",
    ]
    sig_str_pos_cols = [
        "fighter_sig_str_distance_pct",
        "fighter_sig_str_clinch_pct",
        "fighter_sig_str_ground_pct",
    ]

    column_name_mappings: dict[str, str] = {}
    for fighter in ("red_", "blue_"):
        for column in sig_str_acc_cols:
            column_name_mappings[f"{fighter}{column}"] = f"{fighter}{column}_acc"

        for column in sig_str_tar_cols:
            base = column.removesuffix("_pct")
            column_name_mappings[f"{fighter}{column}"] = f"{fighter}{base}_tar_pct"

        for column in sig_str_pos_cols:
            base = column.removesuffix("_pct")
            column_name_mappings[f"{fighter}{column}"] = f"{fighter}{base}_pos_pct"

    return fights_stats.rename(columns=column_name_mappings)


def prepare_fights_stats(fights_stats: pd.DataFrame) -> pd.DataFrame:
    """Prepare scraped fight stats for downstream processing."""

    fights_stats = ensure_fight_outcome(fights_stats)

    redundant_cols = ["fighter_sig_str", "fighter_TD"]
    irrelevant_cols = [
        "red_fighter_nickname",
        "blue_fighter_nickname",
        "referee",
        "details",
        "bonus",
    ]
    cols_to_drop = [f"{fighter}{column}" for fighter in ("red_", "blue_") for column in redundant_cols]
    cols_to_drop.extend(irrelevant_cols)

    fights_stats = fights_stats.drop(columns=cols_to_drop, errors="ignore")
    return rename_significant_strike_columns(fights_stats)


def conv_from_inches_to_cm(inches: object) -> object:
    """Convert UFC fighter height/reach strings from inches schema into centimeters."""

    if not isinstance(inches, str):
        return inches

    inches = inches.replace('"', "").strip()
    if "'" in inches:
        feet, inch = inches.split("'")
        whole_inches = int(inch) if inch else 0
        return round(int(feet) * 30.48 + whole_inches * 2.54, 2)

    return round(float(inches) * 2.54, 2)


def prepare_athlete_stats(athlete_stats: pd.DataFrame) -> pd.DataFrame:
    """Normalize the external fighter-details dataset used in processed outputs."""

    athlete_stats = athlete_stats.copy()
    athlete_stats = athlete_stats.drop(columns=["Weight", "DOB"], errors="ignore")
    athlete_stats["fighter_name"] = athlete_stats["fighter_name"].str.upper()
    athlete_stats.columns = athlete_stats.columns.str.lower()
    athlete_stats = athlete_stats.rename(
        columns={
            "slpm": "slpm_cs",
            "str_acc": "str_acc_cs",
            "sapm": "sapm_cs",
            "str_def": "str_def_cs",
            "td_avg": "td_avg_cs",
            "td_acc": "td_acc_cs",
            "td_def": "td_def_cs",
            "sub_avg": "sub_avg_cs",
        }
    )
    athlete_stats["height"] = athlete_stats["height"].apply(conv_from_inches_to_cm)
    athlete_stats["reach"] = athlete_stats["reach"].apply(conv_from_inches_to_cm)
    return athlete_stats


def merge_athlete_stats(fights_stats: pd.DataFrame, athlete_stats: pd.DataFrame) -> pd.DataFrame:
    """Attach external fighter career statistics for both corners."""

    athlete_stats = prepare_athlete_stats(athlete_stats)
    red_mappings = {
        column: f"red_fighter_{column}" for column in athlete_stats.columns if column != "fighter_name"
    }
    blue_mappings = {
        column: f"blue_fighter_{column}" for column in athlete_stats.columns if column != "fighter_name"
    }

    stats = pd.merge(
        fights_stats,
        athlete_stats.rename(columns=red_mappings),
        left_on="red_fighter_name",
        right_on="fighter_name",
        how="left",
    ).drop(columns="fighter_name")
    stats = pd.merge(
        stats,
        athlete_stats.rename(columns=blue_mappings),
        left_on="blue_fighter_name",
        right_on="fighter_name",
        how="left",
    ).drop(columns="fighter_name")
    return stats


def replace_placeholders(stats: pd.DataFrame) -> pd.DataFrame:
    """Replace source placeholders with NaN or zero according to column semantics."""

    stats = stats.copy()
    placeholder_columns = [
        column for column in stats.columns if stats[column].isin(NAN_PLACEHOLDERS).any()
    ]
    cols_to_zero = [column for column in placeholder_columns if column in ZERO_PCT_COLUMNS]
    cols_to_nan = [column for column in placeholder_columns if column not in ZERO_PCT_COLUMNS]

    if cols_to_nan:
        stats[cols_to_nan] = stats[cols_to_nan].replace(NAN_PLACEHOLDERS, np.nan)
    if cols_to_zero:
        stats[cols_to_zero] = stats[cols_to_zero].replace(NAN_PLACEHOLDERS, "0")

    return stats


def find_numeric_object_columns(stats: pd.DataFrame) -> list[str]:
    """Find red/blue string columns that encode numeric values."""

    cols_to_standardize: list[str] = []
    for column in stats.columns:
        if stats[column].dtype != "object":
            continue
        if column in NON_NUMERIC_CONTRACT_COLUMNS:
            continue
        if not (column.startswith("red_") or column.startswith("blue_")):
            continue

        sample = stats[column].dropna().astype(str).head(1)
        if not sample.empty and any(char.isdigit() for char in sample.iloc[0]):
            cols_to_standardize.append(column)

    return cols_to_standardize


def bucket_numeric_object_columns(stats: pd.DataFrame, columns: Iterable[str]) -> tuple[list[str], list[str], list[str]]:
    """Bucket object columns into ratio, percent, and time groups."""

    of_cols: list[str] = []
    pct_cols: list[str] = []
    time_cols: list[str] = []

    for column in columns:
        sample = stats[column].dropna().astype(str).head(1)
        if sample.empty:
            continue

        sample_value = sample.iloc[0]
        if re.search(r"\d+\s*of\s*\d+", sample_value):
            of_cols.append(column)
        elif re.search(r"\d+\s*%", sample_value):
            pct_cols.append(column)
        elif re.search(r"\d+\s*:\s*\d+", sample_value):
            time_cols.append(column)

    return of_cols, pct_cols, time_cols


def convert_ratio_to_pct(value: object) -> object:
    """Convert `x of y` strings into percentages."""

    if pd.isna(value):
        return value
    if not isinstance(value, str):
        return value

    values = value.split("of")
    if len(values) != 2:
        return 0

    made = int(values[0].strip())
    attempted = int(values[1].strip())
    if made == 0 or attempted == 0:
        return 0

    return round((made * 100) / attempted, 2)


def format_time_schema(value: object) -> object:
    """Ensure control-time strings follow `hh:mm:ss` before conversion to seconds."""

    if pd.isna(value):
        return value
    if not isinstance(value, str):
        return value

    parts = value.split(":")
    if len(parts) != 2:
        return value

    minutes, seconds = parts
    return f"00:{minutes.zfill(2)}:{seconds.zfill(2)}"


def standardize_numeric_columns(stats: pd.DataFrame) -> pd.DataFrame:
    """Mirror the notebook conversions for ratio, percentage, and time columns."""

    stats = stats.copy()
    cols_to_standardize = find_numeric_object_columns(stats)
    of_cols, pct_cols, time_cols = bucket_numeric_object_columns(stats, cols_to_standardize)

    for column in of_cols:
        stats[column] = stats[column].apply(convert_ratio_to_pct)
    stats = stats.rename(columns={column: f"{column}_pct" for column in of_cols})

    if pct_cols:
        stats[pct_cols] = stats[pct_cols].apply(lambda column: column.str.strip("%"))

    if time_cols:
        stats[time_cols] = stats[time_cols].replace("0", "0:00")
        for column in time_cols:
            stats[column] = stats[column].apply(format_time_schema)
        stats[time_cols] = stats[time_cols].apply(
            lambda column: pd.to_timedelta(column).dt.total_seconds()
        )

    for column in stats.columns:
        if column in NON_NUMERIC_CONTRACT_COLUMNS:
            continue
        try:
            stats[column] = pd.to_numeric(stats[column], downcast="float")
        except (TypeError, ValueError):
            continue

    return stats


def _safe_normalize_event_date_value(value: object) -> object:
    """Normalize a date when parseable; keep the raw source value otherwise."""

    try:
        return normalize_event_date_value(value)
    except (TypeError, ValueError):
        return value


def _outcome_is_missing(value: object) -> bool:
    if is_missing_value(value):
        return True
    if isinstance(value, str):
        return value.strip().lower() in {
            "",
            "-",
            "--",
            "---",
            "none",
            "nan",
            "null",
            "<na>",
        }
    return False


def _prepare_fights_for_validation(
    fights_stats: pd.DataFrame,
    *,
    allow_legacy_fallback: bool = True,
) -> pd.DataFrame:
    """Prepare normalized raw fight rows for the Issue #17 validation boundary.

    Identity defaults for genuinely pre-ID legacy frames are preserved.  Source
    result markers and supplied outcomes are left intact so contradictions fail
    validation instead of being silently corrected or raising.
    """

    stats = fights_stats.copy()
    had_identity_columns = any(column in stats.columns for column in IDENTITY_COLUMNS) or (
        IDENTITY_STATUS_COLUMN in stats.columns
    )
    for column in IDENTITY_COLUMNS:
        if column not in stats.columns:
            stats[column] = None
    for column in PROVENANCE_COLUMNS:
        if column not in stats.columns:
            if column == RED_CORNER_COLUMN:
                stats[column] = CORNER_RED
            elif column == BLUE_CORNER_COLUMN:
                stats[column] = CORNER_BLUE
            elif column == SOURCE_PROVIDER_COLUMN:
                stats[column] = SOURCE_PROVIDER_UFCSTATS
            else:
                stats[column] = None
    for result_column in ("red_fighter_result", "blue_fighter_result"):
        if result_column not in stats.columns:
            stats[result_column] = None
    if "event_date" in stats.columns:
        stats["event_date"] = stats["event_date"].apply(
            _safe_normalize_event_date_value
        )
    for fighter_name_col in ("red_fighter_name", "blue_fighter_name"):
        if fighter_name_col in stats.columns:
            stats[fighter_name_col] = stats[fighter_name_col].apply(
                lambda value: value.upper() if isinstance(value, str) else value
            )
    if not had_identity_columns and allow_legacy_fallback:
        stats[IDENTITY_STATUS_COLUMN] = IdentityStatus.LEGACY_FALLBACK.value

    if "fight_outcome" not in stats.columns:
        stats["fight_outcome"] = pd.Series(
            [None] * len(stats), index=stats.index, dtype=object
        )
    derived_outcomes: list[object] = []
    for index in stats.index:
        existing = stats.at[index, "fight_outcome"]
        if not _outcome_is_missing(existing):
            derived_outcomes.append(existing)
            continue
        try:
            derived = derive_fight_outcome(
                stats.at[index, "red_fighter_result"],
                stats.at[index, "blue_fighter_result"],
            )
        except (TypeError, ValueError):
            derived = existing
        derived_outcomes.append(derived)
    stats["fight_outcome"] = derived_outcomes
    return stats


def prepare_fights_for_validation(
    fights_stats: pd.DataFrame,
    *,
    allow_legacy_fallback: bool = True,
) -> pd.DataFrame:
    """Public seam for normalizing raw fight rows before validation."""

    return _prepare_fights_for_validation(
        fights_stats, allow_legacy_fallback=allow_legacy_fallback
    )


def build_processed_all_bouts_from_trusted(
    trusted_fights: pd.DataFrame,
    athlete_stats: pd.DataFrame,
) -> pd.DataFrame:
    """Transform already-validated trusted fight totals into the all-bouts view.

    Validation and reconciliation stay upstream.  This function only applies
    the documented projection, athlete enrichment, placeholder semantics,
    numeric standardization, and derived winner column.
    """

    stats = prepare_fights_stats(trusted_fights)
    stats = merge_athlete_stats(stats, athlete_stats)
    stats = replace_placeholders(stats)
    stats = standardize_numeric_columns(stats)
    stats = add_winner_column(stats)
    stats = _append_contract_columns(stats, list(OUTPUT_IDENTITY_COLUMN_ORDER))
    return stats


def build_processed_all_bouts_with_quality(
    fights_stats: pd.DataFrame,
    athlete_stats: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build the processed all-bouts view plus excluded validation quarantine rows."""

    prepared = _prepare_fights_for_validation(fights_stats)
    validation = validate_fight_totals(prepared)
    annotated = validation.annotated

    quarantined_mask = annotated[RECORD_STATE_COLUMN] == RecordState.QUARANTINED.value
    quarantined = _append_contract_columns(
        annotated.loc[quarantined_mask].copy(),
        list(OUTPUT_IDENTITY_COLUMN_ORDER),
    )
    trusted = annotated.loc[~quarantined_mask].copy()

    stats = build_processed_all_bouts_from_trusted(trusted, athlete_stats)
    return stats, quarantined


def build_processed_all_bouts(
    fights_stats: pd.DataFrame, athlete_stats: pd.DataFrame
) -> pd.DataFrame:
    """Build the processed all-bouts view that preserves red/blue columns."""

    processed, _ = build_processed_all_bouts_with_quality(fights_stats, athlete_stats)
    return processed


def rename_condition(column: str) -> str:
    """Rename red/blue columns into winner/loser columns."""

    if column.startswith("red_fighter_"):
        return column.replace("red_fighter_", "winner_")
    if column.startswith("blue_fighter_"):
        return column.replace("blue_fighter_", "loser_")
    return column


def set_winner_n_loser(stats: pd.DataFrame, winner_col: str = "winner") -> pd.DataFrame:
    """Create winner/loser columns from red/blue columns for decisive fights only."""

    stats = stats.copy()
    cols_to_drop: list[str] = []

    for column in stats.columns:
        if not column.startswith("red_fighter_"):
            continue

        base = column.removeprefix("red_fighter_")
        red_col = f"red_fighter_{base}"
        blue_col = f"blue_fighter_{base}"
        if blue_col not in stats.columns:
            continue

        stats[f"winner_{base}"] = np.where(stats[winner_col] == "red", stats[red_col], stats[blue_col])
        stats[f"loser_{base}"] = np.where(stats[winner_col] == "red", stats[blue_col], stats[red_col])
        cols_to_drop.extend([red_col, blue_col])

    return stats.drop(columns=cols_to_drop)


def deltafy_data(stats: pd.DataFrame) -> pd.DataFrame:
    """Convert paired numeric winner/loser columns into winner-minus-loser deltas."""

    stats = stats.copy()
    cols_to_drop: list[str] = []
    delta_cols: dict[str, pd.Series] = {}

    for column in stats.columns:
        if not column.startswith("winner_"):
            continue

        base = column.removeprefix("winner_")
        loser_col = f"loser_{base}"
        if loser_col not in stats.columns:
            continue
        if not is_numeric_dtype(stats[column]):
            continue

        delta_cols[f"delta_{base}"] = np.round(stats[column] - stats[loser_col], 2)
        cols_to_drop.extend([column, loser_col])

    delta_df = pd.DataFrame(delta_cols)
    stats = pd.concat([stats, delta_df], axis=1)
    return stats.drop(columns=cols_to_drop)


def _has_stable_identity(stats: pd.DataFrame) -> bool:
    if IDENTITY_STATUS_COLUMN in stats.columns:
        if (stats[IDENTITY_STATUS_COLUMN] == IdentityStatus.STABLE.value).any():
            return True
    if FIGHT_ID_COLUMN in stats.columns:
        return bool(stats[FIGHT_ID_COLUMN].map(is_valid_fight_id).any())
    return False


def build_processed_decisive_only(all_bouts_stats: pd.DataFrame) -> pd.DataFrame:
    """Build the winner/loser analytical view from the all-bouts processed dataset."""

    stats = all_bouts_stats.loc[all_bouts_stats["fight_outcome"].isin(DECISIVE_OUTCOMES)].copy()
    carry_identity = _has_stable_identity(stats)
    if carry_identity:
        corner_columns = {
            "red_corner_id": RED_FIGHTER_ID_COLUMN,
            "blue_corner_id": BLUE_FIGHTER_ID_COLUMN,
            "red_corner_url": "red_fighter_url",
            "blue_corner_url": "blue_fighter_url",
        }
        for target, source in corner_columns.items():
            if source in stats.columns:
                stats[target] = stats[source]
    else:
        identity_columns = list(IDENTITY_PROVENANCE_COLUMNS) + list(QUALITY_COLUMNS)
        stats = stats.drop(columns=identity_columns, errors="ignore")

    stats = stats.drop(columns=["red_fighter_result", "blue_fighter_result", "fight_outcome"], errors="ignore")
    cols_order = [rename_condition(column) for column in stats.columns]
    stats = set_winner_n_loser(stats)
    stats = stats.loc[:, cols_order]
    stats = deltafy_data(stats)
    if carry_identity:
        return reorder_columns(
            stats,
            LEGACY_PROCESSED_COLUMN_ORDER + list(DECISIVE_IDENTITY_COLUMN_ORDER),
        )
    return reorder_columns(stats, LEGACY_PROCESSED_COLUMN_ORDER)


def build_merged_stats_scorecards(
    fights_stats: pd.DataFrame, scorecards: pd.DataFrame
) -> pd.DataFrame:
    """Build the raw all-bouts stats plus scorecards export."""

    prepared = _prepare_fights_for_validation(fights_stats)
    validation = validate_fight_totals(prepared)
    annotated = validation.annotated
    trusted = annotated.loc[
        annotated[RECORD_STATE_COLUMN] != RecordState.QUARANTINED.value
    ].copy()
    fights_stats = ensure_fight_outcome(trusted)
    merged = pd.merge(
        fights_stats,
        scorecards,
        how="left",
        on=["red_fighter_name", "blue_fighter_name", "event_date"],
    )
    return _append_contract_columns(merged, list(OUTPUT_IDENTITY_COLUMN_ORDER))


def load_csv(path: Path, sep: str = ";") -> pd.DataFrame:
    """Read a CSV file with the requested separator."""

    return pd.read_csv(path, sep=sep)


def write_dataset_outputs(paths: DatasetPaths | None = None) -> None:
    """Rebuild the tracked dataset release from tracked inputs.

    The release pipeline owns validation, reconciliation, scorecard attachment,
    quarantine, quality summary, and OCR benchmark artifacts.  This wrapper is
    kept for existing script callers and delegates to that single entry point.
    """

    from .release_pipeline import regenerate_release

    regenerate_release(paths or DatasetPaths())


if __name__ == "__main__":
    write_dataset_outputs()
