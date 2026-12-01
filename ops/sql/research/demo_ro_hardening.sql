-- demo_ro(LibreChat·MCP 공용 계정)가 쓰기를 못 하는 근거를 "권한"으로 고정한다.
-- LLM 이 쓰는 SQL 은 프롬프트 인젝션으로 조종될 수 있으니, energy-mcp 의 읽기전용 세션이
-- 뚫려도 DB 권한만으로 막혀야 한다. 확인: llm/mcp-server/scripts/injection_probe.py 의 raw 검사.
--
-- 이미 되어 있는 것(2026-12-02 확인): demo_ro 는 어떤 테이블·뷰에도 INSERT/UPDATE/DELETE/
-- TRUNCATE 가 없고 어떤 스키마에도 CREATE 가 없다. 남은 구멍은 PUBLIC 에 기본으로 열린 TEMP 다.
-- 멱등. 되돌리기: GRANT TEMPORARY ON DATABASE pv TO PUBLIC;

REVOKE TEMPORARY ON DATABASE pv FROM PUBLIC;
-- 분석용 읽기 계정은 임시 테이블을 쓸 수 있으니 되돌려 준다. demo_ro 만 뺀다.
GRANT TEMPORARY ON DATABASE pv TO claude_ro, ml_ro;

-- 아래는 "기본값"이다. demo_ro 가 SET 한 문장으로 끌 수 있으므로 방어선이 아니라 실수 방지용이다.
ALTER ROLE demo_ro SET default_transaction_read_only = on;
ALTER ROLE demo_ro SET statement_timeout = '120s';  -- 앱 기본(60s)이 빠졌을 때의 상한
ALTER ROLE demo_ro SET idle_in_transaction_session_timeout = '60s';

-- 주의: ALTER ROLE 설정은 새 세션부터 적용된다. PgBouncer 가 들고 있는 기존 커넥션에는
-- 반영되지 않으므로, 적용 뒤 probe 전에 pgbouncer 컨테이너를 재시작한다.
