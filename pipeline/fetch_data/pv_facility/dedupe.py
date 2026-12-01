"""표준데이터·지자체 개별 파일의 같은 설비를 묶어 하나로 합친다.

같은 설비로 보는 조건 (서로 다른 원본 파일의 행끼리만 — 같은 파일 안의 두 행은 다른 설비로 본다):
  A. 시군구·읍면동리·번지가 같고 용량이 가깝고(1kW 또는 1%) 이름도 맞는다
  B. 시군구·이름이 같고 용량이 가깝다 (한쪽은 지번, 한쪽은 도로명만 있는 경우)
  이름이 맞는다 = 정규화한 이름이 같거나 한쪽이 다른 쪽을 포함하고, 이름 속 숫자(호기)가 같다.
  묶음 단위로 검사한다: 합칠 두 묶음의 모든 이름이 서로 맞고 원본 파일이 겹치지 않아야 한다.
  이름 없는 행은 붙을 수 있는 묶음이 하나뿐일 때만 붙이고, 둘 이상이면 그중 하나의 중복으로 보고 목록에서 뺀다.
  가린 이름(전**발전소)은 * 한 자를 아무 글자 한 자로 본다.
  같은 파일 안이라도 이름·주소가 같고 용량이 가까운 행은 하나로 본다(주소 끝 괄호만 다른 중복 행).
  만수1호·만수2호처럼 주소·용량이 같아도 호기가 다르면 다른 설비다.
묶음의 대표 행: 데이터기준일자가 가장 최근인 행 → 빈 칸은 같은 묶음의 다른 행으로 채운다.
제외: 공기업·공단(agency). 자가용 공공시설 목록은 self_use=1 로 표시만 한다.
좌표: 원본 위경도가 있으면 coord='source', 번지·건물번호가 없는 주소는 coord='none'(세부좌표없음), 나머지는 'geocode'(지오코딩 대상).

실행: uv run python -m pipeline.fetch_data.pv_facility.dedupe [--date 20261201]
결과: data/pv_facility/normalized/<date>/facilities_dedup.csv, facilities_members.csv(원본 행→설비), _dedup_stats.txt
"""
import argparse
import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path("data/pv_facility/normalized")
SIDO = [("서울", "서울"), ("부산", "부산"), ("대구", "대구"), ("인천", "인천"), ("광주", "전남광주"), ("대전", "대전"),
        ("울산", "울산"), ("세종", "세종"), ("경기", "경기"), ("강원", "강원"), ("충청북", "충북"), ("충북", "충북"),
        ("충청남", "충남"), ("충남", "충남"), ("전라북", "전북"), ("전북", "전북"), ("전라남", "전남광주"), ("전남", "전남광주"),
        ("경상북", "경북"), ("경북", "경북"), ("경상남", "경남"), ("경남", "경남"), ("제주", "제주")]
SELF_USE = re.compile(r"공공|공영|청사|주차장|경로당|복지|공유재산|자가|시설물")
NAME_NOISE = re.compile(r"\(주\)|㈜|주식회사|유한회사|\(유\)|농업회사법인|태양광|발전소|발전|에너지|솔라|solar|[\s\-_.·,()\[\]]", re.I)


def parse_addr(addr: str) -> dict:
    """주소 → 시도·시군구·읍면동리·번지(산 포함)·도로명·건물번호."""
    a = re.sub(r"\([^)]*\)", " ", addr).replace(",", " ")
    t = a.split()
    out = {"sido": "", "sgg": "", "emd": "", "dong": "", "num": "", "road": "", "bldg": ""}
    if t:
        out["sido"] = next((v for k, v in SIDO if t[0].startswith(k)), "")
        if out["sido"]:
            t = t[1:]
    if t and re.search(r"[시군구]$", t[0]):
        out["sgg"], t = t[0], t[1:]
        if t and out["sgg"].endswith("시") and re.search(r"구$", t[0]):  # 수원시 장안구 → 수원시
            t = t[1:]
    out["emd"] = next((x for x in t if re.search(r"[읍면동]$", x)), "")
    if out["sido"] == "세종" and not out["sgg"]:
        out["sgg"] = "세종시"
    for i, x in enumerate(t):
        if re.search(r"(로|길)$", x) or re.search(r"(로|길)\d", x):
            out["road"] = re.sub(r"\d+$", "", x) if re.search(r"(로|길)\d+$", x) and not re.search(r"번길", x) else x
            m = re.search(r"\d+(-\d+)?", " ".join(t[i + 1:i + 2]))
            out["bldg"] = m.group(0) if m else ""
            break
        if re.search(r"[읍면동리가]$", x) and not out["dong"] or re.search(r"[동리가]$", x):
            out["dong"] = x
            m = re.match(r"(산)?\s*(\d+)(-\d+)?", " ".join(t[i + 1:i + 3]).replace("번지", ""))
            if m:
                out["num"] = (m.group(1) or "") + m.group(2) + (m.group(3) or "")
    return out


def norm_name(n: str) -> tuple[str, str]:
    s = NAME_NOISE.sub("", n.lower())
    return s, "".join(re.findall(r"\d+", s))


def name_match(a: tuple[str, str], b: tuple[str, str]) -> bool:
    if not a[0] or not b[0]:
        return True
    for x, y in ((a[0], b[0]), (b[0], a[0])):
        if "*" in x or "○" in x:  # 가린 글자 한 자 = 아무 글자 한 자
            pat = re.escape(x).replace(r"\*", ".").replace("○", ".")
            if len(x.strip("*○")) >= 1 and re.fullmatch(pat, y):
                return True
    short, long_ = sorted((a[0], b[0]), key=len)
    return (a[0] == b[0] or (len(short) >= 3 and short in long_)) and a[1] == b[1]


def cap_val(v: str):
    try:
        return float(v)
    except ValueError:
        return None


def cap_close(a: float, b: float) -> bool:
    """정수로 잘린 파일(98 vs 98.55)도 있어 1kW 또는 1% 중 큰 값까지 같은 용량으로 본다."""
    return abs(a - b) <= max(1.0, 0.01 * max(a, b))


def masked(s: str) -> bool:
    return "*" in s or "○" in s


def typo1(a: str, b: str) -> bool:
    """길이가 같고 한 글자만 다르다 (2글자 이상)."""
    return len(a) == len(b) >= 2 and sum(x != y for x, y in zip(a, b)) == 1


class DSU:
    """묶음마다 원본 파일·이름을 들고 다니며, 같은 파일이 겹치거나 이름이 안 맞는 묶음끼리는 합치지 않는다.
    (이름 없는 행 하나가 같은 번지의 서로 다른 발전소 두 곳을 이어 버리는 연쇄를 막는다.)"""

    def __init__(self, files, names):
        self.p = list(range(len(files)))
        self.files = [{f} for f in files]
        self.names = [{n} if n[0] else set() for n in names]

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def can_union(self, a, b, ignore_names: bool = False) -> bool:
        a, b = self.find(a), self.find(b)
        if a == b or self.files[a] & self.files[b]:
            return False
        return ignore_names or all(name_match(x, y) for x in self.names[a] for y in self.names[b])

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        self.p[a] = b
        self.files[b] |= self.files[a]
        self.names[b] |= self.names[a]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261201")
    d = ROOT / ap.parse_args().date
    titles = {r["file"]: r["title"] for r in csv.DictReader((d / "_report.csv").open(encoding="utf-8-sig"))}
    rows = [r for r in csv.DictReader((d / "facilities.csv").open(encoding="utf-8-sig")) if r["source_kind"] != "agency"]

    # 같은 파일 안 완전 중복 행 제거
    seen, uniq = set(), []
    for r in rows:
        k = tuple(r.values())
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    exact_dup = len(rows) - len(uniq)
    rows = uniq

    P, N, C = [], [], []
    for r in rows:
        p = parse_addr(r["소재지지번주소"])
        q = parse_addr(r["소재지도로명주소"])
        p["road"], p["bldg"] = p["road"] or q["road"], p["bldg"] or q["bldg"]
        for k in ("sido", "sgg", "emd"):
            p[k] = p[k] or q[k]
        P.append(p)
        N.append(norm_name(r["태양광발전시설명"]))
        C.append(cap_val(r["설비용량"]))
        r["_file"] = r["source_file"].split("!")[0]

    # 시군 없이 읍면부터 적힌 주소(전북 통합 파일 등): 다른 행에서 (시도, 읍면) → 시군구 가 하나로 정해지면 채운다
    emd_map = defaultdict(Counter)
    for p in P:
        if p["sido"] and p["sgg"] and p["emd"]:
            emd_map[(p["sido"], p["emd"])][p["sgg"]] += 1
    filled = 0
    for p in P:
        if not p["sgg"] and p["emd"]:
            c = emd_map.get((p["sido"], p["emd"]))
            if c and len(c) == 1:
                p["sgg"] = next(iter(c))
                filled += 1

    dsu = DSU([r["_file"] for r in rows], N)
    links = Counter()
    ambiguous: set[int] = set()

    # 같은 파일 안 유사중복: 이름(비어 있지 않음)·주소키가 같고 용량이 가까운 행 (예: 주소 끝 '(공유수면)' 만 다른 두 행)
    near = defaultdict(list)
    for i in range(len(rows)):
        if N[i][0] and C[i] is not None:
            addr = (P[i]["dong"], P[i]["num"]) if P[i]["num"] else (P[i]["road"], P[i]["bldg"])
            near[(rows[i]["_file"], P[i]["sido"], P[i]["sgg"], addr, N[i])].append(i)
    for g in near.values():
        for j in g[1:]:
            if cap_close(C[g[0]], C[j]) and dsu.find(g[0]) != dsu.find(j):
                dsu.union(j, g[0])
                links["같은파일_유사중복"] += 1

    def link(keyfn, tag):
        groups = defaultdict(list)
        for i in range(len(rows)):
            k = keyfn(i)
            if k:
                groups[k].append(i)
        for g in groups.values():
            if len(g) < 2:
                continue
            def ok(i, j):
                if C[i] is None or C[j] is None or not cap_close(C[i], C[j]):
                    return False
                if dsu.can_union(i, j):
                    return True
                # 오타 한 글자(효정/혜정): 허가일까지 같으면 같은 이름으로 본다
                d_i, d_j = rows[i]["허가일자"], rows[j]["허가일자"]
                return (bool(d_i) and d_i == d_j and N[i][1] == N[j][1] and typo1(N[i][0], N[j][0])
                        and dsu.can_union(i, j, ignore_names=True))
            # 1) 이름 있는 행끼리 (가린 이름은 2) 로)
            named = [i for i in g if N[i][0] and not masked(N[i][0])]
            for x in range(len(named)):
                for y in range(x + 1, len(named)):
                    i, j = named[x], named[y]
                    if ok(i, j):
                        dsu.union(i, j)
                        links[tag] += 1
            # 2) 이름 없는 행·가린 이름 행은 붙을 수 있는 묶음이 딱 하나일 때만
            for i in (i for i in g if not N[i][0] or masked(N[i][0])):
                roots = {dsu.find(j) for j in g if j != i and ok(i, j)}
                if len(roots) == 1:
                    dsu.union(i, roots.pop())
                    links[tag] += 1
                elif len(roots) > 1:
                    ambiguous.add(i)

    link(lambda i: (P[i]["sido"], P[i]["sgg"], P[i]["dong"], P[i]["num"]) if P[i]["num"] else None, "A_지번")
    link(lambda i: (P[i]["sido"], P[i]["sgg"], P[i]["road"], P[i]["bldg"]) if P[i]["bldg"] else None, "A_도로명")
    link(lambda i: (P[i]["sido"], P[i]["sgg"], N[i][0], N[i][1]) if len(N[i][0]) >= 2 else None, "B_이름")

    clusters = defaultdict(list)
    for i in range(len(rows)):
        clusters[dsu.find(i)].append(i)
    # 같은 번지에 붙을 설비가 둘 이상이라 못 붙인 이름 없는 행: 그 중 하나의 중복으로 보고 목록에서 뺀다 (members 에는 facility_id=-1)
    dropped = [c[0] for k, c in list(clusters.items()) if len(c) == 1 and c[0] in ambiguous]
    for i in dropped:
        del clusters[dsu.find(i)]

    fields = [k for k in rows[0] if not k.startswith("_") and k not in ("source_kind", "source_org", "source_file")]
    out, member_rows = [], []
    for cid, members in enumerate(clusters.values()):
        for i in members:
            member_rows.append({"facility_id": cid, "source_kind": rows[i]["source_kind"], "source_org": rows[i]["source_org"],
                                "source_file": rows[i]["source_file"], "name": rows[i]["태양광발전시설명"],
                                "jibun": rows[i]["소재지지번주소"], "road": rows[i]["소재지도로명주소"], "capacity": rows[i]["설비용량"],
                                "permit_date": rows[i]["허가일자"]})
        members.sort(key=lambda i: (rows[i]["데이터기준일자"], rows[i]["source_kind"] == "standard"), reverse=True)
        rec = {f: rows[members[0]][f] for f in fields}
        for i in members[1:]:
            for f in fields:
                if not rec[f] and rows[i][f]:
                    rec[f] = rows[i][f]
        # 번지 있는 주소가 다른 행에 있으면 그것을 쓴다
        if not P[members[0]]["num"]:
            better = next((i for i in members if P[i]["num"]), None)
            if better is not None:
                rec["소재지지번주소"] = rows[better]["소재지지번주소"]
        has_num = any(P[i]["num"] or P[i]["bldg"] for i in members)
        rec["coord"] = "source" if rec["위도"] and rec["경도"] else ("geocode" if has_num else "none")
        rec["sgg"] = next((P[i]["sgg"] for i in members if P[i]["sgg"]), "")
        rec["sido"] = next((P[i]["sido"] for i in members if P[i]["sido"]), "")
        rec["self_use"] = int(all(rows[i]["source_kind"] == "local" and SELF_USE.search(titles.get(rows[i]["_file"], ""))
                                  for i in members))
        rec["in_standard"] = int(any(rows[i]["source_kind"] == "standard" for i in members))
        rec["in_local"] = int(any(rows[i]["source_kind"] == "local" for i in members))
        rec["n_rows"] = len(members)
        rec["sources"] = " | ".join(sorted({rows[i]["source_org"] + ":" + rows[i]["source_kind"] for i in members}))
        rec["facility_id"] = cid
        out.append(rec)

    cols = ["facility_id"] + fields + ["sido", "sgg", "coord", "self_use", "in_standard", "in_local", "n_rows", "sources"]
    with (d / "facilities_dedup.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(out)
    for i in dropped:
        member_rows.append({"facility_id": -1, "source_kind": rows[i]["source_kind"], "source_org": rows[i]["source_org"],
                            "source_file": rows[i]["source_file"], "name": rows[i]["태양광발전시설명"],
                            "jibun": rows[i]["소재지지번주소"], "road": rows[i]["소재지도로명주소"], "capacity": rows[i]["설비용량"],
                            "permit_date": rows[i]["허가일자"]})
    with (d / "facilities_members.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(member_rows[0]))
        w.writeheader()
        w.writerows(member_rows)
    both = sum(1 for r in out if r["in_standard"] and r["in_local"])
    stats = [
        f"입력 {len(rows) + exact_dup:,}행 (agency 제외) → 같은 파일 완전중복 {exact_dup:,} 제거 → {len(rows):,}행",
        f"읍면으로 시군구 채움 {filled:,}행",
        f"연결 {dict(links)}",
        f"이름 없고 후보가 여럿이라 뺀 행(같은 번지 설비의 중복으로 봄) {len(dropped):,}",
        f"설비 {len(out):,}개 = 표준만 {sum(1 for r in out if r['in_standard'] and not r['in_local']):,}"
        f" / 개별만 {sum(1 for r in out if r['in_local'] and not r['in_standard']):,} / 둘 다 {both:,}",
        f"자가용 표시 {sum(r['self_use'] for r in out):,}",
        f"좌표 {dict(Counter(r['coord'] for r in out))}",
    ]
    (d / "_dedup_stats.txt").write_text("\n".join(stats) + "\n", encoding="utf-8")
    print("\n".join(stats))


if __name__ == "__main__":
    main()
