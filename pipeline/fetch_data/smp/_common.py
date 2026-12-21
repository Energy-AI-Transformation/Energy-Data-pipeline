"""SMP 모듈 공통 헬퍼: 값 파싱, upsert, 증분 시작점 계산."""

from __future__ import annotations

import math
import os
from datetime import datetime
from typing import List, Optional

import pandas as pd
from sqlalchemy import create_engine, text

from pipeline.fetch_data.common.db_utils import resolve_db_url
from pipeline.fetch_data.common.logger import get_logger

logger = get_logger(__name__)

BATCH_SIZE = 5000


def use_db1() -> bool:
    """ENERGY_DB1=1 이면 DB1(energy_timeseries) 의 timeseries 스키마를 쓴다."""
    return os.getenv("ENERGY_DB1") == "1"


def _db1_region(df: pd.DataFrame) -> pd.DataFrame:
    """DB1 지역 코드는 land 대신 mainland 다 (catalog.region)."""
    return df.assign(region=df["region"].replace({"land": "mainland"}))


def parse_price(raw: Optional[str]) -> Optional[float]:
    """KPX 셀 텍스트를 float로 변환. 숫자가 아니면(플레이스홀더 등) None."""
    if raw is None:
        return None
    s = str(raw).replace(",", "").strip()
    if not s:
        return None
    try:
        value = float(s)
        return value if math.isfinite(value) else None
    except ValueError:
        return None  # "확정가격은 D+1일..." 같은 플레이스홀더


def get_engine_for(db_url: Optional[str] = None):
    """적재용 엔진(도커/호스트 자동 전환). seobu/wind와 동일 헬퍼 사용."""
    resolved = resolve_db_url(db_url)
    if not resolved:
        raise RuntimeError("DB_URL이 설정되지 않았습니다.")
    return create_engine(resolved)


def _upsert(engine, sql: str, records: List[dict], label: str) -> int:
    """배치 upsert 공통 루틴."""
    if not records:
        logger.info(f"[DB] {label}: 적재할 데이터 없음")
        return 0
    stmt = text(sql)
    total = 0
    with engine.begin() as conn:
        for i in range(0, len(records), BATCH_SIZE):
            batch = records[i : i + BATCH_SIZE]
            conn.execute(stmt, batch)
            total += len(batch)
    logger.info(f"[DB] {label}: {total}행 upsert 완료")
    return total


def upsert_hourly(
    df: pd.DataFrame, db_url: Optional[str] = None, engine=None, db1: Optional[bool] = None
) -> int:
    """smp_hourly upsert. df 컬럼: timestamp, region, price.

    db1: 대상이 DB1 인지. 생략하면 ENERGY_DB1 을 따른다(아래 두 upsert 도 같다).
    """
    if df.empty:
        return 0
    engine = engine or get_engine_for(db_url)
    sql = """
        INSERT INTO smp_hourly (timestamp, region, price)
        VALUES (:timestamp, :region, :price)
        ON CONFLICT (timestamp, region)
        DO UPDATE SET price = EXCLUDED.price
    """
    if use_db1() if db1 is None else db1:
        df = _db1_region(df)
        sql = """
            INSERT INTO timeseries.smp_1h (ts, region, price)
            VALUES (:timestamp, :region, :price)
            ON CONFLICT (region, ts)
            DO UPDATE SET price = EXCLUDED.price
        """
    records = df[["timestamp", "region", "price"]].to_dict("records")
    return _upsert(engine, sql, records, "smp_hourly")


def upsert_weighted_avg(
    df: pd.DataFrame, db_url: Optional[str] = None, engine=None, db1: Optional[bool] = None
) -> int:
    """smp_weighted_avg upsert. df 컬럼: period_type, period, region, price_type, weighted_avg.

    price_type 미지정 시 'smp'로 채운다(하위호환).
    """
    if df.empty:
        return 0
    engine = engine or get_engine_for(db_url)
    if "price_type" not in df.columns:
        df = df.copy()
        df["price_type"] = "smp"
    sql = """
        INSERT INTO smp_weighted_avg
            (period_type, period, region, price_type, weighted_avg)
        VALUES (:period_type, :period, :region, :price_type, :weighted_avg)
        ON CONFLICT (period_type, period, region, price_type)
        DO UPDATE SET weighted_avg = EXCLUDED.weighted_avg
    """
    if use_db1() if db1 is None else db1:
        df = _db1_region(df)
        sql = sql.replace("INTO smp_weighted_avg", "INTO timeseries.smp_weighted_avg")
    records = df[
        ["period_type", "period", "region", "price_type", "weighted_avg"]
    ].to_dict("records")
    return _upsert(engine, sql, records, "smp_weighted_avg")


def upsert_realtime_jeju(
    df: pd.DataFrame, db_url: Optional[str] = None, engine=None, db1: Optional[bool] = None
) -> int:
    """smp_realtime_jeju upsert. df 컬럼: timestamp, region, price, is_confirmed."""
    if df.empty:
        return 0
    engine = engine or get_engine_for(db_url)
    sql = """
        INSERT INTO smp_realtime_jeju (timestamp, region, price, is_confirmed)
        VALUES (:timestamp, :region, :price, :is_confirmed)
        ON CONFLICT (timestamp, region)
        DO UPDATE SET
            price = EXCLUDED.price,
            is_confirmed = EXCLUDED.is_confirmed
    """
    if use_db1() if db1 is None else db1:
        sql = """
            INSERT INTO timeseries.smp_jeju_realtime_15min (ts, price, is_confirmed)
            VALUES (:timestamp, :price, :is_confirmed)
            ON CONFLICT (ts)
            DO UPDATE SET
                price = EXCLUDED.price,
                is_confirmed = EXCLUDED.is_confirmed
        """
    records = df[["timestamp", "region", "price", "is_confirmed"]].to_dict("records")
    return _upsert(engine, sql, records, "smp_realtime_jeju")


def get_max_timestamp(engine, table: str, region: Optional[str] = None) -> Optional[datetime]:
    """테이블(또는 region)의 최신 timestamp를 반환. 없으면 None."""
    q = f"SELECT max(timestamp) FROM {table}"
    params = {}
    if region is not None:
        q += " WHERE region = :region"
        params["region"] = region
    try:
        with engine.connect() as conn:
            return conn.execute(text(q), params).scalar()
    except Exception as e:  # noqa: BLE001  (테이블 미생성 등)
        logger.info(f"[DB] {table} max(timestamp) 조회 실패(테이블 없음 가능): {e}")
        return None
