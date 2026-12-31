"""Console adapter for independent tasks; reuse existing preparation and group drivers."""
from wqb.runtime_control import runtime_limit
import json
from datetime import datetime, timezone
from pathlib import Path
import threading
import time

from wqb.lockfile import json_lock_transition_guard
from wqb.research_tasks import (create_task, read_task, update_task, task_paths, task_for_root,
    canonical_runs_root, list_tasks, TERMINAL, _safe)
from wqb.research_task_report import publish_report


MONITOR_SECONDS = 2.0
_WATCHERS = set()
_WATCHER_LOCK = threading.Lock()


def enabled(paths) -> bool:
    """Input: ConsolePaths. Output: bool; only explicitly configured new Starts use task mode."""
    value = 0
    for filename in ('workflow_defaults.example.json', 'workflow_local.json'):
        try:
            row = json.loads((paths.configuration_root / 'configs' / filename).read_text(encoding='utf-8'))
            if isinstance(row, dict) and 'independent_tasks_version' in row:
                value = row['independent_tasks_version']
        except (OSError, ValueError, AttributeError):
            continue
    return type(value) is int and value == 1


def project_tasks(paths, state: dict, epoch: str, sequence: int, selected_task_id=None) -> dict:
    """Input: Console paths/state/sequence/optional selected task ID. Output: task summaries and selected task's existing view."""
    from wqb.console_api import project_application, _canonical
    from wqb.console_start import application_option, read_start_request, preparation_projection
    from wqb.console_state import load_runtime_state
    from datetime import datetime, timezone
    import hashlib
    root = canonical_runs_root(paths.runs_root)
    rows = list_tasks(root)
    if selected_task_id:
        selected = next((row for row in rows if row['task_id'] == selected_task_id), None)
    else:
        selected = next((row for row in rows if row['status'] not in TERMINAL and not row.get('unreadable')), None)
    result = dict(schema_version=1, server_epoch=epoch, sequence=sequence,
        evidence_at=datetime.now(timezone.utc).isoformat(), request_revision='', task_mode=1,
        group=dict(group_id='none', status='idle', desired_state='paused'), lanes=[], blocker='',
        allowed_actions=dict(start=True, stop=False), start_mode='new', selected_task_id=None)
    if selected and selected.get('unreadable'):
        result.update(selected_task_id=selected['task_id'], blocker=selected['reason'])
    elif selected:
        scoped = task_paths(paths, selected['task_id'])
        # project_application validates the group pointer and reads its lanes directly.
        pointer = scoped.runs_root / 'active_research_group.json'
        detail = {} if pointer.exists() else load_runtime_state(scoped)
        view = project_application(scoped, detail, epoch, sequence)
        for key in ('group', 'lanes', 'preparation'):
            if key in view:
                result[key] = view[key]
        result['blocker'] = selected['reason'] or view.get('blocker', '')
        result['selected_task_id'] = selected['task_id']
        result['allowed_actions']['stop'] = selected['status'] not in TERMINAL
        if selected['status'] == 'prepared':
            result['start_mode'] = 'resume'
            if (result['group'].get('scout_fork_limit') is not None
                    and result['group'].get('scout_launch') is not True):
                result['allowed_actions']['start'] = False
        request = read_start_request(scoped.runs_root)
        if selected['status']=='running' and selected.get('group_dir'):
            from wqb.research_group import read_group, _digest
            from wqb.research_group_driver import active_maintenance_case, maintenance_resume_candidates
            try:
                group_path=_safe(Path(selected['group_dir']))
                group=read_group(group_path)
                cases=[active_maintenance_case(scoped.runs_root/lane['run_id']) for lane in group['lanes']]
                if any(cases):
                    result['start_mode']='resume'
                    result['allowed_actions']['start']=False
                    candidates=maintenance_resume_candidates(group_path,group)
                    if candidates:
                        result['allowed_actions']['start']=True
                        result['maintenance_resume_revision']=_digest(candidates)
                        result['blocker']=''
                    else:
                        result['blocker']='Maintenance requires verified code and confirmed prior worker exit'
            except (OSError,ValueError,KeyError,TypeError):
                # Preserve a corrupted active group's existing blocker; do not launch a recovery.
                pass
        if selected['status'] == 'prepared' and request.get('group_dispatch', {}).get('status') != 'prepared':
            result['allowed_actions']['start'] = False
            result['blocker'] = 'Prepared dispatch outcome pending or unknown; never replay'
        if request.get('status') in {'preparing', 'validating'}:
            preparation = preparation_projection(scoped, request)
            if preparation:
                result['preparation'] = preparation
    result['options'] = []
    for row in state.get('option_cards', []):
        if not isinstance(row, dict) or not row.get('option_id'):
            continue
        option = application_option(paths, row)
        option.update(startable=True, reason='')
        result['options'].append(option)
    result['tasks'] = [{key: row.get(key, '') for key in ('task_id', 'selection', 'status', 'reason', 'created_at',
        'ended_at', 'report_path', 'report_error', 'job_id')} for row in rows]
    for summary in result['tasks']:
        link=summary['selection'].get('continuation') if isinstance(summary['selection'],dict) else None
        if isinstance(link,dict) and isinstance(link.get('parent_task_id'),str):
            # Existing task list renders reason; don't turn a normal child
            # into a blocker merely to display its campaign provenance.
            prefix='自动换根 · '+link['parent_task_id']
            summary['reason']=prefix+(' · '+summary['reason'] if summary['reason'] else '')
    result['request_revision'] = hashlib.sha256(_canonical([result['options'],
        selected['task_id'] if selected else None, selected.get('updated_at') if selected else None,
        result['start_mode'],result['allowed_actions'],(result.get('group') or {}).get('group_id'),
        result.get('maintenance_resume_revision')]).encode()).hexdigest()
    return result


def finish_task(paths, task_id: str, status: str, reason: str = '') -> dict:
    """Input: ConsolePaths/ID/terminal status/reason. Output: ended task with report or explicit local report failure."""
    root = canonical_runs_root(paths.runs_root)
    row = read_task(root, task_id)
    if row['status'] not in TERMINAL:
        row = update_task(root, task_id, status=status, reason=reason)
        from wqb.console_start import cancel_start
        try:
            cancel_start(Path(row['runs_root']))
        except Exception as error:
            row = update_task(root, task_id, reason=reason + '; Stop confirmation unavailable: ' + type(error).__name__)
    try:
        publish_report(root, task_id, paths.knowledge_root)
    except (OSError, ValueError, TypeError) as error:
        update_task(root, task_id, report_error=type(error).__name__ + ': ' + str(error))
    return read_task(root, task_id)


def start_task(paths, command: dict, *, continuation=None) -> dict:
    """Input: ConsolePaths/new Start command. Output: accepted task receipt; local preparation errors end only this task."""
    from wqb.console_start import application_start_form, application_option
    from wqb.console_server import _selected_option, _run_console_action_unlocked
    if command.get('task_id') and not command.get('selected_option_id'):
        task=read_task(canonical_runs_root(paths.runs_root),command['task_id'])
        if task['status']=='running':
            return resume_maintenance_task(paths,command)
        return resume_prepared_task(paths, command['task_id'])
    scope = command.get('selected_scope')
    if scope is None and continuation is None:
        try:
            scope = application_option(paths, _selected_option(paths, command['selected_option_id'])).get('scope')
        except (OSError, ValueError, KeyError, TypeError):
            scope = None
    selection = dict(selected_option_id=command.get('selected_option_id', ''), scope=scope or {})
    root = canonical_runs_root(paths.runs_root)
    if continuation is not None:
        from wqb.root_rotation_runtime import ROTATION
        from wqb.research_tasks import _directory
        from wqb.research_group import _read, _digest
        receipt=_read(_safe(_directory(root,continuation['parent_task_id'])/ROTATION))
        if (receipt['receipt_sha256']!=_digest({k:v for k,v in receipt.items() if k!='receipt_sha256'})
                or continuation['receipt_sha256']!=receipt['receipt_sha256'] or command['command_id']!=receipt['command_id']
                or command['selected_option_id']!=receipt['selection']['selected_option_id']):
            raise ValueError('Root continuation registration changed')
        selection=dict(receipt['selection'],continuation=continuation)
        scope=selection['scope']
    row = create_task(root, command['command_id'], selection)
    scoped = task_paths(paths, row['task_id'])
    with json_lock_transition_guard(Path(row['runs_root']).parent / 'dispatch', 5, .02, 'task dispatch busy'):
        row = read_task(root, row['task_id'])
        if row.get('job_id') or row['status'] in TERMINAL:
            return dict(status='accepted', task_id=row['task_id'], job_id=row.get('job_id'), message=row['status'])
        try:
            form = application_start_form(scoped, command['selected_option_id'],
                **({'selected_scope': command['selected_scope']} if 'selected_scope' in command else {}))
            actual_scope = {key: form.get('selected_' + key) for key in ('region', 'universe', 'delay')}
            if scope and actual_scope != {key: scope.get(key) for key in ('region', 'universe', 'delay')}:
                raise ValueError('Selected scope changed during task acceptance; no research was dispatched')
            form.update(action='workflow-start-from-option', research_task_id=row['task_id'])
            update_task(root, row['task_id'], status='preparing')
            job = _run_console_action_unlocked(scoped, form, form['action'])
            update_task(root, row['task_id'], job_id=job.job_id)
            if job.status not in {'created', 'running', 'completed'}:
                finish_task(scoped, row['task_id'], 'failed', getattr(job, 'error', '') or 'Preparation failed')
        except Exception as error:
            finish_task(scoped, row['task_id'], 'failed', type(error).__name__ + ': ' + str(error))
    latest = read_task(root, row['task_id'])
    if continuation is not None and latest['status'] not in TERMINAL:
        watch_task(scoped,row['task_id'])
    return dict(status='accepted', task_id=row['task_id'], job_id=latest.get('job_id'), message=latest['status'])


def _prepared_group(paths, request):
    """Only the original, unchanged paused group can be held or resumed."""
    from wqb.console_api import _safe as contained
    from wqb.research_group import read_group
    if (request.get('status') != 'completed' or request.get('passed') is not True
            or request.get('preplanned_config', {}).get('pause_after_seal') is not True
            or request.get('group_dispatch') != dict(status='prepared',
                expected_revision=request.get('group_request_revision'))):
        raise ValueError('No original prepared Start')
    group = contained(paths.runs_root, Path(request['group_dir']))
    current = read_group(group)
    if current['desired_state'] != 'paused' or current['request_revision'] != request['group_request_revision']:
        raise ValueError('Prepared group changed')
    return group


def resume_prepared_task(paths, task_id: str) -> dict:
    """Explicit second Start, using the held task's original authority, never current defaults."""
    from wqb.console_start import read_start_request, start_request_guard, _write_request
    from wqb.console_server import _dispatch_preplanned_group
    root = canonical_runs_root(paths.runs_root)
    scoped = task_paths(paths, task_id)
    with start_request_guard(scoped.runs_root):
        task = read_task(root, task_id)
        request = read_start_request(scoped.runs_root)
        if task['status'] != 'prepared' or task.get('group_dir') != request.get('group_dir') or task.get('job_id') != request.get('job_id'):
            return dict(status='refused', task_id=task_id, message='Task is not awaiting a prepared Start')
        try:
            from wqb.root_rotation_runtime import continuation_record
            continuation_record(scoped.runs_root)
            group = _prepared_group(scoped, request)
            from wqb.research_group import read_group
            frozen_group = read_group(group)
            if frozen_group.get('scout_fork_limit') is not None and (
                    frozen_group.get('scout_launch') is not True
                    or request['preplanned_config'].get('scout_launch') is not True):
                return dict(status='refused', task_id=task_id, message='Incremental Scout continuation not enabled')
        except (ValueError, OSError, KeyError) as error:
            return dict(status='refused', task_id=task_id, message=str(error))
        _write_request(scoped.runs_root, {**request, 'group_dispatch': dict(status='unknown',
            expected_revision=request['group_request_revision'])})
    dispatch = _dispatch_preplanned_group(scoped, group, request)
    if dispatch.get('status') != 'acknowledged':
        finish_task(scoped, task_id, 'failed', 'Prepared group dispatch uncertain; never replay.')
        return dict(status='unknown', task_id=task_id, message='Prepared group dispatch uncertain')
    try:
        update_task(root, task_id, status='running', group_dir=str(group))
    except ValueError:
        return dict(status='unknown', task_id=task_id, message='Task ended during prepared dispatch')
    watch_task(scoped, task_id)
    return dict(status='accepted', task_id=task_id, message='Original prepared group resumed')


def resume_maintenance_task(paths,command):
    """Normal Start button on a verified maintainable task; no new Start or plan."""
    from wqb.console_start import read_start_request
    from wqb.research_group import read_group, _digest
    from wqb.research_group_driver import start_group_workers, maintenance_resume_candidates, _require_maintenance_command
    from wqb.orchestrator import OrchestratorPaths
    task_id=command['task_id']
    task=read_task(canonical_runs_root(paths.runs_root),task_id)
    scoped=task_paths(paths,task_id)
    if task['status']!='running' or not task.get('group_dir'):
        return dict(status='refused',task_id=task_id,message='Task is not awaiting maintenance continuation')
    try:
        group=_safe(Path(task['group_dir']))
        current=read_group(group)
        start=read_start_request(scoped.runs_root)
        runtime=OrchestratorPaths(scoped.project_root,scoped.workflow_root,scoped.knowledge_root,scoped.runs_root)
        binding=_require_maintenance_command(group,current,start['preplanned_config'],command)
        candidates=maintenance_resume_candidates(group,current)
        if not candidates or _digest(candidates)!=binding:
            raise ValueError('no original verified maintenance lane is ready to continue')
    except (OSError,ValueError,KeyError,TypeError) as error:
        return dict(status='refused',task_id=task_id,message=str(error))
    try:
        result=start_group_workers(runtime,group,expected_revision=current['request_revision'],
            config=start['preplanned_config'],maintenance_command=command)
    except Exception:
        # A partially launched multi-lane command is not safely repeatable.
        return dict(status='unknown',task_id=task_id,message='Maintenance dispatch uncertain; never replay')
    workers=result.get('workers',[])
    if any(worker.get('status') in {'launching','unknown'} for worker in workers):
        return dict(status='unknown',task_id=task_id,message='Maintenance dispatch uncertain; never replay')
    if not any(worker.get('status')=='spawned' for worker in workers):
        return dict(status='refused',task_id=task_id,message='No verified maintenance lane started')
    watch_task(scoped,task_id)
    return dict(status='accepted',task_id=task_id,message='Original task resumed after verified maintenance')


def stop_task(paths, task_id: str) -> dict:
    """Input: ConsolePaths/selected ID. Output: task-local Stop/report; retain unknown external work and shared accounting."""
    root = canonical_runs_root(paths.runs_root)
    from wqb.root_rotation_runtime import rotation_guard, CANCELLED, DISPATCH, ROTATION
    from wqb.research_tasks import _directory
    from wqb.research_group import _read, _write
    child=None
    with rotation_guard(root,task_id):
        directory=_directory(root,task_id)
        read_task(root,task_id)
        _write(_safe(directory/CANCELLED),dict(task_id=task_id,cancelled_at=datetime.now(timezone.utc).isoformat()))
        ended = finish_task(paths, task_id, 'stopped', 'User stopped this task; unresolved external requests remain recorded.')
        if _safe(directory/DISPATCH).is_file():
            dispatch=_read(_safe(directory/DISPATCH))
            child_id=dispatch.get('task_id')
            if child_id and child_id!=task_id:
                child_row=read_task(root,child_id)
                if child_row['selection'].get('continuation')==dict(parent_task_id=task_id,receipt_sha256=dispatch['receipt_sha256']):
                    child=child_id
        if child is None and _safe(directory/ROTATION).is_file():
            # If dispatch publication failed after registration, the immutable
            # command identity still locates the one possible successor.
            receipt=_read(_safe(directory/ROTATION))
            linked=[item for item in list_tasks(root) if item.get('command_id')==receipt.get('command_id')
                    and item.get('selection',{}).get('continuation')==dict(parent_task_id=task_id,receipt_sha256=receipt['receipt_sha256'])]
            if len(linked)==1 and linked[0]['task_id']!=task_id:
                child=linked[0]['task_id']
    if child:
        stop_task(paths,child)
    return dict(status='accepted', task_id=task_id, message=ended['status'])


def complete_preparation(paths, job) -> None:
    """Input: task-local ConsolePaths/finished prep job. Output: None; route terminal failure or supervise owning group."""
    owner = task_for_root(paths.runs_root)
    if owner is None:
        return
    root, task = owner
    if read_task(root, task['task_id'])['status'] in TERMINAL:
        return
    from wqb.console_start import read_start_request
    request = read_start_request(paths.runs_root)
    if job.status != 'completed' or request.get('status') != 'completed' or not request.get('group_dir'):
        finish_task(paths, task['task_id'], 'failed', request.get('error') or getattr(job, 'error', '') or 'Preparation did not create a runnable group')
        return
    if (read_task(root, task['task_id'])['status'] == 'prepared'
            and request.get('preplanned_config', {}).get('pause_after_seal') is True
            and request.get('group_dispatch', {}).get('status') == 'unknown'):
        # Replay of the original callback while an explicit resume holds its write-ahead receipt.
        return
    if request.get('group_dispatch', {}).get('status') == 'prepared':
        try:
            group = _prepared_group(paths, request)
            if task.get('job_id') not in (None, job.job_id) or request.get('job_id') != job.job_id:
                raise ValueError('Prepared job owner changed')
            update_task(root, task['task_id'], status='prepared', group_dir=str(group))
        except (ValueError, OSError, KeyError) as error:
            finish_task(paths, task['task_id'], 'failed', str(error))
        return
    if request.get('group_dispatch', {}).get('status') != 'acknowledged':
        finish_task(paths, task['task_id'], 'failed', 'Group dispatch outcome unknown; task stopped without replaying external work.')
        return
    update_task(root, task['task_id'], status='running', group_dir=request['group_dir'])
    watch_task(paths, task['task_id'])


def refresh_task(paths, task_id: str) -> dict:
    """Input: ConsolePaths/ID. Output: task state from local group/runtime observations, no platform/model actions."""
    from wqb.research_group import read_group, stop_group
    root = canonical_runs_root(paths.runs_root)
    row = read_task(root, task_id)
    if row['status'] not in TERMINAL and row['selection'].get('continuation'):
        from wqb.root_rotation_runtime import continuation_record, _stamp, CANCELLED
        from wqb.research_tasks import _directory
        parent=row['selection']['continuation']['parent_task_id']
        if _safe(_directory(root,parent)/CANCELLED).exists():
            return finish_task(paths,task_id,'stopped','User stopped the root rotation campaign')
        receipt=continuation_record(Path(row['runs_root']),allow_expired=True)
        if receipt['deadline'] is not None and datetime.now(timezone.utc)>=_stamp(receipt['deadline']):
            return finish_task(paths,task_id,'stalled','Original root rotation runtime deadline exhausted')
    if row['status'] in TERMINAL:
        if not row.get('report_path'):
            return finish_task(paths, task_id, row['status'], row['reason'])
        return row
    if not row.get('group_dir'):
        if row.get('job_id'):
            from wqb.console_jobs import reconcile_job_dict, DEFAULT_TIMEOUT_SECONDS
            path = _safe(Path(paths.job_root) / row['job_id'] / 'job.json')
            job = reconcile_job_dict(json.loads(path.read_text(encoding='utf-8')), paths.knowledge_root)
            if job.get('status') == 'created':
                return finish_task(paths, task_id, 'failed', 'Preparation dispatch acknowledgement missing; no automatic replay.')
            if job.get('status') == 'running':
                started = job.get('started_at') or job.get('created_at') or row['created_at']
                if (datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds() >= DEFAULT_TIMEOUT_SECONDS:
                    return finish_task(paths, task_id, 'stalled', 'Original preparation deadline exhausted; external outcomes remain recorded.')
            if job.get('status') not in {'created', 'running'}:
                from wqb.console_start import read_start_request
                request = read_start_request(Path(row['runs_root']))
                if job.get('status') == 'completed' and request.get('group_dispatch', {}).get('status') == 'prepared':
                    scoped = task_paths(paths, task_id)
                    try:
                        group = _prepared_group(scoped, request)
                        if request.get('job_id') != row.get('job_id'):
                            raise ValueError('Prepared job owner changed')
                        return update_task(root, task_id, status='prepared', group_dir=str(group))
                    except (ValueError, OSError, KeyError) as error:
                        return finish_task(scoped, task_id, 'failed', str(error))
                if job.get('status') == 'completed' and request.get('group_dir') and request.get('group_dispatch', {}).get('status') == 'acknowledged':
                    return update_task(root, task_id, status='running', group_dir=request['group_dir'])
                return finish_task(paths, task_id, 'failed', job.get('error') or 'Preparation owner ended; preserved outcome will not be replayed.')
        return row
    if row['status'] == 'prepared':
        from wqb.console_start import read_start_request
        scoped = task_paths(paths, task_id)
        request = read_start_request(scoped.runs_root)
        if request.get('group_dispatch', {}).get('status') == 'acknowledged':
            return update_task(root, task_id, status='running')
        if (request.get('status') == 'completed'
                and request.get('preplanned_config', {}).get('pause_after_seal') is True
                and request.get('group_dispatch', {}).get('status') == 'unknown'):
            # The explicit dispatch may still be in flight. Preserve the fence and allow Stop only.
            return row
        try:
            if str(_prepared_group(scoped, request)) != row['group_dir']:
                raise ValueError('Prepared group changed')
        except (ValueError, OSError, KeyError) as error:
            return finish_task(scoped, task_id, 'failed', str(error))
        return row
    group = read_group(Path(row['group_dir']))
    observed = []
    for lane in group['lanes']:
        path = Path(row['runs_root']) / lane['run_id'] / 'runtime_status.json'
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        worker_path = path.parent / 'runtime/group_worker.json'
        if worker_path.exists():
            worker = json.loads(worker_path.read_text(encoding='utf-8'))
            from wqb.research_group_driver import active_maintenance_case
            maintenance=active_maintenance_case(path.parent) if group['desired_state']=='running' else {}
            if maintenance and worker.get('status') not in {'failed','unknown','cancelled'}:
                # Preserve the original task and its authorization while the
                # verified maintenance case is handled; never automatically relaunch.
                state=dict(status='maintenance',reason=maintenance['status'])
            elif worker.get('status') in {'failed', 'unknown'}:
                state = dict(status='failed', reason='Lane process failed or execution outcome unknown')
            elif worker.get('status') in {'spawned','running'} and state.get('status') in {'completed','completed_with_warnings'}:
                # The result is durable, but the supervised execution still owns
                # the lane. Closing the group now would send Stop to that owner
                # and replace the completed receipt with a user_paused result.
                state=dict(status='finishing',reason='awaiting_owned_worker_exit')
            elif worker.get('status') == 'exited' and state.get('status') not in {'completed', 'completed_with_warnings', 'waiting_for_user', 'blocked', 'failed'}:
                state = dict(status='failed', reason='Lane process exited without a terminal research result')
        observed.append(state)
    failed = next((item for item in observed if item.get('status') in {'blocked', 'failed', 'aborted'}), None)
    waiting = next((item for item in observed if item.get('status') == 'waiting_for_user'), None)
    terminal = None
    ended = {'completed', 'completed_with_warnings', 'waiting_for_user', 'blocked', 'failed', 'aborted'}
    if failed and (group['desired_state'] == 'paused' or all(item.get('status') in ended for item in observed)):
        terminal = ('stalled' if failed.get('reason') == 'no_progress_detected' else 'failed', failed.get('reason', 'Unresolved runtime fault'))
    elif waiting:
        stage = waiting.get('last_result', {}).get('current_stage')
        terminal = (('awaiting_submission', 'Research ended at its approval boundary; report retains actual qualification evidence.')
            if stage == 'user_approval' else ('failed', 'Unexpected approval boundary: ' + str(stage)))
    elif len(observed) == len(group['lanes']) and all(item.get('status') in {'completed', 'completed_with_warnings'} for item in observed):
        terminal = ('completed_no_candidate', 'All research lanes completed; see measured results and candidate checks.')
    else:
        elapsed = group['elapsed_seconds']
        if group.get('active_since'):
            elapsed += max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(group['active_since'])).total_seconds())
        if elapsed >= runtime_limit(group['authority']['max_runtime_seconds']):
            terminal = ('stalled', 'Original group runtime deadline exhausted')
        elif group['desired_state'] == 'paused':
            terminal = ('failed', 'Group paused before a terminal research result')
    if terminal:
        return finish_task(paths, task_id, *terminal)
    return row


def watch_task(paths, task_id: str) -> None:
    """Input: ConsolePaths/ID. Output: None; one local observer per task, no recurring AI or server API polling."""
    key = (str(canonical_runs_root(paths.runs_root)), task_id)
    with _WATCHER_LOCK:
        if key in _WATCHERS:
            return
        _WATCHERS.add(key)
    def observe():
        """Input: none. Output: none; observe persisted state and end only this task on unresolved local error."""
        try:
            root=canonical_runs_root(paths.runs_root)
            active=read_task(root,task_id)['status'] not in TERMINAL
            while True:
                row=refresh_task(paths,task_id)
                if row['status'] in TERMINAL:
                    if active and row['status']=='completed_no_candidate':
                        from wqb.root_rotation_runtime import maybe_rotate, wait_for_root_exit
                        if wait_for_root_exit(root,task_id):
                            maybe_rotate(paths,task_id)
                    break
                if row['status']=='prepared':
                    if not row['selection'].get('continuation'):
                        break
                    from wqb.root_rotation_runtime import continuation_record
                    continuation_record(Path(row['runs_root']))
                    outcome=resume_prepared_task(paths,task_id)
                    if outcome.get('status')!='accepted':
                        finish_task(paths,task_id,'failed',outcome.get('message','Root continuation dispatch not acknowledged'))
                        break
                time.sleep(MONITOR_SECONDS)
        except Exception as error:
            finish_task(paths, task_id, 'failed', 'Local task observer: ' + type(error).__name__ + ': ' + str(error))
        finally:
            with _WATCHER_LOCK:
                _WATCHERS.discard(key)
    threading.Thread(target=observe, name='research-task-' + task_id[-8:], daemon=True).start()


def restore_task_watchers(paths) -> None:
    """Input: ConsolePaths. Output: None; reattach local observers only, never restart preparation/model/platform work."""
    root = canonical_runs_root(paths.runs_root)
    for row in list_tasks(root):
        if row.get('unreadable'):
            continue
        if row['status'] in TERMINAL and row.get('report_path'):
            continue
        if row.get('job_id') or row.get('group_dir') or row['status'] in TERMINAL:
            watch_task(paths, row['task_id'])
        else:
            finish_task(paths, row['task_id'], 'failed', 'Interrupted task acceptance; no dispatch is automatically replayed.')
