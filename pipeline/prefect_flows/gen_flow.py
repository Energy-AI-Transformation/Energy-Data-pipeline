"""
Prefect Flow: KOEN 비태양광(화력/연료전지/해양소수력) 월별 수집.

수집(koenergy.kr) -> 변환(long CSV) -> generation 코어 직접 적재.
스케줄: 매월 10일 오전 10시 (KST)

- 수집·변환: fetch_data.gen.pipeline.run_pipeline (latest 증분)
- 적재      : fetch_data.gen.load_gen.load_all (plants/generation upsert, operator='namdong')

같은 파일에 중부발전(KOMIPO B552521) 일일 flow 도 있다 — 수집→generation 코어 적재 구조가 같다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import List, Optional

import pandas as pd
from prefect import flow, task

from pipeline.fetch_data.gen.load_gen import load_all
from pipeline.fetch_data.gen.pipeline import run_pipeline
from pipeline.fetch_data.komipo import collect as komipo_collect
from pipeline.fetch_data.komipo import load as komipo_load
from pipeline.prefect_flows.notify_tasks import (
    assert_rows_loaded,
    notify_slack_failure,
    notify_slack_success,
)


@task(name="비태양광 수집·변환", retries=2, retry_delay_seconds=300)
def collect_transform(gen_keys: Optional[List[str]], mode: str) -> None:
    run_pipeline(gen_keys=gen_keys, mode=mode)


@task(name="비태양광 generation 적재", retries=2, retry_delay_seconds=120)
def load_generation(gen_keys: Optional[List[str]]) -> int:
    return load_all(categories=gen_keys)


@flow(name="Monthly KOEN Gen Collection Flow", log_prints=True)
def monthly_gen_flow(
    gen_keys: Optional[List[str]] = None,
    mode: str = "latest",
) -> int:
    """전월 KOEN 비태양광을 수집·변환해 generation 코어에 적재. 처리 행수 반환."""
    try:
        collect_transform(gen_keys, mode)
        inserted = load_generation(gen_keys)
        assert_rows_loaded("KOEN Gen", inserted)
        notify_slack_success.submit(
            "KOEN Gen", f"- 카테고리: {gen_keys or '전체'}\n- generation 적재(처리) 행수: {inserted}"
        )
        return inserted
    except Exception as e:
        error_msg = f"{type(e).__name__}: {e}"
        notify_slack_failure.submit("KOEN Gen", error_msg)
        raise


# ── 중부발전(KOMIPO) 신재생 일일 수집 ───────────────────────────────────
# 원천은 하루 단위로 완결돼 올라온다 — 2026-11-01 18:35 에 조회일=오늘은 0행, 어제는 24시간
# 완결이었고, 9/9 에 받은 8/28~29 를 지금 다시 받아 대조하니 432행 모두 같았다(사후 수정 없음).
# 그래서 종료일을 그저께로 둔 건 보수적 여유일 뿐이다(DAILY 1회 호출이 조회일+다음날 2일치라
# DB 는 어제까지 찬다). 어제분이 10:30 에 아직 없으면 다음 날 커서가 메운다.
# 본부별 마지막 날짜가 달라도 커서가 본부 단위(DB+parquet 합집합)라 문제 없다.
# 쿼터 1,000회/일 — 평소 25회 안팎. 밀린 구간 백필은 이 flow 가 아니라 `komipo.collect` CLI 로 한다.
KOMIPO_STALE_DAYS = 4   # 원천 공백일(02)이 끝자락에 걸려도 오탐하지 않을 여유. 키 만료·429 는 이보다 오래 간다


@task(name="중부 수집", retries=1, retry_delay_seconds=600)
def collect_komipo(start: date, end: date, budget: int) -> int:
    return komipo_collect.run(start, end, budget)


@task(name="중부 증분 적재")
def load_komipo(since: date) -> int:
    return komipo_load.run(since=pd.Timestamp(since))


@flow(name="Daily KOMIPO Collection Flow", log_prints=True)
def daily_komipo_collection_flow(window_days: int = 10, budget: int = 200) -> int:
    """중부발전 신재생의 최근 window_days 일을 수집·증분 적재. 적재 행수 반환."""
    try:
        end = date.today() - timedelta(days=2)
        start = end - timedelta(days=window_days)
        collect_komipo(start, end, budget)
        rows = load_komipo(start)
        assert_rows_loaded("KOMIPO", rows)
        # collect.run 은 호출이 실패해도 로그만 남긴다 — 키 만료·429 는 여기서 잡는다
        last = {n: max(d, default=None) for c, n in komipo_collect.STATIONS.items()
                for d in [komipo_collect.db_dates(c)]}
        late = {n: d for n, d in last.items() if d is None or d < end - timedelta(days=KOMIPO_STALE_DAYS)}
        if late:
            raise RuntimeError(f"KOMIPO 최신일이 {end} 보다 {KOMIPO_STALE_DAYS}일 넘게 뒤처짐: {late}")
        notify_slack_success.submit("KOMIPO", f"- generation {rows}행 적재 ({start}~{end})")
        return rows
    except Exception as e:
        notify_slack_failure.submit("KOMIPO", f"{type(e).__name__}: {e}")
        raise
