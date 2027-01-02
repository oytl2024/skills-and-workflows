"""Deterministic source-probe proposal, never runtime or platform authority.

The ordinary Start owner supplies authenticated scope/resources and remaining
limits, and must seal and dispatch through the existing WQ lifecycle. A plan
contains descriptive measurements, not fabricated model hypotheses.
"""
from collections import defaultdict, deque
from copy import deepcopy
import hashlib
import json

from wqb.feature_catalog import build_feature_cards
from wqb.expression_tools import compile_expression
from wqb.cli import simulation_identity_hash


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                                     separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _rotate(items,cursor):
    items=list(items)
    n=cursor%len(items) if items else 0
    return items[n:]+items[:n]


def _interleave(lists):
    queues=[deque(x) for x in lists]
    result=[]
    while any(queues):
        for q in queues:
            if q:result.append(q.popleft())
    return result


def _field_order(cards,cursor,exposure):
    """Round-robin observed domain then dataset; unknown remains eligible."""
    domains=defaultdict(lambda:defaultdict(set))
    for card in cards:
        dataset,field=card['source']
        domains[card['source_domain']][dataset].add((dataset,field))
    cohorts=[]
    for domain in _rotate(sorted(domains,key=lambda x:(x is None,x or '')),cursor):
        dataset_queues=[]
        for dataset in _rotate(sorted(domains[domain]),cursor):
            fields=_rotate(sorted(domains[domain][dataset]),cursor)
            fields.sort(key=lambda pair:exposure.get('/'.join(pair),0))
            dataset_queues.append(fields)
        cohorts.append(_interleave(dataset_queues))
    return _interleave(cohorts)


def prepare_probe_plan(rows,operator_rows,resources,scope,settings,*,period,limit,cursor,
                       excluded=(),exposure=None,typed_contracts=True):
    """Bounded deterministic plan; each field gets a chance before repetition.

    Exclusion is positive-only measured/attempted identity evidence from the
    owner, not proof of completeness. Exposure is an allocation hint, not a
    field-success or causality model. No model or platform calls occur here.
    """
    if (type(limit) is not int or not 1<=limit<=5000 or type(cursor) is not int or cursor<0):
        raise ValueError('probe plan requires a bounded count and nonnegative cursor')
    if (not isinstance(excluded,(tuple,list,set)) or
            any(not isinstance(x,str) or len(x)!=64 or any(c not in '0123456789abcdef' for c in x) for x in excluded)):
        raise ValueError('probe exclusions must be exact positive simulation identities')
    exposure={} if exposure is None else exposure
    if (not isinstance(exposure,dict) or
            any(not isinstance(k,str) or type(v) is not int or v<0 for k,v in exposure.items())):
        raise ValueError('probe exposures must be nonnegative counts')
    from wqb.hypothesis_template_compiler import _settings
    from wqb.seed_policy import _period
    _settings(settings,scope)
    if not isinstance(period,dict) or _period(period) is None:
        raise ValueError('probe requires a frozen measurement period')
    from wqb.live_research_resources import live_mode,verify_resources
    if live_mode(resources):verify_resources(resources,scope)
    cards=build_feature_cards(rows,operator_rows,scope,typed_contracts=typed_contracts)
    order=_field_order(cards,cursor,exposure)
    by_field=defaultdict(list)
    for card in cards:by_field[tuple(card['source'])].append(card)
    queues={p:deque(_rotate(by_field[p],cursor+i)) for i,p in enumerate(order)}
    seen=set(excluded);candidates=[];diagnostics=[];duplicates=0;rejected=0
    def emit(card,probe_kind='single',sources=None):
        nonlocal rejected,duplicates
        compiled=compile_expression(card['ast'],resources,scope)
        if not compiled['valid']:
            rejected+=1
            if len(diagnostics)<16:
                diagnostics.append(dict(feature_id=card['feature_id'],source=card['source'],
                                        diagnostics=compiled['diagnostics']))
            return False
        expression=compiled['expression']
        identity=simulation_identity_hash(expression,settings)
        if identity in seen:
            duplicates+=1;return False
        seen.add(identity)
        candidates.append(dict(feature_id=card['feature_id'],recipe=card['recipe'],
            source=card['source'],sources=sources or [card['source']],probe_kind=probe_kind,
            source_domain=card['source_domain'],observation_sha256=card['observation_sha256'],
            scope=deepcopy(scope),settings=deepcopy(settings),expression=expression,simulation_identity=identity,
            compiler_receipt=compiled,hypothesis_status='not_proposed'))
        return True
    def singles(target):
        while len(candidates)<target and any(queues.values()):
            for pair in order:
                q=queues[pair]
                while q:
                    if emit(q.popleft()):break
                if len(candidates)>=target:break
    # At most one fifth of the budget tests simple, centered interactions or
    # conditional measurements of distinct source variables. These are
    # descriptive probes, not guessed economic hypotheses or a Cartesian scan.
    from wqb.feature_catalog import _regular_signatures
    from wqb.feature_engineering import call,binary,literal
    signatures=_regular_signatures(operator_rows,typed_contracts=typed_contracts)
    levels={pair:next((c for c in by_field[pair] if c['recipe']=='level'),None) for pair in order}
    eligible=[pair for pair in order if levels[pair] is not None]
    interaction_limit=min(limit//5,len(eligible)//2) if 'rank(x)' in signatures else 0
    singles(limit-interaction_limit)
    if interaction_limit and len(candidates)>=limit-interaction_limit:
        count=0;used_pairs=set()
        for index,pair in enumerate(eligible):
            if count>=interaction_limit:break
            first=levels[pair]
            other_order=_rotate(eligible,index+1)
            other_order.sort(key=lambda other:levels[other]['source_domain']==first['source_domain'])
            for other in other_order:
                if other==pair or tuple(sorted((pair,other))) in used_pairs:continue
                second=levels[other]
                # Two independent source operands, rank-centred so a raw
                # amount does not silently dominate the interaction.
                a=binary('-',call('rank',first['ast']),literal(.5))
                b=binary('-',call('rank',second['ast']),literal(.5))
                conditional=(cursor+index)%2==1 and 'if_else(condition,x,y)' in signatures
                if conditional:
                    ast=call('if_else',binary('>',call('rank',second['ast']),literal(.8)),a,literal(0))
                    recipe='conditional_relative_level';kind='conditional'
                else:
                    ast=binary('*',a,b);recipe='joint_relative_level';kind='interaction'
                identity=dict(recipe=recipe,sources=[first['feature_id'],second['feature_id']],ast=ast)
                card=dict(feature_id=_digest(identity),recipe=recipe,source=first['source'],
                    source_domain=first['source_domain'] if first['source_domain']==second['source_domain'] else None,
                    observation_sha256=_digest([first['observation_sha256'],second['observation_sha256']]),ast=ast)
                used_pairs.add(tuple(sorted((pair,other))))
                if emit(card,kind,[first['source'],second['source']]):
                    count+=1;break
    # Missing legal interaction operators are never a reason to leave a
    # valid univariate slot unused.
    singles(limit)
    identity=dict(rows=rows,operator_rows=operator_rows,resources=resources,scope=scope,
                  settings=settings,period=period,limit=limit,cursor=cursor,excluded=sorted(set(excluded)),exposure=exposure)
    plan=dict(origin='deterministic_probe',model_dispatch='not_requested',input_sha256=_digest(identity),
              status='prepared' if candidates else 'no_eligible_probe',
              limit=limit,measurement_period=deepcopy(period),candidate_feature_count=len(cards),duplicates=duplicates,rejected=rejected,
              candidates=candidates,diagnostics=diagnostics)
    return dict(plan,plan_sha256=_digest(plan))


def verify_probe_plan(plan,rows,operator_rows,resources,scope,settings,**kwargs):
    """Reconstruct from original inputs before any execution; never trust a self-rehash."""
    expected=prepare_probe_plan(rows,operator_rows,resources,scope,settings,**kwargs)
    if plan!=expected:
        raise ValueError('probe plan differs from deterministic scoped construction')
    return expected


def unscorable_probe_reason(row):
    """Positive platform proof of a simulation with no actual positions.

    Null fitness or pending checks alone never imply a terminal no-signal
    outcome. Zero counts, returns and turnover plus official error/failure
    checks distinguish this narrow observed case from incomplete evidence.
    """
    from wqb.seed_policy import _research_errors
    if isinstance(row,dict) and row.get('status')=='UNSCORABLE' and row.get('hard_pass') is False:
        from wqb.measurement_window import verified_conflict_proof
        if ('measurement_period' not in row and 'test_period' not in row
                and verified_conflict_proof(row.get('window_conflict'),row.get('alpha_id'),row.get('expression'),row.get('settings'))):
            return 'platform_pnl_window_conflict'
        return None
    if not isinstance(row,dict) or row.get('status')!='CHECKED' or row.get('hard_pass') is not False:
        return None
    metrics=row.get('metrics',{})
    if (not isinstance(metrics,dict) or 'fitness' not in metrics or metrics['fitness'] is not None
            or any(type(metrics.get(k)) not in (int,float) or metrics[k]!=0
                   for k in ('longCount','shortCount','sharpe','returns','turnover'))):
        return None
    checks=metrics.get('checks')
    if not isinstance(checks,list):return None
    actual={(c.get('name'),c.get('result')) for c in checks if isinstance(c,dict)}
    if not {('LOW_FITNESS','ERROR'),('LOW_TURNOVER','FAIL')}<=actual:return None
    errors=set(_research_errors(row))
    if not errors or not errors<={'invalid_baseline_metrics','incomplete_baseline_checks'}:
        return None
    return 'platform_no_positions_fitness_undefined'


def select_probe_anchor(plan,rows,period,*,run_dir=None,technical_rejections=(),unscorable=()):
    """Select one descriptive measured anchor after the owner verifies receipts.

    The caller must independently authenticate its WQ submission/terminal
    check evidence and verify the original plan against frozen inputs. This
    pure reducer neither authenticates remote evidence nor qualifies an Alpha.
    """
    from wqb.seed_policy import _research_errors
    from wqb.benchmark import benchmark_alpha_record
    if (plan.get('origin')!='deterministic_probe' or plan.get('measurement_period')!=period
            or plan.get('plan_sha256')!=_digest({k:v for k,v in plan.items() if k!='plan_sha256'})):
        raise ValueError('probe plan or comparison period changed')
    expected={c['simulation_identity']:c for c in plan['candidates']}
    if len(expected)!=len(plan['candidates']):
        raise ValueError('duplicate prepared probe identity')
    seen={};alphas=set()
    for row in rows:
        identity=row.get('expression_hash')
        candidate=expected.get(identity)
        if (candidate is None or identity in seen or row.get('alpha_id') in alphas
                or row.get('status')!='CHECKED' or _research_errors(row)
                or row.get('expression')!=candidate['expression'] or row.get('settings')!=candidate['settings']
                or row.get('scope')!=candidate['scope'] or row.get('measurement_period')!=period
                or row.get('test_period')!=period):
            raise ValueError('probe measurement differs from its exact frozen candidate')
        seen[identity]=row;alphas.add(row['alpha_id'])
    unscorable_ids=set()
    for row in unscorable:
        identity=row.get('expression_hash')
        candidate=expected.get(identity)
        reason=unscorable_probe_reason(row)
        window_ok=(row.get('requested_period')==period if reason=='platform_pnl_window_conflict'
                   else row.get('measurement_period')==period and row.get('test_period')==period)
        if (candidate is None or identity in seen or identity in unscorable_ids
                or row.get('alpha_id') in alphas or not reason
                or row.get('expression')!=candidate['expression'] or row.get('settings')!=candidate['settings']
                or row.get('scope')!=candidate['scope'] or not window_ok):
            raise ValueError('unscorable probe observation differs from exact frozen identity')
        unscorable_ids.add(identity);alphas.add(row['alpha_id'])
    rejected=set(technical_rejections)
    if (len(rejected)!=len(technical_rejections) or not rejected<=expected.keys()
            or rejected & (seen.keys() | unscorable_ids)):
        raise ValueError('technical probe rejection identity conflicts with measurements')
    result=dict(plan_sha256=plan['plan_sha256'],hypothesis_status='not_proposed',
                measured_count=len(seen),expected_count=len(expected))
    if rejected:
        result['technical_rejected_count']=len(rejected)
    if unscorable_ids:
        result['unscorable_count']=len(unscorable_ids)
    if len(seen)+len(rejected)+len(unscorable_ids)!=len(expected):
        return dict(result,status='awaiting_evidence')
    promising=[]
    tiers={}
    for key,row in seen.items():
        benchmark=benchmark_alpha_record(row,run_dir=run_dir)
        metrics=row['metrics']
        if metrics['returns']<=0:continue
        # Scout's entry threshold is deliberately weaker than Repair's
        # qualification/recoverability threshold. It is a heuristic for
        # spending model reasoning, not a platform gate or robust evidence.
        if benchmark.label in ('hard_pass','repairable_signal'):
            tier=benchmark.label
        elif (benchmark.label=='weak_discard' and metrics['sharpe']>=.6 and metrics['fitness']>=.15
                and .01<=metrics['turnover']<=.70
                and not any(reason.startswith('non_repairable_check:') for reason in benchmark.reasons)):
            tier='weak_signal'
        else:continue
        tiers[key]=tier
        promising.append((tier=='hard_pass',tier=='repairable_signal',benchmark.score,metrics['fitness'],
                          metrics['sharpe'],key))
    if not promising:
        return dict(result,status='no_promising_signal')
    key=max(promising)[-1]
    candidate=expected[key];row=seen[key]
    bindings=candidate['compiler_receipt']['binding']['bindings']
    fields=sorted({(v['dataset_id'],v['field_id'],v['field_type']) for v in bindings.values()})
    direction=dict(signal_direction=-1,parent_simulation_identity=candidate['parent_simulation_identity']) if candidate.get('probe_kind')=='sign_confirmation' else {}
    return dict(result,status='anchor_selected',anchor=dict(row=deepcopy(row),
                 fields=[list(item) for item in fields],feature_id=candidate['feature_id'],
                 recipe=candidate['recipe'],origin='deterministic_probe',signal_tier=tiers[key],**direction))


def prepare_reverse_probe_plan(plan,rows,resources,period,*,limit,excluded=(),run_dir=None):
    """Compile actual sign-confirmation trials from proved negative observations.

    The sign of a past metric is only a triage criterion. No sign-adjusted
    result is ever manufactured; this plan has no submission authority.
    """
    if type(limit) is not int or not 0<=limit<=5000:
        raise ValueError('reverse probe needs a bounded remaining allowance')
    select_probe_anchor(plan,rows,period,run_dir=run_dir)
    candidates={c['simulation_identity']:c for c in plan['candidates']}
    seen=set(candidates)|set(excluded)
    negative=[]
    for row in rows:
        m=row['metrics']
        # Fitness magnitude is a screening statistic, not reversed fitness.
        if m['sharpe']<=-.6 and m['returns']<0 and abs(m['fitness'])>=.15 and m['turnover']>0:
            negative.append(row)
    negative.sort(key=lambda r:(r['metrics']['sharpe'],-abs(r['metrics']['fitness']),r['expression_hash']))
    proposals=[]
    for row in negative:
        if len(proposals)>=limit:break
        parent=candidates[row['expression_hash']]
        if parent.get('probe_kind')=='sign_confirmation':continue
        ast=dict(kind='unary',operator='-',input=deepcopy(parent['compiler_receipt']['ast']))
        compiled=compile_expression(ast,resources,parent['scope'])
        if not compiled['valid']:continue
        identity=simulation_identity_hash(compiled['expression'],parent['settings'])
        if identity in seen:continue
        seen.add(identity)
        child=deepcopy(parent)
        child.update(feature_id=_digest(dict(parent=parent['feature_id'],ast=ast)),
                     probe_kind='sign_confirmation',parent_simulation_identity=row['expression_hash'],
                     expression=compiled['expression'],simulation_identity=identity,compiler_receipt=compiled)
        proposals.append(child)
    body=dict(origin='deterministic_probe',model_dispatch='not_requested',
              status='prepared' if proposals else 'no_eligible_probe',
              measurement_period=deepcopy(period),limit=limit,candidates=proposals,
              parent_plan_sha256=plan['plan_sha256'],parent_measurements_sha256=_digest(rows))
    return dict(body,plan_sha256=_digest(body))
