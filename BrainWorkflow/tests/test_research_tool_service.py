"""Cumulative read-only tool budgets, not simulation authority."""
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from wqb.research_tool_service import ToolBudget


class ResearchToolServiceTests(unittest.TestCase):
    def test_scout_field_table_preserves_values_missing_columns_and_exact_cost(self):
        from wqb.research_tool_service import compact_scout_field_page,compact_scout_field_table,_bytes
        rows=[dict(dataset=dict(id='d',name='Dataset'),category=dict(id='c'),
                   id=f'field_{i}',type='MATRIX',description=f'Complete evidence for field {i}',
                   coverage=.8,dateCoverage=.9,underutilized=False,pyramidMultiplier=1)
              for i in range(12)]
        rows[2].pop('type'); rows[3]['type']=None; rows[4]['region']='OTHER'
        view=dict(items=rows,scope=dict(region='USA',delay=1,universe='TOP3000'),
                  source=dict(sha256='a'*64),count=12,has_more=False,query_complete=True)
        original=compact_scout_field_page(view)
        table=compact_scout_field_table(view)
        cols=table['item_columns']
        decoded=[{k:v for j,(k,v) in enumerate(zip(cols,values))
                  if j not in table.get('missing_columns',{}).get(str(i),[])}
                 for i,values in enumerate(table['items'])]
        self.assertEqual(decoded,original['items'])
        self.assertNotIn('type',decoded[2])
        self.assertIsNone(decoded[3]['type'])
        self.assertEqual(decoded[4]['region'],'OTHER')
        self.assertEqual(table['dataset_metadata'],original['dataset_metadata'])
        self.assertEqual(table['source'],view['source'])
        self.assertLess(len(_bytes(table)),len(_bytes(original)))
        self.assertEqual(view['items'],rows)
        budget=ToolBudget(dict(max_queries=4,max_validations=2,max_returned_bytes=65536),scout_preview_only=True)
        reply=budget.execute('get_datafields',{},lambda *_:table,origin='mcp')
        self.assertEqual(reply['tool_budget']['rows_returned'],12)
        self.assertEqual(reply['tool_budget']['source_bytes'],0)
        self.assertEqual(reply['tool_budget']['returned_bytes'],len(_bytes(reply)))
        self.assertEqual(budget.returned_bytes_by_origin['mcp']['get_datafields'],len(_bytes(reply)))

    def test_scout_field_table_keeps_small_or_malformed_pages_unmodified_if_not_beneficial(self):
        from wqb.research_tool_service import compact_scout_field_page,compact_scout_field_table
        for page in (dict(items=[dict(id='a',type='MATRIX',dataset=dict(id='d'))]),
                     dict(items=[dict(id='a',type='MATRIX')]),dict(items=[])):
            self.assertEqual(compact_scout_field_table(page),compact_scout_field_page(page))

    def test_independent_scout_preview_evidence_is_owner_bound_and_survives_final_validation(self):
        from unittest.mock import patch
        import hashlib
        import wqb.research_tool_service as service
        task=dict(status='running',input_sha256='a'*64,
                  identity=dict(config=dict(independent_tasks_version=1,scout_fork_limit=2),scope={}))
        draft={'hypothesis':'PRIVATE_DRAFT','extension':{'template':'x'}}
        def evaluate(directory,op,args):
            if 'scout_draft' in args:
                return dict(valid=False,diagnostics=[
                    dict(code='ScoutEconomicExtensionRejected',message='PRIVATE_DIAGNOSTIC'),
                    dict(code='not a code PRIVATE')])
            return dict(valid=True)
        with TemporaryDirectory() as d, patch(
                'wqb.retrieval_research_planning.read_design_task',return_value=task), patch(
                'wqb.retrieval_research_planning._query_design_task_local',side_effect=evaluate) as evaluator:
            root=Path(d)
            with service.local_tool_service(root,task) as budget:
                preview=service.request_tool(root,'validate',{'scout_draft':draft},origin='mcp')
                self.assertFalse(preview['valid'])
                self.assertNotIn('scout_preview',preview)
                first=json.loads((root/service.PROGRESS_PATH).read_text())
                evidence=first['scout_preview']
                self.assertEqual(evidence,dict(status='invalid',
                    draft_sha256=hashlib.sha256(json.dumps(draft,ensure_ascii=False,allow_nan=False,
                        sort_keys=True,separators=(',',':')).encode()).hexdigest(),
                    diagnostic_codes=['ScoutEconomicExtensionRejected']))
                with self.assertRaisesRegex(ValueError,'one Scout draft preview'):
                    service.request_tool(root,'validate',{'scout_draft':{}},origin='mcp')
                final=service.request_tool(root,'validate',{'answer':{}},origin='worker_final_validation')
                self.assertTrue(final['valid'])
                saved=(root/service.PROGRESS_PATH).read_text()
                progress=json.loads(saved)
                self.assertEqual(progress['input_sha256'],task['input_sha256'])
                self.assertEqual(progress['scout_preview'],evidence)
                self.assertEqual(evaluator.call_count,2)
                self.assertNotIn('PRIVATE',saved)
                self.assertFalse((root/service.DIAGNOSTICS_PATH).exists())

    def test_charged_scout_preview_with_no_verdict_is_unknown(self):
        budget=ToolBudget(dict(max_queries=4,max_validations=2,max_returned_bytes=512),scout_preview_only=True)
        with self.assertRaisesRegex(ValueError,'response_budget_exhausted'):
            budget.execute('validate',{'scout_draft':{}},lambda *_:dict(valid=True,padding='x'*1000),origin='mcp')
        self.assertEqual(budget.scout_preview['status'],'unknown')
        self.assertEqual(budget.scout_preview['diagnostic_codes'],[])
        self.assertEqual(budget.charged_queries_by_origin,{'mcp':{'validate':1}})

    def test_transient_progress_write_failure_returns_charged_result_without_replaying_query(self):
        from unittest.mock import patch
        import wqb.research_tool_service as service
        task=dict(status='running',input_sha256='a'*64,
                  identity=dict(config=dict(independent_tasks_version=1,scout_fork_limit=2),scope={}))
        import os
        writer=os.replace
        failures=[]
        def fail_once(source,path):
            if Path(path).name=='progress.json' and json.loads(Path(source).read_bytes()).get('stage')=='planning' and not failures:
                failures.append(True)
                error=PermissionError('simulated locked progress file')
                error.winerror=5
                raise error
            return writer(source,path)
        with TemporaryDirectory() as d, patch(
                'wqb.retrieval_research_planning.read_design_task',return_value=task), patch(
                'wqb.retrieval_research_planning._query_design_task_local',
                return_value={'text':'bounded method'}) as evaluator, patch('wqb.atomic_publication.os.replace',side_effect=fail_once):
            root=Path(d)
            with service.local_tool_service(root,task) as budget:
                try:
                    reply=service.request_tool(root,'skill',{},origin='worker_preload')
                except EOFError:
                    self.fail('progress publication failure disconnected the tool client')
                self.assertEqual(reply['text'],'bounded method')
                self.assertEqual(budget.queries,1)
                self.assertEqual(evaluator.call_count,1)
                self.assertEqual(json.loads((root/service.PROGRESS_PATH).read_text())['queries'],1)
                self.assertEqual(failures,[True])

    def test_persistent_progress_failure_returns_explicit_fatal_error_without_replaying(self):
        from unittest.mock import patch
        import wqb.research_tool_service as service
        task=dict(status='running',input_sha256='b'*64,
                  identity=dict(config=dict(independent_tasks_version=1,scout_fork_limit=2),scope={}))
        import os
        writer=os.replace
        def inaccessible(source,path):
            if Path(path).name=='progress.json' and json.loads(Path(source).read_bytes()).get('stage')=='planning':
                error=PermissionError('simulated persistent progress lock')
                error.winerror=5
                raise error
            return writer(source,path)
        with TemporaryDirectory() as d, patch(
                'wqb.retrieval_research_planning.read_design_task',return_value=task), patch(
                'wqb.retrieval_research_planning._query_design_task_local',
                return_value={'text':'bounded method'}) as evaluator, patch('wqb.atomic_publication.os.replace',side_effect=inaccessible):
            root=Path(d)
            with service.local_tool_service(root,task) as budget:
                try:
                    with self.assertRaisesRegex(RuntimeError,'progress publication failed'):
                        service.request_tool(root,'skill',{},origin='worker_preload')
                except EOFError:
                    self.fail('persistent progress failure was lost as EOFError')
                self.assertEqual(budget.queries,1)
                self.assertEqual(evaluator.call_count,1)

    def test_diagnostics_are_bounded_and_do_not_copy_raw_arguments(self):
        from wqb.research_tool_service import record_tool_diagnostic, DIAGNOSTICS_PATH
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index in range(70):
                record_tool_diagnostic(root, 'compile', {'expression': {'private': 'RAW'}},
                    {'result': {'valid': False, 'diagnostics': [dict(code='type_error', path='args.0', message='bad')] }},
                    dict(queries=index), .01)
            saved = (root / DIAGNOSTICS_PATH).read_text(encoding='utf-8')
            rows = json.loads(saved)['records']
            self.assertEqual(len(rows), 32)
            self.assertEqual(rows[-1]['diagnostics'][0]['code'], 'type_error')
            self.assertEqual(rows[-1]['status'], 'invalid')
            self.assertNotIn('RAW', saved)
            self.assertLess(len(saved.encode('utf-8')), 64000)

    def test_worker_preload_retains_observation_conflicts_and_reserves_tool_bytes(self):
        from wqb.research_tool_service import compact_worker_preload, _bytes
        from copy import deepcopy
        fields=[dict(id=f'f{i}',dataset=dict(id='d',name='dataset'),
            type='MATRIX',description='d'*600,extra='metadata'*100,region='FICTION') for i in range(24)]
        fields[-1]=dict(fields[0],extra='different hidden metadata')
        ops=[dict(name=f'op{i}',definition=f'op{i}(x)',scope=['REGULAR'],
            category='Arithmetic',description='operator facts '*80) for i in range(35)]
        raw=[('get_datafields',dict(items=fields,scope={'region':'FICTION'})),
             ('get_operators',dict(items=ops,scope={'region':'FICTION'}))]
        copies=deepcopy(raw)
        budget=ToolBudget(dict(max_queries=12,max_validations=4,max_returned_bytes=32768),scout_preview_only=True)
        for op,page in raw:
            compact=compact_worker_preload(op,page)
            budget.execute(op,{},lambda *_:compact,origin='worker_preload')
            self.assertLess(len(_bytes(compact)),len(_bytes(page))//2)
        self.assertEqual(raw,copies)
        self.assertLess(budget.returned_bytes,16000)
        self.assertGreater(sum(len(_bytes(page)) for _,page in raw),32768)
        f=compact_worker_preload(*raw[0])['items']
        self.assertEqual(f[0]['description'],fields[0]['description'][:140])
        self.assertNotEqual(f[0]['observation_sha256'],f[-1]['observation_sha256'])
        self.assertEqual(f[0]['observation_sha256'],
            compact_worker_preload('get_datafields',dict(items=[fields[0]]))['items'][0]['observation_sha256'])
        receipt=budget.execute('validate',{'scout_draft':{}},lambda *_:dict(valid=True),origin='mcp')
        self.assertTrue(receipt['valid'])
        self.assertEqual(budget.queries,3)

    def test_scoped_final_verdict_fits_after_realistic_near_exhausted_preloads(self):
        # Reproduction: the EUR feedback preview was valid with 702 bytes
        # remaining; only the redundant full final response failed.
        from wqb.research_tool_service import _bytes
        budget=ToolBudget(dict(max_queries=12,max_validations=4,max_returned_bytes=32768),
                          scout_preview_only=True)
        budget.returned_bytes=32066
        budget.queries=6
        budget.validations=1
        called=[]
        def full_validation(op,args):
            called.append((op,args))
            return dict(valid=True,validated_kind='tree',diagnostics=[],
                        annotation_context={'facts':'x'*16000},
                        scout_expansion=dict(kind='new_economic_measurement'))
        reply=budget.execute('validate',dict(answer={}),full_validation,origin='worker_final_validation')
        self.assertEqual(called,[('validate',dict(answer={}))])
        self.assertTrue(reply['valid'])
        self.assertNotIn('annotation_context',reply)
        self.assertEqual(budget.returned_bytes,32066+len(_bytes(reply)))
        self.assertLessEqual(budget.returned_bytes,32768)
        self.assertEqual(budget.validations,2)

    def test_model_lookup_cannot_spend_reserved_final_verdict_bytes(self):
        from wqb.research_tool_service import _bytes
        budget=ToolBudget(dict(max_queries=12,max_validations=4,max_returned_bytes=32768),
                          scout_preview_only=True)
        budget.returned_bytes=32000
        with self.assertRaisesRegex(ValueError,'response_budget_exhausted'):
            budget.execute('get_datafields',{},lambda *_:dict(text='x'*400),origin='mcp')
        self.assertEqual(budget.returned_bytes,32000)
        reply=budget.execute('validate',dict(answer={}),lambda *_:dict(valid=False,
            diagnostics=[dict(code='ScoutEconomicExtensionRejected',message='说明'*2000)]),
            origin='worker_final_validation')
        self.assertFalse(reply['valid'])
        self.assertEqual(reply['diagnostics'][0]['code'],'ScoutEconomicExtensionRejected')
        self.assertLessEqual(budget.returned_bytes,32768)
        self.assertEqual(budget.returned_bytes,32000+len(_bytes(reply)))

    def test_broker_near_byte_limit_still_independently_checks_final_draft(self):
        from unittest.mock import patch
        import wqb.research_tool_service as service
        task=dict(status='running',input_sha256='a'*64,
            identity=dict(config=dict(independent_tasks_version=1,scout_fork_limit=5,
                retrieval_max_queries=12,retrieval_max_validations=4,retrieval_max_returned_bytes=32768),scope={}))
        calls=[]
        def evaluate(directory,op,args):
            calls.append((op,args))
            if op=='skill':
                return dict(text='x'*31300)
            if 'scout_draft' in args:
                return dict(valid=True,diagnostics=[])
            return dict(valid=True,annotation_context={'large':'x'*10000},diagnostics=[])
        with TemporaryDirectory() as d, patch(
            'wqb.retrieval_research_planning.read_design_task',return_value=task), patch(
            'wqb.retrieval_research_planning._query_design_task_local',side_effect=evaluate):
            root=Path(d)
            with service.local_tool_service(root,task) as budget:
                page=service.request_tool(root,'skill',{},origin='worker_preload')
                preview=service.request_tool(root,'validate',{'scout_draft':{}},origin='mcp')
                self.assertTrue(preview['valid'])
                final=service.request_tool(root,'validate',{'answer':{}},origin='worker_final_validation')
                self.assertTrue(final['valid'])
                self.assertNotIn('annotation_context',final)
                self.assertEqual(calls,[('skill',{}),('validate',{'scout_draft':{}}),('validate',{'answer':{}})])
                self.assertEqual(budget.returned_bytes,sum(len(service._bytes(x)) for x in (page,preview,final)))
                self.assertLessEqual(budget.returned_bytes,32768)
                progress=json.loads((root/service.PROGRESS_PATH).read_text())
                self.assertEqual(progress['scout_preview']['status'],'valid')
                self.assertEqual(progress['charged_queries_by_origin']['worker_final_validation'],{'validate':1})

    def test_worker_preload_retains_coverage_and_truncation_for_compact_card(self):
        from wqb.research_tool_service import compact_worker_preload
        row=dict(id='sparse',dataset=dict(id='d'),type='VECTOR',coverage=.1963,dateCoverage=.9507,
                 description='D'*200)
        projected=compact_worker_preload('get_datafields',dict(items=[row]))['items'][0]
        self.assertEqual(projected['coverage'],.1963)
        self.assertEqual(projected['dateCoverage'],.9507)
        self.assertTrue(projected['description_truncated'])
        self.assertEqual(projected['description'],'D'*140)
        self.assertEqual(row['description'],'D'*200)

    def test_cumulative_queries_and_validations_are_enforced(self):
        budget = ToolBudget(dict(max_queries=3, max_validations=1, max_returned_bytes=1000))
        evaluate = lambda *_: {'valid': True}
        budget.execute('validate', {}, evaluate)
        with self.assertRaisesRegex(ValueError, 'validation_budget_exhausted'):
            budget.execute('validate', {}, evaluate)
        budget.execute('fields', {}, evaluate)
        budget.execute('operators', {}, evaluate)
        with self.assertRaisesRegex(ValueError, 'query_budget_exhausted'):
            budget.execute('fields', {}, evaluate)

    def test_cumulative_bytes_do_not_truncate_evidence(self):
        budget = ToolBudget(dict(max_queries=3, max_validations=1, max_returned_bytes=512))
        first = budget.execute('fields', {}, lambda *_: {'x': 'a'})
        used = first['tool_budget']['returned_bytes']
        with self.assertRaisesRegex(ValueError, 'response_budget_exhausted'):
            budget.execute('source', {}, lambda *_: {'full': 'x' * 500})
        self.assertEqual(budget.returned_bytes, used)

    def test_returned_bytes_include_exact_metadata_bytes(self):
        budget = ToolBudget(dict(max_queries=3, max_validations=1, max_returned_bytes=5000))
        used = 0
        for operation in ['fields', 'validate', 'source']:
            reply = budget.execute(operation, {}, lambda *_: {'text': 'bounded'})
            used += len(json.dumps(reply, ensure_ascii=False, allow_nan=False,
                                   separators=(',', ':')).encode('utf-8'))
            self.assertEqual(reply['tool_budget']['returned_bytes'], used)

    def test_source_rows_bytes_and_elapsed_are_distinct_measurements(self):
        budget = ToolBudget(dict(max_queries=3, max_validations=1, max_returned_bytes=5000))
        result = budget.execute('source', {}, lambda *_: dict(items=[dict(excerpt='text')]))
        counts = result['tool_budget']
        self.assertEqual(counts['rows_returned'], 1)
        self.assertEqual(counts['source_bytes'], 4)
        self.assertGreaterEqual(counts['elapsed_seconds'], 0)
        self.assertNotIn('tokens', counts)

    def test_scout_model_preview_is_single_exact_draft_but_final_validation_reserved(self):
        budget=ToolBudget(dict(max_queries=8,max_validations=4,max_returned_bytes=10000),scout_preview_only=True)
        result=lambda *_:dict(valid=True)
        for op,args in [('contract',{}),('compile',{}),('validate',dict(answer={}))]:
            with self.subTest(op=op),self.assertRaises(ValueError):
                budget.execute(op,args,result,origin='mcp')
        self.assertEqual(budget.queries,0)
        first=budget.execute('validate',dict(scout_draft={}),result,origin='mcp')
        with self.assertRaisesRegex(ValueError,'one Scout draft preview'):
            budget.execute('validate',dict(scout_draft={}),result,origin='mcp')
        final=budget.execute('validate',dict(answer={}),result,origin='worker_final_validation')
        resource=budget.execute('get_datafields',{},lambda *_:dict(items=[]),origin='mcp')
        self.assertEqual(budget.validations,2)
        self.assertEqual(budget.queries,3)
        from wqb.research_tool_service import _bytes
        self.assertEqual(budget.returned_bytes_by_origin,{'mcp':{'validate':len(_bytes(first)),
            'get_datafields':len(_bytes(resource))},'worker_final_validation':{'validate':len(_bytes(final))}})
        self.assertNotIn('returned_bytes_by_origin',resource['tool_budget'])

    def test_origin_counts_track_charges_not_budget_rejections_or_model_bytes(self):
        budget = ToolBudget(dict(max_queries=3, max_validations=2, max_returned_bytes=5000))
        result = budget.execute('validate', {}, lambda *_: {'valid': True}, origin='mcp')
        self.assertNotIn('charged_queries_by_origin', result['tool_budget'])
        with self.assertRaisesRegex(ValueError, 'bad draft'):
            def invalid(*_):
                raise ValueError('bad draft')
            budget.execute('validate', {}, invalid, origin='worker_final_validation')
        with self.assertRaisesRegex(ValueError, 'validation_budget_exhausted'):
            budget.execute('compile', {}, lambda *_: {}, origin='cli')
        budget.execute('fields', {}, lambda *_: {}, origin='worker_preload')
        self.assertEqual(budget.charged_queries_by_origin,
            {'mcp': {'validate': 1}, 'worker_final_validation': {'validate': 1},
             'worker_preload': {'fields': 1}})
        self.assertEqual(budget.queries, 3)
