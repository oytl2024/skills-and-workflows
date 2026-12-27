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


class RecentScoutEvidenceTests(TestCase):
    def test_recent_completed_autonomous_same_scope_pairs_are_bounded_soft_evidence(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from copy import deepcopy
        # Load production modules before patching so their module-level imports
        # never retain a fictional fixture after this test.
        from wqb import console_start, console_api, research_task_console, preplanned_start
        from wqb import historical_exploration as h
        recent=getattr(h,'workspace_recent_scout_outcomes',None)
        self.assertIsNotNone(recent)
        scope=dict(region='USA',universe='TOP3000',delay=1,instrument_type='EQUITY')
        window=dict(start='2014-01-01',end='2023-12-29')
        settings=dict(region='USA',universe='TOP3000',delay=1,instrumentType='EQUITY')
        def arm(expr,sharpe):
            return dict(status='CHECKED',expression=expr,settings=settings,alpha_id='PRIVATE-ID',
                metrics=dict(sharpe=sharpe,fitness=-.1,turnover=.3,private='OMIT'))
        node=dict(state='finished',comparison=dict(baseline=arm('signal',-.4),
            measured_child=arm('multiply(signal, activity)',-.2),outcome='rejected',submission_qualified=False))
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def task(tag,status='completed_no_candidate'):
                r=root/'research_tasks'/tag/'runs'; g=r/'research_groups'/'g'
                return dict(task_id=tag,runs_root=str(r),group_dir=str(g),status=status)
            good=task('good'); injected=task('injected'); wrong=task('wrong'); active=task('active','running')
            rows=[active,injected,wrong,good]
            def start(run):
                tag=run.parent.name; config=dict(ai_executor='codex',scout_launch=True,measurement_period=window)
                if tag=='injected': config['planning_contrast']={}
                if tag=='wrong': config['measurement_period']=window|{'end':'2022-12-30'}
                return dict(status='completed',passed=True,group_dir=str(run/'research_groups'/'g'),group_dispatch=dict(status='acknowledged'),preplanned_config=config)
            with (patch('wqb.research_tasks.list_tasks',return_value=rows),
                    patch('wqb.console_start.read_start_request',side_effect=start),
                    patch('wqb.research_group.read_group',return_value=dict(scout_launch=True,lanes=[dict(run_id='lane')])),
                    patch('wqb.console_api._lane',return_value=dict(status='completed',stage='complete',nodes=[node,node])) as lane):
                profile=recent(root,scope,window)
                lane.assert_called_once()
                self.assertEqual(len(profile['pairs']),1)
                self.assertEqual(profile['pairs'][0]['sharpe'],[-.4,-.2])
                self.assertLessEqual(len(json.dumps(profile,ensure_ascii=False).encode()),900)
                self.assertNotIn('PRIVATE-ID',json.dumps(profile))
                self.assertNotIn('OMIT',json.dumps(profile))
                self.assertIsNone(recent(root,scope|{'region':'EUR'},window))
                broken=deepcopy(node); broken['comparison']['measured_child']['expression']='signal; untrusted()'
                lane.return_value['nodes']=[broken]
                self.assertIsNone(recent(root,scope,window))
        from wqb.compact_tree import planning_context
        brief=dict(scope=scope,objective={},scout_fork_limit=2,tool_limits={'max_queries':1},recent_scout_outcomes=profile)
        wire,_=planning_context(dict(brief=brief,identity={'config':{}}),lambda *_:self.fail('unexpected tool query'))
        self.assertEqual(json.loads(wire)['recent_scout_outcomes'],profile)
        self.assertEqual(json.loads(wire).get('excluded_selections',[]),[])
