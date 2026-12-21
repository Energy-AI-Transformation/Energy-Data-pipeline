"""코어 plants/generation 기반 남부 태양광 수집 상태."""

from datetime import date, datetime, timedelta

from sqlalchemy import bindparam, text

from pipeline.fetch_data.common.generation_core import use_db1


_TARGETS = text(
    """
    SELECT
      p.plant_id,
      p.official_code AS gencd,
      p.unit_no AS hogi,
      p.plant_name,
      MAX(g.timestamp) AS last_dt
    FROM plants p
    LEFT JOIN generation g ON g.plant_id = p.plant_id
    WHERE p.operator = 'nambu'
      AND p.fuel_type = 'solar'
      AND p.official_code IS NOT NULL
    GROUP BY p.plant_id, p.official_code, p.unit_no, p.plant_name
    ORDER BY p.official_code, p.unit_no
    """
)

_HOURS_BY_DAY = text(
    """
    SELECT plant_id, DATE(timestamp) AS day,
           COUNT(DISTINCT EXTRACT(HOUR FROM timestamp)) AS hours
    FROM generation
    WHERE plant_id IN :plant_ids
      AND timestamp >= :start_dt
      AND timestamp < :end_dt
    GROUP BY plant_id, DATE(timestamp)
    """
).bindparams(bindparam("plant_ids", expanding=True))

# API 호기(hogi)는 DB1 의 unit_no(예: '소내')가 아니라 원천 표기 source_unit_no 다.
_TARGETS_DB1 = text(
    """
    SELECT
      u.unit_id AS plant_id,
      u.official_code AS gencd,
      k.source_unit_no AS hogi,
      k.collector_key AS plant_name,
      MAX(g.ts) AS last_dt
    FROM catalog.unit_collector_key k
    JOIN catalog.unit u ON u.unit_id = k.unit_id
    JOIN catalog.site s ON s.site_id = u.site_id
    LEFT JOIN timeseries.generation_1h g ON g.unit_id = u.unit_id
    WHERE k.operator = 'nambu'
      AND s.fuel_type = 'solar'
      AND u.official_code IS NOT NULL
    GROUP BY u.unit_id, u.official_code, k.source_unit_no, k.collector_key
    ORDER BY u.official_code, k.source_unit_no
    """
)

_HOURS_BY_DAY_DB1 = text(
    """
    SELECT unit_id AS plant_id, DATE(ts) AS day, COUNT(*) AS hours
    FROM timeseries.generation_1h
    WHERE unit_id IN :plant_ids
      AND ts >= :start_dt
      AND ts < :end_dt
    GROUP BY unit_id, DATE(ts)
    """
).bindparams(bindparam("plant_ids", expanding=True))


def collection_start(
    last_dt: datetime | None, hours: int, today: date
) -> datetime | None:
    if last_dt and last_dt.year < 2025:
        return None
    if not last_dt:
        return datetime.combine(today - timedelta(days=365), datetime.min.time())

    day = last_dt.date()
    if hours >= 24:
        day += timedelta(days=1)
    return datetime.combine(day, datetime.min.time())


def earliest_start(start_dt: datetime, incomplete: list[date]) -> datetime:
    """기존 결손과 원천 지연을 보정하도록 가장 이른 결손일부터 다시 받는다."""
    if not incomplete:
        return start_dt
    return min(start_dt, datetime.combine(min(incomplete), datetime.min.time()))


def get_nambu_targets(engine, gencd: str | None = None, hogi: int | None = None) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(_TARGETS_DB1 if use_db1() else _TARGETS).mappings().all()

    targets = []
    for row in rows:
        target_code = str(row["gencd"]).strip()
        target_unit = int(str(row["hogi"]).strip())
        if gencd and target_code != gencd:
            continue
        if hogi is not None and target_unit != hogi:
            continue
        targets.append(
            {
                "plant_id": int(row["plant_id"]),
                "gencd": target_code,
                "hogi": target_unit,
                "plant_name": row["plant_name"],
                "last_dt": row["last_dt"],
            }
        )
    return targets


def get_hours_by_day(engine, plant_ids: list[int], start: date, end: date) -> dict:
    """대상 전체의 날짜별 시간 수를 한 번에 조회한다."""
    if not plant_ids:
        return {}
    with engine.connect() as conn:
        rows = conn.execute(
            _HOURS_BY_DAY_DB1 if use_db1() else _HOURS_BY_DAY,
            {
                "plant_ids": plant_ids,
                "start_dt": datetime.combine(start, datetime.min.time()),
                "end_dt": datetime.combine(end + timedelta(days=1), datetime.min.time()),
            },
        ).mappings()
        return {(row["plant_id"], row["day"]): int(row["hours"] or 0) for row in rows}


def find_incomplete_days(hours: dict, plant_id: int, start: date, end: date) -> list[date]:
    days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return [day for day in days if hours.get((plant_id, day), 0) < 24]
