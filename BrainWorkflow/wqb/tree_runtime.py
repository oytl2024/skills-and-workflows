"""Opt-in tree-to-source adapter; existing transport owns POST/recovery/accounting."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from wqb.atomic_publication import replace_staged_path

from wqb.lockfile import json_lock_transition_guard
from wqb.measurement_window import recover_cached_window
from wqb.research_seed_stage import normalize_measured_row
from wqb.execution_package import SUCCESSOR_ACTIVATION_PATH
from wqb.research_tree import ORIGINAL_PLANS, SUCCESSOR_PLANS, advance_tree, execute_tree_round, _boundary, _load
from wqb.runtime_control import RuntimePaused, _write, read_runtime_control
from wqb.semantic_compilation import _safe
from wqb.source_bridge import _decision_for_source
from wqb.source_run_lock import acquire_source_run_lock, release_source_run_lock
from wqb.stage_outcomes import checked_research_rows, validate_checked_rows


MAXIMUM = 30
CORRECTION_PAIR_SIZE = 2
LOCK_SECONDS = 5.0
LOCK_POLL_SECONDS = .05
ACTION_NAMES = {'rate_limit_wait': 'rate-limit-wait', 'maintenance_blocker': 'maintenance-blocker',
                'complete_in_flight': 'complete-in-flight', 'retry_planned': 'retry-planned'}


def measured_row(row: dict, lane_id: str) -> dict:
    """Input: checked dict/lane str. Output: copy with only identity-verified measured scope/dates."""
    result = normalize_measured_row(row, lane_id)
    settings = result.get('settings', {})
    if result.get('simulation_identity') == result.get('expression_hash'):
        if all(key in settings for key in ('region', 'delay', 'universe')):
            result.setdefault('scope', {key: settings[key] for key in ('region', 'delay', 'universe')})
            if 'instrumentType' in settings:
                result['scope'].setdefault('instrument_type', settings['instrumentType'])
        if isinstance(result.get('test_period'), dict):
            result.setdefault('measurement_period', deepcopy(result['test_period']))
    return result


def _sources(run: Path, *, require_all: bool = False, successor: bool = False) -> list[tuple[Path, dict]]:
    """Input: owning run Path. Output: exact consumed-plan source matches; ambiguity blocks replay."""
    plans = {}
    directory = _safe(run, SUCCESSOR_PLANS if successor else ORIGINAL_PLANS)
    if directory.exists():
        for path in directory.glob('tree-plan-*.json'):
            if path.name.endswith('.experiments.json'):
                continue
            plan = json.loads(path.read_text(encoding='utf-8'))
            if plan.get('consumption_audit'):
                plans[str(path.resolve())] = plan
    matched, seen = [], set()
    for source in run.parent.iterdir():
        if source == run or not source.is_dir() or source.is_symlink() or source.is_junction():
            continue
        meta = source / 'run_meta.jsonl'
        if not meta.is_file() or meta.is_symlink():
            continue
        rows = [json.loads(line) for line in meta.read_text(encoding='utf-8').splitlines() if line.strip()]
        refs = {row.get('ai_plan_receipt') for row in rows if isinstance(row, dict)}
        for ref in refs & plans.keys():
            if ref in seen:
                raise ValueError('multiple source runs claim the same consumed tree plan')
            plan = plans[ref]
            if not all(row.get('research_round_id') == plan['plan_id'] for row in rows
                       if row.get('ai_plan_receipt') == ref):
                raise ValueError('source round differs from frozen tree plan')
            seen.add(ref)
            matched.append((source, plan))
    if require_all and seen != plans.keys():
        raise ValueError('unmatched consumed tree plan requires source reconciliation')
    return matched


def _collect(run: Path, sources: list[tuple[Path, dict]]) -> list[dict]:
    """Input: owning run/exact source matches. Output: measured rows retaining conflicting evidence."""
    rows = []
    for source, plan in sources:
        raw = checked_research_rows(source)
        path = source / 'all_alphas.jsonl'
        if path.exists() and path.stat().st_size and not raw:
            raise ValueError('source checked evidence is invalid')
        for row in raw:
            if row['expression_hash'] not in plan['reserved_simulation_identities']:
                raise ValueError('source result was not reserved by its tree plan')
            measured = measured_row(recover_cached_window(run, row), run.name)
            if row.get('experiment_arms'):
                candidates = [candidate for candidate in plan['config_patch']['scheduled_hypotheses']
                    if candidate['bound_expression'] == row.get('expression')
                    and candidate['settings'] == row.get('settings')]
                if not candidates:
                    raise ValueError('paired source expression/settings differs from its tree plan')
                # Paired record lineage needs the frozen planning scope, including
                # its source cutoff. Actual measured dates remain in test_period.
                measured.setdefault('scope', deepcopy(candidates[0]['scope']))
                if 'scope' not in row:
                    measured['scope'] = deepcopy(candidates[0]['scope'])
            rows.append(measured)
    return rows


def _canonical_rows(rows):
    unique = {json.dumps(row, sort_keys=True, allow_nan=False): row for row in rows}
    return ''.join(json.dumps(unique[key], sort_keys=True, allow_nan=False) + '\n' for key in sorted(unique))


def _source_evidence(sources):
    return [dict(path=str(source / 'all_alphas.jsonl'),
        sha256=hashlib.sha256((source / 'all_alphas.jsonl').read_bytes()).hexdigest(), plan_id=plan['plan_id'])
        for source, plan in sources if (source / 'all_alphas.jsonl').is_file()]


def _digest_text(data):
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def _adaptive_import(run, tree, sources, rows):
    """Read-only reconstruction from exact initial decisions and finished round receipts."""
    from wqb.scout_rounds import _finished_view, _finish_path
    from wqb.research_tree import _digest, _evidence, _comparison, _measurements, completed_scout_pair
    from wqb.experiment_tree import route_pair
    attachment, snapshot = _load(run)
    from wqb.scout_implementation import current_nodes
    nodes=current_nodes(attachment['tree'])
    evidence, plans = _evidence(run, attachment, [])
    if sorted(evidence, key=_digest) != sorted(rows, key=_digest) or not plans or any(
            not plan.get('consumption_audit') for plan in plans):
        raise ValueError('incremental Scout initial decision source differs')
    routes={n['node_id']:route_pair(n,_measurements(evidence)) for n in nodes}
    comparisons={n['node_id']:_comparison(n,evidence,routes[n['node_id']],snapshot) for n in nodes}
    decision = dict(tree_digest=attachment['tree_digest'],checked_rows=evidence,routes=routes,comparisons=comparisons)
    decision_id = _digest(decision)
    saved = json.loads(_safe(run, ORIGINAL_PLANS + '/tree-decision-' + decision_id + '.json').read_text(encoding='utf-8'))
    incumbents={k:c['incumbent'] for k,c in comparisons.items() if c.get('incumbent') is not None}
    retained=sorted({r['expression_hash'] for r in incumbents.values()})
    if (saved != dict(decision, decision_id=decision_id) or tree['status'] != 'finished'
            or tree['tree_digest'] != attachment['tree_digest'] or tree['decision_id'] != decision_id
            or tree['routes'] != decision['routes'] or tree['comparisons'] != decision['comparisons']
            or tree['accepted_incumbents'] != incumbents
            or ('retained_expression_hashes' in tree and tree['retained_expression_hashes'] != retained)
            or tree['selected_node_ids'] or tree['waits'] or not all(completed_scout_pair(n,routes[n['node_id']],comparisons[n['node_id']]) for n in nodes)):
        raise ValueError('incremental Scout initial tree decision changed')
    view = _finished_view(run, readonly=True)
    data = _canonical_rows(view['rows'])
    if len(view['rows']) != len(validate_checked_rows(view['rows'])):
        raise ValueError('incremental Scout cumulative identities conflict')
    receipt = dict(mode='preplanned_tree', target_run_id=run.name, tree_digest=tree['tree_digest'],
        decision_id=tree['decision_id'], source_evidence=_source_evidence(sources),
        adaptive_scout=dict(finish_sha256=hashlib.sha256(_finish_path(run).read_bytes()).hexdigest(),
            initial_sha256=_digest_text(_canonical_rows(rows)), incumbent_identity=view['incumbent']['expression_hash']),
        imported_artifacts=[dict(name='all_alphas.jsonl', sha256=_digest_text(data))])
    return receipt, data, view


def _probe_projection(run):
    """Authenticated alternative initial evidence; no invented baseline pair."""
    from wqb.probe_runtime import read_measured_probe
    from wqb.scout_rounds import _finished_view,_finish_path
    from wqb.research_group import _digest
    proof=read_measured_probe(run)
    if proof['result']['status']=='no_promising_signal':
        rounds=_safe(run,'scout_rounds')
        if rounds.exists() and any(rounds.iterdir()):
            raise ValueError('probe no-anchor outcome has unexpected economic rounds')
        view=dict(status='finished',rows=proof['rows'],incumbent=None,rounds=[],
                  stop_reason='probe_no_anchor',origin='deterministic_probe',forks_completed=0)
        finish_sha=None
    else:
        view=_finished_view(run,readonly=True)
        finish_sha=hashlib.sha256(_finish_path(run).read_bytes()).hexdigest()
    rows=view['rows']
    if (view.get('origin')!='deterministic_probe'
            or view.get('forks_completed')!=len(view['rounds'])
            or len(rows)!=len(validate_checked_rows(rows))
            or rows[:len(proof['rows'])]!=proof['rows']):
        raise ValueError('probe Scout cumulative evidence changed')
    incumbent=view['incumbent']['expression_hash'] if view['incumbent'] is not None else None
    initial_sha=_digest_text(_canonical_rows(proof['rows']))
    context=dict(origin='deterministic_probe',preparation_sha256=proof['preparation_sha256'],
        source_evidence=proof['evidence'],initial_sha256=initial_sha,rounds=view['rounds'])
    tree_digest=_digest(context)
    tree=dict(run_id=run.name,status='finished',origin='deterministic_probe',tree_digest=tree_digest,
              probe_preparation_sha256=proof['preparation_sha256'],decision_id=_digest(view),
              retained_expression_hashes=[incumbent] if incumbent is not None else [],
              forks_completed=view['forks_completed'],stop_reason=view['stop_reason'])
    for key in ('unscorable_count','technical_rejected_count'):
        if key in proof['result']:tree[key]=proof['result'][key]
    data=_canonical_rows(rows)
    receipt=dict(mode='preplanned_tree',origin='deterministic_probe',target_run_id=run.name,
        tree_digest=tree_digest,decision_id=tree['decision_id'],source_evidence=proof['evidence'],
        adaptive_scout=dict(finish_sha256=finish_sha,probe_result_sha256=_digest(proof['result']),
                            initial_sha256=initial_sha,incumbent_identity=incumbent),
        imported_artifacts=[dict(name='all_alphas.jsonl',sha256=_digest_text(data))])
    return tree,receipt,data,view


def publish_probe_scout(run,now):
    """Publish the real checked source and subsequent economic rounds once."""
    run=Path(run).absolute()
    tree,receipt,data,view=_probe_projection(run)
    path=_safe(run,'runtime/tree_execution.json')
    imported=_safe(run,'stages/scout_seed/scout_seed_import.json')
    target=_safe(run,'all_alphas.jsonl')
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8'))!=tree:
            raise ValueError('probe execution projection changed')
    else:
        _write(path,tree)
    if imported.exists():
        saved=json.loads(imported.read_text(encoding='utf-8'))
        if {k:v for k,v in saved.items() if k!='imported_at'}!=receipt:
            raise ValueError('probe Scout import changed')
        if target.exists():
            from wqb.pending_check_recovery import verify_adaptive_check_recovery
            verify_adaptive_check_recovery(run,view['rows'])
            return tree
    else:
        if target.exists():raise ValueError('probe cannot overwrite existing research')
        _write(imported,dict(receipt,imported_at=now))
    if target.exists():raise ValueError('probe publication conflict')
    temporary=target.with_suffix('.jsonl.tmp')
    temporary.write_bytes(data.encode('utf-8'))
    replace_staged_path(temporary,target)
    return tree


def verify_adaptive_import(run: Path, *, require_publication=True):
    """Authenticate original and cumulative Scout evidence without live execution authority."""
    run = Path(run).resolve()
    tree = json.loads(_safe(run, 'runtime/tree_execution.json').read_text(encoding='utf-8'))
    if tree.get('origin')=='deterministic_probe':
        expected,receipt,data,view=_probe_projection(run)
        if tree!=expected:raise ValueError('probe Scout execution projection changed')
    else:
        sources = _sources(run, require_all=True)
        receipt, data, view = _adaptive_import(run, tree, sources, _collect(run, sources))
    saved = json.loads(_safe(run, 'stages/scout_seed/scout_seed_import.json').read_text(encoding='utf-8'))
    if {k:v for k,v in saved.items() if k != 'imported_at'} != receipt:
        raise ValueError('incremental Scout import receipt changed')
    if require_publication:
        from wqb.pending_check_recovery import verify_adaptive_check_recovery
        verify_adaptive_check_recovery(run,view['rows'])
    return tree, view


def _publish(run: Path, tree: dict, rows: list[dict], sources: list[tuple[Path, dict]], now: str,
             *, adaptive=False) -> None:
    """Seal cumulative Scout evidence once; recover only an identical prepared publication."""
    if tree['status'] != 'finished' or not rows or not validate_checked_rows(rows):
        raise ValueError('only finished trees with checked evidence can enter Seed')
    if adaptive:
        receipt, data, view = _adaptive_import(run, tree, sources, rows)
        receipt['imported_at'] = now
    else:
        data = _canonical_rows(rows)
        receipt = dict(mode='preplanned_tree', target_run_id=run.name, tree_digest=tree['tree_digest'],
            decision_id=tree['decision_id'], source_evidence=_source_evidence(sources),
            imported_artifacts=[dict(name='all_alphas.jsonl', sha256=_digest_text(data))], imported_at=now)
    target = _safe(run, 'all_alphas.jsonl')
    path = _safe(run, 'stages/scout_seed/scout_seed_import.json')
    if path.exists():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if (any(saved.get(key) != receipt[key] for key in receipt if key != 'imported_at')
                or (adaptive and set(saved) != set(receipt))):
            raise ValueError('tree result publication conflicts with existing import')
        if adaptive:
            from wqb.pending_check_recovery import CHECK_RECOVERY_RECEIPT, verify_adaptive_check_recovery
            if target.exists():
                verify_adaptive_check_recovery(run,view['rows'])
                return
            if _safe(run,CHECK_RECOVERY_RECEIPT).exists():
                raise ValueError('adaptive recovered publication missing; cannot overwrite with original')
    elif target.exists():
        raise ValueError('tree cannot overwrite pre-existing research')
    if not adaptive or not path.exists():
        _write(path, receipt)
    if target.exists() and target.read_text(encoding='utf-8') != data:
        raise ValueError('published tree measurements changed')
    temporary = target.with_suffix('.jsonl.tmp')
    temporary.write_bytes(data.encode('utf-8'))
    replace_staged_path(temporary, target)


def verify_tree_results(run: Path) -> dict:
    """Input: owning run Path. Output: authenticated finished tree; reject a premature/changed Scout publication."""
    run = Path(run).resolve()
    from wqb.research_group import group_for_run
    group = group_for_run(run)
    if group and group.get('scout_fork_limit') is not None:
        tree, view = verify_adaptive_import(run)
        return dict(tree, adaptive_scout=view)
    receipt = json.loads(_safe(run, 'stages/scout_seed/scout_seed_import.json').read_text(encoding='utf-8'))
    tree = advance_tree(run, [], 0, successor=_safe(run, SUCCESSOR_ACTIVATION_PATH).exists())
    if (tree['status'] != 'finished' or receipt.get('mode') != 'preplanned_tree'
            or receipt.get('target_run_id') != run.name or receipt.get('tree_digest') != tree['tree_digest']
            or receipt.get('decision_id') != tree['decision_id']):
        raise ValueError('Scout publication is not the completed authenticated tree')
    for evidence in receipt['source_evidence']:
        path = Path(evidence['path'])
        if path.parent.parent != run.parent or path.name != 'all_alphas.jsonl' or path.is_symlink():
            raise ValueError('tree measurement source outside source runs')
        if hashlib.sha256(path.read_bytes()).hexdigest() != evidence['sha256']:
            raise ValueError('original tree measurement evidence changed')
    imported = next(row for row in receipt['imported_artifacts'] if row['name'] == 'all_alphas.jsonl')
    if hashlib.sha256(_safe(run, 'all_alphas.jsonl').read_bytes()).hexdigest() != imported['sha256']:
        raise ValueError('tree measurement publication changed')
    return tree


def _correction_inputs(plan: dict, rejections: dict) -> list[dict]:
    """Input: verified plan/rejection map. Output: exact frozen experiments for correction."""
    from wqb.cli import simulation_identity_hash

    reserved = set(plan['reserved_simulation_identities'])
    if len(rejections) > MAXIMUM or not rejections.keys() <= reserved:
        raise ValueError('platform rejection outside consumed plan')
    candidates = {}
    for row in plan['config_patch']['scheduled_hypotheses']:
        expression, settings = row['bound_expression'], row['settings']
        identity = simulation_identity_hash(expression, settings)
        candidates[identity] = {'expression': expression, 'settings': deepcopy(settings)}
    result = []
    for identity, category in sorted(rejections.items()):
        if category not in ('expression', 'settings', 'scope') or identity not in candidates:
            raise ValueError('invalid platform correction identity or category')
        result.append(dict(simulation_identity=identity, category=category, **candidates[identity]))
    return result


def _terminal_correction_candidates(attachment: dict, tree: dict, feedback: list[dict]) -> list[dict]:
    """Input: authenticated tree/routes/source feedback. Output: unresolved same-scope correction inputs."""
    terminal_ids = set()
    for node in attachment['tree']['nodes']:
        route = tree['routes'].get(node['node_id'], {})
        if route.get('status') != 'platform_rejected':
            continue
        for arm, state in route['arm_states'].items():
            if state != 'platform_rejected':
                continue
            if arm.startswith('reverse:'):
                terminal_ids.add(node['reverse'][arm.split(':', 1)[1]]['simulation_identity'])
            else:
                terminal_ids.add(node['expected'][arm]['simulation_identity'])
    candidates = {item['simulation_identity']: item for source in feedback for item in source['correction_inputs']
                  if item['simulation_identity'] in terminal_ids and item['category'] in ('expression', 'settings')}
    return [candidates[identity] for identity in sorted(candidates)]


def _claim_correction(run: Path, brief: dict, planner) -> dict:
    """Input: owning run, verified brief, planner under tree guard. Output: one durable draft or unknown receipt."""
    path = _safe(run, 'runtime/tree_correction_attempt.json')
    _boundary(run)
    if path.exists():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if saved.get('brief') != brief:
            return dict(status='correction_already_claimed')
        return dict(saved, status='outcome_unknown') if saved.get('status') == 'started' else saved
    receipt = dict(status='started', brief=brief)
    _write(path, receipt)
    _boundary(run)
    try:
        draft = planner(deepcopy(brief))
        if not isinstance(draft, dict):
            raise ValueError('correction draft must be an object')
        json.dumps(draft, allow_nan=False)
    except RuntimePaused:
        raise
    except Exception:
        receipt.update(status='outcome_unknown')
    else:
        receipt.update(status='draft_recorded', draft=draft)
    _write(path, receipt)
    _boundary(run)
    return receipt


def _daily_pair_wait(run: Path, tree: dict, now: str, needed: int) -> dict:
    """Input: lane/tree/time/required count. Output: existing daily budget wait and its durable receipt."""
    from wqb.daily_simulation_budget import read_daily_budget
    budget = read_daily_budget(run, now)
    if budget.get('task_remaining', needed) < needed:
        return dict(next_action='task-simulation-budget-exhausted', tree=tree,
                    daily_simulation_budget=budget, required_pair_count=needed)
    _write(_safe(run, 'runtime/tree_budget_wait.json'), dict(run_id=run.name,
        tree_digest=tree['tree_digest'], required_pair_count=needed, daily_simulation_budget=budget))
    return dict(next_action='daily-budget-wait', tree=tree, daily_simulation_budget=budget,
                required_pair_count=needed)


def _continue_probe_scout(run,config,now,enable_live_api):
    """Drive the descriptive phase before the existing economic Scout."""
    if not enable_live_api:
        return dict(next_action='enable-live-api-required')
    from wqb.probe_runtime import execute_probe_step
    from wqb.scout_rounds import advance_incremental
    result=execute_probe_step(run,config)
    state=result['status']
    if state in ('checked_batch','awaiting_recovery'):
        return dict(next_action='workflow-auto-continue',probe=result)
    if state=='budget_exhausted':
        from wqb.daily_simulation_budget import read_daily_budget
        budget=read_daily_budget(run)
        if not budget['remaining']:
            return dict(next_action='daily-budget-wait',daily_simulation_budget=budget,probe=result)
        return dict(next_action='task-simulation-budget-exhausted',probe=result)
    if state=='no_promising_signal':
        # No economic tree or incumbent is fabricated. Finish this descriptive
        # phase and allow the ordinary continuation controller to use the
        # original remaining budget for a fresh theory-first root.
        tree=publish_probe_scout(run,now)
        return dict(next_action='workflow-auto-continue',tree=tree,tree_complete=True,probe=result)
    if state!='anchor_selected':
        return dict(next_action='maintenance-blocker',probe=result)
    adaptive=advance_incremental(run)
    if adaptive['status']=='finished':
        tree=publish_probe_scout(run,now)
        return dict(next_action='workflow-auto-continue',tree=tree,tree_complete=True,
                    adaptive_scout=adaptive,probe=result)
    return dict(next_action='workflow-auto-continue' if adaptive['status']=='checked' else 'maintenance-blocker',
                adaptive_scout=adaptive,probe=result)


def continue_tree(run: Path, config: dict, now: str, *, enable_live_api: bool = False,
                  source_batch_runner=None, complete_in_flight_runner=None, retry_planned_runner=None,
                  correction_planner=None) -> dict:
    """Input: owning Path/config/time, authority bool/existing runners. Output: next-action/tree dict.

    Durable handoff precedes source execution. Unmatched or ambiguous handoffs
    require reconciliation, never a blind repeat. A correction planner must be injected by the owner.
    """
    run = Path(run).resolve()
    with json_lock_transition_guard(_safe(run, 'runtime/tree_driver_guard'), LOCK_SECONDS,
                                    LOCK_POLL_SECONDS, 'tree driver busy'):
        try:
            _boundary(run)
        except RuntimePaused as error:
            return dict(next_action='runtime-paused', message=str(error))
        manifest_path=_safe(run,'run_manifest.json')
        if manifest_path.exists() and 'probe_preparation_sha256' in json.loads(
                manifest_path.read_text(encoding='utf-8')).get('start_snapshot',{}):
            return _continue_probe_scout(run,config,now,enable_live_api)
        successor = _safe(run, SUCCESSOR_ACTIVATION_PATH).exists()
        attachment, snapshot = _load(run, successor=successor)
        sources = _sources(run, successor=successor)
        _collect(run, sources)
        platform_feedback = []
        # Reconcile an existing source before funding further branches; a single
        # early candidate never means the entire pair/batch has completed.
        for source, plan in sources:
            decision = _decision_for_source(source, now, require_complete_batch=True)
            if decision is None or decision.action in {'import_existing', 'import_research_outcome'}:
                continue
            if decision.action == 'platform_validation_rejected':
                from wqb.research_tree import _verify_plan
                _verify_plan(run, attachment, plan, successor=successor)
                inputs = _correction_inputs(plan, decision.metadata['rejections'])
                platform_feedback.append({**decision.to_dict(), 'correction_inputs': inputs})
                continue
            action = decision.action
            if action in {'rate_limit_wait', 'maintenance_blocker'}:
                return dict(next_action=ACTION_NAMES[action], source_bridge=decision.to_dict())
            checks_only = (decision.metadata or {}).get('pending_check_recovery') is True
            runner = complete_in_flight_runner if action == 'complete_in_flight' else retry_planned_runner
            if not enable_live_api:
                return dict(next_action='enable-live-api-required')
            if runner is None and not checks_only:
                return dict(next_action='maintenance-blocker', message='Tree source recovery runner missing')
            lock_action = ACTION_NAMES[action]
            lock = acquire_source_run_lock(str(source), lock_action, now)
            if lock.get('status') != 'acquired':
                return dict(next_action='source-lock-wait')
            try:
                _boundary(run)
                if checks_only:
                    from wqb.discovery_runtime import DiscoveryRuntimeExecutor
                    from wqb.repair_runtime import RepairRateLimited, RepairRecoveryPending
                    try:
                        output = DiscoveryRuntimeExecutor(config).recover_checks(source)
                    except RepairRateLimited:
                        output = None
                    except RepairRecoveryPending as error:
                        return dict(next_action='maintenance-blocker', message=str(error),
                                    source_bridge=decision.to_dict())
                    _boundary(run)
                    pending = _decision_for_source(source, now, require_complete_batch=True)
                    if pending is not None and pending.action in {'rate_limit_wait', 'maintenance_blocker'}:
                        return dict(next_action=ACTION_NAMES[pending.action], source_bridge=pending.to_dict())
                else:
                    output = runner(str(source))
                _boundary(run)
            except RuntimePaused as error:
                return dict(next_action='runtime-paused', message=str(error))
            finally:
                release_source_run_lock(str(source), lock_action, now, owner_id=str(lock.get('owner_id', '')))
            return dict(next_action='workflow-auto-continue', source_recovery=output)
        # Check recovery may replace pending observations. Only terminal source
        # batches enter immutable tree decisions, never their intermediate checks.
        rows = _collect(run, sources)
        rejected = [{'status': 'platform_rejected', 'platform_validation': item['category'],
                     'expression_hash': item['simulation_identity']}
                    for source in platform_feedback for item in source['correction_inputs']]
        if any(row['platform_validation'] == 'scope' for row in rejected):
            return dict(next_action='platform-validation-rejected', platform_feedback=platform_feedback)
        tree = advance_tree(run, rows + rejected, MAXIMUM, successor=successor)
        if tree['status'] == 'stopped':
            return dict(next_action='runtime-paused', tree=tree)
        if tree['status'] == 'finished':
            if not rows and platform_feedback:
                return dict(next_action='platform-validation-rejected', platform_feedback=platform_feedback, tree=tree)
            _boundary(run)
            from wqb.research_group import group_for_run
            group = group_for_run(run)
            if group and group.get('scout_fork_limit') is not None:
                if not enable_live_api:
                    return dict(next_action='enable-live-api-required',tree=tree)
                from wqb.scout_rounds import advance_incremental
                try:
                    adaptive = advance_incremental(run)
                except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
                    adaptive = dict(status='unresolved',error_type=type(error).__name__)
                if adaptive['status'] == 'finished':
                    _boundary(run)
                    try:
                        _publish(run, tree, rows, sources, now, adaptive=True)
                    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as error:
                        return dict(next_action='maintenance-blocker', tree=tree,
                                    adaptive_scout=dict(status='unresolved', error_type=type(error).__name__))
                    return dict(next_action='workflow-auto-continue', tree=tree, tree_complete=True, adaptive_scout=adaptive)
                return dict(next_action='workflow-auto-continue' if adaptive['status']=='checked' else 'maintenance-blocker',
                            tree=tree,adaptive_scout=adaptive)
            _publish(run, tree, rows, sources, now)
            return dict(next_action='workflow-auto-continue', tree=tree, tree_complete=True)
        if tree['status'] != 'ready':
            if tree['status'] == 'budget_wait' and read_runtime_control(run).get('simulation_budget_mode') == 'daily':
                needed = min((wait['required_count'] for wait in tree['waits']
                              if wait.get('code') == 'insufficient_pair_budget'), default=2)
                return _daily_pair_wait(run, tree, now, needed)
            if tree['status'] == 'platform_rejected' and platform_feedback:
                candidates = _terminal_correction_candidates(attachment, tree, platform_feedback)
                result = dict(next_action='platform-validation-rejected', platform_feedback=platform_feedback,
                              tree=tree, correction_candidates=candidates)
                grant = snapshot.get('platform_correction_model_attempts')
                if candidates and enable_live_api and correction_planner is not None and type(grant) is int and grant == 1:
                    brief = dict(tree_digest=tree['tree_digest'], decision_id=tree['decision_id'],
                                 scope=attachment['tree']['scope'], candidates=candidates)
                    try:
                        from wqb.research_planning import hypothesis_authorized_maximum
                        if (not _safe(run, 'runtime/tree_correction_attempt.json').exists()
                                and hypothesis_authorized_maximum(run, CORRECTION_PAIR_SIZE) < CORRECTION_PAIR_SIZE):
                            if read_runtime_control(run).get('simulation_budget_mode') == 'daily':
                                return _daily_pair_wait(run, tree, now, CORRECTION_PAIR_SIZE)
                            return dict(result, correction_attempt={'status': 'insufficient_pair_budget'})
                        result['correction_attempt'] = _claim_correction(run, brief, correction_planner)
                        attempt = result['correction_attempt']
                        if attempt['status'] == 'draft_recorded' and attempt['draft'].get('status') == 'completed':
                            from wqb.execution_package import (stage_successor_execution_package,
                                activate_successor_execution_package)
                            stage_successor_execution_package(run, brief, attempt['draft'])
                            result['correction_activation'] = activate_successor_execution_package(run, now)
                            result['next_action'] = 'workflow-auto-continue'
                    except RuntimePaused as error:
                        return dict(next_action='runtime-paused', message=str(error), tree=tree)
                return result
            return dict(next_action='maintenance-blocker', tree=tree,
                        message='Tree evidence or original finite source authority requires reconciliation')
        if not enable_live_api:
            return dict(next_action='enable-live-api-required', tree=tree)
        if source_batch_runner is None:
            return dict(next_action='maintenance-blocker', tree=tree, message='Tree source executor missing')
        def execute(patch: dict, metadata: dict) -> dict:
            """Input: authenticated patch/metadata. Output: existing executor result, without replanning."""
            source_config = dict(config, **patch, active_workflow_run_dir=str(run), run_root=str(run.parent),
                                 allow_live_source_fallback=False)
            controls = patch['scheduled_hypotheses'][0]['settings']
            for local, platform in (('instrument_type', 'instrumentType'), ('region', 'region'),
                    ('universe', 'universe'), ('delay', 'delay'), ('decay', 'decay'),
                    ('neutralization', 'neutralization'), ('truncation', 'truncation'),
                    ('pasteurization', 'pasteurization'), ('unit_handling', 'unitHandling'),
                    ('nan_handling', 'nanHandling'), ('language', 'language')):
                source_config[local] = controls[platform]
            return source_batch_runner(source_config, metadata)
        executed = execute_tree_round(run, execute, rows + rejected, MAXIMUM, successor=successor)
        return dict(next_action='workflow-auto-continue', tree=executed)
