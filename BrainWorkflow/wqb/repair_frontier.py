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


def admit(root,parent,child,comparison):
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


def _objectives(row,common):
    m=row['metrics'];gaps=_gaps(row)
    return (m['sharpe'],m['fitness'],m['returns'],-len(_fail(row)),
            *(-gaps[k] for k in sorted(common)))


def _rank(row,common):
    s,f,r,n,*gaps=_objectives(row,common)
    return (-n,-sum(gaps),-s,-f,-r,row['expression_hash'])


def frontier(root,rows,*,width=WIDTH,exhausted=()):
    """Root plus up to width-1 non-dominated measured alternatives.

    All inputs must have previously passed admission; this recomputes the
    root safety conditions and never manufactures absent check scores. Common
    numeric check margins only are used for pairwise comparable ranking.
    """
    if type(width) is not int or not 2<=width<=WIDTH:raise ValueError('invalid frontier width')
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


def choose_parent(archive,attempt_counts,exhausted):
    """Least-tested eligible archive member first, then measured rank."""
    available=[r for r in archive if r['expression_hash'] not in exhausted]
    if not available:return None
    common=set.intersection(*[set(_gaps(row)) for row in archive])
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


def projection(state):
    return dict(archive=[row['expression_hash'] for row in state['archive']],
                admitted=[row['expression_hash'] for row in state['admitted']],
                next_parent=state['parent']['expression_hash'] if state['parent'] else None,
                exhausted=sorted(state['exhausted']),
                attempt_counts=dict(sorted(state['counts'].items())))


def replay(initial,attempts,verify,compare,*,verify_unscorable=None):
    # Re-derive all scheduling decisions from immutable checked observations.
    # verify and compare are the owning run's receipt verifier and comparator.
    from copy import deepcopy
    admitted=[];history=[];counts={};exhausted=set()
    def state():
        archive=frontier(initial,admitted,exhausted=exhausted)
        return dict(parent=choose_parent(archive,counts,exhausted),archive=archive,
                    history=history,counts=counts,exhausted=exhausted,admitted=admitted)
    for index,attempt in enumerate(attempts):
        current=state()
        parent=current['parent']
        if (parent is None or attempt['parent_alpha_id']!=parent['alpha_id']
                or attempt['parent_expression_hash']!=parent['expression_hash']):
            raise ValueError('Repair frontier parent lineage changed')
        plan=attempt['plan']
        if plan.get('planner_kind')!='deterministic':raise ValueError('frontier requires deterministic repair')
        verify(plan,parent,history)
        if attempt.get('phase')=='unscorable':
            if (not callable(verify_unscorable) or not verify_unscorable(attempt,parent)
                    or attempt.get('children') or attempt.get('max_simulations')!=1
                    or len(plan.get('variants',[]))!=1):
                raise ValueError('unscorable Repair evidence invalid')
            counts[parent['expression_hash']]=counts.get(parent['expression_hash'],0)+1
            continue
        if attempt.get('phase')!='checked':
            if index!=len(attempts)-1:raise ValueError('unresolved Repair frontier attempt is not last')
            return current
        children=attempt.get('children',[])
        if not plan.get('variants'):
            if children or attempt['max_simulations']!=0:raise ValueError('invalid exhausted Repair branch')
            exhausted.add(parent['expression_hash']);continue
        if len(children)!=1:raise ValueError('incomplete measurement in frontier')
        child=children[0]
        trace=compare(parent,child,plan)
        if attempt.get('experiment_trace')!=trace:raise ValueError('Repair frontier comparison differs')
        accepted=admit(initial,parent,child,trace)
        measured=deepcopy(child)
        rule=plan.get('decision',{}).get('diagnostic_rule_id')
        if rule and trace['outcome'] in ('accepted','rejected'):
            measured['repair_feedback']=dict(diagnostic_rule_id=rule,accepted=accepted)
        history.append(measured)
        counts[parent['expression_hash']]=counts.get(parent['expression_hash'],0)+1
        if accepted:admitted.append(child)
    return state()
