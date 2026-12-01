"""
현재 진행 중인 크롤러가 모두 완료되면 ETL을 자동 실행합니다.
(백그라운드 크롤러가 돌고 있을 때 1회 사용 용도)

Usage:
    uv run python src/pipeline/wait_and_etl.py
"""

import subprocess
import sys
import time
from pathlib import Path

SOURCE_ROOT = Path(__file__).parents[2]
ETL_SCRIPT  = Path(__file__).parents[3] / "etl/load_landcover.py"
DATA_DIR    = SOURCE_ROOT / "src/data/landcover"
CRAWLER_SCRIPT = "land_cover_crawler.py"


def get_crawler_pids() -> list[int]:
    result = subprocess.run(
        ["pgrep", "-f", CRAWLER_SCRIPT], capture_output=True, text=True
    )
    return [int(p) for p in result.stdout.strip().split() if p]


def wait_for_crawlers() -> None:
    print("크롤러 프로세스 감시 중...")
    while True:
        pids = get_crawler_pids()
        if not pids:
            print("모든 크롤러 완료.")
            break
        # 완료된 파일 목록 출력
        done = sorted(DATA_DIR.glob("*_lv2_2024y.geojson"))
        tmp  = sorted(DATA_DIR.glob("*_lv2_2024y.geojson.tmp"))
        print(f"  진행 중 PID {pids} | 완료 {len(done)}개 | 수집 중 {len(tmp)}개 (tmp)")
        time.sleep(30)


def run_etl() -> None:
    print("\nETL 시작...")
    result = subprocess.run(
        [sys.executable, str(ETL_SCRIPT), "--data-dir", str(DATA_DIR)],
        cwd=str(SOURCE_ROOT),
    )
    if result.returncode != 0:
        print(f"ETL 실패 (exit={result.returncode})")
        sys.exit(result.returncode)
    print("ETL 완료.")


def cleanup_geojson() -> None:
    """ETL 완료 후 nvme의 GeoJSON 파일 삭제 (PostGIS에 이미 적재됨)."""
    files = sorted(DATA_DIR.glob("*_lv2_2024y.geojson"))
    total_mb = sum(f.stat().st_size for f in files) / 1024**2
    print(f"\n정리: GeoJSON {len(files)}개 ({total_mb:.0f}MB) 삭제 중...")
    for f in files:
        f.unlink()
        print(f"  삭제: {f.name}")
    print("정리 완료.")


if __name__ == "__main__":
    wait_for_crawlers()
    run_etl()
    cleanup_geojson()
