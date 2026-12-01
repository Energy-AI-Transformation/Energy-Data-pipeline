"""
raw_csv_extra의 비표준 CSV를 pv_facility 표준 컬럼으로 변환.

사용법:
    uv run python research/scripts/normalize_extra_csv.py
    # → research/data/raw_csv_normalized/ 에 표준 포맷 CSV 생성

표준 컬럼:
    태양광발전시설명, 소재지도로명주소, 소재지지번주소, 위도, 경도,
    설치상세위치구분명, 가동상태구분명, 설비용량, 공급전압, 주파수,
    설치연도, 세부용도, 허가일자, 허가기관, 설치면적, 데이터기준일자, source_file
"""

import csv
import os
import re
import glob
from pathlib import Path

EXTRA_DIR = Path("research/data/raw_csv_extra")
RAW_DIR = Path("source_code/src/data/raw_csv")
OUT_DIR = Path("research/data/raw_csv_normalized")

STANDARD_COLS = [
    "태양광발전시설명", "소재지도로명주소", "소재지지번주소", "위도", "경도",
    "설치상세위치구분명", "가동상태구분명", "설비용량", "공급전압", "주파수",
    "설치연도", "세부용도", "허가일자", "허가기관", "설치면적", "데이터기준일자",
    "source_file",
]

# ── 키워드 기반 자동 매핑 (우선순위 순) ──────────────────────────
# 각 표준 컬럼에 대해, 원본 컬럼명에 포함된 키워드로 매핑
AUTO_MAP = {
    "태양광발전시설명": [
        "태양광발전시설명", "발전소명", "발전소 명", "상호명", "상호",
        "시설명", "사업자 및 발전소명", "사업명", "건물명",
    ],
    "소재지도로명주소": [
        "소재지도로명주소", "도로명주소", "소재지 도로명주소", "소재지 도로명",
        "소재지(도로명주소)",
    ],
    "소재지지번주소": [
        "소재지지번주소", "지번주소", "소재지 지번주소", "소재지주소",
        "소재지 주소", "소재지", "설치장소소재지", "설치장소",
        "사업구역", "사업장소", "설치장소명",
        "발전소 주소", "발전소 설치장소", "위치(주소)",
        "주소", "설치위치", "위치",
    ],
    "위도": ["위도"],
    "경도": ["경도"],
    "설치상세위치구분명": ["설치상세위치구분명", "설치구분", "설치위치구분"],
    "가동상태구분명": [
        "가동상태구분명", "가동상태", "상태", "상태구분", "영업구분",
        "사업상태", "처리현황",
    ],
    "설비용량": [
        "설비용량", "설비용량(kw)", "설비용량(KW)", "설비용량KW",
        "설비용량 (KW)", "설비허가용량(KW)", "허가용량", "허가용량(kW)",
        "허가용량(킬로와트)", "용량", "용량(kW)", "용량(kw)", "용량(Kw)",
        "발전용량", "발전용량(kW)", "설치용량(kW)", "설치용량(킬로와트)",
        "설비용량(킬로와트)", "설비용량(킬로와트시)", "설비용량(kWh)",
        "설비용량(키로와트)", "태양광 용량", "발전소 용량", "발전소용량(kw)",
    ],
    "공급전압": [
        "공급전압", "공급전압(v)", "공급전압(V)", "공급전압V",
        "전압(V)", "공급전압(볼트)",
    ],
    "주파수": [
        "주파수", "주파수(헤르츠)", "주파수(Hz)", "주파수Hz",
        "공급주파수",
    ],
    "설치연도": ["설치연도", "설치년도", "설치년월"],
    "세부용도": ["세부용도", "용도", "설치목적"],
    "허가일자": [
        "허가일자", "허가일", "당초허가", "최초허가일",
        "허가증교부일", "사업허가일",
    ],
    "허가기관": ["허가기관", "허가기관명", "제공기관명"],
    "설치면적": [
        "설치면적", "설치면적(미터제곱)", "설치면적(제곱미터)",
        "면적(제곱미터)", "설치면적(m2)",
    ],
    "데이터기준일자": [
        "데이터기준일자", "데이터 기준일자", "데이터기준일",
        "데이터 기준일", "기준일자", "기준일", "데이터기준일",
    ],
}

# ── 파일별 수동 오버라이드 ─────────────────────────────────────
# 자동 매핑이 안 되거나, 잘못 매핑되는 경우 파일명 키워드로 오버라이드
OVERRIDES = {
    # "주소" 컬럼이 addr_jibun에 매핑 안 되는 파일들
    "광양시": {"소재지지번주소": "주소"},
    "장성군": {"소재지지번주소": "발전소 주소"},
    "김제시": {"소재지지번주소": "주소"},
    "보령시": {"소재지지번주소": " 발전소 주소 "},  # 공백 포함
    "종로구": {"소재지도로명주소": "도로명 주소", "소재지지번주소": "지번 주소"},
    # 양산시: 탭 문자 포함, "주소" 컬럼이 실제 주소
    "양산시": {"허가일자": "허가일자\t", "소재지지번주소": "주소"},
    # 성동구: 주소 컬럼이 "주소"
    "성동구": {"소재지지번주소": "주소"},
    # 양천구: "주소" 컬럼 + "위치"는 장소명
    "양천구": {"소재지지번주소": "주소", "태양광발전시설명": "위치"},
    # 강남구: "설치장소"는 장소명, 주소는 별도
    "강남구": {"소재지도로명주소": "소재지 도로명주소", "소재지지번주소": "소재지 지번주소"},
    # 광진구: "주소" 컬럼
    "광진구": {"소재지지번주소": "주소"},
    # 청양군: " 주소 " 컬럼이 실제 주소, "설치위치"는 설치형태(건물위/토지위)
    "청양군": {"소재지지번주소": " 주소 ", "태양광발전시설명": "발전소명 "},
    # 세종: 사업구역
    "세종특별자치시": {"소재지지번주소": "사업구역"},
    # 동작구: "위치"가 주소
    "동작구": {"소재지지번주소": "위치", "태양광발전시설명": "발전소 명"},
    # 연수구: X좌표/Y좌표
    "연수구": {"경도": "X좌표", "위도": "Y좌표"},
    # 남동구: 위도/경도 있음
    "남동구": {"위도": "위도", "경도": "경도"},
}

# ── raw_csv 기존 시군구 목록 ──────────────────────────────────
def get_raw_sigungu_set():
    result = set()
    for f in glob.glob(str(RAW_DIR / "*.csv")):
        bn = os.path.basename(f)
        if bn.startswith(("download", "geocode", "pv")):
            continue
        parts = bn.replace("_", " ").split()
        if len(parts) >= 2:
            result.add(parts[0] + " " + parts[1])
    return result


def extract_sigungu(filepath):
    bn = os.path.basename(filepath)
    parts = bn.replace("_", " ").split()
    if len(parts) >= 2:
        return parts[0] + " " + parts[1]
    return bn


def find_column(headers, keywords):
    """헤더 목록에서 키워드와 매칭되는 컬럼 찾기 (strip 후 비교)."""
    stripped = [h.strip() for h in headers]
    for kw in keywords:
        kw_s = kw.strip()
        # 정확 매칭 (strip 후)
        if kw_s in stripped:
            return headers[stripped.index(kw_s)]
    return None


def build_mapping(headers, filename):
    """파일의 헤더로부터 표준 컬럼 매핑을 구축."""
    mapping = {}

    # 1) 파일별 오버라이드 먼저 적용
    for key, overrides in OVERRIDES.items():
        if key in filename:
            for std_col, src_col in overrides.items():
                src_stripped = src_col.strip()
                for h in headers:
                    if h.strip() == src_stripped or h == src_col:
                        mapping[std_col] = h
                        break
            break

    # 2) 자동 매핑 (오버라이드 안 된 것만)
    for std_col, keywords in AUTO_MAP.items():
        if std_col in mapping:
            continue
        found = find_column(headers, keywords)
        if found:
            mapping[std_col] = found

    return mapping


# ── 파일명 → 시도+시군구 추출 ──────────────────────────────────
SIDO_MAP = {
    "서울특별시": "서울특별시", "부산광역시": "부산광역시", "대구광역시": "대구광역시",
    "인천광역시": "인천광역시", "광주광역시": "광주광역시", "대전광역시": "대전광역시",
    "울산광역시": "울산광역시", "세종특별자치시": "세종특별자치시",
    "경기도": "경기도", "강원도": "강원도", "강원특별자치도": "강원특별자치도",
    "충청북도": "충청북도", "충청남도": "충청남도",
    "전라북도": "전라북도", "전북특별자치도": "전북특별자치도",
    "전라남도": "전라남도", "경상북도": "경상북도", "경상남도": "경상남도",
    "제주특별자치도": "제주특별자치도",
}

SIDO_KEYWORDS = list(SIDO_MAP.keys()) + [
    "충북", "충남", "전북", "전남", "경북", "경남",  # 약칭
]


def extract_sido_sigungu(filename):
    """파일명에서 시도, 시군구 추출."""
    bn = os.path.basename(filename)
    parts = bn.replace("_", " ").split()
    sido = ""
    sigungu = ""
    for p in parts:
        if p in SIDO_MAP:
            sido = SIDO_MAP[p]
        elif re.match(r".*[시군구]$", p) and sido:
            sigungu = p
            break
    return sido, sigungu


def addr_has_sido(addr):
    """주소에 시도명이 포함되어 있는지."""
    if not addr:
        return False
    return any(s in addr for s in SIDO_KEYWORDS)


def prepend_sido_sigungu(addr, sido, sigungu):
    """주소 앞에 시도+시군구가 없으면 붙여준다."""
    if not addr:
        return addr
    if addr_has_sido(addr):
        return addr
    # 이미 시군구명으로 시작하면 시도만 붙임
    if sigungu and addr.strip().startswith(sigungu):
        return f"{sido} {addr.strip()}"
    # 구명으로 시작하는 경우 (ex: "금천구 가산로 129")
    if sigungu and re.match(r"^[가-힣]+[구군시]\s", addr.strip()):
        return f"{sido} {addr.strip()}"
    # 둘 다 붙임
    prefix = f"{sido} {sigungu} " if sigungu else f"{sido} "
    return prefix + addr.strip()


def is_road_address(addr):
    """도로명 주소인지 판별."""
    if not addr:
        return False
    return bool(re.search(r"(로|길)\s*\d", addr))


def normalize_capacity(val):
    """용량 값 정규화 (숫자만 추출, kW 단위)."""
    if not val:
        return ""
    s = str(val).strip().replace(",", "")
    # MW → kW 변환
    if "MW" in s.upper() or "메가" in s:
        m = re.search(r"[\d.]+", s)
        if m:
            return str(float(m.group()) * 1000)
    m = re.search(r"[\d.]+", s)
    return m.group() if m else ""


def normalize_year(val):
    """설치연도 정규화."""
    if not val:
        return ""
    s = str(val).strip()
    m = re.match(r"(\d{4})", s)
    return m.group(1) if m else ""


def normalize_date(val):
    """날짜 정규화 → YYYY-MM-DD."""
    if not val:
        return ""
    s = str(val).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    if re.match(r"^\d{8}$", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    m = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})$", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


def process_file(filepath, out_dir):
    """단일 CSV 파일을 표준 포맷으로 변환."""
    bn = os.path.basename(filepath)

    with open(filepath, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames
        if not headers:
            print(f"  ⚠️ 빈 파일: {bn}")
            return 0

        mapping = build_mapping(headers, bn)

        # 주소 매핑 확인
        has_addr = "소재지도로명주소" in mapping or "소재지지번주소" in mapping
        if not has_addr:
            print(f"  ❌ 주소 매핑 실패: {bn}")
            print(f"     headers={headers}")
            print(f"     mapping={mapping}")
            return 0

        rows = []
        for row in reader:
            out = {}

            # 매핑된 컬럼 추출
            for std_col in STANDARD_COLS:
                if std_col == "source_file":
                    out[std_col] = bn
                    continue

                src_col = mapping.get(std_col)
                if src_col and src_col in row:
                    out[std_col] = str(row[src_col]).strip()
                else:
                    out[std_col] = ""

            # 시도/시군구 분리 컬럼 합치기
            sido_col = next((h for h in headers if h.strip() in ("시도명", "시도")), None)
            sigungu_col = next((h for h in headers if h.strip() in ("시군구명", "시군구", "자치구")), None)

            row_sido = row.get(sido_col, "").strip() if sido_col else ""
            row_sigungu = row.get(sigungu_col, "").strip() if sigungu_col else ""

            # 파일명에서 추출한 시도/시군구
            file_sido, file_sigungu = extract_sido_sigungu(filepath)
            # 실제 사용할 시도/시군구 (행 데이터 우선, 없으면 파일명)
            use_sido = row_sido or file_sido
            use_sigungu = row_sigungu or file_sigungu

            # 주소 분류: 도로명/지번 1개 컬럼만 있으면 자동 분류
            road = out.get("소재지도로명주소", "")
            jibun = out.get("소재지지번주소", "")

            # 주소에 시도명 없으면 보충
            if road:
                road = prepend_sido_sigungu(road, use_sido, use_sigungu)
                out["소재지도로명주소"] = road
            if jibun:
                jibun = prepend_sido_sigungu(jibun, use_sido, use_sigungu)
                out["소재지지번주소"] = jibun

            if jibun and not road:
                # 지번 컬럼에 도로명이 들어있는 경우
                if is_road_address(jibun):
                    out["소재지도로명주소"] = jibun
                    out["소재지지번주소"] = ""

            # 용량 정규화
            out["설비용량"] = normalize_capacity(out.get("설비용량", ""))

            # 연도 정규화
            out["설치연도"] = normalize_year(out.get("설치연도", ""))

            # 날짜 정규화
            out["허가일자"] = normalize_date(out.get("허가일자", ""))
            out["데이터기준일자"] = normalize_date(out.get("데이터기준일자", ""))

            # 빈 행 스킵 (주소도 없고 이름도 없으면)
            if not out.get("소재지도로명주소") and not out.get("소재지지번주소") and not out.get("태양광발전시설명"):
                continue

            rows.append(out)

    if not rows:
        print(f"  ⚠️ 유효 행 없음: {bn}")
        return 0

    # 출력
    out_path = out_dir / bn
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=STANDARD_COLS)
        writer.writeheader()
        writer.writerows(rows)

    return len(rows)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    raw_set = get_raw_sigungu_set()

    files = sorted(glob.glob(str(EXTRA_DIR / "*.csv")))
    total_files = 0
    total_rows = 0
    failed = []

    for f in files:
        bn = os.path.basename(f)
        if bn.startswith("download"):
            continue

        sg = extract_sigungu(f)
        if sg in raw_set:
            print(f"  ⏭️  중복 스킵: {bn}")
            continue

        count = process_file(f, OUT_DIR)
        if count > 0:
            total_files += 1
            total_rows += count
            print(f"  ✅ {bn}: {count}행")
        else:
            failed.append(bn)

    print(f"\n{'='*60}")
    print(f"변환 완료: {total_files}개 파일, {total_rows:,}행")
    if failed:
        print(f"실패: {len(failed)}개")
        for f in failed:
            print(f"  - {f}")


if __name__ == "__main__":
    main()
