"""ENERGY_DB1=1 발전 수집 경로. 기대 동작은 DB-PRD/02, 스키마는 ops/sql/next/timeseries.sql.

기본은 메모리 sqlite. DB1_TEST_URL 에 **버려도 되는** 로컬 DB(이름 db1_test, timeseries.sql 적용)의
관리자 주소를 주면 실제 DDL 과 timeseries_writer 권한으로 같은 시험을 돌린다. 시험마다 비운다.
"""
import os
import sqlite3
from datetime import date, datetime

import pandas as pd
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url

from pipeline.fetch_data.common import generation_core as core
from pipeline.fetch_data.gen import load_gen
from pipeline.fetch_data.komipo import collect as komipo_collect, load as komipo_load
from pipeline.fetch_data.pv import ewp_collect, nambu_state

PG_URL = os.getenv("DB1_TEST_URL")
needs_pg = pytest.mark.skipif(not PG_URL, reason="DB1_TEST_URL 없음 (PostgreSQL 날짜 함수 사용)")

SQLITE_DDL = """
CREATE TABLE catalog.site (site_id INTEGER PRIMARY KEY, site_name TEXT, fuel_type TEXT, operator TEXT, region TEXT);
CREATE TABLE catalog.unit (unit_id INTEGER PRIMARY KEY, site_id INT, unit_no TEXT, official_code TEXT);
CREATE TABLE catalog.unit_collector_key (operator TEXT, collector_key TEXT, source_unit_no TEXT, unit_id INT,
    PRIMARY KEY (operator, collector_key, source_unit_no));
CREATE TABLE timeseries.generation_1h (unit_id INT, ts TIMESTAMP, gen_kwh REAL, source TEXT NOT NULL,
    PRIMARY KEY (unit_id, ts));
"""
# 실제 plants 값에서 뽑은 (site_id, 이름, 발전원, 운영사, 지역)
SITES = [(1, "영흥 풍력", "wind", "namdong", "mainland"), (2, "영흥 석탄", "coal", "namdong", "mainland"),
         (3, "영동 바이오매스", "biomass", "namdong", "mainland"), (4, "영흥 태양광", "solar", "namdong", "mainland"),
         (5, "신인천 태양광", "solar", "nambu", "mainland"), (6, "제주 태양광", "solar", "jungbu", "jeju"),
         (7, "보령 태양광", "solar", "jungbu", "mainland"), (8, "동해 태양광", "solar", "dongseo", "mainland")]
# (unit_id, site_id, 새 unit_no, official_code)
UNITS = [(46, 1, "1", None), (76, 2, "3", None), (72, 3, "1", None), (20, 4, "#3_1", None), (1, 5, "소내", "8760"),
         (1587, 5, "소내 4", None), (1633, 6, "2", None), (1622, 7, "1", None), (564, 8, "1", None)]
# (operator, 옛 source_key, 옛 unit_no, unit_id). 제주 2호기는 옛 이름과 새 이름이 모두 1633 이다.
KEYS = [("namdong", "영흥풍력_1", "1", 46), ("namdong", "영흥_3", "1", 76), ("namdong", "영동_1", "1", 72),
        ("namdong", "영흥태양광-#3_1", "1", 20), ("nambu", "sinincheon-onsite", "1", 1),
        ("nambu", "samcheok-onsite", "4", 1587), ("jungbu", "jeju-pv-2", "1", 1633),
        ("jungbu", "jeju-hq-pv-2", "1", 1633), ("jungbu", "boryeong-pv-1", "1", 1622),
        ("dongseo", "동해바이오화력본부-태양광", "1", 564)]


@pytest.fixture
def db1(monkeypatch):
    monkeypatch.setenv("ENERGY_DB1", "1")
    if PG_URL:
        url = make_url(PG_URL)
        assert url.database == "db1_test" and url.host in ("localhost", "127.0.0.1"), "버려도 되는 시험 DB 만 허용"
        admin = create_engine(url)
        with admin.begin() as c:
            c.execute(text("TRUNCATE catalog.site CASCADE"))
        engine = create_engine(url, connect_args={"options": "-c role=timeseries_writer"})
        overriding = "OVERRIDING SYSTEM VALUE"
    else:
        sqlite3.register_adapter(pd.Timestamp, str)
        admin = engine = create_engine("sqlite://")
        overriding = ""

        @event.listens_for(engine, "connect")
        def attach(raw, _):
            raw.execute("ATTACH ':memory:' AS catalog")
            raw.execute("ATTACH ':memory:' AS timeseries")
            raw.executescript(SQLITE_DDL)

    with admin.begin() as c:
        for table, cols, rows in [
            ("site", "site_id,site_name,fuel_type,operator,region", SITES),
            ("unit", "unit_id,site_id,unit_no,official_code", UNITS),
            ("unit_collector_key", "operator,collector_key,source_unit_no,unit_id", KEYS),
        ]:
            names = cols.split(",")
            c.execute(text(f"INSERT INTO catalog.{table} ({cols}) {overriding if table != 'unit_collector_key' else ''} "
                           f"VALUES ({','.join(':' + n for n in names)})"), [dict(zip(names, r)) for r in rows])
    yield engine
    engine.dispose()
    admin.dispose()


def put(engine, unit_id, ts, kwh, source):
    with engine.begin() as c:
        c.execute(text("INSERT INTO timeseries.generation_1h (unit_id,ts,gen_kwh,source) VALUES (:u,:t,:k,:s)"),
                  {"u": unit_id, "t": str(pd.Timestamp(ts)), "k": kwh, "s": source})


def stored(engine):
    with engine.connect() as c:
        return [(u, pd.Timestamp(t), k, s) for u, t, k, s in c.execute(text(
            "SELECT unit_id, ts, gen_kwh, source FROM timeseries.generation_1h ORDER BY unit_id, ts"))]


def frame(name, values, start="2026-06-15", **extra):
    return pd.DataFrame({"timestamp": pd.date_range(start, periods=len(values), freq="h"),
                         "plant_name": name, "generation": values, **extra})


def test_원천이름의_공백은_collector_key_규칙으로_맞추고_두번_적재해도_같다(db1):
    put(db1, 20, "2026-06-15 00:00", 99.0, "backfill")
    for _ in range(2):
        assert core.upsert_generation(frame(" 영흥태양광 #3_1 ", [1.5, None]), operator="namdong",
                                      fuel_type="solar", engine=db1) == 2
    assert stored(db1) == [(20, pd.Timestamp("2026-06-15 00:00"), 1.5, "api"),
                           (20, pd.Timestamp("2026-06-15 01:00"), None, "api")]


@pytest.mark.parametrize("name,operator,fuel,unit_no", [
    ("없는태양광", "namdong", "solar", "1"),
    ("sinincheon-onsite", "nambu", "solar", "2"),
    ("영흥_3", "namdong", "solar", "1"),       # 석탄 키를 태양광으로 적재
    ("영흥_3", "nambu", "coal", "1"),
])
def test_모르는_설비는_만들지_않고_한_행도_쓰지_않는다(db1, name, operator, fuel, unit_no):
    known = frame("영흥태양광 #3_1", [1.0], unit_no="1")
    with pytest.raises(RuntimeError, match="자동 생성하지 않는다"):
        core.upsert_generation(pd.concat([known, frame(name, [1.0], unit_no=unit_no)]),
                               operator=operator, fuel_type=fuel, engine=db1)
    assert stored(db1) == []
    with db1.connect() as c:
        assert c.execute(text("SELECT count(*) FROM catalog.unit")).scalar() == len(UNITS)


@pytest.mark.parametrize("category,name,unit_id", [
    ("wind", "영흥풍력_1", 46), ("thermal", "영흥_3", 76), ("thermal", "영동_1", 72)])
def test_남동_구간끝을_한_번만_당기고_backfill_이력은_남긴다(db1, tmp_path, category, name, unit_id):
    # 원천 1시, 24시 -> transform_gen 01:00, 다음날 00:00 -> DB1 00:00, 23:00
    pd.DataFrame({"timestamp": pd.to_datetime(["2026-06-15 01:00", "2026-06-16 00:00"]), "plant_name": name,
                  "generation": [11.0, 33.0]}).to_parquet(tmp_path / f"{category}_long.parquet")
    put(db1, unit_id, "2026-06-15 00:00", 1.0, "backfill")
    for _ in range(2):
        assert load_gen.load_category(db1, category, tmp_path) == 2
    assert stored(db1) == [(unit_id, pd.Timestamp("2026-06-15 00:00"), 11.0, "backfill"),
                           (unit_id, pd.Timestamp("2026-06-15 23:00"), 33.0, "api")]


def test_남동_태양광은_이미_구간시작이라_당기지_않는다(db1, tmp_path):
    from pipeline.fetch_data.pv import namdong_collect
    (tmp_path / "a.csv").write_text("발전구분,호기,일자,1시 발전량(KWh),24시 발전량(KWh)\n"
                                    "영흥태양광 #3_1,1,2026-06-15,11,33\n", encoding="utf-8")
    real, namdong_collect.create_engine = namdong_collect.create_engine, lambda _url: db1
    try:
        namdong_collect.load_namdong_to_db([tmp_path / "a.csv"], date(2026, 6, 15), date(2026, 6, 15), "sqlite://")
    finally:
        namdong_collect.create_engine = real
    assert [(t, k) for _, t, k, _ in stored(db1)] == [(pd.Timestamp("2026-06-15 00:00"), 11.0),
                                                      (pd.Timestamp("2026-06-15 23:00"), 33.0)]


def komipo_raw(rows):
    return pd.DataFrame(rows, columns=["siteterm", "unitterm", "timestamp", "daypower"]).assign(
        timestamp=lambda d: pd.to_datetime(d["timestamp"]))


def test_중부는_기존값을_지우지_않고_두_이름을_한_호기에_쌓는다(db1, monkeypatch):
    raw = komipo_raw([("제주발전본부", "태양광 2호기", "2024-07-31 12:00", 5.0),
                      ("제주발전본부", "제주 본부 태양광 2호기", "2024-08-01 12:00", 6.0)])
    monkeypatch.setattr(komipo_load, "read_all", lambda: raw)
    monkeypatch.setattr(komipo_load, "get_engine", lambda: db1)
    put(db1, 1633, "2024-07-31 18:00", 7.0, "file")     # 적재 구간 안이지만 원본 parquet 에는 없는 행
    assert komipo_load.run(dry=True) == 2
    assert len(stored(db1)) == 1
    assert komipo_load.run() == komipo_load.run() == 2
    assert stored(db1) == [(1633, pd.Timestamp("2024-07-31 12:00"), 5.0, "jungbu-api"),
                           (1633, pd.Timestamp("2024-07-31 18:00"), 7.0, "file"),
                           (1633, pd.Timestamp("2024-08-01 12:00"), 6.0, "jungbu-api")]


def test_중부_매핑이_빠진_설비가_있으면_전체를_취소한다(db1, monkeypatch):
    # 풍력은 태양광 다음에 처리된다. 앞서 쓴 태양광도 남지 않아야 한다.
    raw = komipo_raw([("보령발전본부", "태양광 1호기", "2026-06-15 12:00", 5.0),
                      ("제주발전본부", "상명풍력", "2026-06-15 12:00", 5.0)])
    monkeypatch.setattr(komipo_load, "read_all", lambda: raw)
    monkeypatch.setattr(komipo_load, "get_engine", lambda: db1)
    with pytest.raises(RuntimeError, match="sangmyeong-wind"):
        komipo_load.run()
    assert stored(db1) == []


def test_수집_커서는_운영사와_발전원별_최신일이다(db1):
    put(db1, 46, "2026-11-30 23:00", 1.0, "api")
    put(db1, 20, "2026-12-05 10:00", 1.0, "api")
    assert core.latest_generation_date(operator="namdong", fuel_type="wind", engine=db1) == date(2026, 11, 30)
    assert core.latest_generation_date(operator="namdong", fuel_type="solar", engine=db1) == date(2026, 12, 5)
    assert core.latest_generation_date(operator="nambu", fuel_type="solar", engine=db1) is None


def test_동서는_발전량만_쓰고_catalog_는_고치지_않는다(db1, monkeypatch):
    raw = pd.DataFrame([{"날짜": "2025-06-15", "설비용량(MW)": 9.9, "경도": 37.0, "위도": 129.0,
                         "발전기명": "동해바이오화력본부 태양광", "01시": "1,000", "24시": "2,000"}])
    monkeypatch.setattr(ewp_collect, "_download", lambda: raw)
    monkeypatch.setattr(ewp_collect, "resolve_db_url", lambda _url: "unused")
    monkeypatch.setattr(core, "get_engine", lambda _url: db1)
    monkeypatch.setattr(ewp_collect, "create_engine", lambda _url: pytest.fail("마스터 갱신 시도"))
    assert ewp_collect.run() == 2
    assert stored(db1) == [(564, pd.Timestamp("2025-06-15 00:00"), 1.0, "api"),
                           (564, pd.Timestamp("2025-06-15 23:00"), 2.0, "api")]


@needs_pg
def test_남부_대상은_원천_호기와_collector_key_로_돌아온다(db1):
    for hour in range(24):
        put(db1, 1, datetime(2026, 12, 18, hour), 1.0, "api")
    put(db1, 1, "2026-12-19 00:00", None, "api")
    target, = nambu_state.get_nambu_targets(db1)        # 공식 코드가 없는 1587 은 대상이 아니다
    assert target == {"plant_id": 1, "gencd": "8760", "hogi": 1, "plant_name": "sinincheon-onsite",
                      "last_dt": datetime(2026, 12, 19)}
    hours = nambu_state.get_hours_by_day(db1, [1], date(2026, 12, 17), date(2026, 12, 19))
    assert hours == {(1, date(2026, 12, 18)): 24, (1, date(2026, 12, 19)): 1}
    assert core.upsert_generation(frame(target["plant_name"], [2.0], "2026-12-19", unit_no=target["hogi"]),
                                  operator="nambu", fuel_type="solar", engine=db1) == 1
    assert stored(db1)[-1] == (1, pd.Timestamp("2026-12-19"), 2.0, "api")


@needs_pg
def test_중부_커서는_수집기_키로_관리_본부를_찾는다(db1, monkeypatch):
    monkeypatch.setattr(komipo_collect, "get_engine", lambda: db1)
    put(db1, 1633, "2026-12-18 12:00", 1.0, "jungbu-api")
    put(db1, 1622, "2026-12-19 23:00", 1.0, "jungbu-api")
    put(db1, 1622, "2026-12-21 00:00", 1.0, "jungbu-api")
    have = komipo_collect.db_dates(date(2026, 12, 18), date(2026, 12, 20))
    assert have == {"8509": {date(2026, 12, 19)}, "8420": set(), "8710": {date(2026, 12, 18)},
                    "9180": set(), "9830": set()}
    assert komipo_collect.db_latest_dates() == {"보령": date(2026, 12, 21), "인천": None,
                                                "제주": date(2026, 12, 18), "신보령": None, "세종": None}


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_값이_1이_아니면_기존_경로다(monkeypatch, value):
    monkeypatch.delenv("ENERGY_DB1", raising=False)
    if value is not None:
        monkeypatch.setenv("ENERGY_DB1", value)
    engine = create_engine("sqlite://")
    sqlite3.register_adapter(pd.Timestamp, str)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE plants (plant_id INT, plant_name TEXT, unit_no TEXT, operator TEXT, fuel_type TEXT)"))
        c.execute(text("CREATE TABLE generation (timestamp TIMESTAMP, plant_id INT, gen_kwh REAL, source TEXT, "
                       "PRIMARY KEY (timestamp, plant_id))"))
        c.execute(text("INSERT INTO plants VALUES (20,'영흥태양광 #3_1','1','namdong','solar')"))
    assert core.upsert_generation(frame("영흥태양광 #3_1", [1.5]), operator="namdong", fuel_type="solar", engine=engine) == 1
    with engine.connect() as c:
        assert c.execute(text("SELECT plant_id, gen_kwh, source FROM generation")).fetchall() == [(20, 1.5, "api")]
