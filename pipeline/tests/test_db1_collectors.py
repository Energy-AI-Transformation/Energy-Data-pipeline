"""ENERGY_DB1=1 일 때 수요·ASOS·SMP·제주 수집기가 DB1(energy_timeseries) 로 쓰는지 확인한다.

DB 없이 엔진에 전달된 SQL 과 값만 본다. 기대값은 ops/sql/next/timeseries.sql 기준이다.
"""
import asyncio
from datetime import date, datetime

import pandas as pd
import pytest
from sqlalchemy.dialects import postgresql

from pipeline.fetch_data.demand import database as demand_db
from pipeline.fetch_data.demand.collect import prepare_records
from pipeline.fetch_data.jeju import load_jeju_demand_db as jeju
from pipeline.fetch_data.smp import _common as smp
from pipeline.fetch_data.smp import database as smp_db
from pipeline.fetch_data.smp import legacy_sync
from pipeline.fetch_data.weather import database as weather_db
from pipeline.prefect_flows import demand_flow, jeju_flow

TS = datetime(2026, 12, 1, 10)


class FakeEngine:
    """begin()/connect() 로 실행된 (SQL, 값) 을 모은다."""

    def __init__(self, stations=()):
        self.calls, self.stations = [], list(stations)

    def begin(self):
        return self

    connect = begin

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, statement, params=None):
        compiled = statement.compile(dialect=postgresql.dialect())
        self.calls.append((" ".join(str(compiled).split()), params or compiled.params))
        return self

    def all(self):
        return self.stations

    def scalar_one(self):
        return TS


@pytest.fixture
def db1(monkeypatch):
    monkeypatch.setenv("ENERGY_DB1", "1")


def test_demand_upsert_writes_db1_and_keeps_existing_value_for_missing_input(db1):
    engine = FakeEngine()
    records = prepare_records(pd.DataFrame({
        "기준일시": ["2026-12-01 10:00:00", "2026-12-01 10:05:00"],
        "현재수요(MW)": [70000.0, 70100.0],
        "공급능력(MW)": [90000.0, None],
    }))
    assert demand_db.upsert_demand_5min(engine, records) == 2
    (sql, params), = engine.calls
    assert sql.startswith("INSERT INTO timeseries.demand_5min (ts, ")
    assert "ON CONFLICT (ts)" in sql
    assert "created_at" not in sql
    assert params["timestamp_m0"] == TS
    assert params["current_supply_m1"] is None


def test_generation_mix_and_demand_cursor_use_db1(db1):
    engine = FakeEngine()
    demand_db.upsert_gen_mix_5min(
        engine, [{"timestamp": TS, **dict.fromkeys(demand_db.GEN_MIX_COLUMNS, 1.0)}])
    assert demand_db.get_last_5min_timestamp(engine) == TS
    assert engine.calls[0][0].startswith("INSERT INTO timeseries.generation_mix_5min (ts, ")
    assert "max(timeseries.demand_5min.ts)" in engine.calls[1][0]


def _asos(*stations):
    return pd.DataFrame({"date": TS, "station_name": stations, "temperature": 1.5})


def test_asos_is_keyed_by_station_id(db1):
    engine = FakeEngine(stations=[("서울", 108), ("부산", 159)])
    assert weather_db.load_asos_df(_asos("부산", "서울"), engine=engine) == 2
    sql, params = engine.calls[-1]
    assert sql.startswith("INSERT INTO timeseries.weather_asos_1h (")
    assert "ON CONFLICT (ts, station_id)" in sql
    assert "station_name" not in sql
    assert (params["station_id_m0"], params["station_id_m1"]) == (159, 108)


def test_asos_unknown_station_stops_before_any_write(db1):
    engine = FakeEngine(stations=[("서울", 108)])
    with pytest.raises(ValueError, match="없던지점"):
        weather_db.load_asos_df(_asos("서울", "없던지점"), engine=engine)
    assert not [sql for sql, _ in engine.calls if "INSERT" in sql]


def test_smp_upserts_use_db1_tables_and_region_codes(db1):
    engine = FakeEngine()
    smp.upsert_hourly(pd.DataFrame(
        {"timestamp": TS, "region": ["land", "jeju"], "price": [100.0, 90.0]}), engine=engine)
    smp.upsert_weighted_avg(pd.DataFrame(
        {"period_type": "daily", "period": date(2026, 12, 1), "region": ["land", "unified"],
         "weighted_avg": 1.0}), engine=engine)
    smp.upsert_realtime_jeju(pd.DataFrame(
        {"timestamp": [TS], "region": "jeju", "price": -5.0, "is_confirmed": True}), engine=engine)
    hourly, average, realtime = engine.calls
    assert hourly[0].startswith("INSERT INTO timeseries.smp_1h (ts, region, price)")
    assert [row["region"] for row in hourly[1]] == ["mainland", "jeju"]
    assert average[0].startswith("INSERT INTO timeseries.smp_weighted_avg")
    assert [row["region"] for row in average[1]] == ["mainland", "unified"]
    assert realtime[0].startswith(
        "INSERT INTO timeseries.smp_jeju_realtime_15min (ts, price, is_confirmed)")


@pytest.mark.parametrize(("table", "upsert", "row"), [
    ("smp_hourly", smp.upsert_hourly, {"timestamp": TS, "region": "land", "price": 1.0}),
    ("smp_weighted_avg", smp.upsert_weighted_avg,
     {"period_type": "daily", "period": date(2026, 12, 1), "region": "land",
      "price_type": "smp", "weighted_avg": 1.0}),
])
def test_legacy_backup_reads_db1_but_writes_old_schema(db1, monkeypatch, table, upsert, row):
    reads, target = [], FakeEngine()
    monkeypatch.setattr(legacy_sync.C, "get_max_timestamp", lambda *args: TS)
    monkeypatch.setattr(legacy_sync.pd, "read_sql",
                        lambda sql, *args, **kwargs: reads.append(str(sql)) or pd.DataFrame([row]))
    assert legacy_sync._sync_table(None, target, table, upsert, table == "smp_hourly") == 1
    assert "FROM timeseries.smp_" in reads[0] and "WHEN 'mainland' THEN 'land'" in reads[0]
    sql, rows = target.calls[0]
    assert sql.startswith(f"INSERT INTO {table} ")
    assert rows[0]["region"] == "land"


def test_table_creation_is_refused_on_db1(db1):
    for init_db in (smp_db.init_db, weather_db.init_db):
        with pytest.raises(RuntimeError, match="timeseries.sql"):
            init_db()


@pytest.mark.parametrize(("flag", "table", "creates"), [
    ("1", "timeseries.jeju_supply_demand_5min", False),
    ("0", "jeju_supply_demand", True),
])
def test_jeju_supply_demand_target_and_ddl(monkeypatch, tmp_path, flag, table, creates):
    monkeypatch.setenv("ENERGY_DB1", flag)
    pd.DataFrame([{"timestamp": TS, **dict.fromkeys(jeju._COLS[1:], 1.0)}]).to_csv(
        tmp_path / "jeju_sukub_202612.csv", index=False)
    engine = FakeEngine()
    monkeypatch.setattr(jeju, "SUKUB_DIR", tmp_path)
    monkeypatch.setattr(jeju, "create_engine", lambda url: engine)
    assert jeju.run(db_url="unused") == 1
    assert engine.calls[-1][0].startswith(f"INSERT INTO {table} (ts, ")
    assert any("CREATE TABLE" in sql for sql, _ in engine.calls) is creates


@pytest.mark.parametrize(("table", "frame"), [
    ("jeju_demand_1h", {"timestamp": [TS, TS], "demand_mw": [600.0, None], "source": "datagokr"}),
    ("jeju_generation_mix_1h", {"timestamp": [TS, TS], "fuel_type": ["wind", "lng"], "gen_mwh": [5.0, None]}),
])
def test_jeju_hourly_csv_loads_only_rows_with_values(monkeypatch, tmp_path, table, frame):
    path = tmp_path / "year.csv"
    pd.DataFrame(frame).to_csv(path, index=False, encoding="utf-8-sig")
    engine = FakeEngine()
    monkeypatch.setattr(jeju, "create_engine", lambda url: engine)
    assert jeju.load_hourly(table, [str(path)], db_url="unused") == 1
    (sql, rows), = engine.calls
    assert sql.startswith(f"INSERT INTO timeseries.{table} (ts, ")
    assert rows[0]["timestamp"] == TS


@pytest.mark.parametrize("flag", ["1", None])
def test_jeju_hourly_flows_load_db1_only_with_flag(monkeypatch, flag):
    monkeypatch.delenv("ENERGY_DB1", raising=False)
    if flag:
        monkeypatch.setenv("ENERGY_DB1", flag)
    loaded = []
    monkeypatch.setattr(jeju_flow, "collect_jeju_gen", lambda: ["gen.csv"])
    monkeypatch.setattr(jeju_flow, "collect_jeju_demand", lambda from_sukub: ["demand.csv"])
    monkeypatch.setattr(jeju_flow, "load_hourly_to_db1", lambda *args: loaded.append(args))
    jeju_flow.jeju_gen_monthly_flow.fn()
    jeju_flow.jeju_demand_flow.fn()
    assert loaded == ([("jeju_generation_mix_1h", ["gen.csv"]), ("jeju_demand_1h", ["demand.csv"])]
                      if flag else [])


def test_demand_flow_skips_hourly_write_on_db1_even_when_forced(db1, monkeypatch):
    async def collect(engine):
        return 12

    def forbidden(*args, **kwargs):
        raise AssertionError("DB1 에서 demand_weather_1h 를 쓰면 안 된다")

    monkeypatch.setattr(demand_flow, "get_demand_engine", lambda: "engine")
    monkeypatch.setattr(demand_flow, "run_demand_collection_task", collect)
    monkeypatch.setattr(demand_flow, "run_hourly_aggregation_task", forbidden)
    monkeypatch.setattr(demand_flow, "refresh_demand_views", forbidden)
    assert asyncio.run(demand_flow.unified_demand_collection_flow.fn(force_hourly=True)) == {
        "demand_5min": 12, "demand_weather_1h": 0}
