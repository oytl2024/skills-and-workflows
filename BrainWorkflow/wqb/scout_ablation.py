"""Diagnostic control arm for a measured Scout contrast.
An ablation may reuse authenticated same-task measurements or compile the
exact newly introduced numeric subtree; it never fabricates a new hypothesis.
"""
from copy import deepcopy

from wqb.scout_hypothesis import exact_fields,walk,PREDICATE_CALLS
from wqb.expression_tools import compile_expression,COMPARISONS
from wqb.cli import simulation_identity_hash


def _same_measurement(row,identity,claim):
    return (row.get('status')=='CHECKED' and row.get('expression_hash')==identity
            and row.get('scope')==claim['scope'] and row.get('settings')==claim['settings']
            and row.get('measurement_period')==claim['period'] and row.get('test_period')==claim['period'])


def plan_ablation(kind,design,resources,claim,history):
    """Derive an exact diagnostic before dispatch, without changing the parent."""
    base=design['baseline'];child=design['treatment'];parent=history['parent']['row']
    added=exact_fields(child)-exact_fields(base)
    common=dict(kind=kind,scope=deepcopy(claim['scope']),settings=deepcopy(claim['settings']),
                period=deepcopy(claim['period']))
    if kind=='parent_only' or (kind=='remove_interaction' and not added):
        if not _same_measurement(parent,parent['expression_hash'],claim):
            raise ValueError('ablation parent measurement identity changed')
        return dict(common,source='reused',expression=parent['expression'],simulation_identity=parent['expression_hash'],row=deepcopy(parent))
    if kind!='new_variable_only' or not added:
        raise ValueError('requested interaction removal not derivable without inventing a new control')
    eligible=[]
    for node in walk(child):
        if exact_fields(node)!=added:continue
        if node.get('kind')=='literal' or node.get('operator') in PREDICATE_CALLS|set(COMPARISONS):continue
        eligible.append(node)
    # Use the largest exact subexpression containing all new variables,
    # never a separately assumed sign, normalization, or synthetic control.
    eligible.sort(key=lambda node:len(list(walk(node))),reverse=True)
    diagnostics=[]
    for node in eligible:
        compiled=compile_expression(node,resources,claim['scope'])
        if not compiled.get('valid'):
            diagnostics.extend(compiled.get('diagnostics',[])[:2]);continue
        expression=compiled['expression'];identity=simulation_identity_hash(expression,claim['settings'])
        common.update(ast=deepcopy(node),expression=expression,simulation_identity=identity,compiler_receipt=compiled)
        for row in history['rows']:
            if row['expression_hash']==identity:
                if not _same_measurement(row,identity,claim) or row['expression']!=expression:
                    raise ValueError('ablation identity conflicts with existing evidence')
                return dict(common,source='reused',row=deepcopy(row))
        if claim['limits'].get('ablation_simulations',0)<1:
            raise ValueError('required ablation exceeds sealed simulation allowance')
        return dict(common,source='fresh')
    raise ValueError('new-variable-only ablation has no exact legal numeric measurement subtree: '+str(diagnostics[:3])[:350])

def verify_ablation_plan(directory,package,claim,history):
    """Recompute diagnostic authority from the returned canonical answer."""
    from wqb.retrieval_research_planning import read_design_task
    if 'economic_audit' not in package:return None
    task=read_design_task(directory)
    actual=plan_ablation(package['economic_audit']['ablation'],task['answer']['designs'][0],
                         task['result']['resources'],claim,history)
    if package.get('ablation')!=actual:
        raise ValueError('Scout diagnostic ablation plan changed')
    return actual


def _fresh_record(run,directory,package,claim,plan,row,location):
    from wqb.scout_rounds import _accepted_location
    from wqb.research_group import _digest
    from wqb.seed_policy import _research_errors
    from wqb.stage_outcomes import validate_checked_rows
    from wqb.probe_plan import unscorable_probe_reason
    if row.get('status')=='UNSCORABLE':
        from wqb.scout_execution import verify_scout_arm_conflict
        from wqb.semantic_compilation import _safe
        verify_scout_arm_conflict(run,_safe(directory,'ablation'),claim,package,plan,'ablation',row,location)
    elif (not _same_measurement(row,plan['simulation_identity'],claim)
            or row['expression']!=plan['expression'] or location!=_accepted_location(run,plan['simulation_identity'])):
        raise ValueError('ablation measurement differs from its sealed accepted identity')
    unscorable=unscorable_probe_reason(row)
    if not unscorable and (len(validate_checked_rows([row]))!=1 or _research_errors(row)):
        raise ValueError('ablation measurement incomplete or invalid')
    return dict(kind=plan['kind'],source='fresh',row=row,location=location,
                plan_sha256=_digest(plan),package_sha256=_digest(package),
                scorable=not bool(unscorable),**({'unscorable_reason':unscorable} if unscorable else {}))


def read_ablation(run,directory,package,claim,history):
    from wqb.research_group import _read,_digest
    from wqb.semantic_compilation import _safe
    plan=verify_ablation_plan(directory,package,claim,history)
    if plan is None:return None
    if plan['source']=='reused':
        return dict(kind=plan['kind'],source='reused',row=plan['row'],scorable=True,plan_sha256=_digest(plan))
    work=_safe(directory,'ablation')
    record=_read(_safe(work,'results.json'))
    if (_read(_safe(work,'execution.json'))!=dict(package_sha256=_digest(package),plan_sha256=_digest(plan))
            or _read(_safe(work,'checked.json'))!=dict(results_sha256=_digest(record))
            or record!=_fresh_record(run,directory,package,claim,plan,record['row'],record['location'])):
        raise ValueError('ablation terminal receipt changed')
    resume=_safe(work,'resume.json')
    if resume.is_file():
        if (_read(resume)!=dict(plan_sha256=_digest(plan),location_sha256=_digest(record['location']))
                or _read(_safe(work,'reconciled.json'))!=dict(resume_sha256=_digest(_read(resume)),results_sha256=_digest(record))):
            raise ValueError('ablation accepted read reconciliation changed')
    return record


def verify_ablation_dispatch(run,directory,package,claim,history,payload):
    """Only the exact extra diagnostic, prior to the treatment, may POST."""
    from wqb.research_group import _read,_digest
    from wqb.semantic_compilation import _safe
    from wqb.generator import simulation_payload
    plan=verify_ablation_plan(directory,package,claim,history)
    if not plan or plan['source']!='fresh':return False
    work=_safe(directory,'ablation')
    if _safe(work,'checked.json').is_file():
        read_ablation(run,directory,package,claim,history)
        return False
    if (_read(_safe(work,'execution.json'))!=dict(package_sha256=_digest(package),plan_sha256=_digest(plan))
            or any(_safe(work,name).exists() for name in ('results.json','resume.json','unresolved.json'))
            or payload!=simulation_payload(plan['settings'],plan['expression'])):
        raise ValueError('ablation POST differs from the exact fresh diagnostic seal')
    if plan['simulation_identity'] in {r['expression_hash'] for r in history['rows']}:
        raise ValueError('ablation should reuse already measured identity')
    return True


def execute_ablation(run,directory,claim,owner,package,config,history):
    """Use normal WQ budget/POST/poll lifecycle; accepted read recovery only."""
    from wqb import cli,simulator
    from wqb.generator import simulation_payload
    from wqb.scout_rounds import verify_round_owner,_accepted_location,_history
    from wqb.scout_execution import fetch_scout_arm
    from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV,check_submission_allowed,runtime_limit
    from wqb.research_group import _read,_write,_digest
    from wqb.semantic_compilation import _safe
    import json,os,time
    from datetime import datetime,timezone
    plan=verify_ablation_plan(directory,package,claim,history)
    if plan is None or plan['source']=='reused':return 'checked'
    work=_safe(directory,'ablation');work.mkdir(parents=True,exist_ok=True)
    if _safe(work,'checked.json').exists():
        read_ablation(run,directory,package,claim,history)
        return 'checked'
    prior=os.environ.get(DEADLINE_ENV)
    if os.environ.get(CONTROL_ENV)!=str(run) or not prior:return 'unresolved'
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(claim['claimed_at'])).total_seconds()
    remaining=claim['limits']['planning_seconds']+runtime_limit(claim['limits']['execution_seconds'])-elapsed
    deadline=min(float(prior),time.monotonic()+remaining)
    if deadline<=time.monotonic():return 'unresolved'
    seal=dict(package_sha256=_digest(package),plan_sha256=_digest(plan))
    execution=_safe(work,'execution.json')
    resumed=None
    if execution.exists():
        # If the original POST is uncertain, no location proof exists and no
        # subsequent request is made. One accepted read is allowed, never POST.
        if _read(execution)!=seal or any(_safe(work,n).exists() for n in ('resume.json','results.json','reconciled.json')):
            return 'unresolved'
        try:location=_accepted_location(run,plan['simulation_identity'])
        except (ValueError,OSError,KeyError):return 'unresolved'
        resumed=dict(plan_sha256=_digest(plan),location_sha256=_digest(location))
        with _safe(work,'resume.json').open('x',encoding='utf-8') as f:json.dump(resumed,f)
    else:
        with execution.open('x',encoding='utf-8') as f:json.dump(seal,f)
    payload=simulation_payload(plan['settings'],plan['expression'])
    def fence(lane,actual):
        if lane!=run or time.monotonic()>=deadline or _read(_safe(directory,'package.json'))!=package:
            raise ValueError('ablation execution authority changed')
        verify_round_owner(directory,owner,sealed=True)
        if not verify_ablation_dispatch(run,directory,package,claim,history,actual):
            raise ValueError('ablation is no longer a fresh diagnostic')
    try:
        os.environ[DEADLINE_ENV]=str(deadline)
        client=cli.build_client(dict(request_timeout_seconds=config.get('request_timeout_seconds',30),
            max_retries=config.get('max_retries',1),base_backoff_seconds=config.get('base_backoff_seconds',3),
            active_workflow_run_dir=str(run)))
        client.measurement_window_required=True
        if resumed is None:
            fence(run,payload)
            client.before_simulation_reservation=fence
            location=simulator.submit_simulation(client,payload)
            if location!=_accepted_location(run,plan['simulation_identity']):
                raise ValueError('ablation accepted location changed')
        else:
            def refuse(*_):raise ValueError('ablation accepted read is not POST authority')
            client.before_simulation_reservation=refuse
        progress=simulator.poll_simulation(client,location)
        row=fetch_scout_arm(client,run,work,claim,package,plan,'ablation',simulator.extract_alpha_id(progress),location)
        if _history(run,claim['round'])!=history:raise ValueError('ablation parent changed during measurement')
        check_submission_allowed()
        record=_fresh_record(run,directory,package,claim,plan,row,location)
        _write(_safe(work,'results.json'),record)
        if resumed is not None:_write(_safe(work,'reconciled.json'),dict(resume_sha256=_digest(resumed),results_sha256=_digest(record)))
        _write(_safe(work,'checked.json'),dict(results_sha256=_digest(record)))
        return 'checked'
    except Exception as error:
        if not _safe(work,'unresolved.json').exists():_write(_safe(work,'unresolved.json'),dict(error_type=type(error).__name__))
        return 'unresolved'
    finally:
        os.environ[DEADLINE_ENV]=prior
