"""Explicit mechanism requirements bind exact scoped fields; no positional aliases."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock

from wqb.compact_tree import planning_context, normalize_scout_wire, scout_wire_schema
from wqb.retrieval_research_planning import design_schema
from wqb.scout_field_contract import required_fields, verify_required_fields, preregistered_hypothesis, preregistered_answer
from tests.test_model_schema_transport import wire_answer
from tests.test_expression_tools import call, field, literal
from wqb.model_preflight import ParentResourcePreflight


REQ=dict(baseline=[['pv','returns']],treatment=[['pv','returns'],['pv','volume']])
SCOPE=dict(region='FICTION',universe='FAKE',delay=1,instrument_type='EQUITY',as_of='2026-01-01T00:00:00Z')


class RequiredFieldTests(unittest.TestCase):
    def test_only_explicit_fields_are_required_per_arm(self):
        x=field('returns','pv');v=field('volume','pv')
        design=dict(baseline=call('rank',x),treatment=call('multiply',call('rank',x),call('rank',v)))
        verify_required_fields(REQ,design)
        for wrong in (dict(design,baseline=v),dict(design,treatment=v),dict(design,treatment=x),
                      dict(design,treatment=call('multiply',x,field('volume','wrong')))):
            with self.assertRaisesRegex(ValueError,'required field'):
                verify_required_fields(REQ,wrong)
        verify_required_fields({},dict(baseline=v,treatment=x))

    def test_preregistered_hypothesis_is_bounded_data(self):
        self.assertEqual(preregistered_hypothesis(dict(planning_hypothesis='Condition the signal.')),'Condition the signal.')
        for invalid in ([],True,' ', 'x'*1001):
            with self.assertRaises(ValueError):
                preregistered_hypothesis(dict(planning_hypothesis=invalid))

    def test_preregistered_contrast_never_accepts_raw_formula_or_wrong_arms(self):
        config=dict(planning_hypothesis='One hypothesis.',planning_required_fields=REQ,
            planning_contrast=dict(baseline=call('rank',field('returns','pv')),
                treatment=call('add',field('returns','pv'),field('volume','pv')),repair_recipe={}))
        self.assertEqual(preregistered_answer(config)['tree']['roots'],['r'])
        for wrong in (dict(baseline='rank(returns)',treatment=config['planning_contrast']['treatment'],repair_recipe={}),
                      dict(baseline=field('volume','pv'),treatment=field('volume','pv'),repair_recipe={}),
                      {**config['planning_contrast'],'tree':{}}):
            with self.assertRaises(ValueError):
                preregistered_answer(dict(config,planning_contrast=wrong))

    def test_new_console_typed_contrast_rejects_same_hypothesis_before_resource_reads(self):
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        host=PreplannedConsoleStartTests(); host.setUp(); self.addCleanup(host.doCleanups)
        base=call('rank',field('returns','pv'))
        config=dict(host.config, independent_tasks_version=1,live_mcp_version=1,expression_tool_version=1,task_simulation_cap=4,
            planning_hypothesis='Only a smoother.',planning_required_fields=dict(baseline=[['pv','returns']],treatment=[['pv','returns']]),
            planning_contrast=dict(baseline=base,treatment=call('ts_mean',base,literal(5)),repair_recipe={}),
            research_policy=dict(preplanned_tree_version=1,execution_package_version=1,retrieval_design_version=1,live_mcp_version=1))
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError,'Repair'):
            load_start_config(host.paths)

    def test_invalid_requirements_fail_closed(self):
        for bad in (True,[],dict(baseline=[],treatment=[]),dict(baseline=[['pv','']],treatment=[]),
                    dict(baseline=[['pv','returns'],['pv','returns']],treatment=[]),dict(unknown=[])):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                required_fields(dict(planning_required_fields=bad))
        self.assertEqual(required_fields(dict(planning_required_fields=REQ)),REQ)

    def test_required_fields_preloaded_exact_scope_before_model(self):
        task=dict(identity=dict(config=dict(planning_field_focus=['pv','volume'],planning_required_fields=REQ,planning_hypothesis='Condition the signal.')),
            brief=dict(scope=SCOPE,scout_fork_limit=2,tool_limits=dict(max_queries=5)))
        def query(op,args):
            if op=='get_datafields':
                return dict(scope=SCOPE,items=[dict(dataset=dict(id='pv'),id=args['search'],type='MATRIX',description='documented')])
            if op=='get_operators':
                return dict(items=[dict(name='rank',definition='rank(x)')])
            self.fail('unexpected query '+op)
        fn=Mock(side_effect=query)
        raw,aliases=planning_context(task,fn)
        data=json.loads(raw)
        self.assertEqual(aliases,[['pv','returns'],['pv','volume']])
        self.assertEqual(data['required_fields_by_arm'],REQ)
        self.assertEqual(data['preregistered_hypothesis'],'Condition the signal.')
        self.assertEqual(fn.call_count,3)
        fn=Mock(return_value=dict(scope=SCOPE,items=[]))
        with self.assertRaises(ParentResourcePreflight):
            planning_context(task,fn)

    def test_operator_pages_preloaded_without_model_tool_roundtrips(self):
        task=dict(identity=dict(config=dict(planning_required_fields=REQ)),
            brief=dict(scope=SCOPE,scout_fork_limit=2,tool_limits=dict(max_queries=6)))
        def query(op,args):
            if op=='get_datafields':
                return dict(scope=SCOPE,items=[dict(dataset=dict(id='pv'),id=args['search'],type='MATRIX')])
            offset=args.get('offset',0)
            self.assertEqual(args['limit'],50)
            return dict(items=[dict(name='op'+str(offset),definition='op'+str(offset)+'(x)')],
                        next_offset=offset+50 if offset<100 else None)
        fn=Mock(side_effect=query)
        data=json.loads(planning_context(task,fn)[0])
        self.assertEqual(fn.call_count,5)
        self.assertEqual(data['signatures'],['op0(x)','op50(x)','op100(x)'])
        self.assertEqual(data['remaining_model_lookups'],0)

    def test_preloaded_operator_semantic_note_reaches_compact_model_context(self):
        from wqb.live_research_resources import LiveResearchResources
        from wqb.compact_tree import MAX_BRIEF_BYTES
        client = Mock()
        client.get_json.return_value = [dict(name='hump', definition='hump(x, hump=0.01)', scope=['REGULAR'])]
        reader = LiveResearchResources(client, SCOPE)
        task = dict(identity=dict(config=dict(planning_required_fields=REQ)),
            brief=dict(scope=SCOPE, scout_fork_limit=2, tool_limits=dict(max_queries=4)))
        def query(op, args):
            if op == 'get_datafields':
                return dict(scope=SCOPE, items=[dict(dataset=dict(id='pv'), id=args['search'], type='MATRIX')])
            return reader.query(op, args)
        raw, _ = planning_context(task, query)
        data = json.loads(raw)
        self.assertLessEqual(len(raw.encode()), MAX_BRIEF_BYTES)
        self.assertIn('hump(x, hump=0.01)', data['signatures'])
        self.assertIn('cross-section', json.dumps(data.get('operator_usage_advisories', [])))
        self.assertEqual(data['remaining_model_lookups'], 0)
        client.get_json.assert_called_once()

    def test_positional_alias_is_not_scout_wire(self):
        canonical=design_schema(expression_tool=True)
        wire=wire_answer(scout_wire_schema(canonical),dict(summary='one',action='fork',hypothesis='test',
            baseline=['rank',['$',0]],treatment=['rank',['$','pv','volume']],repair_recipe={},data_characteristics=[]))
        with self.assertRaises(ValueError):
            normalize_scout_wire(canonical,wire,incremental=False)
