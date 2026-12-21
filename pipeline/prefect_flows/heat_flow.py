"""Independent KDH deployment for DB1, using the existing Prefect Docker pool."""
import asyncio
from pathlib import Path
import sys

from prefect import flow
from prefect.client.schemas.schedules import CronSchedule
from prefect.deployments import Deployment

from pipeline.fetch_data.heat.pipeline import run_once


@flow(name='Daily KDH Production Flow', log_prints=True, retries=2, retry_delay_seconds=300)
def daily_kdh_production_flow(sync_only: bool = False):
    return run_once(sync_only=sync_only)


async def deploy(image, auth_file, pgpass, nas):
    active = bool(Path('/run/secrets/safetydata-api-key').read_text().strip())
    deployment = await Deployment.build_from_flow(
        flow=daily_kdh_production_flow, name='daily-kdh-production', work_pool_name='energy-pool',
        path='/app', entrypoint='pipeline/prefect_flows/heat_flow.py:daily_kdh_production_flow',
        schedules=[{'schedule': CronSchedule(cron='0 13 * * *', timezone='Asia/Seoul'), 'active': active}],
        is_schedule_active=active,
        job_variables={'image': image, 'image_pull_policy': 'Never', 'auto_remove': True,
                       'env': {'TZ': 'Asia/Seoul', 'PREFECT_API_URL': 'http://energy-prefect-server:4200/api',
                               'PGPASSFILE': '/run/secrets/db1.pgpass'},
                       'networks': ['pv-pipeline-network', 'energy-db-next_default'],
                       'volumes': [f'{auth_file}:/run/secrets/safetydata-api-key:ro',
                                   f'{pgpass}:/run/secrets/db1.pgpass:ro', f'{nas}:/nas-weather']})
    print('daily-kdh-production', await deployment.apply(), 'schedule_active', active)


if __name__ == '__main__':
    asyncio.run(deploy(*sys.argv[1:]))
