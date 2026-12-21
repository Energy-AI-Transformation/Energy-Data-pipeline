from datetime import date, datetime, timezone

import pytest

from pipeline.prefect_flows.solar_irradiance_flow import parse_day


def test_day_parser_preserves_utc_kst_and_missing_values():
    day = date(2019, 7, 25)
    stamps = [f"20190725{h:02}00" for h in range(24)]
    header = "| " + " | ".join(["TMFC", "VAR", "LON", "LAT", *stamps]) + " |"
    values = ["0.0", "nan", "2.3"] + ["0.1"] * 21
    body = header + "\n| " + " | ".join([stamps[0], "AI-DSR", "126.6085", "37.5359", *values]) + " |"
    rows = parse_day(body, day, 37.5359, 126.6085)
    assert len(rows) == 24
    assert rows[0] == (datetime(2019, 7, 25, 9), datetime(2019, 7, 25, 0, tzinfo=timezone.utc), 0.0)
    assert rows[1][2] is None
    assert rows[2][2] == 2.3
    assert rows[-1][0] == datetime(2019, 7, 26, 8)
    with pytest.raises(ValueError):
        parse_day(body.replace("126.6085", "127.6085"), day, 37.5359, 126.6085)
    with pytest.raises(ValueError):
        parse_day(body.replace("126.6085", "nan"), day, 37.5359, 126.6085)
    with pytest.raises(ValueError):
        parse_day(body.replace("2.3", "-2.3"), day, 37.5359, 126.6085)
    with pytest.raises(ValueError):
        parse_day("<Error>", day, 37.5359, 126.6085)
