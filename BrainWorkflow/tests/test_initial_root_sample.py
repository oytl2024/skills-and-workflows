"""No extra LLM or WQ request: initial cards prefer novel local seed identities."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from tests.test_expression_tools import SCOPE
from wqb.cli import simulation_identity_hash
from wqb.config import DEFAULT_CONFIG
from wqb.generator import build_settings
from wqb.compact_tree import planning_context


class InitialRootSampleTests(unittest.TestCase):
    def test_same_settings_conflict_is_visible_before_model_and_not_sampled_as_seed(self):
        with TemporaryDirectory() as d:
            root=Path(d);ledger=root/'research_groups/simulation_reservations.json';ledger.parent.mkdir()
            config=dict(DEFAULT_CONFIG,**SCOPE,scout_fork_limit=2,
                        retrieval_owner=dict(runs_root=str(root/'task-runs')))
            settings=build_settings(config)
            claims={simulation_identity_hash('used',settings):dict(submission_status='sent'),
                    simulation_identity_hash('rank(other)',settings):dict(submission_status='unknown'),
                    simulation_identity_hash('changed_settings',dict(settings,decay=settings['decay']+1)):dict(submission_status='sent')}
            ledger.write_text(json.dumps(claims))
            rows=[dict(id='used',dataset=dict(id='a'),type='MATRIX'),
                  dict(id='other',dataset=dict(id='a'),type='MATRIX'),
                  dict(id='changed_settings',dataset=dict(id='b'),type='MATRIX')]
            rows.extend(dict(id=f'first_{i}',dataset=dict(id='a'),type='MATRIX') for i in range(12))
            rows.extend(dict(id=f'novel_{i}',dataset=dict(id='b' if i%2 else 'c'),type='MATRIX') for i in range(10))
            calls=[]
            def query(op,args):
                calls.append((op,args))
                if op=='get_datafields':
                    return dict(scope=SCOPE,items=rows[:args['limit']])
                return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])]) if op=='get_operators' else dict(text='')
            task=dict(identity=dict(config=config,scope=SCOPE),brief=dict(scope=SCOPE,objective={},scout_fork_limit=2,
                tool_limits=dict(max_queries=8,max_validations=2)))
            with patch('wqb.research_tasks.task_for_root',return_value=(root,{})):
                raw,aliases=planning_context(task,query)
            facts=json.loads(raw)
            self.assertEqual(calls[0],('get_datafields',{'limit':24}))
            self.assertEqual(len(calls),3)
            self.assertEqual(len(aliases),12)
            self.assertEqual({x[0] for x in aliases},{'a','b','c'})
            self.assertNotIn(['a','used'],aliases)
            self.assertIn(['b','changed_settings'],aliases)
            self.assertIn('used',facts['avoid_exact_initial_arms'])
            self.assertIn('rank(other)',facts['avoid_exact_initial_arms'])
            self.assertNotIn('changed_settings',facts['avoid_exact_initial_arms'])

    def test_incremental_or_focused_task_keeps_existing_scope_and_lookup_page(self):
        from wqb.compact_tree import FIELD_PAGE
        config=dict(DEFAULT_CONFIG,**SCOPE,scout_fork_limit=2,retrieval_owner={'runs_root':'unused'},
                    planning_field_focus=['d','f'])
        task=dict(identity=dict(config=config,scope=SCOPE),brief=dict(scope=SCOPE,objective={},scout_fork_limit=2,
            tool_limits=dict(max_queries=4,max_validations=2)))
        calls=[]
        def query(op,args):
            calls.append((op,args))
            return dict(items=[dict(id='f',dataset=dict(id='d'),type='MATRIX')],scope=SCOPE) if op=='get_datafields' else dict(items=[],scope=SCOPE)
        with patch('wqb.research_tasks.task_for_root',side_effect=AssertionError('focused root should not consult exclusion hint')):
            raw,aliases=planning_context(task,query)
        self.assertEqual(calls[0][1]['limit'],FIELD_PAGE)
        self.assertEqual(aliases,[['d','f']])
        self.assertNotIn('avoid_exact_initial_arms',json.loads(raw))
