"""수집 일일 요약 — 매일 11:00 Slack 한 통.

성공 알림을 flow 마다 보내지 않고, 지난 24시간 실행 기록을 Prefect 서버에서 읽어
한 통으로 묶는다. 실패·주의 알림은 각 flow 가 즉시 보낸다(notify_tasks).
새 배포는 따로 등록하지 않아도 요약에 들어간다.
"""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from prefect import flow
from prefect.client.orchestration import get_client
from prefect.client.schemas.filters import FlowRunFilter, FlowRunFilterExpectedStartTime

from pipeline.fetch_data.common.notify import send_slack_message

KST = timezone(timedelta(hours=9))
BAD = {"FAILED", "CRASHED"}


async def _runs(since: datetime, until: datetime) -> list:
    window = FlowRunFilter(expected_start_time=FlowRunFilterExpectedStartTime(after_=since, before_=until))
    async with get_client() as client:
        runs, offset = [], 0
        while batch := await client.read_flow_runs(flow_run_filter=window, limit=200, offset=offset):
            runs += batch
            offset += len(batch)
        flows = {f.id: f.name for f in await client.read_flows()}
        deps = {d.id: (d.name, f"{flows.get(d.flow_id)}/{d.name}") for d in await client.read_deployments()}
    return [(*deps[r.deployment_id], r.state_type.value, r.state_name) for r in runs if r.deployment_id in deps]


def build_summary(runs: list, day: str) -> str:
    """runs: (배포 이름, 'flow/배포' 전체 이름, 상태 타입, 상태 이름) 목록."""
    by_dep, full = defaultdict(Counter), {}
    for name, full_name, state_type, state_name in runs:
        full[name] = full_name
        if state_type == "SCHEDULED" and state_name != "Late":
            continue  # 아직 시각이 안 된 예약
        by_dep[name][state_name if state_type == "SCHEDULED" else state_type] += 1

    ok, bad = [], []
    for name in sorted(by_dep):
        c = by_dep[name]
        total = sum(c.values())
        line = f"{name} {c['COMPLETED']}/{total}"
        problems = {k: v for k, v in c.items() if k in BAD or k == "Late"}
        if problems:
            detail = ", ".join(f"{k} {v}" for k, v in sorted(problems.items()))
            bad.append(f"❌ {line} ({detail}) → 재실행: prefect deployment run '{full[name]}'")
        else:
            ok.append(line)

    lines = [f"[수집 일일 요약 {day}] 지난 24시간"]
    lines += bad or ["❌ 실패 없음"]
    lines.append("✅ " + (" · ".join(ok) if ok else "없음"))
    return "\n".join(lines)


@flow(name="Daily Collection Summary Flow", log_prints=True)
def daily_summary_flow() -> str:
    now = datetime.now(timezone.utc)
    text = build_summary(asyncio.run(_runs(now - timedelta(days=1), now)), now.astimezone(KST).date().isoformat())
    print(text)
    send_slack_message(text)
    return text
