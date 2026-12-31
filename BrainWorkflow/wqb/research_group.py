"""Thin N-lane coordination; child runs retain stage truth and shared accounting."""

from wqb.runtime_control import runtime_limit
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from uuid import uuid4

from wqb.lockfile import json_lock_transition_guard
from wqb.runtime_control import _write as _atomic_write


GROUP_VERSION = 1
MAX_LANES = 32
SAFE_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z')
DIGEST = re.compile(r'[a-f0-9]{64}\Z')
REVISION = re.compile(r'[a-f0-9]{32}\Z')
SUBMISSION_WAIT_SECONDS = 30.0
SUBMISSION_POLL_SECONDS = 0.01
GROUP_IO_WAIT_SECONDS = 1.0
MAX_SCIENTIFIC_MANIFEST_BYTES = 16_000_000


def _digest(row: dict) -> str:
    """Input: finite JSON dict. Output: str digest of an immutable group manifest."""
    return hashlib.sha256(json.dumps(row, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _read(path: Path, *, max_bytes: int = 2_000_000) -> dict:
    """Input: local JSON Path. Output: dict, rejecting links or malformed records."""
    if path.is_symlink() or path.is_junction() or path.stat().st_size > max_bytes:
        raise ValueError('invalid group record path or size')
    deadline = time.monotonic() + GROUP_IO_WAIT_SECONDS
    while True:
        try:
            row = json.loads(path.read_text(encoding='utf-8'))
            break
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(SUBMISSION_POLL_SECONDS)
    if not isinstance(row, dict):
        raise ValueError('group record must be an object')
    return row


def _write(path: Path, row: dict) -> None:
    """Input: local Path/JSON dict. Output: None; bounded sharing retry, preserving atomic publication."""
    deadline = time.monotonic() + GROUP_IO_WAIT_SECONDS
    while True:
        try:
            _atomic_write(path, row)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(SUBMISSION_POLL_SECONDS)


def _root(group: Path) -> Path:
    """Input: group Path. Output: absolute safe path inside its owning research_groups directory."""
    group = Path(group).absolute()
    if (group.parent.name != 'research_groups' or not SAFE_ID.fullmatch(group.name)
            or any(p.is_symlink() or p.is_junction() for p in (group, group.parent))):
        raise ValueError('invalid group directory')
    return group


def _guard(group: Path):
    """Input: group Path. Output: serialized coordination context, not a network lock."""
    return json_lock_transition_guard(group / 'intent_guard', 5.0, 0.05, 'group intent busy')


def create_group(runs_root: Path, plans: list[dict], authority: dict, *, task_simulation_cap: int | None = None, scout_fork_limit: int | None = None, scout_launch: bool | None = None) -> dict:
    """Input: runs Path, distinct lane plans list, finite authority dict. Output: paused group dict.

    This freezes membership only. It cannot adopt existing runs, invoke workers,
    establish new quota, grant live access or replace an active legacy mission.
    """
    root = Path(runs_root).absolute()
    if root.is_symlink() or root.is_junction():
        raise ValueError('runs root cannot be a link')
    if not isinstance(plans, list) or not 1 <= len(plans) <= MAX_LANES:
        raise ValueError('expected bounded positive lane count')
    if task_simulation_cap is not None and (type(task_simulation_cap) is not int or task_simulation_cap < 1):
        raise ValueError('task_simulation_cap requires a positive integer')
    if (not isinstance(authority, dict) or set(authority) != {
            'enable_live_api', 'max_runtime_seconds', 'max_recoveries'}
            or type(authority['enable_live_api']) is not bool
            or type(authority['max_runtime_seconds']) is not int or authority['max_runtime_seconds'] < 0
            or type(authority['max_recoveries']) is not int or authority['max_recoveries'] <= 0):
        raise ValueError('explicit bounded group authority required')
    if scout_fork_limit is not None and (type(scout_fork_limit) is not int or not 1 <= scout_fork_limit <= 16
            or task_simulation_cap is None or task_simulation_cap < 2 * len(plans)):
        raise ValueError('incremental Scout requires a bounded fork limit and initial-pair budget')
    if scout_launch is not None:
        from wqb.research_tasks import task_for_root
        if scout_launch is not True or scout_fork_limit is None or not task_for_root(root):
            raise ValueError('Scout launch requires an explicit independent incremental group')
    lanes = []
    for plan in plans:
        if (not isinstance(plan, dict) or not SAFE_ID.fullmatch(str(plan.get('run_id', '')))
                or not DIGEST.fullmatch(str(plan.get('plan_digest', '')))):
            raise ValueError('invalid lane identity or frozen plan digest')
        lane=dict(run_id=plan['run_id'],plan_digest=plan['plan_digest'])
        if 'minimum_attempts' in plan:
            if (scout_launch is not True or type(plan['minimum_attempts']) is not int
                    or plan['minimum_attempts']<2):
                raise ValueError('lane minimum requires a frozen incremental launch')
            lane['minimum_attempts']=plan['minimum_attempts']
        lanes.append(lane)
    if any('minimum_attempts' in lane for lane in lanes):
        if sum(lane.get('minimum_attempts',2) for lane in lanes)>task_simulation_cap:
            raise ValueError('lane minimum attempts exceed shared task cap')
    if (len({p['run_id'] for p in lanes}) != len(lanes)
            or len({p['plan_digest'] for p in lanes}) != len(lanes)):
        raise ValueError('duplicate lane or plan')
    directory = root / 'research_groups'
    if directory.is_symlink() or directory.is_junction():
        raise ValueError('group storage cannot be a link')
    directory.mkdir(parents=True, exist_ok=True)
    with json_lock_transition_guard(directory / 'create_guard', 5.0, 0.05, 'group creation busy'):
        if any((root / row['run_id']).exists() for row in lanes):
            raise ValueError('group cannot adopt an existing research run')
        group = directory / uuid4().hex
        group.mkdir()
        manifest = dict(schema_version=GROUP_VERSION, group_id=group.name,
                        lanes=lanes, authority=dict(authority),
                        budget_reference='workspace_daily_simulation_budget',
                        created_at=datetime.now(timezone.utc).isoformat())
        if task_simulation_cap is not None:
            manifest['task_simulation_cap'] = task_simulation_cap
        if scout_fork_limit is not None:
            manifest['scout_fork_limit'] = scout_fork_limit
            if scout_launch is not None:
                manifest['scout_launch'] = scout_launch
        _write(group / 'group_manifest.json', manifest)
        _write(group / 'group_intent.json', dict(manifest_sha256=_digest(manifest),
            desired_state='paused', request_revision=uuid4().hex,
            cursor=0, elapsed_seconds=0.0, recoveries_used=0))
        for lane in lanes:
            run = root / lane['run_id']
            run.mkdir()
            _write(run / 'research_group_binding.json', dict(group_id=group.name,
                manifest_sha256=_digest(manifest), **lane))
    return read_group(group)


def read_group(group: Path) -> dict:
    """Input: owning group Path. Output: verified group/intent dict; no stage projection side effects."""
    group = _root(group)
    manifest = _read(group / 'group_manifest.json')
    intent = _read(group / 'group_intent.json')
    if (manifest.get('schema_version') != GROUP_VERSION or manifest.get('group_id') != group.name
            or intent.get('manifest_sha256') != _digest(manifest)
            or intent.get('desired_state') not in {'paused', 'running'}):
        raise ValueError('group manifest/authority changed')
    if set(intent) & (set(manifest) | {'scout_launch', 'scout_fork_limit', 'task_simulation_cap'}):
        raise ValueError('mutable group intent cannot supply a frozen Scout launch grant or budget')
    required = {'schema_version', 'group_id', 'lanes', 'authority', 'budget_reference', 'created_at'}
    if not required <= manifest.keys() or manifest.keys() - required - {'task_simulation_cap', 'scout_fork_limit', 'scout_launch'}:
        raise ValueError('unknown or retired group execution record; start a new task')
    if 'scout_fork_limit' in manifest and (type(manifest['scout_fork_limit']) is not int
            or not 1 <= manifest['scout_fork_limit'] <= 16
            or type(manifest.get('task_simulation_cap')) is not int
            or manifest['task_simulation_cap'] < 2 * len(manifest['lanes'])):
        raise ValueError('invalid incremental Scout fork bound or initial-pair budget')
    if ('scout_launch' in manifest
            and (manifest['scout_launch'] is not True or manifest.get('scout_fork_limit') is None)):
        raise ValueError('invalid incremental Scout launch grant')
    if any('minimum_attempts' in lane for lane in manifest['lanes']):
        if (manifest.get('scout_launch') is not True or any(type(lane.get('minimum_attempts',2)) is not int
                or lane.get('minimum_attempts',2)<2 for lane in manifest['lanes'])
                or sum(lane.get('minimum_attempts',2) for lane in manifest['lanes'])>manifest['task_simulation_cap']):
            raise ValueError('invalid frozen lane attempt minimum')
    for lane in manifest['lanes']:
        if not SAFE_ID.fullmatch(lane['run_id']):
            raise ValueError('unsafe group member')
        run = group.parent.parent / lane['run_id']
        if run.is_symlink() or run.is_junction():
            raise ValueError('group member cannot be a link')
        binding = _read(run / 'research_group_binding.json')
        if binding != dict(group_id=group.name, manifest_sha256=_digest(manifest), **lane):
            raise ValueError('group membership binding changed')
    return {**manifest, **intent, 'group_dir': str(group)}


def stop_group(group: Path, expected_revision: str) -> dict:
    """Input: group Path/current revision str. Output: durable paused group after POST fence acknowledgment."""
    group = _root(group)
    with _guard(group):
        row = read_group(group)
        if row['request_revision'] != expected_revision:
            raise ValueError('stale group intent')
        intent = _read(group / 'group_intent.json')
        elapsed = intent.get('elapsed_seconds', 0.0)
        if intent.get('active_since'):
            elapsed += max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(intent['active_since'])).total_seconds())
        _write(group / 'group_intent.json', {**intent, 'desired_state': 'paused',
            'elapsed_seconds': elapsed, 'active_since': None,
            'request_revision': uuid4().hex})
    # Pause persists before waiting for any already-entered POST; UI must distinguish both stages.
    with json_lock_transition_guard(group / 'submission_fence', 30.0, 0.05, 'group POST fence busy'):
        pass
    return read_group(group)


def require_incremental_dispatch(group: Path, row: dict, expected_revision: str, config: dict | None = None) -> None:
    """New, explicitly sealed independent Scout task only; the write-ahead second Start is mandatory."""
    from wqb.research_tasks import task_for_root
    from wqb.console_start import read_start_request
    if row.get('scout_launch') is not True:
        raise ValueError('incremental Scout continuation not enabled; preview remains paused')
    owner = task_for_root(group.parent.parent)
    start = read_start_request(group.parent.parent)
    frozen = start.get('preplanned_config', {})
    from wqb.llm_executor import assert_autonomous_research
    assert_autonomous_research(frozen)
    if (not owner or owner[1]['status'] != 'prepared' or owner[1].get('group_dir') != str(group)
            or owner[1].get('job_id') != start.get('job_id') or not start.get('job_id') or not start.get('request_id')
            or start.get('status') != 'completed' or start.get('passed') is not True
            or start.get('group_dir') != str(group) or start.get('group_request_revision') != expected_revision
            or start.get('group_dispatch') != dict(status='unknown', expected_revision=expected_revision)
            or frozen.get('scout_launch') is not True
            or frozen.get('incremental_scout') is not True or frozen.get('independent_tasks_version') != 1
            or frozen.get('pause_after_seal') is not True
            or frozen.get('task_simulation_cap') != row['task_simulation_cap']
            or frozen.get('plan_depth', frozen.get('research_policy', {}).get('plan_depth', 2)) != row['scout_fork_limit']
            or (config is not None and config != frozen)):
        raise ValueError('incremental Scout requires original explicit prepared-task dispatch')


def resume_group(group: Path, expected_revision: str, *, request_revision: str | None = None) -> dict:
    """Input: group Path/current str and optional planned 32hex str. Output: durable running receipt."""
    from wqb.runtime_control import has_runtime_authority
    group = _root(group)
    with _guard(group):
        row = read_group(group)
        if row.get('scout_fork_limit') is not None:
            require_incremental_dispatch(group, row, expected_revision)
            receipt = _read(group / 'worker_start.json')
            if receipt != dict(expected_revision=expected_revision, request_revision=request_revision, status='starting'):
                raise ValueError('incremental Scout requires owning worker dispatch receipt')
        if row['request_revision'] != expected_revision:
            raise ValueError('stale group intent')
        revision = uuid4().hex if request_revision is None else request_revision
        if (not isinstance(revision, str) or not REVISION.fullmatch(revision)
                or revision == row['request_revision']):
            raise ValueError('invalid new group request revision')
        if row['elapsed_seconds'] >= runtime_limit(row['authority']['max_runtime_seconds']):
            raise ValueError('group runtime authority exhausted')
        if any(not has_runtime_authority(group.parent.parent / lane['run_id']) for lane in row['lanes']):
            raise ValueError('each lane requires existing validated runtime authority')
        intent = _read(group / 'group_intent.json')
        _write(group / 'group_intent.json', {**intent, 'desired_state': 'running',
            'active_since': intent.get('active_since') or datetime.now(timezone.utc).isoformat(),
            'request_revision': revision})
        return read_group(group)


def group_for_run(run: Path) -> dict | None:
    """Input: child run Path. Output: verified group dict or None for an ungrouped legacy run."""
    run = Path(run).absolute()
    path = run / 'research_group_binding.json'
    if not path.exists():
        return None
    binding = _read(path)
    if not SAFE_ID.fullmatch(str(binding.get('group_id', ''))):
        raise ValueError('invalid group binding')
    if binding.get('run_id') != run.name:
        raise ValueError('group member identity mismatch')
    row = read_group(run.parent / 'research_groups' / binding['group_id'])
    if not any(lane['run_id'] == run.name and lane['plan_digest'] == binding.get('plan_digest')
               for lane in row['lanes']):
        raise ValueError('run is not a frozen group member')
    return row


def require_current_scout_group(group: dict, frozen_config: dict) -> None:
    """Retired live whole-tree groups cannot acquire fresh launch or submission authority."""
    if group.get('scout_fork_limit') is not None:
        return
    from wqb.live_research_resources import live_mode
    from wqb.research_tasks import task_for_root
    independent = (frozen_config.get('independent_tasks_version') == 1
                   or bool(task_for_root(Path(group['group_dir']).parent.parent)))
    if live_mode(frozen_config) or (independent and group['authority']['enable_live_api']):
        raise ValueError('live research requires the incremental Scout group; start a new task')


def require_group_running(run: Path) -> None:
    """Input: child run Path. Output: None or RuntimePaused; apply shared Stop/time authority."""
    from wqb.research_tasks import task_for_root, TERMINAL
    from wqb.runtime_control import RuntimePaused, RuntimeBudgetExhausted
    owner = task_for_root(Path(run).parent)
    if owner and owner[1]['status'] in TERMINAL:
        raise RuntimePaused('research task ended; no late submissions')
    row = group_for_run(run)
    if row is None:
        if owner:
            raise RuntimePaused('Independent research requires an incremental Scout group; no ungrouped execution')
        return
    if row['desired_state'] != 'running':
        raise RuntimePaused('research group is paused')
    from wqb.console_start import read_start_request
    start = read_start_request(Path(run).parent)
    try:
        require_current_scout_group(row, start.get('preplanned_config', {}))
    except ValueError as error:
        raise RuntimePaused(str(error)) from error
    if row.get('scout_fork_limit') is not None:
        from wqb.llm_executor import assert_autonomous_research
        try:
            assert_autonomous_research(start.get('preplanned_config',{}))
        except ValueError as error:
            raise RuntimePaused(str(error)) from error
        # The first pair must have the same explicit Start authority as all
        # continuation rounds. A running group alone can precede the durable
        # Console dispatch acknowledgment (or survive its loss).
        dispatch = start.get('group_dispatch', {})
        if (not owner or owner[1]['status'] != 'running'
                or owner[1].get('group_dir') != row['group_dir']
                or start.get('status') != 'completed' or start.get('group_dir') != row['group_dir']
                or not start.get('request_id') or start.get('preplanned_config', {}).get('incremental_scout') is not True
                or row.get('scout_launch') is not True
                or start.get('preplanned_config', {}).get('scout_launch') is not True
                or dispatch.get('status') != 'acknowledged'
                or dispatch.get('request_revision') != row['request_revision']):
            raise RuntimePaused('incremental Scout Start dispatch not acknowledged')
    if not row['authority']['enable_live_api']:
        raise RuntimePaused('group live API permission required')
    elapsed = row['elapsed_seconds']
    if row.get('active_since'):
        elapsed += max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(row['active_since'])).total_seconds())
    if elapsed >= runtime_limit(row['authority']['max_runtime_seconds']):
        raise RuntimeBudgetExhausted('group runtime budget exhausted')


def next_lane(group: Path, ready: list[str]) -> str | None:
    """Input: group Path and ready lane IDs list. Output: fair lane ID or None; never starts a worker."""
    group = _root(group)
    with _guard(group):
        row = read_group(group)
        ids = [lane['run_id'] for lane in row['lanes']]
        if not isinstance(ready, list) or any(item not in ids for item in ready):
            raise ValueError('unknown ready lane')
        if row['desired_state'] != 'running':
            return None
        index = _ready_lane_index(row, ready)
        if index is not None:
            intent = _read(group / 'group_intent.json')
            _write(group / 'group_intent.json', {**intent, 'cursor': (index + 1) % len(ids)})
            return ids[index]
    return None


def _ready_lane_index(row: dict, ready) -> int | None:
    """Input: verified group dict/ready lane collection. Output: cursor-selected index int or None."""
    ids = [lane['run_id'] for lane in row['lanes']]
    for offset in range(len(ids)):
        index = (row['cursor'] + offset) % len(ids)
        if ids[index] in ready:
            return index
    return None


def _live_submission_waiters(group: Path, row: dict, own: str) -> dict:
    """Input: group Path/verified dict/own lane str. Output: current OS-leased waiters dict, no expiry grants."""
    waiting = {}
    for lane in row['lanes']:
        run_id = lane['run_id']
        lease = row.get('waiting_submissions', {}).get(run_id)
        if not lease or lease.get('revision') != row['request_revision']:
            continue
        if run_id == own:
            waiting[run_id] = lease
            continue
        try:
            with json_lock_transition_guard(group / f'waiting_{run_id}', 0, 0, 'waiting lease held'):
                pass
        except ValueError as error:
            if str(error) != 'waiting lease held':
                raise
            waiting[run_id] = lease
    return waiting


def _shared_directory(group: Path) -> Path:
    """Input: verified group Path. Output: canonical workspace group-accounting directory shared across independent tasks."""
    from wqb.research_tasks import canonical_runs_root
    return canonical_runs_root(group.parent.parent) / 'research_groups'


@contextmanager
def _account_submission_gate(group: Path):
    """Input: group Path. Output: shared nonblocking POST slot for task mode; legacy groups retain their fence."""
    directory = _shared_directory(group)
    if directory == group.parent:
        yield
    else:
        with json_lock_transition_guard(directory / 'task_submission_fence', 0, 0, 'account POST fence busy'):
            yield


def reserve_identity(group: Path, run_id: str, identity: str) -> bool:
    """Input: group Path, member ID and simulation digest strings. Output: bool global claim/replay result."""
    return _reserve_identities(group, run_id, [identity], submission=False)


def _reserve_identities(group: Path, run_id: str, identities: list[str], *, submission: bool) -> bool:
    """Input: group/member/digests and attempt bool. Output: atomic all-or-none durable claim bool."""
    group = _root(group)
    row = read_group(group)
    if (run_id not in {lane['run_id'] for lane in row['lanes']} or not identities
            or len(set(identities)) != len(identities)
            or any(not DIGEST.fullmatch(identity) for identity in identities)):
        raise ValueError('invalid simulation reservation owner or identity')
    directory = _shared_directory(group)
    if directory != group.parent:
        from wqb.cli import run_root_expression_hashes
        if set(identities) & run_root_expression_hashes(directory.parent):
            return False
    path = directory / 'simulation_reservations.json'
    with json_lock_transition_guard(directory / 'identity_guard', 5.0, 0.05, 'group identity busy'):
        if directory != group.parent:
            # Inventory publication shares this lock. Recheck compact history only;
            # the full historical run scan need not hold the account reservation lock.
            from wqb.cli import compact_identity_exclusions, read_compact_identity_history
            history = read_compact_identity_history(directory.parent)
            if set(identities) & compact_identity_exclusions(history):
                return False
        claims = _read(path) if path.exists() else {}
        owner = dict(group_id=group.name, run_id=run_id)
        for identity in identities:
            prior = claims.get(identity)
            single_fallback = (submission and len(identities) == 1 and prior is not None
                and prior.get('submission_status') == 'rejected_batch_400'
                and prior.get('status_code') == 400 and not prior.get('progress_url'))
            if prior is not None and (any(prior.get(k) != v for k, v in owner.items())
                    or submission and not single_fallback
                    and prior.get('submission_status') not in (None, 'not_sent', 'rejected_429')):
                return False
        for identity in identities:
            claims[identity] = {**claims.get(identity, {}), **owner}
            if submission:
                claims[identity]['submission_status'] = 'unknown'
        _write(path, claims)
        return True


def reserve_payloads(run: Path, payload) -> list[str]:
    """Input: child Path and actual JSON payload. Output: CLI identity digests, durably fenced before POST."""
    from wqb.cli import simulation_identity_hash
    from wqb.runtime_control import RuntimePaused
    row = group_for_run(run)
    if row is None:
        return []
    payloads = payload if isinstance(payload, list) else [payload]
    if not payloads or any(not isinstance(p, dict) or not isinstance(p.get('regular'), str)
                           or not p['regular'] or not isinstance(p.get('settings'), dict) for p in payloads):
        raise ValueError('group simulation requires expression/settings identity')
    # The POST reservation, not historical reading or polling, enforces the
    # current Scout research boundary even for an older sealed initial plan.
    if row.get('scout_fork_limit') is not None:
        from wqb.research_tree import _load
        from wqb.scout_hypothesis import require_pair_extension
        try:
            manifest_path=run/'run_manifest.json'
            snapshot=(_read(manifest_path,max_bytes=MAX_SCIENTIFIC_MANIFEST_BYTES).get('start_snapshot',{})
                      if manifest_path.is_file() else {})
            if 'probe_preparation_sha256' in snapshot:
                # Descriptive plans have no economic tree until WQ measures
                # them. Admit only the exact original Start-bound probe slot.
                if (run/'stages'/'repair'/'repair_execution.json').is_file():
                    from wqb.repair_runtime import verify_probe_repair_dispatch
                    verify_probe_repair_dispatch(run,payload)
                elif (run/'scout_rounds'/'round-1').exists():
                    from wqb.scout_rounds import verify_probe_scout_dispatch
                    verify_probe_scout_dispatch(run,payload)
                else:
                    from wqb.probe_runtime import verify_probe_dispatch
                    verify_probe_dispatch(run,payloads)
            else:
                attachment, _ = _load(run)
                from wqb.scout_implementation import current_nodes
                for node in current_nodes(attachment['tree']):
                    require_pair_extension(node['pair_receipt']['experiment'])
        except (ValueError, OSError, TypeError, KeyError) as error:
            raise RuntimePaused('current Scout hypothesis boundary: '+str(error)) from error
    identities = [simulation_identity_hash(p['regular'], p['settings']) for p in payloads]
    if not _reserve_identities(Path(row['group_dir']), run.name, identities, submission=True):
        from wqb.cli import read_compact_identity_history
        history = read_compact_identity_history(_shared_directory(Path(row['group_dir'])).parent)
        possible = set((history or {}).get('possible_identities', [])) - set((history or {}).get('identities', []))
        if set(identities) & possible:
            raise RuntimePaused('possible duplicate in account history; additional settings unverified; reconcile before retry')
        raise RuntimePaused('simulation identity already reserved or outcome unknown; reconcile before retry')
    return identities


def record_payload_outcome(run: Path, identities: list[str], response) -> None:
    """Input: member Path/digests/response or None before dispatch. Output: None; retain replay evidence."""
    if not identities:
        return
    row = group_for_run(run)
    directory = _shared_directory(Path(row['group_dir']))
    path = directory / 'simulation_reservations.json'
    with json_lock_transition_guard(directory / 'identity_guard', 5.0, 0.05, 'group identity busy'):
        claims = _read(path)
        for identity in identities:
            if response is None:
                claims[identity]['submission_status'] = 'not_sent'
            else:
                from wqb.client import simulation_response_unknown, usable_simulation_location
                status = ('unknown' if simulation_response_unknown(response) else
                          'rejected_batch_400' if response.status_code == 400 and len(identities) > 1
                          and not response.headers.get('Location') else
                          'rejected_429' if response.status_code == 429 else 'sent')
                claims[identity].update(submission_status=status, status_code=response.status_code,
                                       progress_url=usable_simulation_location(response))
        _write(path, claims)


def account_cooldown_source(run: Path) -> Path | None:
    """Input: child Path. Output: account-shared rate state directory Path, or None for legacy."""
    row = group_for_run(run)
    return _shared_directory(Path(row['group_dir'])) / 'account_cooldown' if row else None


def check_account_cooldown(source: Path, *, submission: bool = False) -> None:
    """Input: shared source Path/POST bool. Output: None or existing rate boundary; GET retains its threshold."""
    from wqb.rate_limit_state import (check_source_retry_authorization, read_rate_limit_state,
        cooldown_is_active, rate_limit_requires_maintenance, RateLimitRecoveryRequired)
    if submission:
        try:
            check_source_retry_authorization(source)
        except RateLimitRecoveryRequired as error:
            error.simulation_submit = True
            raise
        return
    state = read_rate_limit_state(source / 'rate_limit_state.json')
    if state.get('status') == 'invalid':
        raise ValueError('invalid shared cooldown evidence')
    now = datetime.now(timezone.utc).isoformat()
    if cooldown_is_active(state, now) or rate_limit_requires_maintenance(state, now):
        error = RateLimitRecoveryRequired(source, state)
        error.simulation_submit = False
        raise error


def record_account_429(run: Path, response, method: str) -> None:
    """Input: lane Path/actual 429 response/method str. Output: None; retain existing bounded rate policy."""
    from wqb.rate_limit_state import record_rate_limit
    import requests
    source = account_cooldown_source(run)
    if source is None:
        return
    with json_lock_transition_guard(source.parent / 'cooldown_guard', 5.0, 0.05, 'account cooldown busy'):
        record_rate_limit(source, method, requests.HTTPError(response=response), {},
                          datetime.now(timezone.utc).isoformat())


def record_account_progress(run: Path, prior: dict, reason: str) -> None:
    """Input: member Path/pre-request state dict/verified progress reason str. Output: None; reset unchanged evidence."""
    from wqb.rate_limit_state import read_rate_limit_state, reset_rate_limit
    source = account_cooldown_source(run)
    if source is None or prior.get('status') != 'cooldown':
        return
    with json_lock_transition_guard(source.parent / 'cooldown_guard', 5.0, 0.05, 'account cooldown busy'):
        if read_rate_limit_state(source / 'rate_limit_state.json') == prior:
            reset_rate_limit(source, reason, datetime.now(timezone.utc).isoformat())


def authorize_group_retry(run: Path, source: Path, now: str) -> None:
    """Input: lane/source Paths/time str. Output: None; atomically charge one shared recovery before leasing."""
    from wqb.runtime_control import RuntimePaused
    from wqb.rate_limit_state import (authorize_bounded_retry, read_rate_limit_state,
        MAX_CONSECUTIVE_429, bounded_retry_is_authorized, cooldown_is_active)
    row = group_for_run(run)
    if row is None:
        authorize_bounded_retry(source, now)
        return
    group = Path(row['group_dir'])
    with _guard(group):
        require_group_running(run)
        row = read_group(group)
        if row['recoveries_used'] >= row['authority']['max_recoveries']:
            raise RuntimePaused('automatic_recovery_budget_exhausted')
        intent = _read(group / 'group_intent.json')
        _write(group / 'group_intent.json', {**intent, 'recoveries_used': row['recoveries_used'] + 1})
        # Never wait for the POST fence while holding intent; admission briefly takes fence -> intent.
        with json_lock_transition_guard(_shared_directory(group) / 'cooldown_guard', 5.0, 0.05, 'account cooldown busy'):
            authorize_bounded_retry(source, now)
            shared = _shared_directory(group) / 'account_cooldown'
            state = read_rate_limit_state(shared / 'rate_limit_state.json')
            if (source.resolve() != shared.resolve() and state.get('status') == 'cooldown'
                    and int(state.get('consecutive_429_count', 0)) >= MAX_CONSECUTIVE_429 - 1
                    and not cooldown_is_active(state, now) and not bounded_retry_is_authorized(state, now)):
                # Source and account describe the same recovery, not two independent lane credits.
                authorize_bounded_retry(shared, now)


@contextmanager
def group_submission_gate(run: Path, *, fair: bool = False):
    """Input: run Path/actual POST bool. Output: fence context; no quota, identity or retry authority.

    Ready means an active gate caller holding its lane OS lease. Cursor advances once per
    admission, not per payload child. Dead processes lose that lease without a PID/TTL guess.
    No intent lock is held while waiting for a fence, run lock, cooldown or network response.
    """
    from wqb.runtime_control import RuntimePaused
    run = Path(run).absolute()
    row = group_for_run(run)
    if row is None:
        yield
        return
    group = Path(row['group_dir'])
    if not fair:
        with json_lock_transition_guard(group / 'submission_fence',
                SUBMISSION_WAIT_SECONDS, SUBMISSION_POLL_SECONDS, 'group POST fence busy'):
            read_group(group)
            yield
        return
    revision = row['request_revision']
    token = uuid4().hex
    with json_lock_transition_guard(group / f'waiting_{run.name}',
            SUBMISSION_WAIT_SECONDS, SUBMISSION_POLL_SECONDS, 'lane POST admission busy'):
        try:
            with _guard(group):
                require_group_running(run)
                row = read_group(group)
                if row['request_revision'] != revision:
                    raise RuntimePaused('group POST admission revision changed')
                waiting = _live_submission_waiters(group, row, run.name)
                waiting[run.name] = dict(token=token, revision=revision)
                intent = _read(group / 'group_intent.json')
                _write(group / 'group_intent.json', {**intent, 'waiting_submissions': waiting})
            while True:
                require_group_running(run)
                if read_group(group)['request_revision'] != revision:
                    raise RuntimePaused('group POST admission revision changed')
                admitted = False
                try:
                    with json_lock_transition_guard(group / 'submission_fence', 0, 0, 'group POST fence busy'), _account_submission_gate(group):
                        with json_lock_transition_guard(group / 'intent_guard', 0, 0, 'group intent busy'):
                            require_group_running(run)
                            row = read_group(group)
                            if row['request_revision'] != revision:
                                raise RuntimePaused('group POST admission revision changed')
                            waiting = _live_submission_waiters(group, row, run.name)
                            index = _ready_lane_index(row, waiting)
                            admitted = index is not None and row['lanes'][index]['run_id'] == run.name
                            intent = _read(group / 'group_intent.json')
                            if admitted:
                                waiting.pop(run.name)
                                intent['cursor'] = (index + 1) % len(row['lanes'])
                            if admitted or waiting != intent.get('waiting_submissions', {}):
                                _write(group / 'group_intent.json', {**intent, 'waiting_submissions': waiting})
                        if admitted:
                            yield
                            return
                except ValueError as error:
                    if admitted or str(error) not in {'group POST fence busy', 'group intent busy', 'account POST fence busy'}:
                        raise
                # Queue latency is not a failed POST. The group runtime deadline,
                # durable Stop and revision checks above bound this paced wait.
                time.sleep(SUBMISSION_POLL_SECONDS)
        finally:
            with _guard(group):
                intent = _read(group / 'group_intent.json')
                waiting = dict(intent.get('waiting_submissions', {}))
                if waiting.get(run.name, {}).get('token') == token:
                    waiting.pop(run.name)
                    _write(group / 'group_intent.json', {**intent, 'waiting_submissions': waiting})


def discover_group_lane(runs_root: Path, run: Path):
    """Input: owning runs root and explicit lane Paths. Output: existing WorkflowStateDiscovery; no pointer rewrite."""
    from wqb.workflow_state import WorkflowStateDiscovery, load_run_state, diagnose_state_consistency
    root, run = Path(runs_root).resolve(), Path(run).absolute()
    if run.parent != root or group_for_run(run) is None:
        raise ValueError('explicit lane must belong to its owning research group')
    state = load_run_state(run / 'run_state.json')
    if state.run_id != run.name or Path(state.run_dir).resolve() != run.resolve():
        raise ValueError('explicit lane state identity mismatch')
    return WorkflowStateDiscovery(state, run, state.run_id, diagnose_state_consistency(run, state))
