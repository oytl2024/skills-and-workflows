"""One measured rejection should lead to a different economic edit, not field swaps."""
import unittest
from unittest.mock import patch
from pathlib import Path

from tests.test_expression_tools import call,field,literal
from wqb.scout_hypothesis import ScoutEconomicExtensionRejected


def pair(base,child,base_id='parent',child_id='new'):
    return dict(expected={'baseline':{'simulation_identity':base_id},
                          'treatment':{'simulation_identity':child_id}},
        pair_receipt={'experiment':{'arms':[dict(arm_id='baseline',feature=base),
                                           dict(arm_id='treatment',feature=child)]}})


class FeedbackEconomicProgressTests(unittest.TestCase):
    def setUp(self):
        self.base=field('a','d')
        self.old=call('multiply',self.base,field('b','d'))
        self.old_node=pair(self.base,self.old,child_id='rejected')
        self.history=dict(parent={'row':{'expression_hash':'parent'}},
            comparison=dict(outcome='rejected',baseline={'expression_hash':'parent'},
                            measured_child={'expression_hash':'rejected'}))

    def require(self,candidate,history=None):
        from wqb.scout_rounds import require_feedback_progress
        with patch('wqb.scout_rounds._load',return_value=({'tree':{'nodes':[self.old_node]}},{})):
            return require_feedback_progress(Path('fictional-run'),2,pair(self.base,candidate),history or self.history)

    def test_rejected_product_cannot_be_replayed_with_just_a_new_field(self):
        for child in (call('multiply',self.base,field('c','d')),
                      call('multiply',field('c','d'),self.base),
                      dict(kind='binary',operator='*',left=self.base,right=field('c','d')),
                      call('multiply',self.base,call('rank',field('c','d')))):
            with self.subTest(child=child),self.assertRaisesRegex(ScoutEconomicExtensionRejected,'rejected.*edit'):
                self.require(child)

    def test_required_vector_reduction_does_not_disguise_same_product(self):
        self.old_node=pair(self.base,call('multiply',self.base,call('vec_avg',field('b','d'))),
                           child_id='rejected')
        with self.assertRaisesRegex(ScoutEconomicExtensionRejected,'rejected.*edit'):
            self.require(call('multiply',self.base,field('c','d')))
        self.require(call('multiply',self.base,call('ts_delta',field('c','d'),literal(5))))

    def test_actual_parent_plan_validator_applies_repeat_guard(self):
        from wqb.scout_rounds import validate_parent_plan
        row=dict(expression='a',settings={},scope={},measurement_period={},expression_hash='parent')
        candidate=pair(self.base,call('multiply',self.base,field('c','d')))
        candidate.update(node_id='r', parent_id=None, parent_arm_id=None, reverse={}, fallback=[], targets={})
        candidate['expected']['baseline']=dict(expression='a',settings={},scope={},period={},simulation_identity='parent')
        for arm in candidate['pair_receipt']['experiment']['arms']:
            arm['binding']={'bindings':{}}
        history=dict(self.history,parent=dict(row=row,fields=[]),rows=[row])
        task=dict(identity=dict(task_directory='fictional-run/scout_rounds/round-2',
                               config=dict(retrieval_review_owner={})))
        with (patch('wqb.scout_rounds.verify_round_owner',return_value=history),
              patch('wqb.scout_rounds.validate_tree',return_value=dict(status='validated',tree=dict(roots=['r'],nodes=[candidate]))),
              patch('wqb.scout_rounds._read',return_value={'round':2}),
              patch('wqb.scout_rounds._load',return_value=({'tree':{'nodes':[self.old_node]}},{}))):
            with self.assertRaisesRegex(ScoutEconomicExtensionRejected,'rejected.*edit'):
                validate_parent_plan(task,{},{})

    def test_different_mechanism_on_retained_parent_is_not_hard_filtered(self):
        gate=call('trade_when',dict(kind='binary',operator='>',left=field('c','d'),right=literal(0)),self.base,literal(-1))
        for child in (gate,call('add',self.base,field('c','d')),
                      call('multiply',self.base,call('ts_delta',field('c','d'),literal(5))),
                      call('multiply',self.base,call('multiply',field('c','d'),field('z','d')))):
            with self.subTest(child=child):self.require(child)

    def test_same_product_not_globally_banned_after_accepted_contrast(self):
        history=dict(self.history,comparison=dict(self.history['comparison'],outcome='accepted'))
        self.require(call('multiply',self.base,field('c','d')),history)
