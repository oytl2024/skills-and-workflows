"""Incremental Scout: one durable economic round with bounded sealed implementations.

The initial tree owns the first measured family; this module references that evidence,
never replays the chosen parent, and uses the existing broker and POST fence.
New Scout tasks default to preview; only a newly sealed independent task with an
explicit launch grant and acknowledged second Start enters the group driver.
"""
from datetime import datetime, timezone
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import os
import time

from wqb.console_start import read_start_request
from wqb.daily_simulation_budget import read_daily_budget, remaining_submission_allowance
from wqb.experiment_tree import route_pair, validate_tree
from wqb.research_group import _digest, _read, _write, group_for_run, check_account_cooldown
from wqb.research_tasks import task_for_root
from wqb.research_tree import _boundary, _load, _comparison, _measurements, _verify_plan
from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV, check_submission_allowed, runtime_limit
from wqb.semantic_compilation import _safe
from wqb.stage_outcomes import validate_checked_rows


def _directory(run, index):
    return _safe(run, f'scout_rounds/round-{index}')


def _ledger(run):
    workspace, task = task_for_root(run.parent)
    return _read(_safe(workspace, 'research_groups/simulation_reservations.json'))


# One bounded re-entry for a confirmed accepted simulation after recoverable
# read failures. Never retry an unknown POST or a terminal/semantic failure.
_RECOVERABLE_ACCEPTED_READ_ERRORS = frozenset({
    'Timeout','ReadTimeout','ConnectTimeout','ConnectionError',
    'SimulationPollTimeout','RuntimeBudgetExhausted',
})


def _accepted_location(run, identity):
    from urllib.parse import urlsplit
    import re
    from wqb.client import wqb_api_url
    entry=_ledger(run).get(identity,{})
    group=group_for_run(run)
    status=entry.get('status_code')
    location=entry.get('progress_url')
    if (entry.get('group_id')!=group['group_id'] or entry.get('run_id')!=run.name
            or entry.get('submission_status')!='sent' or type(status) is not int
            or not 200<=status<300 or not isinstance(location,str) or not location):
        raise ValueError('Scout child has no verified accepted submission')
    url=urlsplit(wqb_api_url(location))
    parts=url.path.strip('/').split('/')
    if (len(parts)!=2 or parts[0]!='simulations' or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',parts[1])
            or url.query or url.fragment):
        raise ValueError('Scout accepted progress location is not an exact simulation')
    return location


def _resume_binding(run,directory,claim,package,node,*,workdir=None):
    workdir=directory if workdir is None else workdir
    if _read(_safe(workdir,'execution.json'))!=dict(package_sha256=_digest(package)):
        raise ValueError('Scout accepted execution seal changed')
    unresolved=_read(_safe(workdir,'unresolved.json'))
    if (not isinstance(unresolved,dict) or set(unresolved)!={'error_type'}
            or unresolved['error_type'] not in _RECOVERABLE_ACCEPTED_READ_ERRORS):
        raise ValueError('Scout unresolved outcome is not a recoverable accepted read')
    identity=node['expected']['treatment']['simulation_identity']
    location=_accepted_location(run,identity)
    return dict(claim_sha256=_digest(claim),package_sha256=_digest(package),
                simulation_identity=identity,progress_url_sha256=hashlib.sha256(location.encode()).hexdigest(),
                unresolved_sha256=_digest(unresolved))


def _verify_reconciled_round(run,directory,claim,package,result,*,workdir=None):
    """Preserve the original failure and bind one successful read-only resume."""
    workdir=directory if workdir is None else workdir
    unresolved=_safe(workdir,'unresolved.json')
    resume=_safe(workdir,'resume.json')
    reconciled=_safe(workdir,'reconciled.json')
    if _safe(workdir,'resume_failure.json').exists():
        raise ValueError('Scout round has failed reconciliation evidence')
    if not any(p.exists() for p in (unresolved,resume,reconciled)):
        return
    if not all(p.is_file() for p in (unresolved,resume,reconciled)):
        raise ValueError('Scout unresolved round lacks complete reconciliation')
    from wqb.scout_execution import _node
    binding=_resume_binding(run,directory,claim,package,_node(run,package,claim,directory=directory,identity=result['child']['row']['expression_hash']),workdir=workdir)
    if (_read(resume)!=binding or _read(reconciled)!=dict(resume_sha256=_digest(binding),
            results_sha256=_digest(result))):
        raise ValueError('Scout accepted read reconciliation changed')


def _allowance(run):
    budget=read_daily_budget(run)
    return min(budget['remaining'],budget['task_remaining'],remaining_submission_allowance(run))


def _arm_fields(node, arm):
    binding = next(a['binding'] for a in node['pair_receipt']['experiment']['arms'] if a['arm_id'] == arm)
    return sorted({(v['dataset_id'], v['field_id'], v['field_type']) for v in binding['bindings'].values()})


def _measured(run, node, arm, row, ledger, location=None):
    """Check the actual evaluation identity and its owning, terminal submitted record."""
    expected = node['expected'][arm]
    identity = expected['simulation_identity']
    group = group_for_run(run)
    entry = ledger.get(identity, {})
    from wqb.seed_policy import _research_errors
    if (len(validate_checked_rows([row])) != 1 or _research_errors(row)
            or row['expression_hash'] != identity or row['expression'] != expected['expression']
            or row['settings'] != expected['settings'] or row.get('scope') != expected['scope']
            or row.get('measurement_period') != expected['period'] or row.get('test_period') != expected['period']
            or entry.get('group_id') != group['group_id'] or entry.get('run_id') != run.name
            or entry.get('submission_status') != 'sent' or not entry.get('progress_url')
            or (location is not None and entry['progress_url'] != location)):
        raise ValueError('incremental Scout measurement identity or owner changed')
    return dict(row=row, fields=[list(x) for x in _arm_fields(node, arm)],
                location=entry['progress_url'])


def _compared(run, node, rows):
    snapshot = _read(_safe(run, 'run_manifest.json'))['start_snapshot']
    comparison = _comparison(node, rows, route_pair(node, _measurements(rows)), snapshot)
    if comparison['outcome'] not in ('accepted', 'rejected'):
        raise ValueError('incremental Scout requires a complete comparable pair')
    return comparison


def _probe_initial(run):
    """An actually measured descriptive parent, without an economic fork."""
    from wqb.probe_runtime import read_measured_probe
    proof=read_measured_probe(run)
    result=proof['result']
    if result['status']!='anchor_selected':
        raise ValueError('descriptive probes yielded no eligible measured Scout anchor')
    anchor=result['anchor']
    row=anchor['row']
    parent=dict(row=row,fields=anchor['fields'],location=proof['original_location'] if proof.get('campaign_source_reference') else _accepted_location(run,row['expression_hash']))
    return dict(initial_probe=proof['preparation_sha256'],source_evidence=proof['evidence'],
        probe_origin=dict(hypothesis_status=row.get('campaign_stage_lineage',{}).get('hypothesis_status','not_proposed'),feature_id=anchor['feature_id'],
            recipe=anchor['recipe'],measured_count=result['measured_count'],identity=row['expression_hash'],
            **{k:result[k] for k in ('unscorable_count','technical_rejected_count') if k in result},
            **{k:anchor[k] for k in ('signal_direction','parent_simulation_identity') if k in anchor}),
        evaluator_sha256=_digest(_read(_safe(run,'run_manifest.json'))['start_snapshot']['tree_comparison_policy']),
        rows=proof['rows'],parent=parent,comparison=None,rounds=[])


def _initial(run, *, hypothesis_forks=None):
    """Rebuild initial evidence from the actual consumed plan and checked source files."""
    from wqb.tree_runtime import _collect, _sources
    attachment, snapshot = _load(run)
    tree = attachment['tree']
    from wqb.scout_implementation import current_nodes,select_comparison
    nodes=current_nodes(tree)
    sources = _sources(run, require_all=True)
    evidence = []
    for source, plan in sources:
        _verify_plan(run, attachment, plan)
        evidence.append(dict(plan_id=plan['plan_id'], source=source.name,
            sha256=hashlib.sha256(_safe(source, 'all_alphas.jsonl').read_bytes()).hexdigest()))
    rows = _collect(run, sources)
    expected_count=1+len(nodes)
    if len(rows)!=expected_count or len({r['alpha_id'] for r in rows})!=expected_count:
        raise ValueError('incremental Scout requires every sealed initial measurement')
    by_id = {r['expression_hash']: r for r in rows}
    ledger = _ledger(run)
    baseline=_measured(run,nodes[0],'baseline',by_id[nodes[0]['expected']['baseline']['simulation_identity']],ledger)
    treatments=[];comparisons=[]
    for node in nodes:
        _parent_matches(node,baseline)
        child=_measured(run,node,'treatment',by_id[node['expected']['treatment']['simulation_identity']],ledger)
        treatments.append(child)
        comparisons.append(_compared(run,node,[baseline['row'],child['row']]))
    selected=select_comparison(comparisons)
    comparison=comparisons[selected]
    measured=[baseline,*treatments]
    parent=treatments[selected] if comparison['outcome']=='accepted' else baseline
    if hypothesis_forks is not None:
        hypothesis_forks.append(_hypothesis_fork(nodes[selected],comparison,1))
    return dict(initial_tree=attachment['tree_digest'], source_evidence=sorted(evidence,key=lambda x:x['plan_id']),
        evaluator_sha256=_digest(snapshot['tree_comparison_policy']), rows=[x['row'] for x in measured],
        parent=parent, comparison=comparison, rounds=[])


def _parent_matches(node, parent):
    row = parent['row']
    baseline = node['expected']['baseline']
    if (baseline != dict(expression=row['expression'], settings=row['settings'], scope=row['scope'],
                         period=row['measurement_period'], simulation_identity=row['expression_hash'])
            or [list(x) for x in _arm_fields(node, 'baseline')] != parent['fields']):
        raise ValueError('incremental Scout baseline must reuse the verified parent evaluation')


def _verify_usage(directory, package):
    from wqb.research_task_report import _planning_tokens
    paths = list(directory.rglob('planning_token_usage.json'))
    outcome = _read(_safe(directory, 'outcome.json'))
    if (not paths or any(path.is_symlink() for path in paths)
            or package['usage'] != _planning_tokens(paths)
            or outcome['usage'] != package['usage']):
        raise ValueError('incremental Scout planning usage changed')


FEEDBACK_MAX_BYTES = 8192
HISTORY_EXPRESSION_BYTES = 160


def _feedback_bytes(value):
    return len(json.dumps(value, allow_nan=False).encode('utf-8'))


def _feedback(history, index, limit):
    """Bound only model-visible information; full sealed rows remain the authority."""
    from wqb.seed_policy import REQUIRED_METRICS, _check_names, _finite

    parent = history['parent']['row']
    comparison = history['comparison']
    def metrics(row):
        # Preserve absent/invalid optional quantities as unknown (not zero).
        source = row['metrics']
        return {key: source[key] for key in (*REQUIRED_METRICS, 'drawdown', 'margin', 'longCount', 'shortCount')
                if _finite(source.get(key))}

    attempt_rows = []
    for row in history['rows']:
        item = dict(identity=row['expression_hash'], metrics=metrics(row))
        if row['expression_hash'] == parent['expression_hash']:
            item['is_parent'] = True  # already present exactly above
        else:
            expression = row['expression'].encode('utf-8')
            if len(expression) <= HISTORY_EXPRESSION_BYTES:
                item['expression'] = row['expression']
            else:
                item['expression_prefix'] = expression[:HISTORY_EXPRESSION_BYTES].decode('utf-8', errors='ignore')
        attempt_rows.append(item)
    result = dict(round=index, fork_limit=limit,
        parent=dict(identity=parent['expression_hash'], expression=parent['expression'],
            fields=history['parent']['fields'], metrics=metrics(parent),
            failed=sorted(_check_names(parent['failed'], 'FAIL')),
            pending=sorted(_check_names(parent['pending'], 'PENDING'))),
        previous_outcome=comparison['outcome'] if comparison is not None else 'not_compared',
        previous_reasons=comparison['reasons'] if comparison is not None else [],
        metric_changes={key: comparison['metric_changes'][key] for key in REQUIRED_METRICS
                        if key in comparison['metric_changes']} if comparison is not None else {},
        new_baseline_failures=comparison['new_baseline_failures'] if comparison is not None else [],
        attempts=attempt_rows)
    if _feedback_bytes(result) > FEEDBACK_MAX_BYTES:
        # Remove only optional history text, keeping all identities and metrics.
        # Never truncate the parent expression/field binding or the measured delta.
        for item in attempt_rows:
            item.pop('expression', None)
            item.pop('expression_prefix', None)
        result['history_expression_text_omitted'] = True
    return result


HYPOTHESIS_TEXT_BYTES = 512


def _hypothesis_fork(node, comparison, number):
    """Read the proposed contrast from the verified compiled pair, never from metrics."""
    arms = {arm['arm_id']: arm for arm in node['pair_receipt']['experiment']['arms']}
    rationale = arms['baseline'].get('rationale')
    item = dict(round=number, baseline_identity=node['expected']['baseline']['simulation_identity'],
        treatment_identity=node['expected']['treatment']['simulation_identity'],
        outcome=comparison['outcome'], hypothesis_status='not_available')
    if isinstance(rationale, str) and rationale.strip() and rationale == arms['treatment'].get('rationale'):
        item.update(hypothesis_status='proposed_unverified', hypothesis=rationale)
        try:
            from wqb.scout_hypothesis import _semantic_shape, require_economic_extension
            base, child = arms['baseline']['feature'], arms['treatment']['feature']
            require_economic_extension(base, child)
            item['contrast_structure_sha256'] = _digest(_semantic_shape(child))
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
            pass  # missing/ambiguous lineage cannot count as distinct evidence
    return item


def _bounded_hypothesis(fork, limit=HYPOTHESIS_TEXT_BYTES):
    """Cap serialized text, including escaped unicode; never label a prefix as complete."""
    result = dict(fork)
    # Controller-only lineage must not change sealed historical feedback or
    # inflate the model's prompt. Reconstruct it from the original pair.
    result.pop('contrast_structure_sha256', None)
    text = result.pop('hypothesis', None)
    if text is not None:
        if _feedback_bytes(text) <= limit:
            result['hypothesis'] = text
        elif limit > 2:
            low, high = 0, min(len(text), limit)
            while low < high:
                mid = (low+high+1)//2
                if _feedback_bytes(text[:mid]) <= limit:
                    low = mid
                else:
                    high = mid-1
            result['hypothesis_prefix'] = text[:low]
        else:
            result['hypothesis_text_omitted'] = True
    return result


def _attempt_check_feedback(feedback, history):
    """Group equal check diagnoses by zero-based attempt position, not raw messages."""
    from wqb.seed_policy import _check_names
    groups = {}
    for index, row in enumerate(history['rows']):
        if feedback['attempts'][index].get('is_parent'):
            continue  # exact checks already shown in parent
        failed = _check_names(row.get('failed'), 'FAIL')
        pending = _check_names(row.get('pending'), 'PENDING')
        key = (tuple(sorted(failed)) if failed is not None else None,
               tuple(sorted(pending)) if pending is not None else None)
        groups.setdefault(key, []).append(index)
    if not groups:
        return feedback
    result = dict(feedback, attempt_check_groups=[dict(
        attempt_indexes_0based=indexes, failed=list(failed) if failed is not None else None,
        pending=list(pending) if pending is not None else None)
        for (failed, pending), indexes in groups.items()])
    if _feedback_bytes(result) <= FEEDBACK_MAX_BYTES:
        return result
    # Actual diagnostics are more useful than optional repeated expressions.
    result['attempts'] = [{key:value for key,value in row.items()
        if key not in ('expression','expression_prefix')} for row in feedback['attempts']]
    result['history_expression_text_omitted'] = True
    return result if _feedback_bytes(result) <= FEEDBACK_MAX_BYTES else feedback


def _initial_parent_origin(history,budget=HYPOTHESIS_TEXT_BYTES):
    probe=history.get('probe_origin',{})
    row=next((r for r in history['rows'] if r['expression_hash']==probe.get('identity')),None)
    if row is not None and row.get('campaign_stage_lineage'):
        return dict(_bounded_hypothesis(row['campaign_stage_lineage'],budget),origin='historical_stage')
    return dict(origin='deterministic_probe',hypothesis_status='not_proposed')


def _base_feedback(history, index, limit, forks, *, include_attempt_checks=True):
    """Include two source-bound contrasts in the bounded feedback."""
    probe=history.get('probe_origin')
    if probe is not None:
        # All probe measurements remain in the sealed history and identity
        # exclusions; never flood the LLM with hundreds of descriptive rows.
        count=probe['measured_count']
        measured=history['rows'][:count]
        parent_id=history['parent']['row']['expression_hash']
        ordered=sorted(measured,key=lambda r:(r['expression_hash']==parent_id,
                         r['expression_hash']==probe['identity'],r['metrics'].get('fitness',0),
                         r['expression_hash']),reverse=True)
        history=dict(history,rows=ordered[:8]+history['rows'][count:])
    compact = _feedback(history, index, limit)
    if history.get('last_ablation'):
        compact['last_ablation']=history['last_ablation']
    if len(forks) != index-1:
        raise ValueError('incremental Scout hypothesis prefix differs from verified rounds')
    parent = history['parent']['row']['expression_hash']
    origin = next((row for row in forks if row['treatment_identity'] == parent
                   or (row['round'] == 1 and row['baseline_identity'] == parent)), None)
    if probe is not None:
        compact['probe_evidence']=dict(probe,model_visible_count=min(8,probe['measured_count']))
        if not forks:
            if index!=1 or parent!=probe['identity']:
                raise ValueError('probe initial parent changed')
            result=dict(compact,hypothesis_context=dict(latest_fork=None,
                        parent_origin=_initial_parent_origin(history)))
            return _attempt_check_feedback(result,history) if include_attempt_checks else result
    if origin is None:
        raise ValueError('incremental Scout parent hypothesis origin missing')
    latest = forks[-1]
    for budget in (HYPOTHESIS_TEXT_BYTES, 128, 0):
        # Do not duplicate the same hypothesis in the first/accepted latest fork.
        parent_origin = (_bounded_hypothesis(origin, budget) if probe is None or parent!=probe['identity']
                         else _initial_parent_origin(history,budget))
        parent_origin['parent_arm'] = 'baseline' if origin['baseline_identity'] == parent else 'treatment'
        if origin['round'] == latest['round'] and 'origin' not in parent_origin:
            for key in ('hypothesis', 'hypothesis_prefix', 'hypothesis_text_omitted'):
                parent_origin.pop(key, None)
            parent_origin['hypothesis_ref'] = 'latest_fork'
        result = dict(compact, hypothesis_context=dict(
            latest_fork=_bounded_hypothesis(latest, budget), parent_origin=parent_origin))
        if _feedback_bytes(result) <= FEEDBACK_MAX_BYTES:
            return _attempt_check_feedback(result, history) if include_attempt_checks else result
        # Prefer hypothesis context over optional historical expression previews.
        result['attempts'] = [{key:value for key,value in row.items()
            if key not in ('expression','expression_prefix')} for row in compact['attempts']]
        result['history_expression_text_omitted'] = True
        if _feedback_bytes(result) <= FEEDBACK_MAX_BYTES:
            return _attempt_check_feedback(result, history) if include_attempt_checks else result
    return _attempt_check_feedback(compact, history) if include_attempt_checks else compact


def _current_feedback(history,index,limit,forks,*,include_attempt_checks=True,include_correlation_context=False):
    view=_base_feedback(history,index,limit,forks,include_attempt_checks=include_attempt_checks)
    if not include_correlation_context:return view
    from wqb.correlation_research import observed_correlation,is_decorrelation_handoff
    parent=history['parent']['row']
    lookup={row['expression_hash']:row for row in history['rows']}
    attempts=[]
    for i,item in enumerate(view['attempts']):
        if item.get('is_parent'):continue
        facts=observed_correlation(lookup[item['identity']])
        if any(x['status']!='UNKNOWN' for x in facts.values()):
            attempts.append(dict(attempt_index_0based=i,checks=facts))
    context=dict(intent='signal_construction',parent=observed_correlation(parent),attempts=[],omitted_attempt_count=len(attempts))
    # The original carried row remains in verified history even after a
    # treatment becomes the incumbent. Keep the intent only while the measured
    # incumbent still fails that same check; a pass is not a correlation problem.
    for origin in history['rows']:
        if not is_decorrelation_handoff(origin):continue
        review=origin['campaign_correlation_review']
        if context['parent'][review['check']]['status']!='FAIL':continue
        measured=review['measured_attempts']
        evidence=dict(check=review['check'],reason=review['reason'],
            measurements=len(measured),minimum=min(item['value'] for item in measured),
            maximum=max(item['value'] for item in measured),limit=measured[0]['limit'],
            action_families=sorted({item['repair_action'] for item in measured
                                    if isinstance(item.get('repair_action'),str)}),
            measured_attempts=[],omitted_attempt_count=len(measured))
        if 'original_parent_observation' in review:
            evidence['original_parent_observation']=review['original_parent_observation']
        context.update(intent='decorrelation',repair_evidence=evidence)
        break
    result=dict(view,correlation_context=context)
    if _feedback_bytes(result)>FEEDBACK_MAX_BYTES:
        result['attempts']=[{k:v for k,v in item.items() if k not in ('expression','expression_prefix')}
                            for item in result['attempts']]
        result['history_expression_text_omitted']=True
    if 'repair_evidence' in context:
        for item in reversed(measured[-8:]):
            projected={k:v for k,v in item.items() if k not in ('alpha_id','identity')}
            evidence['measured_attempts'].insert(0,projected)
            evidence['omitted_attempt_count']-=1
            if _feedback_bytes(result)>FEEDBACK_MAX_BYTES:
                evidence['measured_attempts'].pop(0)
                evidence['omitted_attempt_count']+=1
    # Keep the parent facts and the latest relevant attempts. Never silently
    # remove essential measured data to squeeze in optional diagnostics.
    for item in reversed(attempts):
        context['attempts'].insert(0,item)
        context['omitted_attempt_count']-=1
        if _feedback_bytes(result)>FEEDBACK_MAX_BYTES:
            context['attempts'].pop(0);context['omitted_attempt_count']+=1
    return result


def _correlation_feedback_enabled(config):
    return config.get('research_policy',{}).get('scout_correlation_feedback') is True


def _verify_feedback(claim, history, index, limit, forks=None, *, include_correlation_context=None):
    feedback = claim['feedback']
    if forks is None:
        raise ValueError('Scout feedback requires verified hypothesis history')
    # The additive diagnostic is authenticated if present; older sealed claims
    # did not include it. Reconstruct their original projection without mutation.
    expected = _current_feedback(history, index, limit, forks,
                                 include_attempt_checks='attempt_check_groups' in feedback,
                                 include_correlation_context=('correlation_context' in feedback if include_correlation_context is None
                                    else include_correlation_context))
    if (claim['feedback_sha256'] != _digest(feedback) or _digest(feedback) != _digest(expected)
            or _feedback_bytes(feedback) > FEEDBACK_MAX_BYTES):
        raise ValueError('incremental Scout feedback differs from verified history')


def _implementation_dir(directory,nodes,node):
    return directory if len(nodes)==1 else _safe(directory,f"implementations/slot-{nodes.index(node)+1}")


def _diagnostic_evidence(run,directory,claim,package,history):
    if 'economic_audit' not in package:return {}
    from wqb.scout_ablation import read_ablation
    return dict(economic_audit=deepcopy(package['economic_audit']),
                ablation=read_ablation(run,directory,package,claim,history))


def _single_record(run, directory, claim, package, node, child, location, history, *, workdir=None):
    _verify_usage(directory, package)
    _parent_matches(node, history['parent'])
    require_structural_extension(node)
    if child['expression_hash'] in {r['expression_hash'] for r in history['rows']} or child['alpha_id'] in {r['alpha_id'] for r in history['rows']}:
        raise ValueError('incremental Scout child is not novel')
    if child.get('status')=='UNSCORABLE':
        from wqb.scout_execution import verify_scout_arm_conflict
        verify_scout_arm_conflict(run,directory if workdir is None else workdir,claim,package,
            node['expected']['treatment'],'treatment',child,location)
        measured=dict(row=child,fields=[list(x) for x in _arm_fields(node,'treatment')],location=location)
        comparison=dict(outcome='inconclusive',baseline=history['parent']['row'],metric_changes={},
            reasons=['platform_pnl_window_conflict'],new_baseline_failures=[],submission_qualified=False,
            window_conflict=child['window_conflict'])
    else:
        measured = _measured(run, node, 'treatment', child, _ledger(run), location)
        comparison = _compared(run, node, [history['parent']['row'], child])
    return dict(claim_sha256=_digest(claim), package_sha256=_digest(package),
        previous_sha256=_digest(history), child=measured, comparison=comparison,
        independent_confirmation='untested', observed_uplift='exploratory' if comparison['outcome']=='accepted' else None,
        **_diagnostic_evidence(run,directory,claim,package,history))


def _round_record(run,directory,claim,package,child,location,history,*,hypothesis_forks=None):
    """Recompute the selected contrast from every authenticated local implementation."""
    from wqb.scout_execution import _nodes
    from wqb.scout_implementation import select_comparison
    nodes=_nodes(run,package,claim,directory=directory)
    if len(nodes)==1:
        record=_single_record(run,directory,claim,package,nodes[0],child,location,history)
        if hypothesis_forks is not None:
            hypothesis_forks.append(_hypothesis_fork(nodes[0],record['comparison'],claim['round']))
        return record
    records=[];seen=set()
    for node in nodes:
        workdir=_implementation_dir(directory,nodes,node)
        record=_read(_safe(workdir,'results.json'))
        if (_read(_safe(workdir,'execution.json'))!=dict(package_sha256=_digest(package))
                or _read(_safe(workdir,'checked.json'))!=dict(results_sha256=_digest(record))
                or record!=_single_record(run,directory,claim,package,node,record['child']['row'],record['child']['location'],history,workdir=workdir)
                or record['child']['row']['alpha_id'] in seen):
            raise ValueError('Scout implementation evidence changed')
        _verify_reconciled_round(run,directory,claim,package,record,workdir=workdir)
        seen.add(record['child']['row']['alpha_id']);records.append(record)
    index=select_comparison([r['comparison'] for r in records]);chosen=records[index]
    if hypothesis_forks is not None:
        hypothesis_forks.append(_hypothesis_fork(nodes[index],chosen['comparison'],claim['round']))
    return dict(chosen,implementations=records,selected_implementation=index)


def _first_round(config):
    return 1 if config.get('deterministic_probe') is True else 2


def _history(run, index, *, readonly=False, hypothesis_forks=None):
    """Revalidate earlier rounds; optional hypotheses stay outside the historical hash."""
    forks = [] if hypothesis_forks is None else hypothesis_forks
    group,owner,start,config = _authority(run, readonly=readonly)
    history = (_probe_initial(run) if _first_round(config)==1
               else _initial(run, hypothesis_forks=forks))
    for number in range(_first_round(config), index):
        directory = _directory(run, number)
        claim = _read(_safe(directory,'claim.json'))
        package = _read(_safe(directory,'package.json'))
        result = _read(_safe(directory,'results.json'))
        _verify_feedback(claim, history, number, group['scout_fork_limit'], forks,
                         include_correlation_context=_correlation_feedback_enabled(config))
        if type(claim['limits'].get('simulations')) is not int or not 1<=claim['limits']['simulations']<=config.get('scout_implementation_width',1):
            raise ValueError('incremental Scout historical implementation width changed')
        if (claim['history_sha256'] != _digest(history) or claim['parent'] != history['parent']
                or claim['round'] != number or claim['manifest_sha256'] != group['manifest_sha256']
                or claim['task_id'] != owner['task_id'] or claim['group_revision'] != start['group_dispatch']['request_revision']
                or claim['request_id'] != start['request_id'] or claim['config_sha256'] != _digest(config)
                or claim['fork_limit'] != group['scout_fork_limit'] or claim['scope'] != history['parent']['row']['scope']
                or claim['settings'] != history['parent']['row']['settings'] or claim['period'] != history['parent']['row']['measurement_period']
                or claim['run_id'] != run.name or (not result.get('implementations') and _read(_safe(directory,'execution.json')) != dict(package_sha256=_digest(package)))
                or _read(_safe(directory,'checked.json')) != dict(results_sha256=_digest(result))
                or result != _round_record(run,directory,claim,package,result['child']['row'],result['child']['location'],history,hypothesis_forks=forks)):
            raise ValueError('incremental Scout round evidence changed')
        _verify_reconciled_round(run,directory,claim,package,result)
        for item in result.get('implementations',[result]):
            row=item['child']['row']
            if row.get('status')=='UNSCORABLE':
                history.setdefault('treatment_unscorable',[]).append(row['expression_hash'])
            else:history['rows'].append(row)
        diagnostic=result.get('ablation')
        if diagnostic:
            if diagnostic['source']=='fresh':
                if diagnostic['row']['expression_hash'] in {r['expression_hash'] for r in history['rows']}:
                    raise ValueError('diagnostic ablation identity is not unique')
                if diagnostic['scorable']:
                    history['rows'].append(diagnostic['row'])
                else:
                    history.setdefault('ablation_unscorable',[]).append(diagnostic['row']['expression_hash'])
            history['last_ablation']=dict(kind=diagnostic['kind'],source=diagnostic['source'],
                scorable=diagnostic['scorable'],expression=diagnostic['row']['expression'],
                metrics=({} if diagnostic['row'].get('status')=='UNSCORABLE' else
                     {k:diagnostic['row']['metrics'].get(k) for k in ('sharpe','fitness','returns','turnover')}))

        if result['comparison']['outcome']=='accepted':
            history['parent']=result['child']
        history['comparison']=result['comparison']
        history['rounds'].append(_digest(result))
    return history


def _authority(run, *, readonly=False):
    group = group_for_run(run)
    _, task = task_for_root(run.parent)
    start = read_start_request(run.parent)
    config = start.get('preplanned_config', {})
    from wqb.llm_executor import registered, assert_autonomous_research
    if (group.get('scout_fork_limit') is None or task.get('group_dir') != group['group_dir']
            or start.get('status') != 'completed' or start.get('group_dir') != group['group_dir']
            or not start.get('request_id') or start.get('group_dispatch',{}).get('status') != 'acknowledged'
            or not start['group_dispatch'].get('request_revision')
            or config.get('incremental_scout') is not True or config.get('task_simulation_cap') != group['task_simulation_cap']
            or config.get('scout_launch') is not True or group.get('scout_launch') is not True
            or not registered(config.get('ai_executor')) or config.get('plan_depth', config.get('research_policy',{}).get('plan_depth',2)) != group['scout_fork_limit']):
        raise ValueError('incremental Scout original Start authority changed')
    if not readonly:
        assert_autonomous_research(config)
        if task['status'] != 'running' or start['group_dispatch']['request_revision'] != group['request_revision']:
            raise ValueError('incremental Scout is not authorized to continue')
        _boundary(run)
    return group,task,start,config


def _round_claim_authority(directory,owner,*,sealed=False):
    """Live command, exact immutable claim and original Start identity checks."""
    directory=Path(directory).absolute();run=directory.parent.parent
    claim=_read(_safe(directory,'claim.json'))
    group,task,start,config=_authority(run)
    index=claim['round']
    width=claim['limits'].get('simulations')
    if type(width) is not int or not 1<=width<=config.get('scout_implementation_width',1):
        raise ValueError('Scout implementation width exceeds the frozen Start')
    if (type(index) is not int or not _first_round(config)<=index<=group['scout_fork_limit'] or directory != _directory(run,index)
            or owner != dict(mode='incremental_scout',runs_root=str(run.parent),claim_sha256=_digest(claim),settings=claim['settings'])
            or claim['run_id'] != run.name or claim['task_id'] != task['task_id']
            or claim['manifest_sha256'] != group['manifest_sha256'] or claim['group_revision'] != group['request_revision']
            or claim['request_id'] != start['request_id'] or claim['config_sha256'] != _digest(config)
            or claim['fork_limit'] != group['scout_fork_limit'] or _safe(directory,'outcome.json').exists() != sealed):
        raise ValueError('incremental Scout owner changed')
    return directory,run,claim,group,task,start,config,index,width


def _round_deadline(claim,group,*,sealed=False):
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(claim['claimed_at'])).total_seconds()
    execution=claim['limits']['execution_seconds']
    if type(execution) is not int or execution<0 or (execution==0 and group['authority']['max_runtime_seconds']!=0):
        raise ValueError('invalid Scout execution deadline authority')
    bound=claim['limits']['planning_seconds'] + (runtime_limit(execution) if sealed else 0)
    if not 0<=elapsed<bound:
        raise TimeoutError('incremental Scout round deadline')


def verify_round_liveness(directory,owner):
    """Fence read-only resource I/O without replaying historical measurements.

    Each tool still authenticates its complete source before evaluation via
    authenticated_design_task. Model/seal/dispatch gates still revalidate the
    entire source history. The extra pre/post GET cancellation checks need
    only current command authority, deadline, cooldown and remaining budget.
    """
    directory,run,claim,group,task,start,config,index,width=_round_claim_authority(directory,owner)
    _round_deadline(claim,group)
    check_account_cooldown(_safe(task_for_root(run.parent)[0],'research_groups/account_cooldown'))
    if _allowance(run)<1:
        raise ValueError('incremental Scout requires one novel simulation budget')


def verify_round_owner(directory, owner, identity=None, *, sealed=False, accepted_identity=None):
    """Typed broker and pre-reservation phase authentication. Returns verified parent."""
    directory,run,claim,group,task,start,config,index,width=_round_claim_authority(directory,owner,sealed=sealed)
    forks=[]
    history=_history(run,index,hypothesis_forks=forks)
    _verify_feedback(claim, history, index, group['scout_fork_limit'], forks,
                     include_correlation_context=_correlation_feedback_enabled(config))
    if claim['history_sha256'] != _digest(history) or claim['parent'] != history['parent']:
        raise ValueError('incremental Scout parent evidence changed')
    parent=history['parent']['row']
    if (claim['scope'] != parent['scope'] or claim['settings'] != parent['settings'] or claim['period'] != parent['measurement_period']
            or claim['scope'] != config.get('selected_scope')):
        raise ValueError('incremental Scout comparison context changed')
    _round_deadline(claim,group,sealed=sealed)
    from wqb.llm_executor import scout_reasoning_effort
    if identity is not None and scout_reasoning_effort(identity['config']) != scout_reasoning_effort(config):
        raise ValueError('incremental Scout reasoning effort differs from the frozen Start')
    if identity is not None and identity['config'].get('scout_implementation_width',1)!=width:
        raise ValueError('Scout model implementation allowance differs from the claim')
    if identity is not None and (identity['scope'] != claim['scope'] or identity['objective']['scout_review'] != claim['feedback']
            or identity['config']['measurement_period'] != claim['period']
            or identity['config'].get('scout_fork_limit') != group['scout_fork_limit']
            or identity['config'].get('retrieval_owner') or identity['config'].get('retrieval_correction_owner')):
        raise ValueError('incremental Scout broker input changed')
    check_account_cooldown(_safe(task_for_root(run.parent)[0],'research_groups/account_cooldown'))
    if accepted_identity is not None:
        # Read-only reconciliation cannot spend another slot. This exception
        # applies only to the exact original accepted treatment, never to POST.
        from wqb.scout_execution import _nodes,_node
        if not sealed:
            raise ValueError('Scout accepted read requires a sealed round')
        package=_read(_safe(directory,'package.json'))
        nodes=_nodes(run,package,claim,directory=directory)
        node=_node(run,package,claim,directory=directory,identity=accepted_identity)
        _resume_binding(run,directory,claim,package,node,workdir=_implementation_dir(directory,nodes,node))
    elif _allowance(run)<1:
        raise ValueError('incremental Scout requires one novel simulation budget')
    return history


def require_structural_extension(node):
    """Require a new variable, decision logic or cross-variable interaction with prior economic operands."""
    from wqb.scout_hypothesis import require_pair_extension
    return require_pair_extension(node['pair_receipt']['experiment'])


def require_feedback_progress(run, index, node, history):
    """Block a repeat of a measured rejected edit, not a globally banned operator.

    Read the prior sealed pair already authenticated by _history. Do not change
    historic feedback claims/records or classify a rejected treatment as a parent.
    """
    comparison=history['comparison']
    if comparison is None or comparison['outcome']!='rejected':
        return
    parent_id=history['parent']['row']['expression_hash']
    if comparison['baseline']['expression_hash']!=parent_id:
        return
    if index==2 and history.get('probe_origin') is None:
        attachment,_=_load(run)
        previous,=(n for n in attachment['tree']['nodes'] if n['expected']['treatment']['simulation_identity']==comparison['measured_child']['expression_hash'])
    else:
        from wqb.scout_execution import _node
        directory=_directory(run,index-1)
        previous=_node(run,_read(_safe(directory,'package.json')),
                       _read(_safe(directory,'claim.json')),directory=directory,identity=comparison['measured_child']['expression_hash'])
    if (previous['expected']['baseline']['simulation_identity']!=parent_id
            or previous['expected']['treatment']['simulation_identity']!=comparison['measured_child']['expression_hash']
            or node['expected']['baseline']['simulation_identity']!=parent_id):
        raise ValueError('Scout prior rejected comparison identity does not match the sealed plan')
    from wqb.scout_hypothesis import (same,repeats_rejected_single_variable_edit,
                                      ScoutEconomicExtensionRejected)
    def features(value):
        return {arm['arm_id']:arm['feature'] for arm in value['pair_receipt']['experiment']['arms']}
    prev=features(previous);now=features(node)
    if same(prev['baseline'],now['baseline']) and repeats_rejected_single_variable_edit(
            now['baseline'],prev['treatment'],now['treatment']):
        error=ScoutEconomicExtensionRejected(
            'Scout repeats the measured rejected edit on the retained parent; change the economic relation, not just the new field')
        error.reason_code='rejected_edit_repeat'
        raise error


def validate_parent_plan(task, tree, resources):
    """Allow exactly the verified baseline to appear in an otherwise novel draft."""
    identity=task['identity'];owner=identity['config']['retrieval_review_owner']
    history=verify_round_owner(Path(identity['task_directory']),owner,identity)
    validated=validate_tree(tree,resources)
    if validated['status']!='validated':
        raise ValueError('incremental Scout invalid fork')
    from wqb.scout_implementation import current_nodes
    for node in current_nodes(validated['tree'],identity['config'].get('scout_implementation_width',1)):
        _parent_matches(node,history['parent'])
        require_structural_extension(node)
        if history['comparison'] is not None and history['comparison']['outcome']=='rejected':
            directory=Path(identity['task_directory'])
            require_feedback_progress(directory.parent.parent,_read(_safe(directory,'claim.json'))['round'],node,history)
        child=node['expected']['treatment']['simulation_identity']
        if child in {r['expression_hash'] for r in history['rows']}|set(history.get('treatment_unscorable',[]))|set(history.get('ablation_unscorable',[])):
            raise ValueError('incremental Scout treatment already measured')
    return history['parent']['row']['expression_hash']


def _poll_child(client, run, directory, claim, package, history, node, location, *, resumed=None,workdir=None):
    from wqb import simulator
    from wqb.scout_execution import fetch_scout_arm
    arm=node['expected']['treatment']
    # Use the standard WQ poll pacing/caps and original worker runtime fence.
    progress=simulator.poll_simulation(client,location)
    alpha_id=simulator.extract_alpha_id(progress)
    workdir=directory if workdir is None else workdir
    child=fetch_scout_arm(client,run,workdir,claim,package,arm,'treatment',alpha_id,location)
    if _history(run,claim['round'])!=history:
        raise ValueError('incremental Scout parent changed during execution')
    check_submission_allowed()
    result=_single_record(run,directory,claim,package,node,child,location,history,workdir=workdir)
    _write(_safe(workdir,'results.json'),result)
    if resumed is not None:
        _write(_safe(workdir,'reconciled.json'),dict(resume_sha256=_digest(resumed),
            results_sha256=_digest(result)))
    _write(_safe(workdir,'checked.json'),dict(results_sha256=_digest(result)))
    return 'checked'


def _resume_candidate(run,directory,config,node,workdir):
    """One read-only continuation of a confirmed POST under original authority.

    The normal group driver permits re-entry only through its owned control
    path. No new model, simulation reservation, POST, or runtime extension.
    """
    from wqb import cli
    prior=os.environ.get(DEADLINE_ENV)
    if os.environ.get(CONTROL_ENV)!=str(run) or not prior:
        return 'unresolved'
    if any(_safe(workdir,name).exists() for name in ('resume.json','results.json','checked.json','reconciled.json')):
        return 'unresolved'
    if not _safe(workdir,'unresolved.json').is_file() or not _safe(workdir,'execution.json').is_file():
        return 'unresolved'
    claim=_read(_safe(directory,'claim.json'))
    package=_read(_safe(directory,'package.json'))
    binding=_resume_binding(run,directory,claim,package,node,workdir=workdir)
    identity=binding['simulation_identity']
    owner=dict(mode='incremental_scout',runs_root=str(run.parent),claim_sha256=_digest(claim),settings=claim['settings'])
    history=verify_round_owner(directory,owner,sealed=True,accepted_identity=identity)
    _parent_matches(node,history['parent'])
    require_structural_extension(node)
    require_feedback_progress(run,claim['round'],node,history)
    _verify_usage(directory,package)
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(claim['claimed_at'])).total_seconds()
    remaining=claim['limits']['planning_seconds']+runtime_limit(claim['limits']['execution_seconds'])-elapsed
    deadline=min(float(prior),time.monotonic()+remaining)
    if deadline<=time.monotonic():
        return 'unresolved'
    with _safe(workdir,'resume.json').open('x',encoding='utf8') as stream:
        json.dump(binding,stream)
    try:
        os.environ[DEADLINE_ENV]=str(deadline)
        check_submission_allowed()
        if _resume_binding(run,directory,claim,package,node,workdir=workdir)!=binding:
            raise ValueError('Scout accepted read binding changed')
        location=_accepted_location(run,identity)
        if hashlib.sha256(location.encode()).hexdigest()!=binding['progress_url_sha256']:
            raise ValueError('Scout accepted progress location changed before read')
        client=cli.build_client(dict(request_timeout_seconds=config.get('request_timeout_seconds',30),
            max_retries=config.get('max_retries',1),base_backoff_seconds=config.get('base_backoff_seconds',3),
            active_workflow_run_dir=str(run)))
        client.measurement_window_required=True
        def refuse_post(*_):
            raise ValueError('Scout accepted read reconciliation is not submission authority')
        client.before_simulation_reservation=refuse_post
        return _poll_child(client,run,directory,claim,package,history,node,location,resumed=binding,workdir=workdir)
    except Exception as error:
        _write(_safe(workdir,'resume_failure.json'),dict(error_type=type(error).__name__))
        return 'unresolved'
    finally:
        os.environ[DEADLINE_ENV]=prior


def _execute_candidate(run,directory,claim,owner,package,config,history,node,workdir):
    from wqb import cli,simulator
    from wqb.generator import simulation_payload
    from wqb.scout_execution import _node
    _parent_matches(node,history['parent'])
    require_structural_extension(node)
    require_feedback_progress(run,claim['round'],node,history)
    arm=node['expected']['treatment'];payload=simulation_payload(arm['settings'],arm['expression'])
    prior=os.environ.get(DEADLINE_ENV)
    if os.environ.get(CONTROL_ENV)!=str(run) or not prior:
        return 'unresolved'
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(claim['claimed_at'])).total_seconds()
    remaining=claim['limits']['planning_seconds']+runtime_limit(claim['limits']['execution_seconds'])-elapsed
    deadline=min(float(prior),time.monotonic()+remaining)
    if deadline<=time.monotonic():return 'unresolved'
    def fence(lane,actual):
        if lane!=run or actual!=payload or time.monotonic()>=deadline or _read(_safe(directory,'package.json'))!=package:
            raise ValueError('incremental Scout execution authority changed')
        verify_round_owner(directory,owner,sealed=True)
        if _node(run,package,claim,directory=directory,identity=arm['simulation_identity'])!=node:
            raise ValueError('incremental Scout execution seal changed')
    workdir.mkdir(parents=True,exist_ok=True)
    with _safe(workdir,'execution.json').open('x',encoding='utf8') as stream:
        import json
        json.dump(dict(package_sha256=_digest(package)),stream)
    try:
        os.environ[DEADLINE_ENV]=str(deadline)
        fence(run,payload)
        client=cli.build_client(dict(request_timeout_seconds=config.get('request_timeout_seconds',30),
            max_retries=config.get('max_retries',1),base_backoff_seconds=config.get('base_backoff_seconds',3),active_workflow_run_dir=str(run)))
        client.measurement_window_required=True;client.before_simulation_reservation=fence
        location=simulator.submit_simulation(client,payload)
        if location!=_accepted_location(run,arm['simulation_identity']):
            raise ValueError('Scout accepted progress location differs from reservation')
        return _poll_child(client,run,directory,claim,package,history,node,location,workdir=workdir)
    except Exception as error:
        _write(_safe(workdir,'unresolved.json'),dict(error_type=type(error).__name__))
        return 'unresolved'
    finally:
        os.environ[DEADLINE_ENV]=prior



def _execute_family(run,directory,claim,owner,package,config,history,*,resuming=False):
    """Use original sealed authority for each distinct sibling, in order.

    A sibling may start only without an execution seal. An occupied seal
    requires exact checked evidence or one read-only accepted reconciliation.
    No second model invocation or resubmission occurs on re-entry.
    """
    from wqb.scout_execution import _nodes
    nodes=_nodes(run,package,claim,directory=directory)
    if 'economic_audit' in package:
        from wqb.scout_ablation import execute_ablation
        status=execute_ablation(run,directory,claim,owner,package,config,history)
        if status!='checked':return status
    for index,node in enumerate(nodes):
        workdir=_implementation_dir(directory,nodes,node)
        checked=_safe(workdir,'checked.json')
        if checked.is_file():
            record=_read(_safe(workdir,'results.json'))
            if (_read(checked)!=dict(results_sha256=_digest(record))
                or record!=_single_record(run,directory,claim,package,node,record['child']['row'],record['child']['location'],history,workdir=workdir)):
                raise ValueError('Scout checked implementation changed')
            _verify_reconciled_round(run,directory,claim,package,record,workdir=workdir)
            continue
        if _safe(workdir,'execution.json').exists():
            status=_resume_candidate(run,directory,config,node,workdir)
        elif resuming and index==0:
            # Preserve conservative occupied-round recovery for a never
            # dispatched first arm; later slots are known wholly unsubmitted.
            return 'unresolved'
        else:
            status=_execute_candidate(run,directory,claim,owner,package,config,history,node,workdir)
        if status!='checked':return status
    if len(nodes)>1:
        aggregate=_round_record(run,directory,claim,package,None,None,history)
        _write(_safe(directory,'results.json'),aggregate)
        _write(_safe(directory,'checked.json'),dict(results_sha256=_digest(aggregate)))
    return 'checked'


def _execute(run,directory,claim,owner,package,config,history):
    return _execute_family(run,directory,claim,owner,package,config,history)


def _resume_accepted(run,directory,config):
    claim=_read(_safe(directory,'claim.json'));package=_read(_safe(directory,'package.json'))
    owner=dict(mode='incremental_scout',runs_root=str(run.parent),claim_sha256=_digest(claim),settings=claim['settings'])
    history=_history(run,claim['round'])
    return _execute_family(run,directory,claim,owner,package,config,history,resuming=True)


def _verified_stop(run,index, *, readonly=False):
    from wqb.retrieval_research_planning import read_design_task,check_plan_content
    forks=[]
    directory=_directory(run,index);history=_history(run,index,readonly=readonly,hypothesis_forks=forks)
    claim=_read(_safe(directory,'claim.json'));package=_read(_safe(directory,'package.json'))
    outcome=_read(_safe(directory,'outcome.json'));task=read_design_task(directory)
    group,owner,start,config=_authority(run,readonly=readonly)
    _verify_usage(directory,package)
    _verify_feedback(claim, history, index, group['scout_fork_limit'], forks,
                     include_correlation_context=_correlation_feedback_enabled(config))
    if (claim['history_sha256']!=_digest(history) or claim['parent']!=history['parent'] or claim['round']!=index
            or claim['manifest_sha256']!=group['manifest_sha256'] or claim['config_sha256']!=_digest(config)
            or claim['group_revision']!=start['group_dispatch']['request_revision']
            or claim['request_id']!=start['request_id'] or claim['run_id']!=run.name or claim['task_id']!=owner['task_id']
            or package['status']!='stopped' or outcome['status']!='stopped' or outcome['record_sha256']!=_digest(package)
            or outcome['claim_sha256']!=_digest(claim) or package['claim_sha256']!=_digest(claim)
            or package['task_sha256']!=task['state_sha256'] or task['status']!='completed'
            or not check_plan_content(task['answer'],incremental_stop=True)
            or task['result']['scout_stop_reason']!=package['stop_reason'] or _safe(directory,'execution.json').exists()):
        raise ValueError('incremental Scout stop receipt changed')
    view=dict(status='finished',rows=history['rows'],incumbent=history['parent']['row'],
              rounds=history['rounds'],stop_reason=package['stop_reason'])
    if _first_round(config)==1:
        view.update(origin='deterministic_probe',forks_completed=len(history['rounds']))
    return view


def _verified_rejected(run,index, *, readonly=False):
    """Bind a known returned invalid draft to its actual measured parent and owner."""
    from wqb.scout_draft_rejection import verified_returned_rejection, verified_interrupted_audit_rejection
    forks=[]
    directory=_directory(run,index)
    history=_history(run,index,readonly=readonly,hypothesis_forks=forks)
    claim=_read(_safe(directory,'claim.json'))
    group,task,start,config=_authority(run,readonly=readonly)
    _verify_feedback(claim,history,index,group['scout_fork_limit'],forks,
                     include_correlation_context=_correlation_feedback_enabled(config))
    parent=history['parent']['row']
    if (claim['history_sha256']!=_digest(history) or claim['parent']!=history['parent'] or claim['round']!=index
            or not _first_round(config)<=index<=group['scout_fork_limit'] or claim['fork_limit']!=group['scout_fork_limit']
            or claim['manifest_sha256']!=group['manifest_sha256'] or claim['config_sha256']!=_digest(config)
            or claim['group_revision']!=start['group_dispatch']['request_revision']
            or claim['request_id']!=start['request_id'] or claim['run_id']!=run.name or claim['task_id']!=task['task_id']
            or claim['scope']!=parent['scope'] or claim['settings']!=parent['settings']
            or claim['period']!=parent['measurement_period'] or claim['scope']!=config.get('selected_scope')):
        raise ValueError('Scout rejected draft parent or original authority changed')
    from wqb.retrieval_research_planning import read_design_task
    identity=read_design_task(directory)['identity']
    if (identity['scope']!=claim['scope'] or identity['objective'].get('scout_review')!=claim['feedback']
            or identity['config'].get('measurement_period')!=claim['period']
            or identity['config'].get('retrieval_review_owner')!=dict(mode='incremental_scout',runs_root=str(run.parent),
                    claim_sha256=_digest(claim),settings=claim['settings'])):
        raise ValueError('Scout rejected draft input context changed')
    verification=(verified_interrupted_audit_rejection if _read(_safe(directory,'outcome.json')).get('status')=='unknown' else verified_returned_rejection)
    proof=verification(directory,_digest(claim))
    return history, _digest(proof)


def _finish_rejected_if_known(run,index,history=None):
    """Only a proven completed, unexecuted invalid draft may close Scout normally."""
    try:
        actual,proof=_verified_rejected(run,index)
        if history is not None and history!=actual:
            raise ValueError('Scout parent changed after rejected draft')
        # Before writing the derived terminal receipt, there must be no other
        # lane reservations outside the verified measured history. Later Repair
        # reservations are checked by their own frozen runtime on retirement.
        group=group_for_run(run)
        owned={key:row for key,row in _ledger(run).items() if row.get('group_id')==group['group_id'] and row.get('run_id')==run.name}
        expected={row['expression_hash'] for row in actual['rows']}
        expected.update(actual.get('ablation_unscorable',[]))
        expected.update(actual.get('treatment_unscorable',[]))
        rejected=set()
        if actual.get('probe_origin') is not None:
            from wqb.probe_runtime import read_measured_probe
            probe=read_measured_probe(run)
            if probe.get('campaign_source_reference'):expected.discard(probe['campaign_source_reference']['expression_hash'])
            expected.update(row['expression_hash'] for row in probe.get('unscorable',[]))
            rejected.update(probe.get('technical_rejections',[]));expected.update(rejected)
        if set(owned)!=expected or any(row.get('submission_status')!='sent' and not (
                identity in rejected and row.get('submission_status')=='rejected_batch_400')
                for identity,row in owned.items()):
            raise ValueError('Scout rejected draft has unaccounted simulation reservations')
    except (ValueError,OSError,KeyError,TypeError,AttributeError):
        return None
    return _finish(run,actual,index,'draft_rejected',rejection_sha=proof)


def _finish_path(run):
    return _safe(run,'scout_rounds/finish.json')


def _repair_ready(run,row):
    """Pure early handoff to frozen, measured Seed eligibility."""
    from wqb.benchmark_rules import load_run_benchmark_rules
    from wqb.research_diagnostics import repair_ready_for_seed
    from wqb.correlation_research import is_decorrelation_handoff
    if is_decorrelation_handoff(row):return False
    try:
        rules=load_run_benchmark_rules(run)
        if row.get('campaign_resume_stage')=='repair':
            from wqb.probe_runtime import read_measured_probe
            from wqb.seed_policy import select_seeds
            proof=read_measured_probe(run)
            if (rules is not None and proof.get('campaign_source_reference')==row.get('campaign_source_reference')
                    and proof['result']['anchor']['row']==row
                    and select_seeds([row],{},benchmark_rules=rules)['status']=='selected'):
                return True
        return repair_ready_for_seed(row,run.name,rules)
    except (OSError,ValueError,TypeError,KeyError):
        return False


def _finished_view(run, *, readonly=False):
    """A finished Scout cannot reopen on a new daily budget or restart."""
    receipt=_read(_finish_path(run))
    group,task,start,config=_authority(run,readonly=readonly)
    unsigned={k:v for k,v in receipt.items() if k!='receipt_sha256'}
    index=receipt['next_round'];reason=receipt['reason']
    if (receipt['receipt_sha256']!=_digest(unsigned) or receipt['run_id']!=run.name
            or receipt['task_id']!=task['task_id'] or receipt['manifest_sha256']!=group['manifest_sha256']
            or receipt['request_id']!=start['request_id'] or receipt['config_sha256']!=_digest(config)
            or receipt['group_revision']!=start['group_dispatch']['request_revision']
            or type(index) is not int or not _first_round(config)<=index<=group['scout_fork_limit']+1
            or reason not in ('depth_limit','budget','qualified','repair_ready','resource_budget','context_bound','model_stop','token_budget','token_usage_unknown','draft_rejected','root_evidence_insufficient')):
        raise ValueError('incremental Scout finish receipt changed')
    forks=[]
    history=_history(run,index,readonly=readonly,hypothesis_forks=forks) if reason=='root_evidence_insufficient' else _history(run,index,readonly=readonly)
    if reason=='root_evidence_insufficient':
        from wqb.scout_root_rotation import root_exhaustion
        proof=root_exhaustion(history,forks,run_dir=run)
        if config.get('scout_root_rotation') is not True or proof is None or receipt.get('root_evidence')!=proof or _repair_ready(run,history['parent']['row']):
            raise ValueError('Scout root exhaustion evidence changed')
    if receipt['history_sha256']!=_digest(history) or receipt['incumbent_sha256']!=_digest(history['parent']):
        raise ValueError('incremental Scout final history changed')
    if any(p.name.startswith('round-') and p.name not in {f'round-{n}' for n in range(_first_round(config),index+(reason in ('model_stop','draft_rejected')))}
           for p in _finish_path(run).parent.iterdir()):
        raise ValueError('unexpected incremental Scout round after finish')
    if reason=='model_stop':
        return _verified_stop(run,index,readonly=readonly)
    if reason=='draft_rejected':
        verified,proof=_verified_rejected(run,index,readonly=readonly)
        if verified!=history or receipt.get('rejection_sha256')!=proof:
            raise ValueError('Scout returned rejection evidence changed')
    if reason=='depth_limit' and index!=group['scout_fork_limit']+1:
        raise ValueError('incremental Scout depth finish changed')
    if reason=='qualified' and not history['parent']['row']['hard_pass']:
        raise ValueError('incremental Scout qualification changed')
    if reason=='repair_ready' and not _repair_ready(run,history['parent']['row']):
        raise ValueError('incremental Scout measured Repair handoff changed')
    if reason in ('token_budget','token_usage_unknown'):
        from wqb.scout_token_budget import token_limit
        cost=receipt.get('budget_evidence')
        if (not isinstance(cost,dict) or set(cost)!={'limit','used_tokens','reason'}
                or cost['limit']!=token_limit(config,len(group['lanes'])) or cost['reason']!=reason
                or (cost['used_tokens'] is not None and
                    (type(cost['used_tokens']) is not int or cost['used_tokens']<0))
                or (reason=='token_budget' and
                    (cost['used_tokens'] is None or cost['used_tokens']<cost['limit']))):
            raise ValueError('Scout token finish evidence changed')
    view=dict(status='finished',rows=history['rows'],incumbent=history['parent']['row'],rounds=history['rounds'],stop_reason=reason)
    if _first_round(config)==1:
        view.update(origin='deterministic_probe',forks_completed=len(history['rounds']))
    return view


def _finish(run,history,index,reason,*,cost=None,rejection_sha=None,root_evidence=None):
    import json
    group,task,start,config=_authority(run)
    path=_finish_path(run);path.parent.mkdir(exist_ok=True)
    receipt=dict(run_id=run.name,task_id=task['task_id'],manifest_sha256=group['manifest_sha256'],
        request_id=start['request_id'],config_sha256=_digest(config),group_revision=start['group_dispatch']['request_revision'],
        next_round=index,reason=reason,
        history_sha256=_digest(history),incumbent_sha256=_digest(history['parent']))
    if cost is not None:
        receipt['budget_evidence']=cost
    if rejection_sha is not None:
        receipt['rejection_sha256']=rejection_sha
    if root_evidence is not None:
        receipt['root_evidence']=root_evidence
    try:
        with path.open('x',encoding='utf8') as stream:
            json.dump(dict(receipt,receipt_sha256=_digest(receipt)),stream,sort_keys=True,allow_nan=False)
    except FileExistsError:
        pass
    return _finished_view(run)


def _unresolved_round(directory, index):
    """Retain a verified pre-model diagnosis on re-entry; never resume this slot."""
    result = dict(status='unresolved', round=index)
    from wqb.model_preflight import verified_preflight
    inputs = list(directory.glob('stages/ai/ai_checkpoint_runs/*/*/input.json'))
    proof = verified_preflight(inputs[0]) if len(inputs) == 1 else None
    if proof:
        result.update(planning_status='blocked', reason='model_not_dispatched: ' + proof['reason'])
    # A confirmed accepted request differs from an unknown POST. Keep the
    # private progress location in the ledger, not in the displayed message.
    if _safe(directory,'unresolved.json').is_file() and _safe(directory,'execution.json').is_file():
        try:
            from wqb.scout_execution import _node
            run=directory.parent.parent
            claim=_read(_safe(directory,'claim.json')); package=_read(_safe(directory,'package.json'))
            node=_node(run,package,claim,directory=directory)
            _resume_binding(run,directory,claim,package,node)
            result.update(submission_status='accepted_result_unresolved',
                reason='accepted_child_read_reconciliation_unresolved' if _safe(directory,'resume.json').exists()
                    else 'accepted_child_requires_read_only_reconciliation')
        except (OSError,ValueError,KeyError,TypeError,RuntimeError):
            pass
    return result


def advance_incremental(run):
    """One completed economic feedback extension per call; never replay an occupied simulation slot."""
    from wqb.scout_review import seal_review
    run=Path(run).absolute()
    group,task,start,config=_authority(run)
    if _finish_path(run).exists():
        return _finished_view(run)
    limit=group['scout_fork_limit'];index=_first_round(config)
    while index<=limit and _directory(run,index).exists():
        if not _safe(_directory(run,index),'checked.json').is_file():
            outcome = _safe(_directory(run,index),'outcome.json')
            if outcome.is_file() and _read(outcome).get('status')=='stopped':
                _verified_stop(run,index)
                return _finish(run,_history(run,index),index,'model_stop')
            if outcome.is_file() and _read(outcome).get('status') in ('blocked','unknown'):
                finished=_finish_rejected_if_known(run,index)
                if finished is not None:
                    return finished
            if outcome.is_file() and _read(outcome).get('status')=='sealed':
                directory=_directory(run,index)
                try:
                    if _resume_accepted(run,directory,config)=='checked':
                        return dict(status='checked',round=index)
                except (OSError,ValueError,KeyError,TypeError,RuntimeError):
                    pass  # fail closed, without a new POST or model
            return _unresolved_round(_directory(run,index),index)
        index+=1
    round_root=_finish_path(run).parent
    if round_root.exists() and any(p.name.startswith('round-') and p.name not in {f'round-{n}' for n in range(_first_round(config),index)}
            for p in round_root.iterdir()):
        raise ValueError('incremental Scout round sequence changed')
    forks=[]
    history=_history(run,index,hypothesis_forks=forks)
    if index>limit or _allowance(run)<1:
        return _finish(run,history,index,'depth_limit' if index>limit else 'budget')
    # Further refinement is unnecessary once the incumbent is already qualified.
    if history['parent']['row']['hard_pass']:
        return _finish(run,history,index,'qualified')
    parent=history['parent']['row']
    if _repair_ready(run,parent):
        return _finish(run,history,index,'repair_ready')
    if config.get('scout_root_rotation') is True:
        from wqb.scout_root_rotation import root_exhaustion
        proof=root_exhaustion(history,forks,run_dir=run)
        if proof is not None:
            return _finish(run,history,index,'root_evidence_insufficient',root_evidence=proof)
    prior=os.environ.get(DEADLINE_ENV)
    if os.environ.get(CONTROL_ENV)!=str(run) or not prior or float(prior)-time.monotonic()<240:
        return dict(status='unresolved',round=index,reason='runtime deadline')
    from wqb.scout_implementation import bounded_width
    width=bounded_width(_allowance(run),limit-index+1,maximum=config.get('scout_implementation_width',1))
    limits=dict(model_calls=4 if config.get('deterministic_probe') is True else 1,resource_queries=min(12,config.get('retrieval_max_queries',12)),
        validations=min(4,config.get('retrieval_max_validations',4)),returned_bytes=min(32768,config.get('retrieval_max_returned_bytes',32768)),
        planning_seconds=120,simulations=width)
    if limits['resource_queries']<4 or limits['validations']<1:
        return _finish(run,history,index,'resource_budget')
    feedback = _current_feedback(history, index, limit, forks,
                                 include_correlation_context=_correlation_feedback_enabled(config))
    # If essential evidence itself is oversized, stop rather than truncate it.
    if _feedback_bytes(feedback) > FEEDBACK_MAX_BYTES:
        return _finish(run,history,index,'context_bound')
    # All lanes share one measured-cost admission gate. Hold it only across
    # the claim and model invocation, not the subsequent WQ backtest.
    from wqb.lockfile import json_lock_transition_guard
    from wqb.scout_token_budget import inspect_budget, token_limit
    guard = _safe(run.parent, 'scout_model_budget')
    _safe(run.parent, 'scout_model_budget.guard')
    with json_lock_transition_guard(guard, 120, .1, 'Scout model budget busy'):
        group,task,start,config=_authority(run)
        remaining = float(prior)-time.monotonic()
        unlimited=remaining==float('inf')
        if unlimited and group['authority']['max_runtime_seconds']!=0:
            raise ValueError('unlimited Scout requires original unlimited Start authority')
        if not unlimited:remaining=int(remaining)
        if remaining<240:
            return dict(status='unresolved',round=index,reason='runtime deadline after waiting for model budget')
        # Bind the available child runtime at claim time, after the shared
        # model lock. Never extend the original worker deadline, reserve the
        # existing two-minute planning allowance, and let WQ use normal polls.
        if config.get('deterministic_probe') is True:
            limits['planning_seconds']=min(600,remaining-120)
        limits['execution_seconds'] = 0 if unlimited else remaining - limits['planning_seconds']
        if config.get('deterministic_probe') is True:
            limits['ablation_simulations']=int(_allowance(run)>=2)
        limits['simulations']=bounded_width(_allowance(run)-limits.get('ablation_simulations',0),limit-index+1,maximum=config.get('scout_implementation_width',1))
        if limits['simulations']<1:return _finish(run,history,index,'budget')
        cost = inspect_budget(run.parent, token_limit(config,len(group['lanes'])),len(group['lanes']))
        if cost['reason']:
            return _finish(run,history,index,cost['reason'],cost=cost)
        check_account_cooldown(_safe(task_for_root(run.parent)[0],'research_groups/account_cooldown'),submission=True)
        directory=_directory(run,index);directory.parent.mkdir(exist_ok=True)
        try:
            directory.mkdir()
        except FileExistsError:
            return dict(status='unresolved',round=index)
        claim=dict(round=index,fork_limit=limit,run_id=run.name,task_id=task['task_id'],
            manifest_sha256=group['manifest_sha256'],group_revision=group['request_revision'],request_id=start['request_id'],
            config_sha256=_digest(config),history_sha256=_digest(history),parent=history['parent'],scope=parent['scope'],
            settings=parent['settings'],period=parent['measurement_period'],feedback=feedback,feedback_sha256=_digest(feedback),
            limits=limits,claimed_at=datetime.now(timezone.utc).isoformat())
        _write(_safe(directory,'claim.json'),claim)
        owner=dict(mode='incremental_scout',runs_root=str(run.parent),claim_sha256=_digest(claim),settings=claim['settings'])
        def verify_source():
            current_forks=[]
            if _history(run,index,hypothesis_forks=current_forks)!=history or current_forks!=forks:
                raise ValueError('incremental Scout source changed')
        objective=dict(title='Use the measured parent as baseline and test one novel treatment.',scout_review=feedback)
        package=seal_review(run,claim,config,directory,owner,objective,verify_source)
    if package['status']=='stopped':
        _verified_stop(run,index)
        return _finish(run,history,index,'model_stop')
    if package['status']!='sealed':
        if package['status'] in ('blocked','unknown'):
            finished=_finish_rejected_if_known(run,index,history)
            if finished is not None:
                return finished
        result = _unresolved_round(directory,index)
        result.setdefault('planning_status',package['status'])
        return result
    status=_execute(run,directory,claim,owner,package,config,history)
    if status!='checked':
        return dict(status='unresolved',round=index)
    return dict(status='checked',round=index)


def verify_probe_scout_dispatch(run,payload):
    """Reservation proof for one fresh child of the measured probe lineage.

    The baseline is evidence, never a new POST. This is the same sealed round
    and typed compiler boundary used by the ordinary incremental Scout worker.
    """
    from wqb.generator import simulation_payload
    from wqb.scout_execution import _nodes
    run=Path(run).absolute()
    if os.environ.get(CONTROL_ENV)!=str(run) or not os.environ.get(DEADLINE_ENV):
        raise ValueError('probe Scout reservation lacks owned runtime')
    group,task,start,config=_authority(run)
    if _first_round(config)!=1 or _finish_path(run).exists():
        raise ValueError('probe Scout has no active economic round')
    for index in range(1,group['scout_fork_limit']+1):
        directory=_directory(run,index)
        if not directory.is_dir():
            break
        if _safe(directory,'checked.json').exists():
            continue
        claim=_read(_safe(directory,'claim.json'))
        package=_read(_safe(directory,'package.json'))
        owner=dict(mode='incremental_scout',runs_root=str(run.parent),claim_sha256=_digest(claim),settings=claim['settings'])
        history=verify_round_owner(directory,owner,sealed=True)
        nodes=_nodes(run,package,claim,directory=directory)
        if 'economic_audit' in package:
            from wqb.scout_ablation import verify_ablation_dispatch
            if verify_ablation_dispatch(run,directory,package,claim,history,payload):
                return True
        for node in nodes:
            workdir=_implementation_dir(directory,nodes,node)
            if _safe(workdir,'checked.json').exists():
                continue
            if (not _safe(workdir,'execution.json').is_file()
                    or _read(_safe(workdir,'execution.json'))!=dict(package_sha256=_digest(package))
                    or any(_safe(workdir,name).exists() for name in ('results.json','unresolved.json','resume.json','resume_failure.json'))):
                raise ValueError('probe Scout has no fresh sealed child')
            _parent_matches(node,history['parent'])
            require_structural_extension(node)
            require_feedback_progress(run,index,node,history)
            arm=node['expected']['treatment']
            if (arm['simulation_identity'] in {r['expression_hash'] for r in history['rows']}
                    or payload!=simulation_payload(arm['settings'],arm['expression'])):
                raise ValueError('probe Scout reservation differs from exact sealed novel child')
            return True
        break
    raise ValueError('probe Scout has no further sealed child')
