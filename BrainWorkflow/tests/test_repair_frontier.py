"""Offline measured multi-objective Repair selection."""
import unittest
from copy import deepcopy
from tests.test_seed_policy import measured
from wqb.cli import simulation_identity_hash
from wqb.seed_policy import compare_versions

def row(alpha,decay,sharpe,fitness,turnover,sub=.32,ret=.058):
    r=measured(alpha)
    r['settings']['decay']=decay
    r['expression_hash']=r['simulation_identity']=simulation_identity_hash(r['expression'], r['settings'])
    r['metrics'].update(sharpe=sharpe,fitness=fitness,turnover=turnover,returns=ret)
    checks=[]
    for name,value,limit,lower in [('LOW_SHARPE',sharpe,1.58,True),('LOW_FITNESS',fitness,1.,True),
            ('LOW_SUB_UNIVERSE_SHARPE',sub,.66,True),('LOW_TURNOVER',turnover,.01,True),('HIGH_TURNOVER',turnover,.7,False)]:
        checks.append(dict(name=name,value=value,limit=limit,result='PASS' if (value>=limit if lower else value<=limit) else 'FAIL'))
    r['metrics']['checks']=checks
    r['failed']=[c['name'] for c in checks if c['result']=='FAIL']
    return r

def comparison(parent,child):
    child.update(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'])
    return compare_versions(parent,child,dict(target_metric='fitness',target_direction='increase',edit='decay',
        value=child['settings']['decay'],turnover_max=.4))

class RepairFrontierTests(unittest.TestCase):
    def test_full_correlation_numeric_progress_not_lost_to_detail_pending(self):
        from wqb.repair_frontier import _official_progress
        from wqb.seed_policy import _numeric_check
        from wqb.pending_check_recovery import _recovered_metrics
        source=row('source',4,2.,1.2,.2,sub=.9)
        successor=row('successor',5,1.98,1.18,.2,sub=.9)
        for r,value in ((source,.98),(successor,.75)):
            r['failed'].append('PROD_CORRELATION')
            r['pending'].remove('PROD_CORRELATION')
            r['metrics']['checks'].append(dict(name='PROD_CORRELATION',result='PENDING'))
            r['metrics']['platform_full_checks']=[dict(name='PROD_CORRELATION',result='FAIL',value=value,limit=.7)]
        self.assertTrue(_official_progress(source,successor))
        self.assertEqual(_numeric_check(successor,'PROD_CORRELATION',{'FAIL'})['value'],.75)
        self.assertEqual(_recovered_metrics(source,successor['metrics'])['platform_full_checks'],
                         successor['metrics']['platform_full_checks'])
        bad=deepcopy(successor);bad['failed'].remove('PROD_CORRELATION');bad['pending'].append('PROD_CORRELATION')
        self.assertIsNone(_numeric_check(bad,'PROD_CORRELATION',{'FAIL'}))
        self.assertFalse(_official_progress(source,bad))
        unavailable=deepcopy(successor);unavailable['metrics'].pop('platform_full_checks')
        self.assertFalse(_official_progress(source,unavailable))

    def test_retains_real_check_progress_and_root_without_qualifying(self):
        from wqb.repair_frontier import frontier, choose_parent, admit
        root=row('root',4,1.53,.98,.1413)
        child=row('child',5,1.52,1.01,.1301,sub=.34)
        trace=comparison(root,child)
        self.assertEqual(trace['outcome'],'rejected')
        self.assertTrue(admit(root,root,child,trace))
        archive=frontier(root,[child],width=4)
        self.assertEqual({r['alpha_id'] for r in archive},{'root','child'})
        self.assertEqual(choose_parent(archive,{root['expression_hash']:1},set())['alpha_id'],'child')
        self.assertEqual(choose_parent(archive,{root['expression_hash']:1},{child['expression_hash']})['alpha_id'],'root')
        self.assertFalse(child['hard_pass'])
    def test_qualification_frontier_preserves_near_pass_below_relative_retention(self):
        from wqb.repair_frontier import frontier,admit,choose_parent
        root=row('root',4,2.10,3.8,.1542,sub=.60,ret=.3)
        child=row('near',5,1.71,2.54,.1254,sub=.95,ret=.22)
        for r in (root,child):
            r['failed'].append('CONCENTRATED_WEIGHT')
            r['metrics']['checks'].append(dict(name='CONCENTRATED_WEIGHT',result='FAIL'))
        trace=comparison(root,child)
        self.assertFalse(admit(root,root,child,trace))
        self.assertTrue(admit(root,root,child,trace,qualification=True))
        archive=frontier(root,[child],qualification=True)
        self.assertEqual({r['alpha_id'] for r in archive},{'root','near'})
        self.assertEqual(choose_parent(archive,{root['expression_hash']:1},set(),qualification=True)['alpha_id'],'near')
        self.assertFalse(child['hard_pass'])

    def test_qualification_never_guesses_core_pass_or_permits_new_failures(self):
        from wqb.repair_frontier import admit
        root=row('root',4,2.1,3.8,.1542,sub=.60,ret=.3)
        weak=row('weak',5,1.4,2.54,.1254,sub=.95,ret=.22)
        self.assertFalse(admit(root,root,weak,comparison(root,weak),qualification=True))
        missing=row('missing',6,1.71,2.54,.1254,sub=.95,ret=.22)
        missing['metrics']['checks']=[x for x in missing['metrics']['checks'] if x['name']!='LOW_FITNESS']
        self.assertFalse(admit(root,root,missing,comparison(root,missing),qualification=True))
        changed=row('scope',7,1.71,2.54,.1254,sub=.95,ret=.22);changed['lane_id']='other'
        self.assertFalse(admit(root,root,changed,comparison(root,changed),qualification=True))

    def test_no_creeping_loss_unknown_or_new_failures(self):
        from wqb.repair_frontier import admit
        root=row('root',4,1.53,.98,.1413)
        first=row('first',5,1.49,1.01,.13)
        later=row('later',8,1.44,1.08,.1)
        self.assertTrue(admit(root,root,first,comparison(root,first)))
        self.assertFalse(admit(root,first,later,comparison(first,later)))
        wrong=row('wrong',6,1.52,1.05,.8)
        self.assertFalse(admit(root,root,wrong,comparison(root,wrong)))
        unknown=row('unknown',7,1.52,1.01,.13)
        unknown['pending']+=['LOW_2Y_SHARPE']
        self.assertFalse(admit(root,root,unknown,comparison(root,unknown)))
        unbound=dict(first);unbound.pop('lane_id')
        self.assertFalse(admit(root,root,unbound,comparison(root,unbound)))
    def test_frontier_dedup_prunes_dominated_and_limits_width(self):
        from wqb.repair_frontier import frontier
        root=row('root',4,1.53,.98,.14)
        a=row('a',5,1.52,1.01,.13,sub=.34)
        b=row('b',8,1.51,1.03,.11,sub=.37)
        c=row('c',10,1.50,1.02,.12,sub=.33,ret=.0579)
        self.assertEqual([x['alpha_id'] for x in frontier(root,[c,b,a,a],width=3)],
                         [x['alpha_id'] for x in frontier(root,[a,b,c],width=3)])
        self.assertNotIn('c',[x['alpha_id'] for x in frontier(root,[a,b,c],width=3)])
        self.assertIn('root',[x['alpha_id'] for x in frontier(root,[a,b,c],width=3)])



    def test_replay_keeps_root_and_routes_to_real_alternative_then_exhausts_only_branch(self):
        from wqb.repair_frontier import replay
        root=row('root',4,1.53,.98,.1413)
        child=row('child',5,1.52,1.01,.1301,sub=.34)
        trace=comparison(root,child)
        a=dict(parent_alpha_id=root['alpha_id'],parent_expression_hash=root['expression_hash'],phase='checked',
               plan=dict(planner_kind='deterministic',variants=[{}],decision={}),children=[child],
               experiment_trace=trace,max_simulations=1)
        verify=lambda p,parent,history:None
        compare=lambda p,c,plan:comparison(p,c)
        state=replay(root,[a],verify,compare)
        self.assertEqual(state['parent']['alpha_id'],'child')
        self.assertEqual({x['alpha_id'] for x in state['archive']},{'root','child'})
        stop=dict(parent_alpha_id=child['alpha_id'],parent_expression_hash=child['expression_hash'],phase='checked',
                  plan=dict(planner_kind='deterministic',variants=[]),children=[],max_simulations=0)
        state=replay(root,[a,stop],verify,compare)
        self.assertEqual(state['parent']['alpha_id'],'root')
        corrupt=dict(stop,parent_alpha_id='root')
        with self.assertRaises(ValueError):replay(root,[a,corrupt],verify,compare)


    def test_deferred_arm_settlement_preserves_dispatch_history_and_actual_arrival_order(self):
        from wqb.repair_frontier import replay
        root=row('root',4,1.53,.98,.1413)
        first=row('first',5,1.52,1.01,.13,sub=.34)
        second=row('second',8,1.51,1.03,.11,sub=.37)
        def plan(tag):return dict(planner_kind='deterministic',variants=[{'expression_hash':tag}],decision={})
        def arm(p,tag,child=None):
            return dict(parent_alpha_id=p['alpha_id'],parent_expression_hash=p['expression_hash'],
                phase='waiting' if child is None else 'checked',plan=plan(tag),children=[] if child is None else [child],
                max_simulations=1,**({} if child is None else {'experiment_trace':comparison(p,child)}))
        a=arm(root,'first');a['deferred_progress']={'exact_accepted_proof':'frozen'}
        b=dict(arm(root,'second',second),async_dispatch=True,frontier_settlement={'after_dispatches':2,'order':1})
        def verify(p,parent,history):
            self.assertEqual(parent,root)
            if history:raise ValueError('dispatch learned from a future result')
        def verified(attempt,parent):return attempt.get('deferred_progress')=={'exact_accepted_proof':'frozen'} and parent==root
        state=replay(root,[a,b],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)
        self.assertEqual([x['alpha_id'] for x in state['history']],['second'])
        self.assertEqual(state['counts'],{root['expression_hash']:2})
        self.assertEqual(state['dispatch_inputs'][0],dict(parent=root,history=[]))
        self.assertEqual(state['dispatch_inputs'][1],dict(parent=root,history=[]))
        late=dict(arm(root,'first',first),deferred_progress=a['deferred_progress'],frontier_settlement={'after_dispatches':2,'order':2})
        state=replay(root,[late,b],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)
        self.assertEqual([x['alpha_id'] for x in state['history']],['second','first'])
        self.assertEqual(state['counts'],{root['expression_hash']:2})
        # Original resolves while the newer arm is still pending; both dispatch inputs remain the root.
        original_first=dict(late,frontier_settlement={'after_dispatches':2,'order':1})
        active=dict(arm(root,'second'),async_dispatch=True)
        state=replay(root,[original_first,active],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)
        self.assertEqual([x['alpha_id'] for x in state['history']],['first'])
        active_done=dict(b,frontier_settlement={'after_dispatches':2,'order':2})
        state=replay(root,[original_first,active_done],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)
        self.assertEqual([x['alpha_id'] for x in state['history']],['first','second'])
        with self.assertRaises(ValueError):
            replay(root,[a,b],verify,lambda p,c,plan:comparison(p,c),verify_deferred=lambda *args:False)
        with self.assertRaises(ValueError):
            replay(root,[dict(late,frontier_settlement={'after_dispatches':1,'order':1}),b],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)
        with self.assertRaises(ValueError):
            replay(root,[dict(late,frontier_settlement={'after_dispatches':2,'order':3}),b],verify,lambda p,c,plan:comparison(p,c),verify_deferred=verified)

    def test_unscorable_attempt_keeps_root_and_does_not_teach_false_metrics(self):
        from wqb.repair_frontier import replay
        root=row('root',4,1.53,.98,.1413)
        plan=dict(planner_kind='deterministic',variants=[{}],decision={})
        a=dict(parent_alpha_id=root['alpha_id'],parent_expression_hash=root['expression_hash'],
               phase='unscorable',plan=plan,children=[],max_simulations=1)
        verify=lambda p,parent,history:None
        compare=lambda *args:self.fail('unscorable is not a measured comparison')
        with self.assertRaises(ValueError):replay(root,[a],verify,compare)
        state=replay(root,[a],verify,compare,verify_unscorable=lambda a,parent:True)
        self.assertEqual(state['parent'],root)
        self.assertEqual(state['history'],[])
        self.assertEqual(state['counts'],{root['expression_hash']:1})

    def test_check_margin_tradeoffs_do_not_collapse_to_scalar(self):
        from wqb.repair_frontier import frontier
        root=row('root',4,1.53,.98,.14,sub=.32)
        a=row('a',5,1.52,1.01,.13,sub=.42)
        b=row('b',8,1.52,1.01,.13,sub=.33)
        for x,recent in ((root,.8),(a,.81),(b,.90)):
            x['metrics']['checks'].append(dict(name='LOW_2Y_SHARPE',result='FAIL',value=recent,limit=1.58))
            x['failed'].append('LOW_2Y_SHARPE')
        self.assertEqual({x['alpha_id'] for x in frontier(root,[a,b])},{'root','a','b'})


    def test_large_measured_robustness_loss_is_not_admitted_for_small_fitness_gain(self):
        from wqb.repair_frontier import admit
        root=row('root',4,1.53,.98,.14)
        child=row('child',5,1.52,1.01,.13)
        for x,recent in ((root,.81),(child,.4)):
            x['metrics']['checks'].append(dict(name='LOW_2Y_SHARPE',result='FAIL',value=recent,limit=1.58))
            x['failed'].append('LOW_2Y_SHARPE')
        self.assertFalse(admit(root,root,child,comparison(root,child)))
