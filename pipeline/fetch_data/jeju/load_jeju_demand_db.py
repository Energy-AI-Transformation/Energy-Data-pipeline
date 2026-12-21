"""
제주 수급(5분) CSV → demand-postgres `jeju_supply_demand` 테이블 적재.

목적: energy_hub가 이 테이블을 **FDW로 소비**(육지 demand_5min과 동일 패턴)하게 하여
CSV→수동 ETL 없이 실시간으로 유지한다. (jeju_realtime_collect가 5분마다 CSV를 갱신 → 이 로더가 DB로 동기화)

- 전체 백필:   run()                 # 모든 월 CSV
- 10분 동기화: run(months_back=2)    # 전월 지연·보정도 재반영(멱등 UPSERT)

ENERGY_DB1=1 이면 DB1(energy_timeseries) 의 timeseries.jeju_supply_demand_5min 에 쓴다.
시간별 수요·연료원별 거래량 CSV 도 load_hourly 로 DB1 에 쓴다(옛 DB 에서는 energy_hub ETL 몫이었다).
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

from pipeline.fetch_data.common.logger import get_logger

logger = get_logger(__name__)

SUKUB_DIR = Path("/mnt/iscsi-renewable/jeju_data/sukub")
# DB 접속은 DEMAND_DB_URL 필수 (호스트 실행이면 localhost:5433 으로 지정)

_COLS = ["ts", "supply_mw", "demand_mw", "renewable_total_mw", "solar_mw", "wind_mw"]

DDL = """
CREATE TABLE IF NOT EXISTS jeju_supply_demand (
    ts                 timestamp PRIMARY KEY,
    supply_mw          double precision,
    demand_mw          double precision,
    renewable_total_mw double precision,
    solar_mw           double precision,
    wind_mw            double precision
);
COMMENT ON TABLE jeju_supply_demand IS '제주 계통수급 5분 (KPX). energy_hub가 FDW로 소비';
"""

_UPSERT_SQL = """
    INSERT INTO {table} (ts, supply_mw, demand_mw, renewable_total_mw, solar_mw, wind_mw)
    VALUES (:ts, :supply_mw, :demand_mw, :renewable_total_mw, :solar_mw, :wind_mw)
    ON CONFLICT (ts) DO UPDATE SET
        supply_mw = EXCLUDED.supply_mw,
        demand_mw = EXCLUDED.demand_mw,
        renewable_total_mw = EXCLUDED.renewable_total_mw,
        solar_mw = EXCLUDED.solar_mw,
        wind_mw = EXCLUDED.wind_mw
"""

# DB1 시간별 테이블: 값 컬럼과 upsert
_HOURLY = {
    "jeju_demand_1h": ("demand_mw", """
        INSERT INTO timeseries.jeju_demand_1h (ts, demand_mw, source)
        VALUES (:timestamp, :demand_mw, :source)
        ON CONFLICT (ts) DO UPDATE SET demand_mw = EXCLUDED.demand_mw, source = EXCLUDED.source
    """),
    "jeju_generation_mix_1h": ("gen_mwh", """
        INSERT INTO timeseries.jeju_generation_mix_1h (ts, fuel_type, gen_mwh)
        VALUES (:timestamp, :fuel_type, :gen_mwh)
        ON CONFLICT (ts, fuel_type) DO UPDATE SET gen_mwh = EXCLUDED.gen_mwh
    """),
}


def _read_sukub(months_back=None) -> pd.DataFrame:
    files = sorted(SUKUB_DIR.glob("jeju_sukub_*.csv"))
    if not files:
        raise FileNotFoundError(f"sukub CSV 없음: {SUKUB_DIR}")
    if months_back:
        files = files[-months_back:]
    df = pd.concat([pd.read_csv(f, encoding="utf-8-sig") for f in files], ignore_index=True)
    df["ts"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["ts"]).drop_duplicates(subset=["ts"], keep="last")
    return df[_COLS].replace({np.nan: None})


def run(db_url: str | None = None, months_back: int | None = None) -> int:
    """제주 수급 CSV를 demand DB로 upsert. 적재 행수 반환."""
    url = db_url or os.environ["DEMAND_DB_URL"]
    engine = create_engine(url)
    df = _read_sukub(months_back)
    records = df.to_dict("records")
    db1 = os.getenv("ENERGY_DB1") == "1"
    table = "timeseries.jeju_supply_demand_5min" if db1 else "jeju_supply_demand"
    upsert = text(_UPSERT_SQL.format(table=table))
    with engine.begin() as conn:
        if not db1:
            conn.execute(text(DDL))
        for i in range(0, len(records), 5000):
            conn.execute(upsert, records[i:i + 5000])
    logger.info(f"{table} upsert 완료: {len(records)}행 (months_back={months_back})")
    return len(records)


def load_hourly(table: str, paths: list[str], db_url: str | None = None) -> int:
    """수집기가 저장한 시간별 CSV 를 DB1 에 upsert. 값이 빈 행은 기존 값을 지우지 않게 건너뛴다."""
    if not paths:
        return 0
    value, sql = _HOURLY[table]
    statement = text(sql)
    engine = create_engine(db_url or os.environ["DEMAND_DB_URL"])
    total = 0
    with engine.begin() as conn:
        for path in paths:
            df = pd.read_csv(path, encoding="utf-8-sig")
            df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
            df = df.dropna(subset=["timestamp", value])
            records = df.astype(object).where(df.notna(), None).to_dict("records")
            for i in range(0, len(records), 5000):
                conn.execute(statement, records[i:i + 5000])
            total += len(records)
    logger.info(f"timeseries.{table} upsert 완료: {total}행")
    return total


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="제주 수급 CSV → demand DB 적재")
    ap.add_argument("--months-back", type=int, default=None, help="최근 N개월만(없으면 전체)")
    ap.add_argument("--db-url", default=None)
    args = ap.parse_args()
    print("적재 행수:", run(db_url=args.db_url, months_back=args.months_back))
