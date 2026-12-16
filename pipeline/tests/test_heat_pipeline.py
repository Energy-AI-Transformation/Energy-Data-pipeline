"""KDH 이관, 중복·수정 처리, DB 실패 후 재전송 및 13시 배포 계약."""
import ast
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pandas as pd

from pipeline.fetch_data.heat import collector as c
from pipeline.fetch_data.heat import pipeline as p

ROOT = Path(__file__).resolve().parents[2]


class HeatPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = p.prepare(self.root)
        self.db.parent.mkdir(parents=True)
        self.con = sqlite3.connect(self.db)
        c.initialize(self.con)
        self.addCleanup(self.con.close)
        self.frame = pd.DataFrame([{
            'branch_id': '202', 'branch': '강남', 'supply': '가락CES',
            'facility': '설비1', 'item': '열', 'day': '20261215', 'hour': 24,
            'amount': '-1.25', 'created': '2026/12/16 12:30:01.000000000',
            'modified': '2026/12/16 12:30:02.000000000',
        }])

    def put(self, frame=None):
        c.upsert(self.con, c.validate(self.frame if frame is None else frame))
        self.con.commit()

    def test_replay_does_not_duplicate_or_replace_equal_revision(self):
        self.put()
        self.put(self.frame.assign(amount='99'))
        self.assertEqual(self.con.execute('SELECT COUNT(*),amount FROM records').fetchone(), (1, '-1.25'))

    def test_older_revision_does_not_overwrite_newer_value(self):
        self.put()
        self.put(self.frame.assign(amount='99', modified='2026/12/16 12:30:01.000000000'))
        self.assertEqual(self.con.execute('SELECT amount FROM records').fetchone()[0], '-1.25')

    def test_newer_revision_requeues_date_and_preserves_original_hour(self):
        self.put()
        self.con.execute('DELETE FROM pending_db')
        self.con.commit()
        self.put(self.frame.assign(amount='0', modified='2026/12/16 12:30:03.000000001'))
        self.assertEqual(self.con.execute('SELECT amount,hour FROM records').fetchone(), ('0', 24))
        self.assertEqual(self.con.execute('SELECT day FROM pending_db').fetchall(), [('20261215',)])

    def test_production_items_have_separate_keys(self):
        self.put()
        self.put(self.frame.assign(item='전기'))
        self.assertEqual(self.con.execute('SELECT COUNT(*) FROM records').fetchone()[0], 2)

    def test_empty_api_response_does_not_remove_history(self):
        self.put()
        clock = lambda: datetime(2026, 12, 16, 13, tzinfo=c.KST)
        with self.assertRaises(ValueError):
            c.collect(self.root, self.db, 'test', '2026-12-16', fetcher=lambda _: [], clock=clock)
        self.assertEqual(self.con.execute('SELECT COUNT(*) FROM records').fetchone()[0], 1)

    def test_import_preserves_files_and_ignores_slack_secrets_and_state(self):
        source = self.root / 'old'
        branch = source / '202(강남)'
        branch.mkdir(parents=True)
        csv = self.frame[c.FIELDS].set_axis(c.HEADERS, axis=1)
        csv.to_csv(branch / '2026_kdh_강남_production.csv', index=False, encoding='utf-8-sig')
        (source / '.env').write_text('SLACK_BOT_TOKEN=not-a-real-token')
        (source / 'state').mkdir()
        (source / 'state/workflow.sqlite3').write_bytes(b'old slack state')
        target = self.root / 'new'
        with patch.object(p, 'collect', side_effect=AssertionError('API를 호출하면 안 됨')):
            result = p.run_once(str(source), files_only=True, root=target)
        self.assertEqual(result['stored_rows'], 1)
        self.assertEqual(result['pending_db_days'], 1)
        self.assertEqual((target / '202(강남)/2026_kdh_강남_production.csv').read_bytes(),
                         (branch / '2026_kdh_강남_production.csv').read_bytes())
        self.assertFalse((target / '.env').exists())
        self.assertFalse((target / 'state/workflow.sqlite3').exists())

    def test_import_does_not_overwrite_conflicting_file(self):
        source, target = self.root / 'old', self.root / 'new'
        for folder in [source, target]:
            (folder / '202(강남)').mkdir(parents=True)
        relative = '202(강남)/2026_kdh_강남_production.csv'
        (source / relative).write_text('source')
        (target / relative).write_text('existing')
        with self.assertRaises(FileExistsError):
            p.copy_existing(source, target)
        self.assertEqual((target / relative).read_text(), 'existing')

    def fake_db(self, fail_commit=False):
        calls = []

        @contextmanager
        def transaction():
            yield SimpleNamespace(exec_driver_sql=lambda ddl: calls.append(ddl),
                                  connection=SimpleNamespace(cursor=lambda: cursor()))
            if fail_commit:
                raise RuntimeError('DB commit failed')

        @contextmanager
        def cursor():
            yield object()

        engine = SimpleNamespace(begin=transaction, dispose=lambda: None)
        sqlalchemy = ModuleType('sqlalchemy')
        sqlalchemy.create_engine = lambda url: engine
        extras = ModuleType('psycopg2.extras')
        extras.execute_values = lambda cur, sql, rows, page_size: calls.append(list(rows))
        db_utils = ModuleType('pipeline.fetch_data.common.db_utils')
        db_utils.resolve_db_url = lambda url: url or 'test-only'
        return calls, patch.dict('sys.modules', {'sqlalchemy': sqlalchemy,
            'psycopg2': ModuleType('psycopg2'), 'psycopg2.extras': extras,
            'pipeline.fetch_data.common.db_utils': db_utils})

    def test_failed_db_commit_keeps_queue_for_later_retry(self):
        self.put()
        _, modules = self.fake_db(fail_commit=True)
        with modules, self.assertRaisesRegex(RuntimeError, 'DB commit failed'):
            p.sync_pending(self.con)
        self.assertEqual(self.con.execute('SELECT day FROM pending_db').fetchall(), [('20261215',)])

    def test_successful_db_commit_acknowledges_only_pending_dates(self):
        self.put()
        self.con.execute('DELETE FROM pending_db')
        self.con.commit()
        self.put(self.frame.assign(day='20261216'))
        calls, modules = self.fake_db()
        with modules:
            self.assertEqual(p.sync_pending(self.con), 1)
        self.assertEqual(calls[1][0][5], '20261216')
        self.assertEqual(calls[1][0][7], '-1.25')
        self.assertEqual(self.con.execute('SELECT COUNT(*) FROM pending_db').fetchone()[0], 0)

    def test_sync_only_recovers_without_api(self):
        self.put()
        with patch.object(p, 'collect', side_effect=AssertionError('API를 호출하면 안 됨')):
            result = p.run_once(root=self.root, files_only=True, sync_only=True)
        self.assertEqual(result['stored_rows'], 1)
        self.assertEqual(result['pending_db_days'], 1)

    def test_schedule_is_daily_1300_and_registration_uses_kst(self):
        tree = ast.parse((ROOT / 'pipeline/prefect_flows/deploy.py').read_text())
        spec = next(node for node in tree.body if isinstance(node, ast.Assign) and
                    any(isinstance(t, ast.Name) and t.id == 'DEPLOYMENTS' for t in node.targets))
        heat = next(item for item in ast.literal_eval(spec.value) if item['name'] == 'daily-kdh-production')
        self.assertEqual(heat['cron'], '0 13 * * *')
        schedules = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and
                     isinstance(node.func, ast.Name) and node.func.id == 'CronSchedule']
        self.assertTrue(any(any(k.arg == 'timezone' and isinstance(k.value, ast.Constant) and
                                k.value.value == 'Asia/Seoul' for k in node.keywords) for node in schedules))
        flow = (ROOT / 'pipeline/prefect_flows/heat_flow.py').read_text()
        self.assertNotIn('slack_gate', flow)
        self.assertNotIn('slack_bolt', flow)


if __name__ == '__main__':
    unittest.main()
