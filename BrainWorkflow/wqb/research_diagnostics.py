"""Derived measurement and measured-feedback advisories; never an execution or submission gate."""
from wqb.feature_engineering import field_measurement_hints
from wqb.scout_hypothesis import children

CHECK_FAMILIES={
    'signal':{'LOW_SHARPE','LOW_FITNESS','LOW_RETURNS'},
    'distribution':{'CONCENTRATED_WEIGHT'},
    'trading':{'HIGH_TURNOVER','LOW_TURNOVER','HT_AFTER_COST_SHARPE','HT_TURNOVER','HT_HIGH_TURNOVER_RETURNS_RATIO'},
    'robustness':{'LOW_2Y_SHARPE','LOW_SUB_UNIVERSE_SHARPE','IS_LADDER_SHARPE','LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO','LOW_ROBUST_UNIVERSE_RETURNS'},
    'independence':{'SELF_CORRELATION','PROD_CORRELATION','POOL_ORTHOGONAL','CLUSTER_TEST','DATA_DIVERSITY','REGULAR_SUBMISSION'}
}
FOCUS_GUIDANCE={
    'economic_research':'Weak/unstable measured signal: reconsider mechanism or measurement, not cosmetic parameter tuning.',
    'implementation_review':'Observed distribution/trading issue; only eligible measured signals enter finite Repair under existing policy.',
    'independence_review':'Check independence; a different mechanism may be required. Do not bypass correlation checks.',
    'checks_pending':'Pending checks are unknown, not success or evidence of cause.',
    'inconclusive':'Unavailable or unfamiliar checks; no cause inferred.',
    'no_failed_checks':'No observed failed checks in this feedback; qualification still belongs to complete WQ evidence.'
}

def _names(values):
    if not isinstance(values,list):return None
    out=set()
    for v in values:
        v=v.get('name') if isinstance(v,dict) else v
        if not isinstance(v,str) or not v or len(v)>120:return None
        out.add(v)
    return out


def diagnose_feedback(review):
    """Group actual failure names; do not invent causes, values or thresholds."""
    if not isinstance(review,dict) or not isinstance(review.get('parent'),dict):return None
    parent=review['parent'];failed=_names(parent.get('failed'));pending=_names(parent.get('pending'))
    if failed is None or pending is None or not isinstance(parent.get('metrics'),dict):return None
    issues=[key for key,names in CHECK_FAMILIES.items() if failed & names]
    unknown=failed-set().union(*CHECK_FAMILIES.values())
    if unknown:issues.append('unknown')
    if {'signal','robustness'} & set(issues):focus='economic_research'
    elif unknown:focus='inconclusive'
    elif {'distribution','trading'} & set(issues):focus='implementation_review'
    elif 'independence' in issues:focus='independence_review'
    elif pending:focus='checks_pending'
    else:focus='no_failed_checks'
    return dict(focus=focus,issues=issues,pending=len(pending),guidance=FOCUS_GUIDANCE[focus])


ADVISORIES={
    'vector_representative_level':'A VECTOR average is the representative observed level; do not assume a unique observation, equal economic weights, vector grain, or complete coverage.',
    'raw_amount_level':'Amount/count-like level as a signal: explain scale comparability rather than assuming returns predictability.',
    'ranked_amount_level':'Ranking an amount preserves its size ordering; it does not alone establish an economically scale-adjusted variable.',
    'incompatible_measure_hints':'Additive operands have different measurement hints. Units are not verified; justify a compatible representation.',
    'denominator_not_proven_nonzero':'Raw division denominator has no explicit nonzero policy; verify data support and missing/zero behavior.',
}

def design_measurement_advisories(designs,field_rows):
    """Bounded soft cautions from exact bound fields and the actual AST.

    Text-derived hints are not established units, hence never hard gates.
    Open operators remain usable. No AST rewrite or fabricated missing policy.
    """
    hints={(r['dataset_id'],r['field_id']):field_measurement_hints(r).get('measure_hint','unknown')
           for r in field_rows if isinstance(r,dict) and isinstance(r.get('dataset_id'),str)
           and isinstance(r.get('field_id'),str)}
    vector_fields={(r['dataset_id'],r['field_id']) for r in field_rows if isinstance(r,dict)
                   and isinstance(r.get('dataset_id'),str) and isinstance(r.get('field_id'),str)
                   and r.get('field_type')=='VECTOR'}
    result=[]
    raw={'amount_like','count'}
    ordinal={'rank','ts_rank'}
    comparable={'zscore','ts_zscore','normalize','scale','ts_scale','quantile','ts_quantile'}
    preserves={'abs','vec_avg','reverse','ts_delta','ts_delay','ts_mean','winsorize','ts_backfill'}
    def domain(n,depth=0):
        if depth>48 or not isinstance(n,dict):return 'unknown'
        kind=n.get('kind')
        if kind=='field':return hints.get((n.get('dataset_id'),n.get('field_id')),'unknown')
        if kind=='literal':return 'literal'
        op=n.get('operator');args=[v for _,v in children(n)]
        if op in ordinal:return 'ordinal_like'
        if op in comparable:return 'standardized'
        if kind=='unary' or op in preserves:
            return domain(args[0],depth+1) if args else 'unknown'
        if op in ('+','-','add','subtract') and len(args)>=2:
            a,b=domain(args[0],depth+1),domain(args[1],depth+1)
            return a if a==b else 'unknown'
        if op=='if_else' and len(args)==3:
            a,b=domain(args[1],depth+1),domain(args[2],depth+1)
            return a if a==b else 'unknown'
        return 'unknown'
    def triage(n,arm,idx):
        seen=set()
        def note(code):
            if code not in seen and len(result)<8:
                seen.add(code);result.append(dict(design=idx,arm=arm,code=code,severity='advisory',message=ADVISORIES[code]))
        if domain(n) in raw:note('raw_amount_level')
        if n.get('operator') in ordinal:
            args=[v for _,v in children(n)]
            if args and domain(args[0]) in raw:note('ranked_amount_level')
        def walk(n,protected=(),depth=0):
            if depth>48 or not isinstance(n,dict):return
            op=n.get('operator')
            args=[v for _,v in children(n)]
            if op=='vec_avg' and len(args)==1 and args[0].get('kind')=='field' and (args[0].get('dataset_id'),args[0].get('field_id')) in vector_fields:
                note('vector_representative_level')
            if op in ('+','-','add','subtract') and len(args)>=2:
                a,b=domain(args[0]),domain(args[1])
                if a not in ('literal','unknown') and b not in ('literal','unknown') and a!=b and (a in raw or b in raw):
                    note('incompatible_measure_hints')
            if op in ('/','divide') and len(args)>=2:
                den=args[1]
                if den not in protected and not (den.get('kind')=='literal' and type(den.get('value')) in (int,float) and den['value']!=0):
                    note('denominator_not_proven_nonzero')
            if op=='if_else' and len(args)==3:
                cond=args[0]
                if (cond.get('kind')=='binary' and cond.get('operator')=='>'
                        and cond.get('right')==dict(kind='literal',value=0)):
                    walk(cond,protected,depth+1)
                    walk(args[1],(*protected,cond['left']),depth+1)
                    walk(args[2],protected,depth+1)
                    return
            for child in args:walk(child,protected,depth+1)
        walk(n)
    for idx,d in enumerate(designs[:4]):
        if isinstance(d,dict):
            for arm in ('baseline','treatment'):
                if isinstance(d.get(arm),dict):triage(d[arm],arm,idx)
    return result


def repair_ready_for_seed(row,lane_id,benchmark_rules):
    """Early handoff only to the existing frozen Seed policy, never to submission.

    Require verified platform check values for an isolated implementation
    bottleneck; reuse the narrow measured high-turnover admission when Fitness
    is a cost bottleneck. Incomplete evidence cannot stop economic Scout.
    """
    from wqb.research_seed_stage import normalize_measured_row
    from wqb.seed_policy import select_seeds,_numeric_check,measured_turnover_bottleneck
    if benchmark_rules is None or not isinstance(row,dict) or row.get('status')!='CHECKED' or row.get('hard_pass') is True:
        return False
    try:
        measured=normalize_measured_row(row,lane_id)
        if measured.get('simulation_identity')!=measured.get('expression_hash'):return False
        diagnosis=diagnose_feedback({'parent':measured})
        if diagnosis is None:return False
        if not measured_turnover_bottleneck(measured):
            if diagnosis['focus'] not in ('implementation_review','independence_review'):return False
            if not (_numeric_check(measured,'LOW_SHARPE',{'PASS'},'sharpe')
                    and _numeric_check(measured,'LOW_FITNESS',{'PASS'},'fitness')):
                return False
            valid=False
            # Only new, authoritative numeric full-check evidence can move a
            # strong signal into finite correlation-specific Repair. Old sealed
            # name-only or pending correlation responses do not change routing.
            if diagnosis['focus']=='independence_review':
                from wqb.correlation_research import observed_correlation
                from wqb.seed_policy import _finite
                valid=any(f['source']=='full_check' and f['status']=='FAIL'
                    and _finite(f['value']) and _finite(f['limit']) and f['limit']>0
                    and f['value']>f['limit'] for f in observed_correlation(measured).values())
            for name,direction,metric in (('CONCENTRATED_WEIGHT','gt',None),
                    ('HIGH_TURNOVER','gt','turnover'),('LOW_TURNOVER','lt','turnover')):
                if name not in (_names(measured['failed']) or set()):continue
                evidence=_numeric_check(measured,name,{'FAIL'},metric)
                if evidence and (evidence['value']>evidence['limit'] if direction=='gt' else evidence['value']<evidence['limit']):
                    valid=True
            if not valid:return False
        selection=select_seeds([measured],{},benchmark_rules=benchmark_rules)
        return selection.get('status')=='selected' and len(selection['selected'])==1
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError):
        return False
