"""남부 태양광 백필 CLI: 일일 수집기와 같은 경로로 결손을 채운다."""

import argparse
from datetime import date, timedelta
from typing import Optional

from pipeline.fetch_data.common.config import get_nambu_api_key
from pipeline.fetch_data.common.date_utils import to_date_yyyymmdd as _to_date, to_yyyymmdd as _to_yyyymmdd
from pipeline.fetch_data.common.db_base import get_engine
from pipeline.fetch_data.common.db_utils import resolve_db_url, redact_db_url
from pipeline.fetch_data.common.logger import get_logger
from pipeline.fetch_data.common.notify import send_slack_message
from pipeline.fetch_data.pv.nambu_collect import run

logger = get_logger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default=None, help="백필 시작일(YYYYMMDD), 기본값: 20260101")
    parser.add_argument("--end", default=None, help="백필 종료일(YYYYMMDD), 기본값: 어제")
    parser.add_argument("--gencd", default=None, help="특정 발전소 코드만")
    parser.add_argument("--hogi", default=None, type=int, help="특정 호기만")
    parser.add_argument("--sleep-sec", default=0.05, type=float, help="API 호출 간 대기(초)")
    parser.add_argument("--slack", action="store_true", help="Slack 알림 전송")
    parser.add_argument(
        "--db-url",
        default=None,
        help="DB 접속 문자열 직접 지정 (예: postgresql+psycopg2://user:pass@localhost:5436/pv)",
    )
    parser.add_argument("--debug", action="store_true", help="API 응답 디버그 로그 출력")
    parser.add_argument("--debug-slack", action="store_true", help="디버그 로그를 Slack으로 전송 (최대 50줄)")
    args = parser.parse_args()

    api_key = get_nambu_api_key()
    db_url = resolve_db_url(args.db_url)
    if not api_key:
        raise RuntimeError("NAMBU_API_KEY가 설정되어 있지 않습니다.")
    if not db_url:
        raise RuntimeError("DB_URL(또는 PV_DATABASE_URL/LOCAL_DB_URL)이 설정되어 있지 않습니다.")

    default_start = "20260101"
    default_end = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    start_str = args.start or default_start
    end_str = args.end or default_end

    start = _to_date(start_str)
    end = _to_date(end_str)
    if end < start:
        raise ValueError("end가 start보다 빠릅니다.")

    logger.info(f"DB_URL: {redact_db_url(db_url)}")
    engine = get_engine(db_url)

    title = f"Nambu backfill {start_str}~{_to_yyyymmdd(end)}"
    if args.slack:
        send_slack_message(f"[Nambu PV 백필 시작]\n- 기간: {start_str}~{_to_yyyymmdd(end)}")

    try:
        debug_log: Optional[list[str]] = [] if args.debug_slack else None
        rows = run(start, end, engine=engine, gencd=args.gencd, hogi=args.hogi,
                   sleep_sec=args.sleep_sec, debug=args.debug, debug_log=debug_log)
        msg = f"{title}\n- 적재 행수: {rows}"
        logger.info(msg)
        if args.slack:
            send_slack_message(f"[Nambu PV 백필 완료]\n{msg}")
        if args.slack and args.debug_slack and debug_log:
            debug_msg = "\n".join(debug_log)
            send_slack_message(f"[Nambu PV 디버그]\n{debug_msg}")
    except Exception as e:
        err = f"{title}\n- 에러: {type(e).__name__}: {e}"
        logger.error(err)
        if args.slack:
            send_slack_message(f"[Nambu PV 백필 실패]\n{err}")
        raise


if __name__ == "__main__":
    main()
