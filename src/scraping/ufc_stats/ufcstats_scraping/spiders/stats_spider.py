from datetime import datetime
from functools import reduce
import re
from typing import Any, Dict, Iterator, List, Optional

import scrapy
from scrapy.http.request import Request
from scrapy.http.response import Response

from ..items import FightData


FIGHT_ID_PATTERN = re.compile(r"/fight-details/([0-9A-Za-z]+)")
EVENT_ID_PATTERN = re.compile(r"/event-details/([0-9A-Za-z]+)")
FIGHTER_ID_PATTERN = re.compile(r"/fighter-details/([0-9A-Za-z]+)")
SOURCE_PROVIDER = "ufcstats"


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

            yield scrapy.Request(url=event_link, callback=self.parse_event)

    def parse_event(self, response: Response) -> Iterator[Request]:
        """Extract event data and follow links to individual fights."""

        event_data: Dict[str, Any] = {
            "name": response.css("h2.b-content__title span::text").get(),
            "date": response.xpath("/html/body/section/div/div/div[1]/ul/li[1]/text()").getall(),
            "location": response.css("li.b-list__box-list-item:nth-child(2)::text").getall(),
            "event_id": self._extract_id(response.url, EVENT_ID_PATTERN),
            "event_url": self._source_url(response.url, EVENT_ID_PATTERN),
        }

        fights_links: List[str] = response.css("tr.js-fight-details-click::attr(data-link)").getall()
        for fight_link in fights_links:
            yield scrapy.Request(
                url=fight_link,
                callback=self.parse_fight,
                meta={"event_data": event_data},
                errback=self.handle_error,
            )

    def parse_fight(self, response: Response):
        """Parse individual fight data using xpath selectors."""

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

        yield fight_data_item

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
        event_id = event_data.get("event_id")
        event_url = event_data.get("event_url")
        if not event_id or event_id == "-":
            event_id = self._extract_id(event_href, EVENT_ID_PATTERN)
        if not event_url or event_url == "-":
            event_url = self._source_url(event_href, EVENT_ID_PATTERN)
        fight_data_item["event_id"] = event_id or "-"
        fight_data_item["event_url"] = event_url or "-"

        red_fighter_url = (
            response.xpath(f"{general_fight_base_path}[1]/div[1]/div/h3/a/@href").get() or "-"
        )
        blue_fighter_url = (
            response.xpath(f"{general_fight_base_path}[1]/div[2]/div/h3/a/@href").get() or "-"
        )
        fight_data_item["red_fighter_url"] = red_fighter_url
        fight_data_item["blue_fighter_url"] = blue_fighter_url
        fight_data_item["red_fighter_id"] = self._extract_id(red_fighter_url, FIGHTER_ID_PATTERN)
        fight_data_item["blue_fighter_id"] = self._extract_id(blue_fighter_url, FIGHTER_ID_PATTERN)

        fight_data_item["red_corner"] = "red"
        fight_data_item["blue_corner"] = "blue"
        fight_data_item["source_provider"] = SOURCE_PROVIDER
        return fight_data_item

    def parse_fight_general_data(self, response: Response, fight_data_item):
        """Parses general fight data like names, bout type, time format, referee, etc."""

        general_fight_base_path = "/html/body/section/div/div/div"

        fight_data_item["red_fighter_name"] = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/div/h3/a/text()"
        ).get()
        fight_data_item["blue_fighter_name"] = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/div/h3/a/text()"
        ).get()
        fight_data_item["red_fighter_nickname"] = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/div/p/text()"
        ).get()
        fight_data_item["blue_fighter_nickname"] = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/div/p/text()"
        ).get()
        fight_data_item["red_fighter_result"] = response.xpath(
            f"{general_fight_base_path}[1]/div[1]/i/text()"
        ).get()
        fight_data_item["blue_fighter_result"] = response.xpath(
            f"{general_fight_base_path}[1]/div[2]/i/text()"
        ).get()
        fight_data_item["method"] = response.xpath(
            f"{general_fight_base_path}[2]/div[2]/p[1]/i[1]/i[2]/text()"
        ).get()
        fight_data_item["round"] = response.xpath(
            f"{general_fight_base_path}[2]/div[2]/p[1]/i[2]/text()[2]"
        ).get()
        fight_data_item["time"] = response.xpath(
            f"{general_fight_base_path}[2]/div[2]/p[1]/i[3]/text()[2]"
        ).get()
        fight_data_item["time_format"] = response.xpath(
            f"{general_fight_base_path}[2]/div[2]/p[1]/i[4]/text()[2]"
        ).get()
        fight_data_item["referee"] = response.xpath(
            f"{general_fight_base_path}[2]/div[2]/p[1]/i[5]/span/text()"
        ).get()
        fight_data_item["details"] = response.xpath(
            "//p[@class='b-fight-details__text'][2]//text()[normalize-space() and not (contains(., 'Details:'))]"
        ).getall()
        fight_data_item["bout_type"] = response.xpath(
            f"{general_fight_base_path}[2]/div[1]/i/text()"
        ).getall()[-1]
        fight_data_item["bonus"] = response.xpath(f"{general_fight_base_path}[2]/div[1]/i/img/@src").get("-")

        return fight_data_item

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
