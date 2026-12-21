"""AI Hub 71348 NAS 보관본 점검 (읽기 전용).

기대 ZIP 31개가 있는지, 묶음별로 라벨·메타·영상 파일 이름이 서로 맞는지 ZIP 중앙 디렉터리만 읽어 확인한다.
압축을 풀지 않고, CRC·SHA-256 도 보지 않는다. NAS·DB 에 쓰지 않고 외부 API 도 부르지 않는다.

    python3 ops/scripts/verify_aihub_71348.py            # 종료코드 0 = 완료, 1 = 누락·손상·불일치, 2 = NAS 없음
    python3 ops/scripts/verify_aihub_71348.py --self-test
"""
import argparse
import os
import sys
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

ROOT = Path("/mnt/iscsi/pv-images/aihub_71348")
ROLES = ("label", "meta", "image")
SUFFIXES = {"label": {".json"}, "meta": {".json"}, "image": {".tif", ".tiff", ".png", ".jpg", ".jpeg"}}
WRITING_SECONDS = 600  # 열리지 않는 ZIP 이 이 시간 안에 바뀌었으면 손상이 아니라 쓰는 중으로 본다

# `aihubshell -mode l -datasetkey 71348` 목록 (2026-12-20). 앞 숫자는 filekey.
EXPECTED = """
485624 1m급 인공위성영상레이다(SAR) 참고영상.zip
485625 TS_TS_태양광 발전현황 데이터_12cm급 항공●드론 이미지_Solar panel.zip
485626 TS_TS_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_Solar panel.zip
485627 TS_TS_태양광 발전현황 데이터_25cm급 항공이미지_Solar panel.zip
485628 TS_TS_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485629 TS_TS_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
485630 TL_TL_01.라벨링데이터_태양광 발전현황 데이터_12cm급 항공●드론 이미지_Solar panel.zip
485631 TL_TL_01.라벨링데이터_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_solar panel.zip
485632 TL_TL_01.라벨링데이터_태양광 발전현황 데이터_25cm급 항공이미지_Solar panel.zip
485633 TL_TL_01.라벨링데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485634 TL_TL_01.라벨링데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
485635 TL_TL_02.메타데이터_태양광 발전현황 데이터_12cm급 항공●드론 이미지_solar panel.zip
485636 TL_TL_02.메타데이터_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_solar panel.zip
485637 TL_TL_02.메타데이터_태양광 발전현황 데이터_25cm급 항공이미지_solar panel.zip
485638 TL_TL_02.메타데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485639 TL_TL_02.메타데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
485640 VS_VS_태양광 발전현황 데이터_12cm급 항공●드론 이미지_Solar panel.zip
485641 VS_VS_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_Solar panel.zip
485642 VS_VS_태양광 발전현황 데이터_25cm급 항공이미지_Solar panel.zip
485643 VS_VS_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485644 VS_VS_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
485645 VL_VL_01.라벨링데이터_태양광 발전현황 데이터_12cm급 항공●드론 이미지_solar panel.zip
485646 VL_VL_01.라벨링데이터_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_solar panel.zip
485647 VL_VL_01.라벨링데이터_태양광 발전현황 데이터_25cm급 항공이미지_Solar panel.zip
485648 VL_VL_01.라벨링데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485649 VL_VL_01.라벨링데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
485650 VL_VL_02.메타데이터_태양광 발전현황 데이터_12cm급 항공●드론 이미지_solar panel.zip
485651 VL_VL_02.메타데이터_태양광 발전현황 데이터_1m급 인공위성영상레이다(SAR)_solar panel.zip
485652 VL_VL_02.메타데이터_태양광 발전현황 데이터_25cm급 항공이미지_solar panel.zip
485653 VL_VL_02.메타데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Roof.zip
485654 VL_VL_02.메타데이터_태양광 적지분석 데이터_25cm급 항공●드론 이미지_Top.zip
"""


def normalize(name):
    """목록은 공백, 내려받은 파일은 밑줄을 쓰고 'Solar/solar' 대소문자도 섞여 있다."""
    return unicodedata.normalize("NFC", name).replace(" ", "_").casefold()


def classify(name):
    """ZIP 이름 -> (원천 구분 TS/TL/VS/VL/Other, 역할, 묶음 이름)."""
    source = name[:2] if name[:3] in ("TS_", "TL_", "VS_", "VL_") else "Other"
    if source == "Other":
        return source, None, None
    rest = normalize(name)[6:]  # 'ts_ts_' 제거
    for prefix, role in (("01.라벨링데이터_", "label"), ("02.메타데이터_", "meta")):
        if rest.startswith(prefix):
            return source, role, rest.removeprefix(prefix).removesuffix(".zip")
    return source, "image", rest.removesuffix(".zip")


def member_key(filename):
    """'/S2021SAB00038201_META.json' -> 'S2021SAB00038201'."""
    # 학습용 25cm 두 라벨에서 첫 S만 소문자다. 원본 경로는 그대로 둔다.
    # 같은 역할 안에서 대소문자만 다른 이름이 겹치면 reconcile이 중복으로 거절한다.
    return unicodedata.normalize("NFC", PurePosixPath(filename).stem).casefold().removesuffix("_meta")


def read_archive(path):
    """(상태, 파일 항목 이름 목록 또는 사유). 상태는 ok / writing / damaged."""
    try:
        if any(p.name.startswith(path.name + ".part") for p in path.parent.iterdir()):
            return "writing", "분할 파일 병합 전"
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
    except FileNotFoundError:
        return "writing", "점검 중 옮겨짐"
    except (zipfile.BadZipFile, OSError) as error:
        recent = time.time() - path.stat().st_mtime < WRITING_SECONDS
        return ("writing" if recent else "damaged"), str(error)
    # zipfile 은 앞이나 중간 조각이 빠지거나 겹쳐도 열어 주지만, 그때는 첫 항목 위치가 0 이 아니다.
    if not members or min(m.header_offset for m in members) != 0:
        return "damaged", "항목이 없거나 조각이 빠짐"
    return "ok", [m.filename for m in members if not m.is_dir()]


def reconcile(names):
    """{역할: 항목 이름 목록} -> 불일치 설명 목록. 아직 없는 역할은 비교하지 않는다."""
    problems, keys = [], {}
    for role, filenames in names.items():
        good = [f for f in filenames if PurePosixPath(f).suffix.lower() in SUFFIXES[role]]
        if len(good) != len(filenames):
            problems.append(f"{role}: 예상 밖 확장자 {len(filenames) - len(good)}개")
        counts = Counter(map(member_key, good))
        repeated = sorted(k for k, n in counts.items() if n > 1)
        if repeated:
            problems.append(f"{role}: 중복 이름 {len(repeated)}개, 예 {repeated[:3]}")
        keys[role] = set(counts)
    everything = set().union(*keys.values())
    for role, present in keys.items():
        absent = sorted(everything - present)
        if absent:
            problems.append(f"{role}: 다른 쪽에만 있는 이름 {len(absent)}개, 예 {absent[:3]}")
    return problems


def verify(root):
    expected = [line.split(" ", 1) for line in EXPECTED.strip().splitlines()]
    known = {normalize(name) for _, name in expected}
    found, unknown = defaultdict(list), []
    for path in sorted(p for p in root.rglob("*") if p.suffix.lower() == ".zip"
                       and ".partial" not in p.relative_to(root).parts and p.is_file()):
        key = normalize(path.name)
        if key in known:
            found[key].append(path)
        else:
            unknown.append(path)

    totals, ready, entries = Counter(), Counter(), Counter()
    groups = defaultdict(dict)
    missing, writing, damaged = [], [], []
    for filekey, name in expected:
        source, role, group = classify(name)
        totals[source] += 1
        if role:
            groups[source[0], group]  # 파일이 하나도 없는 묶음도 표에 남긴다
        results = [(path, *read_archive(path)) for path in found[normalize(name)]]
        usable = [members for _, state, members in results if state == "ok"]
        # 같은 ZIP 이 작업 폴더에도 있으면 정상인 사본 하나만 있으면 된다.
        if usable:
            ready[source] += 1
            entries[source] += len(usable[0])
            if role:
                groups[source[0], group][role] = usable[0]
        elif not results:
            missing.append(f"{filekey} {name}")
        else:
            path, state, reason = results[0]
            (writing if state == "writing" else damaged).append(f"{filekey} {path.relative_to(root)}: {reason}")

    print(f"{root}\n\n구분   ZIP     항목 수")
    for source in ("TS", "TL", "VS", "VL", "Other"):
        print(f"{source:<6} {ready[source]:>2}/{totals[source]:<2} {entries[source]:>9,}")

    mismatched = False
    print("\n묶음별 이름 대조 (label / meta / image)")
    for (split, group), names in sorted(groups.items()):
        problems = reconcile(names) if names else []
        mismatched |= bool(problems)
        counts = " / ".join(f"{len(names[r]):,}" if r in names else "-" for r in ROLES)
        status = "불일치" if problems else "일치" if len(names) == 3 else "비교 불가" if len(names) < 2 else "있는 것끼리 일치"
        print(f"  {'Training' if split == 'T' else 'Validation':<10} {group}: {counts}  {status}")
        for problem in problems:
            print(f"      {problem}")

    for title, lines in (("누락", missing), ("쓰는 중 (집계 제외)", writing), ("손상", damaged),
                         ("목록에 없는 ZIP (참고)", [str(p.relative_to(root)) for p in unknown])):
        if lines:
            print(f"\n{title} {len(lines)}개")
            print("\n".join(f"  {line}" for line in lines))

    complete = not (missing or writing or damaged or mismatched)
    print(f"\n결과: {'완료' if complete else '미완료'} (ZIP {ready.total()}/{len(expected)})")
    return 0 if complete else 1


def self_test():
    expected = [line.split(" ", 1) for line in EXPECTED.strip().splitlines()]
    assert len(expected) == 31 and len({normalize(n) for _, n in expected}) == 31
    roles = defaultdict(set)
    for _, name in expected:
        source, role, group = classify(name)
        if role:
            roles[source[0], group].add(role)
    assert len(roles) == 10 and all(r == set(ROLES) for r in roles.values()), roles
    good = {"label": ["/A.json"], "meta": ["/A_META.json"], "image": ["/A.tif"]}
    assert reconcile(good) == []
    assert not reconcile({**good, "label": ["/a.json"]})
    assert reconcile({**good, "label": ["/a.json", "/A.json"]})
    assert reconcile({**good, "image": ["/B.tif"]})
    assert reconcile({**good, "image": ["/A.tif", "/x/A.tif"]})
    print("self-test 통과")


def main():
    parser = argparse.ArgumentParser(description="AI Hub 71348 NAS 보관본 점검 (읽기 전용)")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.root.is_dir() or (args.root == ROOT and os.stat(ROOT).st_dev == os.stat("/").st_dev):
        print(f"NAS 경로가 없거나 마운트되지 않았다: {args.root}", file=sys.stderr)
        return 2
    return verify(args.root)


if __name__ == "__main__":
    sys.exit(main())
