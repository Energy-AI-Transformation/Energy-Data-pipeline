import asyncio
import aiohttp
import os
import pandas as pd
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from urllib.parse import unquote

from pipeline.fetch_data.common.config import get_nambu_api_key
from pipeline.fetch_data.common.db_base import get_engine
from pipeline.fetch_data.common.logger import get_logger
from pipeline.fetch_data.common.utils import now_kst, parse_hour_column
from pipeline.fetch_data.constants import NamebuAPI
from pipeline.fetch_data.common.generation_core import upsert_generation
from pipeline.fetch_data.pv.nambu_state import (
    collection_start,
    get_hours_by_day,
    earliest_start,
    find_incomplete_days,
    get_nambu_targets,
)

logger = get_logger(__name__)

ENDPOINT = NamebuAPI.ENDPOINT

# 최근 N일은 매번 결손(24시간 미만) 여부를 확인해 되메운다.
HEAL_DAYS = int(os.getenv("NAMBU_HEAL_DAYS", "14"))

def _get_api_key() -> str:
    key = get_nambu_api_key()
    if not key:
        raise RuntimeError("NAMBU_API_KEY가 설정되어 있지 않습니다.")
    return key


def get_active_targets(engine_):
    """마지막 기록과 최근 결손을 기준으로 기존 수집 시작일을 유지한다."""
    today = now_kst().date()
    yesterday = today - timedelta(days=1)
    heal_start = today - timedelta(days=HEAL_DAYS)
    targets = [t for t in get_nambu_targets(engine_)
               if collection_start(t["last_dt"], 0, today) is not None]
    last_days = [t["last_dt"].date() for t in targets if t["last_dt"]]
    hours = get_hours_by_day(
        engine_, [t["plant_id"] for t in targets],
        min([heal_start, *last_days]), max([yesterday, *last_days]),
    )
    active_targets = []
    for target in targets:
        last_dt = target["last_dt"]
        count = hours.get((target["plant_id"], last_dt.date()), 0) if last_dt else 0
        start_dt = collection_start(last_dt, count, today)
        gaps = find_incomplete_days(hours, target["plant_id"], heal_start, yesterday)
        start_dt = earliest_start(start_dt, gaps)
        if start_dt.date() <= yesterday:
            active_targets.append({**target, "start_dt": start_dt})
    logger.info(f"총 {len(active_targets)}개 발전소가 활성 상태이며 수집 대상입니다.")
    return active_targets


def _parse_items(root):
    """일반 item 래퍼와 날짜별로 반복되는 items 응답을 모두 읽는다."""
    nodes = root.findall(".//item") or root.findall(".//items")
    return [{child.tag: child.text for child in node} for node in nodes if len(node)]


async def fetch_api_data(session, date_str, gencd, hogi, end_str=None):
    """API 호출 (strHoki 파라미터 사용)"""
    params = {
        "serviceKey": unquote(_get_api_key()), "pageNo": "1", "numOfRows": "100",
        "strSdate": date_str, "strEdate": end_str or date_str,
        "strOrgCd": gencd, "strHoki": str(hogi)
    }
    context = f"{gencd}_{hogi} {date_str}~{end_str or date_str}"
    for attempt in range(3):
        delay = 2 ** attempt
        try:
            async with session.get(ENDPOINT, params=params, timeout=20) as response:
                if response.status == 200:
                    root = ET.fromstring(await response.text())
                    code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
                    if code and code.strip() not in {"0", "00", "0000", "03", "800"}:
                        raise RuntimeError(f"남부 API 실패: {context}, 응답 코드 {code}")
                    return _parse_items(root)
                error = f"HTTP {response.status}"
                if response.status != 429 and not 500 <= response.status < 600:
                    raise RuntimeError(f"남부 API 실패: {context}, {error}")
                try:
                    delay = max(delay, float(response.headers.get("Retry-After", "0")))
                except ValueError:
                    pass
        except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError) as exc:
            error = type(exc).__name__
        except (aiohttp.ClientError, ET.ParseError) as exc:
            # 예외 원문에는 serviceKey가 포함된 요청 URL이 들어갈 수 있다.
            raise RuntimeError(f"남부 API 실패: {context}, {type(exc).__name__}") from None
        if attempt == 2:
            raise RuntimeError(f"남부 API 실패: {context}, {error} (3회 시도)") from None
        logger.warning(f"남부 API 재시도: {context}, {error}")
        await asyncio.sleep(delay)

def _rows_from_api_payload(payloads: list[dict], plant_name: str) -> pd.DataFrame:
    """일일 수집과 백필이 같은 시간 규약과 숫자 변환을 사용한다."""
    df_raw = pd.DataFrame(payloads)
    df_long = df_raw.melt(
        id_vars=["ymd", "hogi"],
        value_vars=[c for c in df_raw.columns if c.startswith("qhorgen")],
        var_name="h_str", value_name="generation",
    )
    df_long["hour0"] = df_long["h_str"].apply(parse_hour_column).astype(int)
    df_long["timestamp"] = pd.to_datetime(df_long["ymd"]) + pd.to_timedelta(df_long["hour0"], unit="h")
    df_long["generation"] = pd.to_numeric(df_long["generation"], errors="coerce").fillna(0)
    df_long["unit_no"] = pd.to_numeric(df_long["hogi"], errors="coerce").astype("Int64")
    df_long["plant_name"] = plant_name
    return df_long[["timestamp", "plant_name", "unit_no", "generation"]].dropna(
        subset=["timestamp", "unit_no"]
    )


async def collect_and_save(engine_, targets, end=None, sleep_sec=0.05, debug=False, debug_log=None):
    """월별 범위 조회로 수집하고, 발전소별 요청이 모두 성공한 뒤 적재한다."""
    end = end or now_kst().date() - timedelta(days=1)
    total_rows = 0
    failures = []
    async with aiohttp.ClientSession() as session:
        for target in targets:
            days = target.get("days")
            if days is None:
                days = pd.date_range(target["start_dt"].date(), end).date
            months = {}
            for day in days:
                months.setdefault((day.year, day.month), []).append(day.strftime("%Y%m%d"))
            raw_data = []
            for dates in months.values():
                try:
                    payloads = await fetch_api_data(
                        session, dates[0], target["gencd"], target["hogi"], dates[-1],
                    )
                except RuntimeError as exc:
                    # 한 발전소 실패로 나머지를 멈추지 않는다. 이 발전소는 적재하지 않고 끝에서 실패로 올린다.
                    failures.append(str(exc))
                    raw_data = []
                    break
                wanted = set(dates)
                raw_data.extend({**p, "hogi": str(target["hogi"])} for p in payloads
                                if (p.get("ymd") or "").replace("-", "") in wanted)
                if debug or debug_log is not None:
                    message = f"{target['gencd']}_{target['hogi']} {dates[0]}~{dates[-1]}: {len(payloads)}일 응답"
                    if debug:
                        logger.info(message)
                    if debug_log is not None and len(debug_log) < 50:
                        debug_log.append(message)
                await asyncio.sleep(sleep_sec)
            if raw_data:
                raw_data.sort(key=lambda p: p["ymd"])
                core_df = _rows_from_api_payload(raw_data, target["plant_name"])
                upsert_generation(core_df, operator="nambu", fuel_type="solar", engine=engine_)
                total_rows += len(core_df)
                logger.info(f"{target['plant_name']}: {len(core_df)}행 저장 완료")
    if failures:
        raise RuntimeError(f"남부 {len(failures)}개 발전소 수집 실패 (나머지 {total_rows}행 적재): " + "; ".join(failures))
    return total_rows


def run(start=None, end=None, *, engine=None, gencd=None, hogi=None,
        sleep_sec=0.05, debug=False, debug_log=None) -> int:
    """기간이 없으면 일일 증분 수집, 있으면 해당 기간의 결손만 백필한다."""
    if end is not None and start is None:
        raise ValueError("end를 지정하면 start도 필요합니다.")
    end = end or now_kst().date() - timedelta(days=1)
    if start is not None and end < start:
        raise ValueError("end가 start보다 빠릅니다.")
    engine = engine if engine is not None else get_engine()
    if start is None:
        targets = get_active_targets(engine)
    else:
        targets = get_nambu_targets(engine, gencd, hogi)
        if not targets:
            raise RuntimeError("plants에서 Nambu 대상 발전소(gencd/hogi)를 찾지 못했습니다.")
        hours = get_hours_by_day(engine, [t["plant_id"] for t in targets], start, end)
        targets = [{**t, "days": find_incomplete_days(hours, t["plant_id"], start, end)}
                   for t in targets]
    return asyncio.run(collect_and_save(engine, targets, end, sleep_sec, debug, debug_log))


def solar_automation_flow() -> int:
    return run()


if __name__ == "__main__":
    solar_automation_flow()
