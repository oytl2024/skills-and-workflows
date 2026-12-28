"""One hypothesis, several script-compiled treatments; no live calls."""
import unittest
from copy import deepcopy
from tests.test_expression_tools import field,call,literal
from tests.test_model_schema_transport import fictional_scout_hypothesis
from tests.scout_graph_fixtures import graph_from_ir

class ScoutImplementationTests(unittest.TestCase):
    def wire(self):
        from wqb.retrieval_research_planning import design_schema
        roles={name:dict(meaning='documented observed signal',proxies=[['d',name]],projection='level') for name in ('a','b')}
        ir=dict(roles=roles,base=['role','a'],treatment=['state_amplify',['parent'],['peer_high',['role','b']],['scale','moderate']])
        return design_schema(expression_tool=True),dict(action='fork',hypothesis=fictional_scout_hypothesis('Stronger signed effect in the observed state.'),
            graph=graph_from_ir(ir),repair_recipe=None)

    def test_one_graph_selects_several_valid_local_siblings_with_one_control(self):
        from wqb.compact_tree import normalize_scout_wire
        from wqb.scout_implementation import validate_design_family
        canonical,wire=self.wire()
        selected=normalize_scout_wire(canonical,wire,incremental=False,implementation_width=3)
        self.assertGreaterEqual(len(selected['designs']),2)
        self.assertLessEqual(len(selected['designs']),3)
        self.assertEqual(len(selected['tree']['roots']),len(selected['designs']))
        validate_design_family(selected,3)
        self.assertTrue(all(d['baseline']==field('a','d') for d in selected['designs']))
        self.assertEqual(len({d['hypothesis'] for d in selected['designs']}),1)
        duplicate=deepcopy(selected);duplicate['designs'][1]['treatment']=duplicate['designs'][0]['treatment']
        with self.assertRaises(ValueError):validate_design_family(duplicate,3)
        changed=deepcopy(selected);changed['designs'][1]['baseline']=field('b','d')
        with self.assertRaises(ValueError):validate_design_family(changed,3)
        future=deepcopy(selected);future['tree']['nodes'][0]['targets']['treatment']=['future']
        with self.assertRaises(ValueError):validate_design_family(future,3)

    def test_selection_respects_accepted_gate_and_quality(self):
        from wqb.scout_implementation import select_comparison
        def c(label,outcome,f,s,failed=(),hard=False):
            return dict(outcome=outcome,measured_child=dict(expression_hash=label,hard_pass=hard,failed=list(failed),
                metrics=dict(fitness=f,sharpe=s,returns=.1,turnover=.2,drawdown=.2)))
        rows=[c('a','accepted',.6,.8,['LOW_SHARPE']),c('b','rejected',2,3,('IS_LADDER_SHARPE',)),
              c('c','accepted',.5,.7),c('d','accepted',.7,.9)]
        self.assertEqual(select_comparison(rows),3)
        self.assertEqual(select_comparison([rows[1],rows[0]]),1)
        self.assertEqual(select_comparison([rows[1],c('e','rejected',.1,.2)]),1)
        self.assertEqual(select_comparison([rows[0],deepcopy(rows[0])]),0)

    def test_budget_width_keeps_one_slot_and_prefer_future_capacity(self):
        from wqb.scout_implementation import bounded_width
        self.assertEqual(bounded_width(8,5,initial=True),2)
        self.assertEqual(bounded_width(16,5,initial=True),3)
        self.assertEqual(bounded_width(3,4),1)
        self.assertEqual(bounded_width(1,1),1)
        self.assertEqual(bounded_width(0,1),0)
