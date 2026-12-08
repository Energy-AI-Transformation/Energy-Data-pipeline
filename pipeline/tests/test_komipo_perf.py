"""중부 DB+원본 합집합 커서와 전체 이력 이상치 기준을 고정한다."""
from datetime import date
from unittest.mock import MagicMock

import pandas as pd
import pytest
import sqlalchemy

from pipeline.fetch_data.common import db_base
from pipeline.fetch_data.komipo import collect, load


@pytest.fixture
def db_cursor(monkeypatch):
    dates = {
        f"{name}발전본부": {date(2025, 12, 30), date(2026, 1, 3), date(2026, 1, 4)}
        for name in collect.STATIONS.values()
    }
    queries = []

    def execute(statement, params=None):
        sql = str(statement)
        params = params or {}
        queries.append(sql)
        if "MAX(" in sql.upper():
            rows = [(site, max(days)) for site, days in dates.items()]
        elif "p.site_name," in sql:
            rows = [(site, day) for site, days in dates.items() for day in sorted(days)
                    if (not params.get("start") or day >= params["start"])
                    and (not params.get("stop") or day < params["stop"])]
        else:
            rows = [(day,) for day in sorted(dates[params["site"]])]
        result = MagicMock()
        result.fetchall.return_value = rows
        return result

    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.side_effect = execute
    monkeypatch.setattr(sqlalchemy, "create_engine", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(db_base, "get_engine", lambda: engine)
    if hasattr(collect, "get_engine"):
        monkeypatch.setattr(collect, "get_engine", lambda: engine)
    return dates, queries


def _frame(site, timestamps, powers=None):
    return pd.DataFrame({
        "siteterm": site, "unitterm": "태양광 1호기",
        "timestamp": pd.to_datetime(timestamps),
        "daypower": powers if powers is not None else [1.0] * len(timestamps),
    })


def test_pending_dates_preserve_db_parquet_union(monkeypatch, tmp_path, db_cursor):
    dates, queries = db_cursor
    requested = []
    start, end = date(2025, 12, 30), date(2026, 1, 5)
    for station, name in collect.STATIONS.items():
        site = f"{name}발전본부"
        _frame(site, ["2025-12-31 12:00"]).to_parquet(tmp_path / f"{station}_2025.parquet")
        _frame(site, ["2026-01-01 12:00"]).to_parquet(tmp_path / f"{station}_2026.parquet")

    async def fetch(_session, station, day):
        requested.append((station, day))
        return []

    monkeypatch.setattr(collect, "fetch_day", fetch)
    assert collect.run(start, end, 100, tmp_path) == 10
    expected = [(station, day) for station, name in collect.STATIONS.items()
                for day in collect.pending_days(start, end, dates[f"{name}발전본부"] |
                                                {date(2025, 12, 31), date(2026, 1, 1)})]
    assert requested == expected
    assert {day for _, day in requested} == {date(2026, 1, 1), date(2026, 1, 5)}
    print(f"수집 DB 쿼리: {len(queries)}회")
    assert len(queries) == 1


def test_collect_preserves_untouched_year_and_existing_rows(monkeypatch, tmp_path, db_cursor):
    old = _frame("보령발전본부", ["2024-01-01 12:00"])
    current = _frame("보령발전본부", ["2026-01-02 12:00"])
    old_path, current_path = tmp_path / "8509_2024.parquet", tmp_path / "8509_2026.parquet"
    old.to_parquet(old_path, index=False)
    current.to_parquet(current_path, index=False)
    writes = []
    reads = []
    original_write = pd.DataFrame.to_parquet
    original_read = pd.read_parquet

    def write(frame, path, **kwargs):
        writes.append(path.name)
        return original_write(frame, path, **kwargs)

    def read(path, **kwargs):
        reads.append(path.name)
        return original_read(path, **kwargs)

    async def fetch(*_args):
        return [{"siteterm": "보령발전본부", "unitterm": "태양광 1호기",
                 "gathdtm": "2026-01-06 12:00", "daypower": "2"}]

    monkeypatch.setattr(pd.DataFrame, "to_parquet", write)
    monkeypatch.setattr(pd, "read_parquet", read)
    monkeypatch.setattr(collect, "fetch_day", fetch)
    collect.run(date(2026, 1, 5), date(2026, 1, 5), 1, tmp_path, {"8509": "보령"})
    assert reads == ["8509_2026.parquet"]
    pd.testing.assert_frame_equal(pd.read_parquet(old_path), old)
    assert pd.read_parquet(current_path)["daypower"].tolist() == [1.0, 2.0]
    print(f"연도 parquet 쓰기: {len(writes)}회")
    assert writes == ["8509_2026.parquet"]


def test_latest_dates_one_grouped_query(db_cursor):
    dates, queries = db_cursor
    assert collect.db_latest_dates() == {
        name: max(dates[f"{name}발전본부"]) for name in collect.STATIONS.values()
    }
    assert len(queries) == 1
    assert "GROUP BY p.site_name" in queries[0]


def test_db_failure_falls_back_to_parquet(monkeypatch, tmp_path):
    def unavailable():
        raise RuntimeError("DB 연결 불가")

    monkeypatch.setattr(collect, "get_engine", unavailable)
    have = collect.db_dates(date(2025, 12, 31), date(2026, 1, 1))
    assert all(not days for days in have.values())
    # 신선도 확인은 DB 장애를 "늦음"으로 바꾸지 않고 원인 그대로 올린다.
    with pytest.raises(RuntimeError, match="DB 연결 불가"):
        collect.db_latest_dates()
    for timestamp in ("2025-12-31", "2026-01-01"):
        _frame("보령발전본부", [timestamp]).to_parquet(tmp_path / f"8509_{timestamp[:4]}.parquet")
    _, days = collect.load_existing(tmp_path, "8509", have["8509"], date(2025, 12, 31), date(2026, 1, 1))
    assert collect.pending_days(date(2025, 12, 31), date(2025, 12, 31), days) == []


@pytest.mark.parametrize("response_year", [2026, 2027])
def test_year_boundary_writes_only_response_year(monkeypatch, tmp_path, db_cursor, response_year):
    for year in (2025, 2026, 2027):
        _frame("보령발전본부", [f"{year}-01-02 12:00"]).to_parquet(tmp_path / f"8509_{year}.parquet")
    before = {path: path.read_bytes() for path in tmp_path.glob("*.parquet")}

    async def fetch(*_args):
        return [{"siteterm": "보령발전본부", "unitterm": "태양광 1호기",
                 "gathdtm": f"{response_year}-01-01 12:00", "daypower": "2"}]

    monkeypatch.setattr(collect, "fetch_day", fetch)
    collect.run(date(2025, 12, 31), date(2025, 12, 31), 1, tmp_path, {"8509": "보령"})
    for path, original in before.items():
        if path.stem.endswith(str(response_year)):
            assert len(pd.read_parquet(path)) == 2
        else:
            assert path.read_bytes() == original


def test_since_keeps_full_history_spike_threshold(monkeypatch):
    historical = _frame("보령발전본부", pd.date_range("2024-01-01 12:00", periods=100, freq="D"), [10.0] * 100)
    recent = _frame("보령발전본부", ["2026-01-01 12:00", "2026-01-02 12:00", "2026-01-02 23:00"], [100.0, 5.0, 1.0])
    raw = pd.concat([historical, recent], ignore_index=True)
    since = pd.Timestamp("2026-01-01")
    full, _ = load.clean(raw)
    expected = full[full["timestamp"] >= since]
    pd.testing.assert_frame_equal(load.clean(raw, since=since)[0], expected)
    assert pd.isna(expected.iloc[0]["gen_kwh"])
    assert pd.isna(expected.iloc[-1]["gen_kwh"])
    assert load.clean(recent)[0].iloc[0]["gen_kwh"] == 100.0
    captured = []
    engine = MagicMock()
    conn = engine.begin.return_value.__enter__.return_value
    conn.execute.return_value.scalar.return_value = 1

    def execute(sql, params):
        if sql is load._INSERT:
            captured.extend(params)
        result = MagicMock()
        result.scalar.return_value = 1
        return result

    conn.execute.side_effect = execute
    monkeypatch.setattr(load, "read_all", lambda: raw.copy())
    monkeypatch.setattr(load, "get_engine", lambda: engine)
    assert load.run(since=since) == len(expected)
    assert [(r["ts"], r["kwh"]) for r in captured] == [
        (t, None if pd.isna(v) else v) for t, v in zip(expected["timestamp"], expected["gen_kwh"])
    ]
