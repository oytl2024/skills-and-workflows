"""Fictional measured receipts: no model or WQ activity."""
import unittest

from wqb.cli import simulation_identity_hash


SCOPE = dict(instrument_type='EQUITY',region='USA',universe='TOP3000',delay=1)
SETTINGS = dict(instrumentType='EQUITY',region='USA',universe='TOP3000',delay=1,decay=0)
PERIOD = dict(start='2014-01-01',end='2023-12-29')


def arm(expression, fields, sharpe, fitness, **extra):
    return dict(status='CHECKED', expression=expression,alpha_id='fictional-'+simulation_identity_hash(expression,SETTINGS)[:12],
        expression_hash=simulation_identity_hash(expression,SETTINGS), settings=SETTINGS,
        scope=SCOPE, measurement_period=PERIOD, test_period=PERIOD,
        metrics=dict(sharpe=sharpe,fitness=fitness), hard_pass=False,
        failed=[],pending=[],bindings={str(i):dict(dataset_id=d,field_id=f) for i,(d,f) in enumerate(fields)}, **extra)


def pair(a,b,outcome='accepted'):
    return dict(baseline=a,measured_child=b,outcome=outcome)


class ResourceFeedbackTests(unittest.TestCase):
    def test_counts_new_resources_once_and_never_rewards_negative_or_unknown(self):
        from wqb.resource_feedback import summarize, resource_order, valid_feedback
        a=arm('rank(a)', [('old','a')],-.4,-.2)
        b=arm('multiply(rank(a),b)', [('old','a'),('news','b')],-.2,-.1)
        c=arm('subtract(rank(a),c)', [('old','a'),('earn','c')],1.2,.8)
        d=arm('subtract(rank(a),d)', [('old','a'),('earn','d')],1.4,.9)
        partial=arm('rank(z)', [('private','z')],9,9)
        partial['status']='PENDING'
        wrong=arm('rank(x)', [('other','x')],9,9)
        wrong['measurement_period']={'start':'2015-01-01','end':'2023-12-29'}
        feedback=summarize([pair(a,b),pair(a,b),pair(a,c),pair(a,d),pair(a,partial),pair(a,wrong)], SCOPE,SETTINGS,PERIOD,0)
        self.assertTrue(valid_feedback(feedback))
        self.assertEqual(feedback['pairs'],3)
        stats={row[0]:row[1:] for row in feedback['datasets']}
        self.assertEqual(stats['old'],[4,0,0,0,170])
        self.assertEqual(stats['news'],[1,1,0,0,0])
        self.assertEqual(stats['earn'],[2,2,2,0,170])
        self.assertNotIn('private',stats)
        self.assertNotIn('other',stats)
        ops={row[0]:row[1:] for row in feedback['operators']}
        self.assertEqual(ops['multiply'],[1,1,0,0,0])
        self.assertEqual(ops['subtract'],[2,2,2,0,170])
        self.assertEqual(resource_order(['earn','news','cold','old'],feedback,'datasets')[:2],['earn','cold'])
        self.assertEqual(set(resource_order(['earn','news','cold','old'],feedback,'datasets')),{'earn','news','cold','old'})

    def test_rotation_without_positive_evidence_and_fields_without_binding_are_unknown(self):
        from wqb.resource_feedback import summarize, resource_order
        a=arm('rank(a)', [('d','a')],.2,.1)
        b=arm('rank(b)', [],.1,.05)
        f0=summarize([pair(a,b,'rejected')], SCOPE,SETTINGS,PERIOD,0)
        f1=summarize([pair(a,b,'rejected')], SCOPE,SETTINGS,PERIOD,1)
        self.assertNotIn('b',str(f0['fields']))
        self.assertEqual(resource_order(['c','b','a'],f0,'datasets'),['a','b','c'])
        self.assertEqual(resource_order(['c','b','a'],f1,'datasets'),['b','c','a'])
        self.assertEqual(f0['pairs'],1)

    def test_absolute_quality_ranks_a_repeated_positive_parent_even_without_accepted_child(self):
        from wqb.resource_feedback import summarize,resource_order
        a=arm('rank(a)', [('quality','a')],1.2,.8)
        b=arm('ts_mean(a, 5)', [('quality','a')],1.1,.7)
        c=arm('rank(c)', [('weak','c')],-.2,-.1)
        d=arm('ts_mean(c, 5)', [('weak','c')],-.1,-.05)
        f=summarize([pair(a,b,'rejected'),pair(c,d,'rejected'),pair(a,b,'rejected')],SCOPE,SETTINGS,PERIOD,0)
        self.assertEqual(f['pairs'],2)
        self.assertEqual(resource_order(['weak','quality','unseen'],f,'datasets')[:2],['quality','unseen'])
        self.assertEqual(set(resource_order(['weak','quality','unseen'],f,'datasets')),{'quality','weak','unseen'})

    def test_quality_ranking_prefers_nearer_gate_over_tiny_positive_copy(self):
        from wqb.resource_feedback import summarize,resource_order
        a=arm('rank(a)', [('quality','a')],1.25,.85)
        b=arm('ts_mean(a, 5)', [('quality','a')],1.2,.8)
        c=arm('rank(c)', [('weak','c')],-.2,-.1)
        d=arm('rank(d)', [('tiny','d')],.02,.01)
        e=arm('rank(e)', [('tiny','e')],.03,.02)
        f=summarize([pair(a,b,'rejected'),pair(c,d),pair(c,e)],SCOPE,SETTINGS,PERIOD,0)
        self.assertEqual(resource_order(['tiny','quality','unknown'],f,'datasets')[:2],['quality','unknown'])

    def test_absolute_quality_sample_is_retrieved_exactly_without_expanding_the_card_budget(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import json
        from wqb.compact_tree import planning_context
        from wqb.research_tool_service import ToolBudget,compact_worker_preload
        from wqb.resource_feedback import summarize
        a=arm('rank(a)', [('quality','a')],1.2,.8)
        b=arm('ts_mean(a, 5)', [('quality','a')],1.1,.7)
        profile=summarize([pair(a,b,'rejected')],SCOPE,SETTINGS,PERIOD,0)
        limits=dict(max_queries=12,max_validations=4,max_returned_bytes=32768)
        rows=[dict(id='field'+str(i),dataset=dict(id='source'+str(i%4)),type='MATRIX',
                   category=dict(id='cat'+str(i%4)),description='explore') for i in range(24)]
        config=dict(retrieval_owner=dict(runs_root='unused'),**SCOPE,decay=0,neutralization='NONE',
            truncation=.08,pasteurization='ON',unit_handling='VERIFY',nan_handling='OFF',language='FASTEXPR')
        task=dict(brief=dict(scope=SCOPE,objective={},scout_fork_limit=5,tool_limits=limits,resource_feedback=profile),
                  identity=dict(config=config,scope=SCOPE))
        budget=ToolBudget(limits,scout_preview_only=True)
        calls=[]
        def get(op,args):
            calls.append((op,args.copy()))
            if op=='get_datafields' and args.get('dataset_id')=='quality':
                return dict(scope=SCOPE,items=[dict(id='a',dataset=dict(id='quality'),type='MATRIX',description='exact'),
                    dict(id='aa',dataset=dict(id='quality'),type='MATRIX',description='not exact')],count=2,next_offset=None)
            if op=='get_datafields': return dict(scope=SCOPE,items=rows,count=10000,next_offset=24)
            if op=='get_operators': return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])],count=1,next_offset=None)
            if op=='skill':return dict(text='method')
            self.fail(op)
        def query(op,args):return budget.execute(op,args,lambda op,args:compact_worker_preload(op,get(op,args)),origin='worker_preload')
        # Load lazy imports before patching so module-level aliases cannot retain the test mock.
        from wqb import account_identity_inventory, historical_exploration
        with TemporaryDirectory() as tmp,patch('wqb.research_tasks.task_for_root',return_value=(Path(tmp),{})),patch('wqb.cli.read_compact_identity_history',return_value={}):
            raw,aliases=planning_context(task,query)
        self.assertIn(('get_datafields',dict(dataset_id='quality',search='a',limit=6)),calls)
        self.assertIn(['quality','a'],aliases)
        self.assertNotIn(['quality','aa'],aliases)
        self.assertEqual(len(aliases),12)
        self.assertEqual(json.loads(raw)['resource_allocation']['measured_quality_card'],['quality','a',2,150])
        self.assertEqual(json.loads(raw)['remaining_model_returned_bytes'],32768-512-budget.returned_bytes)
        self.assertEqual(json.loads(raw)['remaining_model_lookups'],limits['max_queries']-1-len(calls))

    def test_exact_quality_selection_rotates_and_does_not_reoffer_current_fields(self):
        from wqb.resource_feedback import summarize,preferred_quality_field,valid_feedback
        a=arm('rank(a)', [('quality','a')],1.2,.8)
        b=arm('ts_mean(a, 5)', [('quality','a')],1.1,.7)
        low=arm('rank(b)', [('weak','b')],-.2,-.1)
        worse=arm('ts_mean(b, 5)', [('weak','b')],-.1,-.05)
        comparisons=[pair(a,b,'rejected'),pair(low,worse,'rejected')]
        f=summarize(comparisons,SCOPE,SETTINGS,PERIOD,0)
        self.assertEqual(preferred_quality_field(f,[]),('quality','a'))
        self.assertIsNone(preferred_quality_field(f,[('quality','a')]))
        self.assertIsNone(preferred_quality_field(summarize(comparisons,SCOPE,SETTINGS,PERIOD,1),[]))
        f['fields'][0][5]=100000
        self.assertFalse(valid_feedback(f))
        self.assertIsNone(preferred_quality_field(f,[]))

    def test_feedback_is_not_a_gate_and_malformed_profile_uses_catalog_order(self):
        from wqb.resource_feedback import resource_order
        self.assertEqual(resource_order(['c','a','b'],{'bad':True},'operators'),['c','a','b'])

    def test_normal_scoped_history_uses_only_completed_autonomous_comparisons(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb import console_start, console_api, research_task_console, preplanned_start
        from wqb.historical_exploration import workspace_scout_feedback
        a=arm('rank(a)', [('old','a')],.1,.1)
        b=arm('multiply(rank(a),b)', [('old','a'),('news','b')],.3,.2)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def task(name,status='completed_no_candidate'):
                run=root/'research_tasks'/name/'runs'
                return dict(task_id=name,status=status,runs_root=str(run),group_dir=str(run/'research_groups'/'g'))
            rows=[task('stopped','stopped'),task('injected'),task('good')]
            def start(run):
                config=dict(ai_executor='codex',scout_launch=True,measurement_period=PERIOD)
                if run.parent.name=='injected':
                    config['planning_contrast']={}
                return dict(status='completed',passed=True,group_dir=str(run/'research_groups'/'g'),
                            group_dispatch=dict(status='acknowledged'),preplanned_config=config)
            node=dict(state='finished',comparison=pair(a,b)|{'submission_qualified':False})
            with patch('wqb.research_tasks.list_tasks',return_value=rows), \
                 patch('wqb.console_start.read_start_request',side_effect=start), \
                 patch('wqb.research_group.read_group',return_value=dict(scout_launch=True,lanes=[dict(run_id='lane')])), \
                 patch('wqb.console_api._lane',return_value=dict(status='completed',stage='complete',nodes=[node])):
                _,profile=workspace_scout_feedback(root,SCOPE,PERIOD,SETTINGS)
            self.assertEqual(profile['cursor'],3)
            self.assertEqual(profile['pairs'],1)
            self.assertEqual({row[0] for row in profile['datasets']},{'old','news'})
            with patch('wqb.research_tasks.list_tasks',return_value=rows), \
                 patch('wqb.console_start.read_start_request',side_effect=start), \
                 patch('wqb.research_group.read_group',return_value=dict(scout_launch=True,lanes=[dict(run_id='lane')])), \
                 patch('wqb.console_api._lane',return_value=dict(status='completed',stage='complete',nodes=[node|{'comparison':{'baseline':a|{'settings':None},'measured_child':b,'submission_qualified':False}},None])):
                recent,empty=workspace_scout_feedback(root,SCOPE,PERIOD,SETTINGS)
            self.assertIsNone(recent)
            self.assertEqual(empty['pairs'],0)

    def test_feedback_operator_sampling_retains_category_diversity_and_no_whitelist(self):
        from wqb.compact_tree import _review_operator_sample
        from wqb.resource_feedback import summarize
        f=summarize([],SCOPE,SETTINGS,PERIOD,1)
        rows=[dict(name=name,definition=name+'(x)',scope=['REGULAR'],category=cat)
            for name,cat in [('a','cross'),('b','cross'),('c','time'),('d','time'),('e','logic')]]
        rows.append(dict(name='bad',definition='bad(x)',scope=['COMBO'],category='logic'))
        sample=_review_operator_sample(dict(items=rows),limit=3,feedback=f)
        self.assertEqual(len({row['category'] for row in sample}),3)
        self.assertNotIn('bad',[row['name'] for row in sample])
        self.assertEqual([row['name'] for row in _review_operator_sample(dict(items=rows),limit=5,feedback=f)],['b','c','e','a','d'])

    def test_normal_model_context_uses_ranked_fields_and_operators_without_extra_queries(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        a=arm('rank(a)', [('old','a')],.1,.1)
        b=arm('subtract(rank(a),b)', [('old','a'),('earn','b')],.4,.3)
        c=arm('subtract(rank(a),c)', [('old','a'),('earn','c')],.5,.4)
        profile=summarize([pair(a,b),pair(a,c)],SCOPE,SETTINGS,PERIOD,0,pages={'fields':dict(offset=0,limit=24,returned=24,count=70,next_offset=24)})
        fields=[dict(id=field,dataset=dict(id=ds),type='MATRIX',description=field)
                for ds,field in [('old','a'),('earn','b'),('earn','c'),('cold','w')]]
        fields += [dict(id='extra'+str(i),dataset=dict(id='old'),type='MATRIX',description='extra') for i in range(20)]
        operators=[dict(name='op'+str(i),definition='op'+str(i)+'(x)',scope=['REGULAR'],category='cat'+str(i%4))
                   for i in range(19)]
        operators.append(dict(name='subtract',definition='subtract(x,y)',scope=['REGULAR'],category='cat0'))
        config=dict(retrieval_owner=dict(runs_root='unused'),**SCOPE,decay=0,neutralization='NONE',
            truncation=.08,pasteurization='ON',unit_handling='VERIFY',nan_handling='OFF',language='FASTEXPR')
        brief=dict(scope=SCOPE,objective={},scout_fork_limit=2,tool_limits=dict(max_queries=4),
                   resource_feedback=profile)
        # Load module-level imports before patching the historical ledger reader.
        from wqb import account_identity_inventory, historical_exploration
        calls=[]
        def query(op,args):
            calls.append((op,args))
            if op=='get_datafields': return dict(scope=SCOPE,items=fields)
            if op=='get_operators': return dict(scope=SCOPE,items=operators)
            return dict(text='method')
        with TemporaryDirectory() as tmp, patch('wqb.research_tasks.task_for_root',return_value=(Path(tmp),{})), \
             patch('wqb.cli.read_compact_identity_history',return_value={}):
            wire,aliases=planning_context(dict(brief=brief,identity=dict(config=config,scope=SCOPE)),query)
        data=json.loads(wire)
        self.assertEqual(aliases[0][0],'earn')
        self.assertEqual(aliases[1][0],'cold')
        self.assertEqual(data['signatures'][0],'subtract(x,y)')
        self.assertLessEqual(len(data['signatures']),16)
        self.assertEqual([op for op,args in calls],['get_datafields','get_operators','skill'])
        self.assertEqual(calls[0][1].get('offset'),24)
        self.assertIn('resource_allocation',data)
        self.assertNotIn('resource_feedback',data)

    def test_catalog_rotation_uses_only_previous_verified_page_bounds(self):
        from wqb.resource_feedback import observed_page, summarize, next_page_offset
        first=observed_page(dict(items=[{}]*24,count=70,next_offset=24),dict(limit=24))
        self.assertEqual(first,dict(offset=0,limit=24,returned=24,count=70,next_offset=24))
        self.assertIsNone(observed_page(dict(items=[{}]*20,count=70,next_offset=24),dict(limit=24)))
        self.assertIsNone(observed_page(dict(items=[{}]*24,count=70,next_offset=24),
                                       dict(limit=24,dataset_id='filtered')))
        f=summarize([],SCOPE,SETTINGS,PERIOD,1,pages={'fields':first})
        self.assertEqual(next_page_offset(f,'fields'),24)
        last=observed_page(dict(items=[{}]*22,count=70,next_offset=None),dict(limit=24,offset=48))
        self.assertEqual(next_page_offset(summarize([],SCOPE,SETTINGS,PERIOD,1,pages={'fields':last}),'fields'),0)
        self.assertEqual(next_page_offset(summarize([],SCOPE,SETTINGS,PERIOD,1),'fields'),0)

    def test_previous_page_and_offered_cards_require_a_bound_matching_checkpoint(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib,json
        from wqb.resource_feedback import allocation_snapshot,previous_catalog_pages,summarize
        profile=summarize([],SCOPE,SETTINGS,PERIOD,1)
        page=dict(offset=0,limit=24,returned=24,count=70,next_offset=24)
        data=dict(scope=SCOPE,fields=[['d','signal','MATRIX','description']],
            signatures=['rank(x)'],resource_allocation=dict(pages={'fields':page}))
        offered=allocation_snapshot(data,profile)
        self.assertIsNotNone(offered)
        self.assertEqual(offered['fields'],[['d','signal']])
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            directory=root/'start_preflight/preplanned/owned/retrieval/lane-0/stages/ai/ai_checkpoint_runs/checkpoint/attempt'
            directory.mkdir(parents=True)
            source=directory/'input.json'
            source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
            receipt=directory/'planning_token_usage.json'
            row=dict(checkpoint_type='retrieval_research_plan',input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                     resource_allocation=offered,attempts=[dict(status='measured')])
            receipt.write_text(json.dumps(row))
            self.assertEqual(previous_catalog_pages(root,SCOPE),{'fields':page})
            self.assertIsNone(previous_catalog_pages(root,SCOPE|{'region':'EUR'}))
            source.write_text('{}')
            self.assertIsNone(previous_catalog_pages(root,SCOPE))

    def test_scope_rotation_keeps_older_dataset_page_after_other_regions(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb.historical_exploration import _recent_catalog_exposures
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            other=SCOPE|{'region':'EUR'}
            def task(name,scope):
                runs=root/'research_tasks'/name/'runs';runs.mkdir(parents=True)
                return dict(status='completed_no_candidate',selection=dict(scope=scope),runs_root=str(runs))
            tasks=[task('other'+str(i),other) for i in range(12)]+[task('latest',SCOPE),task('older',SCOPE)]
            field=dict(offset=48,limit=24,returned=24,count=10000,next_offset=72)
            operator=dict(offset=0,limit=35,returned=35,count=104,next_offset=35)
            dataset=dict(offset=0,limit=24,returned=24,count=291,next_offset=24)
            seen=[]
            def exposure(runs,scope):
                self.assertEqual(scope,SCOPE);seen.append(runs.parent.name)
                return {'fields':field,'operators':operator} if runs.parent.name=='latest' else {'datasets':dataset} if runs.parent.name=='older' else None
            config=dict(scout_launch=True,ai_executor='codex')
            with patch('wqb.console_start.read_start_request',return_value=dict(preplanned_config=config)),patch('wqb.resource_feedback.previous_catalog_pages',side_effect=exposure):
                pages=_recent_catalog_exposures(root,tasks,SCOPE)
            self.assertEqual(seen,['latest','older'])
            self.assertEqual(pages,dict(fields=field,operators=operator,datasets=dataset))

    def test_current_feedback_uses_earlier_owned_measured_pages_only(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib, json, os
        from wqb.resource_feedback import allocation_snapshot, previous_catalog_pages, summarize
        profile=summarize([],SCOPE,SETTINGS,PERIOD,1)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def receipt(directory, offset, stamp):
                directory.mkdir(parents=True)
                page=dict(offset=offset,limit=24,returned=24,count=120,next_offset=offset+24)
                data=dict(scope=SCOPE,fields=[['d','signal','MATRIX','desc']],signatures=['rank(x)'],
                          resource_allocation=dict(pages={'fields':page}))
                source=directory/'input.json'
                source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
                result=directory/'planning_token_usage.json'
                result.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan',
                    input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    resource_allocation=allocation_snapshot(data,profile),attempts=[dict(status='measured')])))
                os.utime(result, (stamp,stamp))
                return source,page
            tail='stages/ai/ai_checkpoint_runs/checkpoint/attempt'
            initial=root/'start_preflight/preplanned/owned/retrieval/lane-0'/tail
            lane=root/'lane-current/scout_rounds'
            other=root/'lane-other/scout_rounds'
            _,start=receipt(initial,0,100)
            src,prior=receipt(lane/'round-2'/tail,24,200)
            _,future=receipt(lane/'round-4'/tail,48,400)
            _,unrelated=receipt(other/'round-2'/tail,72,300)
            self.assertEqual(previous_catalog_pages(root,SCOPE,review_directory=lane/'round-3'),{'fields':prior})
            self.assertEqual(previous_catalog_pages(root,SCOPE),{'fields':future})
            src.write_text('{}')
            self.assertEqual(previous_catalog_pages(root,SCOPE,review_directory=lane/'round-3'),{'fields':start})
            self.assertIsNone(previous_catalog_pages(root,SCOPE,review_directory=root/'outside'))

    def test_wide_feedback_rotates_page_and_keeps_exact_parent_lookup(self):
        import json
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        profile=summarize([],SCOPE,SETTINGS,PERIOD,1,pages={
            'fields':dict(offset=0,limit=24,returned=24,count=70,next_offset=24),
            'operators':dict(offset=0,limit=35,returned=35,count=104,next_offset=35)})
        fields=[dict(id='new'+str(i),dataset=dict(id='dataset'+str(i%3)),type='MATRIX',description='new') for i in range(24)]
        ops=[dict(name='op'+str(i),definition='op'+str(i)+'(x)',scope=['REGULAR'],category='cat'+str(i%4)) for i in range(35)]
        parent=dict(id='signal',dataset=dict(id='old'),type='MATRIX',description='parent')
        config=dict(retrieval_review_owner=dict(mode='incremental_scout'))
        brief=dict(scope=SCOPE,objective=dict(scout_review=dict(parent=dict(fields=[['old','signal','MATRIX']]))),
            scout_fork_limit=5,tool_limits=dict(max_queries=6,max_returned_bytes=16384),resource_feedback=profile)
        calls=[]
        def query(op,args):
            calls.append((op,args.copy()))
            if op=='get_datafields':
                if args.get('dataset_id')=='old':
                    return dict(scope=SCOPE,items=[parent],count=1,next_offset=None)
                return dict(scope=SCOPE,items=fields,count=70,next_offset=48)
            if op=='get_operators':
                return dict(scope=SCOPE,items=ops,count=104,next_offset=70)
            self.fail('unexpected query')
        wire,aliases=planning_context(dict(brief=brief,identity=dict(config=config,scope=SCOPE)),query)
        self.assertIn(['old','signal'],aliases)
        self.assertEqual(len(aliases),4)
        self.assertEqual(calls[:2],[('get_datafields',dict(limit=24,offset=24)),('get_operators',dict(limit=35,offset=35))])
        self.assertEqual(len(calls),3)
        data=json.loads(wire)
        self.assertEqual(data['resource_allocation']['pages']['fields']['next_offset'],48)
        self.assertEqual(data['resource_allocation']['pages']['operators']['next_offset'],70)
        self.assertEqual(data['remaining_model_lookups'],2)

    def test_concentrated_feedback_page_gets_one_budgeted_distinct_dataset_sample(self):
        import json
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        from wqb.research_tool_service import ToolBudget, compact_worker_preload
        profile=summarize([],SCOPE,SETTINGS,PERIOD,0,pages={
            'datasets':dict(offset=0,limit=24,returned=24,count=70,next_offset=24)})
        # The current global page is all from one source, just like the observed EUR page.
        parent=dict(id='signal',dataset=dict(id='old'),type='MATRIX',description='parent')
        fields=[dict(id='same'+str(i),dataset=dict(id='old'),type='MATRIX',description='same') for i in range(23)]+[parent]
        datasets=[dict(id='old',category=dict(id='fundamental')),dict(id='fresh',category=dict(id='news'))]
        extra=[dict(id='event'+str(i),dataset=dict(id='fresh'),type='MATRIX',description='New event measure') for i in range(6)]
        limits=dict(max_queries=12,max_validations=4,max_returned_bytes=32768)
        budget=ToolBudget(limits,scout_preview_only=True)
        brief=dict(scope=SCOPE,objective=dict(scout_review=dict(parent=dict(fields=[['old','signal','MATRIX']]))),
            scout_fork_limit=5,tool_limits=limits,resource_feedback=profile)
        calls=[]
        def get(op,args):
            calls.append((op,args.copy()))
            if op=='get_datasets':
                return dict(scope=SCOPE,items=datasets,count=26,next_offset=None)
            if op=='get_operators':
                return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])],count=1,next_offset=None)
            if args.get('dataset_id')=='fresh':
                return dict(scope=SCOPE,items=extra,count=6,next_offset=None)
            return dict(scope=SCOPE,items=fields,count=10000,next_offset=24)
        def query(op,args):
            return budget.execute(op,args,lambda op,args:compact_worker_preload(op,get(op,args)),origin='worker_preload')
        raw,aliases=planning_context(dict(brief=brief,identity=dict(config=dict(retrieval_review_owner=dict(mode='incremental_scout')),scope=SCOPE)),query)
        data=json.loads(raw)
        self.assertIn(['old','signal'],aliases)
        self.assertTrue(any(dataset=='fresh' for dataset,_ in aliases))
        self.assertEqual(len(aliases),4)
        self.assertIn(('get_datasets',dict(limit=24,offset=24)),calls)
        self.assertIn(('get_datafields',dict(dataset_id='fresh',limit=6)),calls)
        self.assertEqual(data['resource_allocation']['pages']['datasets']['next_offset'],None)
        self.assertEqual(data['remaining_model_lookups'],limits['max_queries']-1-len(calls))
        self.assertEqual(data['remaining_model_returned_bytes'],32768-512-budget.returned_bytes)

    def test_category_skew_triggers_diversity_even_with_multiple_dataset_ids(self):
        import json
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        from wqb.research_tool_service import ToolBudget, compact_worker_preload
        feedback=summarize([],SCOPE,SETTINGS,PERIOD,0)
        parent=dict(id='signal',dataset=dict(id='old'),type='MATRIX',category=dict(id='analyst'))
        rows=[dict(id='a'+str(i),dataset=dict(id='source'+str(i%4)),type='MATRIX',category=dict(id='analyst')) for i in range(23)]+[parent]
        limits=dict(max_queries=12,max_validations=4,max_returned_bytes=32768)
        budget=ToolBudget(limits,scout_preview_only=True)
        task=dict(brief=dict(scope=SCOPE,objective=dict(scout_review=dict(parent=dict(fields=[['old','signal','MATRIX']]))),
            scout_fork_limit=5,tool_limits=limits,resource_feedback=feedback),identity=dict(config=dict(retrieval_review_owner=dict(mode='incremental_scout')),scope=SCOPE))
        calls=[]
        def evaluator(op,args):
            calls.append((op,args.copy()))
            if op=='get_datasets':
                # Ranking alone would prefer alphabetical analyst source; choose actual different category.
                return dict(scope=SCOPE,items=[dict(id='a_same',category=dict(id='analyst')),dict(id='z_news',category=dict(id='news'))],count=2,next_offset=None)
            if op=='get_operators':return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])],count=1,next_offset=None)
            if args.get('dataset_id')=='z_news':
                return dict(scope=SCOPE,items=[dict(id='event',dataset=dict(id='z_news'),type='MATRIX',category=dict(id='news'))],count=1,next_offset=None)
            return dict(scope=SCOPE,items=rows,count=10000,next_offset=24)
        def query(op,args):return budget.execute(op,args,lambda op,args:compact_worker_preload(op,evaluator(op,args)),origin='worker_preload')
        raw,aliases=planning_context(task,query)
        self.assertIn(('get_datafields',dict(dataset_id='z_news',limit=6)),calls)
        self.assertIn(['z_news','event'],aliases)
        self.assertIn(['old','signal'],aliases)
        self.assertEqual(json.loads(raw)['remaining_model_returned_bytes'],32768-512-budget.returned_bytes)

    def test_initial_sample_reserves_one_new_category_card_without_growing_context(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        from wqb.research_tool_service import ToolBudget,compact_worker_preload
        profile=summarize([],SCOPE,SETTINGS,PERIOD,0)
        limits=dict(max_queries=12,max_validations=4,max_returned_bytes=32768)
        budget=ToolBudget(limits,scout_preview_only=True)
        rows=[dict(id='field'+str(i),dataset=dict(id='a'+str(i)),type='MATRIX',category=dict(id='analyst')) for i in range(24)]
        config=dict(retrieval_owner=dict(runs_root='unused'),**SCOPE,decay=0,neutralization='NONE',truncation=.08,pasteurization='ON',unit_handling='VERIFY',nan_handling='OFF',language='FASTEXPR')
        task=dict(brief=dict(scope=SCOPE,objective={},scout_fork_limit=5,tool_limits=limits,resource_feedback=profile),identity=dict(config=config,scope=SCOPE))
        def get(op,args):
            if op=='get_datasets':return dict(scope=SCOPE,items=[dict(id='z',category=dict(id='news'))],count=1,next_offset=None)
            if op=='get_operators':return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])],count=1,next_offset=None)
            if op=='skill':return dict(text='method')
            if args.get('dataset_id')=='z':return dict(scope=SCOPE,items=[dict(id='event',dataset=dict(id='z'),type='MATRIX',category=dict(id='news'))],count=1,next_offset=None)
            return dict(scope=SCOPE,items=rows,count=10000,next_offset=24)
        def query(op,args):return budget.execute(op,args,lambda op,args:compact_worker_preload(op,get(op,args)),origin='worker_preload')
        with TemporaryDirectory() as tmp,patch('wqb.research_tasks.task_for_root',return_value=(Path(tmp),{})),patch('wqb.cli.read_compact_identity_history',return_value={}):
            _,aliases=planning_context(task,query)
        self.assertEqual(len(aliases),12)
        self.assertIn(['z','event'],aliases)

    def test_rotated_catalog_page_drift_recovers_within_existing_preload_budget(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from wqb import account_identity_inventory,historical_exploration
        from wqb.compact_tree import planning_context
        from wqb.resource_feedback import summarize
        profile=summarize([],SCOPE,SETTINGS,PERIOD,1,pages={'fields':dict(offset=0,limit=24,returned=24,count=70,next_offset=24)})
        config=dict(retrieval_owner=dict(runs_root='unused'),**SCOPE,decay=0,neutralization='NONE',
            truncation=.08,pasteurization='ON',unit_handling='VERIFY',nan_handling='OFF',language='FASTEXPR')
        brief=dict(scope=SCOPE,objective={},scout_fork_limit=2,tool_limits=dict(max_queries=4),
                   resource_feedback=profile)
        calls=[]
        def query(op,args):
            calls.append((op,args))
            if op=='get_datafields':
                return dict(scope=SCOPE,items=[] if args.get('offset') else
                    [dict(id='a',dataset=dict(id='d'),type='MATRIX',description='a')],count=1,next_offset=None)
            if op=='get_operators':
                return dict(scope=SCOPE,items=[dict(name='rank',definition='rank(x)',scope=['REGULAR'])])
            self.fail('drift recovery replaces optional method preload')
        with TemporaryDirectory() as tmp, patch('wqb.research_tasks.task_for_root',return_value=(Path(tmp),{})), \
             patch('wqb.cli.read_compact_identity_history',return_value={}):
            _,aliases=planning_context(dict(brief=brief,identity=dict(config=config,scope=SCOPE)),query)
        self.assertEqual(aliases,[['d','a']])
        self.assertEqual([op for op,_ in calls],['get_datafields','get_operators','get_datafields'])
        self.assertEqual(calls[0][1]['offset'],24)
        self.assertNotIn('offset',calls[2][1])

    def test_unknown_baseline_binding_does_not_create_false_novelty_and_same_source_new_field_counts(self):
        from wqb.resource_feedback import summarize
        missing=arm('rank(a)',[],.1,.1)
        child=arm('multiply(rank(a),b)', [('d','a'),('d','b')],.4,.3)
        f=summarize([pair(missing,child)],SCOPE,SETTINGS,PERIOD,0)
        self.assertEqual(f['datasets'],[['d',1,0,0,0,30]])
        known=arm('rank(a)', [('d','a')],.1,.1)
        f=summarize([pair(known,child)],SCOPE,SETTINGS,PERIOD,0)
        self.assertEqual(f['datasets'],[['d',2,1,1,0,40]])

    def test_failed_preflight_exposure_advances_catalog_without_quality_credit(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        import hashlib,json
        from wqb.historical_exploration import workspace_scout_feedback
        from wqb.resource_feedback import allocation_snapshot,summarize,next_page_offset
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def create_task(key,offset,status):
                run=root/'research_tasks'/key/'runs'
                directory=run/'start_preflight/preplanned/owned/retrieval/lane-0/stages/ai/ai_checkpoint_runs/checkpoint/attempt'
                directory.mkdir(parents=True)
                page=dict(offset=offset,limit=24,returned=24,count=100,next_offset=offset+24)
                data=dict(scope=SCOPE,fields=[['d','signal','MATRIX','description']],signatures=['rank(x)'],
                          resource_allocation=dict(pages={'fields':page}))
                profile=summarize([],SCOPE,SETTINGS,PERIOD,1)
                source=directory/'input.json';source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
                (directory/'planning_token_usage.json').write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan',
                    input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),resource_allocation=allocation_snapshot(data,profile),
                    attempts=[dict(status='measured')])))
                return dict(task_id=key,status=status,runs_root=str(run),group_dir=str(run/'research_groups'/'g'))
            rows=[create_task('newer',24,'failed'),create_task('older',0,'completed_no_candidate')]
            config=dict(scout_launch=True,ai_executor='codex',measurement_period=PERIOD)
            def request(run):
                return dict(status='cancelled' if run.parent.name=='newer' else 'completed',
                            passed=run.parent.name!='newer',preplanned_config=config,group_dir=str(run/'research_groups'/'g'),
                            group_dispatch=dict(status='acknowledged'))
            with patch('wqb.research_tasks.list_tasks',return_value=rows),patch('wqb.console_start.read_start_request',side_effect=request),patch('wqb.historical_exploration._completed_scout_views',return_value=[]):
                _,profile=workspace_scout_feedback(root,SCOPE,PERIOD,SETTINGS)
            self.assertEqual(profile['pairs'],0)
            self.assertEqual(next_page_offset(profile,'fields'),48)


class DescriptiveProbeFeedbackTests(unittest.TestCase):
    def test_scoped_descriptive_probes_rank_resources_without_faking_comparisons(self):
        from wqb.resource_feedback import summarize,resource_order,valid_feedback,preferred_quality_field
        a=arm('rank(a)', [('quality','a')],1.1,.65)
        b=arm('ts_delta(a,5)', [('quality','a')],1.2,.8)
        c=arm('rank(c)', [('weak','c')],-.5,-.2)
        invalid=arm('rank(x)', [('other','x')],2.,1.)
        invalid['measurement_period']={'start':'2015-01-01','end':'2024-01-01'}
        f=summarize([],SCOPE,SETTINGS,PERIOD,0,probes=[a,b,c,a,invalid])
        self.assertTrue(valid_feedback(f))
        self.assertEqual(f['pairs'],0)
        self.assertEqual(f['fields'],[])
        self.assertEqual(f['probe_observations'],3)
        stats={row[0]:row[1:] for row in f['probe_stats']['fields']}
        self.assertEqual(stats['quality/a'],[2,0,145])
        self.assertNotIn('other/x',stats)
        order=resource_order(['weak','quality','new'],f,'datasets')
        self.assertEqual(order[:2],['quality','new'])
        self.assertEqual(set(order),{'quality','new','weak'})
        self.assertEqual(preferred_quality_field(f,[]),('quality','a'))

    def test_reused_probe_parent_does_not_double_count_as_resource_quality(self):
        from wqb.resource_feedback import summarize,valid_feedback
        a=arm('rank(a)', [('quality','a')],.9,.5)
        b=arm('ts_delta(a,5)', [('quality','a')],1.1,.7)
        f=summarize([pair(a,b)],SCOPE,SETTINGS,PERIOD,0,probes=[a])
        self.assertTrue(valid_feedback(f))
        self.assertEqual(f['pairs'],1)
        self.assertEqual(f['probe_observations'],1)
        self.assertEqual(f['probe_stats']['fields'],[])

    def test_workspace_feedback_includes_verified_descriptive_observations(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from wqb.historical_exploration import workspace_scout_feedback
        a=arm('rank(a)', [('quality','a')],1.1,.65)
        b=arm('ts_delta(a, 5)', [('quality','a')],1.2,.8)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch('wqb.historical_exploration._recent_probe_observations',return_value=[a,b]) as reader:
                _,f=workspace_scout_feedback(root,SCOPE,PERIOD,SETTINGS)
                self.assertEqual(f['probe_observations'],2)
                self.assertEqual(f['pairs'],0)
                reader.assert_called_once()

    def test_probe_exposure_counts_are_distinct_and_scope_bound_not_quality(self):
        from wqb.resource_feedback import probe_exposure_counts
        a=arm('rank(a)', [('d','a')],-1.1,-.65)
        b=arm('ts_delta(a,5)', [('d','a')],1.2,.8)
        c=arm('rank(b)', [('d','b')],.3,.2)
        c['scope']=dict(SCOPE,region='EUR')
        self.assertEqual(probe_exposure_counts([a,a,b,c],SCOPE,SETTINGS,PERIOD),{'d/a':2})

    def test_probe_first_economic_round_advances_measured_catalog_rotation(self):
        import hashlib,json
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from wqb.resource_feedback import previous_catalog_pages,allocation_snapshot,summarize
        with TemporaryDirectory() as tmp:
            run=Path(tmp); lane=run/'lane-fixture';directory=lane/'scout_rounds'/'round-1'/'stages/ai/ai_checkpoint_runs/checkpoint/attempt'
            directory.mkdir(parents=True)
            page=dict(offset=0,limit=24,returned=24,count=100,next_offset=24)
            data=dict(scope=SCOPE,fields=[['d','signal','MATRIX','description']],signatures=['rank(x)'],
                      resource_allocation=dict(pages={'fields':page}))
            profile=summarize([],SCOPE,SETTINGS,PERIOD,1)
            source=directory/'input.json';source.write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan')))
            (directory/'planning_token_usage.json').write_text(json.dumps(dict(checkpoint_type='retrieval_research_plan',
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                resource_allocation=allocation_snapshot(data,profile),attempts=[dict(status='measured')])))
            (lane/'run_manifest.json').write_text(json.dumps(dict(start_snapshot=dict(probe_preparation_sha256='fixture'))))
            with patch('wqb.console_start.read_start_request',return_value=dict(preplanned_config=dict(deterministic_probe=True))):
                self.assertEqual(previous_catalog_pages(run,SCOPE,review_directory=lane/'scout_rounds'/'round-2'),{'fields':page})
