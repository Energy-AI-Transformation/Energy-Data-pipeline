from datetime import datetime

import pytest

from pipeline.prefect_flows.aws_flow import parse_hour, parse_stations


def response(*lines):
    return "\n".join(("#START7777", "# columns", *lines, "#7777END"))


def test_hour_order_and_historical_missing_values():
    ts = datetime(1993, 1, 1, 1)
    body = response("199301010100 502 888.8 888.8 88.8 -99.0 -99.0 -99.0 -99.0 -99.0",
                    "199301010100 501 -5.2 320.0 2.3 0.0 0.0 88.8 1000.0 999.9")
    one, two = parse_hour(body, ts)
    assert one == (501, ts, -5.2, 320.0, 2.3, 0.0, 0.0, 88.8, 1000.0, 999.9)
    assert two == (502, ts, *([None] * 8))
    assert parse_hour(response(), ts) == []


def test_incomplete_or_wrong_hour_cannot_be_committed():
    ts = datetime(2026, 12, 21, 17)
    with pytest.raises(ValueError):
        parse_hour("#START7777", ts)
    row = "202612211600 42 5.5 226.0 1.8 0.0 0.0 58.8 1027.6 1027.9"
    with pytest.raises(ValueError):
        parse_hour(response(row), ts)
    with pytest.raises(ValueError):
        parse_hour(response(row, row), ts.replace(hour=16))


def test_station_metadata_for_both_formats():
    aws = response("42 126.59737 35.93681 01211111 2.05 10.00 0 146 군산오식도 ----")
    sfc = response("90 128.56473 38.25085 35100 17.53 18.73 1.7 10.0 1.4 90 속초 Sokcho")
    assert parse_stations(aws, "aws")[42] == (42, "군산오식도", "aws", 35.93681, 126.59737)
    assert parse_stations(sfc, "asos")[90] == (90, "속초", "asos", 38.25085, 128.56473)
