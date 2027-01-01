"""Bounded Pareto research admission; never a candidate qualification gate."""
from wqb.seed_policy import (_research_errors, _measurement_errors, _check_names,
                             _numeric_check, SUBMISSION_ONLY_CHECKS)

WIDTH = 4
ROOT_RETENTION = .95
MAX_ROBUSTNESS_DEFICIT_INCREASE = .10
ROBUSTNESS_CHECKS = frozenset({'LOW_SUB_UNIVERSE_SHARPE','LOW_2Y_SHARPE',
    'LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO','LOW_ROBUST_UNIVERSE_RETURNS'})
# A deficit is derived only from the actual measured platform value and limit.
LOW_CHECKS = ('LOW_SHARPE','LOW_FITNESS','LOW_RETURNS','LOW_SUB_UNIVERSE_SHARPE',
              'LOW_2Y_SHARPE','LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO',
              'LOW_ROBUST_UNIVERSE_RETURNS','LOW_TURNOVER','HT_AFTER_COST_SHARPE')
HIGH_CHECKS = ('HIGH_TURNOVER','CONCENTRATED_WEIGHT')


def _fail(row):
    result=_check_names(row.get('failed'),'FAIL')
    return None if result is None else result-SUBMISSION_ONLY_CHECKS


def _gaps(row):
    gaps={}
    for name in LOW_CHECKS+HIGH_CHECKS:
        item=_numeric_check(row,name,{'PASS','FAIL'})
        if item is None:continue
        value,limit=item['value'],item['limit']
        gap=max(0.,(limit-value)/limit if name in LOW_CHECKS else (value-limit)/limit)
        # Inconsistent reported status/value is not a usable numeric check.
        if (gap>0)!=(item['result']=='FAIL'):continue
        gaps[name]=gap
    return gaps


def _safe_relative(root,row):
    if (_research_errors(root) or _research_errors(row) or _measurement_errors(root)
            or _measurement_errors(row) or root['lane_id']!=row['lane_id']
            or root['test_period']!=row['test_period'] or root['measurement_scope']!=row['measurement_scope']):
        return False
    if _fail(row)-_fail(root):return False
    for name in ('sharpe','fitness','returns'):
        a,b=root['metrics'][name],row['metrics'][name]
        if a<=0 or b<ROOT_RETENTION*a:return False
    baseline,current=_gaps(root),_gaps(row)
    for name in ROBUSTNESS_CHECKS & baseline.keys():
        if name not in current or current[name]-baseline[name]>MAX_ROBUSTNESS_DEFICIT_INCREASE:
            return False
    return row['metrics']['turnover']>=0


def _quality_admit(root,parent,child,comparison):
    """Require a verified controlled comparison and bounded cumulative loss.

    A previously accepted child and a tradeoff child may both be eligible.
    New failures, missing/noncomparable evidence or unsafe root drift fail.
    A tradeoff is progress for research only; no qualifying flag is changed.
    """
    if (comparison.get('outcome') not in ('accepted','rejected')
            or comparison.get('baseline')!=parent or comparison.get('measured_child')!=child
            or comparison.get('submission_qualified') is not False
            or not _safe_relative(root,child) or not _safe_relative(root,parent)
            or _fail(child)-_fail(parent) or comparison.get('new_baseline_failures')):
        return False
    # Preserve the measured turnover boundary in the control or the documented
    # improvement of an originally high-turnover signal; never infer missing bounds.
    reasons=set(comparison.get('reasons',[]))
    if 'turnover_out_of_declared_bounds' in reasons and comparison.get('outcome')!='accepted':
        return False
    if comparison['outcome']=='accepted':return True
    before,after=_gaps(parent),_gaps(child)
    # A check resolved without numeric evidence is not treated as a measured gain.
    official_gain=any(before[k]>after[k] for k in before.keys()&after.keys())
    objective=comparison.get('policy',{}).get('target_metric')
    change=comparison.get('metric_changes',{}).get(objective,{})
    delta=change.get('delta',0)
    improved=(delta>0 if comparison.get('policy',{}).get('target_direction')=='increase' else delta<0)
    return official_gain or improved


def _official_core_pass(row):
    """Absolute observed platform floors, not guessed local target values."""
    for name,metric,lower in (('LOW_SHARPE','sharpe',True),('LOW_FITNESS','fitness',True),
                              ('LOW_TURNOVER','turnover',True),('HIGH_TURNOVER','turnover',False)):
        check=_numeric_check(row,name,{'PASS'},metric)
        if check is None or (check['value']<check['limit'] if lower else check['value']>check['limit']):
            return False
    return row['metrics']['returns']>0


def _passed_names(row):
    from wqb.candidate_evidence import _checks
    grouped={}
    for item in _checks({'is':row.get('metrics',{})}) or []:
        grouped.setdefault(item.get('name'),[]).append(item.get('result'))
    metrics=row.get('metrics',{})
    if 'platform_full_checks' in metrics:
        full=_checks({'is':{'checks':metrics['platform_full_checks']}})
        if full is None:return set()
        for name in ('SELF_CORRELATION','PROD_CORRELATION'):grouped.pop(name,None)
        for item in full:grouped[item['name']]=[item['result']]
        failed,pending=_check_names(row.get('failed'),'FAIL'),_check_names(row.get('pending'),'PENDING')
        if failed is None or pending is None:return set()
        return {name for name,statuses in grouped.items() if statuses==['PASS'] and name not in failed|pending}
    return {name for name,statuses in grouped.items() if statuses==['PASS']}


def _official_progress(before,after):
    # Pending, missing, or WARNING is not a verified resolved failure.
    before_corr=(_check_names(before.get('failed'),'FAIL') or set())&{'SELF_CORRELATION','PROD_CORRELATION'}
    after_corr=(_check_names(after.get('failed'),'FAIL') or set())&{'SELF_CORRELATION','PROD_CORRELATION'}
    if ((_fail(before)-_fail(after))|(before_corr-after_corr))&_passed_names(after):return True
    a,b=_gaps(before),_gaps(after)
    for name in ('SELF_CORRELATION','PROD_CORRELATION'):
        for row,gaps in ((before,a),(after,b)):
            item=_numeric_check(row,name,{'PASS','FAIL'})
            if item is None:continue
            gap=max(0.,(item['value']-item['limit'])/item['limit'])
            if (gap>0)==(item['result']=='FAIL'):gaps[name]=gap
    return any(a[k]>b[k] for k in a.keys()&b.keys())


def _qualification_relative(root,row):
    """A separate, lower-relative-performance route with real official PASS."""
    if (_research_errors(root) or _research_errors(row) or _measurement_errors(root) or _measurement_errors(row)
            or root['lane_id']!=row['lane_id'] or root['test_period']!=row['test_period']
            or root['measurement_scope']!=row['measurement_scope'] or _fail(row)-_fail(root)
            or not _official_core_pass(row) or not _official_progress(root,row)):
        return False
    baseline,current=_gaps(root),_gaps(row)
    for name in ROBUSTNESS_CHECKS & baseline.keys():
        if name not in current or current[name]-baseline[name]>MAX_ROBUSTNESS_DEFICIT_INCREASE:return False
    return True


def admit(root,parent,child,comparison,*,qualification=False):
    """Keep quality admission and a distinct, measured qualification route."""
    if _quality_admit(root,parent,child,comparison):return True
    if not qualification:return False
    if (comparison.get('outcome') not in ('accepted','rejected')
            or comparison.get('baseline')!=parent or comparison.get('measured_child')!=child
            or comparison.get('submission_qualified') is not False
            or not (_safe_relative(root,parent) or _qualification_relative(root,parent))
            or not _qualification_relative(root,child) or _fail(child)-_fail(parent)
            or comparison.get('new_baseline_failures')
            or 'turnover_out_of_declared_bounds' in comparison.get('reasons',[])):
        return False
    # The root is preserved. A distinct child moving the root's observed
    # qualification deficit forward may be explored even when it sacrifices
    # excess in-sample performance. Ranking still uses actual check evidence.
    return True


def _qualification_rank(row):
    failed=_check_names(row.get('failed'),'FAIL') or set()
    pending=_check_names(row.get('pending'),'PENDING') or set()
    # Known correlation failures count, pending is not a pass, and the
    # existing WQ qualification procedure decides any actual submission.
    m=row['metrics'];gaps=_gaps(row)
    return (len(failed),len(pending),sum(gaps.values()),-m['sharpe'],-m['fitness'],-m['returns'],row['expression_hash'])


def _objectives(row,common):
    m=row['metrics'];gaps=_gaps(row)
    return (m['sharpe'],m['fitness'],m['returns'],-len(_fail(row)),
            *(-gaps[k] for k in sorted(common)))


def _rank(row,common):
    s,f,r,n,*gaps=_objectives(row,common)
    return (-n,-sum(gaps),-s,-f,-r,row['expression_hash'])


def frontier(root,rows,*,width=WIDTH,exhausted=(),qualification=False):
    """Root plus up to width-1 non-dominated measured alternatives.

    All inputs must have previously passed admission; this recomputes the
    root safety conditions and never manufactures absent check scores. Common
    numeric check margins only are used for pairwise comparable ranking.
    """
    if type(width) is not int or not 2<=width<=WIDTH:raise ValueError('invalid frontier width')
    if qualification:
        if type(width) is not int or not 2<=width<=WIDTH:raise ValueError('invalid frontier width')
        kept=frontier(root,rows,width=width,exhausted=exhausted)
        candidates={r['expression_hash']:r for r in rows if r['expression_hash'] not in exhausted
                    and r['expression_hash']!=root['expression_hash'] and _qualification_relative(root,r)}
        if not candidates:return kept
        best=min(candidates.values(),key=_qualification_rank)
        # Reserve one slot specifically for official-check progress, even
        # when a quality-only Pareto front would prune that candidate.
        alternatives=[r for r in kept[1:] if r['expression_hash']!=best['expression_hash']]
        return [root]+alternatives[:width-2]+[best]
    by_hash={root['expression_hash']:root}
    for row in rows:
        if not _safe_relative(root,row):continue
        key=row['expression_hash']
        if key in by_hash and by_hash[key]!=row:raise ValueError('conflicting measured frontier identity')
        by_hash[key]=row
    values=[r for r in by_hash.values() if r['expression_hash']==root['expression_hash'] or r['expression_hash'] not in exhausted]
    common=set.intersection(*[set(_gaps(row)) for row in values])
    score={r['expression_hash']:_objectives(r,common) for r in values}
    def dominates(a,b):return all(x>=y for x,y in zip(a,b)) and any(x>y for x,y in zip(a,b))
    alternatives=[r for r in values if r['expression_hash']!=root['expression_hash']
                  and not any(dominates(score[o['expression_hash']],score[r['expression_hash']])
                              for o in values if o['expression_hash']!=r['expression_hash'])]
    best=sorted(alternatives,key=lambda r:_rank(r,common))[:width-1]
    return [root]+best


def choose_parent(archive,attempt_counts,exhausted,*,qualification=False):
    """Least-tested eligible archive member first, then measured rank."""
    available=[r for r in archive if r['expression_hash'] not in exhausted]
    if not available:return None
    common=set.intersection(*[set(_gaps(row)) for row in archive])
    if qualification:return min(available,key=lambda r:(attempt_counts.get(r['expression_hash'],0),_qualification_rank(r)))
    return min(available,key=lambda r:(attempt_counts.get(r['expression_hash'],0),_rank(r,common)))


def enabled(run):
    import json
    path=run/'run_manifest.json'
    if not path.is_file():return False
    policy=json.loads(path.read_text(encoding='utf-8')).get('start_snapshot',{}).get('research_policy',{})
    value=policy.get('repair_frontier_width')
    if value is None:return False
    if type(value) is not int or value!=WIDTH:raise ValueError('invalid sealed Repair frontier width')
    return True


def qualification_enabled(run):
    import json
    path=run/'run_manifest.json'
    if not path.is_file():return False
    flag=json.loads(path.read_text(encoding='utf-8')).get('start_snapshot',{}).get('research_policy',{}).get('repair_qualification_frontier')
    if flag is None:return False
    if flag is not True:raise ValueError('invalid sealed Repair qualification frontier')
    return enabled(run)


def projection(state):
    return dict(archive=[row['expression_hash'] for row in state['archive']],
                admitted=[row['expression_hash'] for row in state['admitted']],
                next_parent=state['parent']['expression_hash'] if state['parent'] else None,
                exhausted=sorted(state['exhausted']),
                attempt_counts=dict(sorted(state['counts'].items())))


def replay(initial,attempts,verify,compare,*,verify_unscorable=None,verify_deferred=None,qualification=False):
    """Replay dispatch from only previously available evidence; settle late arms in arrival order.

    Serial receipts retain the original order. A verified accepted deferred arm
    occupies budget immediately but adds no observations until its explicit
    settlement boundary. Its comparator is always the frozen dispatch parent.
    """
    from copy import deepcopy
    admitted=[];history=[];counts={};exhausted=set();dispatch_inputs={}
    delayed=any('deferred_progress' in a for a in attempts)
    settlements={};orders=[]
    for index,attempt in enumerate(attempts):
        if 'frontier_settlement' not in attempt:continue
        marker=attempt['frontier_settlement']
        if (not isinstance(marker,dict) or set(marker)!={'after_dispatches','order'}
                or not ('deferred_progress' in attempt or attempt.get('async_dispatch') is True) or attempt.get('phase') not in {'checked','unscorable'}
                or type(marker['after_dispatches']) is not int or not index+1<=marker['after_dispatches']<=len(attempts)
                or type(marker['order']) is not int or marker['order']<1):
            raise ValueError('invalid deferred Repair settlement boundary')
        settlements.setdefault(marker['after_dispatches'],[]).append((marker['order'],index))
        orders.append((marker['order'],marker['after_dispatches']))
    ordered=sorted(orders)
    if ([x[0] for x in ordered]!=list(range(1,len(ordered)+1)) or
            any(a[1]>b[1] for a,b in zip(ordered,ordered[1:]))):
        raise ValueError('deferred Repair settlement order changed')
    def state():
        archive=frontier(initial,admitted,exhausted=exhausted,qualification=qualification)
        result=dict(parent=choose_parent(archive,counts,exhausted,qualification=qualification),archive=archive,
                   history=history,counts=counts,exhausted=exhausted,admitted=admitted)
        if delayed:result['dispatch_inputs']=dispatch_inputs
        return result
    def count(parent):counts[parent['expression_hash']]=counts.get(parent['expression_hash'],0)+1
    def settle(parent,attempt,*,already_counted=False):
        plan=attempt['plan']
        if attempt.get('phase')=='unscorable':
            if (not callable(verify_unscorable) or not verify_unscorable(attempt,parent)
                    or attempt.get('children') or attempt.get('max_simulations')!=1
                    or len(plan.get('variants',[]))!=1):
                raise ValueError('unscorable Repair evidence invalid')
            if not already_counted:count(parent)
            return
        children=attempt.get('children',[])
        if not plan.get('variants'):
            if children or attempt['max_simulations']!=0 or already_counted:raise ValueError('invalid exhausted Repair branch')
            exhausted.add(parent['expression_hash']);return
        if len(children)!=1:raise ValueError('incomplete measurement in frontier')
        child=children[0];trace=compare(parent,child,plan)
        if attempt.get('experiment_trace')!=trace:raise ValueError('Repair frontier comparison differs')
        accepted=admit(initial,parent,child,trace,qualification=qualification)
        measured=deepcopy(child);rule=plan.get('decision',{}).get('diagnostic_rule_id')
        if rule and trace['outcome'] in ('accepted','rejected'):
            measured['repair_feedback']=dict(diagnostic_rule_id=rule,accepted=accepted)
        history.append(measured)
        if not already_counted:count(parent)
        if accepted:admitted.append(child)
    activated=False
    for index,attempt in enumerate(attempts):
        current=state();parent=current['parent']
        if (parent is None or attempt['parent_alpha_id']!=parent['alpha_id']
                or attempt['parent_expression_hash']!=parent['expression_hash']):
            raise ValueError('Repair frontier parent lineage changed')
        plan=attempt['plan']
        if plan.get('planner_kind')!='deterministic':raise ValueError('frontier requires deterministic repair')
        verify(plan,parent,history)
        if delayed:dispatch_inputs[index]=dict(parent=deepcopy(parent),history=deepcopy(history))
        deferred='deferred_progress' in attempt
        async_dispatch=attempt.get('async_dispatch') is True
        if (async_dispatch and not activated or activated and attempt.get('max_simulations')==1 and not async_dispatch):
            raise ValueError('asynchronous Repair dispatch receipt missing or premature')
        if deferred:
            if (not callable(verify_deferred) or not verify_deferred(attempt,parent)
                    or attempt.get('max_simulations')!=1 or len(plan.get('variants',[]))!=1):
                raise ValueError('unverified deferred Repair accepted arm')
            activated=True
        if deferred or async_dispatch:
            if attempt.get('max_simulations')!=1 or len(plan.get('variants',[]))!=1:
                raise ValueError('asynchronous Repair arm must be one charged candidate')
            if attempt.get('phase') in {'checked','unscorable'}:
                if 'frontier_settlement' not in attempt:raise ValueError('asynchronous Repair result lacks settlement boundary')
            elif attempt.get('phase') not in {'ready','waiting','blocked','result_unknown','platform_rejected'} or attempt.get('children'):
                raise ValueError('invalid unresolved asynchronous Repair arm')
            elif not deferred and attempt.get('phase') in {'ready','waiting','blocked'} and index!=len(attempts)-1:
                raise ValueError('unresolved active Repair arm is not last')
            count(parent)
        elif attempt.get('phase') in {'checked','unscorable'}:
            settle(parent,attempt)
        elif index!=len(attempts)-1:
            raise ValueError('unresolved Repair frontier attempt is not last')
        for _,deferred_index in sorted(settlements.get(index+1,[])):
            settle(dispatch_inputs[deferred_index]['parent'],attempts[deferred_index],already_counted=True)
    return state()
