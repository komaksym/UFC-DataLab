from __future__ import annotations

import pytest
from scrapy.http import HtmlResponse, Request

from src.scraping.ufc_stats.ufcstats_scraping.items import FightData
from src.scraping.ufc_stats.ufcstats_scraping.spiders.stats_spider import (
    ROUND_TOTALS_FIELD_MAP,
    StatsSpider,
)


def response_from_html(
    html: str,
    *,
    url: str = "http://ufcstats.com/fight-details/fight0123456789",
    meta: dict | None = None,
) -> HtmlResponse:
    request = Request(url=url, meta=meta or {})
    return HtmlResponse(url=url, request=request, body=html, encoding="utf-8")


def live_fight_html(
    *,
    red_status: str = "L",
    blue_status: str = "W",
    red_nickname: str = '"Red Nick"',
    blue_nickname: str = "",
    details_html: str | None = None,
    bonus_src: str = "",
) -> str:
    bonus_html = (
        f'<img src="{bonus_src}" alt="" class="bonus-icon">' if bonus_src else ""
    )
    if details_html is None:
        details_html = (
            '<i class="b-fight-details__text-item"><span>Judge One</span> 29 - 28.</i>'
            '<i class="b-fight-details__text-item"><span>Judge Two</span> 29 - 28.</i>'
        )
    return f"""
<html><body>
<section class="b-statistics__section_details">
  <div class="l-page__container">
    <h2 class="b-content__title">
      <a href="/event-details/event0123456789">UFC Live Event</a>
    </h2>
    <div class="b-fight-details">
        <div class="b-fight-details__persons clearfix">
          <div class="b-fight-details__person">
            <i class="b-fight-details__person-status b-fight-details__person-status_style_gray">{red_status}</i>
            <div class="b-fight-details__person-text">
              <h3 class="b-fight-details__person-name">
                <a href="/fighter-details/redfighter000001">Red Corner</a>
              </h3>
              <p class="b-fight-details__person-title">{red_nickname}</p>
            </div>
          </div>
          <div class="b-fight-details__person">
            <i class="b-fight-details__person-status b-fight-details__person-status_style_green">{blue_status}</i>
            <div class="b-fight-details__person-text">
              <h3 class="b-fight-details__person-name">
                <a href="/fighter-details/bluefighter00002">Blue Corner</a>
              </h3>
              <p class="b-fight-details__person-title">{blue_nickname}</p>
            </div>
          </div>
        </div>
        <div class="b-fight-details__fight">
          <div class="b-fight-details__fight-head">
            <i class="b-fight-details__fight-title">
              {bonus_html}
              Lightweight Bout
            </i>
          </div>
          <div class="b-fight-details__content">
            <p class="b-fight-details__text">
              <i class="b-fight-details__text-item_first">
                <i class="b-fight-details__label">Method:</i>
                <i style="font-style:normal">Decision - Unanimous</i>
              </i>
              <i class="b-fight-details__text-item">
                <i class="b-fight-details__label">Round:</i> 3
              </i>
              <i class="b-fight-details__text-item">
                <i class="b-fight-details__label">Time:</i> 5:00
              </i>
              <i class="b-fight-details__text-item">
                <i class="b-fight-details__label">Time format:</i> 3 Rnd (5-5-5)
              </i>
              <i class="b-fight-details__text-item">
                <i class="b-fight-details__label">Referee:</i> Herb Dean
              </i>
            </p>
            <p class="b-fight-details__text">
              <i class="b-fight-details__text-item_first">
                <i class="b-fight-details__label">Details:</i>
              </i>
              {details_html}
            </p>
          </div>
        </div>
      </div>
    </div>
</section>
</body></html>
"""


def live_round_table_html() -> str:
    return """
<html><body>
<table class="b-fight-details__table js-fight-table">
  <thead class="b-fight-details__table-head_rnd">
    <tr>
      <th>Fighter</th><th>KD</th><th>Sig. str.</th><th>Sig. str. %</th>
      <th>Total str.</th><th>Td %</th><th>Td %</th><th>Sub. att</th>
      <th>Rev.</th><th>Ctrl</th>
    </tr>
  </thead>
  <tbody class="b-fight-details__table-row_type_head">
    <tr><th colspan="10">Round 1</th></tr>
  </tbody>
  <tbody>
    <tr class="b-fight-details__table-row">
      <td><p>Red Corner</p><p>Blue Corner</p></td>
      <td><p>0</p><p>1</p></td>
      <td><p>7 of 13</p><p>7 of 10</p></td>
      <td><p>53%</p><p>70%</p></td>
      <td><p>7 of 13</p><p>7 of 10</p></td>
      <td><p>---</p><p>---</p></td>
      <td><p>---</p><p>---</p></td>
      <td><p>0</p><p>0</p></td>
      <td><p>0</p><p>0</p></td>
      <td><p>0:00</p><p>0:01</p></td>
    </tr>
  </tbody>
  <tbody class="b-fight-details__table-row_type_head">
    <tr><th colspan="10">Round 2</th></tr>
  </tbody>
  <tbody>
    <tr class="b-fight-details__table-row">
      <td><p>Red Corner</p><p>Blue Corner</p></td>
      <td><p>1</p><p>0</p></td>
      <td><p>8 of 20</p><p>6 of 15</p></td>
      <td><p>40%</p><p>40%</p></td>
      <td><p>9 of 21</p><p>7 of 16</p></td>
      <td><p>1 of 1</p><p>0 of 0</p></td>
      <td><p>100%</p><p>---</p></td>
      <td><p>1</p><p>0</p></td>
      <td><p>0</p><p>0</p></td>
      <td><p>1:30</p><p>0:00</p></td>
    </tr>
  </tbody>
</table>
<table class="b-fight-details__table js-fight-table">
  <thead class="b-fight-details__table-head_rnd">
    <tr>
      <th>Fighter</th><th>Sig. str</th><th>Sig. str. %</th><th>Head</th>
      <th>Body</th><th>Leg</th><th>Distance</th><th>Clinch</th><th>Ground</th>
    </tr>
  </thead>
  <tbody class="b-fight-details__table-row_type_head">
    <tr><th colspan="9">Round 1</th></tr>
  </tbody>
  <tbody>
    <tr class="b-fight-details__table-row">
      <td><p>Red Corner</p><p>Blue Corner</p></td>
      <td><p>7 of 13</p><p>7 of 10</p></td>
      <td><p>53%</p><p>70%</p></td>
      <td><p>2 of 5</p><p>5 of 8</p></td>
      <td><p>3 of 3</p><p>0 of 0</p></td>
      <td><p>2 of 5</p><p>2 of 2</p></td>
      <td><p>7 of 13</p><p>5 of 8</p></td>
      <td><p>0 of 0</p><p>0 of 0</p></td>
      <td><p>0 of 0</p><p>2 of 2</p></td>
    </tr>
  </tbody>
  <tbody class="b-fight-details__table-row_type_head">
    <tr><th colspan="9">Round 2</th></tr>
  </tbody>
  <tbody>
    <tr class="b-fight-details__table-row">
      <td><p>Red Corner</p><p>Blue Corner</p></td>
      <td><p>8 of 20</p><p>6 of 15</p></td>
      <td><p>40%</p><p>40%</p></td>
      <td><p>4 of 10</p><p>3 of 6</p></td>
      <td><p>2 of 2</p><p>1 of 1</p></td>
      <td><p>2 of 8</p><p>2 of 2</p></td>
      <td><p>8 of 20</p><p>5 of 12</p></td>
      <td><p>0 of 0</p><p>0 of 0</p></td>
      <td><p>0 of 0</p><p>1 of 3</p></td>
    </tr>
  </tbody>
</table>
</body></html>
"""


class TestLiveMarkupSupport:
    """Regression tests for 2026-06-27+ UFCStats live markup changes."""

    def setup_method(self) -> None:
        self.spider = StatsSpider()

    def test_parse_resolves_relative_event_links_from_live_listing(self) -> None:
        html = """
        <html><body>
          <table>
            <tr class="b-statistics__table-row">
              <td>
                <a class="b-link b-link_style_black" href="/event-details/event0123456789">
                  UFC Live Event
                </a>
                <span class="b-statistics__date">December 12, 2026</span>
              </td>
            </tr>
          </table>
        </body></html>
        """
        response = response_from_html(
            html, url="https://ufcstats.com/statistics/events/completed?page=all"
        )

        requests = list(self.spider.parse(response))

        assert [request.url for request in requests] == [
            "https://ufcstats.com/event-details/event0123456789"
        ]

    def test_parse_event_follows_live_data_href_and_legacy_data_link(self) -> None:
        html = """
        <html><body><section><div><div>
          <h2 class="b-content__title"><span>UFC Live Event</span></h2>
          <div class="b-list__info-box">
            <ul class="b-list__box-list">
              <li class="b-list__box-list-item">Date: December 12, 2026</li>
              <li class="b-list__box-list-item">Location: Las Vegas, Nevada, USA</li>
            </ul>
          </div>
          <table>
            <tbody class="b-fight-details__table-body">
              <tr class="b-fight-details__table-row row-clickable"
                  data-href="/fight-details/01751a4065e30e97">
                <td><p>Fighter A</p><p>Fighter B</p></td>
              </tr>
              <tr class="b-fight-details__table-row js-fight-details-click"
                  data-link="http://ufcstats.com/fight-details/legacyfight00001">
                <td><p>Fighter C</p><p>Fighter D</p></td>
              </tr>
            </tbody>
          </table>
        </div></div></section></body></html>
        """
        response = response_from_html(
            html, url="http://ufcstats.com/event-details/event0123456789"
        )

        requests = list(self.spider.parse_event(response))

        assert [request.url for request in requests] == [
            "http://ufcstats.com/fight-details/01751a4065e30e97",
            "http://ufcstats.com/fight-details/legacyfight00001",
        ]
        assert requests[0].meta["event_data"]["event_id"] == "event0123456789"
        assert requests[0].callback == self.spider.parse_fight_with_rounds

    def test_parse_fight_identity_resolves_relative_urls(self) -> None:
        response = response_from_html(
            live_fight_html(),
            url="http://ufcstats.com/fight-details/fight0123456789",
        )
        item = FightData()

        result = self.spider.parse_fight_identity(response, item, {})

        assert result["fight_id"] == "fight0123456789"
        assert result["fight_url"] == "http://ufcstats.com/fight-details/fight0123456789"
        assert result["event_id"] == "event0123456789"
        assert result["event_url"] == "http://ufcstats.com/event-details/event0123456789"
        assert result["red_fighter_id"] == "redfighter000001"
        assert result["blue_fighter_id"] == "bluefighter00002"
        assert (
            result["red_fighter_url"]
            == "http://ufcstats.com/fighter-details/redfighter000001"
        )
        assert (
            result["blue_fighter_url"]
            == "http://ufcstats.com/fighter-details/bluefighter00002"
        )
        assert result["red_corner"] == "red"
        assert result["blue_corner"] == "blue"

    def test_parse_fight_general_data_extracts_live_labeled_fields(self) -> None:
        response = response_from_html(live_fight_html())
        item = FightData()

        result = self.spider.parse_fight_general_data(response, item)

        assert str(result["red_fighter_name"]).strip() == "Red Corner"
        assert str(result["blue_fighter_name"]).strip() == "Blue Corner"
        assert result["red_fighter_nickname"] == '"Red Nick"'
        assert result["blue_fighter_nickname"] == ""
        assert str(result["red_fighter_result"]).strip() == "L"
        assert str(result["blue_fighter_result"]).strip() == "W"
        assert result["method"] == "Decision - Unanimous"
        assert str(result["round"]).strip() == "3"
        assert str(result["time"]).strip() == "5:00"
        assert str(result["time_format"]).strip() == "3 Rnd (5-5-5)"
        assert str(result["referee"]).strip() == "Herb Dean"
        details = " ".join(" ".join(part.split()) for part in result["details"])
        assert details == "Judge One 29 - 28. Judge Two 29 - 28."
        assert str(result["bout_type"]).strip() == "Lightweight Bout"

    @pytest.mark.parametrize(
        ("bonus_src", "expected"),
        [
            ("/static/img/perf.60f088ccf1de.png", "perf"),
            ("/static/img/fight.e40813a57457.png", "fight"),
            ("/static/img/belt.667745c3d6ce.png", "belt"),
            ("https://ufcstats.com/static/img/perf.png", "perf"),
            ("https://ufcstats.com/static/img/fight.png", "fight"),
            ("https://ufcstats.com/static/img/belt.png", "belt"),
            ("fight_page_files/belt.png", "belt"),
        ],
    )
    def test_parse_fight_general_data_extracts_bonus_type_from_icon_url(
        self, bonus_src: str, expected: str
    ) -> None:
        response = response_from_html(live_fight_html(bonus_src=bonus_src))
        item = FightData()

        result = self.spider.parse_fight_general_data(response, item)

        assert result["bonus"] == expected

    def test_parse_fight_general_data_uses_dash_without_bonus_icon(self) -> None:
        response = response_from_html(live_fight_html())
        item = FightData()

        result = self.spider.parse_fight_general_data(response, item)

        assert result["bonus"] == "-"

    def test_parse_fight_general_data_reads_live_details_free_text(self) -> None:
        response = response_from_html(
            live_fight_html(details_html="Punch to Head At Distance")
        )
        item = FightData()

        result = self.spider.parse_fight_general_data(response, item)

        details = " ".join(" ".join(part.split()) for part in result["details"])
        assert details == "Punch to Head At Distance"

    @pytest.mark.parametrize(
        ("red_status", "blue_status"),
        [("D", "D"), ("NC", "NC")],
    )
    def test_parse_fight_general_data_reads_draw_and_no_contest_badges(
        self, red_status: str, blue_status: str
    ) -> None:
        response = response_from_html(
            live_fight_html(red_status=red_status, blue_status=blue_status)
        )
        item = FightData()

        result = self.spider.parse_fight_general_data(response, item)

        assert str(result["red_fighter_result"]).strip() == red_status
        assert str(result["blue_fighter_result"]).strip() == blue_status

    def test_extract_round_observations_parses_live_tbody_round_headers(self) -> None:
        response = response_from_html(live_round_table_html())
        fight = FightData()
        fight["fight_id"] = "fight0123456789"
        fight["event_id"] = "event0123456789"
        fight["event_name"] = "UFC Live Event"
        fight["event_date"] = "12/12/2026"
        fight["red_fighter_id"] = "redfighter000001"
        fight["blue_fighter_id"] = "bluefighter00002"
        fight["red_fighter_name"] = "Red Corner"
        fight["blue_fighter_name"] = "Blue Corner"
        fight["fight_url"] = "http://ufcstats.com/fight-details/fight0123456789"
        fight["event_url"] = "http://ufcstats.com/event-details/event0123456789"
        fight["red_fighter_url"] = (
            "http://ufcstats.com/fighter-details/redfighter000001"
        )
        fight["blue_fighter_url"] = (
            "http://ufcstats.com/fighter-details/bluefighter00002"
        )
        fight["red_corner"] = "red"
        fight["blue_corner"] = "blue"
        fight["source_provider"] = "ufcstats"
        fight["round"] = "2"

        rounds = self.spider.extract_round_observations(response, fight)

        assert len(rounds) == 2
        assert [str(item["round_number"]) for item in rounds] == ["1", "2"]
        assert [str(item["round_label"]) for item in rounds] == [
            "Round 1",
            "Round 2",
        ]
        assert all(item["round_table_status"] == "present" for item in rounds)
        assert rounds[0]["red_fighter_KD"] == "0"
        assert rounds[0]["blue_fighter_KD"] == "1"
        assert rounds[0]["red_fighter_sig_str"] == "7 of 13"
        assert rounds[0]["blue_fighter_sig_str_pct"] == "70%"
        assert rounds[0]["red_fighter_ctrl"] == "0:00"
        assert rounds[0]["blue_fighter_ctrl"] == "0:01"
        assert rounds[0]["red_fighter_sig_str_head"] == "2 of 5"
        assert rounds[0]["blue_fighter_sig_str_ground"] == "2 of 2"
        assert rounds[1]["red_fighter_KD"] == "1"
        assert rounds[1]["red_fighter_TD"] == "1 of 1"
        assert rounds[1]["blue_fighter_TD_pct"] == "---"
        assert rounds[1]["red_fighter_sig_str_body"] == "2 of 2"
        assert rounds[1]["blue_fighter_sig_str_clinch"] == "0 of 0"

    def test_round_table_rows_still_support_legacy_thead_round_headers(self) -> None:
        html = """
        <html><body>
        <table class="b-fight-details__table js-fight-table">
          <thead class="b-fight-details__table-head_rnd">
            <tr><th>Fighter</th><th>KD</th><th>Sig. str.</th><th>Sig. str. %</th>
            <th>Total str.</th><th>Td</th><th>Td %</th><th>Sub. att</th>
            <th>Rev.</th><th>Ctrl</th></tr>
          </thead>
          <tbody></tbody>
          <thead class="b-fight-details__table-row b-fight-details__table-row_type_head">
            <tr><th colspan="10">Round 1</th></tr>
          </thead>
          <tbody>
            <tr class="b-fight-details__table-row">
              <td><p>Red Corner</p><p>Blue Corner</p></td>
              <td><p>0</p><p>0</p></td>
              <td><p>10 of 20</p><p>5 of 10</p></td>
              <td><p>50%</p><p>50%</p></td>
              <td><p>12 of 22</p><p>6 of 11</p></td>
              <td><p>1 of 2</p><p>0 of 1</p></td>
              <td><p>50%</p><p>0%</p></td>
              <td><p>0</p><p>0</p></td>
              <td><p>0</p><p>0</p></td>
              <td><p>1:00</p><p>0:10</p></td>
            </tr>
          </tbody>
        </table>
        </body></html>
        """
        response = response_from_html(html)
        table = response.xpath("//table")[0]

        rows = self.spider._round_table_rows(table, ROUND_TOTALS_FIELD_MAP)

        assert len(rows) == 1
        assert rows[0]["round_number"] == "1"
        assert rows[0]["round_label"] == "Round 1"
        assert rows[0]["metrics"]["red_fighter_sig_str"] == "10 of 20"
        assert rows[0]["metrics"]["blue_fighter_ctrl"] == "0:10"
