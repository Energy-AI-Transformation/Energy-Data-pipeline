"""받은 태양광 허가 파일(표준·지자체 개별)을 표준 컬럼으로 맞추고, 파일별 매핑 보고서를 만든다.

규칙은 Energy-hub 의 normalize_extra_csv.py(AUTO_MAP·OVERRIDES·값 변환)를 그대로 불러 쓰고, 다음만 덧붙인다:
  1. 원동력/발전원 컬럼이 있으면 '태양' 이 들어간 행만 남긴다 (소수력 등 제외)
  2. 용량 컬럼 이름에 MW 가 있으면 ×1000, kWh 면 플래그
  3. 주소로 잡은 컬럼이 장소명일 위험이 있는 이름이거나, 값이 주소처럼 안 보이면 플래그
  4. 가동상태를 공통 범주로 정규화 (원값은 status_raw 에 보존), 못 맞춘 값은 보고서에 남김
  5. OVERRIDES 는 파일명 대신 '제공기관 + 제목' 으로 건다
  6. 인코딩 utf-8-sig → cp949 순으로 시도, zip 안의 csv 도 읽는다 (xlsx 는 건너뛰고 보고)
설비 목록이 아닌 파일(시간별 발전량 표, 주소·이름 둘 다 없음)은 kind=not_list 로 빼 둔다.

실행: uv run python -m pipeline.fetch_data.pv_facility.normalize [--date 20261201]
결과: data/pv_facility/normalized/<date>/facilities.csv, _report.csv
"""
import argparse
import csv
import importlib.util
import io
import json
import re
import zipfile
from pathlib import Path

ROOT = Path("data/pv_facility")
_spec = importlib.util.spec_from_file_location(
    "hub_norm", Path(__file__).parent / "_from_energy_hub/research/scripts/normalize_extra_csv.py")
hub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hub)
# 2026 행정구역 변경으로 제공기관명이 '전남광주통합특별시' 로 바뀌었는데 Energy-hub 규칙의 시도 목록에는 없다
hub.SIDO_MAP["전남광주통합특별시"] = "전남광주통합특별시"
hub.SIDO_KEYWORDS.append("전남광주통합특별시")

STD = [c for c in hub.STANDARD_COLS if c != "source_file"]
# 규칙 문서 1-1('kW 대소문자 변형 모두')이 코드에 빠져 있었고, 12-01 수집분에서 새로 나온 이름들. 공백·대소문자 무시로 비교한다.
EXTRA_MAP = {
    "태양광발전시설명": ["법인명 발전소명", "상호명", "사업자 상호", "사업의 내용(발전소명)", "시설명", "발전소명(RPS 설비명)", "사업장명"],
    "소재지도로명주소": ["설치장소 도로명주소", "설치장소도로명주소", "설치장소(도로명)"],
    "소재지지번주소": ["발전소주소(설치장소)", "발전소 소재지", "설치장소 지번주소", "설치장소지번주소", "설치장소(지번)", "설치장소 주소",
                 "설치장소 소재지주소", "대표소재지지번주소", "발전소위치", "사업장소(발전소 위치)", "설치 주소",
                 "발전소주소", "발전소 주소지", "발전소 주소", "설치주소", "설비 위치", "소재지주소"],
    "설비용량": ["설비허가 용량(kW)", "허가용량(킬로와트)", "허가용량(키로와트)", "허가 용량(kW)", "설비용량kW", "설비허가용량", "태양광발전기설치용량",
             "발전용량(KW)", "태양광 설비용량(KW)", "시설용량(kW)", "설비용량(단위_킬로와트)", "설치용량", "용량(KW)",
             "허가(MW)", "총 용량(MW)", "설비용량(MW)", "설비용량(키로와트시)"],
    "가동상태구분명": ["영업구분명", "사업상태", "허가상태", "준공여부", "가동상태명", "구분(인허가_공사진행중_사업개시)", "사업개시여부"],
    "허가일자": ["사업허가일", "사업허가일자", "허가일", "최초허가일"],
}
AGENCY = re.compile(r"공사|공단|발전|원자력|기술원|공기업|주식회사|\(주\)|㈜")


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def build_mapping(headers: list[str], name_key: str) -> dict:
    """Energy-hub 규칙(정확 일치) → 빠진 컬럼만 EXTRA_MAP·AUTO_MAP 을 공백·대소문자 무시로 다시 찾는다."""
    mapping = hub.build_mapping(headers, name_key)
    sq = {squash(h): h for h in headers}
    used = set(mapping.values())
    for col in STD:
        if col in mapping:
            continue
        for kw in EXTRA_MAP.get(col, []) + hub.AUTO_MAP.get(col, []):
            h = sq.get(squash(kw))
            if h and h not in used:
                mapping[col] = h
                used.add(h)
                break
    # 장소명·설치형태일 수 있는 컬럼('설치장소'·'위치' 등)을 주소로 잡았는데, 이름에 주소·소재지가 든 컬럼이 따로 있으면 그쪽을 쓴다
    for col, pat in (("소재지지번주소", r"지번|구주소|주소|소재지"), ("소재지도로명주소", r"도로명")):
        if mapping.get(col, "").strip() in RISKY_ADDR:
            alt = next((h for h in headers if h not in mapping.values() and re.search(pat, h)
                        and not (col == "소재지지번주소" and "도로명" in h)), None)
            if alt:
                mapping[col] = alt
    return mapping


SPLIT_ADDR = ["시군", "읍면동", "리동", "지번"]  # 주소가 칸별로 나뉜 파일(영천시 등)
FUEL_COL = re.compile(r"원동력|발전원|에너지원|발전방식|발전종류|연료")
RISKY_ADDR = {"위치", "설치장소", "설치위치", "설치장소명", "사업구역", "사업장소"}
ADDR_LIKE = re.compile(r"[가-힣]+(시|군|구|읍|면|동|리|로|길)\s*\S*\d")
HOURLY = {str(h) for h in range(1, 25)}
STATUS = [  # (정규화 값, 원값 패턴) — 앞에서부터 먼저 맞는 것
    ("폐지", r"폐지|폐기|취소|말소|철거|소멸"),
    ("중단", r"중단|휴지|휴업|정지|^x$"),
    ("미개시", r"미개시|미준공|공사|준비|허가|미가동|^n$"),
    ("가동", r"정상|가동|개시|운영|영업|준공|운전|발전중|^o$|^y$"),
]


def read_tables(path: Path) -> list[tuple[str, str]]:
    """(내부 이름, 텍스트) 목록. 디코딩 실패는 빈 목록."""
    blobs = []
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            blobs = [(n, z.read(n)) for n in z.namelist() if n.lower().endswith(".csv")]
    elif path.suffix.lower() == ".csv":
        blobs = [(path.name, path.read_bytes())]
    out = []
    for name, b in blobs:
        for enc in ("utf-8-sig", "cp949"):
            try:
                out.append((name, b.decode(enc)))
                break
            except UnicodeDecodeError:
                continue
    return out


def norm_status(v: str) -> str:
    s = v.strip().lower()
    if not s:
        return ""
    return next((k for k, p in STATUS if re.search(p, s)), "?")


def process(path: Path, kind: str, org: str, title: str) -> tuple[list[dict], dict]:
    rep = {"file": str(path.relative_to(ROOT)), "kind": kind, "org": org, "title": title,
           "rows_in": 0, "rows_out": 0, "non_solar_dropped": 0, "flags": [], "mapping": {}, "unmapped_status": set()}
    if path.suffix.lower() not in (".csv", ".zip"):
        rep["kind"], rep["flags"] = "skipped", [f"형식 {path.suffix}"]
        return [], rep
    tables = read_tables(path)
    if not tables:
        rep["kind"], rep["flags"] = "skipped", ["읽기 실패(인코딩/zip 안에 csv 없음)"]
        return [], rep

    rows_out = []
    name_key = f"{org} {title}"
    sido, sigungu = hub.extract_sido_sigungu(name_key.replace(" ", "_"))
    for inner, text in tables:
        reader = csv.DictReader(io.StringIO(text))
        headers = reader.fieldnames or []
        hs = {h.strip() for h in headers}
        mapping = build_mapping(headers, name_key)
        split = [h for h in headers if h.strip() in SPLIT_ADDR]
        if len(split) >= 3:
            mapping.pop("소재지지번주소", None)
            rep["flags"].append(f"칸별 주소 합침: {[h.strip() for h in split]}")
        has_addr = "소재지도로명주소" in mapping or "소재지지번주소" in mapping or len(split) >= 3
        if len(hs & HOURLY) >= 12 or (not has_addr and "태양광발전시설명" not in mapping):
            rep["kind"] = "not_list"
            rep["flags"].append(f"설비목록 아님: {sorted(hs)[:8]}")
            continue
        rep["mapping"].update({k: v.strip() for k, v in mapping.items()})
        if not has_addr:
            rep["flags"].append("주소 컬럼 없음")
        fuel = next((h for h in headers if FUEL_COL.search(h)), None)
        cap_src = (mapping.get("설비용량") or "").upper()
        cap_mult = 1000 if "MW" in cap_src and "KW" not in cap_src else 1
        if "KWH" in cap_src or "와트시" in cap_src:
            rep["flags"].append(f"용량 단위 kWh 컬럼: {cap_src}")
        if cap_mult != 1:
            rep["flags"].append(f"용량 MW→kW: {cap_src}")
        if not mapping.get("설비용량"):
            rep["flags"].append("용량 컬럼 없음")
        for c in ("소재지지번주소", "소재지도로명주소"):
            if mapping.get(c, "").strip() in RISKY_ADDR:
                rep["flags"].append(f"주소 후보 확인: {c}←'{mapping[c].strip()}'")

        addr_ok = addr_n = 0
        for row in reader:
            rep["rows_in"] += 1
            if fuel and row.get(fuel, "").strip() and "태양" not in row[fuel]:
                rep["non_solar_dropped"] += 1
                continue
            out = {c: str(row.get(mapping[c], "") or "").strip() if c in mapping else "" for c in STD}
            if len(split) >= 3 and not out["소재지지번주소"]:
                out["소재지지번주소"] = " ".join(row[h].strip() for h in split if row.get(h, "").strip())
            for c in ("소재지도로명주소", "소재지지번주소"):
                if out[c]:
                    addr_n += 1
                    addr_ok += bool(ADDR_LIKE.search(out[c]))
                    out[c] = hub.prepend_sido_sigungu(out[c], sido, sigungu)
            if out["소재지지번주소"] and not out["소재지도로명주소"] and hub.is_road_address(out["소재지지번주소"]):
                out["소재지도로명주소"], out["소재지지번주소"] = out["소재지지번주소"], ""
            cap = hub.normalize_capacity(out["설비용량"])
            out["설비용량"] = str(float(cap) * cap_mult) if cap and cap_mult != 1 else cap
            out["설치연도"] = hub.normalize_year(out["설치연도"])
            out["허가일자"] = hub.normalize_date(out["허가일자"])
            out["데이터기준일자"] = hub.normalize_date(out["데이터기준일자"])
            out["status_raw"] = out.pop("가동상태구분명")
            out["status"] = norm_status(out["status_raw"])
            if out["status"] == "?":
                rep["unmapped_status"].add(out["status_raw"])
            if not (out["소재지도로명주소"] or out["소재지지번주소"] or out["태양광발전시설명"]):
                continue
            out.update(source_kind=kind, source_org=org, source_file=rep["file"] + (f"!{inner}" if inner != path.name else ""))
            rows_out.append(out)
        if addr_n and addr_ok / addr_n < 0.5:
            rep["flags"].append(f"주소처럼 안 보임 {addr_ok}/{addr_n}")
        if fuel:
            rep["flags"].append(f"원동력 컬럼 '{fuel.strip()}' 로 태양광만 남김")
    rep["rows_out"] = len(rows_out)
    return rows_out, rep


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261201")
    a = ap.parse_args()
    out_dir = ROOT / "normalized" / a.date
    out_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    std = ROOT / "standard" / a.date
    for m in csv.DictReader((std / "_manifest.csv").open(encoding="utf-8-sig")):
        if m["status"] == "ok":
            jobs.append((std / m["file"], "standard", m["org"], ""))
    loc = ROOT / "local" / a.date
    for m in csv.DictReader((loc / "_manifest.csv").open(encoding="utf-8-sig")):
        if m["status"] == "ok":
            is_local_gov = bool(re.match(r"(서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|전라|전북|전남|경상|제주)", m["org"]))
            jobs.append((loc / m["file"], "local" if is_local_gov and not AGENCY.search(m["org"]) else "agency", m["org"], m["title"]))

    all_rows, reports = [], []
    for path, kind, org, title in jobs:
        rows, rep = process(path, kind, org, title)
        all_rows += rows
        rep["flags"] = " | ".join(rep["flags"])
        rep["mapping"] = json.dumps(rep["mapping"], ensure_ascii=False)
        rep["unmapped_status"] = " / ".join(sorted(rep["unmapped_status"]))[:300]
        reports.append(rep)

    cols = STD[:STD.index("가동상태구분명")] + ["status", "status_raw"] + STD[STD.index("가동상태구분명") + 1:] + [
        "source_kind", "source_org", "source_file"]
    with (out_dir / "facilities.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(all_rows)
    with (out_dir / "_report.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(reports[0]))
        w.writeheader()
        w.writerows(reports)
    kinds = {}
    for r in reports:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    print(f"파일 {len(reports)} {kinds} → 행 {len(all_rows):,}  ({out_dir})")
    print(f"플래그 있는 목록 파일: {sum(1 for r in reports if r['flags'] and r['kind'] in ('standard', 'local'))}")


if __name__ == "__main__":
    main()
