"""Independent non-authorizing Alpha type screens based on observed platform checks.

Power Pool basic criteria are not Regular thresholds. Account-specific theme,
region constraints, description, onboarding/monthly allowance and final
eligibility are separate evidence obligations. This module never submits or
changes the existing Regular candidate gate.
"""
import ast
import math
import hashlib

from wqb.brain_expression_syntax import parse_expression
from wqb.expression import is_power_pool_complexity_ok, BACKFILL_OPERATORS_EXCLUDED_FROM_POWER_POOL

BASIC_CHECKS={'LOW_TURNOVER','HIGH_TURNOVER','LOW_SUB_UNIVERSE_SHARPE'}
ROBUST_CHECKS={'LOW_ROBUST_UNIVERSE_SHARPE.WITH_RATIO','LOW_ROBUST_UNIVERSE_RETURNS'}
DESCRIPTION_CHECKS={'POWER_POOL_DESCRIPTION_LENGTH','POWER_POOL_DESCRIPTION_FORMAT'}


def _status(checks,name):
    item=next((c for c in checks if c.get('name')==name),None)
    return item.get('result','UNKNOWN').upper() if isinstance(item,dict) else 'UNKNOWN'


def _number(value):
    return type(value) in (int,float) and math.isfinite(value)


def power_pool_screen(alpha_id,detail,checks,*,full_check=False):
    """Return a cheap pre-screen, not final field semantics, theme or quota authority."""
    if (not isinstance(detail,dict) or detail.get('id')!=alpha_id or detail.get('status')!='UNSUBMITTED'
            or not isinstance(detail.get('regular'),dict) or not isinstance(detail.get('settings'),dict)
            or not isinstance(detail.get('is'),dict)):
        return None
    regular=detail['regular'];settings=detail['settings'];metrics=detail['is']
    code=regular.get('code');server_count=regular.get('operatorCount')
    if (not isinstance(code,str) or type(server_count) is not int or server_count<0
            or not isinstance(settings.get('region'),str) or type(settings.get('delay')) is not int
            or not isinstance(settings.get('universe'),str) or not _number(metrics.get('sharpe'))):
        return None
    try:
        node=parse_expression(code)
        functions={id(x.func) for x in ast.walk(node) if isinstance(x,ast.Call)}
        names={x.id for x in ast.walk(node) if isinstance(x,ast.Name) and id(x) not in functions}
        complexity=is_power_pool_complexity_ok(code,names,8,3)
        local_total=sum(complexity.operators.values())
    except (ValueError,TypeError,SyntaxError,RecursionError,OverflowError):
        return None
    fails=[];missing=[]
    if metrics['sharpe']<1.:fails.append('power_pool_sharpe_below_1')
    if complexity.operator_count>8:fails.append('power_pool_operator_count_over_8')
    if complexity.field_count>3:fails.append('power_pool_field_count_over_3')
    if (server_count not in (local_total,complexity.operator_count)
            or any(x not in ('operator_count '+str(complexity.operator_count)+' exceeds 8',
                            'field_count '+str(complexity.field_count)+' exceeds 3') for x in complexity.reasons)):
        missing.append('complexity_not_reconciled_with_platform')
    required=BASIC_CHECKS|{c['name'] for c in checks if c.get('name') in ROBUST_CHECKS}
    if settings['region']=='ASI' and not (required & ROBUST_CHECKS):
        missing.append('robust_universe_check_unverified')
    for name in sorted(required):
        status=_status(checks,name)
        if status=='FAIL':fails.append(name)
        elif status!='PASS':missing.append(name)
    # Do not treat an estimated AST field count as a certified catalog
    # binding or a PASS result as proof of numeric correlation value.
    can_check=not fails and not missing
    corr=_status(checks,'POWER_POOL_CORRELATION') if full_check else 'UNKNOWN'
    if full_check and corr=='FAIL':fails.append('POWER_POOL_CORRELATION')
    elif corr!='PASS':missing.append('power_pool_correlation_unverified')
    status='basic_checks_fail' if fails else ('basic_checks_pass' if not missing else 'potential')
    if any(_status(checks,name)!='PASS' for name in DESCRIPTION_CHECKS):
        missing.append('description_requirement_unresolved')
    missing.extend(['catalog_field_binding_unverified','account_theme_and_quota_unverified'])
    return dict(status=status,should_check=can_check and not full_check,
                expression_sha256=hashlib.sha256(code.encode('utf-8')).hexdigest(),
                operator_count=complexity.operator_count,platform_operator_count=server_count,
                field_count_estimate=complexity.field_count,sharpe=metrics['sharpe'],
                correlation_check=corr,failed=fails,unresolved=missing,
                submission_qualified=False)


ATOM_IS_CHECKS=BASIC_CHECKS|{'LOW_SHARPE','LOW_FITNESS','CONCENTRATED_WEIGHT','LOW_2Y_SHARPE'}
ATOM_FULL_CHECKS={'SELF_CORRELATION','PROD_CORRELATION','REGULAR_SUBMISSION'}
# These are separate incentive routes, not required ATOM tests. Unrecognised
# FAIL/PENDING checks remain unresolved, rather than silently waived.
ATOM_OTHER_ROUTES={'IS_LADDER_SHARPE','POWER_POOL_CORRELATION',*DESCRIPTION_CHECKS,
                   'MATCHES_COMPETITION','MATCHES_THEMES','MATCHES_PYRAMID',
                   'HT_TURNOVER','HT_HIGH_TURNOVER_RETURNS_RATIO','OSMOSIS_ALLOCATION'}


def atom_screen(alpha_id,detail,checks,*,full_names=()):
    """Consultant ATOM: regular IS tests plus actual 2Y test, not IS Ladder.

    The platform's exact classification and reported limit take precedence
    over generic D0/D1 examples. This is evidence, not submission authority.
    """
    if (not isinstance(detail,dict) or detail.get('id')!=alpha_id or detail.get('status')!='UNSUBMITTED'
            or not isinstance(detail.get('regular'),dict) or not isinstance(detail.get('settings'),dict)
            or not isinstance(detail.get('is'),dict)):
        return None
    code=detail['regular'].get('code');settings=detail['settings']
    if not isinstance(code,str) or not code.strip() or not isinstance(settings.get('region'),str):return None
    classes=detail.get('classifications') or []
    single=any(isinstance(x,dict) and x.get('id')=='DATA_USAGE:SINGLE_DATA_SET' for x in classes)
    required=ATOM_IS_CHECKS|({c['name'] for c in checks if c.get('name') in ROBUST_CHECKS})
    if settings['region']=='CHN':required=required|{'LOW_RETURNS'}|ROBUST_CHECKS
    elif settings['region']=='ASI':required=required|ROBUST_CHECKS
    fails=[];missing=[]
    for name in sorted(required):
        status=_status(checks,name)
        if status=='FAIL':fails.append(name)
        elif status!='PASS':missing.append(name)
    # Region-specific investability is required in these markets. Do not guess
    # a check name/threshold if the server has not actually reported one.
    if settings['region'] in {'ASI','JPN','HKG','TWN','KOR'} and settings.get('maxTrade')!='ON':
        trial=[c for c in checks if 'INVESTABILITY' in c['name'].upper()]
        if not trial or any(c['result'].upper()!='PASS' for c in trial):missing.append('investability_check_unverified')
    for item in checks:
        name=item['name'];status=item['result'].upper()
        if name in required|ATOM_FULL_CHECKS|ATOM_OTHER_ROUTES|{'DATA_DIVERSITY'}:continue
        if status=='FAIL':fails.append(name)
        elif status not in {'PASS','WARNING'} and name not in {'DATA_DIVERSITY'}:missing.append(name)
    can_check=single and not fails and not missing
    full_names=set(full_names)
    for name in sorted(ATOM_FULL_CHECKS):
        status=_status(checks,name)
        if name in full_names and status=='FAIL':fails.append(name)
        elif name not in full_names or status!='PASS':missing.append(name)
    if any(c['name']=='DATA_DIVERSITY' for c in checks):
        if _status(checks,'DATA_DIVERSITY')=='FAIL':fails.append('DATA_DIVERSITY')
        elif 'DATA_DIVERSITY' not in full_names or _status(checks,'DATA_DIVERSITY') not in {'PASS','WARNING'}:
            missing.append('DATA_DIVERSITY')
    if not single:missing.append('platform_single_dataset_classification_unverified')
    status=('platform_checks_fail' if fails else ('platform_checks_pass' if single and not missing else
                'single_dataset_potential' if single else 'unverified'))
    return dict(status=status,should_check=can_check and not full_names,
        platform_single_dataset=single,expression_sha256=hashlib.sha256(code.encode('utf-8')).hexdigest(),
        two_year_sharpe_check=_status(checks,'LOW_2Y_SHARPE'),excluded_checks=['IS_LADDER_SHARPE'],
        failed=fails,unresolved=missing+['catalog_dataset_binding_unverified'],submission_qualified=False)


def screen_routes(alpha_id,detail,checks,*,full_check,regular_hard_pass,atom_full_names=()):
    pp=power_pool_screen(alpha_id,detail,checks,full_check=full_check)
    atom=atom_screen(alpha_id,detail,checks,full_names=atom_full_names)
    if pp is None and atom is None:return None
    return dict(regular=dict(platform_hard_checks_pass=regular_hard_pass,
                quota_check=_status(checks,'REGULAR_SUBMISSION'),submission_qualified=False),
                power_pool=pp,atom=atom)


def bind_route_fields(summary,candidate):
    """Use the exact already-verified compiler binding, not inferred field names."""
    from copy import deepcopy
    from dataclasses import replace
    from wqb.expression import GROUPING_FIELDS
    routes=summary.metrics.get('submission_routes')
    if not isinstance(routes,dict) or not isinstance(candidate,dict):return summary
    try:
        pp=routes.get('power_pool');atom=routes.get('atom');code=candidate['expression']
        compiled=candidate.get('compiler_receipt') or {}
        binding=compiled.get('binding') or candidate.get('binding')
        if (not isinstance(binding,dict) or binding.get('bound_expression')!=code
                or any(x.get('expression_sha256')!=hashlib.sha256(code.encode('utf-8')).hexdigest()
                       for x in (pp,atom) if isinstance(x,dict))):
            return summary
        values=list(binding['bindings'].values())
        if not values or any(not isinstance(v.get(k),str) or not v[k] for v in values for k in ('field_id','dataset_id','field_type')):
            return summary
        grouping=GROUPING_FIELDS|{'split','adjfactor'}
        node=parse_expression(code)
        funcs={id(x.func) for x in ast.walk(node) if isinstance(x,ast.Call)}
        names={x.id for x in ast.walk(node) if isinstance(x,ast.Name) and id(x) not in funcs}-grouping
        bound={v['field_id'] for v in values}-grouping
        if names!=bound:return summary
        datasets={v['dataset_id'] for v in values if v['field_id'] not in grouping}
        if any(isinstance(x,ast.Call) and isinstance(x.func,ast.Name) and x.func.id in {'inst_pnl','convert'} for x in ast.walk(node)):
            datasets.add('pv1')
        updated=deepcopy(routes);pp=updated.get('power_pool');atom=updated.get('atom')
        if isinstance(pp,dict) and len(bound)==pp['field_count_estimate']:
            pp['field_count_verified']=len(bound)
            pp['unresolved']=[reason for reason in pp['unresolved'] if reason!='catalog_field_binding_unverified']
        if isinstance(atom,dict):
            atom['dataset_count_verified']=len(datasets)
            atom['unresolved']=[reason for reason in atom['unresolved'] if reason!='catalog_dataset_binding_unverified']
            if len(datasets)!=1:
                atom['status']='not_single_dataset';atom['should_check']=False
                if atom['platform_single_dataset']:atom['unresolved'].append('platform_catalog_dataset_count_conflict')
            elif atom['status']=='unverified':atom['status']='single_dataset_potential'
        return replace(summary,metrics={**summary.metrics,'submission_routes':updated})
    except (KeyError,ValueError,TypeError,AttributeError,SyntaxError,RecursionError):return summary
