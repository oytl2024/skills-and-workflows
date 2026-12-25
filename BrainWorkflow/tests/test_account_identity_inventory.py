"""Offline identity-only pagination through the real SDK, no account calls."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

import requests

from wqb.client import WQBClient
from wqb.cli import run_root_expression_hashes, simulation_identity_hash
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = build_settings(dict(DEFAULT_CONFIG, region='USA', universe='TOP3000', delay=1))
        self.session = Mock()
        self.session.headers = {}
        self.session.auth = ('fictional-owner@example.invalid', 'fictional-secret')
        self.client = WQBClient(session=self.session, max_retries=4)
        self.client.authenticated = True
        self.deadline = time.time() + 120
        self.old = 'a' * 64
        self.history = self.root / 'simulation_identity_history.json'
        self.history.write_text(json.dumps(dict(schema_version=1, identities=[self.old],
            identities_sha256=hashlib.sha256(json.dumps([self.old], separators=(',', ':')).encode()).hexdigest())))
        self.shared = self.root / 'research_groups'
        self.shared.mkdir()
        self.reservations = self.shared / 'simulation_reservations.json'
        self.reservations.write_text('{"unknown":{"submission_status":"unknown"}}')

    def row(self, identifier, **changes):
        return dict(id=identifier, type='REGULAR', stage='IS', regular={'code': 'rank(fictional_' + identifier + ')'},
                    settings=dict(self.settings)) | changes

    def response(self, count, results, status=200, headers=None):
        r = Mock(status_code=status, headers=headers or {})
        r.json.return_value = dict(count=count, results=results)
        return r

    def step(self, **kwargs):
        from wqb.account_identity_inventory import advance_inventory
        return advance_inventory(self.root, self.client, generation='fictional-generation', page_limit=2,
                                 max_requests=4, expires_at=self.deadline, **kwargs)

    def test_resume_single_get_per_page_merge_exact_positive_only_and_recheck_head(self):
        a, b, c = self.row('a'), self.row('b', settings={'delay': 1}), self.row('c')
        self.session.request.side_effect = [self.response(3, [a, b]), self.response(3, [c]),
                                            self.response(3, [a, b])]
        first = self.step()
        self.assertEqual(first['status'], 'incomplete')
        self.assertEqual(first['positive_identities'], 1)
        self.assertEqual(first['unresolved_rows'], 1)
        self.assertEqual(self.session.request.call_count, 1)
        second = self.step()
        self.assertEqual(second['status'], 'head_check_pending')
        final = self.step()
        self.assertEqual(final['status'], 'observed_is_end')
        self.assertFalse(final['account_complete'])
        self.assertFalse(final['absence_proven'])
        self.assertEqual(final['requests_used'], 3)
        self.assertEqual(final['observed_rows'], 3)
        self.assertEqual(self.step(), final)
        paths = [c.args[1] for c in self.session.request.call_args_list]
        self.assertEqual([p.split('offset=')[1] for p in paths], ['0', '2', '0'])
        self.assertTrue(all('/users/self/alphas?stage=IS&limit=2&offset=' in p for p in paths))
        self.assertEqual(run_root_expression_hashes(self.root), {self.old,
            simulation_identity_hash(a['regular']['code'], a['settings']),
            simulation_identity_hash(c['regular']['code'], c['settings'])})
        self.assertEqual(json.loads(self.reservations.read_text()), {'unknown': {'submission_status': 'unknown'}})

    def test_count_drift_duplicate_and_head_change_never_prove_coverage(self):
        a,b,c = [self.row(i) for i in 'abc']
        self.session.request.side_effect = [self.response(3, [a,b]), self.response(4,[c])]
        self.step()
        report = self.step()
        self.assertEqual(report['status'], 'unstable')
        self.assertFalse(report['account_complete'])
        self.assertEqual(self.step(), report)
        self.assertEqual(self.session.request.call_count, 2)

    def test_429_durable_stop_and_shared_cooldown(self):
        self.session.request.return_value = self.response(0, [], 429, {'Retry-After':'120'})
        report = self.step()
        self.assertEqual(report['status'], 'rate_limited')
        self.assertEqual(report['requests_used'], 1)
        self.assertEqual(self.step(), report)
        self.assertEqual(self.session.request.call_count, 1)
        from wqb.research_group import check_account_cooldown
        from wqb.rate_limit_state import RateLimitRecoveryRequired
        with self.assertRaises(RateLimitRecoveryRequired):
            check_account_cooldown(self.shared / 'account_cooldown')

    def test_timeout_no_retry_even_after_restart(self):
        self.session.request.side_effect = requests.Timeout()
        report = self.step()
        self.assertEqual(report['status'], 'request_unknown')
        self.assertEqual(report['requests_used'], 1)
        self.assertEqual(self.step(), report)
        self.assertEqual(self.session.request.call_count, 1)

    def test_owner_mismatch_and_missing_auth_fail_before_get(self):
        self.client.authenticated = False
        with self.assertRaises(ValueError):
            self.step()
        self.client.authenticated = True
        self.session.request.return_value = self.response(4, [self.row('a'), self.row('b')])
        self.step()
        self.session.auth = ('other@example.invalid', 'fictional-secret')
        with self.assertRaises(ValueError):
            self.step()
        self.assertEqual(self.session.request.call_count, 1)

    def test_missing_extra_or_bad_settings_not_guessed(self):
        self.session.request.side_effect = [
            self.response(3, [self.row('a', settings=dict(self.settings, testPeriod='P0Y')),
                              self.row('b', settings=dict(self.settings, decay=True))]),
            self.response(3,[self.row('c', type='SUPER')])]
        self.step()
        report = self.step()
        self.assertEqual(report['unresolved_rows'], 3)
        self.assertEqual(run_root_expression_hashes(self.root), {self.old})

    def test_changed_head_and_duplicate_ids_are_unstable(self):
        from wqb.account_identity_inventory import advance_inventory
        a,b,c = [self.row(i) for i in 'abc']
        self.session.request.side_effect = [self.response(3,[a,b]),self.response(3,[c]),
                                            self.response(3,[self.row('different'),b])]
        self.step()
        self.step()
        self.assertEqual(self.step()['status'], 'unstable')
        self.assertEqual(self.session.request.call_count, 3)
        self.session.request.side_effect = [self.response(3,[a,b]), self.response(3,[a])]
        args = dict(generation='duplicate-generation', page_limit=2, max_requests=2, expires_at=self.deadline)
        advance_inventory(self.root,self.client,**args)
        self.assertEqual(advance_inventory(self.root,self.client,**args)['status'], 'unstable')

    def test_request_budget_and_expiry_including_head_check(self):
        from wqb.account_identity_inventory import advance_inventory
        self.session.request.return_value = self.response(1,[self.row('a')])
        args = dict(generation='one-page-only',page_limit=2,max_requests=1,expires_at=self.deadline)
        self.assertEqual(advance_inventory(self.root,self.client,**args)['status'],'head_check_pending')
        self.assertEqual(advance_inventory(self.root,self.client,**args)['status'],'budget_exhausted')
        self.assertEqual(self.session.request.call_count,1)
        args = dict(generation='expired',page_limit=2,max_requests=1,expires_at=time.time()-1)
        self.assertEqual(advance_inventory(self.root,self.client,**args)['status'],'budget_exhausted')
        self.assertEqual(self.session.request.call_count,1)

    def test_crash_after_page_receipt_published_merges_on_resume_without_replaying_page(self):
        from unittest.mock import patch
        from wqb import account_identity_inventory as inventory
        a = self.row('a')
        self.session.request.side_effect = [self.response(1,[a]), self.response(1,[a])]
        original = inventory._merge
        def interrupted(root, shared, state):
            if state['pages']:
                raise OSError('synthetic interrupted compact write')
            return original(root,shared,state)
        with patch.object(inventory, '_merge',side_effect=interrupted):
            with self.assertRaises(OSError):
                self.step()
        self.assertEqual(run_root_expression_hashes(self.root), {self.old})
        report = self.step()
        self.assertEqual(report['status'], 'observed_is_end')
        self.assertIn(simulation_identity_hash(a['regular']['code'],a['settings']),run_root_expression_hashes(self.root))
        self.assertEqual(self.session.request.call_count,2)

    def test_crash_during_request_preserves_entered_attempt_no_replay(self):
        self.session.request.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.step()
        self.assertEqual(self.step()['status'],'request_unknown')
        self.assertEqual(self.session.request.call_count,1)

    def test_receipt_tamper_and_link_fail_closed(self):
        self.session.request.return_value = self.response(4,[self.row('a'),self.row('b')])
        self.step()
        receipt = self.shared / 'account_identity_inventory' / 'fictional-generation.json'
        value = json.loads(receipt.read_text())
        value['state']['attempts'] = []
        receipt.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            self.step()
        self.assertEqual(self.session.request.call_count,1)

    def test_http_retry_after_never_follows_redirect_or_repeats(self):
        from wqb.account_identity_inventory import advance_inventory
        self.session.request.return_value = self.response(0,[],503,{'Retry-After':'120'})
        self.assertEqual(self.step()['status'],'http_stopped')
        self.assertEqual(self.step()['status'],'http_stopped')
        with self.assertRaisesRegex(ValueError,'Retry-After'):
            advance_inventory(self.root,self.client,generation='another',page_limit=2,max_requests=3,expires_at=self.deadline)
        self.assertEqual(self.session.request.call_count,1)

    def test_reserved_generation_cannot_replace_account_marker(self):
        from wqb.account_identity_inventory import advance_inventory
        with self.assertRaises(ValueError):
            advance_inventory(self.root,self.client,generation='owner',page_limit=2,max_requests=3,expires_at=self.deadline)
        self.assertEqual(self.session.request.call_count,0)

    def test_corrupt_compact_history_prevents_even_first_fetch(self):
        self.history.write_text('[]')
        # Before fetching, reject corrupt compact history even if no positive rows yet.
        with self.assertRaises(ValueError):
            self.step()
        self.assertEqual(self.session.request.call_count,0)

    def test_independent_group_sees_positive_identity_without_mutating_unknown_ledger(self):
        from wqb.research_tasks import create_task
        from wqb.research_group import create_group, reserve_identity
        row = self.row('a')
        self.session.request.return_value = self.response(1, [row])
        self.step()
        runs = Path(create_task(self.root, 'fictional-command', {})['runs_root'])
        group = Path(create_group(runs,[dict(run_id='lane',plan_digest='a'*64)],
                     dict(enable_live_api=False,max_runtime_seconds=3600,max_recoveries=3))['group_dir'])
        identity = simulation_identity_hash(row['regular']['code'], row['settings'])
        self.assertFalse(reserve_identity(group,'lane',identity))
        self.assertEqual(json.loads(self.reservations.read_text()), {'unknown': {'submission_status': 'unknown'}})

    def test_compact_merge_between_full_history_scan_and_reservation_is_rechecked(self):
        from unittest.mock import patch
        from wqb.research_tasks import create_task
        from wqb.research_group import create_group, reserve_identity
        row = self.row('a')
        identity = simulation_identity_hash(row['regular']['code'],row['settings'])
        runs = Path(create_task(self.root,'fictional-command',{})['runs_root'])
        group = Path(create_group(runs,[dict(run_id='lane',plan_digest='a'*64)],
                     dict(enable_live_api=False,max_runtime_seconds=3600,max_recoveries=3))['group_dir'])
        def stale_snapshot(_root):
            values = sorted([self.old, identity])
            self.history.write_text(json.dumps(dict(schema_version=1, identities=values,
                identities_sha256=hashlib.sha256(json.dumps(values,separators=(',', ':')).encode()).hexdigest())))
            return {self.old}
        with patch('wqb.cli.run_root_expression_hashes',side_effect=stale_snapshot):
            self.assertFalse(reserve_identity(group,'lane',identity))

    def test_redirect_401_and_partial_page_stop_in_one_request(self):
        from wqb.account_identity_inventory import advance_inventory
        for n, response in enumerate((self.response(0,[],302,{'Location':'https://example.invalid/'}),
                                      self.response(0,[],401), self.response(3,[self.row('a')]))):
            self.session.request.return_value = response
            args = dict(generation=f'bad-page-{n}',page_limit=2,max_requests=3,expires_at=self.deadline)
            report = advance_inventory(self.root,self.client,**args)
            self.assertEqual(report['status'],'unstable' if n == 2 else 'http_stopped')
            self.assertEqual(advance_inventory(self.root,self.client,**args),report)
            self.assertEqual(self.session.request.call_count,n+1)
        self.session.post.assert_not_called()
        self.assertFalse(self.session.request.call_args.kwargs['allow_redirects'])

    def test_linked_receipt_never_follows_target(self):
        import os
        if os.name == 'nt':
            self.skipTest('Windows links require local permission')
        self.session.request.return_value = self.response(4,[self.row('a'),self.row('b')])
        self.step()
        receipt = self.shared / 'account_identity_inventory' / 'fictional-generation.json'
        elsewhere = self.root / 'elsewhere.json'
        receipt.rename(elsewhere)
        before = elsewhere.read_bytes()
        receipt.symlink_to(elsewhere)
        with self.assertRaises(ValueError):
            self.step()
        self.assertEqual(self.session.request.call_count,1)
        self.assertEqual(elsewhere.read_bytes(),before)
