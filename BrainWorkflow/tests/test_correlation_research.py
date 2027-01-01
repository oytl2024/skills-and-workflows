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

