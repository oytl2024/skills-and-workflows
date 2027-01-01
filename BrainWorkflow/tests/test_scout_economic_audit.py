import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from tests.test_model_schema_transport import fictional_scout_hypothesis
from wqb.scout_hypothesis import render_economic_hypothesis
from wqb.scout_economic_audit import validate_audit, build_audit_context

class EconomicAuditTests(unittest.TestCase):
    def test_fixed_variables_in_hypothesis_contract(self):
        hypothesis=fictional_scout_hypothesis('A measured economic channel')
        self.assertIn('Keep the original measured variables',render_economic_hypothesis(hypothesis))
        hypothesis.pop('fixed_variables')
        with self.assertRaises(ValueError):render_economic_hypothesis(hypothesis)

    def test_audit_contract_requires_a_falsifiable_independent_decision(self):
        reply=dict(verdict='pass',reason='Comparable firms and directional prediction match the graph',
                   fixed_variables_assessment='Original predictors held fixed',
                   falsifier_assessment='Opposing result rejects mechanism',
                   ablation='new_variable_only',ablation_reason='Differentiate independent new signal from interaction')
        self.assertEqual(validate_audit(reply),reply)
        for invalid in (dict(reply,verdict='approve_submission'),dict(reply,reason=''),
                        dict(reply,ablation='invent_formula'),dict(reply,tool='POST')):
            with self.assertRaises(ValueError):validate_audit(invalid)

    def test_audit_accepts_reasoned_multilingual_review_without_byte_trap(self):
        reply=dict(verdict='revise',reason='Need a sharper directional prediction',
                   fixed_variables_assessment='A bounded assessment of economic assumptions. '*20,
                   falsifier_assessment='Testable contrast: '+chr(0x7ecf)*350,
                   ablation='remove_interaction',ablation_reason='Separate the incremental interaction')
        self.assertEqual(validate_audit(reply),reply)
        with self.assertRaises(ValueError):
            validate_audit(dict(reply,reason='x'*4097))

    def test_economic_revision_feedback_is_valid_bounded_json(self):
        import json
        from wqb.scout_economic_audit import revision_diagnostic
        long_text=('\\'+chr(0x7ecf)+'"')*750
        reply=dict(verdict='revise',reason=long_text,fixed_variables_assessment=long_text,
                   falsifier_assessment=long_text,ablation='remove_interaction',ablation_reason=long_text)
        result=revision_diagnostic(reply)
        wire=json.dumps(dict(attempt=1,diagnostics=[result]),ensure_ascii=False)
        self.assertLess(len(wire.encode('utf-8')),4000)
        self.assertEqual(json.loads(wire)['diagnostics'][0]['ablation'],'remove_interaction')
        self.assertIn('[truncated;',result['fixed_variables_assessment'])
        with self.assertRaises(ValueError):revision_diagnostic(dict(reply,verdict='pass'))

    def test_audit_context_only_exact_draft_and_scoped_resource_cards(self):
        proposed=dict(action='fork',hypothesis=fictional_scout_hypothesis('Compare conditional return'),
            graph=dict(roles=[dict(meaning='New proxy',proxies=[dict(dataset='d',field='b')],projection='level')],
                       nodes=[dict(kind='role',index=0)],base=None,treatment=0),repair_recipe=None)
        context=build_audit_context(proposed,{'region':'USA'}, {'expression':'a','metrics':{'sharpe':.7},'fields':[['d','a','MATRIX']]},
            [{'dataset_id':'d','field_id':'a','field_type':'MATRIX','field_description':'Parent'},
             {'dataset_id':'d','field_id':'b','field_type':'MATRIX','field_description':'New observed field'},
             {'dataset_id':'d','field_id':'private','field_type':'MATRIX','field_description':'irrelevant'}])
        self.assertEqual(context['new_fields'],[['d','b']])
        self.assertNotIn('private',str(context))
        self.assertIn('New observed field',str(context))


    def test_audit_effective_trace_exposes_direction_without_guessing_data_sign(self):
        from wqb.scout_relation_ir import audit_relation_context
        graph=dict(roles=[dict(meaning='news',proxies=[dict(dataset='d',field='n')],projection='level')],
            base=None,treatment=7,nodes=[dict(kind='parent'),dict(kind='role',index=0),
                dict(kind='predicate',op='is_positive',args=[1]),dict(kind='predicate',op='is_negative',args=[0]),
                dict(kind='predicate',op='all',args=[2,3]),dict(kind='predicate',op='is_positive',args=[0]),
                dict(kind='parameter',category='scale',choice='moderate'),dict(kind='relation',op='state_attenuate',args=[0,4,6])])
        trace=audit_relation_context(graph)['effective_graph']
        self.assertEqual(trace['unused_nodes'],[5])
        self.assertEqual(trace['treatment'],['state_attenuate',['parent'],['all',['is_positive',['role',0]],['is_negative',['parent']]],['parameter','scale','moderate']])
        self.assertNotIn('is_positive parent',str(trace))
        self.assertNotIn('effective_graph',audit_relation_context(graph,include_effective_graph=False))

    def test_audit_receives_actual_compiler_semantics_only_for_used_relations(self):
        from wqb.scout_relation_ir import RELATIVE_PREDICATES, PARAMETER_CHOICES
        proposed=dict(action='fork',hypothesis=fictional_scout_hypothesis('Compare firms in different news states'),
            graph=dict(roles=[dict(meaning='New proxy',proxies=[dict(dataset='d',field='b')],projection='level')],
                nodes=[dict(kind='parent'),dict(kind='role',index=0),
                    dict(kind='predicate',op='peer_high',args=[1]),
                    dict(kind='parameter',category='scale',choice='moderate'),
                    dict(kind='relation',op='state_amplify',args=[0,2,3])],
                base=None,treatment=4),repair_recipe=None)
        scope={'region':'USA','delay':1}
        parent={'expression':'a','fields':[['d','a','MATRIX']]}
        fields=[dict(dataset_id='d',field_id='a',field_type='MATRIX',field_description='Parent'),
                dict(dataset_id='d',field_id='b',field_type='MATRIX',field_description='Historical abnormality, timing unspecified')]
        context=build_audit_context(proposed,scope,parent,fields)
        semantics=context['compiler_semantics']
        self.assertEqual(semantics['predicates']['peer_high'],dict(
            measurement=RELATIVE_PREDICATES['peer_high'][0],
            comparison=RELATIVE_PREDICATES['peer_high'][1],
            cutoffs=list(RELATIVE_PREDICATES['peer_high'][2])))
        self.assertEqual(semantics['parameters']['scale']['moderate'],list(PARAMETER_CHOICES['scale']['moderate']))
        self.assertEqual(semantics['relations']['state_amplify'],'if condition: score*(1+scale); otherwise: score')
        self.assertNotIn('history_high',semantics['predicates'])
        self.assertNotIn('state_attenuate',semantics['relations'])
        self.assertEqual(context['fields'][1]['description'],'Historical abnormality, timing unspecified')
        self.assertEqual(context['graph'],proposed['graph'])
        old=build_audit_context(proposed,scope,parent,fields,include_compiler_semantics=False)
        self.assertNotIn('compiler_semantics',old)
        self.assertEqual({k:v for k,v in context.items() if k!='compiler_semantics'},old)


class AuditDispatchTests(unittest.TestCase):
    def test_metered_audit_runs_before_validation_and_can_veto(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.codex_ai_worker import _run_planning_feedback
        from wqb.scout_economic_audit import digest
        draft=dict(action='fork',hypothesis=fictional_scout_hypothesis('test'),graph={})
        for verdict in ('pass','reject'):
            with self.subTest(verdict=verdict),TemporaryDirectory() as temp:
                root=Path(temp);output=root/'codex_last_message.json'
                result=dict(verdict=verdict,reason='a specific conclusion',fixed_variables_assessment='fixed',
                            falsifier_assessment='testable',ablation='parent_only',ablation_reason='measured control removes addition')
                events=[]
                def prepare(answer,ordinal):
                    self.assertEqual(answer,draft)
                    context=dict(draft_sha256=digest(answer),context={'hypothesis':answer['hypothesis']})
                    infile=root/f'audit-input-{ordinal}.json';outfile=root/f'audit-result-{ordinal}.json'
                    infile.write_text(json.dumps(context),encoding='utf-8')
                    return dict(command=['audit','--output-last-message',str(outfile)],input_path=infile,output_path=outfile,context=context)
                def dispatch(argv,remaining,cancelled,_):
                    if argv[0]=='audit':
                        events.append('audit')
                        Path(argv[-1]).write_text(json.dumps(result),encoding='utf-8')
                    else:
                        events.append('draft')
                        output.write_text(json.dumps(draft),encoding='utf-8')
                    return SimpleNamespace(returncode=0,stdout=json.dumps(dict(type='turn.completed',usage=dict(input_tokens=10,cached_input_tokens=4,output_tokens=2))))
                def validate(answer):
                    events.append('compile')
                    return dict(valid=True,answer=dict(summary='sealed'))
                with patch('wqb.ai_checkpoints._run_cancellable',side_effect=dispatch):
                    final=_run_planning_feedback(['draft','prompt'],output,validate,lambda:None,max_drafts=1,
                        economic_auditor=prepare)
                receipt=json.loads((root/'planning_token_usage.json').read_text(encoding='utf-8'))
                self.assertEqual([r['phase'] for r in receipt['attempts']],['draft','economic_audit'])
                self.assertTrue(all(r['status']=='measured' for r in receipt['attempts']))
                if verdict=='pass':
                    self.assertEqual(events,['draft','audit','compile'])
                    self.assertEqual(final['summary'],'sealed')
                    self.assertTrue((root/'economic_audit_pass.json').exists())
                else:
                    self.assertEqual(events,['draft','audit'])
                    self.assertTrue(final['summary'].startswith('planning_incomplete'))
                    self.assertFalse((root/'economic_audit_pass.json').exists())


    def test_invalid_local_draft_never_spends_an_economic_audit_call(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.codex_ai_worker import _run_planning_feedback
        from wqb.scout_economic_audit import digest
        parent=fictional_scout_hypothesis('test')
        drafts=[dict(action='fork',hypothesis=parent,graph={'invalid':True}),dict(action='fork',hypothesis=parent,graph={'valid':True})]
        events=[]
        with TemporaryDirectory() as temp:
            root=Path(temp);output=root/'codex_last_message.json'
            def preflight(answer):
                events.append('local')
                if answer['graph'].get('invalid'):raise ValueError('invalid graph edge')
            def prepare(answer,ordinal):
                context=dict(draft_sha256=digest(answer),context={'hypothesis':answer['hypothesis']})
                infile=root/f'audit-input-{ordinal}.json';outfile=root/f'audit-result-{ordinal}.json'
                infile.write_text(json.dumps(context),encoding='utf-8')
                return dict(command=['audit','--output-last-message',str(outfile)],input_path=infile,output_path=outfile,context=context)
            def dispatch(argv,remaining,cancelled,_):
                if argv[0]=='audit':
                    events.append('audit');Path(argv[-1]).write_text(json.dumps(dict(verdict='pass',reason='plausible exploratory mechanism',fixed_variables_assessment='fixed',falsifier_assessment='testable',ablation='parent_only',ablation_reason='control')),encoding='utf-8')
                else:
                    events.append('draft');output.write_text(json.dumps(drafts.pop(0)),encoding='utf-8')
                return SimpleNamespace(returncode=0,stdout=json.dumps(dict(type='turn.completed',usage=dict(input_tokens=10,cached_input_tokens=0,output_tokens=2))))
            def validate(answer):events.append('final');return dict(valid=True,answer=dict(summary='sealed'))
            with patch('wqb.ai_checkpoints._run_cancellable',side_effect=dispatch):
                final=_run_planning_feedback(['draft','prompt'],output,validate,lambda:None,max_drafts=2,economic_auditor=prepare,preflight_audited=preflight)
            self.assertEqual(final['summary'],'sealed')
            self.assertEqual(events,['draft','local','draft','local','audit','final'])
            receipt=json.loads((root/'planning_token_usage.json').read_text(encoding='utf-8'))
            self.assertEqual([r['phase'] for r in receipt['attempts']],['draft','draft','economic_audit'])
            self.assertFalse((root/'audit-input-2.json').exists())
            self.assertTrue((root/'economic_audit_pass.json').exists())

    def test_revision_uses_the_concrete_audit_assessments_not_only_summary(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from wqb.codex_ai_worker import _run_planning_feedback
        from wqb.scout_economic_audit import digest
        draft=dict(action='fork',hypothesis=fictional_scout_hypothesis('test'),graph={})
        review=dict(verdict='revise',reason='Clarify the hypothesis',
                    fixed_variables_assessment='Compare two firms with the original signal fixed',
                    falsifier_assessment='State the predicted ordering in the opposite regime',
                    ablation='remove_interaction',ablation_reason='Compare against both main effects')
        with TemporaryDirectory() as temp:
            root=Path(temp);output=root/'codex_last_message.json'
            seen=[]
            def prepare(answer,ordinal):
                context=dict(draft_sha256=digest(answer),context={'hypothesis':answer['hypothesis']})
                infile=root/f'audit-input-{ordinal}.json';outfile=root/f'audit-result-{ordinal}.json'
                infile.write_text(json.dumps(context),encoding='utf-8')
                return dict(command=['audit','--output-last-message',str(outfile)],input_path=infile,output_path=outfile,context=context)
            def dispatch(argv,remaining,cancelled,_):
                if argv[0]=='audit':
                    result=review if not seen else dict(review,verdict='pass')
                    Path(argv[-1]).write_text(json.dumps(result),encoding='utf-8')
                else:
                    if output.with_name('planning_feedback.json').is_file():
                        seen.append(argv[-1])
                    output.write_text(json.dumps(draft),encoding='utf-8')
                return SimpleNamespace(returncode=0,stdout=json.dumps(dict(type='turn.completed',usage=dict(input_tokens=10,cached_input_tokens=4,output_tokens=2))))
            with patch('wqb.ai_checkpoints._run_cancellable',side_effect=dispatch):
                final=_run_planning_feedback(['draft','prompt'],output,
                    lambda answer:dict(valid=True,answer=dict(summary='sealed')),lambda:None,
                    max_drafts=2,economic_auditor=prepare)
            self.assertEqual(final['summary'],'sealed')
            self.assertEqual(len(seen),1)
            for name in ('reason','fixed_variables_assessment','falsifier_assessment','ablation_reason'):
                self.assertIn(review[name],seen[0])
            self.assertIn('remove_interaction',seen[0])
            receipt=json.loads((root/'planning_token_usage.json').read_text(encoding='utf-8'))
            self.assertEqual([r['phase'] for r in receipt['attempts']],['draft','economic_audit','draft','economic_audit'])
