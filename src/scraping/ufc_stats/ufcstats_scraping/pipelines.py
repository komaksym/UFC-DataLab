# Define your item pipelines here
#
# Don't forget to add your pipeline to the ITEM_PIPELINES setting
# See: https://docs.scrapy.org/en/latest/topics/item-pipeline.html


# useful for handling different item types with a single interface
import json
import logging
import re
from typing import Any, Dict, List

from itemadapter import ItemAdapter

from .items import RoundData


logger = logging.getLogger(__name__)

MISSING_IDENTIFIERS = {"", "-", "--", "---", "none", "nan", "null", "<na>"}


def _is_valid_identifier(value: object) -> bool:
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    return text.lower() not in MISSING_IDENTIFIERS


def _check_record(code: str, result: str, severity: str, detail: str = "") -> Dict[str, str]:
    return {"code": code, "result": result, "severity": severity, "detail": detail}


def _merge_check_payload(existing_payload: object, new_checks: List[Dict[str, str]]) -> str:
    existing: List[Dict[str, str]] = []
    if isinstance(existing_payload, str) and existing_payload.strip() not in {"", "-", "--", "---"}:
        try:
            parsed = json.loads(existing_payload)
            if isinstance(parsed, list):
                existing = [item for item in parsed if isinstance(item, dict) and "code" in item]
        except json.JSONDecodeError:
            existing = []
    replaced_codes = {item["code"] for item in new_checks}
    merged = [item for item in existing if item.get("code") not in replaced_codes]
    merged.extend(new_checks)
    return json.dumps(merged, sort_keys=True, separators=(",", ":"))


class StatsPipeline:
    """Pipeline for processing and cleaning UFC fight data."""

    RESULT_ALIASES = {
        "W": "W",
        "WIN": "W",
        "L": "L",
        "LOSS": "L",
        "D": "D",
        "DRAW": "D",
        "NC": "NC",
        "N/C": "NC",
        "NO CONTEST": "NC",
        "NO-CONTEST": "NC",
    }

    def __init__(self):
        self.items_processed = 0
        self.errors = 0

    def process_item(self, item, spider: Any) -> Any:
        """Process and clean scraped UFC fight data."""

        if isinstance(item, RoundData):
            return self.process_round_item(item)

        try:
            adapter = ItemAdapter(item)
            self.clean_text_fields(adapter)
            self.normalize_results(adapter)
            self.process_fight_outcome(adapter)

            # Check if the critical data is parsed
            if not self.validate_data(adapter):
                raise ValueError(f"Critical data is missing: {adapter}")

            self.process_nicknames(adapter)
            self.process_bonus(adapter)
            self.convert_percentages(adapter)
            self.apply_identity_contract(adapter)

            self.items_processed += 1

            return item

        except Exception as e:
            self.errors += 1
            logger.error(f"Error processing item: {str(e)}")
            raise

    def process_round_item(self, item: RoundData) -> RoundData:
        """Clean raw per-round text without certifying, clipping, or repairing values."""

        try:
            adapter = ItemAdapter(item)
            self.clean_text_fields(adapter)
            self.apply_provenance_defaults(adapter)
            self.items_processed += 1
            return item
        except Exception as e:
            self.errors += 1
            logger.error(f"Error processing round item: {str(e)}")
            raise

    def apply_provenance_defaults(self, adapter: ItemAdapter) -> None:
        if adapter.get("red_corner") in {None, "", "-"}:
            adapter["red_corner"] = "red"
        if adapter.get("blue_corner") in {None, "", "-"}:
            adapter["blue_corner"] = "blue"
        if adapter.get("source_provider") in {None, "", "-"}:
            adapter["source_provider"] = "ufcstats"

    def validate_data(self, adapter: ItemAdapter) -> bool:
        """Validate critical data fields."""

        required_fields = [
            "red_fighter_name",
            "blue_fighter_name",
            "event_name",
            "event_date",
            "fight_outcome",
        ]
        for field in required_fields:
            if adapter.get(field) == "-":
                return False

        return True

    def apply_identity_contract(self, adapter: ItemAdapter) -> None:
        """Attach stable source identity/quality state to a freshly scraped item.

        Newly scraped rows without a valid ``fight_id`` are hard identity
        failures: they stay in the raw/quarantine layer as ``quarantined`` and
        never receive ``legacy_fallback`` (reserved for pre-ID historical rows).
        """

        self.apply_provenance_defaults(adapter)

        fight_id = adapter.get("fight_id", "-")
        checks: List[Dict[str, str]] = []
        if _is_valid_identifier(fight_id):
            identity_status = "stable"
            record_state = "valid"
            checks.append(_check_record("FIGHT_ID_REQUIRED", "pass", "hard"))
        else:
            identity_status = "invalid"
            record_state = "quarantined"
            checks.append(
                _check_record(
                    "FIGHT_ID_REQUIRED",
                    "fail",
                    "hard",
                    "missing or invalid UFCStats fight_id",
                )
            )

        red_id = adapter.get("red_fighter_id", "-")
        blue_id = adapter.get("blue_fighter_id", "-")
        if _is_valid_identifier(red_id) and _is_valid_identifier(blue_id):
            if str(red_id).strip() == str(blue_id).strip():
                identity_status = "invalid"
                record_state = "quarantined"
                checks.append(
                    _check_record(
                        "FIGHTER_IDS_DISTINCT",
                        "fail",
                        "hard",
                        "red and blue fighter IDs are identical",
                    )
                )
            else:
                checks.append(_check_record("FIGHTER_IDS_DISTINCT", "pass", "hard"))

        adapter["identity_status"] = identity_status
        adapter["record_state"] = record_state
        adapter["check_results"] = _merge_check_payload(adapter.get("check_results"), checks)

    def clean_text_fields(self, adapter: ItemAdapter) -> None:
        """Clean and normalize text fields."""

        for fieldname in adapter.field_names():
            value = adapter.get(fieldname, "-")
            if value is None:
                adapter[fieldname] = "-"
                continue
            if isinstance(value, list):
                # Join lists and clean whitespace
                value = " ".join(value)
                value = " ".join(value.replace("\n", "").split())
            else:
                try:
                    value = str(value).strip()
                except Exception as e:
                    logger.error("Error stripping field %s: %s", fieldname, str(e))
                    raise
            adapter[fieldname] = value

    def process_nicknames(self, adapter: ItemAdapter) -> None:
        """Clean fighter nicknames."""

        for nickname in ["red_fighter_nickname", "blue_fighter_nickname"]:
            if adapter.get(nickname):
                adapter[nickname] = re.sub(r'["\\]', "", adapter.get(nickname) or "")

    def process_bonus(self, adapter: ItemAdapter) -> None:
        """Extract bonus type from image source or a normalized token."""

        bonus = adapter.get("bonus")
        if bonus and bonus != "-":
            filename = str(bonus).replace("\\", "/").rsplit("/", 1)[-1]
            bonus_type = filename.split(".", 1)[0].strip()
            if bonus_type:
                adapter["bonus"] = bonus_type
            else:
                logger.warning(f"Could not extract bonus type from: {bonus}")
                adapter["bonus"] = "-"

    def convert_percentages(self, adapter: ItemAdapter) -> None:
        """Convert percentage strings to numeric values."""

        percentage_fields = [field for field in adapter.field_names() if field.endswith("_pct")]
        for field in percentage_fields:
            value = adapter.get(field, "-")
            if value != "-":
                if value in {"--", "---", ""}:
                    continue
                try:
                    adapter[field] = str(float(value.replace("%", "")))
                except ValueError:
                    logger.warning(f"Invalid percentage value in {field}: {value}")

    def normalize_results(self, adapter: ItemAdapter) -> None:
        """Normalize source result markers into a small canonical set."""

        for field in ("red_fighter_result", "blue_fighter_result"):
            value = adapter.get(field, "-")
            if value == "-":
                continue

            normalized_value = self.RESULT_ALIASES.get(str(value).upper())
            if normalized_value is None:
                raise ValueError(f"Unsupported result marker for {field}: {value}")

            adapter[field] = normalized_value

    def process_fight_outcome(self, adapter: ItemAdapter) -> None:
        """Derive a fight-level outcome from the normalized red/blue result markers."""

        red_result = adapter.get("red_fighter_result", "-")
        blue_result = adapter.get("blue_fighter_result", "-")

        if red_result == "W" and blue_result == "L":
            adapter["fight_outcome"] = "red_win"
            return

        if red_result == "L" and blue_result == "W":
            adapter["fight_outcome"] = "blue_win"
            return

        if red_result == "D" and blue_result == "D":
            adapter["fight_outcome"] = "draw"
            return

        if red_result == "NC" and blue_result == "NC":
            adapter["fight_outcome"] = "no_contest"
            return

        raise ValueError(f"Unsupported fight outcome combination: {red_result}/{blue_result}")
