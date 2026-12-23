# Define here the models for your scraped items
#
# See documentation in:
# https://docs.scrapy.org/en/latest/topics/items.html
import scrapy


class FightData(scrapy.Item):
    """Schema for UFC fight data with type hints and documentation."""

    # Fight participant information
    red_fighter_name = scrapy.Field()
    blue_fighter_name = scrapy.Field()
    red_fighter_nickname = scrapy.Field()
    blue_fighter_nickname = scrapy.Field()

    # Fight results
    red_fighter_result = scrapy.Field()
    blue_fighter_result = scrapy.Field()
    fight_outcome = scrapy.Field()
    method = scrapy.Field()
    round = scrapy.Field()
    time = scrapy.Field()
    time_format = scrapy.Field()
    referee = scrapy.Field()
    details = scrapy.Field()
    bout_type = scrapy.Field()
    bonus = scrapy.Field()

    # Event metadata
    event_name = scrapy.Field()
    event_date = scrapy.Field()
    event_location = scrapy.Field()

    # Stable source identity and provenance (UFCStats URLs)
    fight_id = scrapy.Field()
    event_id = scrapy.Field()
    red_fighter_id = scrapy.Field()
    blue_fighter_id = scrapy.Field()
    fight_url = scrapy.Field()
    event_url = scrapy.Field()
    red_fighter_url = scrapy.Field()
    blue_fighter_url = scrapy.Field()
    red_corner = scrapy.Field()
    blue_corner = scrapy.Field()
    source_provider = scrapy.Field()

    # Identity/quality audit state
    identity_status = scrapy.Field()
    record_state = scrapy.Field()
    check_results = scrapy.Field()

    # Detailed Fight data totals
    red_fighter_KD = scrapy.Field()
    blue_fighter_KD = scrapy.Field()
    red_fighter_sig_str = scrapy.Field()
    blue_fighter_sig_str = scrapy.Field()
    red_fighter_sig_str_pct = scrapy.Field()
    blue_fighter_sig_str_pct = scrapy.Field()
    red_fighter_total_str = scrapy.Field()
    blue_fighter_total_str = scrapy.Field()
    red_fighter_TD = scrapy.Field()
    blue_fighter_TD = scrapy.Field()
    red_fighter_TD_pct = scrapy.Field()
    blue_fighter_TD_pct = scrapy.Field()
    red_fighter_sub_att = scrapy.Field()
    blue_fighter_sub_att = scrapy.Field()
    red_fighter_rev = scrapy.Field()
    blue_fighter_rev = scrapy.Field()
    red_fighter_ctrl = scrapy.Field()
    blue_fighter_ctrl = scrapy.Field()

    # Detailed Fight data significant strikes
    red_fighter_sig_str_head = scrapy.Field()
    blue_fighter_sig_str_head = scrapy.Field()
    red_fighter_sig_str_body = scrapy.Field()
    blue_fighter_sig_str_body = scrapy.Field()
    red_fighter_sig_str_leg = scrapy.Field()
    blue_fighter_sig_str_leg = scrapy.Field()
    red_fighter_sig_str_distance = scrapy.Field()
    blue_fighter_sig_str_distance = scrapy.Field()
    red_fighter_sig_str_clinch = scrapy.Field()
    blue_fighter_sig_str_clinch = scrapy.Field()
    red_fighter_sig_str_ground = scrapy.Field()
    blue_fighter_sig_str_ground = scrapy.Field()

    # Detailed Fight pct data significant strikes by target
    red_fighter_sig_str_head_pct = scrapy.Field()
    blue_fighter_sig_str_head_pct = scrapy.Field()
    red_fighter_sig_str_body_pct = scrapy.Field()
    blue_fighter_sig_str_body_pct = scrapy.Field()
    red_fighter_sig_str_leg_pct = scrapy.Field()
    blue_fighter_sig_str_leg_pct = scrapy.Field()

    # Detailed Fight pct data significant strikes by position
    red_fighter_sig_str_distance_pct = scrapy.Field()
    blue_fighter_sig_str_distance_pct = scrapy.Field()
    red_fighter_sig_str_clinch_pct = scrapy.Field()
    blue_fighter_sig_str_clinch_pct = scrapy.Field()
    red_fighter_sig_str_ground_pct = scrapy.Field()
    blue_fighter_sig_str_ground_pct = scrapy.Field()


class RoundData(scrapy.Item):
    """Raw normalized per-round UFCStats observation keyed by fight and round.

    ``FightData.round`` remains the source-reported finish round.  This item
    carries one observed source round (plus a ``round_table_status=missing``
    marker when no per-round table exists) without certifying or repairing its
    source values.
    """

    # Stable source identity, event context, and provenance
    fight_id = scrapy.Field()
    round_number = scrapy.Field()
    round_label = scrapy.Field()
    round_table_status = scrapy.Field()
    event_id = scrapy.Field()
    event_name = scrapy.Field()
    event_date = scrapy.Field()
    red_fighter_id = scrapy.Field()
    blue_fighter_id = scrapy.Field()
    red_fighter_name = scrapy.Field()
    blue_fighter_name = scrapy.Field()
    fight_url = scrapy.Field()
    event_url = scrapy.Field()
    red_fighter_url = scrapy.Field()
    blue_fighter_url = scrapy.Field()
    red_corner = scrapy.Field()
    blue_corner = scrapy.Field()
    source_provider = scrapy.Field()

    # Per-round totals table metrics
    red_fighter_KD = scrapy.Field()
    blue_fighter_KD = scrapy.Field()
    red_fighter_sig_str = scrapy.Field()
    blue_fighter_sig_str = scrapy.Field()
    red_fighter_sig_str_pct = scrapy.Field()
    blue_fighter_sig_str_pct = scrapy.Field()
    red_fighter_total_str = scrapy.Field()
    blue_fighter_total_str = scrapy.Field()
    red_fighter_TD = scrapy.Field()
    blue_fighter_TD = scrapy.Field()
    red_fighter_TD_pct = scrapy.Field()
    blue_fighter_TD_pct = scrapy.Field()
    red_fighter_sub_att = scrapy.Field()
    blue_fighter_sub_att = scrapy.Field()
    red_fighter_rev = scrapy.Field()
    blue_fighter_rev = scrapy.Field()
    red_fighter_ctrl = scrapy.Field()
    blue_fighter_ctrl = scrapy.Field()

    # Per-round significant-strike target and position breakdown
    red_fighter_sig_str_head = scrapy.Field()
    blue_fighter_sig_str_head = scrapy.Field()
    red_fighter_sig_str_body = scrapy.Field()
    blue_fighter_sig_str_body = scrapy.Field()
    red_fighter_sig_str_leg = scrapy.Field()
    blue_fighter_sig_str_leg = scrapy.Field()
    red_fighter_sig_str_distance = scrapy.Field()
    blue_fighter_sig_str_distance = scrapy.Field()
    red_fighter_sig_str_clinch = scrapy.Field()
    blue_fighter_sig_str_clinch = scrapy.Field()
    red_fighter_sig_str_ground = scrapy.Field()
    blue_fighter_sig_str_ground = scrapy.Field()
