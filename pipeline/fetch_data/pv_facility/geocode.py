"""coord=geocode 인 설비에 카카오 주소검색으로 좌표를 붙인다. 주소 정제 규칙은 Energy-hub preprocess.py 에서 가져왔다.

- aiohttp 로 동시에 여러 건을 부른다(--concurrency, 기본 8).
- 1차로 지번 주소를 모두 부르고, 실패한 설비만 2차로 도로명 주소를 부른다.
- 정제한 주소 문자열 단위로 캐시(data/pv_facility/geocode_cache.csv)에 바로 쌓는다. 중간에 멈춰도 다음 실행이 이어서 한다.
- 429·5xx·연결 끊김은 쉬고 네 번까지 다시 부른다. 그래도 안 되면 그 주소만 건너뛰고(캐시 안 함), 20건 연속이면 멈춘다.
- 일일 한도 초과는 HTTP 400 + code -10 으로 온다. 캐시에 남기지 않고 멈춘다 → 다음 날(또는 다른 키로) 다시 실행.
- --fallback: failed 만 주소 보정(시도 오타·빠진 시군구·괄호·행정구역 개편)으로 다시 → 그래도 없으면 본번(부번 뗌).
  coord=<provider>_fixed / _loose(옆 필지) / _parent(본번이라 수십~수백 m 오차).
- 기본 실행을 다시 돌려도 이전 --fallback 결과는 지우지 않는다(기존 결과 파일의 보정 좌표를 이어받음).
- 카카오 → VWorld 캐시를 차례로 적용하고, --provider 로 고른 지오코더만 새로 부른다. 캐시는 geocode_cache_<provider>.csv.
키: KAKAO_REST_API_KEY, VWORLD_API_KEY, NCP_GEOCODE_KEY='Client ID:Client Secret' (.env)

실행: uv run python -m pipeline.fetch_data.pv_facility.geocode [--provider kakao|vworld|naver] [--date 20261201] [--limit N] [--concurrency 8] [--fallback]
결과: data/pv_facility/normalized/<date>/facilities_geocoded.csv (lat·lon·coord 갱신)
"""
import argparse
import asyncio
import csv
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import aiohttp

ROOT = Path("data/pv_facility")
CACHE = ROOT / "geocode_cache.csv"
CACHE_FIELDS = ["geo_addr", "lon", "lat", "status", "updated_at"]
KAKAO_URL = "https://dapi.kakao.com/v2/local/search/address.json"
NONE = {"lon": "", "lat": "", "status": "no_result"}


def clean_addr_for_geocode(addr: str) -> str:
    """지오코더에 넘기기 전 주소 노이즈 제거 (Energy-hub preprocess.py 와 같은 규칙)."""
    addr = re.sub(r'\s*\([^)]*\)', '', addr)                            # 괄호 내용
    addr = re.sub(r'\s*[-–]?\s*(토지위|토지|건물\s*위|부지\s*위)', '', addr)  # 주석
    addr = re.sub(r'\s*(외|등)\s*\d+\s*필지', '', addr)                 # 외N필지
    addr = re.sub(r'(\d+)번지\s*(\d+)호', r'\1-\2', addr)              # 번지N호 → N-M
    addr = re.sub(r'(\d+)\s*번지(?:\s+\d+(?:[-]\d+)*)?', r'\1', addr)  # 번지+뒤번호
    addr = re.sub(r'\s*번지\b', '', addr)
    addr = addr.split(',')[0]                                            # 다필지: 첫 번째만
    addr = re.sub(r'(\d+-\d+)\s+\d+-\d+(?:\s+\d+-\d+)*\s*$', r'\1', addr)  # 공백 다필지
    return addr.strip()


def point(lon, lat) -> dict:
    lon, lat = float(lon), float(lat)
    return {"lon": lon, "lat": lat, "status": "ok"} if 30 <= lat <= 45 and 120 <= lon <= 135 else NONE


def load_cache(path: Path = CACHE) -> dict[str, dict]:
    return {r["geo_addr"]: r for r in csv.DictReader(path.open(encoding="utf-8-sig"))} if path.exists() else {}


VWORLD_URL = "https://api.vworld.kr/req/address"


class Stop(Exception):
    """한도·인증 오류. 캐시에 남기지 않고 실행을 멈춘다."""


async def kakao(session: aiohttp.ClientSession, key: str, q: str, col: str) -> dict | None:
    """None = 429, 잠깐 쉬고 다시."""
    async with session.get(KAKAO_URL, params={"query": q},
                           headers={"Authorization": f"KakaoAK {key}"}) as r:
        if r.status == 429:
            return None
        if r.status == 400:
            body = await r.json(content_type=None)
            if body.get("code") == -10:  # 카카오는 한도 초과를 400 + code -10 으로 준다
                raise Stop("카카오 한도 초과 (400, code -10)")
            return {"lon": "", "lat": "", "status": "http_400"}
        if r.status != 200:
            raise Stop(f"http_{r.status}: {(await r.text())[:120]}")
        docs = (await r.json()).get("documents", [])
    a = docs and (docs[0].get("address") or docs[0].get("road_address"))
    return point(a.get("x", 0), a.get("y", 0)) if a else NONE


async def vworld(session: aiohttp.ClientSession, key: str, q: str, col: str) -> dict | None:
    params = {"service": "address", "request": "getcoord", "version": "2.0", "crs": "epsg:4326",
              "address": q, "refine": "true", "simple": "false", "format": "json",
              "type": "PARCEL" if col == "소재지지번주소" else "ROAD", "key": key}
    async with session.get(VWORLD_URL, params=params) as r:
        if r.status == 429 or r.status >= 500:  # 502 등 일시 오류는 쉬고 다시
            return None
        if r.status != 200:
            raise Stop(f"vworld http_{r.status}: {(await r.text())[:120]}")
        try:
            res = (await r.json(content_type=None)).get("response", {})
        except ValueError:  # VWorld 가 특정 주소에 깨진 JSON 을 준다. 다시 불러도 같으니 결과 없음으로 캐시
            return {"lon": "", "lat": "", "status": "bad_json"}
    st = res.get("status")
    if st == "NOT_FOUND":
        return NONE
    if st != "OK":  # ERROR: 인증키·한도 등
        raise Stop(f"vworld {st}: {res.get('error')}")
    return point(res["result"]["point"]["x"], res["result"]["point"]["y"])


NAVER_URL = "https://maps.apigw.ntruss.com/map-geocode/v2/geocode"


async def naver(session: aiohttp.ClientSession, key: str, q: str, col: str) -> dict | None:
    """NCP Maps Geocoding. key = 'Client ID:Client Secret'. 번지까지 같은 결과만 ok, 비슷한 주소로 바꿔 준 것은 loose."""
    cid, secret = key.split(":", 1)
    async with session.get(NAVER_URL, params={"query": q},
                           headers={"x-ncp-apigw-api-key-id": cid, "x-ncp-apigw-api-key": secret}) as r:
        if r.status == 429 or r.status >= 500:
            return None
        if r.status != 200:
            raise Stop(f"naver http_{r.status}: {(await r.text())[:120]}")
        res = await r.json(content_type=None)
    if res.get("status") != "OK":
        raise Stop(f"naver {res.get('status')}: {res.get('errorMessage')}")
    if not res.get("addresses"):
        return NONE
    a = res["addresses"][0]
    c = point(a["x"], a["y"])
    exact = any(x.replace(" ", "").endswith(q.split()[-1]) for x in (a["jibunAddress"], a["roadAddress"]) if x)
    return c if exact or c is NONE else {**c, "status": "loose"}


PROVIDERS = {  # 이름: (호출 함수, 키 환경변수, 캐시 파일)
    "kakao": (kakao, "KAKAO_REST_API_KEY", CACHE),
    "vworld": (vworld, "VWORLD_API_KEY", ROOT / "geocode_cache_vworld.csv"),
    "naver": (naver, "NCP_GEOCODE_KEY", ROOT / "geocode_cache_naver.csv"),  # 'Client ID:Client Secret'
}


class Geocoder:
    def __init__(self, name: str, cache: dict, writer, fh, concurrency: int, limit: int, offline: bool):
        self.fetch, env, _ = PROVIDERS[name]
        self.name, self.cache, self.writer, self.fh = name, cache, writer, fh
        self.key = os.environ.get(env, "").strip()
        if not self.key and not offline:
            raise SystemExit(f"{env} 가 없습니다 (.env 에 넣어 주세요)")
        self.concurrency, self.limit, self.offline = concurrency, limit, offline
        self.calls, self.stopped = 0, ""
        self.skipped = self.fail_streak = 0

    async def one(self, session: aiohttp.ClientSession, q: str, col: str) -> None:
        async with self.sem:
            if self.stopped:
                return
            if self.limit and self.calls >= self.limit:
                self.stopped = f"--limit {self.limit} 도달"
                return
            self.calls += 1
            try:
                for attempt in range(4):
                    try:
                        c = await self.fetch(session, self.key, q, col)
                    except (aiohttp.ClientError, asyncio.TimeoutError):
                        c = None
                    if c is not None:
                        break
                    await asyncio.sleep(2 ** attempt)
                else:
                    # 일시 오류(429·5xx·연결 끊김): 이 주소만 건너뛴다(캐시 안 함 → 다음 실행이 다시 부름)
                    self.skipped += 1
                    self.fail_streak += 1
                    if self.fail_streak >= 20:
                        raise Stop("일시 오류 20건 연속 (서버 장애나 한도 추정)")
                    return
            except Stop as e:
                self.stopped = str(e)
                return
            self.fail_streak = 0
            c.update(geo_addr=q, updated_at=datetime.now().isoformat(timespec="seconds"))
            self.cache[q] = c
            self.writer.writerow(c)
            if self.calls % 1000 == 0:
                self.fh.flush()
                print(f"  [{self.name}] 호출 {self.calls:,}", flush=True)

    async def run(self, queries: set[str], col: str) -> None:
        if self.offline:
            return
        todo = [q for q in queries if q not in self.cache]
        self.sem = asyncio.Semaphore(self.concurrency)  # asyncio.run 마다 새 루프라 여기서 만든다
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
            await asyncio.gather(*(self.one(s, q, col) for q in todo))
        self.fh.flush()


SIDO_TYPO = {"전북특별지차도": "전북특별자치도", "세세종특별자치시": "세종특별자치시"}
# 행정구역 개편을 원본이 잘못 적은 경우: 지오코더가 아는 이름으로 되돌린다.
# 인천 2026 개편은 원본에 검단구·서해구가 뒤바뀐 주소가 있어, 옛 '서구'로 부르면 네이버가 맞는 새 구를 찾아 준다.
REGION_OLD = [(re.compile(r"^(?:경상북도|경북) 군위군"), "대구광역시 군위군"),  # 2023-07 대구 편입
              (re.compile(r"^인천광역시 (?:검단구|서해구)"), "인천광역시 서구"),
              (re.compile(r"^인천광역시 (?:영종구|제물포구)"), "인천광역시 중구")]


def fix_region(a: list[str], sgg: dict) -> str:
    """토큰 목록의 시도 오타·빠진 시군구를 고치고 행정구역 개편 이름을 되돌린다."""
    a[0] = SIDO_TYPO.get(a[0], a[0])
    if len(a) > 1 and not re.search(r"[시군구]$", a[1]) and (a[0], a[1]) in sgg:
        a.insert(1, sgg[(a[0], a[1])])
    s = " ".join(a)
    for pat, new in REGION_OLD:
        s = pat.sub(new, s)
    return s


LOT = re.compile(r"(.*?\s(?:산\s?)?\d+(?:-\d+)?)(?:\D|$)")  # 첫 지번까지만 ('을지로3가' 는 앞에 공백이 없어 안 걸림)


def sgg_map(rows: list[dict]) -> dict[tuple, str]:
    """(시도, 읍면동) → '시군구[ 구]'. 정상 주소들에서 배우고, 후보가 하나뿐인 것만 남긴다."""
    seen: dict[tuple, set] = {}
    for r in rows:
        a = r["소재지지번주소"].split()
        if len(a) > 2 and re.search(r"[시군]$", a[1]):
            mid = a[1:3] if re.search(r"구$", a[2]) else a[1:2]  # 포항시 북구 죽장면
            if len(a) > len(mid) + 1:
                seen.setdefault((a[0], a[len(mid) + 1]), set()).add(" ".join(mid))
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def fix_addr(raw: str, sgg: dict) -> str:
    """시도 오타·빠진 시군구를 채우고, 괄호가 숫자를 붙이지 않게 다시 정제해 첫 지번까지만 남긴다."""
    a = clean_addr_for_geocode(re.sub(r"\([^)]*\)", " ", raw))
    a = re.sub(r"\s*외\s*\d+.*$", "", a).split()
    if not a:
        return ""
    s = fix_region(a, sgg)
    m = LOT.match(s)
    return m.group(1) if m else s


def fallback(rows: list[dict], provider: str, concurrency: int, limit: int) -> int:
    """failed 설비를 (1) 주소 보정 후 다시, (2) 그래도 없으면 본번으로 부른다. coord=<provider>_fixed / <provider>_parent."""
    sgg = sgg_map(rows)
    failed = [r for r in rows if r["coord"] == "failed"]
    path = PROVIDERS[provider][2]
    cache = load_cache(path)
    with path.open("a", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CACHE_FIELDS)
        if path.stat().st_size == 0:
            w.writeheader()
        g = Geocoder(provider, cache, w, fh, concurrency, limit, offline=False)
        for tag, make in ((f"{provider}_fixed", lambda q: q),
                          (f"{provider}_parent", lambda q: re.sub(r"(\d+)-\d+$", r"\1", q))):
            todo = {}  # 설비 → [(질의, 주소 열)]. 열은 VWorld 의 PARCEL/ROAD 구분에 쓰인다
            for r in failed:
                if r["coord"] != "failed":
                    continue
                qs = [(make(fix_addr(r[JIBUN], sgg)), JIBUN)] if r[JIBUN] else []
                road = clean_addr_for_geocode(r[ROAD]).split()
                if tag.endswith("_fixed") and road:  # 도로명은 시도·시군구만 보정 (건물번호에 본번 규칙은 안 맞음)
                    qs.append((fix_region(road, sgg), ROAD))
                todo[id(r)] = [x for x in dict.fromkeys(qs) if x[0]]
            for col in (JIBUN, ROAD):
                asyncio.run(g.run({q for qs in todo.values() for q, c in qs if c == col}, col))
            for status, coord in (("ok", tag), ("loose", f"{provider}_loose")):  # 정확한 것 먼저, 없으면 옆 필지
                for r in failed:
                    c = next((cache[q] for q, _ in todo.get(id(r), []) if cache.get(q, {}).get("status") == status), None)
                    if r["coord"] == "failed" and c and (status == "ok" or tag.endswith("_fixed")):
                        r["위도"], r["경도"], r["coord"] = c["lat"], c["lon"], coord
            print(f"[{tag}] 찾음 {sum(r['coord'].startswith(tag.rsplit('_', 1)[0]) for r in failed):,} (누적) · 멈춤: {g.stopped or '없음'}", flush=True)
            if g.stopped:
                break
    return g.calls


JIBUN, ROAD = "소재지지번주소", "소재지도로명주소"


def write(d: Path, rows: list[dict]) -> None:
    with (d / "facilities_geocoded.csv").open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="20261201")
    ap.add_argument("--provider", choices=list(PROVIDERS), default="kakao",
                    help="새로 부를 지오코더 (나머지는 캐시만 적용)")
    ap.add_argument("--limit", type=int, default=0, help="이번 실행의 API 호출 상한 (0=무제한)")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--fallback", action="store_true",
                    help="facilities_geocoded.csv 의 failed 만 주소 보정·본번으로 다시 부른다")
    a = ap.parse_args()
    d = ROOT / "normalized" / a.date
    if a.fallback:
        rows = list(csv.DictReader((d / "facilities_geocoded.csv").open(encoding="utf-8-sig")))
        calls = fallback(rows, a.provider, a.concurrency, a.limit)
        write(d, rows)
        print(f"API 호출 {calls:,} · 좌표 상태 {dict(Counter(r['coord'] for r in rows))}")
        return
    rows = list(csv.DictReader((d / "facilities_dedup.csv").open(encoding="utf-8-sig")))
    target = [r for r in rows if r["coord"] == "geocode"]
    order = list(dict.fromkeys(["kakao", "vworld", a.provider]))  # 모든 캐시를 순서대로 적용, --provider 만 새로 부른다

    stopped, calls = "", 0
    for name in order:
        path = PROVIDERS[name][2]
        cache = load_cache(path)
        with path.open("a", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=CACHE_FIELDS)
            if path.stat().st_size == 0:
                w.writeheader()
            g = Geocoder(name, cache, w, fh, a.concurrency, a.limit, offline=(name != a.provider))
            # 1차 지번, 2차 (1차 실패분의) 도로명
            for col in (JIBUN, ROAD):
                need = {clean_addr_for_geocode(r[col]) for r in target
                        if r[col] and r["coord"] == "geocode"}
                print(f"[{name}] {col}: 주소 {len(need):,}개 (캐시에 없는 것만 호출)", flush=True)
                asyncio.run(g.run(need, col))
                for r in target:
                    if r["coord"] == "geocode" and r[col]:
                        c = cache.get(clean_addr_for_geocode(r[col]))
                        if c and c["status"] == "ok":
                            r["위도"], r["경도"], r["coord"] = c["lat"], c["lon"], name
                if g.stopped:
                    break
        stopped, calls = g.stopped, calls + g.calls
        if g.skipped:
            print(f"[{name}] 일시 오류로 건너뛴 주소 {g.skipped:,}개 (다시 실행하면 이것만 부름)", flush=True)

    if not stopped:
        out = d / "facilities_geocoded.csv"  # 이전 --fallback 보정 좌표는 이어받는다 (다시 돌려도 지워지지 않게)
        prev = {r["facility_id"]: r for r in csv.DictReader(out.open(encoding="utf-8-sig"))} if out.exists() else {}
        for r in target:
            if r["coord"] == "geocode":
                p = prev.get(r["facility_id"], {})
                fixed = p.get("coord", "").endswith(("_fixed", "_loose", "_parent"))
                r["위도"], r["경도"], r["coord"] = (p["위도"], p["경도"], p["coord"]) if fixed else (r["위도"], r["경도"], "failed")
    write(d, rows)
    print(f"API 호출 {calls:,} · 멈춤: {stopped or '없음(전부 처리)'}")
    print(f"좌표 상태 {dict(Counter(r['coord'] for r in rows))}")


if __name__ == "__main__":
    main()
