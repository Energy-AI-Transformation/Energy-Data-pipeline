"""recloud 전기사업허가 현황 CSV -> recloud_license_status 테이블 적재."""
import csv
import glob
import logging
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

logger = logging.getLogger(__name__)


def _parse_int(val: str):
    if not val or str(val).strip() == "":
        return None
    try:
        return int(str(val).replace(",", "").strip())
    except (ValueError, TypeError):
        return None


def _parse_date_from_filename(path: Path) -> str | None:
    stem = path.stem
    for part in stem.split("_"):
        if len(part) == 8 and part.isdigit():
            return f"{part[:4]}-{part[4:6]}-{part[6:8]}"
    return None


def load_recloud_license(conn: psycopg2.extensions.connection, recloud_dir: Path) -> int:
    """recloud_license_*.csv -> recloud_license_status 적재."""
    pattern = str(recloud_dir / "recloud_license_*.csv")
    files = sorted(
        f for f in glob.glob(pattern)
        if not f.endswith("recloud_license_latest.csv")
    )

    if not files:
        logger.warning(f"recloud license CSV 파일 없음: {pattern}")
        return 0

    csv_path = Path(files[-1])
    collected_date = _parse_date_from_filename(csv_path)
    logger.info(f"recloud license CSV 읽기: {csv_path}")

    with conn.cursor() as cur:
        cur.execute("TRUNCATE TABLE recloud_license_status RESTART IDENTITY CASCADE")
    conn.commit()

    rows = []
    with csv_path.open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append((
                collected_date,
                row.get("sido_code", "").strip(),
                row.get("sido_name", "").strip(),
                row.get("query_code", "").strip(),
                row.get("query_name", "").strip(),
                row.get("query_type", "").strip(),
                row.get("source_code", row.get("query_code", "")).strip(),
                row.get("source_name", row.get("query_name", "")).strip(),
                row.get("area2_term", "").strip(),
                _parse_int(row.get("engy_1_tot", "")),
                _parse_int(row.get("engy_2_tot", "")),
                _parse_int(row.get("permit_cnt_1", "")),
                _parse_int(row.get("report_cnt_1", "")),
                _parse_int(row.get("permit_cnt_2", "")),
                _parse_int(row.get("report_cnt_2", "")),
                _parse_int(row.get("permit_cnt_3", "")),
                _parse_int(row.get("report_cnt_3", "")),
                _parse_int(row.get("permit_cnt_4", "")),
                _parse_int(row.get("report_cnt_4", "")),
            ))

    seen = set()
    deduped = []
    for row in rows:
        key = (row[6], row[0])
        if key not in seen:
            seen.add(key)
            deduped.append(row)
    if len(deduped) < len(rows):
        logger.info(f"  중복 source_code 제거: {len(rows)} -> {len(deduped)}건")
    rows = deduped

    if rows:
        sql = """
            INSERT INTO recloud_license_status (
                collected_at, sido_code, sido_name,
                query_code, query_name, query_type,
                source_code, source_name, area2_term,
                engy_1_tot, engy_2_tot,
                permit_cnt_1, report_cnt_1,
                permit_cnt_2, report_cnt_2,
                permit_cnt_3, report_cnt_3,
                permit_cnt_4, report_cnt_4
            ) VALUES %s
        """
        template = "(%s::DATE, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        with conn.cursor() as cur:
            execute_values(cur, sql, rows, template=template)
        conn.commit()

    logger.info(f"recloud_license_status 적재 완료: {len(rows)}건 (수집일: {collected_date})")
    return len(rows)


if __name__ == "__main__":
    import os

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5437")),
        dbname=os.getenv("DB_NAME", "energy_hub"),
        user=os.getenv("DB_USER", "energy_user"),
        password=os.getenv("DB_PASSWORD", ""),
    )
    try:
        data_dir = Path(os.getenv("RECLOUD_LICENSE_DIR", "research/data/exports/recloud"))
        load_recloud_license(conn, data_dir)
    finally:
        conn.close()
