from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import requests

from wqb.recorder import RunRecorder
from wqb.simulator import FAILED as FAILED_SIMULATION_STATES
from wqb.rate_limit_state import cooldown_is_active, read_rate_limit_state, record_rate_limit, reset_rate_limit, check_source_retry_authorization, RateLimitRecoveryRequired


SUPPORTED_ACTIONS = ("reduce_turnover", "increase_decay", "decrease_decay",
                     "change_neutralization", "adjust_truncation", "flip_direction")
NEUTRALIZATIONS = ("SUBINDUSTRY", "INDUSTRY", "SECTOR", "MARKET")
REPAIR_PROGRESS_RETRY_SECONDS = 60
REPAIR_PROGRESS_WAIT_FILE = 'progress_wait.json'
REPAIR_CHECK_MAX_ATTEMPTS = 3


def _iteration_key(root: Path, digest: str) -> str:
    """Input: owning run Path/full sealed digest. Output: task-local short folder key; full identity remains in receipts."""
    from wqb.research_tasks import task_for_root
    return digest[:16] if task_for_root(Path(root).parent) else digest


def _checks_need_recovery(row: dict) -> bool:
    """Input: checked row dict. Output: bool. Keep baseline-pending or otherwise unqualified checks resumable."""
    from wqb.checker import SUBMISSION_ONLY_CHECKS, research_failed_view
    pending = row.get('pending', [])
    names = [item.get('name') if isinstance(item, dict) else item for item in pending]
    return bool(names) and (not research_failed_view(row) or any(name not in SUBMISSION_ONLY_CHECKS for name in names))


class RepairRecoveryPending(RuntimeError):
    """Input: recovery explanation. Output: exception. Mark a known progress URL as safe to resume."""


class RepairPlatformRejected(RuntimeError):
    """A completed platform rejection has no measured Alpha and cannot be replayed."""


class RepairResultUnknown(RepairRecoveryPending):
    def __init__(self, source_run_dir: str) -> None:
        """Input: bound source str. Output: typed exception. Isolate a submitted poll404, never replay POST."""
        super().__init__('Submitted repair result unavailable; no automatic resubmission')
        self.source_run_dir = source_run_dir


class RepairWindowUnscorable(RepairRecoveryPending):
    def __init__(self, source_run_dir: str) -> None:
        super().__init__('Completed Alpha PNL window conflicts; no comparable result or resubmission')
        self.source_run_dir=source_run_dir


class RepairRateLimited(RepairRecoveryPending):
    def __init__(self, retry_at: str, source_run_dir: str) -> None:
        """Input: retry timestamp and source path. Output: exception. Carry bounded cooldown evidence."""
        super().__init__(f"repair rate limited until {retry_at}")
        self.retry_at = retry_at
        self.source_run_dir = source_run_dir


class RepairProgressPending(RepairRecoveryPending):
    def __init__(self, next_poll_at: str, source_run_dir: str, phase: str = 'poll') -> None:
        """Input: ISO wake str, source directory str, phase str. Output: exception. Preserve scheduled GET recovery, not a429."""
        super().__init__(f"existing repair {phase} recovery waits until {next_poll_at}; no simulation resubmission")
        self.next_poll_at = next_poll_at
        self.source_run_dir = source_run_dir


def _record_progress_wait(subrun: Path, variant: dict, exc: Exception, phase: str, *, measurement=None) -> RepairProgressPending:
    """Input: source Path, identity dict, exception, phase str. Output: wait exception. Persist sanitized bounded GET recovery evidence."""
    from wqb.runtime_control import _write
    response = getattr(exc, 'response', None)
    retry_after = response.headers.get('Retry-After') if response is not None else None
    try:
        from wqb.simulation_request_policy import retry_after_seconds
        delay = max(REPAIR_PROGRESS_RETRY_SECONDS, retry_after_seconds(str(retry_after or 0)))
    except requests.exceptions.InvalidHeader:
        delay = REPAIR_PROGRESS_RETRY_SECONDS
    wake = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
    evidence = {'expression_hash': variant['expression_hash'], 'next_poll_at': wake,
                'phase': phase, 'error_type': type(exc).__name__,
                'http_status': response.status_code if response is not None else None}
    if measurement is not None:
        evidence.update(measurement)
    _write(subrun / REPAIR_PROGRESS_WAIT_FILE, evidence)
    RunRecorder(subrun).append_jsonl('simulation_events.jsonl', {'event': 'PROGRESS_WAIT', **evidence})
    return RepairProgressPending(wake, str(subrun), phase)


def _classify_get_failure(subrun: Path, variant: dict, exc: Exception, phase: str, *, alpha_id=None) -> RepairRecoveryPending:
    """Input: source Path, identity dict, GET/auth exception and phase str. Output: recoverable exception, or raise terminal error."""
    if isinstance(exc, requests.exceptions.JSONDecodeError):
        raise RuntimeError(f'repair {phase} invalid JSON payload; preserve submitted identity') from exc
    response = getattr(exc, 'response', None)
    status = response.status_code if response is not None else None
    if status == 429:
        state = record_rate_limit(subrun, 'repair_' + phase, exc, variant, datetime.now(timezone.utc).isoformat())
        return RepairRateLimited(str(state['retry_at']), str(subrun))
    if status == 404 and phase == 'poll':
        from wqb.repair_unknown import record_unknown
        record_unknown(subrun, variant['parent_alpha_id'], variant['parent_expression_hash'])
        return RepairResultUnknown(str(subrun))
    if status is not None and 400 <= status < 500:
        raise RuntimeError(f'repair {phase} terminal HTTP {status}; preserve submitted identity') from exc
    # The shared PNL window reader deliberately raises a typed local pending
    # RequestException even for HTTP 200. Only a readiness/transport deadline
    # for the exact already-completed Alpha may use bounded read-only recovery.
    # Malformed evidence, cache errors, foreign identity and generic request
    # failures are not transient and must still block.
    reason = getattr(exc, 'measurement_reason', None)
    if (phase == 'check' and status is None and isinstance(alpha_id, str) and alpha_id
            and getattr(exc, 'measurement_window_pending', False) is True
            and getattr(exc, 'alpha_id', None) == alpha_id
            and isinstance(reason, str) and reason in {'total deadline exhausted', 'GET attempts exhausted',
                'GET exceeded total deadline', 'PNL not ready within bounded attempts/deadline',
                'PNL not ready'}):
        recorder = RunRecorder(subrun)
        attempts = 1 + sum(
            event.get('event') in {'PROGRESS_WAIT', 'MEASUREMENT_WAIT_EXHAUSTED'}
            and event.get('expression_hash') == variant['expression_hash']
            and event.get('alpha_id') == alpha_id
            and event.get('measurement_attempts') is not None
            for event in recorder.read_jsonl('simulation_events.jsonl'))
        measurement = dict(alpha_id=alpha_id, measurement_reason=reason,
                           measurement_attempts=attempts)
        if attempts >= REPAIR_CHECK_MAX_ATTEMPTS:
            recorder.append_jsonl('simulation_events.jsonl', {
                'event': 'MEASUREMENT_WAIT_EXHAUSTED',
                'expression_hash': variant['expression_hash'], **measurement})
            raise RepairRecoveryPending('Existing Alpha measurement window remains pending after bounded recovery; no resubmission') from exc
        return _record_progress_wait(subrun, variant, exc, phase, measurement=measurement)
    if not isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)) and status not in {500, 502, 503, 504}:
        diagnostic = ''
        if (phase == 'check' and alpha_id and getattr(exc,'measurement_window_pending',False) is True
                and getattr(exc,'alpha_id',None) == alpha_id and isinstance(reason,str)
                and reason in {'invalid Alpha or local cache','invalid request timeout',
                               'PNL response byte budget exceeded','invalid PNL response or cache write'}):
            diagnostic = ': measurement window ' + reason
        raise RuntimeError(f'repair {phase} non-transient {type(exc).__name__}{diagnostic}; preserve submitted identity') from exc
    return _record_progress_wait(subrun, variant, exc, phase)


def _digest(value: Any) -> str:
    """Input: JSON-serializable value. Output: SHA256 hex string. Identify an immutable repair plan."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def recover_parent_settings(root: Path, parent: dict[str, Any], client) -> dict[str, Any]:
    """Input: run Path, checked parent dict, authenticated bounded client. Output: copy with verified platform settings."""
    identity = {key: parent.get(key) for key in ("alpha_id", "expression", "expression_hash")}
    if not all(isinstance(value, str) and value for value in identity.values()):
        raise ValueError("parent settings recovery requires checked identity and expression")
    if not identity["alpha_id"].isalnum():
        raise ValueError("invalid platform alpha identity")
    path = root / "runtime" / "parent_settings" / (_digest(identity) + ".json")
    if path.exists():
        evidence = json.loads(path.read_text(encoding="utf-8"))
        if evidence.get("identity") != identity:
            raise ValueError("parent settings evidence identity changed")
    else:
        if client is None:
            raise FileNotFoundError("verified parent settings cache unavailable")
        remote = client.get_json("/alphas/" + identity["alpha_id"])
        if remote.get("id") != identity["alpha_id"] or (remote.get("regular") or {}).get("code") != identity["expression"]:
            raise ValueError("platform parent identity or expression mismatch")
        evidence = {"identity": identity, "settings": remote.get("settings"),
                    "endpoint": "/alphas/" + identity["alpha_id"],
                    "captured_at": datetime.now(timezone.utc).isoformat()}
        if not isinstance(evidence["settings"], dict) or not evidence["settings"]:
            raise ValueError("platform parent settings missing")
        from wqb.runtime_control import _write
        _write(path, evidence)
    if not isinstance(evidence.get("settings"), dict) or not evidence["settings"]:
        raise ValueError("invalid cached parent settings")
    return {**parent, "settings": evidence["settings"], "settings_source": str(path)}


def _planned_variants(parent: dict[str, Any], actions: list[dict[str, Any]], maximum: int) -> list[dict[str, Any]]:
    """Input: checked parent, optimizer actions and cap. Output: local bounded simulation variants."""
    expression = parent.get("expression")
    settings = parent.get("settings")
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError("repair parent expression is required")
    if not isinstance(settings, dict) or not settings:
        raise ValueError("repair parent settings are required")
    if type(maximum) is not int or maximum < 1 or maximum > 8:
        raise ValueError("repair budget must be 1..8")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for action in actions:
        kind = action.get("action_type", "")
        if kind not in SUPPORTED_ACTIONS:
            continue
        next_settings = dict(settings)
        next_expression = expression
        if kind in {"reduce_turnover", "increase_decay"}:
            next_settings["decay"] = min(32, max(2, int(settings.get("decay", 0)) * 2))
        elif kind == "decrease_decay":
            next_settings["decay"] = max(0, int(settings.get("decay", 0)) // 2)
        elif kind == "change_neutralization":
            old = str(settings.get("neutralization", "SUBINDUSTRY"))
            next_settings["neutralization"] = NEUTRALIZATIONS[(NEUTRALIZATIONS.index(old) + 1) % len(NEUTRALIZATIONS)] if old in NEUTRALIZATIONS else "INDUSTRY"
        elif kind == "adjust_truncation":
            next_settings["truncation"] = min(0.15, round(float(settings.get("truncation", 0.08)) + 0.02, 3))
        elif kind == "flip_direction":
            next_expression = f"-({expression})"
        identity = _digest([next_expression, next_settings])
        if identity == _digest([expression, settings]) or identity in seen:
            continue
        seen.add(identity)
        rows.append({"expression": next_expression, "settings": next_settings, "expression_hash": identity,
                     "parent_alpha_id": parent["alpha_id"], "parent_expression_hash": parent["expression_hash"],
                     "repair_action": kind})
        if len(rows) >= maximum:
            break
    if not rows:
        raise ValueError("no supported, non-duplicate repair action for parent")
    return rows



def _adaptive_observation(root, parent, variant, row):
    """Rebuild the actual measured context, including when reusing a checked journal."""
    from wqb.research_seed_stage import normalize_measured_row
    keys = ('expression','settings','expression_hash','parent_alpha_id','parent_expression_hash')
    if (row.get('status') != 'CHECKED' or not row.get('alpha_id')
            or any(row.get(key) != variant.get(key) for key in keys)):
        raise RepairRecoveryPending('Repair checked Alpha does not match the sealed variant')
    observed = normalize_measured_row({key:value for key,value in row.items()
        if key not in ('test_period','measurement_period','measurement_scope')}, Path(root).name)
    if (observed.get('test_period') is None or observed['test_period'] != parent.get('test_period')
            or observed.get('measurement_scope') != parent.get('measurement_scope')):
        raise RepairRecoveryPending('Repair actual measurement window differs from the selected parent or is missing')
    return observed

class RepairRuntimeExecutor:
    supports_durable_recovery = True
    supports_plan_preparation = True

    def __init__(self, config: dict[str, Any], *, enable_live_api: bool = False) -> None:
        """Input: config and live authorization. Output: executor. Hold scoped repair settings."""
        self.config = dict(config)
        self.enable_live_api = enable_live_api

    def prepare(self, root: Path, parent: dict, history: list[dict], allowance: int) -> dict:
        """Input: run Path, measured parent/history and allowance int. Output: frozen deterministic search plan."""
        manifest_path = Path(root) / 'run_manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
        if manifest.get('start_snapshot', {}).get('research_policy', {}).get('deterministic_repair') is True:
            from wqb.runtime_control import check_submission_allowed
            from wqb.repair_search import prepare_persisted_search
            check_submission_allowed()
            return prepare_persisted_search(root, parent, history, allowance)
        raise ValueError('model-driven Repair is retired; historical runs cannot resume')

    def __call__(self, root: Path, parent: dict[str, Any], actions: list[dict[str, Any]], maximum: int) -> list[dict[str, Any]]:
        """Input: run, checked parent, actions, cap. Output: checked child rows. Recover by durable submit identity."""
        from wqb.research_retirement import retirement_boundary
        boundary = retirement_boundary(Path(root))
        if boundary is not None:
            raise ValueError(boundary['pause_reason'])
        if any(isinstance(action, dict) and 'ai_plan' in action for action in actions):
            raise ValueError('model-driven Repair payload is retired')
        original_plan = actions[0].get('repair_plan') if len(actions) == 1 else None
        existing_only = any(a.get('existing_submission_only') is True for a in actions if isinstance(a, dict))
        completed_only = any(a.get('completed_alpha_only') is True for a in actions if isinstance(a, dict))
        existing_only = existing_only or completed_only
        if original_plan is not None:
            from wqb.repair_policy import verify_consumed_plan
            verify_consumed_plan(Path(root), original_plan)
        if not self.enable_live_api:
            raise ValueError("live repair API permission is required")
        subrun = Path(root) / "stages" / "repair" / "parents" / (str(parent["alpha_id"]) + "-" + str(parent["expression_hash"])[:12])
        unknown_source = subrun if original_plan is None else subrun / 'iterations' / _iteration_key(root, str(original_plan.get('evidence_digest', '')))
        if (unknown_source / 'result_unknown.json').exists():
            from wqb.runtime_control import check_submission_allowed
            from wqb.repair_unknown import quarantine_source
            check_submission_allowed()
            if original_plan is not None:
                from wqb.repair_policy import verify_consumed_plan
                verify_consumed_plan(Path(root), original_plan)
            bound = {'parent_alpha_id': parent['alpha_id'], 'parent_expression_hash': parent['expression_hash'],
                'phase': 'result_unknown', 'source_run_dir': str(unknown_source), 'max_simulations': maximum,
                'legacy': original_plan is None, 'plan': original_plan}
            if quarantine_source(Path(root), bound) is None:
                raise ValueError('Repair result-unknown source changed')
            raise RepairResultUnknown(str(unknown_source))
        now = datetime.now(timezone.utc).isoformat()
        rate_state = read_rate_limit_state(subrun / "rate_limit_state.json")
        if cooldown_is_active(rate_state, now):
            raise RepairRateLimited(str(rate_state["retry_at"]), str(subrun))
        if not parent.get("settings") and self.config.get("allow_parent_settings_recovery") is True:
            from wqb import cli
            from wqb.runtime_control import check_submission_allowed
            check_submission_allowed()
            cli.require_readiness_gate(**cli._live_gate_kwargs(
                dict(self.config, max_alphas_per_round=30), Path(root)))
            try:
                parent = recover_parent_settings(Path(root), parent, None)
            except FileNotFoundError:
                try:
                    check_source_retry_authorization(subrun)
                except RateLimitRecoveryRequired as exc:
                    raise RepairRateLimited(exc.retry_at, exc.source_run_dir) from exc
                try:
                    recovery_client = cli.build_client({**self.config, "max_retries": 0, "request_timeout_seconds": 20})
                    recovery_client.authenticate()
                    parent = recover_parent_settings(Path(root), parent, recovery_client)
                except requests.exceptions.RequestException as exc:
                    response = getattr(exc, "response", None)
                    if getattr(response, "status_code", 0) == 429:
                        state = record_rate_limit(subrun, "repair_parent_settings", exc, {}, now)
                        raise RepairRateLimited(str(state["retry_at"]), str(subrun)) from exc
                    raise RepairRecoveryPending("parent settings recovery can safely retry; no simulation submitted") from exc
        search_plan = actions[0].get('repair_plan') if len(actions) == 1 else None
        if search_plan is not None:
            from wqb.repair_policy import verify_consumed_plan
            verify_consumed_plan(Path(root), search_plan)
            if search_plan.get('status') not in {'validated', 'consumed'} or len(search_plan.get('variants', [])) != 1:
                raise ValueError('Repair search plan is not validated')
            variants = search_plan['variants']
            if any(row.get('parent_alpha_id') != parent['alpha_id'] or
                   row.get('parent_expression_hash') != parent['expression_hash'] for row in variants):
                raise ValueError('Repair search plan parent mismatch')
            subrun = subrun / 'iterations' / _iteration_key(root, str(search_plan['evidence_digest']))
        else:
            variants = _planned_variants(parent, actions, maximum)
        from wqb import cli

        recorder = RunRecorder(subrun)
        plan_file = subrun / "repair_plan.json"
        plan = {"parent_alpha_id": parent["alpha_id"], "parent_expression_hash": parent["expression_hash"],
                "maximum": maximum, "variants": variants}
        if plan_file.exists():
            if json.loads(plan_file.read_text(encoding="utf-8")) != plan:
                raise ValueError("persistent repair plan differs from current parent, actions or budget")
        else:
            plan_file.write_text(json.dumps(plan, sort_keys=True), encoding="utf-8")
            for variant in variants:
                recorder.append_jsonl("planned_candidates.jsonl", variant)
        if search_plan is not None:
            from wqb.runtime_control import _write
            receipt_path = Path(search_plan['receipt_path'])
            if not receipt_path.resolve().is_relative_to((Path(root) / 'runtime/repair_decisions').resolve()):
                raise ValueError('Repair search receipt outside bound run')
            saved = json.loads(receipt_path.read_text(encoding='utf-8'))
            if {k: v for k, v in saved.items() if k != 'status'} != {k: v for k, v in search_plan.items() if k != 'status'}:
                raise ValueError('Repair search receipt changed before consumption')
            if saved['status'] != 'consumed':
                saved['status'] = 'consumed'
                _write(receipt_path, saved)
                search_plan['status'] = 'consumed'
        conflict_attempt=None
        if search_plan is not None:
            from wqb.repair_unknown import window_conflict_source,WINDOW_CONFLICT_FILE
            conflict_attempt=dict(parent_alpha_id=parent['alpha_id'],parent_expression_hash=parent['expression_hash'],
                phase='ready',legacy=False,plan=search_plan,actions=[{'repair_plan':search_plan}],
                max_simulations=maximum,source_run_dir=str(subrun),children=[])
            if (subrun/WINDOW_CONFLICT_FILE).exists():
                if window_conflict_source(Path(root),conflict_attempt) is None:
                    raise ValueError('persisted Repair window conflict evidence changed')
                raise RepairWindowUnscorable(str(subrun))
        now = datetime.now(timezone.utc).isoformat()
        rate_state = read_rate_limit_state(subrun / "rate_limit_state.json")
        if cooldown_is_active(rate_state, now):
            raise RepairRateLimited(str(rate_state["retry_at"]), str(subrun))
        gate_config = dict(self.config, max_alphas_per_round=30,
            region=str(parent['settings'].get('region', self.config.get('region', 'USA'))),
            universe=str(parent['settings'].get('universe', self.config.get('universe', 'TOP3000'))),
            delay=int(parent['settings'].get('delay', self.config.get('delay', 1))))
        # Probe Start binds a measured observation receipt, not a prebuilt
        # exploration tree. Authenticate that owning contract before Repair.
        # The shared reservation gate separately checks the exact POST intent.
        manifest_path = Path(root) / 'run_manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
        if 'probe_preparation_sha256' in manifest.get('start_snapshot', {}):
            _require_probe_repair_readiness(Path(root), subrun, gate_config, search_plan)
        else:
            cli.require_readiness_gate(**cli._live_gate_kwargs(gate_config, subrun))
        wait_path = subrun / REPAIR_PROGRESS_WAIT_FILE
        if wait_path.exists():
            wait = json.loads(wait_path.read_text(encoding='utf-8'))
            if wait.get('expression_hash') not in {row['expression_hash'] for row in variants}:
                raise ValueError('repair progress wait identity differs from persistent plan')
            if datetime.now(timezone.utc) < datetime.fromisoformat(wait['next_poll_at']):
                raise RepairProgressPending(wait['next_poll_at'], str(subrun), wait.get('phase', 'poll'))
        if (subrun / 'result_unknown.json').exists():
            from wqb.repair_unknown import record_unknown
            record_unknown(subrun, parent['alpha_id'], parent['expression_hash'])
            raise RepairResultUnknown(str(subrun))
        client = cli.build_client({**self.config, 'max_retries': 0, 'request_timeout_seconds': 20})
        from wqb.research_group import group_for_run
        group = group_for_run(Path(root))
        adaptive = bool(group and group.get('scout_fork_limit') is not None)
        if adaptive:
            # A later measured arm must satisfy the same identity/window contract
            # as Scout. Never rely on the inherited parent period alone.
            client.measurement_window_required = True
        checked = {row.get("expression_hash"): row for row in recorder.read_jsonl("all_alphas.jsonl")
                   if not _checks_need_recovery(row)}
        if adaptive:
            for variant in variants:
                if variant['expression_hash'] in checked:
                    row = checked[variant['expression_hash']]
                    if _adaptive_observation(root,parent,variant,row) != row:
                        raise RepairRecoveryPending('Repair stored measurement context changed')
        pending_variant = next((row for row in variants if row['expression_hash'] not in checked), None)
        if pending_variant is None:
            return [checked[row['expression_hash']] for row in variants]
        try:
            check_source_retry_authorization(subrun)
            client.authenticate()
        except RateLimitRecoveryRequired as exc:
            raise RepairRateLimited(exc.retry_at, exc.source_run_dir) from exc
        except requests.exceptions.RequestException as exc:
            raise _classify_get_failure(subrun, pending_variant, exc, 'authentication') from exc
        events = recorder.read_jsonl("simulation_events.jsonl")
        for variant in variants:
            identity = variant["expression_hash"]
            if identity in checked:
                continue
            prior = [event for event in events if event.get("expression_hash") == identity]
            rejected = next((event for event in reversed(prior) if event.get('event') == 'ERROR'), None)
            if rejected is not None:
                raise RepairPlatformRejected(rejected.get('message', 'repair rejected by platform'))
            submitted = next((event for event in reversed(prior) if event.get("event") == "SUBMITTED"), None)
            if submitted is None:
                if existing_only:
                    raise RepairRecoveryPending('existing submitted progress required; no resubmission')
                submission_events = [event for event in prior if event.get('event') in {
                    'SUBMIT_INTENT', 'SUBMITTED', 'RATE_LIMITED', 'LOCAL_SUBMISSION_REJECTED'}]
                if submission_events and submission_events[-1].get("event") not in {"RATE_LIMITED", "LOCAL_SUBMISSION_REJECTED"}:
                    raise RuntimeError("repair recovery requires reconciliation of uncertain submission")
                try:
                    check_source_retry_authorization(subrun)
                except RateLimitRecoveryRequired as exc:
                    raise RepairRateLimited(exc.retry_at, exc.source_run_dir) from exc
                recorder.append_jsonl("simulation_events.jsonl", {"event": "SUBMIT_INTENT", **variant})
                from wqb.runtime_control import check_submission_allowed, RuntimePaused
                try:
                    check_submission_allowed()
                    url = cli.submit_simulation(client, cli.simulation_payload(variant["settings"], variant["expression"]))
                except RateLimitRecoveryRequired as exc:
                    recorder.append_jsonl("simulation_events.jsonl", {"event": "LOCAL_SUBMISSION_REJECTED", **variant})
                    raise RepairRateLimited(exc.retry_at, exc.source_run_dir) from exc
                except RuntimePaused:
                    recorder.append_jsonl('simulation_events.jsonl', {'event': 'LOCAL_SUBMISSION_REJECTED', **variant})
                    raise
                except Exception as exc:
                    response = getattr(exc, "response", None)
                    if isinstance(exc, requests.exceptions.HTTPError) and cli.definitive_submission_rejection(exc) and response.status_code == 400:
                        from wqb.submission_attempts import platform_validation_rejection
                        category = platform_validation_rejection(exc) or 'request'
                        message = 'Repair simulation rejected (HTTP 400: ' + category + ')'
                        recorder.append_jsonl('simulation_events.jsonl', {**variant, 'event': 'ERROR', 'message': message})
                        recorder.append_jsonl('run_errors.jsonl', dict(stage='repair_submit', status_code=400,
                            message=message, expression_hash=identity))
                        raise RepairPlatformRejected(message) from exc
                    if isinstance(exc, requests.exceptions.HTTPError) and getattr(response, "status_code", 0) == 429:
                        rate_state = record_rate_limit(subrun, "repair_submit", exc, variant, datetime.now(timezone.utc).isoformat())
                        recorder.append_jsonl("simulation_events.jsonl", {"event": "RATE_LIMITED", **variant})
                        raise RepairRateLimited(str(rate_state["retry_at"]), str(subrun)) from exc
                    raise RuntimeError("repair recovery requires reconciliation of uncertain submission") from exc
                reset_rate_limit(subrun, "repair_submission_accepted", datetime.now(timezone.utc).isoformat())
                submitted = {"event": "SUBMITTED", "progress_url": url, **variant}
                recorder.append_jsonl("simulation_events.jsonl", submitted)
                events.append(submitted)
            completed = next((event for event in reversed(prior) if event.get('event') == 'SIMULATION_COMPLETED'), None)
            if completed_only and completed is None:
                raise RepairRecoveryPending('existing completed Alpha required; no poll or resubmission')
            phase = 'poll'
            try:
                check_source_retry_authorization(subrun)
                if completed is not None:
                    alpha_id = completed['alpha_id']
                else:
                    progress = cli.poll_simulation(client, str(submitted["progress_url"]), max_retry_after_polls=0)
                    if str(progress.get('status', '')).strip().upper() in FAILED_SIMULATION_STATES:
                        from wqb.research_task_report import _clean
                        reason = _clean(str(progress.get('message') or 'Repair simulation failed'))[:500]
                        recorder.append_jsonl('simulation_events.jsonl', {**variant, 'event': 'ERROR', 'message': reason})
                        recorder.append_jsonl('run_errors.jsonl', dict(stage='repair_poll',
                            status_code='SIMULATION_ERROR', message=reason, expression_hash=identity))
                        raise RepairPlatformRejected(reason)
                    alpha_id = cli.extract_alpha_id(progress)
                    recorder.append_jsonl('simulation_events.jsonl', {'event': 'SIMULATION_COMPLETED', 'alpha_id': alpha_id, **variant})
                phase = 'check'
                if getattr(client, 'measurement_window_required', False) is True:
                    matched = cli._match_frozen_inflight(client, [variant], [alpha_id])
                    if not matched:
                        raise RepairRecoveryPending('Repair result identity differs from submitted expression/settings')
                    summary = cli.fetch_check_summary(client, alpha_id, alpha_detail=matched[0][2])
                else:
                    summary = cli.fetch_check_summary(client, alpha_id)
                if summary.alpha_id != alpha_id:
                    raise RepairRecoveryPending('Repair check returned a different Alpha identity')
                from wqb.submission_routes import bind_route_fields
                summary=bind_route_fields(summary,variant)
            except RateLimitRecoveryRequired as exc:
                raise RepairRateLimited(exc.retry_at, exc.source_run_dir) from exc
            except requests.exceptions.RequestException as exc:
                if (phase=='check' and conflict_attempt is not None
                        and getattr(exc,'alpha_id',None)==alpha_id
                        and getattr(exc,'measurement_reason',None)=='verified PNL date conflict'
                        and isinstance(getattr(exc,'window_conflict_payload',None),dict)):
                    from wqb.repair_unknown import record_window_conflict
                    payload=exc.window_conflict_payload
                    record_window_conflict(Path(root),conflict_attempt,payload['alpha_detail'],payload['pnl_recordset'])
                    raise RepairWindowUnscorable(str(subrun)) from exc
                raise _classify_get_failure(subrun, variant, exc, phase, alpha_id=alpha_id if phase == 'check' else None) from exc
            reset_rate_limit(subrun, 'repair_checked', datetime.now(timezone.utc).isoformat())
            if wait_path.exists():
                from wqb.runtime_control import _write
                _write(wait_path, {'expression_hash': identity, 'next_poll_at': '1970-01-01T00:00:00+00:00', 'phase': 'completed'})
            row = {**variant, "alpha_id": alpha_id, "status": "CHECKED", "hard_pass": summary.hard_pass,
                   "metrics": summary.metrics, "failed": [item.name for item in summary.failed],
                   "pending": [item.name for item in summary.pending],
                   "warnings": [item.name for item in summary.warnings]}
            if adaptive:
                row = _adaptive_observation(root,parent,variant,row)
            if _checks_need_recovery(row):
                from wqb.runtime_control import _read, _write
                check_path = subrun / 'pending_checks' / (_digest([identity, alpha_id]) + '.json')
                prior_check = _read(check_path)
                if not prior_check:
                    legacy_check = _read(subrun / 'pending_checks.json')
                    if legacy_check.get('expression_hash') == identity and legacy_check.get('alpha_id') == alpha_id:
                        prior_check = legacy_check
                if prior_check and prior_check.get('expression_hash') != identity:
                    raise ValueError('pending check identity changed')
                attempts = int(prior_check.get('attempts', 0)) + 1
                _write(check_path, {'expression_hash': identity, 'alpha_id': alpha_id,
                                    'attempts': attempts, 'pending': row['pending']})
                recorder.append_jsonl('simulation_events.jsonl', {'event': 'CHECK_PENDING', 'alpha_id': alpha_id,
                                                                 'expression_hash': identity, 'attempts': attempts})
                if attempts >= REPAIR_CHECK_MAX_ATTEMPTS:
                    raise RepairRecoveryPending('Existing Alpha checks remain pending after bounded recovery; no resubmission')
                raise _record_progress_wait(subrun, variant, RuntimeError('checks_pending'), 'check')
            from wqb.repair_policy import benchmark_resource_run
            row.update(cli.benchmark_fields_for_record(row, knowledge_root=self.config.get("knowledge_root", cli.default_knowledge_root()),
                                                       run_dir=benchmark_resource_run(Path(root), subrun), consumer="triage"))
            recorder.append_jsonl("all_alphas.jsonl", row)
            recorder.append_jsonl("simulation_events.jsonl", {"event": "CHECKED", "alpha_id": alpha_id, **variant})
            checked[identity] = row
        return [checked[variant["expression_hash"]] for variant in variants]


def _require_probe_repair_readiness(run, output, config, plan):
    """Authenticate the ordinary probe Start, measured lineage and consumed plan.

    No historical tree can stand in for the probe receipt. The actual submit
    boundary still requires the scheduler journal and fresh exact POST intent.
    """
    import os
    from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV, check_submission_allowed
    from wqb.scout_rounds import _authority
    from wqb.tree_runtime import verify_adaptive_import
    from wqb.repair_policy import verify_consumed_plan
    from wqb.run_readiness import ReadinessReport, ReadinessIssue, write_readiness_reports
    from wqb.cli import ReadinessGateError
    run=Path(run).absolute()
    issues=[]
    try:
        if (os.environ.get(CONTROL_ENV)!=str(run) or not os.environ.get(DEADLINE_ENV)
                or Path(config['active_workflow_run_dir']).resolve()!=run.resolve()):
            raise ValueError('probe Repair readiness lacks owned runtime')
        check_submission_allowed()
        _,_,_,frozen=_authority(run)
        _,view=verify_adaptive_import(run,require_publication=False)
        if frozen.get('deterministic_probe') is not True or view.get('incumbent') is None:
            raise ValueError('probe Repair requires a measured incumbent under original Start')
        manifest=json.loads((run/'run_manifest.json').read_text(encoding='utf-8'))
        if (manifest['run_id']!=run.name
                or Path(manifest['knowledge_root']).resolve()!=Path(config['knowledge_root']).resolve()
                or any(manifest['selected_scope'][key]!=config[key] for key in ('region','delay','universe'))):
            raise ValueError('probe Repair readiness scope or knowledge origin changed')
        receipt=verify_consumed_plan(run,plan)
        if receipt.get('status')!='consumed' or len(receipt.get('variants',[]))!=1:
            raise ValueError('probe Repair requires a consumed single-variant plan')
    except (OSError, ValueError, KeyError, TypeError) as error:
        issues.append(ReadinessIssue('block','invalid_probe_repair_context',str(error),str(run),
                                     'Restore the owning probe/Repair receipts.'))
    report=ReadinessReport('research',datetime.now(timezone.utc).isoformat(),not issues,bool(issues),issues)
    json_path,markdown_path=write_readiness_reports(Path(output),report)
    if report.blocked:
        raise ReadinessGateError('Probe Repair readiness blocked',json_path,markdown_path)


def verify_probe_repair_dispatch(run,payload):
    """Only a deterministic, consumed Repair journal may submit after probe Scout."""
    import os
    from wqb.runtime_control import CONTROL_ENV,DEADLINE_ENV
    from wqb.scout_rounds import _authority
    from wqb.tree_runtime import verify_adaptive_import
    from wqb.semantic_compilation import _safe
    from wqb.research_group import _read
    from wqb.repair_policy import verify_consumed_plan
    from wqb.generator import simulation_payload
    run=Path(run).absolute()
    if os.environ.get(CONTROL_ENV)!=str(run) or not os.environ.get(DEADLINE_ENV):
        raise ValueError('probe Repair reservation lacks owned runtime')
    _,_,_,config=_authority(run)
    _,view=verify_adaptive_import(run,require_publication=False)
    if config.get('deterministic_probe') is not True or view.get('incumbent') is None:
        raise ValueError('probe Repair lacks measured incumbent')
    receipt=_read(_safe(run,'stages/repair/repair_execution.json'))
    if receipt.get('run_id')!=run.name:raise ValueError('Repair scheduler owner changed')
    matches=[]
    for attempt in receipt.get('attempts',[]):
        plan=attempt.get('plan',{})
        variants=plan.get('variants',[])
        if (attempt.get('phase') not in ('ready','waiting') or attempt.get('legacy') is not False
                or attempt.get('max_simulations')!=1 or len(variants)!=1):
            continue
        variant=variants[0]
        if payload==simulation_payload(variant['settings'],variant['expression']):
            matches.append((attempt,plan,variant))
    if len(matches)!=1:raise ValueError('no unique deterministic Repair reservation')
    attempt,plan,variant=matches[0]
    saved=verify_consumed_plan(run,plan)
    if saved.get('status')!='consumed':
        raise ValueError('Repair plan was not consumed before POST')
    aid=variant['parent_alpha_id'];parent=variant['parent_expression_hash']
    if aid!=attempt['parent_alpha_id'] or parent!=attempt['parent_expression_hash']:
        raise ValueError('Repair parent changed')
    from wqb.repair_frontier import enabled
    if enabled(run):
        from wqb.repair_scheduler import _frontier_state,_root_parent_key
        original={k:v for k,v in view['incumbent'].items() if k!='benchmark_label'}
        key=[original['alpha_id'],original['expression_hash']]
        if _root_parent_key(attempt)!=key:raise ValueError('Repair frontier root differs from measured Scout incumbent')
        attempts=[a for a in receipt['attempts'] if _root_parent_key(a)==key]
        state=_frontier_state(run,original,attempts)
        if 'deferred_progress' in attempt:raise ValueError('deferred Repair original submission cannot POST again')
        current=(state['dispatch_inputs'][attempts.index(attempt)]['parent'] if 'dispatch_inputs' in state else state['parent'])
        if current is None or (current['alpha_id'],current['expression_hash'])!=(aid,parent):
            raise ValueError('Repair frontier reservation parent changed')
    sub=_safe(run,'stages/repair/parents/'+aid+'-'+parent[:12]+'/iterations/'+_iteration_key(run,plan['evidence_digest']))
    expected=dict(parent_alpha_id=aid,parent_expression_hash=parent,maximum=1,variants=[variant])
    if _read(_safe(sub,'repair_plan.json'))!=expected:
        raise ValueError('Repair execution plan changed')
    journal=_safe(sub,'simulation_events.jsonl')
    if not journal.is_file():raise ValueError('Repair submit intent missing')
    events=RunRecorder(sub).read_jsonl('simulation_events.jsonl')
    prior=[e for e in events if e.get('expression_hash')==variant['expression_hash']]
    if (not prior or prior[-1]!=dict(event='SUBMIT_INTENT',**variant)
            or any(e.get('event') in ('SUBMITTED','CHECKED','ERROR') for e in prior[:-1])):
        raise ValueError('Repair submission is not a fresh exact intent')
    return True
