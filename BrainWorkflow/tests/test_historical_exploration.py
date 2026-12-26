"""Fictional inputs only: same-scope coarse history is a soft hint, not a gate."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests import test_account_identity_inventory as inventory_tests


class HistoricalExplorationTests(TestCase):
    setUp = inventory_tests.InventoryTests.setUp
    row = inventory_tests.InventoryTests.row
    response = inventory_tests.InventoryTests.response
    step = inventory_tests.InventoryTests.step

    def test_scope_profile_deduplicates_and_never_returns_private_tokens(self):
        from wqb.historical_exploration import workspace_exploration_profile
        rows = [
            self.row('a', regular={'code':'rank(vec_avg(private_field))'}),
            self.row('b', regular={'code':'rank(vec_avg(private_field))'}),
            self.row('c', regular={'code':'rank(private_callable(private_field))'}),
            self.row('d', settings=dict(self.settings,region='CHN')),
            self.row('e', regular={'code':'private_field; rank(private_field)'}),
        ]
        self.session.request.side_effect = [self.response(5,rows[:2]),self.response(5,rows[2:4]),
                                            self.response(5,rows[4:]),self.response(5,rows[:2])]
        for _ in range(4):
            self.step()
        scope=dict(instrument_type='EQUITY',region='USA',universe='TOP3000',delay=1)
        profile=workspace_exploration_profile(self.root,scope)
        self.assertEqual(profile['unique_projected_identities'],3)
        self.assertEqual(profile['parsed'],2)
        self.assertEqual(profile['unknown'],1)
        self.assertIn({'calls':['rank','vec_avg'],'count':1},profile['top_call_patterns'])
        self.assertIn({'calls':['rank','OTHER'],'count':1},profile['top_call_patterns'])
        self.assertNotIn('private_',json.dumps(profile))
        self.assertNotIn('fictional-generation',json.dumps(profile))
        self.assertLessEqual(len(json.dumps(profile).encode()),900)
        self.assertIsNone(workspace_exploration_profile(self.root,scope | {'region':'EUR'}))
        self.assertEqual(self.session.request.call_count,4)

    def test_missing_or_corrupt_receipt_is_optional_not_a_planning_gate(self):
        from wqb.historical_exploration import workspace_exploration_profile
        scope=dict(instrument_type='EQUITY',region='USA',universe='TOP3000',delay=1)
        self.assertIsNone(workspace_exploration_profile(self.root,scope))
        self.session.request.return_value=self.response(1,[self.row('a')])
        self.step()
        receipt=self.shared/'account_identity_inventory'/'fictional-generation.json'
        receipt.write_text('{"invalid":true}')
        self.assertIsNone(workspace_exploration_profile(self.root,scope))
        self.assertEqual(self.session.request.call_count,1)


class ProjectionTests(TestCase):
    def test_initial_compact_context_includes_only_frozen_soft_profile(self):
        from wqb.compact_tree import planning_context
        from wqb.historical_exploration import INTERPRETATION
        profile=dict(kind='partial_IS_attempts',unique_projected_identities=3,parsed=2,unknown=1,
                     top_call_patterns=[dict(calls=['rank','vec_avg'],count=2)],
                     interpretation=INTERPRETATION)
        brief=dict(scope={},objective={},scout_fork_limit=2,tool_limits={'max_queries':1},
                   historical_exploration=profile)
        task=dict(brief=brief,identity={'config':{}})
        wire,_=planning_context(task,lambda *_:self.fail('unexpected tool call'))
        self.assertEqual(json.loads(wire)['historical_exploration'],profile)
        with patch('wqb.compact_tree.MAX_BRIEF_BYTES', 300):
            wire,_=planning_context(task,lambda *_:self.fail('unexpected tool call'))
        self.assertNotIn('historical_exploration',json.loads(wire))
        brief['historical_exploration'] = profile | {'raw':'private'}
        wire,_=planning_context(task,lambda *_:self.fail('unexpected tool call'))
        self.assertNotIn('historical_exploration',json.loads(wire))
        del brief['historical_exploration']
        wire,_=planning_context(task,lambda *_:self.fail('unexpected tool call'))
        self.assertNotIn('historical_exploration',json.loads(wire))
