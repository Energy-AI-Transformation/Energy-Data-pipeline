"""KOMIPO 비동기 수집기: 동시 호출 상한·예산·연속 실패 중단 (네트워크·DB 없이)."""
import asyncio
from datetime import date

import pandas as pd

from pipeline.fetch_data.komipo import collect

STATION = {"8509": "보령"}
START, END = date(2026, 1, 1), date(2026, 3, 1)      # 2일 간격 31개 조회일


def _rows(day):
    return [{"siteterm": "보령발전본부", "unitterm": "태양광 1호기",
             "gathdtm": f"{day} 12:09:00", "daypower": "1.0"}]


def _patch(monkeypatch, fake):
    monkeypatch.setattr(collect, "fetch_day", fake)
    monkeypatch.setattr(collect, "db_dates", lambda *_: {})
    monkeypatch.setattr(collect, "load_existing", lambda *_: (pd.DataFrame(), set()))


def test_budget_caps_calls_and_concurrency(monkeypatch, tmp_path):
    live = peak = 0

    async def fake(session, station, day):
        nonlocal live, peak
        live += 1; peak = max(peak, live)
        await asyncio.sleep(0.01)
        live -= 1
        return _rows(day)

    _patch(monkeypatch, fake)
    calls = collect.run(START, END, budget=10, out_dir=tmp_path, stations=STATION, concurrency=3)
    assert calls == 10          # 예산만큼만 부른다
    assert 1 < peak <= 3        # 실제로 동시에 불렀고, 상한은 넘지 않았다
    assert list(tmp_path.glob("8509_*.parquet"))


def test_consecutive_failures_stop_firing(monkeypatch, tmp_path):
    async def fake(session, station, day):
        await asyncio.sleep(0.01)
        raise RuntimeError("resultCode=22 요청제한 초과")

    _patch(monkeypatch, fake)
    calls = collect.run(START, END, budget=1000, out_dir=tmp_path, stations=STATION, concurrency=4)
    # 10회 연속 실패 후엔 쏘지 않는다 (이미 나간 동시 호출 수만큼은 더 갈 수 있다)
    assert collect.MAX_CONSECUTIVE_FAILS <= calls <= collect.MAX_CONSECUTIVE_FAILS + 4
    assert not list(tmp_path.glob("*.parquet"))


def test_no_data_days_write_nothing(monkeypatch, tmp_path):
    async def fake(session, station, day):
        return []                # resultCode=02 (그 날짜 데이터 없음)

    _patch(monkeypatch, fake)
    calls = collect.run(START, END, budget=1000, out_dir=tmp_path, stations=STATION)
    assert calls == len(collect.pending_days(START, END, set()))   # 전부 불렀고
    assert not list(tmp_path.glob("*.parquet"))                    # 실패도 아니라 중단 없이 끝났다
