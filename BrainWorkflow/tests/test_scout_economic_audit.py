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
