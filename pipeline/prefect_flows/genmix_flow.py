"""KPX 실시간 및 과거 발전원별 5분 발전량의 DB 수집 flow."""
from __future__ import annotations

from prefect import flow, task, get_run_logger

from pipeline.fetch_data.demand.genmix_collect import run as genmix_run, run_history
from pipeline.prefect_flows.notify_tasks import notify_slack_failure


@task(name="KPX 발전원별 5분 수집", retries=2, retry_delay_seconds=60)
async def collect_gen_mix() -> int:
    n = await genmix_run()
    get_run_logger().info(f"[genmix] {n}행 UPSERT")
    return n


@flow(name="Realtime Generation Mix Flow", log_prints=True)
async def realtime_gen_mix_flow() -> int:
    try:
        return await collect_gen_mix()
    except Exception as e:
        # 5분마다 도는 flow라 실패 알림이 시끄러워지지 않게 예외 종류만 보낸다
        notify_slack_failure.submit("발전원별 5분", f"{type(e).__name__}: {e}")
        raise


@task(name="KPX 과거 발전원별 5분 수집", retries=2, retry_delay_seconds=120)
async def collect_gen_mix_history(start_date: str | None, end_date: str | None) -> int:
    count = await run_history(start_date, end_date)
    get_run_logger().info(f"[genmix history] {count}행 UPSERT")
    return count


@flow(name="Historical Generation Mix Flow", log_prints=True)
async def historical_gen_mix_flow(start_date: str | None = None, end_date: str | None = None) -> int:
    """지정 기간의 과거 자료를 적재하거나 최근 3일의 실시간 결측을 복구한다."""
    try:
        return await collect_gen_mix_history(start_date, end_date)
    except Exception as error:
        notify_slack_failure.submit("발전원별 과거 5분", f"{type(error).__name__}: {error}")
        raise
