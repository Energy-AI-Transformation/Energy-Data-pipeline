from datetime import datetime, timezone
import json

import pytest

from pipeline.prefect_flows.solar_irradiance_flow import parse_points
from pipeline.prefect_flows.weather_live_flow import parse_asos_hour


def test_asos_json_preserves_negative_temperature_and_missing_radiation():
    ts = datetime(2026, 12, 21, 22)
    raw = {'TM': '202612212200', 'STN_ID': '108', 'TA': '-9.0', 'HM': '50', 'SI': '-9'}
    assert parse_asos_hour(json.dumps([raw]), ts) == [(108, ts, -9.0, 50.0, None)]
    assert parse_asos_hour(json.dumps([raw | {'TA': '-99', 'HM': None, 'SI': '0'}]), ts) == [(108, ts, None, None, 0.0)]
    with pytest.raises(ValueError):
        parse_asos_hour(json.dumps([raw, raw]), ts)


def test_gk2a_single_hour_uses_original_utc_label():
    ts = datetime(2026, 12, 21, 13, tzinfo=timezone.utc)
    body = '| TMFC | VAR | LON | LAT | 202612211300 |\n| 202612211300 | AI-DSR |126.5000|33.4000|0.0|'
    assert parse_points(body, [ts], 33.4, 126.5) == [(datetime(2026, 12, 21, 22), ts, 0.0)]
    with pytest.raises(ValueError):
        parse_points(body, [ts], 33.4, 127.5)
