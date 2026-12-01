"""
data.go.kr에서 미수집 시군구 태양광 데이터 자동 다운로드
Playwright headless 브라우저로 JS 다운로드 처리

- 다운로드 시 data.go.kr의 최종수정일(제공기관 업데이트일)도 함께 수집
- 결과: SAVE_DIR/download_metadata.csv (dataset_id, filename, data_modified, downloaded_at)
"""

import csv
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

SAVE_DIR = Path("/mnt/nvme/Energy-hub/research/data/raw_csv_extra")
SAVE_DIR.mkdir(parents=True, exist_ok=True)
METADATA_CSV = SAVE_DIR / "download_metadata.csv"

# 데이터셋 ID → 예상 파일명 (시군구 단위만 포함, 시도 전체 단위 제외)
DATASETS = [
    # (dataset_id, 예상파일명)
    # ── 농촌/중소도시 ──
    ("15069152", "전북특별자치도 김제시_태양광 현황_20250624.csv"),
    ("15033893", "전북특별자치도 정읍시_태양광발전사업 허가 현황_20250630.csv"),
    ("15138724", "경상북도 상주시_태양광발전소 허가현황_20240920.csv"),
    ("15043342", "전라남도_나주시_태양광발전 현황_20260131.csv"),
    ("15048670", "경상북도_김천시_태양광발전허가현황_20250917.csv"),
    ("15138753", "경상북도 구미시_태양광발전소전기사업허가정보_20251031.csv"),
    ("15041997", "전북특별자치도 군산시_태양광 전기사업허가현황_20251007.csv"),
    ("15138502", "경기도 포천시_태양광발전소전기사업허가정보_20250203.csv"),
    ("15099334", "경상북도 경주시_태양광 허가 현황_20211231.csv"),
    ("15138595", "경상북도 칠곡군_태양광전기사업허가현황_20241004.csv"),
    ("15034002", "충청남도 예산군_태양광발전사업 현황_20231213.csv"),
    ("15033981", "충청남도_공주시_신재생에너지 정보현황_20231211.csv"),
    ("15099372", "경상북도 의성군_태양광발전사업허가현황_20220315.csv"),
    ("15034047", "경상북도 군위군_태양광발전설치현황_20220704.csv"),
    ("15034460", "전라남도_무안군_태양광설치현황_20251201.csv"),
    ("15113952", "충청남도 보령시_신재생에너지발전사업허가현황_20240604.csv"),
    ("15113391", "경상남도 함안군_태양광발전사업 허가내역_20250411.csv"),
    ("15033979", "충청북도 괴산군_신재생에너지 발전사업 허가 현황_20230322.csv"),
    ("15039430", "전라남도_담양군_태양광시설 현황_20260224.csv"),
    ("15029908", "전라남도 장성군_태양광에너지사업 현황_20240912.csv"),
    ("15113404", "전북특별자치도 순창군_태양광발전소 현황_20250801.csv"),
    ("15141820", "강원특별자치도 철원군_태양광발전소 준공현황_20250210.csv"),
    ("15099354", "경상북도 포항시_태양광발전사업허가현황_20251231.csv"),
    ("15116207", "강원특별자치도 횡성군_전기사업허가_20230704.csv"),
    ("15039459", "전라남도 여수시_태양광_20250410.csv"),
    ("15138677", "세종특별자치시_태양광발전소전기사업허가정보_20241010.csv"),
    ("15033958", "충청남도 청양군_신재생에너지(태양광) 현황_20251126.csv"),
    ("15138606", "전라남도 광양시_태양광발전소전기사업허가정보_20240930.csv"),
    ("15033936", "전라남도_신안군_태양광발전설치현황_20260226.csv"),
    ("15033902", "경상남도_양산시_태양광발전설치현황_20201118.csv"),
    ("15033947", "강원도 속초시_태양광발전리스트 정보_20191008.csv"),
    # ── 서울/인천 구 단위 ──
    ("15043298", "인천광역시 남동구_태양광발전설치현황_20260214.csv"),
    ("15048667", "서울특별시_광진구_공공시설태양광설치현황_20250305.csv"),
    ("15095606", "인천광역시 계양구_공공기관태양광발전설비현황_20211207.csv"),
    ("15096207", "서울특별시 노원구_태양광발전기설치현황_20240711.csv"),
    ("15034094", "서울특별시 송파구_태양광발전설치현황_20231228.csv"),
    ("15039865", "서울특별시_중랑구_태양광발전소_20251231.csv"),
    ("15040069", "서울특별시 관악구_태양광발전시설 현황_20251120.csv"),
    ("15080863", "서울특별시 은평구_태양광시설현황_20220419.csv"),
    ("15126221", "서울특별시 성북구_공공태양광 발전설비 현황_20231231.csv"),
    ("15043264", "인천광역시_옹진군_태양광발전설비_20230816.csv"),
    ("15068368", "서울특별시 강남구_태양광 발전소 현황_20220325.csv"),
    ("15033892", "서울특별시 강북구_신재생에너지_현황_20250807.csv"),
    ("15096603", "서울특별시 서대문구_공공시설 태양광 설치현황_20240806.csv"),
    ("15048972", "서울특별시 동작구_공공시설 태양광 설치현황_20240522.csv"),
    ("15096104", "서울특별시 금천구_태양광발전기 현황_20260130.csv"),
    ("15096100", "인천광역시 연수구_태양광발전설비 현황_20211214.csv"),
    ("15033942", "서울특별시 영등포구_태양광발전 설치 현황_20250919.csv"),
    ("15048675", "서울특별시 양천구_공공청사_태양광발전설비설치현황_20250904.csv"),
    ("15095493", "서울특별시 성동구_신재생에너지 설치현황_20250911.csv"),
    ("15126211", "서울특별시 마포구_공공 태양광 발전시설 현황_20260102.csv"),
    ("15080830", "서울특별시 종로구_공공시설 태양광 설치현황_20210423.csv"),
    ("15098655", "서울특별시 용산구_태양광발전시설현황_20250619.csv"),
]


def fetch_data_modified(page, dataset_id: str) -> str | None:
    """data.go.kr 페이지에서 데이터 최종수정일 파싱."""
    try:
        content = page.content()
        # "수정일", "최종수정일", "데이터기준일자" 등 패턴 탐색
        patterns = [
            r'수정일[자]?\s*</[^>]+>\s*<[^>]+>\s*(\d{4}[-./]\d{2}[-./]\d{2})',
            r'수정일[자]?[^<]*?(\d{4}[-./]\d{2}[-./]\d{2})',
            r'"modifiedDate"\s*:\s*"(\d{4}-\d{2}-\d{2})',
            r'data-modified[^=]*=\s*"(\d{4}-\d{2}-\d{2})',
        ]
        for pat in patterns:
            m = re.search(pat, content)
            if m:
                return m.group(1).replace('/', '-').replace('.', '-')

        # th/td 테이블에서 수정일 행 탐색
        rows = re.findall(r'<th[^>]*>(수정일|최종수정일|갱신주기)[^<]*</th>\s*<td[^>]*>([^<]+)</td>', content)
        for _, val in rows:
            d = re.search(r'\d{4}[-./]\d{2}[-./]\d{2}', val)
            if d:
                return d.group().replace('/', '-').replace('.', '-')
    except Exception:
        pass
    return None


def load_existing_metadata() -> dict:
    """이미 수집된 메타데이터 로드 (dataset_id → row)."""
    result = {}
    if METADATA_CSV.exists():
        with METADATA_CSV.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                result[row["dataset_id"]] = row
    return result


def save_metadata(rows: list[dict]):
    """메타데이터 CSV 저장."""
    fields = ["dataset_id", "sigungu", "filename", "data_modified", "downloaded_at"]
    with METADATA_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def download_dataset(page, dataset_id: str, expected_filename: str) -> tuple[bool, str | None]:
    """단일 데이터셋 다운로드. (성공여부, 저장파일명) 반환."""
    url = f"https://www.data.go.kr/data/{dataset_id}/fileData.do"
    try:
        page.goto(url, timeout=20000)
        page.wait_for_load_state("networkidle", timeout=15000)

        data_modified = fetch_data_modified(page, dataset_id)

        with page.expect_download(timeout=30000) as dl_info:
            btn = page.query_selector("button[onclick*='fileDataDown']")
            if btn is None:
                btn = page.query_selector("a[onclick*='fileDataDown']")
            if btn is None:
                btn = page.locator("button:has-text('다운로드')").first
            if btn is None:
                print(f"  [FAIL] 다운로드 버튼 없음: {dataset_id}")
                return False, None

            btn.click()

        download = dl_info.value
        save_name = download.suggested_filename or expected_filename
        save_path = SAVE_DIR / save_name
        download.save_as(save_path)
        print(f"  [OK] {save_name}  (수정일: {data_modified or '미확인'})")
        return True, save_name, data_modified

    except Exception as e:
        print(f"  [FAIL] {dataset_id} ({expected_filename[:40]}): {e}")
        return False, None, None


def main():
    existing_meta = load_existing_metadata()
    meta_rows = list(existing_meta.values())

    success = fail = skip = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(accept_downloads=True)
        page = context.new_page()

        for i, (dataset_id, expected_filename) in enumerate(DATASETS, 1):
            print(f"[{i:02d}/{len(DATASETS)}] {expected_filename[:55]}")

            # 이미 메타데이터에 있으면 스킵
            if dataset_id in existing_meta:
                print(f"  [SKIP] 이미 수집됨")
                skip += 1
                continue

            # 파일 존재 여부 확인
            existing_files = list(SAVE_DIR.glob(f"*.csv"))
            stem_key = re.search(r'([가-힣]+(?:시|군|구))', expected_filename)
            key = stem_key.group(1) if stem_key else ""
            if key and any(key in f.name for f in existing_files):
                print(f"  [SKIP] 파일 존재")
                skip += 1
                continue

            result = download_dataset(page, dataset_id, expected_filename)
            ok, saved_name, data_modified = result if len(result) == 3 else (*result, None)

            if ok:
                sigungu = re.search(r'([가-힣]+(?:시|군|구))', expected_filename)
                meta_rows.append({
                    "dataset_id": dataset_id,
                    "sigungu": sigungu.group(1) if sigungu else "",
                    "filename": saved_name,
                    "data_modified": data_modified or "",
                    "downloaded_at": datetime.now().strftime("%Y-%m-%d"),
                })
                save_metadata(meta_rows)
                success += 1
            else:
                fail += 1

            time.sleep(1.5)

        context.close()
        browser.close()

    print(f"\n완료: 성공={success} 실패={fail} 스킵={skip}")
    print(f"메타데이터: {METADATA_CSV}")


if __name__ == "__main__":
    main()
