"""Offline contract: live-tool responses replace the global knowledge inventory."""
from pathlib import Path
from functools import partial
from tempfile import TemporaryDirectory
import unittest
import json
import io
from unittest.mock import Mock, patch

from tests.test_expression_tools import SCOPE
from tests.test_codex_research_context import fixture_cli_inventory
from tests.test_expression_planning import design
from wqb.account_identity_inventory import advance_inventory


def _fictional_field_page(path, parent_case=None, lanes=1, *, continuation=False):
    from urllib.parse import urlsplit,parse_qs
    params={key:values[0] for key,values in parse_qs(urlsplit(path).query).items()}
    rows=[dict(id='signal',dataset=dict(id='d'),type='MATRIX')]
    if lanes==2:
        rows.append(dict(id='other',dataset=dict(id='e'),type='MATRIX'))
    if parent_case:
        rows=[dict(id='signal',dataset=dict(id='wrong'),type='VECTOR'),
              dict(id='noise1',dataset=dict(id='noise'),type='MATRIX'),
              dict(id='noise2',dataset=dict(id='noise'),type='MATRIX')]+rows+[
              dict(id='signal_alt',dataset=dict(id='d'),type='MATRIX'),
              dict(id='novel',dataset=dict(id='new'),type='MATRIX')]
        if continuation and parent_case=='hidden':
            # Keep the measured parent outside the widened feedback page.
            rows[3:3]=[dict(id=f'other_noise_{i}',dataset=dict(id='noise'),type='MATRIX')
                        for i in range(21)]
        if continuation and parent_case=='missing':
            rows=[row for row in rows if (row['dataset']['id'],row['id'])!=('d','signal')]
        if continuation and parent_case=='changed':
            for row in rows:
                if (row['dataset']['id'],row['id'])==('d','signal'):
                    row['type']='VECTOR'
    if params.get('dataset.id'):
        rows=[row for row in rows if row['dataset']['id']==params['dataset.id']]
    if params.get('search'):
        rows=[row for row in rows if params['search'] in row['id']]
    offset=int(params.get('offset',0));limit=int(params.get('limit',50))
    return dict(results=rows[offset:offset+limit],count=len(rows))


def _economic_design(name='signal',dataset='d'):
    """A fictional initial regime gate, not a same-variable smoothing trial."""
    from tests.test_expression_tools import call,field,literal
    result=design(); x=field(name,dataset); base=call('rank',x)
    result.update(baseline=base,treatment=call('trade_when',
        dict(kind='binary',operator='>',left=x,right=literal(0)),base,literal(-1)))
    return result


def _decision_extension(base,name,dataset,third=False):
    from tests.test_expression_tools import call,field,literal
    x=field(name,dataset)
    return (call('trade_when',dict(kind='binary',operator='>',left=x,right=literal(1)),base,
                 dict(kind='binary',operator='<',left=x,right=literal(-1))) if third else
            call('if_else',dict(kind='binary',operator='<',left=x,right=literal(0)),base,literal(0)))


def _decision_expression(base,name,third=False):
    return (f'trade_when({name} > 1, {base}, {name} < -1)' if third else
            f'if_else({name} < 0, {base}, 0)')


class LiveResearchPlanningTests(unittest.TestCase):
    def test_scout_model_field_page_is_compact_but_full_metadata_and_receipt_are_unchanged(self):
        from wqb.config import DEFAULT_CONFIG
        from wqb.research_mcp import serve, task_tools
        from wqb.retrieval_research_planning import (prepare_retrieval_design,query_design_task,
            read_design_task,LIVE_RESPONSES_PATH)
        from wqb.research_tool_service import PROGRESS_PATH
        from copy import deepcopy
        with TemporaryDirectory() as tmp:
            root=Path(tmp); directory=root/'planning'
            config=dict(DEFAULT_CONFIG,**SCOPE,live_mcp_version=1,expression_tool_version=1,
                independent_tasks_version=1,direct_knowledge_version=1,plan_depth=1,
                initial_hypotheses=1,scout_fork_limit=2,
                measurement_period=dict(start='2014-01-01',end='2023-12-29'))
            rows=[dict(id='signal' if i==0 else f'other_{i}',type='MATRIX',
                description=f'Fictional field {i}; important condition: '+('details '*45),
                dataset=dict(id='d',name='Fictional shared dataset'),
                category=dict(id='c',name='Fictional category'),
                subcategory=dict(id='sc',name='Fictional subcategory'),
                region=SCOPE['region'],delay=SCOPE['delay'],universe=SCOPE['universe'],
                coverage=.8,dateCoverage=.9,pyramidMultiplier=1,underutilized=False,
                userCount=12,alphaCount=9,dateCreated='2025-01-01',themes=['fictional'],
                vendor_note='additional full metadata') for i in range(6)]
            # Never hide contradictory scope or conflicting metadata, even in a compact page.
            rows[-1]['region']='OTHER'
            rows[-1]['dataset']=dict(id='e',name='Another dataset')
            rows[-2]['dataset']=dict(id='e',name='Conflicting dataset')
            saved=deepcopy(rows)
            client=Mock()
            def get(path):
                if path.startswith('/data-fields?'):return dict(results=deepcopy(rows),count=len(rows))
                if path=='/operators':return [dict(name='rank',definition='rank(x)',description='long '*300,scope=['REGULAR']),dict(name='trade_when',definition='trade_when(x,y,z)',description='long '*300,scope=['REGULAR'])]
                self.fail(path)
            client.get_json.side_effect=get
            answer=dict(summary='One fictional contrast.',designs=[_economic_design()],selection=[],
                history_selection=[],data_characteristics=[],tree=dict(roots=['r'],nodes=[dict(
                    node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            def model(brief):
                fields_tool=next(t for t in task_tools(read_design_task(directory)) if t['name']=='get_datafields')
                self.assertIn('full',fields_tool['inputSchema']['properties'])
                req=[dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-06-18'))]
                for i,args in enumerate((dict(limit=6),dict(limit=6,full=True)),2):
                    req.append(dict(jsonrpc='2.0',id=i,method='tools/call',params=dict(name='get_datafields',arguments=args)))
                replies=[]
                serve(directory,io.BytesIO(('\n'.join(map(json.dumps,req))+'\n').encode()),replies.append)
                self.assertTrue(all(not r['result'].get('isError') for r in replies))
                compact,full=[json.loads(r['result']['content'][0]['text']) for r in replies[1:]]
                self.assertEqual(full['items'],saved)
                wire_compact=compact
                if 'item_columns' in compact:
                    cols=compact['item_columns']
                    compact=dict(compact,items=[{key:value for j,(key,value) in enumerate(zip(cols,row))
                                if j not in compact.get('missing_columns',{}).get(str(i),[])}
                                for i,row in enumerate(compact['items'])])
                self.assertEqual([x['description'] for x in compact['items']],[x['description'] for x in saved])
                self.assertEqual([x['id'] for x in compact['items']],[x['id'] for x in saved])
                self.assertEqual(compact['source'],full['source'])
                self.assertEqual(compact['dataset_metadata']['d']['dataset'],saved[0]['dataset'])
                self.assertNotIn('e',compact['dataset_metadata'])
                self.assertEqual(compact['items'][-1]['region'],'OTHER')
                self.assertEqual(compact['items'][-1]['dataset'],saved[-1]['dataset'])
                self.assertNotIn('vendor_note',compact['items'][0])
                self.assertLess(len(json.dumps(wire_compact).encode()),len(json.dumps(full).encode()))
                raw=query_design_task(directory,'get_datafields',dict(limit=6),origin='worker_preload')
                self.assertEqual([x['id'] for x in raw['items']],[x['id'] for x in saved])
                self.assertEqual([x['type'] for x in raw['items']],[x['type'] for x in saved])
                self.assertEqual([x['dataset']['id'] for x in raw['items']],[x['dataset']['id'] for x in saved])
                self.assertEqual([x['description'] for x in raw['items']],[x['description'][:140] for x in saved])
                self.assertEqual(raw['items'][-1]['region'],'OTHER')
                self.assertTrue(all(len(x['observation_sha256'])==64 for x in raw['items']))
                self.assertNotIn('vendor_note',raw['items'][0])
                self.assertLess(len(json.dumps(raw).encode()),len(json.dumps(compact).encode()))
                resource=json.loads((directory/LIVE_RESPONSES_PATH).read_text())['responses'][0]
                self.assertEqual(resource['payload']['results'],saved)
                operators=query_design_task(directory,'get_operators',{},origin='worker_preload')
                self.assertEqual([row['definition'] for row in operators['items']],['rank(x)','trade_when(x,y,z)'])
                self.assertEqual(operators['items'][0]['scope'],['REGULAR'])
                self.assertNotIn('description',operators['items'][0])
                snapshot=json.loads((directory/LIVE_RESPONSES_PATH).read_text())['responses']
                self.assertEqual(snapshot[-1]['payload'][0]['description'],'long '*300)
                return answer
            with patch('wqb.client.WQBClient',return_value=client):
                result=prepare_retrieval_design(directory,root/'knowledge',SCOPE,dict(option_id='test'),
                    config,model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(result['status'],'completed',result.get('reason'))
            progress=json.loads((directory/PROGRESS_PATH).read_text())
            self.assertEqual(progress['resource_usage'],dict(client_dispatches=2,lane_cache_hits=2,shared_cache_hits=0))
            self.assertEqual(progress['charged_queries_by_origin']['mcp']['get_datafields'],2)
            self.assertEqual(client.get_json.call_count,2)
            self.assertEqual(rows,saved)

    def test_hump_scale_advisories_survive_draft_and_completed_plan_without_syntax_rejection(self):
        from wqb.config import DEFAULT_CONFIG
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field, literal
        from wqb.live_research_resources import verify_resources
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / 'planning'
            config = dict(DEFAULT_CONFIG, **SCOPE, live_mcp_version=1, expression_tool_version=1,
                          direct_knowledge_version=1, independent_tasks_version=1,
                          measurement_period=dict(start='2014-01-01', end='2023-12-29'))
            proposed = design()
            proposed['baseline'] = call('hump', call('rank', field()), hump=literal(.01))
            proposed['treatment'] = call('hump', call('rank', field()), literal(.005))
            answer = dict(summary='Scale contrast.', designs=[proposed], selection=[], history_selection=[],
                data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(node_id='r', parent_id=None,
                    parent_arm_id=None, design_index=0, targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            client = Mock()
            client.get_json.side_effect = [dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                [dict(name='rank', definition='rank(x, rate=2)', scope=['REGULAR']),
                 dict(name='hump', definition='hump(x, hump=0.01)', scope=['REGULAR'])]]
            checks = []
            def model(_):
                query_design_task(directory, 'get_datafields', {})
                query_design_task(directory, 'get_operators', {})
                checks.append(query_design_task(directory, 'compile', dict(expression=proposed['baseline'])))
                checks.append(query_design_task(directory, 'validate', dict(answer=answer)))
                return answer
            with patch('wqb.client.WQBClient', return_value=client):
                result = prepare_retrieval_design(directory, root/'knowledge', SCOPE, dict(option_id='test'),
                    config, model_runner=model, check_cancelled=lambda:None)
            self.assertEqual(result['status'], 'completed', result)
            self.assertTrue(all(check['valid'] for check in checks))
            self.assertEqual(checks[0]['usage_advisories'][0]['illustrative_scale']['illustrative_threshold'], 15.)
            notes = checks[1]['usage_advisories']
            self.assertEqual([n['illustrative_scale']['illustrative_threshold'] for n in notes], [15., 7.5])
            self.assertTrue(all(n['severity'] == 'advisory' for n in notes))
            self.assertEqual(result['selected_context']['operator_usage_advisories'], notes)
            verify_resources(result['resources'], SCOPE)
            self.assertEqual(client.get_json.call_count, 2)

    def test_initial_scout_rejects_pure_function_tuning_but_accepts_a_new_condition(self):
        from copy import deepcopy
        from wqb.config import DEFAULT_CONFIG
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field, literal
        with TemporaryDirectory() as temporary:
            root = Path(temporary); directory = root/'planning'
            config = dict(DEFAULT_CONFIG, **SCOPE, live_mcp_version=1, expression_tool_version=1,
                independent_tasks_version=1, direct_knowledge_version=1, scout_fork_limit=1,
                plan_depth=1,initial_hypotheses=1,measurement_period=dict(start='2014-01-01',end='2023-12-29'))
            pair = design(); base = call('rank',field()); pair['baseline'] = base
            pair['treatment'] = call('ts_mean',base,literal(5))
            answer = dict(summary='One economic contrast.',designs=[pair],selection=[],history_selection=[],data_characteristics=[],
                tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            client = Mock()
            client.get_json.side_effect = [dict(results=[dict(id='signal',dataset=dict(id='d'),type='MATRIX')],count=1),
                [dict(name='rank',definition='rank(x)'),dict(name='ts_mean',definition='ts_mean(x,d)'),
                 dict(name='trade_when',definition='trade_when(x,y,z)')]]
            def model(_):
                query_design_task(directory,'get_datafields',{}); query_design_task(directory,'get_operators',{})
                rejected=query_design_task(directory,'validate',dict(answer=answer))
                self.assertFalse(rejected['valid'],rejected)
                self.assertIn('Repair',rejected['diagnostics'][0]['message'])
                gated=deepcopy(answer)
                gated['designs'][0]['treatment']=call('trade_when',dict(kind='binary',operator='>',left=field(),right=literal(0)),base,literal(-1))
                validated=query_design_task(directory,'validate',dict(answer=gated))
                self.assertTrue(validated['valid'])
                self.assertEqual(validated['scout_expansion'],dict(kind='new_economic_decision_logic',added_fields=[],economic_meaning='proposed_unverified'))
                return gated
            with patch('wqb.client.WQBClient',return_value=client):
                result=prepare_retrieval_design(directory,root/'knowledge',SCOPE,dict(option_id='test'),config,
                    model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(result['status'],'completed',result)
            self.assertEqual(result['selected_context']['scout_expansion']['kind'],'new_economic_decision_logic')

    def test_same_field_interaction_passes_catalog_draft_and_final_validation(self):
        from wqb.config import DEFAULT_CONFIG
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field
        with TemporaryDirectory() as temporary:
            root=Path(temporary); directory=root/'planning'
            config=dict(DEFAULT_CONFIG, **SCOPE, live_mcp_version=1, expression_tool_version=1,
                independent_tasks_version=1, direct_knowledge_version=1, scout_fork_limit=1,
                plan_depth=1,initial_hypotheses=1,measurement_period=dict(start='2014-01-01',end='2023-12-29'))
            a,b=field('a','d'),field('b','d')
            pair=design()
            pair.update(baseline=call('rank',call('add',a,b)),treatment=call('rank',call('multiply',a,b)))
            answer=dict(summary='Distinct joint-effect hypothesis.',designs=[pair],selection=[],history_selection=[],
                data_characteristics=[],tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,
                    design_index=0,targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            client=Mock()
            client.get_json.side_effect=[dict(results=[dict(id=name,dataset=dict(id='d'),type='MATRIX')
                for name in ('a','b')],count=2),[dict(name=name,definition=definition,scope=['REGULAR'])
                for name,definition in [('rank','rank(x)'),('add','add(x,y)'),('multiply','multiply(x,y)')]]]
            def model(_):
                query_design_task(directory,'get_datafields',{});query_design_task(directory,'get_operators',{})
                from wqb.retrieval_research_planning import read_design_task
                from tests.test_model_schema_transport import scout_wire_answer
                wire=scout_wire_answer(read_design_task(directory)['brief']['output_schema'],answer)
                from tests.scout_graph_fixtures import graph_from_asts
                from wqb.compact_tree import _node
                wire['graph']=graph_from_asts(_node(['rank',['add',['$','d','a'],['$','d','b']]],[]),_node(['rank',['multiply',['$','d','a'],['$','d','b']]],[]))
                from copy import deepcopy
                bad=deepcopy(wire);bad['graph']['roles'][0]['proxies'][0]['field']='invented'
                invalid=query_design_task(directory,'validate',dict(scout_draft=bad))
                self.assertFalse(invalid['valid'],invalid)
                self.assertIn('field',invalid['diagnostics'][0]['message'])
                same_wire=query_design_task(directory,'validate',dict(scout_draft=wire))
                self.assertTrue(same_wire['valid'],same_wire)
                validated=query_design_task(directory,'validate',dict(answer=answer))
                self.assertTrue(validated['valid'],validated)
                self.assertEqual(validated['scout_expansion'],dict(kind='new_economic_interaction',added_fields=[],
                    economic_meaning='proposed_unverified'))
                self.assertEqual(same_wire['scout_expansion'],validated['scout_expansion'])
                self.assertNotIn('annotation_context',same_wire)
                self.assertNotIn('expressions',same_wire)
                self.assertIn('annotation_context',validated)  # full worker evidence remains available
                return answer
            with patch('wqb.client.WQBClient',return_value=client):
                result=prepare_retrieval_design(directory,root/'knowledge',SCOPE,dict(option_id='test'),config,
                    model_runner=model,check_cancelled=lambda:None)
            self.assertEqual(result['status'],'completed',result)
            self.assertEqual(result['selected_context']['scout_expansion']['kind'],'new_economic_interaction')
            self.assertEqual(client.get_json.call_count,2)

    def test_incremental_start_seals_only_first_fork_and_retains_total_depth(self):
        from copy import deepcopy
        from types import SimpleNamespace
        from wqb.config import DEFAULT_CONFIG
        from wqb.preplanned_start import prepare_preplanned_start
        from wqb.retrieval_research_planning import query_design_task, read_design_task
        from wqb.research_group_driver import initialize_group_runtime, start_group_workers
        from wqb.research_group import read_group, resume_group
        from tests.test_workflow_stage_adapters import valid_option
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = SimpleNamespace(knowledge_root=root/'knowledge', run_root=root/'runs', project_root=root, workflow_root=root)
            paths.knowledge_root.mkdir()
            config = dict(DEFAULT_CONFIG, **SCOPE)
            config.update(selected_scope=dict(SCOPE, as_of='2026-11-27T00:00:00+00:00'),
                measurement_period=dict(start='2014-01-01', end='2023-12-29'),
                live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, parallel_workflows=1, plan_depth=4, initial_hypotheses=7,
                pause_after_seal=True, task_simulation_cap=8,
                retrieval_owner=dict(runs_root=str(paths.run_root), request_id='synthetic'),
                research_policy=dict(preplanned_tree_version=1, retrieval_design_version=1,
                                     execution_package_version=1, live_mcp_version=1))
            # Seed the real private-inventory mechanism with fictional history only.
            from wqb.client import WQBClient
            from wqb.generator import build_settings
            import time
            paths.run_root.mkdir()
            session = Mock()
            session.headers = {}
            session.auth = ('fictional-owner@example.invalid','fictional-secret')
            inventory = WQBClient(session=session)
            inventory.authenticated = True
            response = Mock(status_code=200,headers={})
            settings = build_settings(config)
            response.json.return_value = dict(count=1, next=None,results=[dict(
                id='fictional-old', type='REGULAR',stage='IS', regular={'code':'rank(vec_avg(private_old_field))'},
                settings=settings)])
            session.request.return_value = response
            advance_inventory(paths.run_root,inventory,generation='fictional-history',page_limit=50,
                              max_requests=1,expires_at=time.time()+120)
            answer = dict(summary='One controlled experiment.', designs=[_economic_design()], selection=[], history_selection=[],
                data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(node_id='r', parent_id=None,
                    parent_arm_id=None, design_index=0, targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            client = Mock()
            client.get_json.side_effect = [dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)'), dict(name='trade_when',definition='trade_when(x,y,z)')]]
            calls = []
            def model(directory, brief):
                calls.append(directory)
                self.assertEqual((brief['plan_depth'], brief['max_width']), (1, 1))
                self.assertEqual(brief['scout_fork_limit'], 4)
                self.assertNotIn('historical_exploration',brief)
                self.assertNotIn('recent_scout_outcomes',brief)
                self.assertNotIn('private_old_field',json.dumps(brief))
                query_design_task(directory, 'get_datafields', {})
                query_design_task(directory, 'get_operators', {})
                extra = deepcopy(answer)
                extra['tree']['nodes'][0]['targets']['treatment'] = ['future']
                from wqb import retrieval_research_planning as planning
                with patch.object(planning, '_resolved_context', wraps=planning._resolved_context) as resolved:
                    check = query_design_task(directory, 'validate', dict(answer=extra))
                    self.assertFalse(check['valid'], check)
                    self.assertIn('current Scout fork', check['diagnostics'][0]['message'])
                    resolved.assert_not_called()
                    empty=deepcopy(answer)
                    empty['designs'][0]['hypothesis']='  '
                    check=query_design_task(directory,'validate',dict(answer=empty))
                    self.assertFalse(check['valid'],check)
                    self.assertIn('hypothesis',check['diagnostics'][0]['message'])
                    resolved.assert_not_called()
                return answer
            with (patch('wqb.client.WQBClient', return_value=client),
                  patch('wqb.console_start.read_start_request', return_value=dict(status='preparing', request_id='synthetic', source_intent='owned')),
                  patch('wqb.console_start._source_intent', return_value='owned')):
                kwargs = dict(model_runner=lambda _:self.fail('legacy model'), retrieval_model_runner=model)
                authority = dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=3)
                option = valid_option(option_id='adaptive-test')
                for invalid in (dict(config, pause_after_seal=False), dict(config, task_simulation_cap=1),
                                dict(config, scout_fork_limit=2)):
                    blocked = prepare_preplanned_start(paths, option, authority, invalid, **kwargs)
                    self.assertEqual(blocked['status'], 'blocked', blocked)
                    self.assertFalse(calls)
                prepared = prepare_preplanned_start(paths, option, authority, config, **kwargs)
                self.assertEqual(prepared['status'], 'completed', prepared)
                repeated = prepare_preplanned_start(paths, option, authority, config, **kwargs)
                self.assertEqual(repeated['status'], 'completed', repeated)
            self.assertEqual(len(calls), 1)
            self.assertEqual(read_design_task(calls[0])['identity']['policy'], dict(plan_depth=1, initial_hypotheses=1))
            group = initialize_group_runtime(paths, prepared['group'])
            self.assertNotIn('scout_review_version',group)
            self.assertEqual(group['scout_fork_limit'], 4)
            run = paths.run_root / group['lanes'][0]['run_id']
            from wqb.execution_package import load_active_execution_package
            package = load_active_execution_package(run)
            self.assertIsNotNone(package)
            from wqb.console_api import project_group
            projection = project_group(Path(group['group_dir']))
            self.assertFalse(projection['allowed_actions']['start'])
            self.assertTrue(projection['allowed_actions']['stop'])
            self.assertEqual(projection['group']['scout_fork_limit'], 4)
            with self.assertRaisesRegex(ValueError, 'continuation.*not enabled'):
                resume_group(Path(group['group_dir']), group['request_revision'])
            spawn = Mock()
            with self.assertRaisesRegex(ValueError, 'continuation.*not enabled'):
                start_group_workers(paths, group, expected_revision=group['request_revision'], config={}, spawn_runner=spawn)
            spawn.assert_not_called()
            self.assertEqual(read_group(Path(group['group_dir']))['desired_state'], 'paused')

    def _application_button(self, host, command_id, *, task_id=None, option_id=None):
        """Exactly the application's Start command protocol, including durable replay receipt."""
        from types import SimpleNamespace
        from wqb.console_api import project_application, submit_command
        from wqb.console_server import _run_application_command
        state={'option_cards':[host.case.option]}
        server=SimpleNamespace()
        snapshot=project_application(host.paths,state,'fictional-server',1,task_id)
        command=dict(action='start',command_id=command_id,
            expected_revision=snapshot['request_revision'])
        if task_id:
            command['task_id']=task_id
        if option_id:
            command['selected_option_id']=option_id
        def post():
            return submit_command(host.paths,command,state_reader=lambda:state,
                action_runner=lambda request,observed:_run_application_command(server,host.paths,request,observed))
        response=post()
        self.assertEqual(post(),response)
        return response

    def _incremental_console_prepare(self, launch=False, cap=8, lanes=1, depth=4, parent_case=None, token_budget=None, expect_preparation_block=False, lookup_budget=None, initial_retry=False, field_object_wire=False, tool_scope_failure=False, research_conflict=None, reasoning_effort=None, broker_failure=False, seal_sharing=False, root_hint=False, ir_wire=False, documented_strength=False, typed_predicate=False, measurement_fork=False, implementation_width=1):
        """Construct synthetic pre-migration sealed inputs for historical continuity regressions.

        The current normal application entry is covered in test_probe_start; the mock
        below reconstructs only the retired FICTION/OFFLINE Start contract for testing
        persisted usage, recovery, compilation and reservation semantics. It is not
        a test of the current initial workflow, and never uses a real server.
        """
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb import console_start, console_server
        from wqb.console_jobs import create_job, finish_job
        from wqb.research_task_console import start_task, stop_task, project_tasks
        from wqb.research_tasks import read_task, task_paths
        from wqb.research_group import read_group
        from wqb.retrieval_research_planning import query_design_task
        host = PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        config = dict(host.config, independent_tasks_version=1,
            pause_after_seal=True, task_simulation_cap=cap, parallel_workflows=lanes, plan_depth=depth,
            initial_hypotheses=7, live_mcp_version=1, expression_tool_version=1, live_api_enabled=launch,
            scout_implementation_width=implementation_width)
        if token_budget is not None:
            config['planning_token_budget']=token_budget
        if reasoning_effort is not None:
            config['scout_reasoning_effort']=reasoning_effort
        if lookup_budget is not None:
            config['retrieval_max_queries']=lookup_budget
        # Ordinary saved live_api permission, no hidden Scout launch override.
        config['research_policy'] = dict(preplanned_tree_version=1, execution_package_version=1,
            retrieval_design_version=1, direct_knowledge_version=1, live_mcp_version=1)
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config), encoding='utf8')
        answer = dict(summary='One controlled experiment.', designs=[_economic_design()], selection=[], history_selection=[],
            data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(node_id='r', parent_id=None,
                parent_arm_id=None, design_index=0, targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
        if root_hint:
            from wqb.cli import simulation_identity_hash
            from wqb.generator import build_settings
            settings=build_settings({**console_start.load_start_config(host.paths),**{k:host.case.scope[k] for k in ('instrument_type','region','delay','universe')}})
            ledger=host.paths.runs_root/'research_groups/simulation_reservations.json'
            ledger.parent.mkdir(parents=True,exist_ok=True)
            ledger.write_text(json.dumps({simulation_identity_hash('rank(signal)',settings):dict(submission_status='sent')}))
        client = Mock()
        def resources(path):
            if path.startswith('/data-fields?'):
                page=_fictional_field_page(path,parent_case,lanes)
                if typed_predicate:
                    for row in page['results']:
                        if (row['dataset']['id'],row['id'])==('new','novel') or typed_predicate!='relative' and (row['dataset']['id'],row['id'])==('d','signal'):row['type']='VECTOR'
                if documented_strength:
                    for row in page['results']:
                        if row['id']=='novel':
                            row['description']='Current value (1-100 percentile rank) for a fictional quality measure; higher scores indicate higher quality'
                return page
            if path=='/operators':
                return [dict(name='rank',definition='rank(x)'),dict(name='ts_delta',definition='ts_delta(x,d)'),dict(name='trade_when',definition='trade_when(x,y,z)'),dict(name='if_else',definition='if_else(condition,x,y)')]+([dict(name='multiply',definition='multiply(x,y)')] if field_object_wire else [])+([dict(name='vec_avg',definition='vec_avg(x)',scope=['REGULAR']),dict(name='abs',definition='abs(x)',scope=['REGULAR'])] if typed_predicate else [])
            self.fail('unexpected fictional resource '+path)
        client.get_json.side_effect=resources
        models, jobs = [], []
        import subprocess
        from wqb import codex_ai_worker
        from wqb.retrieval_research_planning import read_design_task
        from tests.test_model_schema_transport import scout_wire_answer
        def scoped_inventory(argv, **kwargs):
            if tool_scope_failure:
                raise OSError('fictional local CLI metadata unavailable')
            return fixture_cli_inventory(argv,**kwargs)
        def model_transport(argv,*args):
            if '--output-last-message' not in argv:
                # Exercise the worker's actual exit contract, including failures.
                with patch.object(codex_ai_worker.sys,'argv',['worker',argv[-2],argv[-1]]):
                    code=codex_ai_worker.main()
                return subprocess.CompletedProcess(argv,code,'','worker error' if code else '')
            self.assertIn('model_reasoning_effort='+ (reasoning_effort or 'low'),argv)
            directory=Path(argv[argv.index('-C')+1])
            index=int(directory.name.rsplit('-',1)[1])
            already_called=directory in models
            brief=read_design_task(directory)['brief']
            models.append(directory)
            self.assertEqual((brief['plan_depth'],brief['max_width'],brief['scout_fork_limit']),(1,1,depth))
            from wqb.compact_tree import scout_wire_schema
            from wqb.full_semantic_model_worker import strict_worker_schema
            actual_schema=json.loads(Path(argv[argv.index('--output-schema')+1]).read_text())
            self.assertEqual(actual_schema,strict_worker_schema(scout_wire_schema(brief['output_schema'],incremental=False)))
            self.assertNotIn('tree',actual_schema['properties'])
            self.assertIn('--disable',argv)
            self.assertIn('plugins',argv)
            self.assertIn('apps',argv)
            self.assertIn('mcp_servers.unrelated_fixture.enabled=false',argv)
            from copy import deepcopy
            planned=deepcopy(answer)
            if lookup_budget==3:
                facts=json.loads(argv[-1].split('Task facts:\n',1)[1])
                self.assertEqual(facts['remaining_model_lookups'],0)
                self.assertIn('mcp_servers.brain_research.enabled=false',argv)
                self.assertIn('mcp_servers.brain_research.required=false',argv)
            if root_hint:
                facts=json.loads(argv[-1].split('Task facts:\n',1)[1])
                self.assertIn('rank(signal)',facts['avoid_exact_initial_arms'])
                self.assertIn(['noise','noise1','MATRIX',''],facts['fields'])
                planned['designs'][0]=_economic_design('noise1','noise')
            if index==1:
                from tests.test_expression_tools import call,field,literal
                planned['designs'][0]=_economic_design('other','e')
            wire=scout_wire_answer(brief['output_schema'],planned)
            if ir_wire:
                role=['role','a']
                ir=dict(roles=dict(a=dict(meaning='Fictional observed signal',proxies=[['d','signal'],['noise','noise1']] if root_hint else [['d','signal']],projection='level')),
                    base=['peer_level',role],treatment=['hold_until',['above',role,['grid',0,1]],['parent'],['below',role,-1]])
                from tests.scout_graph_fixtures import graph_from_ir
                wire.update(graph=graph_from_ir(ir),repair_recipe='{}')
                wire['hypothesis']['expected_return_a_vs_b']='conditional'
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
            if documented_strength:
                ir=dict(roles=dict(a=dict(meaning='Fictional signal',proxies=[['d','signal']],projection='level'),
                    b=dict(meaning='Fictional quality score',proxies=[['noise','noise1'],['new','novel']],projection='level')),
                    base=['role','a'],treatment=['increase',['parent'],['role','b'],0.1])
                from tests.scout_graph_fixtures import graph_from_ir
                wire.update(graph=graph_from_ir(ir),repair_recipe='{}')
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
            if typed_predicate:
                from tests.scout_graph_fixtures import graph_from_ir
                ir=dict(roles=dict(a=dict(meaning='Fictional score',proxies=[['d','signal']],projection='mean'),
                    b=dict(meaning='Fictional signed condition',proxies=[['new','novel']],projection='level')),
                    base=['role','a'],treatment=['when',['is_positive',['role','b']],
                        ['attenuate',['parent'],['magnitude',['role','b']],['scale','moderate']],['parent']])
                if typed_predicate=='relative':
                    ir['roles']['a']['projection']='level'
                    ir['base']=['peer_level',['role','a']]
                    ir['treatment']=['when',['peer_high',['role','b']],['parent'],0]
                wire['graph']=graph_from_ir(ir)
                wire['hypothesis']['expected_return_a_vs_b']='conditional' if typed_predicate=='relative' else 'weaker_signal'
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
            if measurement_fork:
                from tests.test_model_schema_transport import fictional_scout_hypothesis
                from tests.scout_graph_fixtures import graph_from_ir
                ir=dict(roles=dict(a=dict(meaning='Fictional level',proxies=[['d','signal']],projection='level')),
                        base=['peer_level',['role','a']],treatment=['change',['role','a'],5])
                wire['graph']=graph_from_ir(ir)
                wire['hypothesis']=fictional_scout_hypothesis(
                    'Change of the observed variable measures revisions instead of its absolute level.')
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
                self.assertEqual(preview['scout_expansion']['kind'],'new_economic_measurement')
            if field_object_wire:
                left={'$':'d','field':'signal'}; right={'$':'new','field':'novel'}
                from tests.scout_graph_fixtures import graph_from_asts
                from wqb.compact_tree import _node
                wire.update(graph=graph_from_asts(_node(left,[]),_node(['multiply',left,right],[])),repair_recipe='{}')
            if research_conflict in ('sent','unknown') and not already_called:
                from wqb.cli import simulation_identity_hash
                from wqb.generator import build_settings
                settings=build_settings(read_design_task(directory)['identity']['config'])
                digest=simulation_identity_hash('rank(signal)',settings)
                ledger=host.paths.runs_root/'research_groups/simulation_reservations.json'
                ledger.parent.mkdir(parents=True,exist_ok=True)
                ledger.write_text(json.dumps({digest:dict(submission_status=research_conflict)}))
            if research_conflict=='economic':
                # Keep only the baseline and cosmetic wrap, not the prior contrast.
                from tests.scout_graph_fixtures import graph_from_asts
                root=planned['designs'][0]['baseline'];wire['graph']=graph_from_asts(root,dict(kind='call',operator='rank',args=[root],kwargs={}))
            if initial_retry and not already_called:
                wire['graph']['roles'][0]['proxies'][0]['field']='invented_field'
            if initial_retry and already_called:
                self.assertIn('Correct only technical expression errors',argv[-1])
                self.assertIn('invented_field',argv[-1])
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire))
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',
                usage=dict(input_tokens=200,cached_input_tokens=50,output_tokens=40))),'')
        def background(scoped, form, action):
            job=create_job(scoped.job_root,action,['fictional-preparation'],scoped.workflow_root)
            request=console_start.register_start(scoped,form,job.job_id)
            jobs.append((scoped,form,job,request))
            return job
        from wqb import research_tool_service
        original_broker_write=research_tool_service._write
        def write_with_failure(path,row):
            if (broker_failure and path.name=='progress.json' and row.get('stage')=='planning'
                    and row.get('operation')=='skill'):
                raise PermissionError('fictional persistent progress lock')
            return original_broker_write(path,row)
        import os
        original_replace=os.replace
        seal_attempts=[]
        def replace_with_sharing(source,target):
            if (seal_sharing and Path(target).name=='task.json' and
                    Path(target).parent.name=='retrieval_research_planning' and
                    json.loads(Path(source).read_bytes()).get('status')=='completed'):
                seal_attempts.append(Path(source))
                if len(seal_attempts)==1:
                    error=PermissionError('fictional Windows reader on completed task')
                    error.winerror=5
                    raise error
            return original_replace(source,target)
        self.assertEqual(host.case.scope['region'],'FICTION')
        self.assertEqual(host.case.scope['universe'],'OFFLINE')
        with (patch.object(console_start,'_configure_live_probe',return_value=None),
              patch('wqb.preplanned_start._require_probe_first',return_value=None),
              patch('wqb.runtime_control.os.replace',side_effect=replace_with_sharing),
              patch.object(research_tool_service,'_write',side_effect=write_with_failure),
              patch.object(console_server,'_run_console_action_unlocked',side_effect=background),
              patch('wqb.client.WQBClient',return_value=client),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=partial(
                  codex_ai_worker.scoped_research_mcp, runner=scoped_inventory)),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex'),
              patch('wqb.initial_model_worker.create_initial_model_runner',side_effect=AssertionError('legacy model')),
              patch('wqb.research_group_driver.start_group_workers',side_effect=AssertionError('preview worker launch')) as launcher,
              patch.object(console_server,'_record_async_console_job_context')):
            accepted=self._application_button(host,'incremental-preview',
                option_id=host.case.option['option_id'])
            self.assertEqual(accepted['status'],'accepted',accepted)
            self.assertEqual(len(jobs),1)
            scoped,form,job,request=jobs[0]
            result=console_start.execute_start(scoped,form,request['request_id'])
            if expect_preparation_block:
                self.assertFalse(result['passed'],result)
                self.assertEqual(len(models),0 if tool_scope_failure or broker_failure else 1)
                launcher.assert_not_called()
                if tool_scope_failure or broker_failure:
                    from wqb.model_preflight import verified_preflight
                    receipt,=scoped.runs_root.rglob('planning_token_usage.json')
                    proof=verified_preflight(receipt.with_name('input.json'))
                    self.assertIsNotNone(proof)
                    self.assertEqual(proof['reason'],'local_tool_broker_failed' if broker_failure else 'codex_tool_isolation_failed')
                    if broker_failure:
                        from wqb.research_task_report import _checkpoint_model_costs
                        costs=_checkpoint_model_costs([receipt.with_name('input.json')],[receipt])
                        self.assertEqual(costs['confirmed_no_dispatch'],1)
                        self.assertEqual(costs['missing_or_unbound_checkpoint_receipts'],0)
                        self.assertEqual(costs['measured_attempts'],0)
                        self.assertEqual(costs['no_dispatch_reasons'],{'local_tool_broker_failed':1})
                return
            self.assertTrue(result['passed'],result)
            if seal_sharing:
                self.assertEqual(len(seal_attempts),2)
                self.assertEqual(seal_attempts[0],seal_attempts[1])
            Path(job.stdout_path).write_text(json.dumps(result),encoding='utf8')
            completed=finish_job(job,'completed',exit_code=0)
            from wqb.research_task_console import refresh_task
            # Reader may win the race between worker completion and callback.
            self.assertEqual(refresh_task(host.paths,accepted['task_id'])['status'],'prepared')
            console_server._complete_start_job(scoped,completed)
            console_server._complete_start_job(scoped,completed)
            task=read_task(host.paths.runs_root,accepted['task_id'])
            self.assertEqual(task['status'],'prepared')
            self.assertEqual(len(models),lanes+int(initial_retry))
            group=read_group(Path(task['group_dir']))
            self.assertEqual(group['desired_state'],'paused')
            frozen=console_start.read_start_request(scoped.runs_root)
            self.assertEqual(frozen['group_dispatch']['status'],'prepared')
            if reasoning_effort is not None:
                self.assertEqual(frozen['preplanned_config']['scout_reasoning_effort'],reasoning_effort)
                for receipt in scoped.runs_root.rglob('planning_token_usage.json'):
                    self.assertEqual(json.loads(receipt.read_text())['requested_reasoning'],reasoning_effort)
            projection=project_tasks(host.paths,{},'fictional-server',1,task['task_id'])
            self.assertEqual(projection['start_mode'],'resume')
            self.assertEqual(projection['allowed_actions']['start'],launch)
            if launch:
                self.assertEqual(frozen['preplanned_config']['scout_launch'],True)
                self.assertEqual(group['scout_launch'],True)
                preparation=next(scoped.runs_root.glob('start_preflight/preplanned/*/preparation.json'))
                self.assertEqual(json.loads(preparation.read_text())['identity']['scout_launch'],True)
                return host, scoped, task, group, client, models
            self.assertNotIn('scout_launch',group)
            # Editing defaults after preparation cannot upgrade the old preview.
            (host.paths.workflow_root/'configs/workflow_local.json').write_text(
                json.dumps(dict(config,live_api_enabled=True)),encoding='utf8')
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            self.assertEqual(stop_task(host.paths,task['task_id'])['message'],'stopped')
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            launcher.assert_not_called()
        self.assertEqual(len(models),1)
        self.assertFalse((Path(task['group_dir'])/'worker_start.json').exists())

    def test_compat_second_initial_lane_not_planned_if_first_overshoots_shared_budget(self):
        self._incremental_console_prepare(launch=True,lanes=2,token_budget=200,expect_preparation_block=True)

    def test_compat_incremental_independent_console_start_prepares_but_cannot_launch_preview(self):
        self._incremental_console_prepare()

    def test_normal_live_start_refuses_external_research_inputs_before_planning(self):
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        host=PreplannedConsoleStartTests();host.setUp();self.addCleanup(host.doCleanups)
        config=dict(host.config,independent_tasks_version=1,live_api_enabled=True,live_mcp_version=1,
                    expression_tool_version=1,task_simulation_cap=4,research_policy=dict(preplanned_tree_version=1,
                    execution_package_version=1,retrieval_design_version=1,live_mcp_version=1))
        file=host.paths.workflow_root/'configs/workflow_local.json'
        for key,value in [('planning_hypothesis','not generated by the model'),
                          ('planning_contrast',{}),('planning_required_fields',{}),('planning_field_focus',['d','signal'])]:
            with self.subTest(key=key):
                file.write_text(json.dumps(dict(config,**{key:value})))
                with self.assertRaisesRegex(ValueError,'Autonomous.*model'):
                    load_start_config(host.paths)

    def test_compat_initial_technical_failure_is_corrected_by_the_same_model_within_budget(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True,initial_retry=True)
        self.assertEqual(len(models),2)
        self.assertEqual(models[0],models[1])
        from wqb.scout_token_budget import inspect_budget
        self.assertEqual(inspect_budget(scoped.runs_root,16000,1),dict(limit=16000,used_tokens=480,reason=None))

    def test_compat_research_conflicts_do_not_spend_a_second_model_call_as_technical_repair(self):
        for conflict in ('sent','unknown','economic'):
            with self.subTest(conflict=conflict):
                self._incremental_console_prepare(launch=True,research_conflict=conflict,
                    token_budget=16000,expect_preparation_block=True)

    def test_compat_initial_technical_failure_does_not_bypass_token_budget(self):
        self._incremental_console_prepare(launch=True,initial_retry=True,token_budget=300,expect_preparation_block=True)

    def test_compat_normal_start_seals_only_after_model_receipt(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True)
        self.assertEqual(len(models),1)
        from wqb.scout_token_budget import inspect_budget
        self.assertEqual(inspect_budget(scoped.runs_root,16000,1),dict(limit=16000,used_tokens=240,reason=None))
        from wqb.scout_field_contract import verified_preregistered_initials
        self.assertEqual(verified_preregistered_initials(scoped.runs_root),[])

    def test_compat_normal_start_seals_after_transient_windows_task_file_lock_without_model_replay(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True,seal_sharing=True,reasoning_effort='medium')
        self.assertEqual(len(models),1)
        from wqb.scout_token_budget import inspect_budget
        self.assertEqual(inspect_budget(scoped.runs_root,16000,1),dict(limit=16000,used_tokens=240,reason=None))

    def test_compat_initial_model_gets_exact_preexisting_root_exclusion_and_can_choose_another_field(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True,parent_case='hidden',root_hint=True)
        self.assertEqual(len(models),1)

    def test_compat_ir_locally_skips_existing_initial_identity_without_second_model_call(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(
            launch=True,parent_case='hidden',root_hint=True,ir_wire=True)
        self.assertEqual(len(models),1)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        node,=tree['tree']['nodes']
        self.assertEqual(node['expected']['baseline']['expression'],'rank(noise1)')
        self.assertIn('trade_when(noise1 > 0',node['expected']['treatment']['expression'])

    def test_compat_normal_start_seals_shared_control_multiple_implementations(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(
            launch=True,depth=3,cap=10,parent_case="hidden",root_hint=True,ir_wire=True,implementation_width=3)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        nodes=tree['tree']['nodes']
        self.assertEqual(len(models),1)
        self.assertGreaterEqual(len(nodes),2)
        self.assertEqual(len({n['expected']['baseline']['simulation_identity'] for n in nodes}),1)
        self.assertEqual(len(tree['tree']['simulation_identities']),len(nodes)+1)

    def test_compat_normal_ir_documented_nonnegative_strength_is_not_rewritten_or_guessed(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(
            launch=True,parent_case='field_object_fixture',documented_strength=True)
        self.assertEqual(len(models),1)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        node,=tree['tree']['nodes']
        self.assertEqual(node['expected']['baseline']['expression'],'signal')
        self.assertEqual(node['expected']['treatment']['expression'],'signal + 0.1 * novel')

    def test_compat_normal_typed_positive_predicate_vector_roles_forms_one_pair(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(
            launch=True,parent_case='field_object_fixture',typed_predicate=True)
        self.assertEqual(len(models),1)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        node,=tree['tree']['nodes']
        self.assertEqual(node['expected']['baseline']['expression'],'vec_avg(signal)')
        self.assertIn('if_else(vec_avg(novel) > 0',node['expected']['treatment']['expression'])
        self.assertIn('abs(vec_avg(novel))',node['expected']['treatment']['expression'])

    def test_compat_normal_relative_predicate_handles_matrix_base_and_vector_proxy(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(
            launch=True,parent_case='field_object_fixture',typed_predicate='relative')
        self.assertEqual(len(models),1)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        node,=tree['tree']['nodes']
        self.assertEqual(node['expected']['baseline']['expression'],'rank(signal)')
        self.assertEqual(node['expected']['treatment']['expression'],'if_else(rank(vec_avg(novel)) > 0.75, rank(signal), 0)')

    def test_compat_normal_same_field_measurement_fork_seals_without_new_field(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True,measurement_fork=True)
        self.assertEqual(len(models),1)
        from wqb.research_tree import _load
        run=scoped.runs_root/group['lanes'][0]['run_id']
        tree,_=_load(run)
        node,=tree['tree']['nodes']
        self.assertEqual(node['expected']['baseline']['expression'],'rank(signal)')
        self.assertEqual(node['expected']['treatment']['expression'],'ts_delta(signal, 5)')

    def test_compat_normal_start_accepts_exact_graph_field_pairs_in_one_model_response(self):
        host,scoped,task,group,_,models=self._incremental_console_prepare(launch=True,
            parent_case='field_object_fixture',field_object_wire=True)
        self.assertEqual(len(models),1)
        from wqb.scout_token_budget import inspect_budget
        self.assertEqual(inspect_budget(scoped.runs_root,16000,1),dict(limit=16000,used_tokens=240,reason=None))
        receipt,=scoped.runs_root.rglob('planning_token_usage.json')
        scope=json.loads(receipt.read_text())['research_tool_scope']
        self.assertEqual(scope,dict(configured_servers=2,disabled_unrelated_servers=1,brain_research_enabled=True))

    def test_compat_unverified_tool_scope_never_dispatches_a_model(self):
        self._incremental_console_prepare(launch=True,tool_scope_failure=True,expect_preparation_block=True)

    def test_compat_persistent_broker_progress_failure_is_confirmed_pre_model_no_dispatch(self):
        self._incremental_console_prepare(launch=True,broker_failure=True,expect_preparation_block=True)


    def test_compat_zero_remaining_lookup_disables_only_per_process_brain_server(self):
        self._incremental_console_prepare(launch=True,lookup_budget=3)

    def test_compat_incremental_launch_opt_in_is_frozen_in_new_independent_start(self):
        self._incremental_console_prepare(launch=True)

    def test_incremental_launch_config_rejects_noninteger_or_missing_prerequisites(self):
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        host=PreplannedConsoleStartTests()
        host.setUp()
        self.addCleanup(host.doCleanups)
        path=host.paths.workflow_root/'configs/workflow_local.json'
        original=dict(host.config,scout_launch=True, independent_tasks_version=1,
            pause_after_seal=True, task_simulation_cap=8, live_mcp_version=1, expression_tool_version=1,
            research_policy=dict(preplanned_tree_version=1,execution_package_version=1,
                retrieval_design_version=1,live_mcp_version=1))
        for change in (dict(scout_launch=1),dict(scout_launch=False),
                       dict(independent_tasks_version=0),dict(research_policy={})):
            path.write_text(json.dumps(dict(original,**change)),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'Scout launch|pause_after_seal|independent tasks'):
                load_start_config(host.paths)

    def _incremental_console_dispatch(self, cap=8, lanes=1, depth=4, parent_case=None, token_budget=None, reasoning_effort=None, field_object_wire=False, ir_wire=False, implementation_width=1):
        from types import SimpleNamespace
        from wqb import console_start, research_group_driver as driver
        from wqb.research_group import read_group, resume_group
        from wqb.research_task_console import start_task
        from wqb.research_tasks import read_task
        from wqb.orchestrator import OrchestratorPaths
        host,scoped,task,group,client,models=self._incremental_console_prepare(launch=True,cap=cap,lanes=lanes,depth=depth,parent_case=parent_case,token_budget=token_budget,reasoning_effort=reasoning_effort,field_object_wire=field_object_wire,ir_wire=ir_wire,implementation_width=implementation_width)
        path=Path(group['group_dir'])
        paths=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
        frozen=console_start.read_start_request(scoped.runs_root)
        config=frozen['preplanned_config']
        spawn=Mock(return_value=SimpleNamespace(pid=123456))
        with self.assertRaises(ValueError):
            resume_group(path,group['request_revision'])
        with self.assertRaises(ValueError):
            driver.start_group_workers(paths,path,expected_revision=group['request_revision'],config=config,spawn_runner=spawn)
        spawn.assert_not_called()
        # A changed local default is not a new grant and cannot alter the
        # configuration passed through this original prepared dispatch.
        defaults=host.paths.workflow_root/'configs/workflow_local.json'
        updated=json.loads(defaults.read_text())
        updated['plan_depth']=depth+1
        defaults.write_text(json.dumps(updated),encoding='utf8')
        real=driver.start_group_workers
        def launch(*args,**kwargs):
            return real(*args,**kwargs,spawn_runner=spawn)
        with (patch.object(driver,'start_group_workers',side_effect=launch),
              patch('wqb.research_task_console.watch_task')):
            result=self._application_button(host,'incremental-second-start',task_id=task['task_id'])
            self.assertEqual(result['status'],'accepted',result)
            self.assertEqual(self._application_button(host,'incremental-new-duplicate',task_id=task['task_id'])['status'],'refused')
        self.assertEqual(spawn.call_count,lanes)
        current=read_group(path)
        receipt=console_start.read_start_request(scoped.runs_root)
        self.assertEqual(current['desired_state'],'running')
        self.assertEqual(receipt['group_dispatch']['request_revision'],current['request_revision'])
        self.assertEqual(receipt['group_dispatch']['status'],'acknowledged')
        self.assertEqual(read_task(host.paths.runs_root,task['task_id'])['status'],'running')
        self.assertEqual(len(models),lanes)
        run=scoped.runs_root/current['lanes'][0]['run_id']
        worker=json.loads((run/'runtime/group_worker.json').read_text())
        self.assertEqual(worker['status'],'spawned')
        self.assertEqual(worker['start_revision'],current['request_revision'])
        return host,scoped,task,current,run,worker,client

    def test_compat_incremental_launch_requires_original_second_start_and_dispatches_actual_worker(self):
        self._incremental_console_dispatch()

    def test_compat_completed_lane_waits_for_owned_worker_exit_before_closing_group(self):
        from wqb.research_task_console import refresh_task
        from wqb.research_group import read_group
        from wqb.runtime_control import update_runtime_status
        host,scoped,task,group,run,worker,_=self._incremental_console_dispatch()
        update_runtime_status(run,status='completed',reason='')
        # The execution child has published terminal research but the supervisor
        # still owns it. Closing the task now cancels that owner and overwrites
        # terminal evidence with user_paused, preventing the next economic root.
        mid=refresh_task(host.paths,task['task_id'])
        self.assertEqual(mid['status'],'running')
        self.assertEqual(read_group(Path(group['group_dir']))['desired_state'],'running')
        (run/'runtime/group_worker.json').write_text(json.dumps(dict(worker,status='exited')),encoding='utf-8')
        ended=refresh_task(host.paths,task['task_id'])
        self.assertEqual(ended['status'],'completed_no_candidate')
        self.assertEqual(read_group(Path(group['group_dir']))['desired_state'],'paused')

    def test_compat_application_maintenance_resume_retains_task_and_original_start(self):
        """Fictional supervisor evidence, real app command/registry/verification/launch fences."""
        import subprocess
        from types import SimpleNamespace
        from wqb import research_group_driver as driver
        from wqb.console_api import project_application
        from wqb.console_start import read_start_request
        from wqb.recovery_cases import classify_blocker, ensure_recovery_case, advance_scripted_recovery
        from wqb.maintenance_resolution import approve_repair, verify_and_resolve
        from wqb.runtime_control import update_runtime_status
        from wqb.research_task_console import refresh_task, start_task
        from wqb.research_tasks import read_task
        host,scoped,task,group,run,worker,_=self._incremental_console_dispatch()
        old_job=Path(worker['evidence_dir'])
        exited=dict(worker,status='exited',finished_at='fictional-time')
        (run/'runtime/group_worker.json').write_text(json.dumps(exited))
        (old_job/'job.json').write_text(json.dumps(exited))
        (old_job/'network_supervision.json').write_text(json.dumps(dict(termination_confirmed=True,
            request_outcome='not_submission',reason='',owner_nonce='a'*32,execution_pid=999999)))
        (old_job/'network_owner.json').write_text(json.dumps(dict(run_dir=str(run),job_id=worker['job_id'],
            supervisor_pid=worker['pid'],owner_nonce='a'*32,execution_pid=999999)))
        case=ensure_recovery_case(run,classify_blocker(dict(next_action='no_progress_detected')),'fictional')
        case=advance_scripted_recovery(run,case,{},'fictional')
        update_runtime_status(run,status='blocked',reason='maintenance-blocker',recovery_case=case)
        original=read_start_request(scoped.runs_root)
        with patch.object(driver,'_alive',return_value=False):
            self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'running')
            waiting=project_application(host.paths,{'option_cards':[host.case.option]},'fictional',1,task['task_id'])
            self.assertEqual(waiting['start_mode'],'resume')
            self.assertFalse(waiting['allowed_actions']['start'])
            approval=approve_repair(run,case['case_id'],'human-fictional')
            with patch('wqb.maintenance_resolution.subprocess.run',return_value=subprocess.CompletedProcess(
                    [],0,'','Ran 12 tests in 1s\nOK\n')):
                verify_and_resolve(run,case['case_id'],approval['repair_approval']['approval_id'])
            self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'running')
            view=project_application(host.paths,{'option_cards':[host.case.option]},'fictional',2,task['task_id'])
            self.assertEqual(view['start_mode'],'resume')
            self.assertTrue(view['allowed_actions']['start'])
            with patch('wqb.maintenance_resolution._code_digest',return_value='b'*64):
                self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'running')
                stale=project_application(host.paths,{'option_cards':[host.case.option]},'fictional',2,task['task_id'])
                self.assertEqual(stale['start_mode'],'resume')
                self.assertFalse(stale['allowed_actions']['start'])
            from wqb.research_group import _shared_directory
            ledger=_shared_directory(Path(group['group_dir']))/'simulation_reservations.json'
            ledger.parent.mkdir(parents=True,exist_ok=True)
            ledger.write_text(json.dumps({'f'*64:dict(group_id=group['group_id'],run_id=run.name,submission_status='unknown')}))
            self.assertFalse(project_application(host.paths,{'option_cards':[host.case.option]},'fictional',3,
                task['task_id'])['allowed_actions']['start'])
            ledger.unlink()
            supervision=old_job/'network_supervision.json'
            data=json.loads(supervision.read_text())
            supervision.write_text(json.dumps(dict(data,termination_confirmed=False)))
            self.assertFalse(project_application(host.paths,{'option_cards':[host.case.option]},'fictional',4,
                task['task_id'])['allowed_actions']['start'])
            supervision.write_text(json.dumps(data))
            self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
            # Even a source-valid but different verification receipt that appears
            # after the UI snapshot/command claim cannot authorize a worker.
            from wqb.console_api import submit_command
            from wqb.console_server import _run_application_command
            state={'option_cards':[host.case.option]}
            snapshot=project_application(host.paths,state,'fictional',5,task['task_id'])
            command=dict(action='start',command_id='changed-maintenance-proof',task_id=task['task_id'],
                expected_revision=snapshot['request_revision'])
            proof=run/'runtime/maintenance_verification'/(case['case_id']+'.json')
            saved=proof.read_bytes()
            def changed(request,observed):
                proof.write_text(json.dumps(dict(json.loads(saved),fictional_changed=True)))
                return _run_application_command(SimpleNamespace(),host.paths,request,observed)
            try:
                with patch.object(driver,'start_group_workers',side_effect=AssertionError('stale proof cannot launch')):
                    rejected=submit_command(host.paths,command,state_reader=lambda:state,action_runner=changed)
                self.assertEqual(rejected['status'],'refused',rejected)
            finally:
                proof.write_bytes(saved)
            spawn=Mock(return_value=SimpleNamespace(pid=999998))
            original_launcher=driver.start_group_workers
            def launch(*args,**kwargs):
                return original_launcher(*args,**kwargs,spawn_runner=spawn)
            with patch.object(driver,'start_group_workers',side_effect=launch),patch('wqb.research_task_console.watch_task'):
                reply=self._application_button(host,'normal-maintenance-resume',task_id=task['task_id'])
                self.assertEqual(reply['status'],'accepted',reply)
                self.assertEqual(spawn.call_count,1)
                latest=json.loads((run/'runtime/group_worker.json').read_text())
                self.assertNotEqual(latest['job_id'],worker['job_id'])
                self.assertEqual(latest['start_revision'],group['request_revision'])
                duplicate=self._application_button(host,'new-duplicate-resume',task_id=task['task_id'])
                self.assertEqual(duplicate['status'],'refused',duplicate)
                self.assertEqual(spawn.call_count,1)
            self.assertEqual(read_start_request(scoped.runs_root),original)
            self.assertEqual(read_task(host.paths.runs_root,task['task_id'])['status'],'running')
            self.assertEqual(json.loads((old_job/'job.json').read_text()),exited)

    def _incremental_normal_driver(self, lanes=1, cap=3, depth=4, unknown_child=False, stop_during_model=False, large_feedback=False, parent_case=None, economic_feedback=False, token_case=None, negative_pair=False, bounded_case=False,theme_case=False,raw_feedback=False,cost_case=False,invalid_feedback=False,qualified_case=False,reasoning_effort=None,repeat_form=False,scalar_feedback=False,preview_stop=False,slow_feedback=False,ir_wire=False,measurement_feedback=False,implementation_width=1):
        import os, subprocess, time
        started=time.monotonic()
        from contextlib import redirect_stdout
        from urllib.parse import urlsplit
        import requests
        from wqb import cli, codex_ai_worker
        from wqb.client import WQBClient
        from wqb.research_group_driver import run_group_lane
        from wqb.research_tree import _load
        from wqb.research_task_console import refresh_task, stop_task
        from wqb.orchestrator import OrchestratorPaths
        from wqb.daily_simulation_budget import read_daily_budget
        from wqb.retrieval_research_planning import read_design_task
        from tests.test_expression_tools import call, field, literal
        from tests.test_model_schema_transport import scout_wire_answer
        from tests.test_preplanned_research_acceptance import OfflineResearchTransport
        if repeat_form:
            self.assertEqual((lanes,cap,depth),(1,3,2))
            parent_case='hidden'
        host,scoped,task,group,run,worker,resources=self._incremental_console_dispatch(cap=cap,lanes=lanes,depth=depth,parent_case=parent_case,token_budget=200 if token_case=="overshoot" else 300 if token_case=="late" else 500 if token_case=="shared" else None,reasoning_effort=reasoning_effort,field_object_wire=repeat_form,ir_wire=ir_wire,implementation_width=implementation_width)
        runs=[scoped.runs_root/lane['run_id'] for lane in group['lanes']]
        if token_case == 'missing':
            receipt,=scoped.runs_root.glob('start_preflight/preplanned/*/retrieval/lane-0/stages/ai/ai_checkpoint_runs/*/*/planning_token_usage.json')
            receipt.unlink()
        metrics={}
        expected={}
        for index,member in enumerate(runs):
            tree,snapshot=_load(member)
            node=next(node for node in tree['tree']['nodes'] if node['node_id']=='r')
            baseline,treatment=(node['expected'][key] for key in ('baseline','treatment'))
            period=baseline['period']
            name,dataset=('signal','d') if index==0 else ('other','e')
            child_expression=(f"ts_delta({treatment['expression']}, 5)" if measurement_feedback else f"add({treatment['expression']}, novel)" if parent_case else _decision_expression(treatment['expression'],name))
            expected[member]=(baseline,treatment,name,dataset)
            metrics.update({baseline['simulation_identity']:dict(sharpe=.2,fitness=.1,turnover=.2,returns=.01),
                treatment['simulation_identity']:dict(sharpe=.3,fitness=.2,turnover=.2,returns=.02),
                cli.simulation_identity_hash(child_expression,baseline['settings']):dict(sharpe=.4,fitness=.3,turnover=.2,returns=.03)})
            if implementation_width>1:
                for j,sibling in enumerate(tree['tree']['nodes']):
                    if sibling['node_id']=='r':continue
                    metrics[sibling['expected']['treatment']['simulation_identity']]=dict(sharpe=.5+j*.1,fitness=.4+j*.1,turnover=.2,returns=.04)
        if repeat_form:
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[treatment['simulation_identity']].update(sharpe=-.3,fitness=-.1,returns=-.01)
            metrics[cli.simulation_identity_hash('multiply(signal, signal_alt)',baseline['settings'])]=dict(
                sharpe=.5,fitness=.4,turnover=.2,returns=.04)
        if qualified_case:
            self.assertEqual((lanes,cap,depth),(1,2,1))
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[treatment['simulation_identity']].update(sharpe=1.8,fitness=1.2,turnover=.2,returns=.12)
        if cost_case:
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[baseline['simulation_identity']].update(sharpe=1.9,fitness=.82,returns=.15,turnover=.82,after_cost=.2)
            metrics[treatment['simulation_identity']].update(sharpe=1.85,fitness=.8,returns=.14,turnover=.84,after_cost=-.1)
            for decay in (1,2,3,4,5,8,10,16,22,32):
                if decay!=baseline['settings']['decay']:
                    metrics[cli.simulation_identity_hash(baseline['expression'],dict(baseline['settings'],decay=decay))]=dict(
                        sharpe=1.75,fitness=.98,turnover=.62,returns=.16,after_cost=.6)
        if theme_case:
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[baseline['simulation_identity']].update(sharpe=1.15,fitness=.58,returns=.1001,turnover=.3966)
            metrics[treatment['simulation_identity']].update(sharpe=1.10,fitness=.54,returns=.0958,turnover=.4035)
        if negative_pair:
            self.assertEqual(lanes,1)
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[baseline['simulation_identity']].update(sharpe=-1.,fitness=-.53,returns=-.0721,turnover=.2563)
            metrics[treatment['simulation_identity']].update(sharpe=-1.71,fitness=-.75,returns=-.1149,turnover=.5942)
            metrics[cli.simulation_identity_hash(_decision_expression(baseline['expression'],name),baseline['settings'])]=dict(
                sharpe=.4,fitness=.3,turnover=.2,returns=.03)
        if economic_feedback:
            self.assertEqual((lanes,cap,depth),(1,4,3))
            baseline,treatment,name,dataset=expected[runs[0]]
            # First extension fails; retain actual incumbent, not the failed branch.
            metrics[cli.simulation_identity_hash(_decision_expression(treatment['expression'],name),baseline['settings'])].update(
                sharpe=.05,fitness=.01,returns=.001)
            metrics[cli.simulation_identity_hash(f"add({treatment['expression']}, novel)",baseline['settings'])]=dict(
                sharpe=.5,fitness=.4,turnover=.2,returns=.04)
        if large_feedback:
            self.assertEqual(lanes,1)
            self.assertEqual(cap,4)
            for row in metrics.values():
                row.update(drawdown=.03,margin=.004,fictional_audit='raw-only-'+'x'*3500)
            baseline,treatment,name,dataset=expected[runs[0]]
            metrics[cli.simulation_identity_hash(_decision_expression(_decision_expression(treatment['expression'],name),name,third=True),baseline['settings'])]=dict(
                sharpe=.5,fitness=.4,turnover=.2,returns=.04,drawdown=.02,
                margin=.005,fictional_audit='raw-only-'+'y'*3500)
        transport=OfflineResearchTransport(metrics)
        original=transport.request
        errors=[]
        fake_http=[]
        field_paths=[]
        unknown_posts=[]
        delayed_child=[]
        def wait_feedback(seconds):
            from wqb.runtime_control import DEADLINE_ENV
            import time
            self.assertEqual(seconds,180)
            self.assertGreater(float(os.environ[DEADLINE_ENV])-time.monotonic(),seconds)
        def request(method,url,**kwargs):
            path=urlsplit(url).path
            fake_http.append((method,path))
            try:
                if path=='/authentication' and method=='POST':
                    response=requests.Response();response.status_code=201;response._content=b'{}'
                    return response
                if path=='/data-fields' and method=='GET':
                    response=requests.Response();response.status_code=200
                    field_paths.append(url)
                    response._content=json.dumps(_fictional_field_page(url,parent_case or ('hidden' if economic_feedback else None),lanes,continuation=True)).encode()
                    return response
                if path=='/operators' and method=='GET':
                    response=requests.Response();response.status_code=200
                    response._content=json.dumps([dict(name='rank',definition='rank(x)'),dict(name='ts_delta',definition='ts_delta(x,d)'),dict(name='trade_when',definition='trade_when(x,y,z)'),dict(name='if_else',definition='if_else(condition,x,y)'),dict(name='ts_mean',definition='ts_mean(x,d)'),dict(name='ts_std',definition='ts_std(x,d)')]+([dict(name='add',definition='add(x,y)')] if parent_case or economic_feedback else [])+([dict(name='multiply',definition='multiply(x,y)')] if repeat_form else [])).encode()
                    return response
                if path.startswith('/alphas/') and method=='GET' and not path.endswith('/check'):
                    details=transport.details[path.split('/')[2]]
                    details['is'].update(startDate=period['start'],endDate=period['end'])
                    if cost_case:
                        m=details['is']; m['checks']=[
                            dict(name='LOW_SHARPE',result='PASS',value=m['sharpe'],limit=1.58),
                            dict(name='LOW_FITNESS',result='FAIL',value=m['fitness'],limit=1.),
                            dict(name='HIGH_TURNOVER',result='FAIL' if m['turnover']>.7 else 'PASS',value=m['turnover'],limit=.7),
                            dict(name='HT_AFTER_COST_SHARPE',result='WARNING',value=m['after_cost'],limit=1.),
                            *[dict(name=name,result='PENDING') for name in ('SELF_CORRELATION','PROD_CORRELATION','DATA_DIVERSITY','REGULAR_SUBMISSION')]]
                    if theme_case:
                        details['is']['checks']=[
                            dict(name='LOW_SHARPE',result='WARNING',value=details['is']['sharpe'],limit=1.58),
                            dict(name='LOW_FITNESS',result='WARNING',value=details['is']['fitness'],limit=1.),
                            dict(name='LOW_2Y_SHARPE',result='WARNING',value=1.46,limit=1.58),
                            dict(name='MATCHES_THEMES',result='WARNING'),
                            dict(name='MATCHES_THEMES',result='PENDING'),
                            *[dict(name=name,result='PENDING') for name in ('SELF_CORRELATION','PROD_CORRELATION','POWER_POOL_CORRELATION','DATA_DIVERSITY','REGULAR_SUBMISSION')]]
                if unknown_child and path=='/simulations' and method=='POST' and len(transport.posted)==2:
                    unknown_posts.append(kwargs['json'])
                    raise requests.Timeout('fictional lost response')
                response=original(method,url,**kwargs)
                if (slow_feedback and method=='GET' and path in transport.progress
                        and len(transport.posted)==3 and not delayed_child):
                    delayed_child.append(path)
                    response.headers['Retry-After']='180'
                    response._content=json.dumps(dict(status='RUNNING')).encode()
                if qualified_case and method=='GET' and path.endswith('/check'):
                    response._content=json.dumps({'is':{'checks':[dict(name=name,result='PASS')
                        for name in ('SELF_CORRELATION','PROD_CORRELATION')]}}).encode()
                return response
            except Exception as exc:
                errors.append(type(exc).__name__+': '+str(exc))
                raise
        transport.session.request.side_effect=request
        transport.session.post.side_effect=lambda url,**kwargs:request('POST',url,**kwargs)
        def client(*args,**kwargs):
            value=WQBClient(*args,session=transport.session,**kwargs)
            value.authenticated=True
            return value
        model_calls=[]
        feedback_sizes=[]
        measured_transform=[]
        def model_transport(argv,*args):
            if '--output-last-message' not in argv:
                # Exercise the worker's actual exit contract, including failures.
                with patch.object(codex_ai_worker.sys,'argv',['worker',argv[-2],argv[-1]]):
                    code=codex_ai_worker.main()
                return subprocess.CompletedProcess(argv,code,'','worker error' if code else '')
            self.assertIn('model_reasoning_effort='+(reasoning_effort or 'low'),argv)
            round_index=2+len(list((run/'scout_rounds').glob('round-*/checked.json')))
            directory=run/f'scout_rounds/round-{round_index}'
            claim=json.loads((directory/'claim.json').read_text())
            parent=claim['parent']['row']['expression']
            self.assertIn(parent,argv[-1])
            baseline,treatment,name,dataset=expected[run]
            self.assertIn(baseline['simulation_identity'],transport.posted)
            self.assertIn(treatment['simulation_identity'],transport.posted)
            model_calls.append(parent)
            from wqb.expression_tools import expression_ast
            base=expression_ast(parent,dict(field_rows=[dict(dataset_id=d,field_id=f) for d,f,_ in claim['parent']['fields']]))
            if large_feedback:
                self.assertEqual(parent,treatment['expression'] if round_index==2 else _decision_expression(treatment['expression'],name))
                feedback=claim['feedback']
                self.assertNotIn('version',feedback)
                self.assertEqual(feedback['parent']['fields'],[[dataset,name,'MATRIX']])
                self.assertEqual(feedback['parent']['expression'],parent)
                self.assertEqual(feedback['parent']['metrics']['drawdown'],.03)
                self.assertEqual(feedback['parent']['failed'],['LOW_FITNESS','LOW_SHARPE'])
                self.assertEqual(feedback['previous_outcome'],'accepted')
                self.assertEqual(len(feedback['attempts']),round_index)
                self.assertEqual([a['identity'] for a in feedback['attempts']],transport.posted)
                self.assertAlmostEqual(feedback['metric_changes']['fitness']['delta'],.1)
                self.assertNotIn('raw-only-',argv[-1])
                self.assertIn(parent,argv[-1])
                self.assertEqual(claim['parent']['row']['metrics']['fictional_audit'],'raw-only-'+'x'*3500)
                from wqb.scout_rounds import _history
                raw=_history(run,round_index)
                feedback_sizes.append(dict(raw=len(json.dumps(raw,allow_nan=False).encode()),
                    compact=len(json.dumps(feedback,allow_nan=False).encode()),
                    full_parent=len(json.dumps(claim['parent']['row']['metrics'],allow_nan=False).encode()),
                    prompt=len(argv[-1].encode())))
            if economic_feedback:
                from tests.test_model_schema_transport import rendered_fictional_hypothesis
                feedback=claim['feedback']
                self.assertNotIn('version',feedback)
                facts=json.loads(argv[-1].split('Task facts:\n',1)[1])
                self.assertEqual(facts['objective']['scout_review'],feedback)
                self.assertIn('not proof of economic causation',argv[-1])
                self.assertEqual(parent,treatment['expression'])
                origin=feedback['hypothesis_context']['parent_origin']
                self.assertEqual(origin['round'],1)
                self.assertEqual(origin['parent_arm'],'treatment')
                self.assertEqual(origin['treatment_identity'],treatment['simulation_identity'])
                latest=feedback['hypothesis_context']['latest_fork']
                self.assertEqual(latest['hypothesis_status'],'proposed_unverified')
                if round_index==2:
                    self.assertEqual(latest['hypothesis'],rendered_fictional_hypothesis(design()['hypothesis']))
                    self.assertEqual(latest['baseline_identity'],baseline['simulation_identity'])
                    self.assertEqual(latest['outcome'],'accepted')
                else:
                    self.assertEqual(origin['hypothesis'],rendered_fictional_hypothesis(design()['hypothesis']))
                    self.assertEqual(latest['hypothesis'],rendered_fictional_hypothesis('Does a distinct state filter isolate transient pressure?'))
                    self.assertEqual(latest['round'],2)
                    self.assertEqual(latest['outcome'],'rejected')
                    self.assertEqual(latest['baseline_identity'],treatment['simulation_identity'])
                    self.assertEqual(latest['treatment_identity'],transport.posted[-1])
                    self.assertLess(feedback['metric_changes']['fitness']['delta'],0)
                    from wqb.scout_rounds import _history, _verify_feedback
                    from wqb.research_group import _digest
                    from copy import deepcopy
                    forks=[]
                    actual=_history(run,round_index,hypothesis_forks=forks)
                    changed=deepcopy(claim)
                    changed['feedback']['hypothesis_context']['parent_origin']['hypothesis']='invented'
                    changed['feedback_sha256']=_digest(changed['feedback'])
                    with self.assertRaisesRegex(ValueError,'differs from verified history'):
                        _verify_feedback(changed,actual,round_index,depth,forks)
                    # The independently validated prior task seal also binds the actual pair rationale.
                    previous=run/'scout_rounds/round-2/runtime/retrieval_research_planning/task.json'
                    original_task=previous.read_bytes()
                    altered=json.loads(original_task)
                    pairs=altered['result']['review_resources']['compiled_pairs']
                    for pair in pairs.values():
                        for arm in pair['experiment']['arms']:
                            arm['rationale']='changed historical contrast'
                    altered['state_sha256']=_digest({k:v for k,v in altered.items() if k!='state_sha256'})
                    try:
                        previous.write_text(json.dumps(altered))
                        with self.assertRaises(ValueError):
                            _history(run,round_index)
                    finally:
                        previous.write_bytes(original_task)
            proposed=dict(summary='Test a distinct condition after measured result.',selection=[],history_selection=[],data_characteristics=[],
                designs=[dict(design_version=4,hypothesis='Does a distinct state filter isolate transient pressure?',baseline=base,
                    treatment=_decision_extension(base,name,dataset,third=large_feedback and round_index==3),repair_recipe={})],
                tree=dict(roots=['r'],nodes=[dict(node_id='r',parent_id=None,parent_arm_id=None,design_index=0,
                    targets=dict(baseline=[],treatment=[]),fallback=[],reverse={})]))
            schema=read_design_task(directory)['brief']['output_schema']
            if economic_feedback and round_index==3:
                # The second review must use the next counted page observed by
                # the first review, not repeatedly show the initial prefix.
                facts=json.loads(argv[-1].split('Task facts:\n',1)[1])
                self.assertEqual(facts['resource_allocation']['pages']['fields']['offset'],24)
                self.assertIn(['d','signal','MATRIX',''],facts['fields'])
                from wqb.retrieval_research_planning import query_design_task
                page=query_design_task(directory,'get_datafields',dict(dataset_id='new',search='novel',limit=1),origin='mcp')
                self.assertEqual([(r['dataset']['id'],r['id']) for r in page['items']],[('new','novel')])
                proposed['designs'][0].update(
                    hypothesis='A distinct factor may offset a transitory effect; competing explanation is noise. Test positive increment; reject on lower fitness.',
                    treatment=call('add',base,field('novel','new')))
            if parent_case:
                self.assertIn(parent_case,('hidden',),'Missing or changed parent must not start a model')
                facts=json.loads(argv[-1].split('Task facts:\n',1)[1])
                if parent_case=='hidden':
                    self.assertIn(['d','signal','MATRIX',''],facts['fields'])
                else:
                    self.assertNotIn(['d','signal','MATRIX',''],facts['fields'])
                from wqb.retrieval_research_planning import query_design_task
                if repeat_form:
                    self.assertEqual(parent,baseline['expression'])
                    page=query_design_task(directory,'get_datafields',dict(dataset_id='d',search='signal_alt',limit=1),origin='mcp')
                    self.assertEqual([(row['dataset']['id'],row['id']) for row in page['items']],[('d','signal_alt')])
                    proposed['designs'][0]['treatment']=call('multiply',base,field('signal_alt','d'))
                else:
                    page=query_design_task(directory,'get_datafields',dict(dataset_id='new',search='novel',limit=1),origin='mcp')
                    self.assertEqual([(row['dataset']['id'],row['id']) for row in page['items']],[('new','novel')])
                    proposed['designs'][0]['treatment']=call('add',base,field('novel','new'))
            if stop_during_model:
                self.assertEqual(stop_task(host.paths,task['task_id'])['message'],'stopped')
            if invalid_feedback:
                proposed['designs'][0]['treatment']=call('ts_mean',base,literal(5))
            if measurement_feedback:
                proposed['designs'][0]['treatment']=call('ts_delta',base,literal(5))
                proposed['designs'][0]['hypothesis']='Change of the measured prediction tests the repricing of its signal rather than the level.'
                measured_transform.append('ts_delta('+parent+', 5)')
            wire=scout_wire_answer(schema,proposed,incremental=True)
            if measurement_feedback:
                from wqb.retrieval_research_planning import query_design_task
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
                self.assertEqual(preview['scout_expansion']['kind'],'new_economic_measurement')
            if ir_wire:
                role=['role','a']
                ir=dict(roles=dict(a=dict(meaning='Fictional observed signal',proxies=[[dataset,name]],projection='level')),
                    base=None,treatment=['when',['below',role,['grid',0,-1]],['parent'],0])
                from tests.scout_graph_fixtures import graph_from_ir
                wire.update(graph=graph_from_ir(ir),repair_recipe='{}')
                wire['hypothesis']['expected_return_a_vs_b']='conditional'
                from wqb.retrieval_research_planning import query_design_task
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
            if invalid_feedback:
                pass  # invalid_feedback already supplies cosmetic change through the graph
            if raw_feedback:
                self.assertEqual(parent_case,'hidden')
                pass  # exact parent and field now represented explicitly by the graph
            if preview_stop:
                from wqb.retrieval_research_planning import query_design_task
                wire['graph']=dict(roles=[],nodes=[dict(kind='parent'),dict(kind='literal',value=5),dict(kind='operator',name='ts_mean',args=[0,1],kwargs=[])],base=None,treatment=2)
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertFalse(preview['valid'],preview)
                wire=dict(action='stop',hypothesis='The draft did not pass structural validation.',
                          graph=None,repair_recipe='{}')
            if scalar_feedback:
                self.assertEqual(parent_case,'hidden')
                wire['graph']=dict(roles=[dict(meaning='Fictional observed field',proxies=[dict(dataset='new',field='novel')],projection='mean')],nodes=[dict(kind='parent'),dict(kind='role',index=0),dict(kind='operator',name='add',args=[0,1],kwargs=[])],base=None,treatment=2)
                from wqb.retrieval_research_planning import query_design_task
                preview=query_design_task(directory,'validate',{'scout_draft':wire},origin='mcp')
                self.assertTrue(preview['valid'],preview)
                self.assertEqual(preview['scout_expansion']['added_fields'],[['new','novel']])
            Path(argv[argv.index('--output-last-message')+1]).write_text(json.dumps(wire))
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(type='turn.completed',usage=dict(input_tokens=100,cached_input_tokens=30,output_tokens=20))),'')
        paths=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
        with (patch('wqb.client.WQBClient',side_effect=client),patch('wqb.cli.WQBClient',side_effect=client),
              patch.dict(os.environ,WQB_USERNAME='fictional',WQB_PASSWORD='fictional'),
              patch('wqb.ai_checkpoints._run_cancellable',side_effect=model_transport),
              patch.object(codex_ai_worker,'scoped_research_mcp',side_effect=partial(
                  codex_ai_worker.scoped_research_mcp, runner=fixture_cli_inventory)),
              patch.object(codex_ai_worker.shutil,'which',return_value='codex'),
              patch('wqb.research_group_driver.SOURCE_MULTI_CHUNK_SLEEP_SECONDS',0),
              patch('wqb.simulator.cooperative_sleep',side_effect=wait_feedback) if slow_feedback else __import__('contextlib').nullcontext(),
              redirect_stdout(io.StringIO())):
            for run in runs:
                worker=json.loads((run/'runtime/group_worker.json').read_text())
                cfg=json.loads((Path(worker['evidence_dir'])/'config.json').read_text())['config']
                result=run_group_lane(paths,Path(group['group_dir']),run,config=cfg)
                if parent_case in ('missing','changed'):
                    self.assertNotEqual(result.get('status'),'completed')
                    self.assertEqual(len(transport.posted),2)
                    self.assertEqual(len(model_calls),0)
                    self.assertEqual(read_daily_budget(run)['task_used'],2)
                    task_receipt=read_design_task(run/'scout_rounds/round-2')
                    self.assertIn('parent field',task_receipt.get('reason',''))
                    self.assertEqual(task_receipt['status'],'blocked')
                    self.assertTrue(task_receipt['reason'].startswith('model_not_dispatched:'))
                    from wqb.research_task_report import _checkpoint_model_costs, _planning_tokens
                    round_dir=run/'scout_rounds/round-2'
                    inputs=list(round_dir.glob('stages/ai/ai_checkpoint_runs/*/*/input.json'))
                    receipts=list(round_dir.rglob('planning_token_usage.json'))
                    self.assertEqual(len(inputs),1)
                    self.assertEqual(len(receipts),1)
                    self.assertEqual(receipts[0].parent,inputs[0].parent)
                    costs=_checkpoint_model_costs(inputs,receipts)
                    self.assertEqual(costs['confirmed_no_dispatch'],1)
                    self.assertEqual(costs['missing_or_unbound_checkpoint_receipts'],0)
                    self.assertEqual(costs['measured_attempts'],0)
                    self.assertIsNone(costs['measured_input_plus_output_tokens'])
                    self.assertEqual(costs['no_dispatch_reasons'],{
                        'parent_resource_missing' if parent_case=='missing' else 'parent_type_or_scope_changed':1})
                    self.assertEqual(_planning_tokens(receipts)['confirmed_no_dispatch'],1)
                    all_inputs=[p for p in scoped.runs_root.rglob('input.json') if p.parts[-6:-3]==('stages','ai','ai_checkpoint_runs')]
                    all_receipts=list(scoped.runs_root.rglob('planning_token_usage.json'))
                    combined=_checkpoint_model_costs(all_inputs,all_receipts)
                    self.assertEqual(combined['confirmed_no_dispatch'],1)
                    self.assertEqual(combined['measured_attempts'],1)
                    self.assertEqual(combined['measured_input_plus_output_tokens'],240)
                    self.assertEqual(combined['missing_or_unbound_checkpoint_receipts'],0)
                    self.assertIsNone(combined['full_workflow_tokens'])
                    from wqb.research_task_report import render_report
                    report=render_report(dict(runs_root=str(scoped.runs_root),task_id='fictional',
                        selection={},status='failed',reason='',created_at='2026-12-21T12:00:00Z',
                        ended_at='2026-12-21T12:00:30Z'))
                    metadata=json.loads(report.split('```json\n',1)[1].split('\n```',1)[0])
                    self.assertEqual(metadata['model_cost_evidence'],{
                        **combined,'checkpoint_tokens_per_checked_identity':120.})
                    self.assertIn(task_receipt['reason'],report)
                    receipt=receipts[0]
                    original=receipt.read_bytes()
                    changed=json.loads(original)
                    changed['diagnostic']='tampered diagnostic'
                    receipt.write_text(json.dumps(changed))
                    self.assertEqual(_checkpoint_model_costs(inputs,receipts)['confirmed_no_dispatch'],0)
                    self.assertEqual(_checkpoint_model_costs(inputs,receipts)['missing_or_unbound_checkpoint_receipts'],1)
                    receipt.write_bytes(original)
                    events=inputs[0].parents[3]/'ai_checkpoint_events.jsonl'
                    saved=events.read_bytes()
                    events.write_bytes(b'\n'.join(saved.splitlines()[:-1])+b'\n')
                    self.assertEqual(_checkpoint_model_costs(inputs,receipts)['confirmed_no_dispatch'],0)
                    events.write_bytes(saved)
                    dual=receipt.with_name('model_token_usage.json')
                    dual.write_bytes(original)
                    self.assertEqual(_checkpoint_model_costs(inputs,[receipt,dual])['confirmed_no_dispatch'],0)
                    dual.unlink()
                    receipt.unlink()
                    self.assertEqual(_checkpoint_model_costs(inputs,[])['missing_or_unbound_checkpoint_receipts'],1)
                    receipt.write_bytes(original)
                    self.assertEqual(_checkpoint_model_costs(inputs,receipts)['confirmed_no_dispatch'],1)
                    with patch('wqb.ai_checkpoints._run_cancellable') as dispatch:
                        with self.assertRaisesRegex(ValueError,'existing planning usage receipt'):
                            codex_ai_worker._run_planning_feedback(['fake','prompt'],
                                receipt.with_name('codex_last_message.json'),lambda a:a,lambda:None,max_drafts=1)
                        dispatch.assert_not_called()
                    self.assertFalse((round_dir/'checked.json').exists())
                    again=run_group_lane(paths,Path(group['group_dir']),run,config=cfg)
                    self.assertNotEqual(again.get('status'),'completed')
                    self.assertEqual(len(model_calls),0)
                    self.assertEqual(len(transport.posted),2)
                    return
                if stop_during_model:
                    from wqb.research_task_console import start_task
                    self.assertNotEqual(result.get('status'),'completed')
                    self.assertEqual(len(transport.posted),2)
                    self.assertEqual(len(model_calls),1)
                    self.assertEqual(read_daily_budget(run)['task_used'],2)
                    self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'stopped')
                    self.assertEqual(start_task(host.paths,dict(action='start',task_id=task['task_id']))['status'],'refused')
                    return
                if unknown_child:
                    self.assertNotEqual(result.get('status'),'completed')
                    self.assertEqual(len(transport.posted),2)
                    self.assertEqual(len(unknown_posts),1)
                    self.assertEqual(len(model_calls),1)
                    self.assertEqual(read_daily_budget(run)['task_used'],3)
                    # Only the original same-revision control is present, never
                    # a second Start or a fabricated new owner. No retry.
                    replay=run_group_lane(paths,Path(group['group_dir']),run,config=cfg)
                    self.assertNotEqual(replay.get('status'),'completed')
                    self.assertEqual(len(unknown_posts),1)
                    self.assertEqual(len(model_calls),1)
                    ledger=json.loads((host.paths.runs_root/'research_groups/simulation_reservations.json').read_text())
                    self.assertEqual([r['submission_status'] for r in ledger.values()].count('unknown'),1)
                    ended=stop_task(host.paths,task['task_id'])
                    self.assertEqual(ended['message'],'stopped')
                    self.assertFalse((run/'scout_rounds/finish.json').exists())
                    return
                if qualified_case:
                    self.assertEqual(result.get('runtime_status'),'waiting_for_user',dict(result=result,errors=errors))
                    self.assertEqual(len(transport.posted),2)
                    self.assertEqual(len(set(transport.posted)),2)
                    self.assertEqual(model_calls,[])
                    self.assertEqual(read_daily_budget(run)['task_used'],2)
                    ended=refresh_task(host.paths,task['task_id'])
                    self.assertEqual(ended['status'],'awaiting_submission',ended)
                    self.assertTrue(Path(ended['report_path']).is_file(),ended)
                    body=Path(ended['report_path']).read_text(encoding='utf-8')
                    self.assertIn('Point 1',body)
                    self.assertIn('Repair Decisions And Rollbacks',body)
                    self.assertEqual(refresh_task(host.paths,task['task_id'])['report_path'],ended['report_path'])
                    self.assertFalse((host.paths.knowledge_root/'raw/research/runs'/run.name).exists())
                    self.assertFalse(any(method=='POST' and '/alphas/' in path for method,path in transport.calls))
                    return
                self.assertEqual(result.get('status'),'completed',dict(result=result,errors=errors,posted=transport.posted))
                from wqb.workflow_events import read_workflow_events
                events=read_workflow_events(run)
                self.assertTrue(events)
                self.assertFalse(any(event.event_type=='stage_paused' and event.payload.get('stage')=='scout_seed'
                    and 'checked research results require completed tree' in event.payload.get('blocker','') for event in events))
                seen=list(transport.posted)
                count=len(model_calls)
                reentered=run_group_lane(paths,Path(group['group_dir']),run,config=cfg)
                mismatch={}
                if cost_case and reentered.get('status')!='retired':
                    seed=json.loads((run/'stages/scout_seed/seed_selection.json').read_text())['seed_rows'][0]
                    plan_path=next((run/'runtime/repair_decisions').glob('*.input.json'))
                    p=json.loads(plan_path.read_text())['parent']
                    mismatch={k:[seed.get(k),p.get(k)] for k in seed.keys()|p.keys() if seed.get(k)!=p.get(k)}
                self.assertEqual(reentered.get('status'),'retired',dict(first=result,result=reentered,mismatch=mismatch))
                self.assertTrue(reentered.get('read_only'))
                if negative_pair:
                    from wqb.execution_package_lifecycle import load_retired_summary
                    archived=load_retired_summary(run)
                    route,=archived['routes'].values()
                    self.assertEqual(route['status'],'inconclusive')  # direction remains unconfirmed
                    self.assertEqual(set(route['arm_states'].values()),{'negative'})
                    self.assertEqual({r['code'] for r in route['reasons']},{'reverse_not_declared'})
                    self.assertEqual(list(archived['comparisons'].values())[0]['outcome'],'rejected')
                    self.assertFalse(route['confirmation_simulation_identities'])
                    self.assertFalse(archived['candidate_evidence'])
                self.assertEqual(transport.posted,seen)
                self.assertEqual(len(model_calls),count)
                # This fixture executes the worker synchronously with a fictional
                # spawned process, not the production supervisor. Close its
                # fictional owner after the actual driver returns, as the
                # supervisor does for a successful execution.
                worker_path=run/'runtime/group_worker.json'
                worker_record=json.loads(worker_path.read_text(encoding='utf-8'))
                self.assertIn(worker_record['status'],{'spawned','running'})
                worker_path.write_text(json.dumps(dict(worker_record,status='exited')),encoding='utf-8')
        if preview_stop:
            self.assertEqual(len(transport.posted),2)
            self.assertEqual(len(model_calls),1)
            self.assertEqual(read_daily_budget(run)['task_used'],2)
            round_dir=run/'scout_rounds/round-2'
            self.assertFalse((round_dir/'execution.json').exists())
            self.assertEqual(json.loads((run/'scout_rounds/finish.json').read_text())['reason'],'model_stop')
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate')
            report=Path(ended['report_path']).read_text(encoding='utf-8')
            metadata=json.loads(report.split('```json\n',1)[1].split('\n```',1)[0])
            late,=[row for row in metadata['planning_tool_usage'] if 'scout_rounds' in row['path']]
            self.assertEqual(late['scout_preview']['status'],'invalid')
            self.assertIn('ScoutEconomicExtensionRejected',late['scout_preview']['diagnostic_codes'])
            self.assertEqual(late['model_stop_observation'],'after_invalid_preview')
            return
        if repeat_form:
            self.assertEqual(len(transport.posted),2)
            self.assertEqual(len(model_calls),1)
            self.assertEqual(read_daily_budget(run)['task_used'],2)
            round_dir=run/'scout_rounds/round-2'
            self.assertFalse((round_dir/'execution.json').exists())
            self.assertEqual(json.loads((run/'scout_rounds/finish.json').read_text())['reason'],'draft_rejected')
            feedback,=round_dir.rglob('planning_feedback.json')
            self.assertIn('rejected edit',feedback.read_text())
            self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'completed_no_candidate')
            return
        if bounded_case and cost_case:
            self.assertEqual(len(transport.posted),3)
            self.assertEqual(len(set(transport.posted)),3)
            self.assertEqual(len(model_calls),0)
            self.assertEqual(read_daily_budget(run)['task_used'],3)
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate',ended)
            report=Path(ended['report_path']).read_text()
            self.assertIn('measured_high_turnover_bottleneck',report)
            self.assertIn('measured_turnover_repair_progress',report)
            from wqb.execution_package_lifecycle import load_retired_summary
            archived=load_retired_summary(run)
            self.assertEqual(archived['repair']['task_budget_stop']['task_used'],3)
            self.assertEqual(archived['repair']['task_budget_stop']['task_remaining'],0)
            if invalid_feedback:
                self.assertIn('repair_ready',report)
                self.assertEqual(archived['adaptive_scout']['stop_reason'],'repair_ready')
                self.assertNotIn('rejection_sha256',archived['adaptive_scout'])
            return
        if bounded_case:
            if implementation_width>1:
                from wqb.execution_package_lifecycle import load_retired_summary
                summary=load_retired_summary(run)
                self.assertEqual(len(transport.posted),3)
                self.assertEqual(len(set(transport.posted)),3)
                self.assertEqual(len(model_calls),0)
                self.assertEqual(read_daily_budget(run)['task_used'],3)
                self.assertEqual(summary['adaptive_scout']['forks_completed'],1)
                self.assertEqual(len(summary['adaptive_scout']['original_checked_rows']),3)
                self.assertEqual(summary['adaptive_scout']['incumbent_identity'],max(transport.posted,key=lambda identity:metrics[identity]['fitness']))
                self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'completed_no_candidate')
                return
            self.assertEqual(len(transport.posted),2)
            self.assertEqual(model_calls,[])
            self.assertEqual(read_daily_budget(run)['task_used'],2)
            ended=refresh_task(host.paths,task['task_id'])
            self.assertEqual(ended['status'],'completed_no_candidate')
            report=json.loads(Path(ended['report_path']).read_text().split('```json\n',1)[1].split('\n```',1)[0])
            self.assertNotIn('preregistered_contrast_without_cli_model_count',report['model_cost_evidence'])
            self.assertEqual(report['model_cost_evidence']['measured_attempts'],1)
            self.assertIsNone(report['model_cost_evidence']['full_workflow_tokens'])
            if theme_case:
                self.assertEqual(sum(path.endswith('/check') for _,path in transport.calls),2)
                from wqb.execution_package_lifecycle import load_retired_summary
                summary=load_retired_summary(run)
                self.assertEqual(summary['candidate_evidence'],[])
                for row in summary['checked_rows']:
                    self.assertFalse(row['hard_pass'])
                    self.assertEqual(len(row['pending']),6)
                    self.assertNotIn('NO_CHECKS',{item['name'] if isinstance(item,dict) else item for item in row['pending']})
                    self.assertEqual(sum(x['name']=='MATCHES_THEMES' for x in row['metrics']['checks']),2)
            return
        if token_case:
            expected_count=5 if token_case=='shared' else 3 if token_case=='late' else 2
            self.assertEqual(len(transport.posted),expected_count)
            self.assertEqual(len(model_calls),expected_count-2*lanes)
            self.assertEqual(read_daily_budget(run)['task_used'],expected_count)
            from wqb.execution_package_lifecycle import load_retired_summary
            summaries=[load_retired_summary(member) for member in runs]
            self.assertTrue(all(summary['adaptive_scout']['stop_reason']==
                ('token_usage_unknown' if token_case=='missing' else 'token_budget') for summary in summaries))
            self.assertEqual(sum(len(summary['checked_rows']) for summary in summaries),expected_count)
            self.assertEqual(refresh_task(host.paths,task['task_id'])['status'],'completed_no_candidate')
            return
        if slow_feedback:
            self.assertEqual(len(delayed_child),1)
            self.assertEqual(transport.calls.count(('GET',delayed_child[0])),2)
        self.assertEqual(len(transport.posted),cap, [p.read_text() for p in scoped.runs_root.rglob('planning_feedback.json')] if raw_feedback else '')
        if measurement_feedback:
            baseline,_,_,_=expected[runs[0]]
            self.assertEqual(len(measured_transform),1)
            self.assertEqual(transport.posted[-1],cli.simulation_identity_hash(measured_transform[0],baseline['settings']))
        if ir_wire:
            baseline,treatment,_,_=expected[runs[0]]
            self.assertEqual(baseline['expression'],'rank(signal)')
            self.assertEqual(treatment['expression'],'trade_when(signal > 0, rank(signal), signal < -1)')
            self.assertEqual(transport.posted[-1],cli.simulation_identity_hash(
                'if_else(signal < 0, trade_when(signal > 0, rank(signal), signal < -1), 0)',baseline['settings']))
        self.assertEqual(len(set(transport.posted)),cap)
        self.assertEqual(len(model_calls),cap-2*lanes)
        self.assertEqual(read_daily_budget(run)['task_used'],cap)
        ended=refresh_task(host.paths,task['task_id'])
        self.assertEqual(ended['status'],'completed_no_candidate',ended)
        self.assertTrue(ended['report_path'])
        report=Path(ended['report_path']).read_text()
        self.assertIn('adaptive_scout',report)
        if ir_wire:self.assertIn('A vs B expected return: conditional on stated sign/regime.',report)
        self.assertNotIn('unverified_incremental_scout',report)
        tokens=lanes*240+(cap-2*lanes)*120
        self.assertIn(f'"measured_input_plus_output_tokens": {tokens}',report)
        metadata=json.loads(report.split('```json\n',1)[1].split('\n```',1)[0])
        costs=metadata['model_cost_evidence']
        self.assertEqual(costs['measured_input_plus_output_tokens'],tokens)
        self.assertEqual(costs['measured_attempts'],lanes+len(model_calls))
        self.assertEqual(costs['missing_or_unbound_checkpoint_receipts'],0)
        # Actual worker records precisely the resource cards offered to the
        # model; the normal report retains them without another model call.
        allocations=costs.get('observed_resource_allocations',[])
        self.assertGreaterEqual(len(allocations),lanes)
        self.assertTrue(all(a['fields'] and a['signatures'] and a['pairs']>=0 for a in allocations))
        self.assertIsNone(costs['full_workflow_tokens'])
        self.assertIsNone(metadata['http_cost_evidence']['all_http_attempts'])
        # Normal Start/worker/retirement produces an ingestible task report.
        # This fixture still cannot attest to a matched real cohort or hidden OOS test.
        from wqb.matched_efficiency import freeze_cohort,load_task_report,assess_cohort
        manifest=freeze_cohort(dict(schema_version=1,source='task_report',cohort_id='fixture',
            conditions=dict(model='fake-model',reasoning='low',cache_sha256='a'*64,
                resource_sha256='b'*64,validator_sha256='c'*64,simulation_cap=cap,
                checkpoint_token_cap=10000,wall_seconds_cap=10000,
                train_window=['2010-01-01','2020-12-31'],holdout_window=['2021-01-01','2021-12-31']),
            episodes=[dict(episode_id='fixture-episode',regime='fixture',initial_pair_sha256='d'*64,
                scenario_sha256='e'*64,tasks=dict(static='unrun-static',visible=task['task_id'],masked='unrun-masked'))]))
        observed=assess_cohort(manifest,[load_task_report(ended['report_path'])])
        observed_arm='visible'
        self.assertEqual(observed['by_arm'][observed_arm]['observed_checkpoint_token_subtotal'],tokens)
        self.assertEqual(observed['by_arm'][observed_arm]['observed_simulation_attempt_subtotal'],cap)
        self.assertFalse(observed['matched_synthetic_comparison'])
        self.assertIsNone(observed['paired_contrasts'])
        self.assertIsNone(observed['by_arm'][observed_arm]['historical_passes_per_checkpoint_token'])
        self.assertIsNone(observed['by_arm'][observed_arm]['independent_passes'])
        self.assertIn('"independent_confirmation": "untested"',report)
        from wqb.execution_package_lifecycle import load_retired_summary
        for run in runs:
            summary=load_retired_summary(run)
            self.assertIn(summary['adaptive_scout']['stop_reason'],('budget','depth_limit'))
        self.assertFalse(any(path.endswith('/submit') for _,path in transport.calls))
        from wqb.historical_exploration import workspace_scout_feedback
        measured=summary['adaptive_scout']['original_checked_rows'][0]
        _,resource_history=workspace_scout_feedback(host.paths.runs_root,measured['scope'],
            measured['measurement_period'],measured['settings'])
        self.assertEqual(resource_history['pairs'],cap-lanes)
        self.assertTrue(resource_history['fields'])
        self.assertTrue(resource_history['operators'])
        # The next task can rotate the preloads from an input-bound receipt.
        self.assertIn('fields',resource_history['pages'])
        if large_feedback:
            self.assertEqual(len(feedback_sizes),2)
            self.assertTrue(all(s['raw']>8192 and s['compact']<s['full_parent'] for s in feedback_sizes))
            self.assertEqual(summary['adaptive_scout']['forks_completed'],3)
            self.assertEqual(len(summary['checked_rows']),4)
            self.assertTrue(all('fictional_audit' in r['metrics'] for r in summary['checked_rows']))
            print('Fictional compact feedback bytes:',json.dumps(feedback_sizes))
        if parent_case=='hidden':
            # The report distinguishes logical queries from broker client dispatches.
            late=[row for row in metadata['planning_tool_usage'] if 'scout_rounds' in row['path']]
            self.assertEqual(len(late),1)
            self.assertEqual(late[0]['recorded_queries'],6 if scalar_feedback else 5)
            self.assertEqual(late[0]['resource_usage']['client_dispatches'],4)
            self.assertEqual(late[0]['charged_queries_by_origin']['worker_preload'],
                             {'get_datafields':2,'get_operators':1})
            self.assertEqual(late[0]['charged_queries_by_origin']['mcp'],{'get_datafields':1,**({'validate':1} if scalar_feedback else {})})
            self.assertEqual(late[0]['charged_queries_by_origin']['worker_final_validation'],{'validate':1})
            from urllib.parse import parse_qs
            filters=[parse_qs(urlsplit(url).query) for url in field_paths]
            self.assertEqual(len(filters),3)
            self.assertEqual(filters[0]['limit'],['24'])
            self.assertEqual(filters[1]['dataset.id'],['d'])
            self.assertEqual(filters[1]['search'],['signal'])
            self.assertEqual(filters[2]['dataset.id'],['new'])
            print('Fictional parent lookup paths:',json.dumps(filters))

    def test_compat_normal_initial_family_runs_one_control_two_treatments_and_one_hypothesis(self):
        self._incremental_normal_driver(cap=4,depth=1,bounded_case=True,ir_wire=True,implementation_width=3)

    def test_compat_normal_ir_initial_and_feedback_choose_only_one_legal_relation_each(self):
        self._incremental_normal_driver(cap=3,depth=2,ir_wire=True)

    def test_compat_normal_feedback_same_variable_new_measurement_reuses_control(self):
        self._incremental_normal_driver(cap=3,depth=2,measurement_feedback=True)

    def test_compat_normal_feedback_child_waits_through_platform_retry_after_over_two_minutes(self):
        self._incremental_normal_driver(cap=3,depth=2,slow_feedback=True)

    def test_compat_normal_model_stop_after_invalid_preview_preserves_evidence_without_an_extra_call_or_post(self):
        self._incremental_normal_driver(cap=3,depth=2,preview_stop=True)

    def test_compat_normal_scout_rejected_form_with_only_another_field_does_not_post(self):
        self._incremental_normal_driver(cap=3,depth=2,repeat_form=True)

    def test_compat_normal_saved_scout_reasoning_effort_is_frozen_for_initial_and_feedback(self):
        self._incremental_normal_driver(cap=3,depth=2,reasoning_effort='medium')

    def test_invalid_scout_reasoning_effort_rejected_before_start(self):
        from tests.test_console_start import PreplannedConsoleStartTests
        from wqb.console_start import load_start_config
        host=PreplannedConsoleStartTests();host.setUp();self.addCleanup(host.doCleanups)
        config=dict(host.config,independent_tasks_version=1,live_api_enabled=True,live_mcp_version=1,
                    expression_tool_version=1,task_simulation_cap=4,scout_reasoning_effort='invalid',
                    research_policy=dict(preplanned_tree_version=1,execution_package_version=1,
                    retrieval_design_version=1,live_mcp_version=1))
        (host.paths.workflow_root/'configs/workflow_local.json').write_text(json.dumps(config))
        with self.assertRaisesRegex(ValueError,'scout_reasoning_effort'):
            load_start_config(host.paths)

    def test_compat_measured_rejection_preserves_parent_economic_hypothesis_in_next_model(self):
        self._incremental_normal_driver(cap=4,depth=3,economic_feedback=True)

    def test_compat_late_parent_outside_sample_is_fetched_and_new_factor_remains_searchable(self):
        self._incremental_normal_driver(cap=3,depth=2,parent_case='hidden')

    def test_compat_open_graph_feedback_uses_returned_new_field(self):
        self._incremental_normal_driver(cap=3,depth=2,parent_case='hidden',raw_feedback=True)

    def test_compat_explicit_typed_matrix_projection_survives_feedback_preview_and_dispatch(self):
        self._incremental_normal_driver(cap=3,depth=2,parent_case='hidden',scalar_feedback=True)

    def test_compat_late_parent_missing_or_changed_stops_before_model(self):
        for case in ('missing','changed'):
            with self.subTest(case=case):
                self._incremental_normal_driver(cap=3,depth=2,parent_case=case)

    def test_compat_large_raw_metrics_do_not_stop_incremental_scout_before_next_fork(self):
        self._incremental_normal_driver(cap=4,depth=3,large_feedback=True)

    def test_compat_realistic_duplicate_theme_and_threshold_warning_pair_retires_without_check_retry(self):
        self._incremental_normal_driver(cap=2,depth=1,bounded_case=True,theme_case=True)

    def test_compat_normal_strong_cost_signal_routes_to_repair_before_another_model_call(self):
        self._incremental_normal_driver(cap=3,depth=2,bounded_case=True,cost_case=True,invalid_feedback=True)

    def test_compat_measured_high_turnover_signal_reaches_bounded_repair_via_normal_worker(self):
        self._incremental_normal_driver(cap=3,depth=1,bounded_case=True,cost_case=True)

    def test_compat_model_generated_pair_drives_actual_worker_at_small_budget(self):
        self._incremental_normal_driver(cap=2,depth=1,bounded_case=True)

    def test_compat_negative_pair_with_no_reverse_and_overshot_tokens_retires(self):
        self._incremental_normal_driver(token_case='overshoot',negative_pair=True)

    def test_compat_negative_pair_with_no_reverse_can_inform_next_fork(self):
        self._incremental_normal_driver(negative_pair=True)

    def test_compat_overshot_initial_plan_still_runs_pair_and_retires_without_next_model(self):
        self._incremental_normal_driver(token_case='overshoot')

    def test_compat_missing_initial_receipt_stops_new_model_but_preserves_pair(self):
        self._incremental_normal_driver(token_case='missing')

    def test_compat_lanes_share_measured_token_budget_before_next_claim(self):
        self._incremental_normal_driver(lanes=2,cap=6,depth=3,token_case='shared')

    def test_compat_cumulative_late_usage_stops_third_fork(self):
        self._incremental_normal_driver(cap=4,depth=3,token_case='late')

    def test_compat_normal_qualified_scout_reaches_one_candidate_report_without_submission(self):
        self._incremental_normal_driver(cap=2,depth=1,qualified_case=True)

    def test_compat_incremental_normal_start_drives_actual_worker_to_terminal_using_fake_http(self):
        self._incremental_normal_driver()

    def test_compat_incremental_two_normal_lanes_share_exact_task_budget(self):
        self._incremental_normal_driver(lanes=2,cap=5,depth=2)

    def test_compat_incremental_first_lane_cannot_spend_second_lanes_initial_pair(self):
        self._incremental_normal_driver(lanes=2,cap=4,depth=4)

    def test_compat_incremental_normal_worker_does_not_replay_unknown_child(self):
        self._incremental_normal_driver(unknown_child=True)

    def test_compat_incremental_normal_worker_honors_task_stop_during_late_model(self):
        self._incremental_normal_driver(stop_during_model=True)

    def test_validate_reports_exact_shared_root_before_seal(self):
        from copy import deepcopy
        from wqb.cli import simulation_identity_hash
        from wqb.generator import build_settings
        from wqb.config import DEFAULT_CONFIG
        from wqb.research_tasks import create_task
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            runs = Path(create_task(root, 'example', dict(scope=SCOPE))['runs_root'])
            directory = runs / 'start_preflight/preplanned/test/retrieval/lane-0'
            config = dict(DEFAULT_CONFIG, **SCOPE)
            config.update(live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                          independent_tasks_version=1, retrieval_owner=dict(runs_root=str(runs), request_id='start'),
                          measurement_period=dict(start='2014-01-01', end='2023-12-29'))
            answer = dict(summary='Compare two transformations.', designs=[design()], selection=[],
                history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                    node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            client = Mock()
            client.get_json.side_effect = [
                dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)')]]
            ledger = root / 'research_groups/simulation_reservations.json'
            ledger.parent.mkdir(exist_ok=True)
            settings = build_settings(config)
            digest = simulation_identity_hash('rank(signal)', settings)
            other = simulation_identity_hash('rank(signal)', dict(settings, decay=settings['decay'] + 1))
            checks = []

            def model(brief):
                query_design_task(directory, 'get_datafields', {})
                query_design_task(directory, 'get_operators', {})
                for key, status in ((other, 'sent'), (digest, 'unknown'), (digest, 'sent')):
                    saved = json.dumps({key: dict(group_id='prior', run_id='other', submission_status=status)})
                    ledger.write_text(saved, encoding='utf8')
                    checks.append(query_design_task(directory, 'validate', dict(answer=answer)))
                    self.assertEqual(ledger.read_text(encoding='utf8'), saved)
                revised = deepcopy(answer)
                revised['designs'][0]['baseline'] = call('rank', call('rank', field()))
                checks.append(query_design_task(directory, 'validate', dict(answer=revised)))
                return revised

            with (patch('wqb.client.WQBClient', return_value=client),
                  patch('wqb.console_start.read_start_request', return_value=dict(
                      request_id='start', status='preparing', source_intent='test')),
                  patch('wqb.console_start._source_intent', return_value='test')):
                result = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                    config, model_runner=model, check_cancelled=lambda: None)
            self.assertEqual(result['status'], 'completed', result.get('reason'))
            self.assertEqual([check['valid'] for check in checks], [True, False, False, True])
            for check in checks[1:3]:
                self.assertIn('baseline', check['diagnostics'][0]['message'])
                self.assertNotIn(digest, str(check))
            from wqb.retrieval_research_planning import _resolve_answer, read_design_task
            task = read_design_task(directory)
            with self.assertRaisesRegex(ValueError, 'baseline=sent'):
                _resolve_answer(dict(task, status='outcome_received'), answer)
            revised_key = simulation_identity_hash('rank(rank(signal))', settings)
            ledger.write_text(json.dumps({revised_key: dict(submission_status='sent')}), encoding='utf8')
            _resolve_answer(task, task['answer'])
            self.assertEqual(client.get_json.call_count, 2)

    def test_impossible_repair_wrapper_is_reported_inside_single_model_task(self):
        from copy import deepcopy
        from wqb.config import DEFAULT_CONFIG
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from tests.test_expression_tools import call, field
        from wqb.repair_search import prepare_search
        from wqb.cli import simulation_identity_hash
        for corrected in (True, False):
            with self.subTest(corrected=corrected), TemporaryDirectory() as tmp:
                root = Path(tmp)
                directory = root / 'planning'
                config = dict(DEFAULT_CONFIG, live_mcp_version=1, expression_tool_version=1,
                    direct_knowledge_version=1, independent_tasks_version=1,
                    measurement_period=dict(start='2014-01-01', end='2023-12-29'), **SCOPE)
                answer = dict(summary='Compare two transformations.', designs=[design()], selection=[],
                    history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                        node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                        targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
                rule = dict(edit='wrap', grid=[5], target_metric='turnover', target_direction='decrease',
                    template=call('ts_mean', field(), dict(kind='parameter')))
                answer['designs'][0]['repair_recipe'] = dict(rules=[rule])
                client = Mock()
                client.get_json.side_effect = [
                    dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX')], count=1),
                    [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)'),
                     dict(name='ts_mean', definition='ts_mean(x,d)')]]
                calls = []
                checks = []
                def model(brief):
                    calls.append(brief)
                    query_design_task(directory, 'get_datafields', {})
                    query_design_task(directory, 'get_operators', {})
                    checks.append(query_design_task(directory, 'validate', dict(design=answer['designs'][0])))
                    checks.append(query_design_task(directory, 'validate', dict(answer=answer)))
                    proposed = deepcopy(answer)
                    if corrected:
                        proposed['designs'][0]['repair_recipe']['rules'][0]['template'] = call(
                            'ts_mean', dict(kind='parent'), dict(kind='parameter'))
                        checks.append(query_design_task(directory, 'validate', dict(answer=proposed)))
                    return proposed
                with patch('wqb.client.WQBClient', return_value=client):
                    result = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                        config, model_runner=model, check_cancelled=lambda: None)
                    self.assertEqual([check['valid'] for check in checks],
                                     [False, False, True] if corrected else [False, False])
                    self.assertTrue(all('cannot introduce a field' in check['diagnostics'][0]['message']
                                        for check in checks[:2]))
                    self.assertEqual(result['status'], 'completed' if corrected else 'blocked', result.get('reason'))
                    again = prepare_retrieval_design(directory, root / 'knowledge', SCOPE, dict(option_id='test'),
                        config, model_runner=lambda _: self.fail('model replay'), check_cancelled=lambda: None)
                    self.assertEqual(again['status'], result['status'])
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(client.get_json.call_count, 2)
                if corrected:
                    policy = result['repair_search_policy']
                    settings = result['resources']['settings']
                    parent = dict(alpha_id='offline', expression='rank(signal)', settings=settings,
                        expression_hash=simulation_identity_hash('rank(signal)', settings),
                        metrics=dict(sharpe=1.5, fitness=.8, returns=.1, turnover=.35),
                        status='CHECKED', hard_pass=False, failed=['LOW_FITNESS'], pending=[])
                    variants = prepare_search(root, parent, [], 8, policy)['variants']
                    self.assertTrue(any(row['expression'] == 'ts_mean(rank(signal), 5)' for row in variants))

    def test_one_plan_compiles_and_seals_without_raw_machine_or_wiki(self):
        from wqb.retrieval_research_planning import prepare_retrieval_design, query_design_task
        from wqb.preplanned_start import prepare_preplanned_start
        from types import SimpleNamespace
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            knowledge, directory = root / 'knowledge', root / 'planning'
            skill = knowledge / 'skills/brain-research'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('Test economic hypotheses; retain uncertainty.', encoding='utf-8')
            from wqb.config import DEFAULT_CONFIG
            config = dict(DEFAULT_CONFIG, live_mcp_version=1, expression_tool_version=1, direct_knowledge_version=1,
                independent_tasks_version=1, plan_depth=2, initial_hypotheses=4, parallel_workflows=1,
                measurement_period=dict(start='2014-01-01', end='2023-12-29'), **SCOPE)
            answer = dict(summary='Test a sentiment-change hypothesis.', designs=[_economic_design()], selection=[],
                history_selection=[], data_characteristics=[], tree=dict(roots=['r'], nodes=[dict(
                    node_id='r', parent_id=None, parent_arm_id=None, design_index=0,
                    targets=dict(baseline=[], treatment=[]), fallback=[], reverse={})]))
            from tests.test_expression_tools import call
            client = Mock()
            def get(path):
                """Input: relative API path str. Output: explicit offline scoped response, never real requests."""
                if path.startswith('/data-fields?'):
                    return dict(results=[dict(id='signal', dataset=dict(id='d'), type='MATRIX', description='Sentiment')], count=1)
                if path == '/operators':
                    return [dict(name='rank', definition='rank(x)'), dict(name='ts_delta', definition='ts_delta(x,d)'),dict(name='trade_when',definition='trade_when(x,y,z)')]
                self.fail('unexpected resource read: ' + path)
            client.get_json.side_effect = get

            def model(owner, brief):
                """Input: task Path/brief dict. Output: complete tree built through production tool contracts."""
                query_design_task(owner, 'get_datafields', {})
                query_design_task(owner, 'get_operators', {})
                from wqb.research_mcp import serve
                from wqb.retrieval_research_planning import read_design_task
                from tests.test_model_schema_transport import scout_wire_answer
                task_brief=read_design_task(owner)['brief']
                preview=(dict(scout_draft=scout_wire_answer(task_brief['output_schema'],answer))
                    if 'scout_fork_limit' in task_brief else dict(answer=answer))
                requests = [dict(jsonrpc='2.0', id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                    dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name='get_operators', arguments={'search': 'rank'})),
                    dict(jsonrpc='2.0', id=3, method='tools/call', params=dict(name='query',
                        arguments=dict(operation='validate', arguments_json=json.dumps(preview))))]
                replies = []
                serve(owner, io.BytesIO(('\n'.join(map(json.dumps, requests)) + '\n').encode()), replies.append)
                self.assertTrue(all(not reply['result'].get('isError') for reply in replies))
                self.assertTrue(json.loads(replies[-1]['result']['content'][0]['text'])['valid'])
                guidance = query_design_task(owner, 'skill', dict(path='skills/brain-research/SKILL.md'))
                self.assertIn('uncertainty', guidance['text'])
                built = query_design_task(owner, 'compile', dict(expression=answer['designs'][0]['treatment']))
                self.assertTrue(built['valid'], built)
                checked = query_design_task(owner, 'validate', dict(answer=answer))
                self.assertTrue(checked['valid'], checked)
                return answer

            with patch('wqb.client.WQBClient', return_value=client) as client_factory:
                result = prepare_retrieval_design(directory, knowledge, SCOPE, dict(option_id='test'),
                    config, model_runner=lambda brief:model(directory,brief), check_cancelled=lambda:None)
                self.assertEqual(result['status'], 'completed', result)
                self.assertEqual(len(result['resources']['field_rows']), 1)
                from wqb.research_tool_service import PROGRESS_PATH
                progress = json.loads((directory / PROGRESS_PATH).read_text())
                self.assertEqual(progress.get('charged_queries_by_origin'), {
                    'unspecified': {'get_datafields': 1, 'get_operators': 1, 'skill': 1, 'compile': 1, 'validate': 1},
                    'mcp': {'get_operators': 1, 'validate': 1}})
                self.assertEqual(progress.get('resource_usage'), dict(client_dispatches=2, lane_cache_hits=1, shared_cache_hits=0))
                self.assertEqual(progress['queries'], 7)
                self.assertEqual(progress['validations'], 3)
                self.assertEqual(client_factory.call_args.kwargs.get('metrics_run_dir'), directory)
                from wqb.research_task_report import render_report
                report = render_report(dict(runs_root=str(directory), task_id='test', selection={},
                    status='failed', reason='', created_at='', ended_at=''))
                recorded = json.loads(report.split('```json\n', 1)[1].split('\n```', 1)[0])['planning_tool_usage'][0]
                self.assertEqual(recorded['charged_queries_by_origin'], progress['charged_queries_by_origin'])
                self.assertEqual(recorded['resource_usage'], progress['resource_usage'])
                self.assertFalse((knowledge / 'machine').exists())
                self.assertFalse((knowledge / 'raw').exists())
                from wqb.retrieval_research_planning import LIVE_RESPONSES_PATH
                (directory/LIVE_RESPONSES_PATH).unlink()
                reused=prepare_retrieval_design(directory,knowledge,SCOPE,dict(option_id='test'),config,
                    model_runner=lambda _:self.fail('completed task replayed'),check_cancelled=lambda:None)
                self.assertEqual(reused['status'],'completed',reused)
                config.update(selected_scope=dict(SCOPE, as_of='2026-11-27T00:00:00+00:00'),
                    research_policy=dict(preplanned_tree_version=1, retrieval_design_version=1,
                        execution_package_version=1, live_mcp_version=1))
                from tests.test_workflow_stage_adapters import valid_option
                paths = SimpleNamespace(knowledge_root=knowledge, run_root=root / 'runs', project_root=root, workflow_root=root)
                config.update(task_simulation_cap=8, pause_after_seal=True,
                              retrieval_owner=dict(runs_root=str(paths.run_root), request_id='synthetic'))
                with (patch('wqb.console_start.read_start_request', return_value=dict(
                          status='preparing', request_id='synthetic', source_intent='owned')),
                      patch('wqb.console_start._source_intent', return_value='owned')):
                    prepared = prepare_preplanned_start(paths, valid_option(option_id='live-test'),
                        dict(enable_live_api=True, max_runtime_seconds=3600, max_recoveries=3), config,
                        model_runner=lambda _: self.fail('second model call'), retrieval_model_runner=model)
                self.assertEqual(prepared['status'], 'completed', prepared)
                self.assertEqual(prepared['group']['scout_fork_limit'], 2)
                self.assertFalse((knowledge / 'machine').exists())
                from wqb import cli
                from wqb.research_group_driver import initialize_group_runtime, start_group_workers
                from wqb.tree_runtime import continue_tree
                group = initialize_group_runtime(paths, prepared['group'])
                launcher = Mock()
                with self.assertRaisesRegex(ValueError, 'continuation not enabled'):
                    start_group_workers(paths, group, expected_revision=group['request_revision'],
                                        config={}, spawn_runner=launcher)
                launcher.assert_not_called()


if __name__ == '__main__':
    unittest.main()
