from __future__ import annotations

from datetime import datetime
from functools import reduce
import re
from typing import Any, Dict, Iterator, List, Optional

import scrapy
from scrapy.http.request import Request
from scrapy.http.response import Response

from ..items import FightData, RoundData


FIGHT_ID_PATTERN = re.compile(r"/fight-details/([0-9A-Za-z]+)")
EVENT_ID_PATTERN = re.compile(r"/event-details/([0-9A-Za-z]+)")
FIGHTER_ID_PATTERN = re.compile(r"/fighter-details/([0-9A-Za-z]+)")
ROUND_NUMBER_PATTERN = re.compile(r"Round\s+(\d+)", re.IGNORECASE)
SOURCE_PROVIDER = "ufcstats"

ROUND_TOTALS_FIELD_MAP: Dict[int, tuple[str, str]] = {
    1: ("red_fighter_KD", "blue_fighter_KD"),
    2: ("red_fighter_sig_str", "blue_fighter_sig_str"),
    3: ("red_fighter_sig_str_pct", "blue_fighter_sig_str_pct"),
    4: ("red_fighter_total_str", "blue_fighter_total_str"),
    5: ("red_fighter_TD", "blue_fighter_TD"),
    6: ("red_fighter_TD_pct", "blue_fighter_TD_pct"),
    7: ("red_fighter_sub_att", "blue_fighter_sub_att"),
    8: ("red_fighter_rev", "blue_fighter_rev"),
    9: ("red_fighter_ctrl", "blue_fighter_ctrl"),
}
ROUND_SIG_STR_FIELD_MAP: Dict[int, tuple[str, str]] = {
    1: ("red_fighter_sig_str", "blue_fighter_sig_str"),
    2: ("red_fighter_sig_str_pct", "blue_fighter_sig_str_pct"),
    3: ("red_fighter_sig_str_head", "blue_fighter_sig_str_head"),
    4: ("red_fighter_sig_str_body", "blue_fighter_sig_str_body"),
    5: ("red_fighter_sig_str_leg", "blue_fighter_sig_str_leg"),
    6: ("red_fighter_sig_str_distance", "blue_fighter_sig_str_distance"),
    7: ("red_fighter_sig_str_clinch", "blue_fighter_sig_str_clinch"),
    8: ("red_fighter_sig_str_ground", "blue_fighter_sig_str_ground"),
}
ROUND_SIG_TARGET_FIELDS = frozenset(
    field
    for index, pair in ROUND_SIG_STR_FIELD_MAP.items()
    if index > 2
    for field in pair
)
ROUND_METRIC_FIELDS = tuple(
    field
    for mapping in (ROUND_TOTALS_FIELD_MAP, ROUND_SIG_STR_FIELD_MAP)
    for pair in mapping.values()
    for field in pair
)
ROUND_CONTEXT_FIELDS = (
    "fight_id",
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
)


class StatsSpider(scrapy.Spider):
    """Spider for scraping UFC fight statistics.

    Supports incremental scraping via the ``since`` argument.  Pass a date in
    ``DD/MM/YYYY`` format to only scrape events *after* that date::

        scrapy crawl stats_spider -a since=14/03/2026

    When ``since`` is omitted the spider performs a full scrape.
    """

    name: str = "stats_spider"
    allowed_domains: List[str] = ["ufcstats.com"]
    start_urls: List[str] = ["http://ufcstats.com/statistics/events/completed?page=all"]

    def __init__(self, *args, since: Optional[str] = None, **kwargs):
        super().__init__(*args, **kwargs)
        if since is not None:
            self.since: Optional[datetime] = datetime.strptime(since, "%d/%m/%Y")
            self.logger.info("Incremental mode: scraping events after %s", self.since.date())
        else:
            self.since = None

    @staticmethod
    def _parse_listing_date(text: Optional[str]) -> Optional[datetime]:
        """Parse a date string like 'March 28, 2026' from the events listing."""
        if not text:
            return None
        try:
            return datetime.strptime(text.strip(), "%B %d, %Y")
        except (ValueError, AttributeError):
            return None

    @staticmethod
    def _extract_id(url: Optional[str], pattern: "re.Pattern[str]") -> str:
        """Extract a UFCStats identifier from a source URL, or '-' when absent."""
        if not url:
            return "-"
        match = pattern.search(url)
        return match.group(1) if match else "-"

    @staticmethod
    def _source_url(url: Optional[str], pattern: "re.Pattern[str]") -> str:
        """Return the source URL only when it is a matching UFCStats detail URL."""
        if url and pattern.search(url):
            return url
        return "-"

    def parse(self, response: Response, **kwargs) -> Iterator[Request]:
        """Extract and follow links to all UFC events.

        When running in incremental mode, events at or before the ``since``
        date are skipped entirely — no event or fight pages are fetched for
        them.
        """

        rows = response.css("tr.b-statistics__table-row")
        for row in rows:
            event_link = row.css("a.b-link.b-link_style_black::attr(href)").get()
            if not event_link:
                continue

            if self.since is not None:
                date_text = row.css("span.b-statistics__date::text").get()
                event_date = self._parse_listing_date(date_text)
                if event_date is not None and event_date <= self.since:
                    self.logger.info(
                        "Skipping event at %s (at or before cutoff %s)",
                        event_date.date(),
                        self.since.date(),
                    )
                    continue

            yield scrapy.Request(
                url=response.urljoin(event_link),
                callback=self.parse_event,
            )

    def parse_event(self, response: Response) -> Iterator[Request]:
        """Extract event data and follow links to individual fights."""

        event_data: Dict[str, Any] = {
            "name": response.css("h2.b-content__title span::text").get(),
            "date": response.xpath("/html/body/section/div/div/div[1]/ul/li[1]/text()").getall(),
            "location": response.css("li.b-list__box-list-item:nth-child(2)::text").getall(),
            "event_id": self._extract_id(response.url, EVENT_ID_PATTERN),
            "event_url": self._source_url(response.url, EVENT_ID_PATTERN),
        }

        fights_links: List[str] = []
        seen_links: set[str] = set()
        rows = response.css(
            "tr[data-href], tr.js-fight-details-click, tr.row-clickable"
        )
        for row in rows:
            fight_link = row.attrib.get("data-href") or row.attrib.get("data-link")
            if not fight_link:
                continue
            resolved_link = response.urljoin(fight_link)
            if resolved_link in seen_links:
                continue
            seen_links.add(resolved_link)
            fights_links.append(resolved_link)
        for fight_link in fights_links:
            yield scrapy.Request(
                url=fight_link,
                callback=self.parse_fight_with_rounds,
                meta={"event_data": event_data},
                errback=self.handle_error,
            )

    def _parse_fight_item(self, response: Response) -> Optional[FightData]:
        event_data: Dict[str, Any] = response.meta["event_data"]
        fight_data_item: FightData = FightData()

        # Event data
        fight_data_item["event_name"] = event_data["name"]
        fight_data_item["event_date"] = event_data["date"]
        fight_data_item["event_location"] = event_data["location"]

        self.parse_fight_identity(response, fight_data_item, event_data)
        # Parse general fight data
        fight_data_item = self.parse_fight_general_data(response, fight_data_item)
        # Parse detailed fight data
        fight_data_item = self.parse_fight_detailed_data(response, fight_data_item)

        # Add error handling for critical data
        if fight_data_item["red_fighter_name"] == "-" or fight_data_item["blue_fighter_name"] == "-":
            self.logger.error(f"Missing fighter names for fight at URL: {response.url}")
            return None

        return fight_data_item

    def parse_fight(self, response: Response):
        """Parse individual fight data using xpath selectors."""

        fight_data_item = self._parse_fight_item(response)
        if fight_data_item is None:
            return
        yield fight_data_item

    def parse_fight_with_rounds(self, response: Response):
        """Yield one fight-total item and its separate raw per-round observations."""

        fight_data_item = self._parse_fight_item(response)
        if fight_data_item is None:
            return
        yield fight_data_item
        for round_data_item in self.extract_round_observations(response, fight_data_item):
            yield round_data_item

    @staticmethod
    def _cell_corner_text(cell: Any, corner_index: int) -> Optional[str]:
        """Return raw text for one red/blue ``<p>`` node, preserving malformed values."""

        paragraph = cell.xpath(f"./p[{corner_index}]")
        if not paragraph:
            return None
        return "".join(paragraph[0].xpath(".//text()").getall())

    def _extract_round_metric_row(
        self,
        row: Any,
        field_map: Dict[int, tuple[str, str]],
    ) -> Dict[str, Optional[str]]:
        cells = row.xpath("./td")
        values: Dict[str, Optional[str]] = {}
        for cell_index, (red_field, blue_field) in field_map.items():
            cell = cells[cell_index] if cell_index < len(cells) else None
            values[red_field] = self._cell_corner_text(cell, 1) if cell is not None else None
            values[blue_field] = self._cell_corner_text(cell, 2) if cell is not None else None
        return values

    def _round_table_rows(
        self,
        table: Any,
        field_map: Dict[int, tuple[str, str]],
    ) -> List[Dict[str, Any]]:
        """Extract every observed round row from one per-round table in DOM order."""

        rows: List[Dict[str, Any]] = []
        current_label: Optional[str] = None
        current_number: Optional[str] = None
        for node in table.xpath("./thead | ./tbody"):
            tag = getattr(node.root, "tag", "")
            header_text = " ".join(
                " ".join(node.xpath(".//text()").getall()).split()
            )
            if re.match(r"^Round\s+", header_text, re.IGNORECASE):
                current_label = header_text
                match = ROUND_NUMBER_PATTERN.search(header_text)
                current_number = match.group(1) if match else (header_text or "-")
                continue
            if tag == "thead":
                current_label = None
                current_number = None
                continue
            if current_number is None:
                continue
            for tr in node.xpath("./tr"):
                if not tr.xpath("./td"):
                    continue
                rows.append(
                    {
                        "round_number": current_number,
                        "round_label": current_label or "-",
                        "metrics": self._extract_round_metric_row(tr, field_map),
                    }
                )
        return rows

    def _find_round_tables(self, response: Response) -> tuple[Any, Any]:
        """Locate the per-round total and significant-strike tables by header labels."""

        tables = list(response.css("table.js-fight-table"))
        totals_index: Optional[int] = None
        sig_str_index: Optional[int] = None
        for index, table in enumerate(tables):
            header_labels = [
                " ".join(label.split()).lower().rstrip(".")
                for label in table.css("thead.b-fight-details__table-head_rnd th::text").getall()
            ]
            if totals_index is None and "kd" in header_labels and "total str" in header_labels:
                totals_index = index
            elif (
                sig_str_index is None
                and "head" in header_labels
                and "ground" in header_labels
            ):
                sig_str_index = index

        if totals_index is None and sig_str_index is None and tables:
            totals_index = 0
            if len(tables) > 1:
                sig_str_index = 1
        elif totals_index is None and sig_str_index is not None and len(tables) > 1:
            totals_index = 0 if sig_str_index != 0 else 1
        elif sig_str_index is None and totals_index is not None and len(tables) > 1:
            sig_str_index = 0 if totals_index != 0 else 1

        totals_table = tables[totals_index] if totals_index is not None else None
        sig_str_table = tables[sig_str_index] if sig_str_index is not None else None
        return totals_table, sig_str_table

    @staticmethod
    def _round_context(fight_data_item: FightData) -> Dict[str, Any]:
        return {
            field: fight_data_item.get(field, "-")
            for field in ROUND_CONTEXT_FIELDS
        }

    @staticmethod
    def _empty_round_metrics() -> Dict[str, Optional[str]]:
        return {field: None for field in ROUND_METRIC_FIELDS}

    def _round_item(self, context: Dict[str, Any], values: Dict[str, Any]) -> RoundData:
        item = RoundData()
        item.update(context)
        item.update(self._empty_round_metrics())
        item.update(values)
        return item

    def extract_round_observations(
        self,
        response: Response,
        fight_data_item: FightData,
    ) -> List[RoundData]:
        """Extract raw per-round observations from UFCStats per-round tables.

        ``fight_data_item['round']`` is never changed or inferred from rounds.
        Missing tables emit a ``round_table_status=missing`` marker rather than
        fabricating round rows.  Present rows preserve source placeholders and
        malformed cell text for downstream validation.
        """

        totals_table, sig_str_table = self._find_round_tables(response)
        totals_rows = (
            self._round_table_rows(totals_table, ROUND_TOTALS_FIELD_MAP)
            if totals_table is not None
            else []
        )
        sig_str_rows = (
            self._round_table_rows(sig_str_table, ROUND_SIG_STR_FIELD_MAP)
            if sig_str_table is not None
            else []
        )

        context = self._round_context(fight_data_item)
        if not totals_rows and not sig_str_rows:
            marker = {
                "round_number": "-",
                "round_label": "-",
                "round_table_status": "missing",
            }
            return [self._round_item(context, marker)]

        totals_by_round: Dict[str, List[Dict[str, Any]]] = {}
        for row in totals_rows:
            totals_by_round.setdefault(row["round_number"], []).append(row)
        sig_by_round: Dict[str, List[Dict[str, Any]]] = {}
        for row in sig_str_rows:
            sig_by_round.setdefault(row["round_number"], []).append(row)

        round_order: List[str] = []
        for row in totals_rows + sig_str_rows:
            if row["round_number"] not in round_order:
                round_order.append(row["round_number"])

        def round_sort_key(value: str) -> tuple[int, int, str]:
            try:
                return (0, int(value), "")
            except ValueError:
                return (1, 0, value)

        observations: List[RoundData] = []
        for round_number in sorted(round_order, key=round_sort_key):
            totals_group = totals_by_round.get(round_number, [])
            sig_group = sig_by_round.get(round_number, [])
            for index in range(max(len(totals_group), len(sig_group))):
                totals_row = totals_group[index] if index < len(totals_group) else None
                sig_row = sig_group[index] if index < len(sig_group) else None
                values = self._empty_round_metrics()
                if totals_row is not None:
                    values.update(totals_row["metrics"])
                if sig_row is not None:
                    for field, value in sig_row["metrics"].items():
                        if field in ROUND_SIG_TARGET_FIELDS or values.get(field) is None:
                            values[field] = value
                label_row = totals_row or sig_row
                values["round_number"] = round_number
                values["round_label"] = label_row["round_label"] if label_row else "-"
                values["round_table_status"] = (
                    "present" if totals_row is not None and sig_row is not None else "partial"
                )
                observations.append(self._round_item(context, values))
        return observations

    def parse_fight_identity(
        self,
        response: Response,
        fight_data_item: FightData,
        event_data: Dict[str, Any],
    ) -> FightData:
        """Extract stable UFCStats identifiers, source URLs, and corner orientation."""

        general_fight_base_path = "/html/body/section/div/div/div"

        fight_url = self._source_url(response.url, FIGHT_ID_PATTERN)
        fight_data_item["fight_id"] = self._extract_id(response.url, FIGHT_ID_PATTERN)
        fight_data_item["fight_url"] = fight_url

        event_href = response.xpath(
            "//h2[contains(@class, 'b-content__title')]/a/@href"
        ).get()
        resolved_event_href = response.urljoin(event_href) if event_href else None
        event_id = event_data.get("event_id")
        event_url = event_data.get("event_url")
        if not event_id or event_id == "-":
            event_id = self._extract_id(resolved_event_href, EVENT_ID_PATTERN)
        if not event_url or event_url == "-":
            event_url = self._source_url(resolved_event_href, EVENT_ID_PATTERN)
        fight_data_item["event_id"] = event_id or "-"
        fight_data_item["event_url"] = event_url or "-"

        red_fighter_href = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/div/h3/a/@href"
        ).get()
        blue_fighter_href = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/div/h3/a/@href"
        ).get()
        red_fighter_url = (
            response.urljoin(red_fighter_href) if red_fighter_href else "-"
        )
        blue_fighter_url = (
            response.urljoin(blue_fighter_href) if blue_fighter_href else "-"
        )
        fight_data_item["red_fighter_url"] = red_fighter_url
        fight_data_item["blue_fighter_url"] = blue_fighter_url
        fight_data_item["red_fighter_id"] = self._extract_id(red_fighter_url, FIGHTER_ID_PATTERN)
        fight_data_item["blue_fighter_id"] = self._extract_id(blue_fighter_url, FIGHTER_ID_PATTERN)

        fight_data_item["red_corner"] = "red"
        fight_data_item["blue_corner"] = "blue"
        fight_data_item["source_provider"] = SOURCE_PROVIDER
        return fight_data_item

    @staticmethod
    def _extract_labeled_fight_fields(response: Response) -> Dict[str, Any]:
        """Extract fight metadata by label rather than fragile node positions."""

        field_map = {
            "method": "method",
            "round": "round",
            "time": "time",
            "time format": "time_format",
            "referee": "referee",
            "details": "details",
        }
        paragraph_xpath = (
            "//p[contains(concat(' ', normalize-space(@class), ' '), "
            "' b-fight-details__text ')]"
        )
        label_xpath = (
            ".//*[contains(concat(' ', normalize-space(@class), ' '), "
            "' b-fight-details__label ')]"
        )
        details_text_xpath = (
            ".//text()[not(ancestor::*[contains(concat(' ', "
            "normalize-space(@class), ' '), ' b-fight-details__label ')])]"
        )
        value_element_xpath = (
            "./*[not(contains(concat(' ', normalize-space(@class), ' '), "
            "' b-fight-details__label '))]"
        )
        fields: Dict[str, Any] = {}
        for paragraph in response.xpath(paragraph_xpath):
            for label in paragraph.xpath(label_xpath):
                label_text = " ".join(
                    (label.xpath("string(.)").get() or "").split()
                )
                key = label_text.rstrip(":").strip().lower()
                field = field_map.get(key)
                if field is None:
                    continue
                if field == "details":
                    chunks = paragraph.xpath(details_text_xpath).getall()
                    fields[field] = [chunk for chunk in chunks if chunk.strip()]
                    continue
                parent = label.xpath("..")
                value_elements = parent.xpath(value_element_xpath)
                if value_elements:
                    value = "".join(
                        "".join(element.xpath(".//text()").getall())
                        for element in value_elements
                    )
                else:
                    value = "".join(
                        label.xpath("./following-sibling::text()").getall()
                    )
                fields[field] = value
        return fields

    @staticmethod
    def _extract_person_nickname(response: Response, person_index: int) -> str:
        """Return raw nickname text; empty element/missing title becomes empty."""

        base = "/html/body/section/div/div/div"
        titles = response.xpath(
            f"{base}[1]/div[{person_index}]/div/p["
            "contains(concat(' ', normalize-space(@class), ' '), "
            "' b-fight-details__person-title ')]"
        )
        if not titles:
            titles = response.xpath(f"{base}[1]/div[{person_index}]/div/p")
        if not titles:
            return ""
        return titles[0].xpath("string(.)").get() or ""

    def parse_fight_general_data(self, response: Response, fight_data_item):
        """Parses general fight data like names, bout type, time format, referee, etc."""

        general_fight_base_path = "/html/body/section/div/div/div"

        fight_data_item["red_fighter_name"] = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/div/h3/a/text()"
        ).get()
        fight_data_item["blue_fighter_name"] = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/div/h3/a/text()"
        ).get()
        fight_data_item["red_fighter_nickname"] = self._extract_person_nickname(
            response, 1
        )
        fight_data_item["blue_fighter_nickname"] = self._extract_person_nickname(
            response, 2
        )
        fight_data_item["red_fighter_result"] = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/i/text()"
        ).get()
        fight_data_item["blue_fighter_result"] = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/i/text()"
        ).get()
        labeled_fields = self._extract_labeled_fight_fields(response)
        fallback_xpaths = {
            "method": f"{general_fight_base_path}[2]/div[2]/p[1]/i[1]/i[2]/text()",
            "round": f"{general_fight_base_path}[2]/div[2]/p[1]/i[2]/text()[2]",
            "time": f"{general_fight_base_path}[2]/div[2]/p[1]/i[3]/text()[2]",
            "time_format": f"{general_fight_base_path}[2]/div[2]/p[1]/i[4]/text()[2]",
            "referee": f"{general_fight_base_path}[2]/div[2]/p[1]/i[5]/span/text()",
        }
        for field, fallback_xpath in fallback_xpaths.items():
            if field in labeled_fields:
                fight_data_item[field] = labeled_fields[field]
            else:
                fight_data_item[field] = response.xpath(fallback_xpath).get()
        if "details" in labeled_fields:
            fight_data_item["details"] = labeled_fields["details"]
        else:
            fight_data_item["details"] = response.xpath(
                "//p[@class='b-fight-details__text'][2]//text()[normalize-space() and not (contains(., 'Details:'))]"
            ).getall()
        fight_data_item["bout_type"] = response.xpath(
            f"{general_fight_base_path}[2]/div[1]/i/text()"
        ).getall()[-1]
        bonus_src = response.xpath(
            f"{general_fight_base_path}[2]/div[1]/i/img/@src"
        ).get("-")
        fight_data_item["bonus"] = self._extract_bonus_type(bonus_src)

        return fight_data_item

    @staticmethod
    def _extract_bonus_type(src: Optional[str]) -> str:
        """Extract the bonus token from a bonus icon URL or filename."""
        if not src or src == "-":
            return "-"
        filename = src.replace("\\", "/").rsplit("/", 1)[-1]
        bonus_type = filename.split(".", 1)[0].strip()
        return bonus_type or "-"

    def parse_fight_detailed_data(self, response: Response, fight_data_item):
        """Parses detailed fight data total strikes, significant strikes, takedowns, submissions, etc."""

        def parse_fundamentals(response: Response, fight_data_item):
            """Detailed Fight data totals"""
            detailed_fight_totals_base_path = "/html/body/section/div/div/section[2]/table/tbody/tr/td"

            fight_data_item["red_fighter_KD"] = response.xpath(
                f"{detailed_fight_totals_base_path}[2]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_KD"] = response.xpath(
                f"{detailed_fight_totals_base_path}[2]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str"] = response.xpath(
                f"{detailed_fight_totals_base_path}[3]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str"] = response.xpath(
                f"{detailed_fight_totals_base_path}[3]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_pct"] = response.xpath(
                f"{detailed_fight_totals_base_path}[4]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_pct"] = response.xpath(
                f"{detailed_fight_totals_base_path}[4]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_total_str"] = response.xpath(
                f"{detailed_fight_totals_base_path}[5]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_total_str"] = response.xpath(
                f"{detailed_fight_totals_base_path}[5]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_TD"] = response.xpath(
                f"{detailed_fight_totals_base_path}[6]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_TD"] = response.xpath(
                f"{detailed_fight_totals_base_path}[6]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_TD_pct"] = response.xpath(
                f"{detailed_fight_totals_base_path}[7]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_TD_pct"] = response.xpath(
                f"{detailed_fight_totals_base_path}[7]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sub_att"] = response.xpath(
                f"{detailed_fight_totals_base_path}[8]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sub_att"] = response.xpath(
                f"{detailed_fight_totals_base_path}[8]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_rev"] = response.xpath(
                f"{detailed_fight_totals_base_path}[9]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_rev"] = response.xpath(
                f"{detailed_fight_totals_base_path}[9]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_ctrl"] = response.xpath(
                f"{detailed_fight_totals_base_path}[10]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_ctrl"] = response.xpath(
                f"{detailed_fight_totals_base_path}[10]/p[2]/text()"
            ).get()

            return fight_data_item

        def parse_sig_str_acc(response: Response, fight_data_item):
            """Detailed Fight data significant strikes"""

            detailed_fight_sigstr_tar_base_path = "/html/body/section/div/div/table/tbody/tr/td"

            fight_data_item["red_fighter_sig_str_head"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[4]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_head"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[4]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_body"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[5]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_body"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[5]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_leg"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[6]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_leg"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[6]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_distance"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[7]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_distance"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[7]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_clinch"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[8]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_clinch"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[8]/p[2]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_ground"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[9]/p[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_ground"] = response.xpath(
                f"{detailed_fight_sigstr_tar_base_path}[9]/p[2]/text()"
            ).get()

            return fight_data_item

        def parse_sig_str_tar(response: Response, fight_data_item):
            """Parses significant strikes by target"""

            detailed_fight_sigstr_pos_base_path = "/html/body/section/div/div/section[6]/div/div/div[1]/div"

            # Detailed Fight pct data significant strikes by target
            fight_data_item["red_fighter_sig_str_head_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[1]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_head_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[1]/i[3]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_body_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[2]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_body_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[2]/i[3]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_leg_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[3]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_leg_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[1]/div/div[2]/div[3]/i[3]/text()"
            ).get()

            return fight_data_item

        def parse_sig_str_pos(response: Response, fight_data_item):
            """Parses significant strikes by position"""

            detailed_fight_sigstr_pos_base_path = "/html/body/section/div/div/section[6]/div/div/div[1]/div"

            # Detailed Fight pct data significant strikes by position
            fight_data_item["red_fighter_sig_str_distance_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[1]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_distance_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[1]/i[3]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_clinch_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[2]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_clinch_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[2]/i[3]/text()"
            ).get()
            fight_data_item["red_fighter_sig_str_ground_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[3]/i[1]/text()"
            ).get()
            fight_data_item["blue_fighter_sig_str_ground_pct"] = response.xpath(
                f"{detailed_fight_sigstr_pos_base_path}[2]/div/div[2]/div[3]/i[3]/text()"
            ).get()

            return fight_data_item

        # Grab all parsers into a list
        parsers = [parse_fundamentals, parse_sig_str_acc, parse_sig_str_tar, parse_sig_str_pos]

        # Run parsers
        fight_data_item = reduce(lambda item, parser: parser(response, item), parsers, fight_data_item)
        return fight_data_item

    def handle_error(self, failure) -> None:
        """Handle request failures."""

        self.logger.error(f"Request failed: {failure.request.url}")
        self.logger.error(f"Error: {failure.value}")
