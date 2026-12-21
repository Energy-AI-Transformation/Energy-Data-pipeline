"""KPX 전국 발전원별 5분 출력의 실시간·과거 비동기 수집기.

KPX 실시간 페이지는 당일치를, powerSource.es는 지정일 과거 자료를 제공한다.
실제 관측 시각과 요청 슬롯이 같은 값만 사용하고 공개 이전 항목은 NULL로 저장한다.
시각은 KST naive이며 PPA·BTM은 KPX 추정 출력이다.

실행:
    uv run python -m pipeline.fetch_data.demand.genmix_collect
    uv run python -m pipeline.fetch_data.demand.genmix_collect --start-date 2022-01-01 --end-date 2022-12-31
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import aiohttp

from pipeline.fetch_data.common.logger import get_logger
from pipeline.fetch_data.demand.collect import request_with_retry
from pipeline.fetch_data.demand.database import get_demand_engine, upsert_gen_mix_5min

logger = get_logger(__name__)

URL = "https://new.kpx.or.kr/powerinfoSubmain.es?mid=a10606030000"
HISTORY_URL = "https://www.kpx.or.kr/powerSource.es"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
HISTORY_CONCURRENCY = 6
PPA_BTM_START = date(2024, 11, 23)
DETAILED_RENEWABLE_START = date(2026, 7, 1)

_FIELDS = {
    "sunlight": "solar_market",
    "ppa": "solar_ppa",
    "btm": "solar_btm",
    "windPower": "wind",
    "nuclearPower": "nuclear",
    "gas": "gas",
    "totCoal": "coal_total",
    "localCoal": "coal_domestic",
    "oil": "oil",
    "waterPower": "hydro",
    "raisingWater": "pumped",
    "newRenewable": "renewable_total",
    "neweMw": "renewable_new",
    "reneweMw": "renewable_renew",
    "essMw": "ess",
}


def _num(value) -> float | None:
    try:
        number = float(str(value).replace(",", "").replace(" ", ""))
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def parse_records(html: str, expected_day: date | None = None) -> list[dict]:
    """KPX 페이지에서 실제 관측된 5분 출력만 추출한다."""
    match = re.search(r"var ictArr\s*=\s*(\[.*?\]);", html, re.S)
    if not match:
        raise RuntimeError("KPX 페이지에서 ictArr를 찾지 못했습니다.")

    records = {}
    for row in json.loads(match.group(1)):
        reg = str(row.get("regDate", "0")).strip()
        if not reg or reg == "0":
            continue
        timestamp = datetime.strptime(reg, "%Y-%m-%d %H:%M")
        if expected_day is not None and timestamp.date() != expected_day:
            continue
        if timestamp.minute % 5:
            raise ValueError(f"5분 간격이 아닌 관측 시각: {timestamp}")
        # 과거 조회에는 직전 관측값을 복사한 슬롯이 있다. 실제 관측 시각만 사용한다.
        slot = row.get("once")
        if slot is not None and str(slot) != timestamp.strftime("%Y%m%d%H%M%S"):
            continue
        rec = {"timestamp": timestamp}
        for src, col in _FIELDS.items():
            rec[col] = _num(row.get(src))
        if timestamp.date() < PPA_BTM_START:
            for column in ("solar_ppa", "solar_btm", "wind"):
                rec[column] = None
        if timestamp.date() < DETAILED_RENEWABLE_START:
            for column in ("renewable_new", "renewable_renew", "ess"):
                rec[column] = None
        if timestamp in records and records[timestamp] != rec:
            raise ValueError(f"동일 시각 관측값 충돌: {timestamp}")
        records[timestamp] = rec
    return sorted(records.values(), key=lambda row: row["timestamp"])


async def fetch_records(session: aiohttp.ClientSession, day: date | None = None) -> list[dict]:
    """실시간 또는 지정일 발전원별 발전량을 비동기로 조회한다."""
    url = URL
    if day is not None:
        params = {
            "mid": "a10606030000", "device": "chart",
            "view_sdate": day.isoformat(), "view_edate": day.isoformat(),
        }
        url = f"{HISTORY_URL}?{urlencode(params)}"
    raw = await request_with_retry(session, "GET", url, max_attempts=3)
    records = parse_records(raw.decode("utf-8", errors="replace"), expected_day=day)
    if not records:
        raise RuntimeError(f"KPX 발전원별 관측 데이터 없음: {day or '실시간'}")
    return records


async def run(db_url: str | None = None) -> int:
    """실시간 데이터를 받아 별도 파일 없이 DB에 반영한다."""
    engine = get_demand_engine(db_url)
    try:
        async with aiohttp.ClientSession(
            headers={"User-Agent": USER_AGENT}, timeout=aiohttp.ClientTimeout(total=60)
        ) as session:
            records = await fetch_records(session)
            count = await asyncio.to_thread(upsert_gen_mix_5min, engine, records)
        logger.info("[genmix] %s행 UPSERT (%s ~ %s)", count, records[0]["timestamp"], records[-1]["timestamp"])
        return count
    finally:
        await asyncio.to_thread(engine.dispose)


async def run_history(
    start_date: str | None = None,
    end_date: str | None = None,
    db_url: str | None = None,
) -> int:
    """과거 일별 자료를 병렬 조회하고 작은 묶음마다 DB에 반영한다.

    지정 기간이 없으면 어제까지 최근 3일을 다시 조회해 실시간 결측을 복구한다.
    """
    yesterday = datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(days=1)
    last = date.fromisoformat(end_date) if end_date else yesterday
    first = date.fromisoformat(start_date) if start_date else last - timedelta(days=2)
    if first > last or last > yesterday:
        raise ValueError("과거 수집 기간은 시작일 <= 종료일 <= 어제(KST)여야 합니다.")
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    engine = get_demand_engine(db_url)
    total = 0
    failures = []
    try:
        async with aiohttp.ClientSession(
            headers={"User-Agent": USER_AGENT}, timeout=aiohttp.ClientTimeout(total=60),
            connector=aiohttp.TCPConnector(limit=HISTORY_CONCURRENCY),
        ) as session:
            for offset in range(0, len(days), HISTORY_CONCURRENCY):
                batch = days[offset:offset + HISTORY_CONCURRENCY]
                results = await asyncio.gather(
                    *(fetch_records(session, day) for day in batch), return_exceptions=True
                )
                records = []
                for day, result in zip(batch, results):
                    if isinstance(result, BaseException):
                        failures.append(day.isoformat())
                        logger.warning("[genmix] %s 수집 실패: %s", day, result)
                    else:
                        records.extend(result)
                        if len(result) != 288:
                            logger.info("[genmix] %s 실제 5분 관측 %s/288건", day, len(result))
                if records:
                    total += await asyncio.to_thread(upsert_gen_mix_5min, engine, records)
                logger.info("[genmix] %s ~ %s 누적 %s행 UPSERT", batch[0], batch[-1], total)
        if failures:
            raise RuntimeError(f"과거 발전량 수집 실패 {len(failures)}일: {', '.join(failures)}")
        return total
    finally:
        await asyncio.to_thread(engine.dispose)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="KPX 전국 발전원별 5분 수집")
    ap.add_argument("--db-url", default=None)
    ap.add_argument("--start-date", default=None)
    ap.add_argument("--end-date", default=None)
    args = ap.parse_args()
    if args.start_date or args.end_date:
        count = asyncio.run(run_history(args.start_date, args.end_date, args.db_url))
    else:
        count = asyncio.run(run(db_url=args.db_url))
    print("적재 행수:", count)
