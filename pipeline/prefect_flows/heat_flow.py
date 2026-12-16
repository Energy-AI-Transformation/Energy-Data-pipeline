"""매일 13:00 KST: KDH 수집·누적 저장·DB 적재. Slack 승인 없이 실행한다."""
from prefect import flow, task

from pipeline.fetch_data.heat.pipeline import run_once


@task(name='KDH 생산실적 수집·적재', retries=2, retry_delay_seconds=300)
def collect_heat_task() -> dict:
    return run_once()


@flow(name='Daily KDH Production Flow', log_prints=True)
def daily_kdh_production_flow() -> dict:
    result = collect_heat_task()
    print(result)
    return result


if __name__ == '__main__':
    daily_kdh_production_flow()
