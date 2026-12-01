-- demo_ro(LibreChat·MCP 가 쓰는 공용 읽기전용 계정) 를 DB 쪽에서도 읽기전용으로 고정한다.
-- 지금까지 읽기전용은 energy-mcp 가 세션마다 켜는 설정(set_session(readonly=True)) 하나에 기댔다.
-- LLM 이 쓰는 SQL 은 프롬프트 인젝션으로 조종될 수 있으니, 앱 쪽 방어가 뚫려도 DB 가 막게 한다.
-- 멱등. 되돌리기: ALTER ROLE demo_ro RESET default_transaction_read_only; (나머지도 RESET)
-- 확인: llm/mcp-server/scripts/injection_probe.py
ALTER ROLE demo_ro SET default_transaction_read_only = on;
ALTER ROLE demo_ro SET statement_timeout = '120s';  -- 앱 기본(60s)보다 넉넉한 상한. 앱 설정이 빠져도 무한 쿼리를 막는다
ALTER ROLE demo_ro SET idle_in_transaction_session_timeout = '60s';
-- 임시 테이블도 못 만들게 한다. TEMP 는 PUBLIC 에 기본 부여라 demo_ro 만 따로 뺄 수 없어서
-- 읽기전용 설정(위)으로 막는다 — 읽기전용 트랜잭션에서는 CREATE TEMP TABLE 도 거부된다.
