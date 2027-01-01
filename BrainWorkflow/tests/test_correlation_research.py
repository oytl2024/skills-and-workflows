"""Fictional measured sibling facts; no platform calls."""
from copy import deepcopy
import unittest
from tests.test_repair_frontier import row
from wqb.correlation_research import verified_family_decorrelation


def entry(name,decay,value,parent='root-identity',status='FAIL'):
    r=row(name,decay,2.0,3.0,.15,sub=.9)
    r['parent_expression_hash']=parent
    r['failed']=['PROD_CORRELATION'] if status=='FAIL' else []
    r['pending']=[]
    r['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result=status,value=value,limit=.7)]
    return dict(kind='repair',row=r,lineage=dict(role='repair',parent_identity=parent,repair_action='decay'),
                source_reference=dict(expression_hash=r['expression_hash'],alpha_id=name),dispatch_authority=False,submission_qualified=False)


class CorrelationResearchTests(unittest.TestCase):
    def test_repeated_high_shared_correlation_requires_structural_research(self):
        family=[entry('one',2,.982),entry('two',4,.987),entry('three',8,.975)]
        review=verified_family_decorrelation(family[2],family)
        self.assertEqual(review['intent'],'decorrelation')
        self.assertEqual(review['check'],'PROD_CORRELATION')
        self.assertEqual(review['parent_identity'],'root-identity')
        self.assertEqual(len(review['measured_attempts']),3)
        self.assertFalse(review['submission_qualified'])
        self.assertFalse(review['dispatch_authority'])
        self.assertEqual(review['measured_attempts'][2]['value'],.975)

    def test_verified_parent_and_two_distinct_children_suffice_but_parent_is_not_a_repair_attempt(self):
        family=[entry('one',2,.982),entry('two',4,.987)]
        parent=entry('original',3,.979)['row']
        parent['expression_hash']='root-identity'
        review=verified_family_decorrelation(family[0],family,parent_row=parent)
        self.assertIsNotNone(review)
        self.assertEqual(len(review['measured_attempts']),2)
        self.assertEqual(review['original_parent_observation']['value'],.979)
        self.assertIsNone(verified_family_decorrelation(family[0],family))
        parent['metrics']['platform_full_checks'][0]['value']=.72
        self.assertIsNone(verified_family_decorrelation(family[0],family,parent_row=parent))

    def test_unknown_one_pass_improvement_or_unrelated_family_cannot_trigger(self):
        baseline=[entry('one',2,.982),entry('two',4,.987),entry('three',8,.975)]
        for alteration in ('unknown','pass','improvement','other_parent','other_scope','near_threshold','identity_duplicate'):
            with self.subTest(alteration=alteration):
                rows=deepcopy(baseline)
                if alteration=='unknown':rows[0]['row']['metrics'].pop('platform_full_checks')
                elif alteration=='pass':rows[0]=entry('one',2,.61,status='PASS')
                elif alteration=='improvement':rows[0]=entry('one',2,.80)
                elif alteration=='other_parent':rows[0]=entry('one',2,.982,parent='other')
                elif alteration=='other_scope':rows[0]['row']['measurement_scope']='OTHER'
                elif alteration=='near_threshold':rows=[entry('one',2,.718),entry('two',4,.719),entry('three',8,.717)]
                elif alteration=='identity_duplicate':rows[1]=deepcopy(rows[0])
                self.assertIsNone(verified_family_decorrelation(rows[2],rows))


    def test_campaign_source_decorrelation_reauthenticates_the_original_family(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from wqb.research_campaign import validated_source_decorrelation_review
        with TemporaryDirectory() as td:
            root=Path(td);lane=root/'lane-a';lane.mkdir()
            family=[entry('one',2,.982),entry('two',4,.987),entry('three',8,.975)]
            for item in family:
                item['source_reference'].update(task_id='task',run_id=lane.name,source_kind='repair')
            selected=family[2];ref=selected['source_reference']
            with patch('wqb.research_tasks.read_task',return_value={'runs_root':str(root)}), \
                 patch('wqb.research_campaign.read_campaign_stage_measurements',return_value=family), \
                 patch('wqb.probe_runtime.read_measured_probe',return_value={'rows':[]}):
                result=validated_source_decorrelation_review(root,ref,selected['row'])
                self.assertEqual(result['intent'],'decorrelation')
                self.assertEqual(len(result['measured_attempts']),3)
                tampered=deepcopy(selected['row']);tampered['metrics']['sharpe']=100
                with self.assertRaises(ValueError):
                    validated_source_decorrelation_review(root,ref,tampered)

    def test_verified_decorrelation_mode_keeps_new_economic_mechanism_distinct(self):
        from wqb.scout_semantic_search import typed_template_instructions
        prompt=typed_template_instructions(semantic_cards=True,research_intent='decorrelation')
        self.assertIn('actual correlation',prompt)
        self.assertIn('Do not repeat measured unsuccessful Repair variants',prompt)
        self.assertIn('one economic extension',prompt)
        self.assertIn('action, hypothesis, variables, template',prompt)

    def test_seed_does_not_repeat_exhausted_unchanged_parent(self):
        from wqb.seed_policy import select_seeds
        family=[entry('one',2,.982),entry('two',4,.987),entry('three',8,.975)]
        selected=family[2]['row']
        review=verified_family_decorrelation(family[2],family)
        selected.update(campaign_resume_stage='scout',campaign_correlation_review=review)
        rejected=select_seeds([selected],{})
        self.assertEqual(rejected['status'],'no_seed')
        self.assertIn('decorrelation_parent_requires_new_economic_evidence',rejected['rejected'][0]['reasons'])
    def test_selected_measured_parent_with_exhausted_direct_children_routes_without_repeating_repair(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        from wqb.research_campaign import validated_source_decorrelation_review
        original=entry('best-parent',2,.9908,parent='older-root')
        identity=original['row']['expression_hash']
        family=[original,entry('child-one',4,.988,parent=identity),entry('child-two',8,.9971,parent=identity)]
        with TemporaryDirectory() as td:
            root=Path(td);lane=root/'lane-a';lane.mkdir()
            for item in family:
                item['source_reference'].update(task_id='task',run_id=lane.name,source_kind='repair')
            with patch('wqb.research_tasks.read_task',return_value={'runs_root':str(root)}), \
                 patch('wqb.research_campaign.read_campaign_stage_measurements',return_value=family), \
                 patch('wqb.probe_runtime.read_measured_probe',return_value={'rows':[]}):
                review=validated_source_decorrelation_review(root,original['source_reference'],original['row'])
                self.assertIsNotNone(review)
                self.assertEqual(review['selected_identity'],identity)
                self.assertEqual(review['parent_identity'],identity)
                self.assertEqual(review['original_parent_observation']['value'],.9908)
                self.assertEqual({x['alpha_id'] for x in review['measured_attempts']},{'child-one','child-two'})
                family[2]['row']['metrics']['platform_full_checks'][0]['value']=.72
                self.assertIsNone(validated_source_decorrelation_review(root,original['source_reference'],original['row']))
