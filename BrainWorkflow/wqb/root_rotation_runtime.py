"""One-shot continuation of a completed, evidence-exhausted ordinary Scout task."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from math import ceil
from pathlib import Path

from wqb.research_tasks import _directory, _safe, read_task, task_for_root
from wqb.research_group import _digest, _read, _write
from wqb.lockfile import json_lock_transition_guard
from wqb.scout_root_rotation import remaining_root_config


ROTATION = 'root_rotation.json'
DISPATCH = 'root_rotation_dispatch.json'
CANCELLED = 'root_rotation_cancelled.json'
DECISION = 'root_rotation_decision.json'


def rotation_guard(root, task_id):
    return json_lock_transition_guard(_directory(root,task_id)/'root_rotation', 5, .02, 'root continuation busy')


def _stamp(value):
    d=datetime.fromisoformat(value)
    if d.tzinfo is None:
        raise ValueError('Root continuation requires timezone-aware timestamps')
    return d


def _initial_cost(run_root, lanes):
    from wqb.research_task_report import _planning_tokens
    from wqb.console_start import read_start_request
    if read_start_request(run_root).get('preplanned_config',{}).get('deterministic_probe') is True:
        from wqb.probe_start import verified_probe_initials
        if len(verified_probe_initials(run_root))!=lanes:return None
        # Only genuine metered first-economic-round receipts estimate the
        # next theory call. A wholly model-free probe has no empirical cost.
        paths=list(run_root.glob('*/scout_rounds/round-1/stages/ai/ai_checkpoint_runs/*/*/planning_token_usage.json'))
        if not paths:
            return 0 if not list(run_root.glob('*/scout_rounds/round-*')) else None
        totals=[_planning_tokens([_safe(path)]) for path in paths]
        if any(t['uncertain_attempts'] or t['unreadable_receipts'] or not t['measured_input_plus_output_tokens'] for t in totals):
            return None
        return max(t['measured_input_plus_output_tokens'] for t in totals)
    paths=list(run_root.glob('start_preflight/preplanned/*/retrieval/lane-*/stages/ai/ai_checkpoint_runs/*/*/planning_token_usage.json'))
    if len(paths)!=lanes:
        return None
    totals=[_planning_tokens([_safe(path)]) for path in paths]
    if any(t['uncertain_attempts'] or t['unreadable_receipts'] or not t['measured_input_plus_output_tokens'] for t in totals):
        return None
    return max(t['measured_input_plus_output_tokens'] for t in totals)


def _completed_root(run):
    """Only positively closed worker and verified scientific outcome, not report text."""
    state=_read(_safe(run/'runtime_status.json'))
    worker=_read(_safe(run/'runtime/group_worker.json'))
    if state.get('status') not in ('completed','completed_with_warnings') or worker.get('status')!='exited':
        return None
    from wqb.research_retirement import retirement_boundary
    if retirement_boundary(run):
        from wqb.execution_package_lifecycle import load_retired_summary
        adaptive=load_retired_summary(run).get('adaptive_scout',{})
        if adaptive.get('stop_reason') in ('root_evidence_insufficient','depth_limit','probe_no_anchor','draft_rejected','model_stop','repair_ready','qualified'):
            return dict(reason=adaptive['stop_reason'],sha256=_digest(adaptive),forks=adaptive['forks_completed'])
        return None
    from wqb.tree_runtime import verify_adaptive_import
    _,view=verify_adaptive_import(run,require_publication=False)
    if view.get('stop_reason') in ('root_evidence_insufficient','depth_limit','probe_no_anchor','draft_rejected','model_stop','repair_ready','qualified'):
        return dict(reason=view['stop_reason'],sha256=_digest(view),forks=view.get('forks_completed',1+len(view['rounds'])))
    return None


def make_rotation_receipt(root, task_id, *, now=None):
    """No external actions; authorize a single narrower successor from real receipts."""
    from wqb.console_start import read_start_request
    from wqb.research_group import read_group, check_account_cooldown
    from wqb.scout_token_budget import inspect_budget, token_limit
    from wqb.daily_simulation_budget import read_daily_budget
    row=read_task(root,task_id)
    if row['status']!='completed_no_candidate' or not row.get('group_dir'):
        return None
    clock=now or datetime.now(timezone.utc)
    run_root=_safe(Path(row['runs_root']))
    request=read_start_request(run_root)
    config=deepcopy(request.get('preplanned_config',{}))
    if (config.get('scout_root_rotation') is not True or config.get('scout_launch') is not True
            or request.get('status')!='completed' or request.get('passed') is not True
            or request.get('group_dispatch',{}).get('status')!='acknowledged'
            or request.get('group_dir')!=row['group_dir'] or request.get('job_id')!=row.get('job_id')
            or any(k in config for k in ('planning_required_fields','planning_hypothesis','planning_contrast'))):
        return None
    group=read_group(_safe(Path(row['group_dir'])))
    if group.get('desired_state')!='paused' or not group.get('lanes'):
        return None
    if group.get('task_simulation_cap')!=config.get('task_simulation_cap'):
        return None
    lanes=[_safe(run_root/lane['run_id']) for lane in group['lanes']]
    # An extra ambiguous POST outside an otherwise complete measured prefix
    # must still stop the whole campaign, rather than hide it behind a new root.
    path=_safe(root/'research_groups/simulation_reservations.json')
    reservations=_read(path) if path.exists() else {}
    proven_rejections=set()
    if config.get('deterministic_probe') is True:
        from wqb.probe_runtime import read_measured_probe
        for lane in lanes:
            try:proven_rejections.update(read_measured_probe(lane).get('technical_rejections',[]))
            except (OSError,ValueError,KeyError,TypeError,RuntimeError):return None
    if any(row.get('group_id')==group['group_id']
           and row.get('submission_status') not in ('sent','not_sent','rejected_429')
           and not (key in proven_rejections and row.get('submission_status')=='rejected_batch_400')
           for key,row in reservations.items()):
        return None
    evidence=[_completed_root(lane) for lane in lanes]
    if not all(evidence):
        return None
    check_account_cooldown(_safe(root/'research_groups/account_cooldown'),submission=True)
    config.setdefault('max_runtime_seconds',group['authority']['max_runtime_seconds'])
    if config['max_runtime_seconds']!=group['authority']['max_runtime_seconds']:
        return None
    budget=read_daily_budget(lanes[0])
    cost=inspect_budget(run_root,token_limit(config,len(lanes)),len(lanes))
    from wqb.research_task_report import _planning_tokens
    receipt_paths=[_safe(path) for name in ('planning_token_usage.json','model_token_usage.json') for path in run_root.rglob(name)]
    measured=_planning_tokens(receipt_paths)
    if (measured['unreadable_receipts'] or measured['uncertain_attempts']
            or measured['measured_attempts']<sum(item['forks'] for item in evidence)
            or (measured['measured_input_plus_output_tokens'] if measured['measured_attempts'] else
                (0 if config.get('deterministic_probe') is True and cost['reason'] is None else None))!=cost['used_tokens']):
        return None
    created=_stamp(row['created_at'])
    deadline=created+timedelta(seconds=config['max_runtime_seconds']) if config['max_runtime_seconds'] else None
    if row['selection'].get('continuation'):
        parent=continuation_record(run_root,allow_expired=True)
        if deadline is not None:
            deadline=min(deadline,_stamp(parent['deadline']))
        elif parent['deadline'] is not None:
            raise ValueError('Unlimited continuation cannot replace a finite parent deadline')
    elapsed=ceil(config['max_runtime_seconds']-(deadline-clock).total_seconds()) if deadline is not None else max(0,ceil((clock-created).total_seconds()))
    initial=_initial_cost(run_root,len(lanes))
    narrowed=remaining_root_config(config,budget,cost,elapsed_seconds=elapsed,initial_tokens=initial)
    if narrowed is None:
        return None
    selection={key:deepcopy(row['selection'][key]) for key in ('selected_option_id','scope')}
    if (request['selection']['selected_option_id']!=selection['selected_option_id']
            or any(request['selection']['scope'][k]!=selection['scope'][k] for k in ('region','delay','universe'))):
        return None
    body=dict(parent_task_id=task_id,command_id='root-rotation:'+task_id,selection=selection,
              previous_request_sha256=_digest(request),root_evidence=evidence,
              config=narrowed,original_option=deepcopy(request['preplanned_option']),
              deadline=deadline.isoformat() if deadline else None,issued_at=clock.isoformat(),
              measured_budget=dict(task_limit=budget['task_limit'],task_used=budget['task_used'],
                  daily_remaining=budget['remaining'],raw_tokens=cost['used_tokens'],initial_tokens=initial,
                  elapsed_seconds=elapsed))
    return dict(body,receipt_sha256=_digest(body))


def continuation_record(run_root, *, allow_expired=False):
    """Validate the immutable child selection and the one-shot parent receipt."""
    owner=task_for_root(run_root)
    if owner is None or 'continuation' not in owner[1]['selection']:
        return None
    root,row=owner
    link=row['selection']['continuation']
    parent=read_task(root,link['parent_task_id'])
    directory=_directory(root,parent['task_id'])
    receipt=_read(_safe(directory/ROTATION))
    from wqb.console_start import read_start_request
    source=read_start_request(Path(parent['runs_root']))
    if (parent['status']!='completed_no_candidate' or _safe(directory/CANCELLED).exists()
            or receipt['receipt_sha256']!=_digest({k:v for k,v in receipt.items() if k!='receipt_sha256'})
            or link!={'parent_task_id':parent['task_id'],'receipt_sha256':receipt['receipt_sha256']}
            or row['command_id']!=receipt['command_id'] or receipt['parent_task_id']!=parent['task_id']
            or {k:v for k,v in row['selection'].items() if k!='continuation'}!=receipt['selection']
            or receipt['previous_request_sha256']!=_digest(source)
            or source.get('status')!='completed' or source.get('passed') is not True
            or source.get('group_dispatch',{}).get('status')!='acknowledged'
            or source.get('preplanned_option')!=receipt['original_option']):
        raise ValueError('Root continuation authority changed')
    # Reconstruct all narrowed limits from the acknowledged predecessor rather
    # than treating the standalone receipt's requested config as authority.
    config=deepcopy(source['preplanned_config'])
    if 'max_runtime_seconds' not in config:
        from wqb.research_group import read_group
        config['max_runtime_seconds']=read_group(Path(parent['group_dir']))['authority']['max_runtime_seconds']
    measured=receipt['measured_budget']
    expected=remaining_root_config(config,
        dict(task_limit=measured['task_limit'],task_used=measured['task_used'],remaining=measured['daily_remaining']),
        dict(limit=config['planning_token_budget'],used_tokens=measured['raw_tokens'],reason=None),
        elapsed_seconds=measured['elapsed_seconds'],initial_tokens=measured['initial_tokens'])
    if (expected is None or expected!=receipt['config']
            or (receipt['deadline'] is None) != (config['max_runtime_seconds']==0)
            or (receipt['deadline'] is not None and _stamp(receipt['deadline'])>_stamp(parent['created_at'])+timedelta(seconds=config['max_runtime_seconds']))):
        raise ValueError('Root continuation budget changed')
    if not allow_expired and receipt['deadline'] is not None and datetime.now(timezone.utc)>=_stamp(receipt['deadline']):
        raise ValueError('Root continuation runtime budget exhausted')
    return receipt


def continuation_config(paths):
    # Configuration-only callers have no research run to inherit from.
    # A real task still supplies its exact runs_root and must validate the receipt.
    runs_root=getattr(paths,'runs_root',None)
    if runs_root is None:
        return None
    value=continuation_record(runs_root)
    return deepcopy(value['config']) if value else None


def maybe_rotate(paths, task_id):
    """Persist intent before ordinary Start; repeated observers never replay it."""
    from wqb.research_tasks import canonical_runs_root
    from wqb.research_task_console import start_task
    root=canonical_runs_root(paths.runs_root)
    directory=_directory(root,task_id)
    with rotation_guard(root,task_id):
        if _safe(directory/CANCELLED).exists() or _safe(directory/ROTATION).exists():
            return None
        try:
            receipt=make_rotation_receipt(root,task_id)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError) as error:
            _write(_safe(directory/DECISION),dict(status='not_admitted',reason='unverified_rotation_source',error_type=type(error).__name__))
            return None
        if receipt is None:
            _write(_safe(directory/DECISION),dict(status='not_admitted',reason='no_verified_completed_root_or_remaining_budget'))
            return None
        _write(_safe(directory/ROTATION),receipt)
        _write(_safe(directory/DECISION),dict(status='admitted',receipt_sha256=receipt['receipt_sha256']))
        marker=dict(parent_task_id=task_id,receipt_sha256=receipt['receipt_sha256'])
        command=dict(command_id=receipt['command_id'],selected_option_id=receipt['selection']['selected_option_id'])
        if receipt['original_option'].get('primary_incentive')=='theme':
            command['selected_scope']=receipt['selection']['scope']
        try:
            result=start_task(paths,command,continuation=marker)
        except Exception as error:
            # A preparation might already have escaped this process. The
            # write-ahead marker forbids issuing another Start on uncertainty.
            result=dict(status='unknown',message=type(error).__name__+': root continuation dispatch uncertain')
        _write(_safe(directory/DISPATCH),dict(result,receipt_sha256=receipt['receipt_sha256']))
        return result


def wait_for_root_exit(root,task_id, *, wait_seconds=30):
    """Wait only for already-completed local workers to positively exit."""
    import time
    from wqb.console_start import read_start_request
    from wqb.research_group import read_group
    task=read_task(root,task_id)
    if task['status']!='completed_no_candidate' or not task.get('group_dir'):
        return False
    run_root=_safe(Path(task['runs_root']))
    start=read_start_request(run_root)
    if start.get('preplanned_config',{}).get('scout_root_rotation') is not True:
        return False
    group=read_group(_safe(Path(task['group_dir'])))
    deadline=time.monotonic()+wait_seconds
    while True:
        if _safe(_directory(root,task_id)/CANCELLED).exists():
            return False
        try:
            statuses=[_read(_safe(run_root/lane['run_id']/'runtime/group_worker.json')).get('status') for lane in group['lanes']]
        except (OSError,ValueError,KeyError,TypeError):
            return False
        if statuses and all(status=='exited' for status in statuses):
            return True
        if any(status not in ('running','spawned','exited') for status in statuses) or time.monotonic()>=deadline:
            return False
        time.sleep(.5)
