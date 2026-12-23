from pathlib import Path
from typing import Any, Dict, List, Optional

from scrapy.http import HtmlResponse, Request

from src.scraping.ufc_stats.ufcstats_scraping.items import FightData, RoundData
from src.scraping.ufc_stats.ufcstats_scraping.pipelines import StatsPipeline
from src.scraping.ufc_stats.ufcstats_scraping.spiders.stats_spider import StatsSpider


class TestStatsRoundObservations:
    """HTML-adapter tests for raw per-round UFCStats observations."""

    def setup_method(self) -> None:
        self.spider = StatsSpider()
        base = Path(__file__).parents[0] / "mock_pages"
        self.paths: Dict[str, Path] = {
            "fight": base / "mock_fight_page/fight_page.html",
            "early": base / "mock_fight_page/early_finish_rounds_page.html",
            "missing": base / "mock_fight_page/missing_round_tables_page.html",
            "malformed": base / "mock_fight_page/malformed_round_values_page.html",
            "partial": base / "mock_fight_page/partial_round_tables_page.html",
            "event": base / "mock_event_page/single_event_page.html",
        }
        self.event_meta: Dict[str, Any] = {
            "event_data": {
                "name": "\n              UFC 309: Jones vs. Miocic\n            ",
                "date": ["\n      ", "\n      November 16, 2024\n    "],
                "location": ["\n      ", "\n\n      New York City, New York, USA\n    "],
                "event_id": "daff32bc96d1eabf",
                "event_url": "http://ufcstats.com/event-details/daff32bc96d1eabf",
            }
        }

    def _response(
        self,
        path: Path,
        *,
        meta: Optional[Dict[str, Any]] = None,
        url: Optional[str] = None,
    ) -> HtmlResponse:
        if url is None:
            url = f"file://{path}"
        request = Request(url=url, meta=meta or {})
        return HtmlResponse(
            url=url,
            request=request,
            body=path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    def _fight_context(self, *, finish_round: str = "3") -> FightData:
        item = FightData()
        item["fight_id"] = "f1e2d3c4b5a69788"
        item["event_id"] = "daff32bc96d1eabf"
        item["red_fighter_id"] = "07f72a2a7591b409"
        item["blue_fighter_id"] = "d28dee5c705991df"
        item["red_fighter_name"] = "Red Corner"
        item["blue_fighter_name"] = "Blue Corner"
        item["fight_url"] = "http://ufcstats.com/fight-details/f1e2d3c4b5a69788"
        item["event_url"] = "http://ufcstats.com/event-details/daff32bc96d1eabf"
        item["red_fighter_url"] = "http://ufcstats.com/fighter-details/07f72a2a7591b409"
        item["blue_fighter_url"] = "http://ufcstats.com/fighter-details/d28dee5c705991df"
        item["event_name"] = "UFC 309: Jones vs. Miocic"
        item["event_date"] = "November 16, 2024"
        item["red_corner"] = "red"
        item["blue_corner"] = "blue"
        item["source_provider"] = "ufcstats"
        item["round"] = finish_round
        return item

    @staticmethod
    def _text(item: RoundData, field: str) -> str:
        value = item.get(field)
        return "" if value is None else str(value).strip()

    def test_parse_fight_with_rounds_emits_separate_streams_and_full_multi_round_data(self) -> None:
        response = self._response(
            self.paths["fight"],
            meta=self.event_meta,
            url="http://ufcstats.com/fight-details/abc123def4567890",
        )

        items = list(self.spider.parse_fight_with_rounds(response))
        fights = [item for item in items if isinstance(item, FightData)]
        rounds = [item for item in items if isinstance(item, RoundData)]

        assert len(fights) == 1
        assert len(rounds) == 3
        assert [self._text(item, "round_number") for item in rounds] == ["1", "2", "3"]
        assert [self._text(item, "round_label") for item in rounds] == [
            "Round 1",
            "Round 2",
            "Round 3",
        ]
        assert all(self._text(item, "round_table_status") == "present" for item in rounds)

        fight = fights[0]
        assert self._text(fight, "round") == "3"
        assert fight["fight_id"] == "abc123def4567890"
        assert fight["event_id"] == "daff32bc96d1eabf"
        assert fight["red_fighter_id"] == "07f72a2a7591b409"
        assert fight["blue_fighter_id"] == "d28dee5c705991df"

        for round_item in rounds:
            assert round_item["fight_id"] == "abc123def4567890"
            assert round_item["event_id"] == "daff32bc96d1eabf"
            assert round_item["red_fighter_id"] == "07f72a2a7591b409"
            assert round_item["blue_fighter_id"] == "d28dee5c705991df"
            assert round_item["red_fighter_name"].strip() == "Jon Jones"
            assert round_item["blue_fighter_name"].strip() == "Stipe Miocic"
            assert round_item["fight_url"] == "http://ufcstats.com/fight-details/abc123def4567890"
            assert round_item["event_url"] == "http://ufcstats.com/event-details/daff32bc96d1eabf"
            assert (
                round_item["red_fighter_url"]
                == "http://ufcstats.com/fighter-details/07f72a2a7591b409"
            )
            assert (
                round_item["blue_fighter_url"]
                == "http://ufcstats.com/fighter-details/d28dee5c705991df"
            )
            assert round_item["red_corner"] == "red"
            assert round_item["blue_corner"] == "blue"
            assert round_item["source_provider"] == "ufcstats"

        round1 = rounds[0]
        assert self._text(round1, "red_fighter_KD") == "0"
        assert self._text(round1, "blue_fighter_KD") == "0"
        assert self._text(round1, "red_fighter_sig_str") == "42 of 48"
        assert self._text(round1, "blue_fighter_sig_str") == "6 of 13"
        assert self._text(round1, "red_fighter_sig_str_pct") == "87%"
        assert self._text(round1, "blue_fighter_sig_str_pct") == "46%"
        assert self._text(round1, "red_fighter_total_str") == "49 of 56"
        assert self._text(round1, "blue_fighter_total_str") == "11 of 18"
        assert self._text(round1, "red_fighter_TD") == "1 of 1"
        assert self._text(round1, "blue_fighter_TD") == "0 of 0"
        assert self._text(round1, "red_fighter_TD_pct") == "100%"
        assert self._text(round1, "blue_fighter_TD_pct") == "---"
        assert self._text(round1, "red_fighter_sub_att") == "0"
        assert self._text(round1, "blue_fighter_sub_att") == "0"
        assert self._text(round1, "red_fighter_rev") == "0"
        assert self._text(round1, "blue_fighter_rev") == "0"
        assert self._text(round1, "red_fighter_ctrl") == "3:37"
        assert self._text(round1, "blue_fighter_ctrl") == "0:00"
        assert self._text(round1, "red_fighter_sig_str_head") == "36 of 42"
        assert self._text(round1, "blue_fighter_sig_str_head") == "3 of 10"
        assert self._text(round1, "red_fighter_sig_str_body") == "4 of 4"
        assert self._text(round1, "blue_fighter_sig_str_body") == "1 of 1"
        assert self._text(round1, "red_fighter_sig_str_leg") == "2 of 2"
        assert self._text(round1, "blue_fighter_sig_str_leg") == "2 of 2"
        assert self._text(round1, "red_fighter_sig_str_distance") == "5 of 6"
        assert self._text(round1, "blue_fighter_sig_str_distance") == "5 of 12"
        assert self._text(round1, "red_fighter_sig_str_clinch") == "0 of 0"
        assert self._text(round1, "blue_fighter_sig_str_clinch") == "0 of 0"
        assert self._text(round1, "red_fighter_sig_str_ground") == "37 of 42"
        assert self._text(round1, "blue_fighter_sig_str_ground") == "1 of 1"

        round2 = rounds[1]
        assert self._text(round2, "red_fighter_sig_str") == "20 of 28"
        assert self._text(round2, "blue_fighter_sig_str") == "16 of 37"
        assert self._text(round2, "red_fighter_sig_str_head") == "9 of 16"
        assert self._text(round2, "blue_fighter_sig_str_ground") == "0 of 0"
        assert self._text(round2, "red_fighter_TD_pct") == "---"
        assert self._text(round2, "blue_fighter_TD_pct") == "---"

        round3 = rounds[2]
        assert self._text(round3, "red_fighter_KD") == "1"
        assert self._text(round3, "blue_fighter_KD") == "0"
        assert self._text(round3, "red_fighter_sig_str") == "34 of 43"
        assert self._text(round3, "blue_fighter_sig_str") == "15 of 39"
        assert self._text(round3, "red_fighter_ctrl") == "0:14"
        assert self._text(round3, "blue_fighter_ctrl") == "0:00"
        assert self._text(round3, "red_fighter_sig_str_clinch") == "1 of 2"
        assert self._text(round3, "blue_fighter_sig_str_clinch") == "4 of 5"
        assert self._text(round3, "red_fighter_sig_str_ground") == "3 of 4"
        assert self._text(round3, "blue_fighter_sig_str_ground") == "0 of 0"

    def test_parse_event_follows_parse_fight_with_rounds_callback(self) -> None:
        requests: List[Request] = list(
            self.spider.parse_event(
                self._response(
                    self.paths["event"],
                    url="http://ufcstats.com/event-details/daff32bc96d1eabf",
                )
            )
        )
        assert requests
        assert all(request.callback == self.spider.parse_fight_with_rounds for request in requests)

    def test_early_finish_emits_only_observed_round_and_preserves_finish_round(self) -> None:
        response = self._response(self.paths["early"])
        fight = self._fight_context(finish_round="1")

        rounds = self.spider.extract_round_observations(response, fight)

        assert len(rounds) == 1
        assert self._text(rounds[0], "round_number") == "1"
        assert self._text(rounds[0], "round_label") == "Round 1"
        assert self._text(rounds[0], "round_table_status") == "present"
        assert self._text(rounds[0], "red_fighter_sig_str") == "42 of 48"
        assert self._text(rounds[0], "blue_fighter_sig_str") == "6 of 13"
        assert self._text(rounds[0], "red_fighter_sig_str_ground") == "37 of 42"
        assert self._text(rounds[0], "blue_fighter_sig_str_ground") == "1 of 1"
        assert fight["round"] == "1"
        assert [self._text(item, "round_number") for item in rounds] == ["1"]

    def test_missing_round_tables_emit_raw_missing_marker_instead_of_fabricating_rounds(self) -> None:
        response = self._response(self.paths["missing"])
        fight = self._fight_context(finish_round="3")

        rounds = self.spider.extract_round_observations(response, fight)

        assert len(rounds) == 1
        marker = rounds[0]
        assert self._text(marker, "round_number") == "-"
        assert self._text(marker, "round_label") == "-"
        assert self._text(marker, "round_table_status") == "missing"
        assert marker["fight_id"] == "f1e2d3c4b5a69788"
        assert marker["red_fighter_id"] == "07f72a2a7591b409"
        assert marker["blue_fighter_id"] == "d28dee5c705991df"
        assert marker["red_fighter_KD"] is None
        assert marker["blue_fighter_ctrl"] is None
        assert fight["round"] == "3"

        pipeline = StatsPipeline()
        processed = pipeline.process_item(marker, self.spider)
        assert isinstance(processed, RoundData)
        assert processed["round_table_status"] == "missing"
        assert processed["red_fighter_KD"] == "-"
        assert processed["blue_fighter_ctrl"] == "-"
        assert pipeline.items_processed == 1
        assert pipeline.errors == 0

    def test_partial_round_tables_preserve_missing_metric_group_as_placeholders(self) -> None:
        response = self._response(self.paths["partial"])
        fight = self._fight_context(finish_round="1")

        rounds = self.spider.extract_round_observations(response, fight)

        assert len(rounds) == 1
        round1 = rounds[0]
        assert self._text(round1, "round_number") == "1"
        assert self._text(round1, "round_table_status") == "partial"
        assert self._text(round1, "red_fighter_sig_str") == "10 of 20"
        assert self._text(round1, "blue_fighter_sig_str") == "5 of 10"
        assert round1["red_fighter_sig_str_head"] is None
        assert round1["blue_fighter_sig_str_ground"] is None

    def test_malformed_cells_remain_raw_and_are_not_dropped_clipped_or_imputed(self) -> None:
        response = self._response(self.paths["malformed"])
        fight = self._fight_context(finish_round="1")

        rounds = self.spider.extract_round_observations(response, fight)
        assert len(rounds) == 1
        raw = rounds[0]
        assert self._text(raw, "red_fighter_KD") == "not-a-number"
        assert self._text(raw, "blue_fighter_KD") == ""
        assert self._text(raw, "red_fighter_sig_str") == "99 of 12"
        assert self._text(raw, "blue_fighter_sig_str") == "abc"
        assert self._text(raw, "red_fighter_sig_str_pct") == "150%"
        assert self._text(raw, "blue_fighter_sig_str_pct") == "-"
        assert self._text(raw, "red_fighter_total_str") == "0 of 0"
        assert self._text(raw, "blue_fighter_total_str") == "???"
        assert self._text(raw, "red_fighter_TD") == "-"
        assert self._text(raw, "blue_fighter_TD") == "2 of 1"
        assert self._text(raw, "red_fighter_TD_pct") == "101%"
        assert self._text(raw, "blue_fighter_TD_pct") == "bad%"
        assert self._text(raw, "red_fighter_sub_att") == "-1"
        assert self._text(raw, "red_fighter_rev") == "x"
        assert self._text(raw, "red_fighter_ctrl") == "99:99"
        assert self._text(raw, "blue_fighter_ctrl") == "abc"
        assert self._text(raw, "red_fighter_sig_str_head") == "2 of 1"
        assert self._text(raw, "blue_fighter_sig_str_head") == "bad"
        assert self._text(raw, "red_fighter_sig_str_body") == "???"
        assert self._text(raw, "blue_fighter_sig_str_body") == ""
        assert self._text(raw, "red_fighter_sig_str_leg") == "1 of 1"
        assert raw["blue_fighter_sig_str_leg"] is None
        assert self._text(raw, "red_fighter_sig_str_distance") == "5 of 4"
        assert self._text(raw, "blue_fighter_sig_str_distance") == "-"
        assert self._text(raw, "red_fighter_sig_str_clinch") == "---"
        assert self._text(raw, "blue_fighter_sig_str_clinch") == "0 of 0"
        assert raw["red_fighter_sig_str_ground"] is None
        assert raw["blue_fighter_sig_str_ground"] is None

        pipeline = StatsPipeline()
        processed = pipeline.process_item(raw, self.spider)
        assert isinstance(processed, RoundData)
        assert processed["red_fighter_KD"] == "not-a-number"
        assert processed["blue_fighter_KD"] == ""
        assert processed["red_fighter_sig_str"] == "99 of 12"
        assert processed["blue_fighter_sig_str"] == "abc"
        assert processed["red_fighter_sig_str_pct"] == "150%"
        assert processed["blue_fighter_sig_str_pct"] == "-"
        assert processed["red_fighter_TD_pct"] == "101%"
        assert processed["blue_fighter_TD_pct"] == "bad%"
        assert processed["red_fighter_sub_att"] == "-1"
        assert processed["red_fighter_ctrl"] == "99:99"
        assert processed["red_fighter_sig_str_head"] == "2 of 1"
        assert processed["blue_fighter_sig_str_leg"] == "-"
        assert processed["red_fighter_sig_str_ground"] == "-"
        assert processed["blue_fighter_sig_str_ground"] == "-"
        assert pipeline.errors == 0

    def test_round_pipeline_defaults_provenance_without_certifying_metrics(self) -> None:
        item = RoundData()
        item["fight_id"] = " fight-1 "
        item["round_number"] = " 1 "
        item["round_label"] = " Round 1 "
        item["round_table_status"] = "present"
        item["red_fighter_KD"] = " 99 of 0 "
        item["blue_fighter_sig_str_pct"] = " 250% "
        item["red_fighter_sig_str_head"] = " broken "

        pipeline = StatsPipeline()
        processed = pipeline.process_item(item, self.spider)

        assert isinstance(processed, RoundData)
        assert processed["fight_id"] == "fight-1"
        assert processed["round_number"] == "1"
        assert processed["round_label"] == "Round 1"
        assert processed["red_corner"] == "red"
        assert processed["blue_corner"] == "blue"
        assert processed["source_provider"] == "ufcstats"
        assert processed["red_fighter_KD"] == "99 of 0"
        assert processed["blue_fighter_sig_str_pct"] == "250%"
        assert processed["red_fighter_sig_str_head"] == "broken"
        assert "record_state" not in processed
        assert pipeline.errors == 0

    def test_round_item_declares_all_raw_metric_and_provenance_fields(self) -> None:
        required = {
            "fight_id",
            "round_number",
            "round_label",
            "round_table_status",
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
        }
        assert required.issubset(set(RoundData.fields.keys()))
        assert "round_number" not in FightData.fields
