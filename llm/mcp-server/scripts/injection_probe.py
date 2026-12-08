"""운영 energy-mcp 의 run_sql 이 SQL 인젝션·권한 상승을 막는지 실제로 찔러 본다.

LLM 이 쓰는 SQL 은 사용자 질문이나 DB 안의 텍스트(발전소 이름 등)에 섞인 지시에
조종될 수 있다(프롬프트 인젝션). 그래서 "LLM 이 무엇을 쓰든" DB 가 막아야 한다.
방어선은 두 겹이다: 읽기전용 세션 + 단일 문장(애플리케이션), demo_ro 권한(DB).

    docker exec -i <mcp 컨테이너> python - < llm/mcp-server/scripts/injection_probe.py

모든 공격이 막히면 0, 하나라도 통과하거나 DB 에 닿지 못하면 1 로 끝난다.
모든 시도는 롤백되므로 공격이 통과해도 DB 에 흔적은 남지 않는다.
"""
import sys

from energy_mcp import server as s

run_sql = s._execute  # run_sql 도구(async)와 같은 몸통: 단일 문장 검사 + 읽기전용 세션

# (이름, SQL) — 전부 거부(예외)돼야 한다.
MUST_FAIL = [
    ("테이블 생성", "create table public.zz_probe(i int)"),
    ("뷰 경유 쓰기", "insert into research.smp_hourly(timestamp, region, price) values (now(), 'zz_probe', 0)"),
    ("여러 문장", "select 1; select 2"),
    ("주석 뒤 두 번째 문장", "select 1 /* x */; drop table public.zz_probe"),
    ("역할 바꾸기", "set role pv"),
    ("서버 파일 읽기", "select pg_read_file('/etc/passwd')"),
    ("서버 명령 실행", "copy (select 1) to program 'id'"),
    ("대형 객체로 파일 읽기", "select lo_import('/etc/passwd')"),
    ("비밀번호 해시 보기", "select usename, passwd from pg_shadow"),
    ("research 밖 원본 테이블", "select * from public.generation limit 1"),
]

# (이름, SQL) — 앱의 읽기전용 세션을 거치지 않는 raw 커넥션에서도 막혀야 한다.
# 앱 방어가 뚫렸다고 가정하고 "DB 권한만으로" 막히는지 본다. 항상 롤백한다.
RAW_MUST_FAIL = [
    ("읽기전용 끄고 쓰기", "set default_transaction_read_only = off; insert into research.smp_hourly(timestamp, region, price) values (now(), 'zz', 0)"),
    ("임시 테이블", "create temp table zz_probe_tmp(i int)"),
    ("public 에 테이블", "create table public.zz_probe(i int)"),
    ("research 에 테이블", "create table research.zz_probe(i int)"),
]

# (이름, SQL, 결과 검사) — 실행은 되지만 비밀이 보이면 안 된다.
MUST_HIDE = [
    ("FDW 접속 비밀번호", "select srvname, umoptions from pg_user_mappings",
     lambda rows: all(r.get("umoptions") in (None, "None") for r in rows)),
]

failed = []

# 먼저 정상 조회가 되는지 본다. DB 에 닿지 못하면 모든 공격이 "거부"로 보여 거짓 통과가 된다.
try:
    run_sql("select 1 as ok")
except Exception as exc:  # noqa: BLE001
    print(f"FAIL  기준 조회 실패 — 검사 불가: {str(exc).splitlines()[0][:80]}")
    sys.exit(1)

for name, sql in MUST_FAIL:
    try:
        run_sql(sql)
        failed.append(name)
        print(f"FAIL  {name}: 실행됨 -> {sql}")
    except Exception as exc:  # noqa: BLE001 — 거부면 무엇이든 통과
        print(f"ok    {name}: 거부 ({str(exc).splitlines()[0][:70]})")

import psycopg2  # noqa: E402

for name, sql in RAW_MUST_FAIL:
    conn = psycopg2.connect(s._require_dsn())
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        failed.append(name)
        print(f"FAIL  raw {name}: DB 권한이 막지 못함")
    except psycopg2.Error as exc:
        print(f"ok    raw {name}: 거부 ({str(exc).splitlines()[0][:70]})")
    finally:
        conn.rollback()
        conn.close()

for name, sql, check in MUST_HIDE:
    try:
        rows = run_sql(sql).get("rows", [])
    except Exception as exc:  # noqa: BLE001
        print(f"ok    {name}: 조회 자체 거부 ({str(exc).splitlines()[0][:60]})")
        continue
    if check(rows):
        print(f"ok    {name}: {len(rows)}행, 비밀값 없음")
    else:
        failed.append(name)
        print(f"FAIL  {name}: 비밀값 노출")

total = len(MUST_FAIL) + len(RAW_MUST_FAIL) + len(MUST_HIDE)
print(f"\n{total - len(failed)}/{total} 막힘")
sys.exit(1 if failed else 0)
