"""태양광 인허가 설비별 키와 중복 보고서를 만든다.

리포 루트에서 실행: uv run python -m pipeline.fetch_data.pv_facility.permit_key
입력: 원본 CSV, 20261201 정규화 폴더의 _report.csv와 두 설비 CSV.
결과: 같은 정규화 폴더의 facilities_permit_key.csv와 _permit_key_dups.txt(중복이 있을 때).
"""

import csv
import io
from collections import Counter, defaultdict
from hashlib import sha1
from itertools import islice, zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from . import normalize
from .dedupe import parse_addr
from .geocode import clean_addr_for_geocode

PERMIT_COLUMNS = ("허가번호", "인허가번호", "인허가관리번호")
FACILITY_COLUMNS = ("태양광발전시설명", "소재지지번주소", "소재지도로명주소", "설비용량", "허가일자")
MEMBER_COLUMNS = ("name", "jibun", "road", "capacity", "permit_date")
DASHES = str.maketrans({char: "-" for char in "‐‑‒–—−﹣－"})
OUTPUT = "facilities_permit_key.csv"
REPORT = "_permit_key_dups.txt"


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        yield from csv.DictReader(file)


def permit_key(sido, number):
    return f"permit:{sido}:{number}"


def normalize_number(raw):
    return "".join(raw.translate(DASHES).split())


def address_input(row):
    """주소·용량·허가일·이름. 이름을 넣는 까닭: 같은 번지에 100kW 미만으로 쪼갠 '○○1호·2호' 가 주소·용량·허가일까지 같다."""
    jibun, road, capacity, date = (row[column] for column in FACILITY_COLUMNS[1:])
    name = "".join(row.get(FACILITY_COLUMNS[0], "").split())
    address = clean_addr_for_geocode(jibun)
    if address:
        return (address, capacity, date, name), jibun
    return (clean_addr_for_geocode(road), capacity, date, name), road


def address_key(parts):
    return "addr:" + sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def source_permits(report):
    """members에 원본 행 번호가 없어 normalize.py의 필드 변환으로 대조한다."""
    path = normalize.ROOT / report["file"]
    name_key = f'{report["org"]} {report["title"]}'
    sido, sigungu = normalize.hub.extract_sido_sigungu(name_key.replace(" ", "_"))
    tables = normalize.read_tables(path)
    if not tables and int(report["rows_out"]):
        raise ValueError(f"정규화 보고서에 집계된 원본을 읽을 수 없음: {path}")
    for inner, content in tables:
        reader = csv.DictReader(io.StringIO(content))
        headers = reader.fieldnames or []
        columns = {normalize.squash(column): column for column in headers}
        permits = [(rank, columns[column]) for rank, column in enumerate(PERMIT_COLUMNS) if column in columns]
        if not permits:
            continue
        source = report["file"] + (f"!{inner}" if inner != path.name else "")
        mapping = normalize.build_mapping(headers, name_key)
        split = [column for column in headers if column.strip() in normalize.SPLIT_ADDR]
        if len(split) >= 3:
            mapping.pop("소재지지번주소", None)
        cap_column = mapping.get("설비용량", "").upper()
        cap_mw = "MW" in cap_column and "KW" not in cap_column
        fuel = next((column for column in headers if normalize.FUEL_COL.search(column)), None)

        index = defaultdict(list)
        for raw_row in reader:
            fuel_value = (raw_row.get(fuel) or "").strip() if fuel else ""
            if fuel_value and "태양" not in fuel_value:
                continue
            name, jibun, road, capacity, date = (
                (raw_row.get(mapping[column]) or "").strip() if column in mapping else ""
                for column in FACILITY_COLUMNS
            )
            if len(split) >= 3:
                jibun = " ".join(raw_row[column].strip() for column in split if (raw_row.get(column) or "").strip())
            jibun = normalize.hub.prepend_sido_sigungu(jibun, sido, sigungu)
            road = normalize.hub.prepend_sido_sigungu(road, sido, sigungu)
            if jibun and not road and normalize.hub.is_road_address(jibun):
                jibun, road = "", jibun
            capacity = normalize.hub.normalize_capacity(capacity)
            if capacity and cap_mw:
                capacity = str(float(capacity) * 1000)
            signature = (name, jibun, road, capacity, normalize.hub.normalize_date(date))
            candidates = index[signature]
            for rank, column in permits:
                raw_number = raw_row.get(column) or ""
                number = normalize_number(raw_number)
                if number.strip("-"):
                    candidates.append((rank, number, source, raw_number))
                    break
        yield source, index


def load_permits(directory, reports):
    sources = {
        source: index
        for report in reports.values() if report["kind"] in {"local", "standard"}
        for source, index in source_permits(report)
    }
    owners = {}
    selected = {}
    for member in csv_rows(directory / "facilities_members.csv"):
        source, facility_id = member["source_file"], member["facility_id"]
        if facility_id == "-1" or source not in sources:
            continue
        signature = tuple(member[column] for column in MEMBER_COLUMNS)
        candidates = sources[source].get(signature)
        if candidates is None:
            raise ValueError(f"원본 행을 찾을 수 없음: {source}, 설비 {facility_id}")
        if candidates:
            if owners.setdefault((source, signature), facility_id) != facility_id:
                raise ValueError(f"허가번호 원본 행의 설비 후보가 여러 개임: {source}, {signature}")
            candidate = min(candidates)
            selected[facility_id] = min(candidate, selected.get(facility_id, candidate))
    return selected


def duplicate_report(facilities, results, counts, permits, summary):
    groups = defaultdict(list)
    for row in csv_rows(facilities):
        facility_id = row["facility_id"]
        key, basis = results[facility_id]
        if counts[key] < 2:
            continue
        if basis == "permit":
            _, _, source, raw_number = permits[facility_id]
            details = source, raw_number
        else:
            details = address_input(row)
        groups[key].append((facility_id, row["태양광발전시설명"], details))

    types, extra_rows = Counter(), Counter()
    examples = defaultdict(list)
    for key, group in groups.items():
        first_values = {detail[0] for _, _, detail in group}
        raw_values = {detail[1] for _, _, detail in group}
        if key.startswith("permit:"):
            if len(raw_values) > 1:
                cause = "허가번호 공백·하이픈 정규화 후 동일"
            elif len(first_values) < len(group):
                cause = "같은 원본 파일에서 같은 시도·허가번호"
            else:
                cause = "서로 다른 원본 파일에서 같은 시도·허가번호"
        elif len(first_values) > 1:
            cause = "서로 다른 입력의 절단 SHA-1 일치"
        else:
            missing = [label for label, value in zip(("주소", "용량", "허가일"), next(iter(first_values))) if not value]
            if missing:
                cause = f"주소 기반 입력 동일 ({'·'.join(missing)} 누락)"
            elif len(raw_values) > 1:
                cause = "주소 정제 후 주소·용량·허가일 동일"
            else:
                cause = "주소·용량·허가일 동일"
        types[cause] += 1
        extra_rows[cause] += len(group) - 1
        if len(examples[cause]) < 10:
            examples[cause].append(f"{cause} | {key} | {len(group):,}행 | {group[:4]!r}")

    lines = [summary, "", "원인별 건수 (키 수 / 첫 행을 제외한 중복 행 수)"]
    lines.extend(f"{cause}: {count:,}개 / {extra_rows[cause]:,}행" for cause, count in types.most_common())
    lines.extend(("", "예시 (키별 설비 ID, 이름, 원본 번호 또는 주소 정보, 최대 4행)"))
    samples = (example for batch in zip_longest(*examples.values()) for example in batch if example is not None)
    lines.extend(islice(samples, 10))
    return "\n".join(lines) + "\n"


def main():
    sample = dict(zip(FACILITY_COLUMNS[1:], ("충청북도 괴산군 문광면 12번지 3호", "다른 도로명 1", "10.0", "2026-01-02")))
    sample_parts, _ = address_input(sample)
    assert (
        permit_key("충북", normalize_number(" 2026 – 01 ")),
        address_key(sample_parts),
    ) == ("permit:충북:2026-01", "addr:e31b1334f48076ae")

    directory = normalize.ROOT / "normalized" / "20261201"
    reports = {row["file"]: row for row in csv_rows(directory / "_report.csv")}
    permits = load_permits(directory, reports)
    facilities = directory / "facilities_geocoded.csv"
    results = {}
    for row in csv_rows(facilities):
        facility_id = row["facility_id"]
        if facility_id in results:
            raise ValueError(f"중복 facility_id: {facility_id}")
        if facility_id in permits:
            _, number, source, _ = permits[facility_id]
            sido = row["sido"] or parse_addr(reports[source.partition("!")[0]]["org"])["sido"]
            if not sido:
                raise ValueError(f"허가번호 시도를 찾을 수 없음: {source}, 설비 {facility_id}")
            results[facility_id] = permit_key(sido, number), "permit"
        else:
            parts, _ = address_input(row)
            results[facility_id] = address_key(parts), "addr"
    missing = permits.keys() - results.keys()
    if missing:
        raise ValueError(f"지오코딩 결과에 허가번호를 찾은 설비 {len(missing):,}개가 없음")

    counts = Counter(key for key, _ in results.values())
    basis_counts = Counter(basis for _, basis in results.values())
    duplicate_rows = len(results) - len(counts)
    duplicate_keys = sum(count > 1 for count in counts.values())
    summary = (
        f"설비 {len(results):,}행, permit {basis_counts['permit']:,}행, addr {basis_counts['addr']:,}행\n"
        f"중복 {duplicate_rows:,}행 (첫 행 제외), 중복 키 {duplicate_keys:,}개"
    )
    with TemporaryDirectory(dir=directory) as temp:
        output = Path(temp) / OUTPUT
        with output.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            # 키까지 같으면(이름·주소·용량·허가일 모두 동일) 같은 설비의 이중 입력으로 보고 가장 작은 facility_id 로 합친다.
            # dup_of 가 채워진 행은 DB2 에 적재하지 않는다.
            first = {}
            for facility_id in sorted(results, key=int):
                first.setdefault(results[facility_id][0], facility_id)
            writer.writerow(("facility_id", "permit_key", "key_basis", "dup_of"))
            writer.writerows((facility_id, key, basis, "" if first[key] == facility_id else first[key])
                             for facility_id, (key, basis) in results.items())
        if duplicate_rows:
            report = Path(temp) / REPORT
            report.write_text(duplicate_report(facilities, results, counts, permits, summary), encoding="utf-8")
            report.replace(directory / REPORT)
        else:
            (directory / REPORT).unlink(missing_ok=True)
        output.replace(directory / OUTPUT)
    print(summary)


if __name__ == "__main__":
    main()
