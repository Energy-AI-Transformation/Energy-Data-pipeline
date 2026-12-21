import json
from datetime import date, datetime

from pipeline.fetch_data.demand.genmix_collect import parse_records


def _page(*rows):
    return f"<script>var ictArr = {json.dumps(rows)};</script>"


def test_historical_parse_rejects_stale_slots_and_preserves_unpublished_fields():
    actual = {
        "regDate": "2022-01-05 19:45", "once": "20220105194500",
        "nuclearPower": "22665.7", "gas": "23,865.4", "totCoal": "26483.86182",
        "ppa": "0", "btm": "0", "windPower": "0", "essMw": "0",
        "neweMw": "0", "reneweMw": "0", "raisingWater": "-100.5",
    }
    stale = {**actual, "once": "20220105195000"}
    empty = {**actual, "regDate": "0", "once": "20220105195500"}
    records = parse_records(_page(actual, stale, empty), expected_day=date(2022, 1, 5))
    assert len(records) == 1
    row = records[0]
    assert row["timestamp"] == datetime(2022, 1, 5, 19, 45)
    assert row["gas"] == 23865.4
    assert row["pumped"] == -100.5
    for column in ("solar_ppa", "solar_btm", "wind", "ess", "renewable_new", "renewable_renew"):
        assert row[column] is None


def test_current_parse_preserves_zero_and_signed_values():
    row = {
        "regDate": "2026-12-19 12:00", "once": "20261219120000",
        "sunlight": "5114.5", "ppa": "10073.4", "btm": "2872.78",
        "windPower": "851.744", "raisingWater": "-500", "essMw": "-102.5",
        "neweMw": "0", "reneweMw": "100",
    }
    record = parse_records(_page(row))[0]
    assert record["solar_ppa"] == 10073.4
    assert record["pumped"] == -500
    assert record["ess"] == -102.5
    assert record["renewable_new"] == 0
    assert parse_records(_page(row), expected_day=date(2026, 12, 18)) == []
