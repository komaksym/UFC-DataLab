from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import pandas as pd  # type: ignore[import-untyped]

from .fidelity_contract import (
    CHECK_RESULTS_COLUMN,
    FIGHT_ID_COLUMN,
    IDENTITY_COLUMNS,
    IDENTITY_STATUS_COLUMN,
    LEGACY_IDENTITY_COLUMNS as LEGACY_KEY_COLUMNS,
    RECORD_STATE_COLUMN,
    RED_FIGHTER_ID_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
    BLUE_FIGHTER_ID_COLUMN,
    CheckCode,
    IdentityStatus,
    RecordState,
    aggregate_record_state,
    check_fail,
    check_pass,
    combine_record_state,
    is_valid_fight_id,
    is_valid_identifier,
    legacy_identity_key,
    merge_check_payload,
)
from .stats_processing import ensure_fight_outcome


# Backward-compatible exported names: the documented legacy fallback key.
LEGACY_IDENTITY_COLUMNS: list[str] = list(LEGACY_KEY_COLUMNS)
FIGHT_IDENTITY_COLUMNS: list[str] = list(LEGACY_KEY_COLUMNS)

_BOOKKEEPING_COLUMNS = {
    IDENTITY_STATUS_COLUMN,
    RECORD_STATE_COLUMN,
    CHECK_RESULTS_COLUMN,
    ROUND_RECONCILIATION_STATUS_COLUMN,
}
_RECORD_STATES = {state.value for state in RecordState}


class IdentityValidationError(ValueError):
    """Raised when newly ingested records lack a valid stable fight identifier."""


class IdentityConflictError(IdentityValidationError):
    """Raised when simple merge input contains conflicting shared-ID versions."""


@dataclass
class MergeReport:
    """Result of an audited incremental merge."""

    merged: pd.DataFrame
    quarantined: pd.DataFrame
    invalid_incremental: pd.DataFrame
    coalesced: pd.DataFrame
    superseded_legacy: pd.DataFrame


def _canonical_value(value: Any) -> Any:
    if value is None:
        return None
    try:
        if bool(pd.isna(value)):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, (list, tuple)):
        return tuple(_canonical_value(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((str(k), _canonical_value(v)) for k, v in value.items()))
    return value


def _record_signature(record: dict[str, Any], columns: Iterable[str]) -> tuple[Any, ...]:
    return tuple(_canonical_value(record.get(column)) for column in columns)


def _record_sort_key(record: dict[str, Any]) -> str:
    items = sorted((str(key), repr(_canonical_value(value))) for key, value in record.items())
    return repr(items)


def _ensure_identity_columns(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    for column in IDENTITY_COLUMNS:
        if column not in frame.columns:
            frame[column] = None
    for column in (IDENTITY_STATUS_COLUMN, RECORD_STATE_COLUMN, CHECK_RESULTS_COLUMN):
        if column not in frame.columns:
            frame[column] = None
    return frame


def _annotate_record(
    record: dict[str, Any],
    *,
    role: str,
    allow_legacy: bool,
) -> tuple[dict[str, Any], bool]:
    """Attach identity status/checks to one record.

    Returns ``(annotated_record, hard_identity_failure)``.
    """

    annotated = dict(record)
    previous_state_raw = annotated.get(RECORD_STATE_COLUMN)
    previous_state = (
        previous_state_raw if isinstance(previous_state_raw, str) and previous_state_raw in _RECORD_STATES else None
    )
    previous_payload = annotated.get(CHECK_RESULTS_COLUMN)

    fight_id = annotated.get(FIGHT_ID_COLUMN)
    red_id = annotated.get(RED_FIGHTER_ID_COLUMN)
    blue_id = annotated.get(BLUE_FIGHTER_ID_COLUMN)
    checks = []
    hard_identity_failure = False

    if is_valid_fight_id(fight_id):
        annotated[FIGHT_ID_COLUMN] = str(fight_id).strip()
        identity_status = IdentityStatus.STABLE.value
        checks.append(check_pass(CheckCode.FIGHT_ID_REQUIRED))
        if is_valid_identifier(red_id) and is_valid_identifier(blue_id):
            if str(red_id).strip() == str(blue_id).strip():
                identity_status = IdentityStatus.INVALID.value
                hard_identity_failure = True
                checks.append(
                    check_fail(
                        CheckCode.FIGHTER_IDS_DISTINCT,
                        detail="red and blue fighter IDs are identical",
                    )
                )
            else:
                checks.append(check_pass(CheckCode.FIGHTER_IDS_DISTINCT))
    elif allow_legacy:
        identity_status = IdentityStatus.LEGACY_FALLBACK.value
        checks.append(
            check_fail(
                CheckCode.IDENTITY_LEGACY_FALLBACK,
                detail=f"{role} pre-ID historical row uses documented legacy fallback key",
            )
        )
    else:
        identity_status = IdentityStatus.INVALID.value
        hard_identity_failure = True
        checks.append(
            check_fail(
                CheckCode.FIGHT_ID_REQUIRED,
                detail=f"{role} record is missing a valid UFCStats fight_id",
            )
        )

    new_state = aggregate_record_state(checks)
    annotated[IDENTITY_STATUS_COLUMN] = identity_status
    annotated[RECORD_STATE_COLUMN] = combine_record_state(previous_state, new_state).value
    annotated[CHECK_RESULTS_COLUMN] = merge_check_payload(previous_payload, checks)
    return annotated, hard_identity_failure


def _all_columns(frames: Iterable[pd.DataFrame]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for frame in frames:
        for column in frame.columns:
            if column not in seen:
                seen.add(column)
                columns.append(column)
    for column in list(IDENTITY_COLUMNS) + [
        IDENTITY_STATUS_COLUMN,
        RECORD_STATE_COLUMN,
        CHECK_RESULTS_COLUMN,
    ]:
        if column not in seen:
            seen.add(column)
            columns.append(column)
    return columns


def _frame_or_empty(records: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame(columns=columns)
    frame = pd.DataFrame(records)
    for column in columns:
        if column not in frame.columns:
            frame[column] = pd.NA
    ordered = [column for column in columns if column in frame.columns]
    trailing = [column for column in frame.columns if column not in ordered]
    return frame.loc[:, ordered + trailing]


def _sort_merged(merged: pd.DataFrame) -> pd.DataFrame:
    if merged.empty:
        return merged.reset_index(drop=True)
    combined = merged.copy()
    combined["_event_date_sort"] = pd.to_datetime(
        combined["event_date"], dayfirst=True, errors="raise"
    )
    combined = combined.sort_values(
        ["_event_date_sort", "event_name", "red_fighter_name", "blue_fighter_name"],
        ascending=[False, True, True, True],
        kind="stable",
    ).drop(columns="_event_date_sort")
    return combined.reset_index(drop=True)


def merge_incremental_fights_with_report(
    existing: pd.DataFrame,
    incremental: pd.DataFrame,
    *,
    allow_legacy_existing: bool = True,
    allow_legacy_incremental: bool = False,
) -> MergeReport:
    """Merge newly scraped fights idempotently on stable ``fight_id``.

    * Newly ingested (``incremental``) rows without a valid ``fight_id`` are hard
      identity failures unless ``allow_legacy_incremental=True`` is explicitly
      set for a historical pre-ID import.
    * Existing pre-ID rows may keep the documented legacy fallback key with
      ``identity_status=legacy_fallback`` and ``record_state=warning``.
    * Identical duplicate observations sharing a stable ``fight_id`` are
      coalesced deterministically and reported in ``MergeReport.coalesced``.
    * Conflicting observations sharing a stable ``fight_id`` are all preserved
      in ``MergeReport.quarantined`` and excluded from ``merged``.
    * Same-card rematches stay distinct because their stable ``fight_id`` values
      differ.
    """

    existing_annotated = existing
    incremental_annotated = incremental
    if existing_annotated.empty and len(existing_annotated.columns) == 0 and len(incremental_annotated.columns) > 0:
        existing_annotated = pd.DataFrame(columns=incremental_annotated.columns)
    if incremental_annotated.empty and len(incremental_annotated.columns) == 0 and len(existing_annotated.columns) > 0:
        incremental_annotated = pd.DataFrame(columns=existing_annotated.columns)
    if len(existing_annotated.columns) == 0 and len(incremental_annotated.columns) == 0:
        empty_columns = list(IDENTITY_COLUMNS) + [
            IDENTITY_STATUS_COLUMN,
            RECORD_STATE_COLUMN,
            CHECK_RESULTS_COLUMN,
        ]
        empty_frame = pd.DataFrame(columns=empty_columns)
        return MergeReport(
            merged=empty_frame.copy(),
            quarantined=empty_frame.copy(),
            invalid_incremental=empty_frame.copy(),
            coalesced=empty_frame.copy(),
            superseded_legacy=empty_frame.copy(),
        )
    existing_annotated = ensure_fight_outcome(existing_annotated)
    incremental_annotated = ensure_fight_outcome(incremental_annotated)
    existing_annotated = _ensure_identity_columns(existing_annotated)
    incremental_annotated = _ensure_identity_columns(incremental_annotated)
    columns = _all_columns([existing_annotated, incremental_annotated])

    existing_records = existing_annotated.to_dict("records")
    incremental_records = incremental_annotated.to_dict("records")

    existing_annotated_records: list[dict[str, Any]] = []
    for record in existing_records:
        annotated, _ = _annotate_record(
            record,
            role="existing",
            allow_legacy=allow_legacy_existing,
        )
        existing_annotated_records.append(annotated)

    incremental_annotated_records: list[dict[str, Any]] = []
    for record in incremental_records:
        annotated, _ = _annotate_record(
            record,
            role="incremental",
            allow_legacy=allow_legacy_incremental,
        )
        incremental_annotated_records.append(annotated)

    quarantined_records: list[dict[str, Any]] = []
    invalid_incremental_records: list[dict[str, Any]] = []

    existing_candidates: list[dict[str, Any]] = []
    for annotated in existing_annotated_records:
        if annotated[IDENTITY_STATUS_COLUMN] == IdentityStatus.INVALID.value:
            quarantined_records.append(annotated)
        else:
            existing_candidates.append(annotated)

    incremental_candidates: list[dict[str, Any]] = []
    for annotated in incremental_annotated_records:
        if annotated[IDENTITY_STATUS_COLUMN] == IdentityStatus.INVALID.value:
            quarantined_records.append(annotated)
            invalid_incremental_records.append(annotated)
        else:
            incremental_candidates.append(annotated)

    incoming_stable = [
        record
        for record in incremental_candidates
        if record[IDENTITY_STATUS_COLUMN] == IdentityStatus.STABLE.value
    ]
    existing_legacy = [
        record
        for record in existing_candidates
        if record[IDENTITY_STATUS_COLUMN] == IdentityStatus.LEGACY_FALLBACK.value
    ]
    incremental_legacy = [
        record
        for record in incremental_candidates
        if record[IDENTITY_STATUS_COLUMN] == IdentityStatus.LEGACY_FALLBACK.value
    ]
    existing_stable = [
        record
        for record in existing_candidates
        if record[IDENTITY_STATUS_COLUMN] == IdentityStatus.STABLE.value
    ]

    # Stable observations upgrade an existing legacy row when they share one
    # unambiguous documented legacy key.
    existing_legacy_by_key: dict[tuple[str, ...], list[int]] = {}
    for index, record in enumerate(existing_legacy):
        existing_legacy_by_key.setdefault(legacy_identity_key(record), []).append(index)
    incoming_key_counts: dict[tuple[str, ...], int] = {}
    for record in incoming_stable:
        key = legacy_identity_key(record)
        incoming_key_counts[key] = incoming_key_counts.get(key, 0) + 1
    superseded_indices: set[int] = set()
    superseded_legacy_records: list[dict[str, Any]] = []
    for key, indices in existing_legacy_by_key.items():
        if len(indices) == 1 and incoming_key_counts.get(key, 0) == 1:
            superseded_indices.add(indices[0])
            superseded_legacy_records.append(existing_legacy[indices[0]])
    remaining_existing_legacy = [
        record for index, record in enumerate(existing_legacy) if index not in superseded_indices
    ]

    payload_columns = [
        column
        for column in columns
        if column not in _BOOKKEEPING_COLUMNS and column != FIGHT_ID_COLUMN
    ]
    merged_stable: list[dict[str, Any]] = []
    coalesced_records: list[dict[str, Any]] = []

    stable_groups: dict[str, list[dict[str, Any]]] = {}
    for record in existing_stable + incoming_stable:
        stable_groups.setdefault(str(record[FIGHT_ID_COLUMN]).strip(), []).append(record)

    for fight_id, group in stable_groups.items():
        signatures = {_record_signature(record, payload_columns) for record in group}
        if len(group) == 1:
            merged_stable.append(group[0])
            continue
        if len(signatures) == 1:
            ordered = sorted(group, key=_record_sort_key)
            merged_stable.append(ordered[0])
            coalesced_records.extend(ordered[1:])
            continue
        conflict_check = check_fail(
            CheckCode.FIGHT_ID_CONFLICT,
            detail=f"conflicting observations share fight_id={fight_id}",
        )
        for record in sorted(group, key=_record_sort_key):
            conflicted = dict(record)
            conflicted[RECORD_STATE_COLUMN] = combine_record_state(
                conflicted[RECORD_STATE_COLUMN], RecordState.QUARANTINED
            ).value
            conflicted[CHECK_RESULTS_COLUMN] = merge_check_payload(
                conflicted[CHECK_RESULTS_COLUMN], [conflict_check]
            )
            quarantined_records.append(conflicted)

    merged_legacy: list[dict[str, Any]] = []
    legacy_groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for record in remaining_existing_legacy + incremental_legacy:
        legacy_groups.setdefault(legacy_identity_key(record), []).append(record)

    for legacy_key, group in legacy_groups.items():
        signatures = {_record_signature(record, payload_columns) for record in group}
        if len(group) == 1:
            merged_legacy.append(group[0])
            continue
        if len(signatures) == 1:
            ordered = sorted(group, key=_record_sort_key)
            merged_legacy.append(ordered[0])
            coalesced_records.extend(ordered[1:])
            continue
        conflict_check = check_fail(
            CheckCode.LEGACY_KEY_CONFLICT,
            detail=f"conflicting observations share legacy key={'|'.join(legacy_key)}",
        )
        for record in sorted(group, key=_record_sort_key):
            conflicted = dict(record)
            conflicted[RECORD_STATE_COLUMN] = combine_record_state(
                conflicted[RECORD_STATE_COLUMN], RecordState.QUARANTINED
            ).value
            conflicted[CHECK_RESULTS_COLUMN] = merge_check_payload(
                conflicted[CHECK_RESULTS_COLUMN], [conflict_check]
            )
            quarantined_records.append(conflicted)

    merged_frame = _frame_or_empty(merged_stable + merged_legacy, columns)
    merged_frame = _sort_merged(merged_frame)

    return MergeReport(
        merged=merged_frame,
        quarantined=_frame_or_empty(quarantined_records, columns),
        invalid_incremental=_frame_or_empty(invalid_incremental_records, columns),
        coalesced=_frame_or_empty(coalesced_records, columns),
        superseded_legacy=_frame_or_empty(superseded_legacy_records, columns),
    )


def merge_incremental_fights(
    existing: pd.DataFrame,
    incremental: pd.DataFrame,
) -> pd.DataFrame:
    """Merge newly scraped fights without collapsing same-event rematches.

    Stable UFCStats fight IDs are the primary merge key.  Legacy pre-ID
    ``existing`` rows remain allowed with ``identity_status=legacy_fallback``;
    newly ingested rows without a valid ``fight_id`` raise
    :class:`IdentityValidationError` instead of being silently accepted.
    Conflicting shared-ID versions raise :class:`IdentityConflictError`; use
    :func:`merge_incremental_fights_with_report` to receive the quarantine
    artifact instead of raising.
    """

    report = merge_incremental_fights_with_report(existing, incremental)
    if not report.invalid_incremental.empty:
        raise IdentityValidationError(
            "Newly ingested records are missing a valid fight_id: "
            + ", ".join(
                str(value)
                for value in report.invalid_incremental[FIGHT_ID_COLUMN].fillna("<missing>").tolist()
            )
        )
    if not report.quarantined.empty:
        raise IdentityConflictError(
            "Merge produced quarantined identity conflicts; "
            "use merge_incremental_fights_with_report() to inspect them."
        )
    return report.merged
