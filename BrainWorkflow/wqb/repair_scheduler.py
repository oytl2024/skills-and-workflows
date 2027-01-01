"""Cooperative, identity-keyed Repair scheduling under one existing run worker lock."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from wqb.runtime_control import _write, check_submission_allowed, RuntimePaused, DailyBudgetExhausted
from wqb.repair_runtime import RepairPlatformRejected, RepairProgressPending, RepairRateLimited, RepairResultUnknown, RepairWindowUnscorable
from wqb.repair_unknown import quarantine_source, record_unknown, local_completion_source, submitted_progress_source, COMPLETED_CHECK_CONTRACT_FAILURES, window_conflict_source, window_conflict_trace
from wqb.repair_trace import compare_repair_experiment
from wqb.repair_identity import verified_platform_alias, matching_simulation_rows, identity_hash_scheme


REPAIR_STALL_NOTICE_SECONDS = 1800



def task_budget_closure(root: Path):
    """Prove the immutable lifetime task cap is spent, not merely today's cap or a peer reserve."""
    from wqb.runtime_control import _read
    from wqb.research_group import group_for_run
    from wqb.daily_simulation_budget import read_daily_budget
    root=Path(root)
    if _read(root/'runtime_control.json').get('simulation_budget_mode')!='daily':
        return None
    group=group_for_run(root)
    if group is None or group.get('scout_fork_limit') is None:
        return None
    budget=read_daily_budget(root)
    cap=group['task_simulation_cap']
    if budget.get('task_limit')!=cap or budget.get('task_used')!=cap or budget.get('task_remaining')!=0:
        return None
    return dict(group_id=group['group_id'],group_manifest_sha256=group['manifest_sha256'],
                task_limit=cap,task_used=cap,task_remaining=0)


def _exhaustion_trace(parent: dict, plan: dict, attempts: list) -> dict:
    """Input: incumbent/empty plan/prior attempts. Output: factual finite-search termination trace dict."""
    planner_reason = plan.get('stop_reason', 'search_space_exhausted')
    children = [attempt for attempt in attempts if attempt.get('children')]
    measured = [attempt for attempt in children
                if attempt.get('experiment_trace', {}).get('outcome') in {'accepted', 'rejected'}]
    reason = planner_reason
    if children and planner_reason in {'search_space_exhausted', 'no_novel_candidates'}:
        improved = any(attempt.get('experiment_trace', {}).get('outcome') == 'accepted' for attempt in measured)
        reason = ('search_space_exhausted_after_improvement' if improved else
                  'tested_without_improvement' if len(measured) == len(children) else 'inconclusive_search_exhaustion')
    return dict(schema_version=1, baseline=parent, decision=plan.get('decision', {}),
        outcome='inconclusive', stop_reason=reason, planner_stop_reason=planner_reason,
        reason='Finite rule search stopped: ' + reason + '; no claim about economic causality.',
        tested_candidates=sum(len(attempt['children']) for attempt in measured),
        skipped=plan.get('skipped', []), metric_changes={}, submission_qualified=False)


def _root_parent_key(attempt: dict) -> list:
    """Input: attempt dict. Output: logical root identity list; old attempts retain original keys."""
    return attempt.get('root_parent_key', [attempt['parent_alpha_id'], attempt['parent_expression_hash']])


def _compare_attempt(parent: dict, child: dict, plan: dict, root: Path | None = None) -> dict:
    """Input: measured parent/child/plan dicts. Output: versioned comparison without changing evidence."""
    if plan.get('planner_kind') != 'deterministic':
        return compare_repair_experiment(parent, child, plan.get('decision', {}))
    from wqb.seed_policy import compare_versions
    decision = plan['decision']
    policy = {key: decision[key] for key in ('target_metric', 'target_direction', 'edit', 'value')}
    policy['turnover_max'] = .40
    if decision['edit'] == 'transform':
        from wqb.repair_search import verify_persisted_search
        if root is None:
            raise ValueError('transform comparison requires owning run')
        verify_persisted_search(root, plan)
        evidence = json.loads(Path(plan['receipt_path']).with_suffix('.input.json').read_text(encoding='utf-8'))
        return compare_versions(parent, child, policy,
                                frozen_search={key: evidence[key] for key in ('policy', 'history','excluded_identities') if key in evidence})
    return compare_versions(parent, child, policy)


def _frontier_state(root,initial,attempts):
    from wqb.repair_frontier import replay,qualification_enabled
    from wqb.repair_policy import verify_consumed_plan
    def verify(plan,parent,history):
        verify_consumed_plan(root,plan)
        evidence=json.loads(Path(plan['receipt_path']).with_suffix('.input.json').read_text(encoding='utf-8'))
        if evidence['parent']!=parent or evidence['history']!=history:
            raise ValueError('Repair frontier input history changed')
    def verify_unscorable(attempt,parent):
        conflict=window_conflict_source(root,attempt)
        return conflict is not None and attempt.get('experiment_trace')==window_conflict_trace(parent,conflict[1])
    from wqb.repair_unknown import deferred_progress_proof
    return replay(initial,attempts,verify,lambda parent,child,plan:_compare_attempt(parent,child,plan,root),
                  verify_unscorable=verify_unscorable,qualification=qualification_enabled(root),
                  verify_deferred=lambda attempt,parent:deferred_progress_proof(root,attempt) is not None
                      and (attempt.get('phase')!='result_unknown' or quarantine_source(root,attempt) is not None))


def _frontier_settlement(receipt,attempt):
    if 'deferred_progress' not in attempt and attempt.get('async_dispatch') is not True:return
    if 'frontier_settlement' in attempt:raise ValueError('deferred Repair arm already settled')
    siblings=[a for a in receipt['attempts'] if _root_parent_key(a)==_root_parent_key(attempt)]
    attempt['frontier_settlement']=dict(after_dispatches=len(siblings),
        order=1+sum('frontier_settlement' in a for a in siblings))


def _new_async_budget(root,reserved,maximum):
    from wqb.runtime_control import _read,DAILY_RECONCILE_ENV
    import os
    if reserved>=maximum or os.environ.get(DAILY_RECONCILE_ENV)=='1':return False
    path=root/'runtime_control.json'
    if path.is_file() and _read(path).get('simulation_budget_mode')=='daily':
        from wqb.daily_simulation_budget import read_daily_budget
        daily=read_daily_budget(root)
        return daily.get('remaining',0)>0 and daily.get('task_lane_remaining',daily.get('task_remaining',maximum-reserved))>0
    return True


def _maybe_defer_single_arm(root,attempts,parent_count,reserved,maximum):
    """At most one deferred accepted arm in a single-lane/root stage.

    Other roots already have cooperative scheduling; do not increase their
    existing account concurrency. The extra slot is bounded by existing caps.
    """
    from wqb.repair_unknown import deferred_progress_proof
    from wqb.research_group import group_for_run
    if parent_count!=1 or not _new_async_budget(root,reserved,maximum):return False
    unresolved=[a for a in attempts if a.get('phase') not in {'checked','unscorable'}]
    if len(unresolved)!=1 or 'deferred_progress' in unresolved[0] or unresolved[0].get('phase')!='waiting':return False
    group=group_for_run(root)
    if not group or len(group.get('lanes',[]))!=1:return False
    proof=deferred_progress_proof(root,unresolved[0])
    if proof is None:return False
    unresolved[0]['deferred_progress']=proof
    return True


def _accepted_parent(root: Path, initial: dict, attempts: list) -> dict:
    """Input: run Path, root measured row and attempts list. Output: recomputed accepted incumbent row."""
    from wqb.repair_policy import verify_consumed_plan
    current = initial
    for attempt in attempts:
        plan = attempt.get('plan', {})
        if plan.get('planner_kind') != 'deterministic' or attempt.get('phase') != 'checked':
            continue
        verify_consumed_plan(root, plan)
        children = attempt.get('children', [])
        if not children:
            continue
        if (len(children) != 1 or attempt['parent_alpha_id'] != current['alpha_id']
                or attempt['parent_expression_hash'] != current['expression_hash']):
            raise ValueError('deterministic Repair incumbent lineage changed')
        if _compare_attempt(current, children[0], plan, root).get('outcome') == 'accepted':
            current = children[0]
    return current


def _diagnostic_history(root, initial, attempts):
    """Return task-local measured rule outcomes; never infer success from a route."""
    from copy import deepcopy
    from wqb.repair_policy import verify_consumed_plan
    current=initial;history=[]
    for attempt in attempts:
        children=attempt.get('children',[])
        plan=attempt.get('plan',{})
        rule=plan.get('decision',{}).get('diagnostic_rule_id')
        checked=attempt.get('phase')=='checked' and plan.get('planner_kind')=='deterministic'
        if checked and children:
            verify_consumed_plan(root,plan)
            if (len(children)!=1 or attempt['parent_alpha_id']!=current['alpha_id']
                    or attempt['parent_expression_hash']!=current['expression_hash']):
                raise ValueError('Repair diagnostic lineage changed')
            comparison=_compare_attempt(current,children[0],plan,root)
            measured=deepcopy(children[0])
            if rule and comparison.get('outcome') in ('accepted','rejected'):
                measured['repair_feedback']=dict(diagnostic_rule_id=rule,accepted=comparison['outcome']=='accepted')
            history.append(measured)
            if comparison.get('outcome')=='accepted':current=children[0]
        else:
            history.extend(deepcopy(children))
    return history


def _record_alias(receipt: dict, saved: dict, child: dict) -> None:
    """Input: mutable scheduler receipt and checked rows. Output: None. Preserve both exact lineage/evidence hashes without duplicate publication."""
    alias = {'alpha_id': child['alpha_id'], 'parent_alpha_id': child.get('parent_alpha_id'),
             'parent_expression_hash': child.get('parent_expression_hash'),
             'expression_hash': child['expression_hash'], 'published_expression_hash': saved['expression_hash'],
             'saved_row_sha256': hashlib.sha256(json.dumps(saved, sort_keys=True).encode()).hexdigest(),
             'child_row_sha256': hashlib.sha256(json.dumps(child, sort_keys=True).encode()).hexdigest(),
             'identity_schemes': [identity_hash_scheme(row) for row in (saved, child)],
             'research_snapshot_alias_only': saved.get('hard_pass') is False and child.get('hard_pass') is False,
             'reason': 'same_checked_platform_identity; original settings and check receipts retained separately'}
    aliases = receipt.setdefault('publication_aliases', [])
    if alias not in aliases:
        aliases.append(alias)


def publication_matches(known: list[dict], child: dict) -> list[dict] | None:
    """Input: published rows and child dict. Output: compatible collision rows or None. Reject any true conflict regardless of order."""
    matches = [row for row in known if row.get('alpha_id') == child.get('alpha_id')
               or row.get('expression_hash') == child.get('expression_hash')]
    if any(row != child and not verified_platform_alias(row, child) for row in matches):
        return None
    return matches


def cached_collision_children(root: Path, attempt: dict, known: list[dict]) -> list[dict]:
    """Input: run Path, attempt/published rows. Output: verified cached children or []. Never executes work."""
    from wqb.stage_outcomes import validate_checked_rows
    if attempt.get('phase') != 'blocked' or attempt.get('blocker') != 'ValueError: Repair child identity collision':
        return []
    variants = attempt.get('plan', {}).get('variants', [])
    if len(variants) != 1:
        return []
    hashes = {v.get('expression_hash') for v in variants}
    try:
        journal = [c for p in (root / 'stages/repair/parents').glob('**/all_alphas.jsonl') for c in _rows(p)]
    except (OSError, ValueError, UnicodeError):
        return []
    if any(not isinstance(c, dict) for c in journal):
        return []
    cached = [c for c in journal if c.get('expression_hash') in hashes
              and c.get('parent_alpha_id') == attempt.get('parent_alpha_id')
              and c.get('parent_expression_hash') == attempt.get('parent_expression_hash')]
    checked = validate_checked_rows(cached)
    if len(checked) == len(cached) == 1 and all(publication_matches(known, child) for child in checked):
        return checked
    return []


def _stall_notice(root: Path, attempt: dict, now: str) -> None:
    """Input: run/attempt/time. Output: None. Notify once about long pending work without replaying its POST."""
    first = attempt.get('first_wait_at')
    if not first:
        return
    age = (datetime.fromisoformat(now) - datetime.fromisoformat(first)).total_seconds()
    if age < REPAIR_STALL_NOTICE_SECONDS:
        return
    from wqb.runtime_boundaries import record_runtime_boundary, dispatch_boundary_notice
    plan = attempt.get('plan', {})
    variant = (plan.get('variants') or [{}])[0]
    identity = variant.get('expression_hash') or attempt['parent_expression_hash']
    boundary = record_runtime_boundary(root, 'repair_simulation_stalled', {
        'current_stage': 'repair', 'expression_hash': identity, 'first_wait_at': first,
        'source_run_dir': attempt.get('source_run_dir'), 'age_seconds': age,
        'message': 'Saved simulation is still pending; inspect authoritative progress, never replay POST.'}, now)
    attempt['stall_notice'] = dispatch_boundary_notice(root, boundary, now)


def _sha(path: Path) -> str:
    """Input: file Path. Output: digest str. Bind adapter receipts to checked rows."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows(path: Path) -> list[dict]:
    """Input: JSONL Path. Output: dict list. Reject malformed durable research evidence."""
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _verified_prefix(source: Path, receipt: dict, root: Path) -> bool:
    """Input: source/receipt/run. Output: bool. Accept only exact prior bytes plus journal-backed checked appends."""
    raw = source.read_bytes()
    expected = receipt.get('last_sha256', receipt.get('input_sha256'))
    if hashlib.sha256(raw).hexdigest() == expected:
        return True
    # A crash can append up to the stage allowance before updating the parent receipt.
    lines = raw.splitlines(keepends=True)
    offset = None
    for count in range(1, min(8, len(lines)) + 1):
        prefix = b''.join(lines[:-count])
        if hashlib.sha256(prefix).hexdigest() == expected:
            offset = len(prefix)
            break
    if offset is None:
        return False
    try:
        journal = [r for p in (root / 'stages/repair/parents').glob('**/all_alphas.jsonl') for r in _rows(p)]
        appended = [json.loads(line) for line in raw[offset:].decode('utf-8').splitlines() if line.strip()]
    except (OSError, ValueError, UnicodeError):
        return False
    return all(row in journal for row in appended)


def execute_repair_round(root: Path, outcome: dict, executor: object, maximum: int) -> dict:
    """Input: run/outcome/executor/budget. Output: adapter receipt. Advance ready parents without blocking on one wait."""
    from wqb.stage_outcomes import validate_checked_rows, research_benchmark_label
    root = Path(root)
    from wqb.repair_frontier import enabled,projection
    use_frontier=enabled(root)
    path = root / 'stages/repair/repair_execution.json'
    source = root / 'all_alphas.jsonl'
    known = _rows(source)
    sha = _sha(source)
    if path.exists():
        receipt = json.loads(path.read_text(encoding='utf-8'))
        if receipt.get('run_id') != root.name or receipt.get('max_simulations') != maximum:
            return {'blocker': 'Repair reservation identity or budget changed'}
        from wqb.repair_policy import verify_consumed_plan
        try:
            for attempt in receipt.get('attempts', []):
                if attempt.get('phase') == 'unscorable' and window_conflict_source(root,attempt) is None:
                    raise ValueError('window conflict evidence changed')
                if attempt.get('phase') == 'result_unknown' and quarantine_source(root, attempt) is None:
                    raise ValueError('result-unknown isolation evidence changed')
                if attempt.get('reused_existing_simulation') is True:
                    reused = [row for row in known if hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
                              == attempt.get('reused_source_sha256')]
                    children = attempt.get('children', [])
                    variants = attempt.get('plan', {}).get('variants', [])
                    if (len(reused) != 1 or len(children) != 1 or len(variants) != 1
                            or not verified_platform_alias(reused[0], children[0])
                            or children[0].get('expression_hash') != variants[0].get('expression_hash')
                            or children[0].get('parent_alpha_id') != attempt.get('parent_alpha_id')
                            or children[0].get('parent_expression_hash') != attempt.get('parent_expression_hash')):
                        raise ValueError('reuse evidence changed')
                if (attempt.get('max_simulations') == 0 and attempt.get('legacy') is False
                        and attempt.get('plan', {}).get('receipt_path')):
                    from wqb.repair_policy import verify_consumed_plan
                    verify_consumed_plan(root, attempt['plan'])
        except (ValueError, OSError, TypeError) as exc:
            receipt.update(status='paused', recovery_eligible=False,
                blocker='Repair persisted stop evidence invalid: ' + str(exc))
            _write(path, receipt)
            return receipt
        if receipt.get('status') == 'completed' and receipt.get('output_sha256') == sha:
            return {**receipt, 'execution': 'executed'}
        if not _verified_prefix(source, receipt, root):
            return {'blocker': 'Repair publication lineage changed'}
        receipt.setdefault('scheduler_version', 1)
    else:
        parents = [row for row in outcome['rows'] if row.get('benchmark_label') == 'repairable_signal']
        receipt = {'run_id': root.name, 'scheduler_version': 1, 'status': 'running',
                   'max_simulations': maximum, 'input_sha256': sha, 'last_sha256': sha,
                   'parent_keys': [[r['alpha_id'], r['expression_hash']] for r in parents], 'attempts': [], 'stopped_parents': []}
    parents = []
    for key in receipt['parent_keys']:
        parent = next((r for r in known if [r.get('alpha_id'), r.get('expression_hash')] == key), None)
        if parent is None:
            return {'blocker': 'Repair parent evidence changed'}
        # The stored broad benchmark label can differ from the current
        # research-only classification (e.g. submission-only pending checks).
        # Bind the original measured seed without this mutable classification,
        # exactly as the independent retirement verifier does.
        parents.append({k:v for k,v in parent.items() if k!='benchmark_label'})
    receipt.setdefault('stopped_parents', [])
    receipt.setdefault('planning_waits', {})
    if use_frontier:
        receipt.setdefault('frontiers', {})
    for attempt in receipt['attempts']:
        attempt.setdefault('phase', 'checked' if attempt.get('status') == 'completed' else 'ready')
        attempt.setdefault('legacy', 'plan' not in attempt)
        if attempt['legacy'] and not attempt.get('first_wait_at'):
            legacy_dir = root / 'stages/repair/parents' / (attempt['parent_alpha_id'] + '-' + attempt['parent_expression_hash'][:12])
            events = legacy_dir / 'simulation_events.jsonl'
            if events.exists():
                observed = [e['next_poll_at'] for e in _rows(events)
                            if e.get('event') == 'PROGRESS_WAIT' and e.get('next_poll_at')]
                if observed:
                    attempt['first_wait_at'] = min(observed)
    reserved = sum(a['max_simulations'] for a in receipt['attempts'])
    if reserved > maximum:
        return {'blocker': 'Repair reservations exceed authorized stage budget'}
    waits, blockers = [], []
    daily_wait = None
    now = datetime.now(timezone.utc).isoformat()
    for parent in parents:
        check_submission_allowed()
        key = [parent['alpha_id'], parent['expression_hash']]
        initial_parent=parent
        attempts = [a for a in receipt['attempts'] if _root_parent_key(a) == key]
        just_deferred=use_frontier and _maybe_defer_single_arm(root,attempts,len(parents),reserved,maximum)
        if just_deferred:_write(path,receipt)
        deferred_mode=use_frontier and any('deferred_progress' in a for a in attempts)
        pending=[a for a in attempts if a.get('phase') not in {'checked','unscorable','result_unknown','platform_rejected'}]
        if key in receipt['stopped_parents'] and not (deferred_mode and pending):continue
        unknown=any(a.get('phase') == 'result_unknown' for a in attempts)
        if unknown and not (deferred_mode and pending):continue
        history = [child for a in attempts for child in a.get('children', [])]
        if use_frontier:
            try:
                frontier_state=_frontier_state(root,initial_parent,attempts)
                receipt.setdefault('frontiers',{})[key[1]]=projection(frontier_state)
                history=frontier_state['history']
                parent=frontier_state['parent']
                if parent is None and not (deferred_mode and pending):
                    if key not in receipt['stopped_parents']:receipt['stopped_parents'].append(key)
                    _write(path,receipt)
                    continue
            except (ValueError,OSError,TypeError,KeyError) as exc:
                blockers.append('Repair frontier evidence invalid: '+str(exc))
                continue
        elif any(a.get('plan',{}).get('decision',{}).get('diagnostic_rule_id') for a in attempts):
            try:history = _diagnostic_history(root, parent, attempts)
            except (ValueError,OSError,TypeError,KeyError) as exc:
                blockers.append('Repair diagnostic evidence invalid: '+str(exc))
                continue
        qualified=any(row.get('hard_pass') is True for row in history)
        if qualified and not (deferred_mode and pending):continue
        attempt=next(iter(pending),None)
        if deferred_mode and pending:
            active=[a for a in pending if 'deferred_progress' not in a]
            deferred=[a for a in pending if 'deferred_progress' in a]
            can_prepare=(not active and len(deferred)==1 and parent is not None and not qualified and not unknown
                         and key not in receipt['stopped_parents'] and _new_async_budget(root,reserved,maximum))
            if can_prepare and (just_deferred or deferred[0].get('next_poll_at','')>now):
                attempt=None
                waits.append((deferred[0]['next_poll_at'],deferred[0].get('source_run_dir','')))
            else:
                attempt=min(pending,key=lambda a:a.get('next_poll_at',''))
                for other in pending:
                    if other is not attempt and other.get('next_poll_at','')>now:
                        waits.append((other['next_poll_at'],other.get('source_run_dir','')))
            if attempt is not None:
                # The current frontier may have moved after this arm was sent.
                # Reconciliation uses its original verified dispatch parent.
                parent=frontier_state['dispatch_inputs'][attempts.index(attempt)]['parent']
        if not use_frontier and any(a.get('plan', {}).get('planner_kind') == 'deterministic' for a in attempts):
            try:
                parent = _accepted_parent(root, parent, attempts)
            except (ValueError, OSError) as exc:
                blockers.append('Repair incumbent evidence invalid: ' + str(exc))
                continue
            receipt.setdefault('incumbents', {})[key[1]] = {
                'alpha_id': parent['alpha_id'], 'expression_hash': parent['expression_hash']}
        if attempt is None:
            if reserved >= maximum:
                continue
            planning_wait = receipt['planning_waits'].get('|'.join(key), {})
            if planning_wait.get('next_poll_at', '') > now:
                waits.append((planning_wait['next_poll_at'], planning_wait['source_run_dir']))
                continue
            try:
                from wqb.runtime_control import _read, DAILY_RECONCILE_ENV
                allowance = maximum - reserved
                if _read(root / 'runtime_control.json').get('simulation_budget_mode') == 'daily':
                    from wqb.daily_simulation_budget import read_daily_budget
                    budget = read_daily_budget(root)
                    allowance = min(allowance, budget.get('task_lane_remaining', budget.get('task_remaining', allowance)))
                    if not allowance:
                        if task_budget_closure(root) is not None:
                            continue
                        raise RuntimePaused('task simulation attempt budget exhausted')
                    import os
                    if not budget['remaining'] or os.environ.get(DAILY_RECONCILE_ENV) == '1':
                        raise DailyBudgetExhausted(budget)
                plan = executor.prepare(root, parent, history, allowance)
                if getattr(executor, 'supports_plan_preparation', False) is True:
                    from wqb.repair_policy import verify_consumed_plan
                    verify_consumed_plan(root, plan)
            except DailyBudgetExhausted as exc:
                daily_wait = exc
                continue
            except RuntimePaused:
                raise
            except RepairRateLimited as exc:
                receipt.update(status='paused', recovery_eligible=True, blocker=str(exc),
                               rate_limit_retry_at=exc.retry_at, rate_limit_source_run_dir=exc.source_run_dir,
                               budget_reserved=reserved)
                _write(path, receipt)
                return receipt
            except RepairProgressPending as exc:
                receipt['planning_waits']['|'.join(key)] = {'next_poll_at': exc.next_poll_at, 'source_run_dir': exc.source_run_dir}
                waits.append((exc.next_poll_at, exc.source_run_dir))
                _write(path, receipt)
                continue
            except Exception as exc:
                blockers.append('Repair planning failed: ' + type(exc).__name__ + ': ' + str(exc))
                continue
            receipt['planning_waits'].pop('|'.join(key), None)
            if not plan['variants']:
                stopped_attempt={'parent_alpha_id': parent['alpha_id'] if use_frontier else key[0],
                    'parent_expression_hash': parent['expression_hash'] if use_frontier else key[1],
                    'max_simulations': 0, 'plan': plan, 'actions': [], 'phase': 'checked',
                    'status': 'completed', 'children': [], 'legacy': False,
                    'experiment_trace': _exhaustion_trace(parent, plan, attempts)}
                if use_frontier:
                    stopped_attempt['root_parent_key']=key
                    receipt['attempts'].append(stopped_attempt)
                    next_state=_frontier_state(root,initial_parent,attempts+[stopped_attempt])
                    receipt.setdefault('frontiers',{})[key[1]]=projection(next_state)
                    if next_state['parent'] is None:receipt['stopped_parents'].append(key)
                else:
                    receipt['stopped_parents'].append(key)
                    receipt['attempts'].append(stopped_attempt)
                _write(path, receipt)
                continue
            used_hashes = {r.get('expression_hash') for r in known}
            planned_hashes = {v.get('expression_hash') for a in receipt['attempts']
                              for v in a.get('plan', {}).get('variants', [])}
            if plan['variants'][0]['expression_hash'] in planned_hashes:
                receipt['stopped_parents'].append(key)
                receipt.setdefault('discarded_plans', []).append({'parent_key': key,
                    'evidence_digest': plan['evidence_digest'], 'reason': 'duplicate_global_expression'})
                _write(path, receipt)
                continue
            duplicate_rows = matching_simulation_rows(known, plan['variants'][0])
            if duplicate_rows is None:
                blockers.append('Repair duplicate simulation evidence conflicts')
                continue
            if duplicate_rows and duplicate_rows[0].get('hard_pass') is False:
                saved = duplicate_rows[0]
                child = {**saved, 'expression_hash': plan['variants'][0]['expression_hash'],
                         'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash']}
                _record_alias(receipt, saved, child)
                cached_attempt = {'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash'],
                    'max_simulations': 0, 'plan': plan, 'actions': [], 'phase': 'checked',
                    'status': 'completed', 'children': [child], 'legacy': False,
                    'reused_existing_simulation': True,
                    'reused_source_sha256': hashlib.sha256(json.dumps(saved, sort_keys=True).encode()).hexdigest(),
                    'experiment_trace': _compare_attempt(parent, child, plan, root)}
                if plan.get('planner_kind') == 'deterministic':
                    cached_attempt['root_parent_key'] = key
                receipt['attempts'].append(cached_attempt)
                _write(path, receipt)
                continue
            if duplicate_rows:
                used_hashes.add(plan['variants'][0]['expression_hash'])
            used_hashes.update(v.get('expression_hash') for a in receipt['attempts']
                               for v in a.get('plan', {}).get('variants', []))
            if plan['variants'][0]['expression_hash'] in used_hashes:
                receipt['stopped_parents'].append(key)
                receipt.setdefault('discarded_plans', []).append({'parent_key': key,
                    'evidence_digest': plan['evidence_digest'], 'reason': 'duplicate_global_expression'})
                _write(path, receipt)
                continue
            attempt = {'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash'], 'max_simulations': 1,
                       'plan': plan, 'actions': [{'repair_plan': plan}], 'phase': 'ready', 'status': 'started',
                       'children': [], 'legacy': False}
            if plan.get('planner_kind') == 'deterministic':
                attempt['root_parent_key'] = key
            if deferred_mode:attempt['async_dispatch']=True
            receipt['attempts'].append(attempt)
            reserved += 1
            _write(path, receipt)
        conflict=window_conflict_source(root,attempt)
        if conflict is not None:
            subrun,proof=conflict
            attempt.update(phase='unscorable',status='unscorable',children=[],source_run_dir=str(subrun),
                window_conflict=proof,experiment_trace=window_conflict_trace(parent,proof),
                automatic_resubmission_allowed=False)
            _frontier_settlement(receipt,attempt)
            attempt.pop('blocker',None)
            _write(path,receipt)
            continue
        if attempt.get('phase') == 'blocked' and submitted_progress_source(root, attempt) is not None:
            attempt.update(phase='ready', progress_contract_recovery_used=True,
                           completed_contract_recovery_used=attempt.get('blocker') in COMPLETED_CHECK_CONTRACT_FAILURES)
            attempt.pop('blocker', None)
            receipt.update(status='running', recovery_eligible=False)
            _write(path, receipt)
        if attempt.get('phase') == 'blocked' and local_completion_source(root, attempt) is not None:
            attempt.update(phase='ready')
            attempt.pop('blocker', None)
            _write(path, receipt)
        if attempt.get('phase') == 'blocked':
            unknown_source = quarantine_source(root, attempt)
            if unknown_source is not None:
                evidence_path = record_unknown(unknown_source, key[0], key[1])
                attempt.update(phase='result_unknown', status='result_unknown', children=[],
                    unknown_evidence_path=str(evidence_path), automatic_resubmission_allowed=False)
                attempt['experiment_trace'] = {'schema_version': 1, 'baseline': parent,
                    'outcome': 'inconclusive', 'metric_changes': {}, 'submission_qualified': False,
                    'reason': 'Submitted result unknown after poll404; budget retained; no resubmission'}
                attempt.pop('blocker', None)
                _write(path, receipt)
                continue
            if attempt.get('blocker') == 'ValueError: Repair child identity collision':
                checked = cached_collision_children(root, attempt, known)
                pairs = [(c, publication_matches(known, c)) for c in checked]
                if checked:
                    for child, matches in pairs:
                        _record_alias(receipt, matches[0], child)
                    attempt.update(phase='checked', status='completed', children=checked)
                    attempt['experiment_trace'] = _compare_attempt(parent, checked[0], attempt.get('plan', {}), root)
                    attempt.pop('blocker', None)
                    _write(path, receipt)
                    continue
            blockers.append(attempt.get('blocker', 'Repair child requires maintenance'))
            continue
        if attempt.get('next_poll_at', '') > now:
            _stall_notice(root, attempt, now)
            waits.append((attempt['next_poll_at'], attempt.get('source_run_dir', '')))
            continue
        try:
            actions = attempt['actions']
            if attempt.get('progress_contract_recovery_used') is True:
                actions = [{**a, 'existing_submission_only': True,
                            **({'completed_alpha_only': True} if attempt.get('completed_contract_recovery_used') is True else {})}
                           for a in actions]
            returned = executor(root, parent, actions, attempt['max_simulations'])
            children = validate_checked_rows(returned)
            if not children or len(children) != len(returned) or len(children) > attempt['max_simulations']:
                raise ValueError('Repair executor returned incomplete checked children')
            for child in children:
                if (child.get('parent_alpha_id') != parent['alpha_id'] or child.get('parent_expression_hash') != parent['expression_hash']
                        or child['expression_hash'] == parent['expression_hash'] or child['alpha_id'] == parent['alpha_id']):
                    raise ValueError('Repair child lineage mismatch')
                if child.get('pending') and research_benchmark_label(child, root) == 'pending_review':
                    raise ValueError('Repair child checks are incomplete; saved identity requires check recovery')
                matches = publication_matches(known, child)
                if matches is None:
                    raise ValueError('Repair child identity collision')
                saved = matches[0] if matches else None
                if saved is not None and saved != child:
                    if not verified_platform_alias(saved, child):
                        raise ValueError('Repair child identity collision')
                    _record_alias(receipt, saved, child)
                if saved is None:
                    with source.open('a', encoding='utf-8') as handle:
                        handle.write(json.dumps(child) + '\n')
                    known.append(child)
            attempt.update(phase='checked', status='completed', children=children)
            attempt['experiment_trace'] = _compare_attempt(parent, children[0], attempt.get('plan', {}), root)
            _frontier_settlement(receipt,attempt)
            if not use_frontier and attempt.get('plan', {}).get('planner_kind') == 'deterministic':
                incumbent = children[0] if attempt['experiment_trace']['outcome'] == 'accepted' else parent
                receipt.setdefault('incumbents', {})[key[1]] = {
                    'alpha_id': incumbent['alpha_id'], 'expression_hash': incumbent['expression_hash']}
            receipt['last_sha256'] = _sha(source)
        except DailyBudgetExhausted as exc:
            daily_wait = exc
        except RuntimePaused:
            _write(path, receipt)
            raise
        except RepairPlatformRejected as exc:
            # A rejected experiment isn't a weak observation. Other parents can still run.
            receipt['stopped_parents'].append(key)
            attempt.update(phase='platform_rejected', status='rejected', children=[],
                automatic_resubmission_allowed=False, experiment_trace=dict(schema_version=1,
                    baseline=parent, outcome='inconclusive', metric_changes={},
                    submission_qualified=False, reason=str(exc)[:500]))
        except RepairWindowUnscorable as exc:
            attempt['source_run_dir']=exc.source_run_dir
            conflict=window_conflict_source(root,attempt)
            if conflict is None:
                attempt.update(phase='blocked',blocker='Repair window conflict proof missing or changed')
                blockers.append(attempt['blocker'])
            else:
                subrun,proof=conflict
                attempt.update(phase='unscorable',status='unscorable',children=[],source_run_dir=str(subrun),
                    window_conflict=proof,experiment_trace=window_conflict_trace(parent,proof),
                    automatic_resubmission_allowed=False)
                _frontier_settlement(receipt,attempt)
                attempt.pop('blocker',None)
        except RepairResultUnknown as exc:
            attempt.update(phase='result_unknown', status='result_unknown', children=[],
                source_run_dir=exc.source_run_dir,
                unknown_evidence_path=str(Path(exc.source_run_dir) / 'result_unknown.json'),
                automatic_resubmission_allowed=False)
            if quarantine_source(root, attempt) is None:
                attempt.update(phase='blocked', blocker='Repair result-unknown evidence missing or changed')
                blockers.append(attempt['blocker'])
            else:
                attempt['experiment_trace'] = {'schema_version': 1, 'baseline': parent,
                    'outcome': 'inconclusive', 'metric_changes': {}, 'submission_qualified': False,
                    'reason': 'Submitted result unknown after poll404; budget retained; no resubmission'}
        except RepairRateLimited as exc:
            receipt.update(status='paused', recovery_eligible=True, blocker=str(exc),
                           rate_limit_retry_at=exc.retry_at, rate_limit_source_run_dir=exc.source_run_dir)
            receipt['budget_reserved'] = reserved
            _write(path, receipt)
            return receipt
        except RepairProgressPending as exc:
            attempt.update(phase='waiting', next_poll_at=exc.next_poll_at, source_run_dir=exc.source_run_dir)
            attempt.setdefault('first_wait_at', now)
            _stall_notice(root, attempt, now)
            waits.append((exc.next_poll_at, exc.source_run_dir))
        except Exception as exc:
            attempt.update(phase='blocked', blocker=type(exc).__name__ + ': ' + str(exc))
            blockers.append(attempt['blocker'])
        _write(path, receipt)
    asynchronous_ready=False
    if use_frontier:
        for original in parents:
            key=[original['alpha_id'],original['expression_hash']]
            attempts=[a for a in receipt['attempts'] if _root_parent_key(a)==key]
            try:
                state=_frontier_state(root,original,attempts)
                receipt.setdefault('frontiers',{})[key[1]]=projection(state)
                # On a completed branch set the root stopped only when every
                # remaining archive member has exhausted its finite legal edits.
                pending=[a for a in attempts if a.get('phase') not in {'checked','unscorable','result_unknown','platform_rejected'}]
                if state['parent'] is None and not pending and key not in receipt['stopped_parents']:
                    receipt['stopped_parents'].append(key)
                if any('deferred_progress' in a for a in pending):
                    for a in pending:
                        if a.get('phase')=='waiting':waits.append((a['next_poll_at'],a.get('source_run_dir','')))
                    if (len(pending)==1 and 'deferred_progress' in pending[0] and state['parent'] is not None
                            and _new_async_budget(root,reserved,maximum) and key not in receipt['stopped_parents']
                            and not any(r.get('hard_pass') for r in state['history'])
                            and not any(a.get('phase')=='result_unknown' for a in attempts)):
                        asynchronous_ready=True
            except (ValueError,OSError,TypeError,KeyError) as exc:
                blockers.append('Repair frontier evidence invalid: '+str(exc))
    receipt['budget_reserved'] = reserved
    receipt['unknown_result_count'] = sum(a.get('phase') == 'result_unknown' for a in receipt['attempts'])
    if any(a.get('phase')=='unscorable' for a in receipt['attempts']):
        receipt['unscorable_count']=sum(a.get('phase')=='unscorable' for a in receipt['attempts'])
    if daily_wait is not None and not blockers:
        receipt.update(status='paused', recovery_eligible=True, blocker=str(daily_wait))
        _write(path, receipt)
        raise daily_wait
    for key in ('rate_limit_retry_at', 'rate_limit_source_run_dir', 'progress_retry_at', 'progress_source_run_dir'):
        receipt.pop(key, None)
    budget_closed=(task_budget_closure(root) if not blockers and not waits and not receipt['unknown_result_count']
                   and all(a.get('phase') in {'checked','unscorable'} for a in receipt['attempts']) else None)
    if budget_closed:
        receipt['task_budget_stop']=budget_closed
    if blockers:
        receipt.update(status='paused', recovery_eligible=False, blocker='; '.join(blockers)[:2000])
    elif asynchronous_ready:
        receipt.update(status='paused',recovery_eligible=True,blocker='Repair next independent comparison is ready',
                       progress_retry_at=now,progress_source_run_dir=str(path.parent))
    elif waits:
        wake, source_dir = min(waits)
        receipt.update(status='paused', recovery_eligible=True, blocker='Repair independent simulations are processing',
                       progress_retry_at=wake, progress_source_run_dir=source_dir)
    elif not budget_closed and reserved < maximum and any([p['alpha_id'], p['expression_hash']] not in receipt['stopped_parents']
            and not any(a.get('phase') == 'result_unknown' for a in receipt['attempts']
                        if _root_parent_key(a) == [p['alpha_id'], p['expression_hash']])
            and not any(c.get('hard_pass') for a in receipt['attempts'] if _root_parent_key(a) == [p['alpha_id'], p['expression_hash']]
                        for c in a.get('children', [])) for p in parents):
        receipt.update(status='paused', recovery_eligible=True, blocker='Repair next measured comparison is ready',
                       progress_retry_at=now, progress_source_run_dir=str(path.parent))
    else:
        receipt.update(status='completed', execution='executed', recovery_eligible=False, blocker='',
                       output_sha256=_sha(source), unattempted_parent_count=0)
    _write(path, receipt)
    return receipt
