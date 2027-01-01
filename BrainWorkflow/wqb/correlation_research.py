"""Correlation diagnoses are full-check evidence, not qualification or causal proof."""
from wqb.candidate_evidence import _checks
from wqb.seed_policy import _check_names, _finite

CORRELATION_CHECKS=('PROD_CORRELATION','SELF_CORRELATION')


def observed_correlation(row):
    """Preserve explicit unknown values from legacy name-only summaries."""
    metrics=row.get('metrics',{})
    full=_checks({'is':{'checks':metrics.get('platform_full_checks')}}) or []
    failed,pending=_check_names(row.get('failed'),'FAIL'),_check_names(row.get('pending'),'PENDING')
    facts={}
    for name in CORRELATION_CHECKS:
        status='UNKNOWN'
        source='summary_only'
        value=limit=None
        if failed is not None and pending is not None:
            if name in pending and name not in failed:status='PENDING'
            elif name in failed and name not in pending:status='FAIL'
            item=next((x for x in full if x['name']==name),None)
            if item is not None and not (name in failed and name in pending):
                actual=item['result'].upper()
                consistent=(actual=='FAIL' and status=='FAIL' or
                            actual=='PENDING' and status=='PENDING' or
                            actual=='PASS' and status=='UNKNOWN')
                if consistent:
                    status=actual;source='full_check'
                    value=item.get('value') if _finite(item.get('value')) else None
                    limit=item.get('limit') if _finite(item.get('limit')) else None
                    # A PENDING response has no completed coefficient to compare.
                    if status=='PENDING':value=limit=None
        facts[name]=dict(status=status,value=value,limit=limit,source=source)
    return facts

# Bounded diagnostic admission, not a platform qualification threshold.
# A close-to-threshold root remains in Repair. Require at least three distinct
# comparable, actual failed observations, with at least two Repair children.
MIN_FAMILY_MEASUREMENTS=3
MIN_RELATIVE_CORRELATION_GAP=.10
MAX_RELATIVE_GAP_SPREAD=.10


def verified_family_decorrelation(selected,entries,*,parent_row=None):
    """Caller supplies entries authenticated by the terminal campaign reader.

    Returns a conservative source-bound review, not evidence that every
    possible Repair has been explored or that the proposed mechanism is true.
    """
    try:
        if selected.get('kind')!='repair' or selected.get('dispatch_authority') is not False:
            return None
        row=selected['row'];parent=selected['lineage']['parent_identity']
        scope,period=row['measurement_scope'],row['test_period']
        family=[entry for entry in entries if entry.get('kind')=='repair'
                and entry.get('dispatch_authority') is False
                and entry.get('lineage',{}).get('parent_identity')==parent
                and entry['row'].get('parent_expression_hash')==parent
                and entry['row'].get('measurement_scope')==scope
                and entry['row'].get('test_period')==period]
        if parent_row is not None:
            if (parent_row.get('expression_hash')!=parent or parent_row.get('measurement_scope')!=scope
                    or parent_row.get('test_period')!=period or parent_row.get('status')!='CHECKED'
                    or parent_row.get('hard_pass') is True
                    or any(parent_row['alpha_id']==e['row']['alpha_id'] for e in family)):
                return None
        if (len(family)<2 or len(family)+(parent_row is not None)<MIN_FAMILY_MEASUREMENTS
                or sum(e==selected for e in family)!=1
                or len({e['row']['expression_hash'] for e in family})!=len(family)
                or len({e['row']['alpha_id'] for e in family})!=len(family)
                or any(e['row'].get('status')!='CHECKED' or e['row'].get('hard_pass') is True for e in family)):
            return None
        for name in CORRELATION_CHECKS:
            facts=[observed_correlation(e['row'])[name] for e in family]
            baseline=observed_correlation(parent_row)[name] if parent_row is not None else None
            compared=facts+([baseline] if baseline is not None else [])
            if any(f['source']!='full_check' or f['status']!='FAIL' or not _finite(f['value'])
                   or not _finite(f['limit']) or f['limit']<=0 or f['value']<=f['limit'] for f in compared):
                continue
            if len({f['limit'] for f in compared})!=1:continue
            gaps=[(f['value']-f['limit'])/f['limit'] for f in compared]
            if min(gaps)<MIN_RELATIVE_CORRELATION_GAP or (max(gaps)-min(gaps))/max(gaps)>=MAX_RELATIVE_GAP_SPREAD:
                continue
            measured=[dict(identity=e['row']['expression_hash'],alpha_id=e['row']['alpha_id'],
                repair_action=e['lineage'].get('repair_action'),value=f['value'],limit=f['limit'],
                status=f['status'],sharpe=e['row']['metrics'].get('sharpe'),
                fitness=e['row']['metrics'].get('fitness'),turnover=e['row']['metrics'].get('turnover'))
                for e,f in zip(family,facts)]
            return dict(intent='decorrelation',check=name,parent_identity=parent,
                **({'original_parent_observation':baseline} if baseline is not None else {}),
                selected_identity=row['expression_hash'],measured_attempts=measured,
                reason='verified_repeated_high_correlation_without_material_gap_improvement',
                dispatch_authority=False,submission_qualified=False)
        return None
    except (KeyError,TypeError,ValueError,ZeroDivisionError):
        return None

def is_decorrelation_handoff(row):
    """An unchanged parent admitted by verified historical campaign evidence."""
    review=row.get('campaign_correlation_review') or {}
    if (row.get('campaign_resume_stage')!='scout' or row.get('hard_pass') is True
            or review.get('intent')!='decorrelation' or review.get('selected_identity')!=row.get('expression_hash')
            or review.get('dispatch_authority') is not False or review.get('submission_qualified') is not False):
        return False
    fact=observed_correlation(row).get(review.get('check'),{})
    return fact.get('source')=='full_check' and fact.get('status')=='FAIL'
