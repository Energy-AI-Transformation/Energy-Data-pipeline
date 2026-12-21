"""Build a private, read-only bind mount for the transitional Prefect sync jobs."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

folder = Path.home() / "energy-pipeline"
db1 = folder / "db-next"
old = dotenv_values(folder / ".env", interpolate=False)
password = dotenv_values(db1 / ".env", interpolate=False)["DB1_TIMESERIES_WRITER_PASSWORD"]
if not password or not password.isalnum():
    raise ValueError("invalid DB1 writer secret")
os.umask(0o077)
temporary = db1 / f"writer-{os.getpid()}.tmp"
with temporary.open("x") as f:
    f.write(f"timeseries-db:5432:energy_timeseries:timeseries_writer:{password}\n")
temporary.replace(db1 / "writer.pgpass")
config = {"writer": f"postgresql://timeseries_writer:{password}@timeseries-db:5432/energy_timeseries"}
for key, env, host in [("demand", "DEMAND_DB_URL", "demand-postgres"), ("pv", "PV_DATABASE_URL", "pv-db")]:
    url = old[env].replace("postgresql+psycopg2://", "postgresql://", 1)
    if urlsplit(url).hostname != host or urlsplit(url).path != "/" + key:
        raise ValueError(env)
    config[key] = url
temporary = db1 / f"sync-{os.getpid()}.tmp"
with temporary.open("x") as f:
    json.dump(config, f)
temporary.replace(db1 / "sync.json")
