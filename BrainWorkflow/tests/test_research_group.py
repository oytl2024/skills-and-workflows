"""N-way local coordination never creates independent account budgets."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wqb.research_group import create_group, read_group, stop_group, next_lane, reserve_identity


def plans(count):
    """Input: positive lane count int. Output: unique offline lane plans list[dict]."""
    return [dict(run_id=f'lane-{i}', plan_digest=str(i) * 64) for i in range(count)]


class ResearchGroupTests(unittest.TestCase):
    def test_mutable_group_intent_cannot_add_incremental_launch_grant(self):
        from wqb.research_tasks import create_task
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            runs=Path(create_task(root,'fictional-preview',{})['runs_root'])
            group=create_group(runs,plans(1),self.authority(),task_simulation_cap=3,
                scout_fork_limit=2)
            path=Path(group['group_dir'])
            intent=path/'group_intent.json'
            row=json.loads(intent.read_text())
            for change in (dict(scout_launch=True),dict(task_simulation_cap=300),
                           dict(authority=dict(enable_live_api=True))):
                intent.write_text(json.dumps(dict(row,**change)))
                with self.assertRaisesRegex(ValueError,'launch grant'):
                    read_group(path)
            intent.write_text(json.dumps(row))
            self.assertNotIn('scout_launch',read_group(path))

    def test_incremental_lanes_racing_same_identity_retain_one_unknown_owner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from wqb.research_tasks import create_task
        from wqb.research_group import reserve_payloads
        from wqb.runtime_control import RuntimePaused
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            runs=Path(create_task(root,'fictional-launch',{})['runs_root'])
            create_group(runs,plans(2),self.authority(),task_simulation_cap=5,
                scout_fork_limit=2,scout_launch=True)
            start=Barrier(2,timeout=5)
            payload=dict(regular='rank(fictional)',settings={})
            def reserve(lane):
                start.wait()
                try:
                    return reserve_payloads(runs/lane,payload)
                except RuntimePaused:
                    return []
            from tests.test_expression_tools import call,field,literal
            baseline=call('rank',field()); treatment=call('trade_when',
                dict(kind='binary',operator='>',left=field(),right=literal(0)),baseline,literal(-1))
            fake_attachment=dict(tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,reverse={},fallback=[],
                targets=dict(baseline=[],treatment=[]),expected=dict(baseline=dict(simulation_identity='a'*64),treatment=dict(simulation_identity='b'*64)),
                pair_receipt=dict(experiment=dict(arms=[
                dict(arm_id='baseline',feature=baseline),dict(arm_id='treatment',feature=treatment)])))]))
            with patch('wqb.research_tree._load',return_value=(fake_attachment,{})):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    claims=list(pool.map(reserve,('lane-0','lane-1')))
            self.assertEqual(sorted(map(len,claims)),[0,1])
            ledger=json.loads((root/'research_groups/simulation_reservations.json').read_text())
            self.assertEqual(len(ledger),1)
            self.assertEqual(next(iter(ledger.values()))['submission_status'],'unknown')
            for lane in ('lane-0','lane-1'):
                with self.assertRaises(RuntimePaused):
                    reserve_payloads(runs/lane,payload)

    def test_known_batch_400_allows_only_own_single_fallback(self):
        from types import SimpleNamespace
        from wqb.research_group import _reserve_identities,record_payload_outcome
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            group=create_group(root,plans(2),self.authority())
            path=Path(group['group_dir'])
            ids=['a'*64,'b'*64]
            self.assertTrue(_reserve_identities(path,'lane-0',ids,submission=True))
            record_payload_outcome(root/'lane-0',ids,SimpleNamespace(status_code=400,headers={}))
            self.assertFalse(_reserve_identities(path,'lane-0',ids,submission=True))
            self.assertFalse(_reserve_identities(path,'lane-1',[ids[0]],submission=True))
            self.assertTrue(_reserve_identities(path,'lane-0',[ids[0]],submission=True))
            self.assertFalse(_reserve_identities(path,'lane-0',[ids[0]],submission=True))
            self.assertTrue(_reserve_identities(path,'lane-0',[ids[1]],submission=True))

    def test_ambiguous_or_single_rejections_do_not_enable_fallback(self):
        from types import SimpleNamespace
        from wqb.research_group import _reserve_identities,record_payload_outcome
        for status,count,headers in [(500,2,{}),(202,2,{}),(400,1,{}),(400,2,{'Location':'/simulations/accepted'})]:
            with self.subTest(status=status,count=count,headers=headers),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                group=create_group(root,plans(1),self.authority())
                path=Path(group['group_dir'])
                ids=['a'*64,'b'*64][:count]
                self.assertTrue(_reserve_identities(path,'lane-0',ids,submission=True))
                record_payload_outcome(root/'lane-0',ids,SimpleNamespace(status_code=status,headers=headers))
                self.assertFalse(_reserve_identities(path,'lane-0',[ids[0]],submission=True))

    def test_ambiguous_location_does_not_claim_acceptance_or_enable_retry(self):
        from types import SimpleNamespace
        from wqb.research_group import _reserve_identities, record_payload_outcome
        cases = [(201, {}), (201, {'Location': 'https://other.example/simulations/one'}),
                 (307, {'Location': '/simulations/one'}), (429, {'Location': '/simulations/one'})]
        for status, headers in cases:
            with self.subTest(status=status, headers=headers), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                group = create_group(root, plans(1), self.authority())
                path = Path(group['group_dir'])
                ids = ['a' * 64]
                self.assertTrue(_reserve_identities(path, 'lane-0', ids, submission=True))
                record_payload_outcome(root / 'lane-0', ids, SimpleNamespace(status_code=status, headers=headers))
                saved = json.loads((path.parent / 'simulation_reservations.json').read_text())[ids[0]]
                self.assertEqual(saved['submission_status'], 'unknown')
                self.assertFalse(_reserve_identities(path, 'lane-0', ids, submission=True))
                if status == 201:
                    self.assertFalse(saved['progress_url'])

    def test_paused_group_blocks_existing_submission_boundary(self):
        from wqb.runtime_control import CONTROL_ENV, RuntimePaused, check_submission_allowed
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_group(root, plans(1), self.authority())
            with patch.dict('os.environ', {CONTROL_ENV: str(root / 'lane-0')}):
                with self.assertRaisesRegex(RuntimePaused, 'group is paused'):
                    check_submission_allowed()

    def test_running_group_dispatch_is_fair_and_stop_wins(self):
        from wqb.research_group import resume_group
        with tempfile.TemporaryDirectory() as tmp:
            group = create_group(Path(tmp), plans(4), self.authority())
            path = Path(group['group_dir'])
            with patch('wqb.runtime_control.has_runtime_authority', return_value=True):
                current = resume_group(path, group['request_revision'])
            self.assertEqual([next_lane(path, [f'lane-{i}' for i in range(4)]) for _ in range(8)],
                             [f'lane-{i}' for i in range(4)] * 2)
            stop_group(path, current['request_revision'])
            self.assertIsNone(next_lane(path, ['lane-0']))

    def authority(self):
        """Input: test instance. Output: finite authority dict, without live permission."""
        return dict(enable_live_api=False, max_runtime_seconds=3600, max_recoveries=3)

    def test_n_way_membership_is_generic_and_budget_is_not_multiplied(self):
        for count in (1, 2, 4):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                group = create_group(Path(tmp), plans(count), self.authority())
                loaded = read_group(Path(group['group_dir']))
                self.assertEqual(len(loaded['lanes']), count)
                self.assertEqual(loaded['desired_state'], 'paused')
                self.assertNotIn('daily_limit', loaded['authority'])
                self.assertEqual(loaded['authority']['max_runtime_seconds'], 3600)

    def test_invalid_membership_cannot_adopt_old_run_or_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for items in ([], [dict(run_id='../outside', plan_digest='a' * 64)], plans(2) * 2):
                with self.subTest(items=items), self.assertRaises(ValueError):
                    create_group(root, items, self.authority())
            (root / 'lane-0').mkdir()
            with self.assertRaises(ValueError):
                create_group(root, plans(1), self.authority())

    def test_fair_round_robin_and_group_stop_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            group = create_group(Path(tmp), plans(4), self.authority())
            path = Path(group['group_dir'])
            # A fresh group is paused; read-only navigation must not dispatch.
            self.assertIsNone(next_lane(path, ready=['lane-0']))
            stopped = stop_group(path, group['request_revision'])
            self.assertEqual(stopped['desired_state'], 'paused')
            with self.assertRaises(ValueError):
                stop_group(path, group['request_revision'])

    def test_global_identity_reservation_is_idempotent_for_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            group = create_group(Path(tmp), plans(2), self.authority())
            path = Path(group['group_dir'])
            self.assertTrue(reserve_identity(path, 'lane-0', 'a' * 64))
            self.assertTrue(reserve_identity(path, 'lane-0', 'a' * 64))
            self.assertFalse(reserve_identity(path, 'lane-1', 'a' * 64))
            with self.assertRaises(ValueError):
                reserve_identity(path, 'foreign', 'b' * 64)

    def test_manifest_tampering_is_not_a_new_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            group = create_group(Path(tmp), plans(2), self.authority())
            path = Path(group['group_dir'])
            manifest = path / 'group_manifest.json'
            row = json.loads(manifest.read_text())
            row['lanes'][0]['run_id'] = 'foreign'
            manifest.write_text(json.dumps(row))
            with self.assertRaises(ValueError):
                read_group(path)

    def test_copied_member_binding_does_not_adopt_foreign_run(self):
        from wqb.research_group import group_for_run
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            create_group(root, plans(1), self.authority())
            foreign = root / 'foreign'
            foreign.mkdir()
            (foreign / 'research_group_binding.json').write_bytes(
                (root / 'lane-0/research_group_binding.json').read_bytes())
            with self.assertRaisesRegex(ValueError, 'member|identity'):
                group_for_run(foreign)


if __name__ == '__main__':
    unittest.main()
