# 🥊 UFC Data Lab – Comprehensive UFC Fights Dataset & Analysis  
UFC is the **largest MMA promotion** in the world, it is in the top 5-10 sports promotions in the US, and **growing**! It **outgrew** such leagues as the NBA, F1, Champions League, NHL, NFL, MLB, and others in terms of relative pct growth over the last 7 years. 

<p align="center">
  <img src="images/leaguesgrowth.jpg" alt="UFC Data Analysis Preview">
</p>

---
This repository is a complete **UFC fights dataset** project containing every single **UFC fight**, **fighter stats**, and official **fight scorecards**.  

Data was scraped, **OCR-parsed** from scorecard images (using [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)), cleaned, and preprocessed for analysis. Finally, the data was explored through **EDA-driven storytelling** and summarized in a **presentation of key findings**.  

<p align="center">
  <img src="images/preview.png" alt="UFC Data Analysis Preview">
</p>


## 📊 Project Outcomes  
By the end of this project, the following were achieved:  
✔️ UFC fight stats scraped  
✔️ UFC scorecards scraped  
✔️ Scorecards OCR-parsed  
✔️ Dataset cleaned & preprocessed  
✔️ Final dataset organized for analysis  
✔️ EDA questions posed & answered  
✔️ Results presented in a clear report  

## 🔄 Dataset Updates
The datasets are updated every 3 months to include the latest UFC events.

## 📁 Dataset Outputs

All processed outputs are regenerated through one release-validation boundary.
See [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) for columns, check codes,
state semantics, and artifact schemas.

| Artifact | Path | Meaning |
| --- | --- | --- |
| Raw fight totals | `data/stats/stats_raw.csv` | Scraped all-bouts UFCStats observations before domain filtering. `round` is the source-reported finish round, not a per-round stat. |
| Raw per-round observations | `data/stats/stats_rounds_raw.csv` (optional) | Raw observed per-round tables keyed by stable `fight_id` and `round_number`. If absent, round coverage is reported as `unavailable`; nothing is fabricated. |
| Raw scorecards | `data/scorecards/OCR_parsed_scorecards/SCORECARDS.csv` | OCR-transcribed scorecard observations before attachment quality filtering. |
| Trusted all-bouts fight totals | `data/stats/stats_processed_all_bouts.csv` | Reconciled `valid` and `warning` fight totals only; preserves all four outcomes, identity/provenance columns, `record_state`, `check_results`, and `round_reconciliation_status`. |
| Decisive-only dataset | `data/stats/stats_processed.csv` | Winner/loser delta view filtered from trusted all-bouts to `red_win`/`blue_win` only. No second validation policy; stable fight, event, and corner IDs are carried for stable rows. |
| Certified per-round dataset | `data/stats/stats_per_round.csv` | One row per certified observed round, only from complete sets with status `reconciled` or `reconciled_with_not_checked`. Partial, invalid, and mismatched sets publish no rows here. |
| Merged scorecards | `data/merged_stats_n_scorecards/merged_stats_n_scorecards.csv` | Starts from trusted fight totals and adds explicit scorecard attachment, match, orientation, quality, and provenance state. Fights without accepted scorecards stay visible. |
| Raw evidence snapshots | `data/quality/raw_fight_totals.csv`, `data/quality/raw_rounds.csv`, `data/quality/raw_scorecards.csv` | Byte-preserved copies (or header-only schema for absent rounds) of source observations used by the release. |
| Unified quarantine | `data/quality/quarantine.csv` | Hard-failed fight totals, whole round sets, and scorecard attachments with grain key, source provenance, check code, severity, result, propagation target, detail, and observed values. |
| Quality summary | `data/quality/quality_summary.json` | Machine-readable reconciliation of raw/trusted/valid/warning/quarantined counts, ID and round coverage, scorecard states, failures by code, OCR benchmark metrics, and release accounting checks. |
| OCR benchmark report | `data/scorecards/benchmark/v1/report.json` | Deterministic field- and whole-record agreement report with empirical 95% Wilson intervals and the OCR confidence policy. |

## 🔐 Identity, validation, and reconciliation contract

### Stable identifiers and legacy fallback

UFCStats source identifiers are the primary identity: `fight_id`, `event_id`,
`red_fighter_id`, and `blue_fighter_id`, with source URLs and red/blue corner
orientation retained as provenance. Source IDs come from scraped UFCStats links,
not name/date matching. New rows without a valid `fight_id` are hard failures
(`record_state=quarantined`). A genuinely pre-ID historical frame may use the
documented legacy composite key (`red_fighter_name`, `blue_fighter_name`,
`event_date`, `event_name`, `method`, `round`, `time`): it carries
`identity_status=legacy_fallback` and `record_state=warning`, and it is never
treated as a stable identifier. Round sets and scorecard matches require stable
identifiers.

### Fight totals versus per-round data

`stats_processed_all_bouts.csv` is bout-level totals. Its `round` column is the
source-reported finish round, not a round-level statistic. `stats_per_round.csv`
contains only certified per-round rows and has normalized landed/attempted
pairs, recomputed percentages, integer control seconds, target/position
strike breakdowns, and explicit quality columns.

Round-set decisions are made for one complete `fight_id` set, not row by row:

| `round_reconciliation_status` | Meaning | Fight-total output | Certified per-round output |
| --- | --- | --- | --- |
| `reconciled` | Complete expected `1..F` sequence and all applicable checks pass | Kept | Entire set kept |
| `reconciled_with_not_checked` | Usable with no hard contradiction, but a check could not be evaluated (for example schedule metadata unavailable) | Kept with warning | Entire set kept with warning |
| `unavailable` | No per-round source table available | Kept with warning; `ROUND_TABLE_MISSING` | No rows |
| `incomplete` | Missing expected round in `1..F` | Kept with warning | No rows |
| `invalid` | Malformed/impossible round value, conflicting duplicate `(fight_id, round_number)`, or invalid round set | Kept with warning unless a shared identity/total failure also applies | No rows |
| `mismatch` | Exact additive or decomposition contradiction between round sums and fight totals | Quarantined | No rows; entire set quarantined |

Key propagation rules: incompleteness stays local; contradiction is symmetric.
A hard identity/outcome failure propagates to dependent round sets and derived
records. An exact round-to-total contradiction quarantines both the fight total
and the whole round set. A scorecard mismatch, malformed OCR record, or
non-unique match quarantines only that scorecard attachment and never removes
UFCStats statistics. Warning totals and warnings remain in the trusted outputs;
quarantined records leave analytical outputs and stay reviewable in
`quarantine.csv` and the raw snapshots.

### States, checks, and quarantine semantics

Every check has a stable code and severity (`hard` or `warning`) from
`src/data_processing/fidelity_contract.py`. `check_results` is deterministic JSON
containing `code`, `result`, `severity`, `detail`, plus `reason` for
`not_checked` results.

- `record_state=valid`: usable, no hard failures and no material warning flags.
- `record_state=warning`: usable at that grain, with a warning-level failure or
  material `not_checked` check (for example `IDENTITY_LEGACY_FALLBACK` or
  `ROUND_TABLE_MISSING`). Warning rows stay in trusted outputs.
- `record_state=quarantined`: a hard failure exists or propagated to that grain.
  The record is excluded from trusted analytical outputs but preserved in raw
  evidence and the unified quarantine artifact.

`not_checked` is a check result, never a record state. It always carries
`reason=not_applicable` or `reason=evidence_unavailable`. Qualified
`quarantine.csv` rows include `record_type`, `record_key`, source provenance,
`check_code`, `severity`, `check_result`, `propagation_target`, `detail`, and
`observed` JSON. For a rejected round set, `observed` preserves every observed
round, not only the triggering row.

### Scorecards, OCR limitations, and benchmark results

Scorecards are OCR observations, not ground truth. Matching requires normalized
fighter names plus event date to identify exactly one stable trusted fight;
reversed orientation is explicit and reoriented to the fight's red/blue corners,
while unmatched/ambiguous/malformed/low-confidence/mismatched scorecards are
quarantined with review context (`source_image`, `source_url`,
`parser_version`, `ocr_confidence`, raw OCR values). OCR confidence is
provenance only: it is never accuracy evidence, never used for auto-correction,
and never enters agreement rates. Missing/extra judge totals are never padded,
truncated, or guessed.

The frozen benchmark under `data/scorecards/benchmark/v1/` uses manually
adjudicated, stratified quota samples (16 records, 80 field observations, 12
strata; 2,147 image-backed rows in the quota frame). It reports empirical
agreement with two-sided 95% Wilson score intervals, not a universal OCR error
bound. Confidence intervals depend only on agreement and sample size.

| Benchmark metric | Agreement | 95% Wilson CI |
| --- | --- | --- |
| Overall field agreement | 76/80 = 95.00% | 87.84%–98.04% |
| Whole-record agreement | 13/16 = 81.25% | 56.99%–93.41% |
| `red_fighter_name` | 15/16 = 93.75% | 71.67%–98.89% |
| `blue_fighter_name` | 16/16 = 100.00% | 80.64%–100.00% |
| `event_date` | 13/16 = 81.25% | 56.99%–93.41% |
| `red_fighter_total_pts` | 16/16 = 100.00% | 80.64%–100.00% |
| `blue_fighter_total_pts` | 16/16 = 100.00% | 80.64%–100.00% |

These rates describe only the sampled benchmark records and frozen parser
version. They are wide, quota-based, and not a probability-weighted census of
future images; see `report.json` for the full sampling, adjudication, and
limitations metadata.

## 📊 Data-quality snapshot (tracked release)

The tracked repository release was regenerated offline from the tracked source
inputs (no live scrape) and passes all 27 accounting checks in
`data/quality/quality_summary.json`.

- **Source coverage:** 11/03/1994 through 27/06/2026; 774 distinct event dates,
  8,737 raw fight-total observations, 8,735 trusted all-bouts rows, 8,579
  decisive-only rows.
- **Identity:** all 8,737 tracked raw rows are pre-ID `legacy_fallback` rows
  (`stable=0`, `invalid=0`); 8,735 are trusted with `record_state=warning`
  (`valid=0`), and 2 are quarantined for hard `PERCENTAGE_MATCHES_COUNTS` source
  percentage mismatches. No stable IDs exist in the tracked file yet; live
  refresh is the separate step that populates them.
- **Outcomes preserved:** trusted rows include 5,496 red wins, 3,083 blue wins,
  65 draws, and 91 no contests.
- **Per-round coverage:** `data/stats/stats_rounds_raw.csv` is not tracked, so
  all 8,737 fights are `unavailable` with `ROUND_TABLE_MISSING` warning and
  `stats_per_round.csv` contains 0 certified rows. No rounds were fabricated.
- **Scorecards:** 2,251 raw OCR observations; 0 attached, 2,251 quarantined
  (all unmatched because tracked fight totals lack stable IDs; 533 also fail
  judge-total parsing). Merged output keeps all 8,735 trusted fights with
  explicit `absent` scorecard state.
- **Quarantine accounting:** 2,786 entries total: 2 `fight_total`, 0 `round_set`,
  and 2,784 `scorecard_attachment` check entries across 2,251 distinct
  scorecards. Warning failures include `IDENTITY_LEGACY_FALLBACK` (8,737),
  `ROUND_TABLE_MISSING` (8,737), `FIGHT_TOTAL_METRIC_PRESENT` (181), and
  `DECISION_FINISH_ROUND` (22).
- **OCR benchmark:** 16 adjudicated records; 76/80 fields and 13/16 records
  agree with the empirical CIs shown above. This is a small review sample, not
  an accuracy guarantee.

The tracked snapshot documents an honest limitation: it contains pre-ID legacy
rows and no per-round source, so zero rounds and zero scorecards are certified
until the separate live refresh supplies stable IDs and raw per-round
observations. The artifacts and accounting are fully wired for that refresh.


## 🔑 Features  
- 📥 **Scraping UFC Stats & Scorecards** – automated collection of official data  
- 🔍 **OCR Processing** – extracting structured data from official scorecard images  
- 🧹 **Data Cleaning & Preprocessing** – ready-to-use datasets for research & analysis  
- 📂 **Organized Dataset Storage** – structured for smooth EDA workflows  
- 📈 **Exploratory Data Analysis (EDA)** – insights into UFC fights, fighters, and outcomes  
- 🎤 **Presentation of Findings** – data-driven stories and visualizations  


## 📡 Data Sources  
- [UFC Official Fight Statistics](http://ufcstats.com/)  
- [UFC Official Scorecards](https://www.ufc.com/scorecards/)  


## ⚙️ Installation  
Clone the repo and set up the environment:  

```bash
# 1. Clone repository
git clone https://github.com/komaksym/UFC-DataLab.git

# 2. Verify conda installation
conda --version

# 3. Create virtual environment from config
conda env create -f environment.yml

# 4. Activate the environment
conda activate paddle_env
```

## 🔁 Dataset Regeneration

The release pipeline is deterministic, offline, and reuses the shared
validation/reconciliation, scorecard-attachment, and OCR benchmark modules.
It validates accounting before writing and re-validates the written
`quality_summary.json`; any accounting mismatch raises
`QualityAccountingError` and fails the release.

```bash
# Reproducible release regeneration from tracked inputs (no network needed)
python -m src.data_processing.release_pipeline

# Compatibility wrapper (delegates to the same release entry point)
python -m src.data_processing.stats_processing

# Release validation
python -m pytest -q
ruff check src tests --exclude '*.ipynb'
mypy src/data_processing/release_pipeline.py src/data_processing/stats_processing.py tests/data_processing/test_release_pipeline.py
```

Inputs are `data/stats/stats_raw.csv`, optional per-round observations at
`data/stats/stats_rounds_raw.csv` (one raw row per observed round with the
`ROUND_SOURCE_COLUMNS` schema), `data/external_data/raw_fighter_details.csv`,
`data/scorecards/OCR_parsed_scorecards/SCORECARDS.csv` (lowercase
`scorecards.csv` is also accepted on case-sensitive filesystems), and the frozen
OCR benchmark fixtures under `data/scorecards/benchmark/v1/`. To run against a
fixture workspace, call `regenerate_release(DatasetPaths(project_root=...))` or
pass `--project-root`.

Live refreshes are a separate, explicit maintainer step; normal tests and the
offline release do not perform network or model inference. The existing scraper
command remains available for that separate raw refresh:

```bash
# Optional live raw refresh (not part of the offline release/test loop)
cd src/scraping/ufc_stats
python3 -m scrapy crawl stats_spider -O ../../../../tmp/ufc_stats_refresh.csv
```

## 📂 Directory Structure  

```bash
UFC-DataLab/
├── data/                     
│   ├── external_data/         # External reference datasets
│   ├── merged_stats_n_scorecards/   # Final merged dataset with scorecard states
│   ├── quality/               # Raw snapshots, unified quarantine, quality summary
│   ├── scorecards/            # Raw + OCR-processed scorecards and benchmark fixtures
│   ├── src/                   # Data-related scripts & notebooks
│   └── stats/                 # Raw, decisive-only, all-bouts, and certified per-round stats
├── docs/                      # Data dictionary and schema documentation
├── src/                       
│   ├── EDA/                   # Exploratory Data Analysis notebooks
│   ├── data_processing/       # Release pipeline, validation, reconciliation, attachment
│   ├── scorecard_OCR/         # OCR parsing, observations, and benchmark evaluation
│   └── scraping/              # Web scraping spiders
│
└── tests/                     
    ├── OCR_parsing/           # OCR and benchmark unit tests
    ├── data_processing/       # Validation/reconciliation and release smoke tests
    └── scrapers/              # Scraper unit tests
```

## 🤝 Contributing  

Contributions are welcome!  

- Open an **Issue** to report bugs or request features  
- Submit a **Pull Request (PR)** for improvements  


## ⭐ Why This Project Matters  

This project provides one of the **most complete UFC datasets** available — combining official fight stats with **OCR-parsed scorecards**. It opens the door for:  

- Sports analytics & machine learning models  
- UFC win prediction research  
- Fighter performance tracking  
- Data storytelling around MMA  

👉 If you find this project useful, don’t forget to **⭐ star this repository** to support its growth!  
