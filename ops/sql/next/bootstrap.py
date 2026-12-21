"""새 DB 전용 초기화. 기존 운영 스택의 Compose와 환경 파일을 읽지 않는다."""
import os
import re
import secrets
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = Path.home() / "energy-pipeline/db-next/.env"
COMPOSE = ["docker", "compose", "-p", "energy-db-next", "--env-file", str(ENV),
           "-f", str(HERE.parents[1] / "docker/compose.db-next.yml")]
ROLES = {
    "timeseries": ["timeseries_writer", "research_ro", "ml_ro", "gis_reader", "hub_ro", "reconcile_ro"],
    "gis": ["gis_writer", "timeseries_fdw", "hub_app", "restricted_ro", "reconcile_ro"],
    "document": ["document_writer", "document_ro", "reconcile_ro"],
}


def sql(db, statement):
    return subprocess.check_output(
        [*COMPOSE, "exec", "-T", f"{db}-db", "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
         "-U", "postgres", "-d", f"energy_{db}"], input=statement, text=True,
    ).strip()


def main():
    mounts = [Path("/mnt/iscsi/postgres") / f"{db}-db" for db in ROLES]
    if not mounts[0].parent.is_dir():
        raise SystemExit("iSCSI PostgreSQL 경로 없음")
    subprocess.run(["findmnt", "-n", "-t", "ext4", "-M", "/mnt/iscsi", "-O", "rw"], check=True)
    keys = [f"DB{i}_{role.upper()}_PASSWORD" for i, roles in enumerate(ROLES.values(), 1)
            for role in ["postgres", *roles]]
    if not ENV.exists():
        if any(path.exists() for path in mounts):
            raise SystemExit("기존 신규 DB 경로 발견. 비밀번호 파일부터 복구하세요.")
        os.umask(0o077)
        ENV.parent.mkdir(exist_ok=True)
        with ENV.open("x") as out:
            for key in keys:
                print(f"{key}={secrets.token_hex(32)}", file=out)
    passwords = dict(line.split("=", 1) for line in ENV.read_text().splitlines())
    if ENV.stat().st_mode & 0o077 or not all(re.fullmatch("[0-9a-f]{64}", passwords[k]) for k in keys):
        raise SystemExit("신규 DB 비밀번호 파일 형식 또는 권한 오류")
    for key in keys:
        if key.endswith("_POSTGRES_PASSWORD"):
            os.environ[key] = passwords[key]
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "--no-recreate"], check=True)
    for i, (db, roles) in enumerate(ROLES.items(), 1):
        owner = f"{db}_owner"
        if sql(db, f"SELECT 1 FROM pg_roles WHERE rolname='{owner}'") == "1":
            continue
        ddl = ["REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;",
               "REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;",
               f"REVOKE ALL ON DATABASE energy_{db} FROM PUBLIC;",
               "REVOKE CREATE ON SCHEMA public FROM PUBLIC;",
               f"CREATE ROLE {owner} NOLOGIN;"]
        for role in roles:
            password = passwords[f"DB{i}_{role.upper()}_PASSWORD"]
            ddl.append(f"CREATE ROLE {role} LOGIN PASSWORD '{password}';")
            ddl.append(f"GRANT CONNECT ON DATABASE energy_{db} TO {role};")
        ddl.append((HERE / f"{db}.sql").read_text())
        if db == "timeseries":
            ddl.append((HERE.parent / "research/oil_fdw.sql").read_text())
            ddl.append((HERE / "oil.sql").read_text())
            ddl.append((HERE / "weather_aws_1h.sql").read_text())
            ddl.append((HERE / "solar_irradiance_1h.sql").read_text())
            ddl.append((HERE / "kdh_production_1h.sql").read_text())
            ddl.append((HERE / "asos_daily_collection.sql").read_text())
        sql(db, "BEGIN;\n" + "\n".join(ddl) + "\nCOMMIT;")
        print(f"energy_{db} 초기화 완료")

    if not sql("timeseries", "SELECT 1 FROM pg_proc WHERE proname='forecast'"):
        sql("timeseries", (HERE.parent / "research/forecast_smb.sql").read_text())
    for db, remote, key in [("gis", "timeseries", "DB1_GIS_READER_PASSWORD"),
                            ("timeseries", "gis", "DB2_TIMESERIES_FDW_PASSWORD")]:
        if not sql(db, f"SELECT 1 FROM pg_foreign_server WHERE srvname='{remote}'"):
            sql(db, f"\\set password {passwords[key]}\nBEGIN;\n" +
                (HERE / f"from_{remote}.sql").read_text() + "\nCOMMIT;")
    for db in ROLES:
        print(db, sql(db, (HERE / f"verify_{db}.sql").read_text()))


if __name__ == "__main__":
    main()
