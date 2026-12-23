# UFC DataLab Data Dictionary

This dictionary documents the auditable release produced by
`src/data_processing/release_pipeline.py`. The canonical machine-readable
registry for check codes and severities is `CHECK_DEFINITIONS` in
`src/data_processing/fidelity_contract.py`.

## Release artifacts and formats

All processed outputs are UTF-8 CSVs with a header row and deterministic row
order. `data/quality/quality_summary.json` and
`data/scorecards/benchmark/v1/report.json` are deterministic UTF-8 JSON.

| Path | Delimiter | Grain | Contents |
| --- | --- | --- | --- |
| `data/stats/stats_raw.csv` | `;` | fight | Raw input fight totals (source evidence; not rewritten by the release). |
| `data/stats/stats_rounds_raw.csv` (optional input) | `;` | fight + observed round | Raw input per-round observations; absent means no round tables are available. |
| `data/scorecards/OCR_parsed_scorecards/SCORECARDS.csv` | `;` | scorecard observation | Raw OCR-extracted scorecard rows. Lowercase `scorecards.csv` is accepted as a fallback. |
| `data/stats/stats_processed_all_bouts.csv` | `;` | fight | Trusted `valid` and `warning` fight totals; quarantined totals excluded. |
| `data/stats/stats_processed.csv` | `;` | decisive fight | Winner/loser projection filtered from trusted all-bouts. |
| `data/stats/stats_per_round.csv` | `;` | certified fight + round | Only rows from complete `reconciled` or `reconciled_with_not_checked` sets. |
| `data/merged_stats_n_scorecards/merged_stats_n_scorecards.csv` | `,` | trusted fight | Trusted fight totals plus explicit scorecard attachment state; every trusted fight stays. |
| `data/quality/raw_fight_totals.csv` | copied | raw fight | Byte-preserved copy of the raw fight-total input. |
| `data/quality/raw_rounds.csv` | copied / `;` | raw round | Byte-preserved copy of raw rounds, or header-only schema when input is absent. |
| `data/quality/raw_scorecards.csv` | copied | raw scorecard | Byte-preserved copy of raw scorecard observations. |
| `data/quality/quarantine.csv` | `;` | record/check | Unified hard-failure quarantine artifact. |
| `data/quality/quality_summary.json` | JSON | release | Reconciled counts, coverage, check summaries, benchmark metrics, accounting checks. |
| `data/scorecards/benchmark/v1/report.json` | JSON | benchmark | Deterministic OCR agreement report with empirical 95% Wilson intervals. |

`1` in a boolean-like context means true only if documented; CSV fields use
standard string/number representation.

## Identity and provenance columns

These columns are appended to trusted fight totals, merged scorecard output,
and certified per-round rows where applicable.

| Column | Type | Meaning |
| --- | --- | --- |
| `fight_id` | string or empty | Stable UFCStats fight identifier from the fight-details URL. Primary identity for merges, round joins, and scorecard attachment. |
| `event_id` | string or empty | Stable UFCStats event identifier. |
| `red_fighter_id`, `blue_fighter_id` | string or empty | Stable UFCStats fighter identifiers for the source red and blue corners. Must be present and distinct for stable rows. |
| `fight_url`, `event_url`, `red_fighter_url`, `blue_fighter_url` | URL string or empty | Source page provenance. |
| `red_corner`, `blue_corner` | `red` / `blue` | Preserved orientation labels. |
| `source_provider` | string | Source adapter, normally `ufcstats`. |
| `identity_status` | enum | `stable`, `legacy_fallback`, or `invalid`. |

### `identity_status` semantics

- `stable`: a valid `fight_id` is present; source event/fighter IDs must pass
  requiredness and distinctness checks. Stable IDs are never derived from names,
  dates, or normalized labels.
- `legacy_fallback`: a genuinely pre-ID historical frame without identity
  columns, or an explicitly marked pre-ID row, uses the documented composite
  fallback key. It is usable with `record_state=warning` but cannot certify
  round sets or participate in audited scorecard attachment.
- `invalid`: a new row missing/invalid `fight_id`, conflicting identity fields,
  or invalid identity status. It is quarantined.

The legacy fallback key components are `red_fighter_name`, `blue_fighter_name`,
`event_date`, `event_name`, `method`, `round`, and `time`. The legacy grain key
is rendered as `legacy:<uppercased component values joined by |>`. A legacy
fallback key is never silently promoted to a stable ID; a later incremental
ingest may supersede it only under the documented audited merge rules.

## Quality columns

| Column | Type | Meaning |
| --- | --- | --- |
| `record_state` | `valid` / `warning` / `quarantined` | State at that grain. Trusted analytical outputs contain only `valid` and `warning`. |
| `check_results` | JSON string | Deterministic list of check objects: `{code, result, severity, detail}` plus `reason` when `result=not_checked`. |
| `round_reconciliation_status` | enum | Fight-level result of round-set/reconciliation: `reconciled`, `reconciled_with_not_checked`, `unavailable`, `incomplete`, `invalid`, or `mismatch`. |

Check results:

- `pass`: rule applied, evidence existed, invariant held.
- `fail`: rule applied, sufficient evidence existed, invariant failed.
- `not_checked`: no conclusion because evidence was unavailable or the rule was
  not applicable. `reason` is required and is `evidence_unavailable` or
  `not_applicable`. `not_checked` is never a record state; missing mandatory
  evidence emits a separate failing requiredness check where applicable.

State aggregation:

- `valid`: no failed hard or warning checks and no material `not_checked`
  result.
- `warning`: no hard failure, but at least one warning-level failure or
  material `not_checked` result.
- `quarantined`: at least one hard failure exists at or propagated to that
  grain.

## Fight totals

### `stats_processed_all_bouts.csv` and `stats_processed.csv`

The base fight-total projection follows the existing repository schema:
`red_fighter_name`, `blue_fighter_name`, `event_date`, result markers,
`fight_outcome`, `method`, `round`, `time`, `time_format`, `bout_type`,
`event_name`, `event_location`, numeric totals/percentages, athlete detail
columns (`height`, `reach`, `stance`, career rates), and `winner`.

Column meanings that are easy to misread:

- `round` on fight totals is the source-reported **finish round**. It is not a
  per-round statistic and does not imply that per-round rows exist.
- `fight_outcome` is one of `red_win`, `blue_win`, `draw`, `no_contest`.
- `red_fighter_result` / `blue_fighter_result` are normalized markers `W`, `L`,
  `D`, `NC`; they must agree with `fight_outcome`.
- `red_fighter_sig_str_pct`, `blue_fighter_sig_str_pct`,
  `red_fighter_TD_pct`, `blue_fighter_TD_pct`, and breakdown percentages are
  source-rule percentages validated against counts; `floor(100 * landed /
  attempted)` is the canonical positive-attempt recomputation rule. Missing vs
  zero semantic fields remain documented by the source-placeholder and
  zero-denominator checks.
- Control time in processed fight totals is seconds; source placeholders and
  malformed values remain visible in raw evidence/quarantine.
- Identity/provenance/quality columns appear at the end in deterministic order.

`stats_processed.csv` is the decisive-only analytical projection. It selects
only `red_win` and `blue_win` rows from the already-filtered trusted all-bouts
frame; it runs no independent validation policy. For frames containing stable
rows it carries `fight_id`, `event_id`, `red_corner_id`, `blue_corner_id`,
`winner_id`, `loser_id`, corresponding URLs/corners/provider, and quality
columns. Legacy-only decisive outputs retain the historical winner/loser delta
schema.

## Certified per-round dataset

`data/stats/stats_per_round.csv` has exactly one row per certified observed
round. Only complete sets with `round_reconciliation_status` of `reconciled` or
`reconciled_with_not_checked` publish rows. The latter carries
`record_state=warning`; partial/incomplete/invalid/mismatch sets publish no
rows at all.

Context columns:
`fight_id`, `round_number`, `event_id`, `event_name`, `event_date`,
`red_fighter_id`, `blue_fighter_id`, `red_fighter_name`, `blue_fighter_name`,
`fight_url`, `event_url`, `red_fighter_url`, `blue_fighter_url`, `red_corner`,
`blue_corner`, `source_provider`.

For each corner (`red_fighter_` / `blue_fighter_` prefix):

- `KD` — integer knockdowns.
- `sig_str_landed`, `sig_str_attempted` — integer significant strikes.
- `sig_str_pct`, `sig_str_pct_state` — canonical percentage computed from
  counts; state is `recomputed`, `reported_zero` (a source-reported 0% on 0 of
  0), or `unavailable` (placeholder/zero denominator without reported zero).
- `total_str_landed`, `total_str_attempted` — integer total strikes.
- `TD_landed`, `TD_attempted` — integer takedowns.
- `TD_pct`, `TD_pct_state` — canonical takedown percentage and source state.
- `sub_att`, `rev` — integer submission attempts and reversals.
- `ctrl` — integer control seconds. Never sum percentages; use counts.
- `sig_str_{part}_landed`, `sig_str_{part}_attempted` for `part` in `head`,
  `body`, `leg`, `distance`, `clinch`, `ground` — per-round significant-strike
  target and position breakdown.

Trailing quality columns for the certified set:
`identity_status` (always `stable` for certified rows), `record_state`,
`check_results` (round-set checks plus round-relevant reconciliation checks),
and `round_reconciliation_status`.

Expected observed rounds are exactly `1..F` for valid source finish round `F`.
When schedule metadata is unavailable/uninterpretable, schedule checks emit
warning `not_checked`; the pipeline does not guess whether a fight is three or
five rounds. Missing rounds never fabricate rows or distribute totals.

## Merged scorecards

`data/merged_stats_n_scorecards/merged_stats_n_scorecards.csv` starts from every
trusted fight total and adds:

| Column | Meaning |
| --- | --- |
| `scorecard_id` | Deterministic scorecard identifier (`scorecard-N` or explicit input ID, with row suffix on duplicate input IDs). |
| `scorecard_attachment_status` | `attached`, `absent`, or `quarantined`. |
| `scorecard_match_status` | `none`, `unique`, `unmatched`, `ambiguous`, or `unavailable`. |
| `scorecard_record_state` | Scorecard attachment quality: `valid`, `warning`, `quarantined`, or empty when absent. |
| `scorecard_orientation` | `direct` or `reversed` for attached scorecards. |
| `scorecard_orientation_evidence` | JSON evidence of normalized names/date/outcome and aligned totals. |
| `scorecard_quarantine_ids` | Semicolon-separated rejected scorecard IDs for a fight. |
| `scorecard_quarantine_codes` | Semicolon-separated failed hard check codes. |
| `scorecard_check_results` | JSON checks explaining attachment state. |
| `scorecard_source_image`, `scorecard_source_url`, `scorecard_parser_version`, `scorecard_ocr_confidence` | Provenance and optional OCR confidence metadata. |
| `red_fighter_total_pts`, `blue_fighter_total_pts` | Accepted judge-total vectors reoriented to the fight's red/blue corners; empty when no scorecard is accepted. |

Matching is deterministic: normalized names and event date must identify
exactly one stable trusted fight. Reversed corner orientation is explicit and
reoriented. Identical duplicate observations may coalesce; conflicting
duplicates quarantine every version. Malformed OCR, non-unique/unmatched
candidates, cross-source outcome mismatch, or low confidence quarantine the
scorecard attachment only. Scorecard failures never remove or mutate trusted
fight totals or certified rounds.

## Unified quarantine artifact

`data/quality/quarantine.csv` contains one row per failed hard check at a grain.
Every row has the normative columns below; scorecard rows additionally populate
the five scorecard provenance columns.

| Column group | Columns |
| --- | --- |
| Grain | `record_type` (`fight_total`, `round_set`, `scorecard_attachment`), `record_key` (stable or `legacy:` grain key, or scorecard ID) |
| Provenance | `fight_id`, `event_id`, `red_fighter_id`, `blue_fighter_id`, `source_provider`, `fight_url`, `event_url`, `red_fighter_url`, `blue_fighter_url`, `red_corner`, `blue_corner` |
| Decision | `check_code`, `severity` (`hard`), `check_result` (`fail`), `propagation_target`, `detail` |
| Evidence | `observed` — deterministic JSON of observed values; for a bad round set it contains every observed round, not only the triggering row |
| Scorecard extra | `scorecard_id`, `source_image`, `source_url`, `parser_version`, `ocr_confidence` |

Propagation rules:

1. Hard identity or canonical-outcome failures propagate to dependent round sets
   and derived records.
2. Local round failures quarantine the entire round set, never partial
   survivors.
3. Missing round tables or expected rounds warn fight totals; they do not
   quarantine independently valid totals.
4. Exact aggregate contradictions quarantine both fight-total and round-set
   grains.
5. Scorecard failures quarantine only the scorecard attachment.
6. Raw normalized observations remain in raw snapshots even when quarantined.

## Quality summary

`data/quality/quality_summary.json` has these top-level sections:

- `schema_version`: release quality schema (`release-quality-v1`).
- `release.artifacts`: logical artifact names mapped to repository-relative
  output paths.
- `source_coverage`: raw and trusted event-date minimum/maximum (`DD/MM/YYYY`)
  and distinct event counts.
- `fight_totals`: raw observations, coalesced identical duplicates, annotated
  records, trusted records, valid/warning/quarantined records, output row
  counts (`all_bouts`, `decisive`, `merged`), outcome counts, identity status
  counts, duplicate fight-ID counts, conflicting ID groups, and missing source
  ID observations.
- `round_sets`: fight grains, fights with raw round rows, raw round
  observations, certified sets/rows, certified output rows, coalesced duplicate
  round rows, uncertified/orphan round rows, per-status counts, round-table
  missing count, and quarantined round-set count.
- `scorecards`: raw observations, accepted/attached, coalesced duplicates,
  quarantined observations, match status counts, merged attachment status
  counts, orientation counts, and merged fight counts.
- `quarantine`: total entries, entries by record type/severity, and distinct
  keys/IDs covered.
- `checks`: failures by code (with hard/warning/total splits),
  `not_checked` by code, and the same breakdown under `by_grain`
  (`fight_total`, `round_set`, `scorecard_attachment`).
- `ocr_benchmark`: paths/version metadata, sample and field counts, strata
  count, sampling/adjudication metadata, confidence interval metadata, overall
  and per-field agreement, whole-record agreement, OCR confidence policy, and
  limitations.
- `accounting`: `reconciled` boolean and the deterministic list of accounting
  checks with pass/fail results.

Accounting checks cover raw/coalesced/annotated/trusted/valid/warning/quarantine
count splits, output row counts, outcome totals, identity status totals,
scorecard raw/attachment/match/orientation splits, round status and coverage
splits, quarantine coverage by key, check-code aggregation consistency, and OCR
benchmark count/CI consistency. `validate_quality_summary()` and
`validate_quality_summary_file()` recompute these checks and raise
`QualityAccountingError` on any mismatch. Regeneration validates before writing
and validates the written file; release generation fails if accounting does not
reconcile.

## Check codes (stable registry summary)

All codes and severities live in `CHECK_DEFINITIONS`
(`src/data_processing/fidelity_contract.py`); changing a code or severity is a
contract change. Major groups:

- **Identity/provenance:** `FIGHT_ID_REQUIRED`, `FIGHT_ID_CONFLICT`,
  `LEGACY_KEY_CONFLICT`, `IDENTITY_STATUS_VALID`,
  `IDENTITY_LEGACY_FALLBACK`, `EVENT_ID_REQUIRED`, `RED_FIGHTER_ID_REQUIRED`,
  `BLUE_FIGHTER_ID_REQUIRED`, `FIGHTER_IDS_DISTINCT`,
  `FIGHTER_NAMES_REQUIRED`, `EVENT_DATE_REQUIRED`,
  `LEGACY_FALLBACK_KEY_REQUIRED`, `REQUIRED_FIELD_PRESENT`.
- **Outcome/method:** `RESULT_MARKER_SUPPORTED`, `FIGHT_OUTCOME_SUPPORTED`,
  `FIGHT_OUTCOME_CONSISTENT`, `METHOD_PRESENT`, `METHOD_OUTCOME_CONSISTENT`.
- **Fight-total arithmetic/domain:** `RATIO_SYNTAX_VALID`,
  `COUNT_INTEGER_VALID`, `VALUE_NON_NEGATIVE`, `LANDED_LE_ATTEMPTED`,
  `PERCENTAGE_IN_RANGE`, `PERCENTAGE_PARSEABLE`,
  `PERCENTAGE_MATCHES_COUNTS`, `ZERO_DENOMINATOR_PERCENTAGE`,
  `FIGHT_TOTAL_METRIC_PRESENT`, `SIG_STR_TARGET_RECONCILIATION`,
  `SIG_STR_POSITION_RECONCILIATION`.
- **Round-set validation:** `ROUND_FIGHT_ID_REQUIRED`,
  `ROUND_ROW_FIGHT_ID_MATCH`, `ROUND_TABLE_MISSING`, `ROUND_ROW_MALFORMED`,
  `ROUND_NUMBER_VALID`, `ROUND_KEY_UNIQUE`, `ROUND_SEQUENCE_COMPLETE`,
  `ROUND_REQUIRED_FIELDS`, `ROUND_COUNT_VALID`, `ROUND_PAIR_PARSE`,
  `ROUND_PAIR_RANGE`, `ROUND_CONTROL_TIME_VALID`,
  `ROUND_PERCENTAGE_VALID`, `ROUND_SIG_STR_DECOMPOSITION`,
  `ROUND_FINISH_WITHIN_SCHEDULE`, `ROUND_DECISION_FINISH_ROUND`,
  `ROUND_STRUCTURE_VALID`, `ROUND_VALUE_VALID`.
- **Cross-grain reconciliation/metadata:** `ROUND_TOTAL_RECONCILIATION`,
  `FIGHT_TOTAL_METRIC_VALID`, `FIGHT_TOTAL_IDENTITY_MATCH`,
  `FIGHT_IDENTITY_TRUSTED`, `ROUND_RECONCILIATION_STATUS_VALID`,
  `ROUND_SET_INCOMPLETE`, `ROUND_SET_INVALID`,
  `ROUND_RECONCILIATION_NOT_CHECKED`, `FINISH_ROUND_PRESENT`,
  `FINISH_ROUND_VALID`, `SCHEDULED_ROUNDS_AVAILABLE`, `ROUND_WITHIN_SCHEDULE`,
  `ELAPSED_TIME_PRESENT`, `ELAPSED_TIME_VALID`,
  `ELAPSED_TIME_WITHIN_ROUND`, `DECISION_FINISH_ROUND`, `CONTROL_TIME_VALID`,
  `CONTROL_TIME_WITHIN_DURATION`.
- **OCR observations and scorecard attachment:** `OCR_PARSE_COMPLETED`,
  `OCR_RED_NAME_REQUIRED`, `OCR_BLUE_NAME_REQUIRED`, `OCR_DATE_REQUIRED`,
  `OCR_DATE_VALID`, `OCR_RED_JUDGE_TOTALS_REQUIRED`,
  `OCR_BLUE_JUDGE_TOTALS_REQUIRED`, `OCR_JUDGE_COUNT_EQUAL`,
  `OCR_JUDGE_SCORES_PARSEABLE`, `OCR_JUDGE_SCORES_IN_RANGE`,
  `OCR_TOKEN_CONFIDENCE`, `SCORECARD_OCR_STRUCTURE`,
  `SCORECARD_JUDGE_TOTALS_VALID`, `SCORECARD_MATCH_UNIQUE`,
  `SCORECARD_MATCH_MISMATCH`, `SCORECARD_OCR_CONFIDENCE`.
- **Release accounting:** `QUALITY_ACCOUNTING_RECONCILES`.

Examples of warning-level codes whose failures keep usable rows visible:
`IDENTITY_LEGACY_FALLBACK`, `ROUND_TABLE_MISSING`, `FIGHT_TOTAL_METRIC_PRESENT`,
`METHOD_PRESENT`, and the round-set status markers `ROUND_SET_INCOMPLETE`,
`ROUND_SET_INVALID`, `ROUND_RECONCILIATION_NOT_CHECKED`. Hard-failure codes
quarantine the affected grain and appear in `quarantine.csv`.

## OCR benchmark data dictionary

Fixture directory `data/scorecards/benchmark/v1/`:

- `manifest.json`: benchmark/parser/fixture versions, fields, sampling method
  and stratification keys (`layout_version`, `year`, `score_pattern`),
  adjudication method, confidence-interval method (`wilson_score`, 0.95), and
  limitations/strata with frame and sample counts.
- `observations.csv`: frozen OCR values for the fields
  `red_fighter_name`, `blue_fighter_name`, `event_date`,
  `red_fighter_total_pts`, `blue_fighter_total_pts` plus image/layout/year/
  pattern metadata and confidence bounds. Confidence bounds are provenance only.
- `adjudications.csv`: manually reviewed labels for every observed record.
- `report.json`: deterministic agreement output with overall and per-field
  agreement (`correct`, `total`, `rate`, `ci_95.lower`, `ci_95.upper`),
  whole-record agreement, strata breakdowns, disagreements, sample counts,
  confidence policy, and limitations.

Rates are empirical for the stratified quota sample only. They are not a
universal guarantee for future images, layouts, or parser versions, and OCR
confidence is never treated as correctness evidence or an auto-correction
trigger.
