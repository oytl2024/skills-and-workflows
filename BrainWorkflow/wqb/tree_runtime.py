"""Opt-in tree-to-source adapter; existing transport owns POST/recovery/accounting."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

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
    from wqb.research_tree import _digest, _evidence, _comparison, _measurements
    from wqb.experiment_tree import route_pair
    attachment, snapshot = _load(run)
    node, = attachment['tree']['nodes']
    evidence, plans = _evidence(run, attachment, [])
    if sorted(evidence, key=_digest) != sorted(rows, key=_digest) or not plans or any(
            not plan.get('consumption_audit') for plan in plans):
        raise ValueError('incremental Scout initial decision source differs')
    route = route_pair(node, _measurements(evidence))
    comparison = _comparison(node, evidence, route, snapshot)
    decision = dict(tree_digest=attachment['tree_digest'], checked_rows=evidence,
                    routes={node['node_id']: route}, comparisons={node['node_id']: comparison})
    decision_id = _digest(decision)
    saved = json.loads(_safe(run, ORIGINAL_PLANS + '/tree-decision-' + decision_id + '.json').read_text(encoding='utf-8'))
    incumbents = {node['node_id']: comparison['incumbent']}
    retained = [comparison['incumbent']['expression_hash']] if comparison.get('incumbent') else []
    if (saved != dict(decision, decision_id=decision_id) or tree['status'] != 'finished'
            or tree['tree_digest'] != attachment['tree_digest'] or tree['decision_id'] != decision_id
            or tree['routes'] != decision['routes'] or tree['comparisons'] != decision['comparisons']
            or tree['accepted_incumbents'] != incumbents
            or ('retained_expression_hashes' in tree and tree['retained_expression_hashes'] != retained)
            or tree['selected_node_ids'] or tree['waits'] or comparison['outcome'] not in ('accepted', 'rejected')):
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


def verify_adaptive_import(run: Path, *, require_publication=True):
    """Authenticate original and cumulative Scout evidence without live execution authority."""
    run = Path(run).resolve()
    tree = json.loads(_safe(run, 'runtime/tree_execution.json').read_text(encoding='utf-8'))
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
    temporary.replace(target)


def verify_tree_results(run: Path) -> dict:
    """Input: owning run Path. Output: authenticated finished tree; reject a premature/changed Scout publication."""
    run = Path(run).resolve()
    from wqb.research_group import group_for_run
    group = group_for_run(run)
    if group and group.get('scout_review_version') == 4:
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


def scout_feedback(tree: dict, outcome: dict) -> dict:
    """Project one verified terminal comparison as data. Never authorize a model or simulation."""
    from wqb.seed_policy import DEFAULT_SEED_POLICY, REQUIRED_METRICS, _check_names, _research_errors

    base = dict(schema_version=1, tree_digest=tree['tree_digest'], decision_id=tree['decision_id'],
                dispatch_allowed=False)
    if tree['status'] != 'finished' or tree['waits'] or outcome['outcome'] != 'no_signal':
        return dict(base, decision='keep_workflow')
    rows = outcome['rows']
    if not rows or any(_research_errors(row) for row in rows):
        return dict(base, decision='inconclusive')
    if any(row['pending'] or row['hard_pass'] or row['benchmark_label'] != 'weak_discard'
           or row['metrics']['sharpe'] > DEFAULT_SEED_POLICY['sharpe_floor'] for row in rows):
        return dict(base, decision='keep_workflow')
    if set(tree['routes']) != set(tree['comparisons']):
        return dict(base, decision='inconclusive')
    by_identity = {row['expression_hash']: row for row in rows}
    if len(by_identity) != len(rows):
        return dict(base, decision='inconclusive')
    weak = None
    review = None
    for key, route in sorted(tree['routes'].items()):
        pair = tree['comparisons'][key]
        if pair['outcome'] not in ('accepted', 'rejected'):
            return dict(base, decision='inconclusive')
        if route['status'] != 'finished':
            continue
        parent, child = pair['baseline'], pair['measured_child']
        for row in (parent, child):
            measured = by_identity.get(row['expression_hash'])
            if not measured or any(measured.get(k) != row.get(k) for k in (
                    'alpha_id', 'expression', 'settings', 'measurement_period', 'metrics', 'failed', 'pending')):
                return dict(base, decision='inconclusive')
        states = route['arm_states']
        tradeoff = (states == dict(baseline='positive', treatment='no_signal')
                    and pair['policy']['target_metric'] == 'fitness'
                    and pair['metric_changes']['fitness']['delta'] > 0
                    and pair['metric_changes']['sharpe']['delta'] < 0
                    and child['metrics']['returns'] > 0)
        if not tradeoff and states != dict(baseline='no_signal', treatment='no_signal'):
            continue
        item = dict(base, node_id=key, decision='review_tradeoff' if tradeoff else 'weak_pair',
                    target=pair['policy']['target_metric'], reasons=pair['reasons'])
        for arm, row in [('baseline', parent), ('treatment', child)]:
            item[arm] = dict(identity=row['expression_hash'], signal=states[arm],
                expression=row['expression'][:120], truncated=len(row['expression']) > 120,
                metrics={k: row['metrics'][k] for k in REQUIRED_METRICS},
                failed=sorted(_check_names(row['failed'], 'FAIL'))[:4])
        if len(json.dumps(item).encode()) > 2048:
            continue
        if tradeoff:
            review = item
        else:
            weak = item
    return review or weak or dict(base, decision='no_review')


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
            if group and group.get('scout_review_version') == 4:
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
