import unittest
from copy import deepcopy

from tests.test_expression_tools import call, field, literal


class CompactTreeTests(unittest.TestCase):
    def test_expand_aliases_nested_calls_literals_and_recipe(self):
        from wqb.compact_tree import expand_answer
        answer = {'designs': [dict(baseline=['rank', ['$', 0], {'rate': 2}],
                  treatment=['if_else', ['>', ['$', 0], 0], ['negate', ['$', 'd', 'signal']], 0],
                  repair_recipe={'rules': [dict(edit='wrap', template=['ts_mean', ['parent'], ['parameter']]) ]})]}
        before = deepcopy(answer)
        expanded = expand_answer(answer, [['d', 'signal']])
        self.assertEqual(answer, before)
        pair = expanded['designs'][0]
        self.assertEqual(pair['baseline'], call('rank', field(), rate=literal(2)))
        self.assertEqual(pair['treatment']['args'][0]['operator'], '>')
        self.assertEqual(pair['treatment']['args'][1]['operator'], 'negate')
        self.assertEqual(pair['repair_recipe']['rules'][0]['template']['args'],
                         [{'kind': 'parent'}, {'kind': 'parameter'}])
        self.assertEqual(expand_answer(expanded, []), expanded)

    def test_no_negative_index_or_unknown_alias(self):
        from wqb.compact_tree import expand_answer
        for key in (-1, 2, True, '0'):
            with self.assertRaises(ValueError):
                expand_answer({'designs': [dict(baseline=['$', key], treatment=field(), repair_recipe={})]},
                              [['d', 'signal']])


class ParentPreloadTests(unittest.TestCase):
    """Model-facing samples are not field authority; exact current bindings are."""

    scope=dict(instrument_type='EQUITY',region='FICTION',universe='OFFLINE',delay=1)

    def _task(self, parents, cap=12):
        return dict(brief=dict(scope=self.scope,plan_depth=1,max_width=1,
            scout_fork_limit=3,tool_limits=dict(max_queries=cap),
            objective=dict(scout_review=dict(parent=dict(fields=parents)))),
            identity=dict(config=dict(retrieval_review_owner=dict(mode='incremental_scout'))))

    def _rows(self, pair, kind='MATRIX'):
        dataset,field=pair
        return dict(dataset=dict(id=dataset),id=field,type=kind)

    def _query(self, rows, log):
        def query(op,args):
            log.append((op,deepcopy(args)))
            if op=='get_operators':
                return dict(scope=self.scope,items=[dict(name='rank',definition='rank(x)')])
            filtered=[row for row in rows if (not args.get('dataset_id') or row['dataset']['id']==args['dataset_id'])
                and (not args.get('search') or args['search'] in row['id'])]
            return dict(scope=self.scope,items=filtered[:args['limit']],count=len(filtered))
        return query

    def test_already_returned_parent_needs_no_extra_query(self):
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('d','x'))]
        _,aliases=planning_context(self._task([['d','x','MATRIX']]),self._query(rows,log))
        self.assertEqual(aliases,[['d','x']])
        self.assertEqual([op for op,_ in log],['get_datafields','get_operators'])

    def test_scout_projection_omits_single_fork_boilerplate_but_retains_resources(self):
        import json
        from wqb.compact_tree import planning_context
        log=[]
        parents=[['d','x','MATRIX']]
        task=self._task(parents)
        text,aliases=planning_context(task,self._query([self._rows(('d','x'))],log))
        facts=json.loads(text)
        self.assertFalse({'plan_depth','max_width','scout_instruction','review_budget'} & facts.keys())
        self.assertEqual(facts['objective']['scout_review']['parent']['fields'],parents)
        self.assertEqual(facts['scope'],self.scope)
        self.assertEqual(facts['fields'][0][:3],parents[0])
        self.assertEqual(facts['signatures'],['rank(x)'])
        self.assertEqual(facts['remaining_model_lookups'],9)
        self.assertEqual(aliases,[['d','x']])

    def test_feedback_uses_wider_catalog_but_only_three_diverse_novel_cards_and_eight_signatures(self):
        import json
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('d',f'same_{i}')) for i in range(10)]
        rows += [self._rows(('alpha','feature1')),self._rows(('beta','feature2')),
                 self._rows(('gamma','feature3')),self._rows(('d','parent'))]
        signatures=[dict(name=f'a{i}',definition=f'a{i}(x)',category='Arithmetic',scope=['REGULAR'])
                    for i in range(12)]
        signatures += [dict(name='decision',definition='decision(x,y,z)',category='Logical',scope=['REGULAR']),
                       dict(name='temporal',definition='temporal(x,d)',category='Time Series',scope=['REGULAR'])]
        def query(op,args):
            log.append((op,deepcopy(args)))
            returned = [row for row in rows if (not args.get('dataset_id') or
                row['dataset']['id']==args['dataset_id']) and (not args.get('search') or args['search'] in row['id'])]
            return dict(scope=self.scope,items=(returned if op=='get_datafields' else signatures)[:args['limit']])
        raw,aliases=planning_context(self._task([['d','parent','MATRIX']],cap=12),query)
        facts=json.loads(raw)
        self.assertEqual(len(log),2)
        self.assertGreater(log[0][1]['limit'],3)
        self.assertGreater(log[1][1]['limit'],8)
        self.assertEqual(set(map(tuple,aliases)),{('d','parent'),('alpha','feature1'),('beta','feature2'),('gamma','feature3')})
        self.assertLessEqual(len(facts['signatures']),8)
        self.assertIn('decision(x,y,z)',facts['signatures'])
        self.assertIn('temporal(x,d)',facts['signatures'])
        self.assertEqual(facts['remaining_model_lookups'],9)

    def test_scout_cards_keep_observed_coverage_without_an_eligibility_gate(self):
        import json
        from wqb.compact_tree import planning_context
        log=[]
        parent={**self._rows(('d','parent')), "coverage":.92, "dateCoverage":1.0,
                "description":"A"*200}
        sparse={**self._rows(('new','event'),"VECTOR"), "coverage":.003, "dateCoverage":.25}
        unknown={**self._rows(('other','unknown')), "coverage":"unknown"}
        text,aliases=planning_context(self._task([['d','parent','MATRIX']]),
                                    self._query([parent,sparse,unknown],log))
        cards={card[1]:card for card in json.loads(text)['fields']}
        self.assertEqual(cards['parent'][4],dict(coverage=.92,dateCoverage=1.0,description_truncated=True))
        self.assertEqual(cards['event'][4],dict(coverage=.003,dateCoverage=.25))
        self.assertEqual(len(cards['unknown']),4)
        self.assertIn(['new','event'],aliases)  # sparse observations can have valid economic uses
        self.assertEqual([op for op,_ in log],['get_datafields','get_operators'])

    def test_model_sees_exact_remaining_response_budget_and_preload_field_facts(self):
        import json
        from wqb.compact_tree import planning_context
        from wqb.research_tool_service import ToolBudget, compact_worker_preload
        task=self._task([['d','parent','MATRIX']],cap=6)
        task['brief']['tool_limits']['max_returned_bytes']=32768
        budget=ToolBudget(dict(max_queries=6,max_validations=4,max_returned_bytes=32768),scout_preview_only=True)
        fields=[dict(self._rows(('d','parent')),coverage=.84,dateCoverage=.95,description='P'*200)]
        def query(op,args):
            result=dict(scope=self.scope,items=fields if op=='get_datafields' else
                        [dict(name='rank',definition='rank(x)',scope=['REGULAR'])])
            return budget.execute(op,args,lambda *_:compact_worker_preload(op,result),origin='worker_preload')
        raw,aliases=planning_context(task,query)
        facts=json.loads(raw)
        self.assertEqual(facts['fields'][0][4],dict(coverage=.84,dateCoverage=.95,description_truncated=True))
        self.assertEqual(facts['remaining_model_returned_bytes'],32768-512-budget.returned_bytes)
        self.assertEqual(aliases,[['d','parent']])

    def test_minimum_cap_targets_known_parent_and_keeps_exploration_slot(self):
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('d2','x'),'VECTOR'),self._rows(('d','x'))]
        _,aliases=planning_context(self._task([['d','x','MATRIX']],cap=4),self._query(rows,log))
        self.assertEqual(aliases,[['d','x']])
        self.assertEqual(log[0],('get_datafields',dict(dataset_id='d',search='x',limit=12)))
        self.assertEqual(len(log),2)  # one active lookup + validation remain

    def test_missing_parent_at_minimum_cap_does_not_retry_or_start_model(self):
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('d','x_alt')),self._rows(('wrong','x'),'VECTOR')]
        with self.assertRaisesRegex(ValueError,'parent field not returned'):
            planning_context(self._task([['d','x','MATRIX']],cap=4),self._query(rows,log))
        self.assertEqual(len(log),2)

    def test_multiple_parent_fields_are_exact_and_bounded(self):
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('wrong','x'),'VECTOR'),self._rows(('d','x')),
              self._rows(('noise','n')),self._rows(('d2','y'),'GROUP')]
        parents=[['d','x','MATRIX'],['d2','y','GROUP']]
        _,aliases=planning_context(self._task(parents,cap=5),self._query(rows,log))
        self.assertIn(['d','x'],aliases)
        self.assertIn(['d2','y'],aliases)
        self.assertEqual(log[-1],('get_datafields',dict(dataset_id='d2',search='y',limit=12)))
        self.assertEqual(len(log),3)
        log=[]
        with self.assertRaisesRegex(ValueError,'lookup budget'):
            planning_context(self._task(parents,cap=4),self._query(rows,log))
        self.assertEqual(len(log),2)

    def test_scoped_type_conflict_rejected_in_sample_or_focused_response(self):
        from wqb.compact_tree import planning_context
        log=[]
        rows=[self._rows(('d','x'),'VECTOR'),self._rows(('unknown','y'))]
        with self.assertRaisesRegex(ValueError,'parent field type or scope changed'):
            planning_context(self._task([['d','x','MATRIX']]),self._query(rows,log))
        self.assertEqual(len(log),1)

    def test_scope_or_conflicting_parent_observations_fail_before_model(self):
        from wqb.compact_tree import planning_context
        parent=self._rows(('d','x'))
        with self.assertRaisesRegex(ValueError,'scope changed'):
            planning_context(self._task([['d','x','MATRIX']]),lambda op,args:
                dict(scope=dict(self.scope,delay=0),items=[parent]))
        log=[]
        with self.assertRaisesRegex(ValueError,'conflicting Scout parent field observations'):
            planning_context(self._task([['d','x','MATRIX']]),
                self._query([parent,dict(parent,description='conflicting descriptor')],log))
        self.assertEqual(len(log),1)
