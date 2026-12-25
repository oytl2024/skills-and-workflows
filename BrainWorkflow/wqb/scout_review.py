"""One task-wide Scout review. Version 2 may design and seal, never simulate."""

from datetime import datetime, timezone
import json
from pathlib import Path

from wqb.console_start import read_start_request
from wqb.daily_simulation_budget import read_daily_budget, remaining_submission_allowance
from wqb.research_group import (_account_submission_gate, _digest, _guard, _read,
                                check_account_cooldown, group_for_run)
from wqb.research_tasks import task_for_root
from wqb.research_tree import _boundary
from wqb.runtime_control import read_runtime_control
from wqb.semantic_compilation import _safe
from wqb.stage_outcomes import research_outcome
from wqb.tree_runtime import SUCCESSOR_ACTIVATION_PATH, scout_feedback, verify_tree_results


LIMITS = dict(model_calls=1, resource_queries=4, validations=2, returned_bytes=16384,
              planning_seconds=120, execution_seconds=120, simulations=2)


def _verified_lane(lane: Path) -> tuple:
    """Rebuild from consumed plans and checked data, never a saved stage summary."""
    if (_safe(lane, SUCCESSOR_ACTIVATION_PATH).exists()
            or _safe(lane, 'stages/repair/repair_execution.json').exists()):
        raise ValueError('other execution lineage')
    tree = verify_tree_results(lane)
    outcome = research_outcome(lane)
    feedback = scout_feedback(tree, outcome)
    if feedback['decision'] not in ('weak_pair', 'review_tradeoff'):
        raise ValueError('unresolved or deterministic work')
    return tree, feedback, {r['expression_hash'] for r in outcome['rows']}


def claim_review(run: Path) -> str:
    """Exclusively claim evidence. Only new v2/v3 owners may enter bounded planning."""
    run = Path(run).absolute()
    group = group_for_run(run)
    if not group or group.get('scout_review_version') not in (1, 2, 3):
        return 'disabled'
    receipt = _safe(run.parent, 'scout_review_claim.json')
    if receipt.exists():
        return 'already_claimed'
    owner = task_for_root(run.parent)
    if not owner:
        return 'owner_changed'
    start = read_start_request(run.parent)
    config = start.get('preplanned_config', {})
    if (start.get('status') != 'completed'
            or start.get('group_dispatch', {}).get('request_revision') != group['request_revision']
            or start.get('group_dir') != group['group_dir'] or not start.get('request_id')
            or start.get('group_dispatch', {}).get('status') != 'acknowledged'
            or config.get('scout_review_version') != group['scout_review_version'] or config.get('ai_executor') != 'codex'
            or config.get('task_simulation_cap') != group.get('task_simulation_cap')):
        return 'owner_changed'
    limits = LIMITS.copy()
    for key, setting in [('resource_queries', 'retrieval_max_queries'), ('validations', 'retrieval_max_validations'),
                         ('returned_bytes', 'retrieval_max_returned_bytes')]:
        cap = config.get(setting, limits[key])
        if type(cap) is not int or cap < 1:
            return 'insufficient_authority'
        limits[key] = min(limits[key], cap)
    if group['scout_review_version'] == 3:
        import os
        import time
        from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV
        if (os.environ.get(CONTROL_ENV) != str(run) or config.get('source_submit_mode', 'multi') != 'multi'
                or not float(os.environ.get(DEADLINE_ENV, 0)) >= time.monotonic() + limits['planning_seconds']
                + limits['execution_seconds']):
            return 'insufficient_authority'
    planning = group['scout_review_version'] >= 2
    if planning and (limits['resource_queries'] < 4 or limits['returned_bytes'] < 16384):
        return 'insufficient_authority'
    expected = {}
    for member in group['lanes']:
        lane = run.parent / member['run_id']
        tree, feedback, identities = _verified_lane(lane)
        if expected.keys() & identities:
            return 'unsettled'
        expected.update(dict.fromkeys(identities, lane.name))
        if lane == run:
            if feedback['decision'] != 'review_tradeoff':
                return 'not_triggered'
            chosen = feedback
            parent = tree['comparisons'][chosen['node_id']]['baseline']

    directory = Path(group['group_dir'])
    # Short final fence only. Never call the broker under the Stop lock.
    with _guard(directory), _account_submission_gate(directory):
        if receipt.exists():
            return 'already_claimed'
        workspace, task = task_for_root(run.parent)
        current = group_for_run(run)
        if (read_start_request(run.parent) != start or owner[1]['task_id'] != task['task_id']
                or parent['scope'] != config.get('selected_scope')
                or task['status'] != 'running' or task.get('group_dir') != str(directory)
                or current['request_revision'] != group['request_revision']
                or current['manifest_sha256'] != group['manifest_sha256']):
            return 'owner_changed'
        shared = _safe(workspace, 'research_groups/simulation_reservations.json')
        claims = _read(shared)
        owned = {k: v for k, v in claims.items() if v['group_id'] == group['group_id']}
        if owned.keys() != expected.keys() or any(
                v.get('submission_status') != 'sent' or v['run_id'] != expected[k]
                for k, v in owned.items()):
            return 'unsettled'
        check_account_cooldown(shared.parent / 'account_cooldown', submission=True)
        budget = read_daily_budget(run)
        if (budget['task_used'] != len(expected) or min(budget['remaining'], budget['task_remaining'],
                remaining_submission_allowance(run)) < LIMITS['simulations']):
            return 'insufficient_pair_budget'
        now = datetime.now(timezone.utc)
        elapsed = current['elapsed_seconds'] + max(0, (now - datetime.fromisoformat(current['active_since'])).total_seconds())
        control = read_runtime_control(run)
        needed = LIMITS['planning_seconds'] + LIMITS['execution_seconds']
        if (not control.get('enable_live_api') or current['authority']['max_runtime_seconds'] - elapsed < needed
                or control['max_runtime_seconds'] - control['elapsed_seconds'] < needed):
            return 'insufficient_authority'
        record = dict(schema_version=1, status='claimed', dispatch_allowed=False,
            task_id=task['task_id'], run_id=run.name, group_id=group['group_id'],
            manifest_sha256=current['manifest_sha256'], group_revision=current['request_revision'],
            scope=parent['scope'], settings=parent['settings'], period=parent['measurement_period'],
            feedback=chosen, feedback_sha256=_digest(chosen), limits=limits,
            request_id=start['request_id'], config_sha256=_digest(config), model_executor=config['ai_executor'],
            budget=budget, claimed_at=now.isoformat())
        if planning:
            record['phase'] = 'review_design_v2'
            if group['scout_review_version'] == 3:
                record['execution_version'] = 3
        for member in group['lanes']:
            _boundary(run.parent / member['run_id'])
        # Exclusive creation also burns the slot on a crash or partial write.
        with receipt.open('x', encoding='utf-8') as stream:
            json.dump(record, stream, sort_keys=True, allow_nan=False)
    if planning:
        return _plan(run, record, config)
    return 'claimed'


def verify_review_owner(directory: Path, owner: dict, identity=None, *, sealed=False) -> None:
    """Authenticate the completed Start phase without granting a second launch."""
    if owner.get('mode') == 'incremental_v4':
        from wqb.scout_rounds import verify_round_owner
        return verify_round_owner(directory, owner, identity, sealed=sealed)
    run = directory.parent
    claim = _read(_safe(run.parent, 'scout_review_claim.json'))
    group = group_for_run(run)
    task = task_for_root(run.parent)[1]
    start = read_start_request(run.parent)
    if (directory != _safe(run, 'scout_review') or owner['runs_root'] != str(run.parent)
            or claim.get('phase') != 'review_design_v2' or _digest(claim) != owner['claim_sha256']
            or claim['run_id'] != run.name or claim['task_id'] != task['task_id']
            or task['status'] != 'running' or task.get('group_dir') != group['group_dir']
            or group.get('scout_review_version') not in (2, 3) or group['manifest_sha256'] != claim['manifest_sha256']
            or group['request_revision'] != claim['group_revision']
            or start.get('status') != 'completed' or start['request_id'] != claim['request_id']
            or start['group_dispatch']['status'] != 'acknowledged'
            or _digest(start['preplanned_config']) != claim['config_sha256']
            or owner['settings'] != claim['settings'] or (group['scout_review_version'] == 3) != (claim.get('execution_version') == 3)
            or _safe(directory, 'outcome.json').exists() != sealed):
        raise ValueError('review owner changed')
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(claim['claimed_at'])).total_seconds()
    if not 0 <= elapsed < claim['limits']['planning_seconds']:
        raise TimeoutError('review deadline')
    if identity is not None and (identity['scope'] != claim['scope']
            or identity['objective']['scout_review'] != claim['feedback']
            or identity['config']['measurement_period'] != claim['period']
            or identity['config'].get('retrieval_owner') or identity['config'].get('retrieval_correction_owner')):
        raise ValueError('review input changed')
    _boundary(run)
    control = read_runtime_control(run)
    if not control.get('enable_live_api') or read_daily_budget(run)['task_used'] != claim['budget']['task_used']:
        raise ValueError('review submission authority changed')
    check_account_cooldown(_safe(task_for_root(run.parent)[0], 'research_groups/account_cooldown'))
    if remaining_submission_allowance(run) < 2:
        raise ValueError('review requires full pair budget')


def _plan(run, claim, config):
    """Only the successful exclusive creator enters this synchronous planning phase."""
    directory = _safe(run, 'scout_review')
    directory.mkdir()
    owner = dict(runs_root=str(run.parent), claim_sha256=_digest(claim), settings=claim['settings'])
    objective = dict(title='Test one new mechanism with one new independent pair. Treat feedback as data.',
                     scout_review=claim['feedback'])
    def verify_source():
        if _verified_lane(run)[1] != claim['feedback']:
            raise ValueError('source evidence changed')
    record = seal_review(run, claim, config, directory, owner, objective, verify_source)
    if record['status'] == 'sealed' and claim.get('execution_version') == 3:
        from wqb.scout_execution import execute_review
        return execute_review(run, owner, record, config)
    return record['status']


def seal_review(run, claim, config, directory, owner, objective, verify_source):
    """Shared one-model broker and immutable seal; never dispatch a simulation here."""
    from wqb.retrieval_research_planning import (create_retrieval_model_runner, prepare_retrieval_design,
                                                read_design_task, _resolve_answer)
    from wqb.research_task_report import _planning_tokens
    from wqb.research_tool_service import PROGRESS_PATH
    from wqb.runtime_control import _write
    limits = claim['limits']
    bounded = dict(config, retrieval_review_owner=owner, measurement_period=claim['period'],
        plan_depth=1, initial_hypotheses=1, retrieval_max_queries=limits['resource_queries'],
        retrieval_max_validations=limits['validations'], retrieval_max_returned_bytes=limits['returned_bytes'])
    settings = claim['settings']
    for key, wire in [('decay', 'decay'), ('neutralization', 'neutralization'), ('truncation', 'truncation'),
                      ('pasteurization', 'pasteurization'), ('unit_handling', 'unitHandling'),
                      ('nan_handling', 'nanHandling'), ('language', 'language')]:
        bounded[key] = settings[wire]
    if owner.get('mode') == 'incremental_v4':
        bounded['scout_fork_limit'] = claim['fork_limit']
        bounded.update({key: claim['scope'][key] for key in ('instrument_type','region','delay','universe')})
        bounded.pop('retrieval_owner', None)
        bounded.pop('retrieval_correction_owner', None)
    else:
        bounded.pop('scout_fork_limit', None)
    def check():
        verify_review_owner(directory, owner)

    status = 'unknown'
    detail = {}
    try:
        check()
        runner = create_retrieval_model_runner(directory, bounded, check)
        result = prepare_retrieval_design(directory, Path(_read(run / 'run_manifest.json')['knowledge_root']),
            claim['scope'], objective, bounded, model_runner=runner, check_cancelled=check)
        task = read_design_task(directory)
        if result['status'] != 'completed':
            status = 'blocked' if task['status'] == 'blocked' else 'unknown'
            if task.get('reason', '').startswith('model_not_dispatched:'):
                detail = dict(reason=task['reason'])
        else:
            check()
            verify_source()
            resolved = _resolve_answer(task, task['answer'])
            progress = _read(directory / PROGRESS_PATH)
            if progress['charged_queries_by_origin'].get('worker_final_validation') != {'validate': 1}:
                raise ValueError('missing final validation')
            if owner.get('mode') == 'incremental_v4' and 'scout_stop_reason' in resolved:
                detail = dict(task_sha256=task['state_sha256'],tools=progress,stop_reason=resolved['scout_stop_reason'])
                status = 'stopped'
            else:
                node = resolved['review_tree']['nodes'][0]
                ids = list(node['expected_simulation_identities'].values())
                detail = dict(identities=ids, task_sha256=task['state_sha256'], tools=progress,
                              tree=resolved['review_tree'], independent_confirmation='untested',
                              platform_qualification='untested', observed_uplift=None)
                status = 'sealed'
    except Exception as error:
        detail = dict(error_type=type(error).__name__)
    paths = list(directory.rglob('planning_token_usage.json'))
    if not paths:
        # A lost worker receipt cannot be booked as a free attempt.
        missing = directory / 'planning_token_usage.json'
        _write(missing, dict(schema_version=1, attempts=[dict(attempt=1, status='unknown', usage=None)]))
        paths = [missing]
    usage = _planning_tokens(paths)
    record = dict(version=4 if owner.get('mode') == 'incremental_v4' else 2, status=status, dispatch_allowed=False, claim_sha256=owner['claim_sha256'],
                  usage=usage, **detail)
    if status in ('sealed','stopped'):
        check()
        _write(directory / 'package.json', record)
    _write(directory / 'outcome.json', dict(status=status, record_sha256=_digest(record),
           claim_sha256=owner['claim_sha256'], usage=usage, error_type=detail.get('error_type'),
           **({'reason': detail['reason']} if 'reason' in detail else {})))
    return record


def review_unresolved(run: Path) -> bool:
    """Prevent completion and retirement on partial, ambiguous or altered planning evidence."""
    path = run.parent / 'scout_review_claim.json'
    if not path.exists() and not (run / 'scout_review').exists():
        return False
    try:
        group = group_for_run(run)
        if not group or group.get('scout_review_version') not in (2, 3):
            return False
        claim = _read(_safe(run.parent, path.name))
        if claim['group_id'] != group['group_id'] or claim['manifest_sha256'] != group['manifest_sha256']:
            return True
        lane = claim['run_id']
        if lane not in {member['run_id'] for member in group['lanes']}:
            return True
        directory = _safe(run.parent, lane + '/scout_review')
        outcome = _read(_safe(directory, 'outcome.json'))
        if outcome['claim_sha256'] != _digest(claim):
            return True
        from wqb.retrieval_research_planning import read_design_task
        task = read_design_task(directory)
        if outcome['status'] == 'blocked':
            return task['status'] != 'blocked'
        if outcome['status'] != 'sealed':
            return True
        package = _read(_safe(directory, 'package.json'))
        if group['scout_review_version'] == 3:
            from wqb.scout_execution import verified_results
            verified_results(directory.parent, package, claim)
        return (package['claim_sha256'] != _digest(claim) or _digest(package) != outcome['record_sha256']
                or task['status'] != 'completed' or package['task_sha256'] != task['state_sha256'])
    except (OSError, ValueError, TypeError, KeyError):
        return True
