from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from wqb.rate_limit_state import (
    bounded_retry_is_authorized,
    MAX_CONSECUTIVE_429,
    cooldown_is_active,
    rate_limit_requires_maintenance,
    read_rate_limit_state,
)
from wqb.research_workflow import stage_budget_summary
from wqb.stage_outcomes import research_outcome
from wqb.submission_attempts import uncertain_submission_hashes
from wqb.workflow_events import append_workflow_event
from wqb.workflow_stage_adapters import import_scout_seed_artifacts


SOURCE_BINDING_RELATIVE_PATH = Path("stages") / "scout_seed" / "source_bridge_binding.json"
@dataclass(frozen=True)
class SourceBridgeDecision:
    """Input: source bridge fields. Output: immutable decision. Explain the next source recovery action."""

    action: str
    reason: str
    source_run_id: str = ""
    source_run_dir: str = ""
    evidence_paths: list[str] | None = None
    metadata: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Input: decision. Output: dict. Serialize source bridge decision for CLI and Console."""
        row = asdict(self)
        row["evidence_paths"] = list(self.evidence_paths or [])
        row["metadata"] = dict(self.metadata or {})
        return row


def active_run_needs_scout_seed_candidates(summary: dict[str, Any]) -> bool:
    """Input: workflow summary. Output: bool. Detect the paused missing-candidate bridge state."""
    return (
        bool(summary.get("active"))
        and str(summary.get("status", "")) == "paused"
        and str(summary.get("current_stage", "")) == "scout_seed"
        and any(marker in str(summary.get("pause_reason", ""))
                for marker in ("candidates.csv", "checked research results"))
    )


def _candidate_file_valid(source: Path) -> bool:
    """Input: source run dir. Output: bool. Check candidate file existence before audited import."""
    path = source / "candidates.csv"
    if not path.exists() or not path.is_file():
        return False
    try:
        with path.open("r", encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file)
            required = {"alpha_id", "expression_hash"}
            if not required.issubset(set(reader.fieldnames or [])):
                return False
            has_candidate = False
            for row in reader:
                alpha_id = str(row.get("alpha_id", "") or "").strip()
                expression_hash = str(row.get("expression_hash", "") or "").strip()
                if not alpha_id or not expression_hash:
                    return False
                has_candidate = True
            return has_candidate
    except (OSError, csv.Error):
        return False


def _simulation_event_keys(record: dict[str, Any]) -> list[str]:
    """Input: simulation event row. Output: identity keys. Match terminal events to their submitted simulation."""
    return [
        f"{name}:{str(record[name]).strip()}"
        for name in ("progress_url", "simulation_id", "expression_hash")
        if str(record.get(name, "") or "").strip()
    ]


def _has_in_flight_simulation(events_path: Path) -> bool:
    """Input: simulation JSONL path. Output: bool. Track submitted simulations until their own terminal event."""
    pending: dict[str, dict[str, Any]] = {}
    submission_for_key: dict[str, str] = {}
    try:
        with events_path.open("r", encoding="utf-8") as file:
            for line in file:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(record, dict):
                    continue
                keys = _simulation_event_keys(record)
                if not keys:
                    continue
                event = str(record.get("event", "")).upper()
                if event == "SUBMITTED":
                    submission_key = keys[0]
                    pending[submission_key] = record
                    for key in keys:
                        submission_for_key[key] = submission_key
                elif event in {"CHECKED", "ERROR"}:
                    submission_key = submission_for_key.get(keys[0])
                    if submission_key:
                        pending.pop(submission_key, None)
        return bool(pending)
    except OSError:
        return False


def _source_runs(runs_root: Path, active_run_dir: Path) -> list[Path]:
    """Input: runs root and active dir. Output: candidate source dirs. List newest source dirs first."""
    active_resolved = active_run_dir.resolve()
    rows = [
        path
        for path in runs_root.iterdir()
        if path.is_dir() and path.resolve() != active_resolved
    ]
    return sorted(rows, key=lambda path: path.stat().st_mtime, reverse=True)


def _read_json(path: Path) -> dict[str, Any]:
    """Input: JSON path. Output: object dict or empty dict. Read bridge metadata conservatively."""
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return row if isinstance(row, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Input: JSONL path. Output: valid object rows. Ignore malformed evidence lines without crashing inspection."""
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _parse_time(value: str) -> datetime | None:
    """Input: timestamp string. Output: UTC datetime or none. Parse durable workflow times conservatively."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_time(value: datetime) -> str:
    """Input: datetime. Output: ISO timestamp. Normalize source-bridge metadata times."""
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _rate_limit_metadata(state: dict[str, Any], now: str) -> dict[str, Any]:
    """Input: rate-limit state and now. Output: enriched metadata. Explain cooldown and retry visibility."""
    if not state or state.get("status") in {"none", ""}:
        return {}
    metadata = dict(state)
    now_dt = _parse_time(now)
    retry_at = str(state.get("retry_at", ""))
    retry_dt = _parse_time(retry_at) if retry_at else None
    active = bool(retry_dt and now_dt and now_dt < retry_dt)
    expired = bool(retry_dt and now_dt and now_dt >= retry_dt)
    threshold_reached = rate_limit_requires_maintenance(state, now)
    authorized = bounded_retry_is_authorized(state, now)
    try:
        consecutive = int(state.get("consecutive_429_count", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        consecutive = 0
    try:
        maximum = int(state.get("max_consecutive_429", MAX_CONSECUTIVE_429) or MAX_CONSECUTIVE_429)
    except (TypeError, ValueError, OverflowError):
        maximum = MAX_CONSECUTIVE_429
    near_threshold = bool(not authorized and not threshold_reached and maximum > 1 and consecutive >= maximum - 1)
    metadata["bounded_retry_authorized"] = authorized
    metadata["cooldown_active"] = active
    metadata["cooldown_expired"] = expired
    metadata["threshold_reached"] = threshold_reached
    metadata["near_threshold"] = near_threshold
    metadata["recovery_eligible"] = bool(not active and not threshold_reached and not near_threshold)
    metadata["evidence_timestamp"] = now
    if active:
        metadata["next_check_at"] = retry_at
    elif threshold_reached:
        metadata["operator_acknowledgement_required"] = True
        metadata["operator_message"] = (
            "Cooldown has ended, but the 429 threshold still requires operator acknowledgement "
            "before retrying existing planned source work."
        )
        metadata.pop("next_check_at", None)
    elif near_threshold:
        metadata["operator_acknowledgement_required"] = True
        metadata["operator_message"] = (
            "This source run is one 429 away from the maintenance threshold; operator acknowledgement "
            "is required before retrying existing planned source work."
        )
        metadata.pop("next_check_at", None)
    elif expired:
        metadata["next_check_at"] = now
    return metadata


def _selected_scope(active_run_dir: Path) -> dict[str, Any]:
    """Input: active workflow directory. Output: normalized scope dict. Read the workflow-owned selected scope."""
    manifest = _read_json(active_run_dir / "run_manifest.json")
    scope = manifest.get("selected_scope")
    if not isinstance(scope, dict):
        return {}
    try:
        delay = int(scope.get("delay"))
    except (TypeError, ValueError):
        return {}
    region = str(scope.get("region", "")).strip().upper()
    universe = str(scope.get("universe", "")).strip().upper()
    instrument_type = str(scope.get("instrument_type", "EQUITY")).strip().upper()
    if not region or not universe or delay < 0:
        return {}
    return {
        "instrument_type": instrument_type or "EQUITY",
        "region": region,
        "delay": delay,
        "universe": universe,
    }


def _source_batch_metadata(active_run_dir: Path) -> dict[str, Any]:
    """Input: active run dir. Output: source batch args. Read first scheduled Scout field/template."""
    schedule_path = active_run_dir / "stages" / "schedule" / "research_schedule.json"
    if not schedule_path.exists():
        return {}
    try:
        schedule = json.loads(schedule_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    matches = schedule.get("template_matches", [])
    snapshot = _read_json(active_run_dir / 'run_manifest.json').get('start_snapshot', {})
    if snapshot.get('hypothesis_binding_version') == 2:
        return _hypothesis_source_metadata(active_run_dir, snapshot, schedule)
    if not isinstance(matches, list) or not matches or not isinstance(matches[0], dict):
        return {}
    first = matches[0]
    field_id = str(first.get("field_id", "")).strip()
    dataset_id = str(first.get("dataset_id", "")).strip()
    selected_rows = schedule.get("selected_data", [])
    if not isinstance(selected_rows, list):
        selected_rows = []
    selected_data = [
        item
        for item in selected_rows
        if isinstance(item, dict)
        and str(item.get("field_id", "")).strip() == field_id
        and str(item.get("dataset_id", "")).strip() == dataset_id
    ]
    data_row = selected_data[0] if selected_data else {}
    field_source = (
        "knowledge"
        if data_row.get("source_quality") == "platform_raw_capture"
        and data_row.get("coverage_status") == "measured_raw"
        else "missing"
    )
    template_source = "schedule_template_library" if first.get("template_id") and first.get("skeleton") else "missing"
    operator_source = "schedule_template_operators" if first.get("skeleton") else "missing"
    local_blockers: list[str] = []
    if field_source == "missing":
        local_blockers.append("local_field_provenance_missing")
    if template_source == "missing":
        local_blockers.append("local_template_provenance_missing")
    if operator_source == "missing":
        local_blockers.append("local_operator_provenance_missing")
    scope = _selected_scope(active_run_dir)
    stage = "scout"
    budgets = stage_budget_summary()
    return {
        "field_search": field_id,
        "exact_field_id": field_id,
        "dataset_id": dataset_id,
        "template_mode": "economic",
        "research_round_id": schedule.get("research_round_id", "round-0001"),
        "workflow_stage": stage,
        "submit_mode": "multi",
        "max_alphas_per_round": max(0, min(int(schedule.get('batch_size', budgets[stage])), int(budgets[stage]))),
        "field_source": field_source,
        "operator_source": operator_source,
        "template_source": template_source,
        "source_provenance": [
            {
                "field_id": data_row.get("field_id", ""),
                "dataset_id": data_row.get("dataset_id", ""),
                "source_quality": data_row.get("source_quality", ""),
                "coverage_status": data_row.get("coverage_status", ""),
                "source_updated_at": data_row.get("source_updated_at", ""),
                "source_paths": list(data_row.get("source_paths", []))
                if isinstance(data_row.get("source_paths"), list)
                else [],
            }
        ]
        if data_row
        else [],
        "template_provenance": {
            "template_id": first.get("template_id", ""),
            "skeleton": first.get("skeleton", ""),
            "hypothesis": first.get("hypothesis", ""),
        },
        "allow_live_fallback": False,
        "local_construction_ready": not local_blockers,
        "local_construction_blockers": local_blockers,
        **scope,
    }


def _hypothesis_source_metadata(run: Path, snapshot: dict, schedule: dict) -> dict:
    """Input: run Path, frozen snapshot/schedule dicts. Output: v2 metadata dict. Audit every slot without single-field fallback."""
    from wqb.hypothesis_selection import validate_hypothesis_match
    refs, bindings, blockers = [], [], []
    matches = schedule.get('template_matches', [])
    allowed = schedule.get('hypothesis_allowed_refs')
    keys = ('template_id', 'hypothesis_id', 'hypothesis_version')
    for match in matches:
        ref = {key: match.get(key) for key in keys}
        if 'binding_id' in match:
            ref['binding_id'] = match['binding_id']
        if allowed is not None and ref not in allowed:
            continue
        try:
            bound = validate_hypothesis_match(snapshot, match)
        except (ValueError, TypeError, KeyError) as exc:
            blockers.append('frozen_hypothesis_binding_invalid: ' + str(exc))
            continue
        refs.append(ref)
        bindings.append({**ref, **bound})
    if not refs:
        blockers.append('no_executable_frozen_hypotheses')
    fields = {(row['dataset_id'], row['field_id']) for binding in bindings for row in binding['bindings'].values()}
    provenance = [dict(row) for row in snapshot.get('data_ledger_rows', [])
                  if (row.get('dataset_id'), row.get('field_id')) in fields]
    from wqb.research_planning import hypothesis_authorized_maximum
    maximum = min(int(schedule.get('batch_size', 30)), 30)
    try:
        maximum = hypothesis_authorized_maximum(run, maximum)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        blockers.append('research_budget_accounting_required: ' + str(exc))
        maximum = 0
    return dict(hypothesis_binding_version=2, hypothesis_allowed_refs=refs,
                hypothesis_schedule_bindings=bindings, hypothesis_snapshot=snapshot,
                workflow_run_dir=str(run.resolve()),
                research_round_id=schedule.get('research_round_id', 'round-0001'),
                workflow_stage='scout', template_mode='economic', submit_mode='multi',
                max_alphas_per_round=max(0, maximum),
                scheduled_batch_maximum=max(0, min(int(schedule.get('batch_size', 30)), 30)),
                field_search='', exact_field_id='', dataset_id='', template_provenance={},
                field_source='frozen_hypothesis_snapshot', operator_source='frozen_hypothesis_snapshot',
                template_source='frozen_hypothesis_snapshot', source_provenance=provenance,
                allow_live_fallback=False, local_construction_ready=not blockers,
                local_construction_blockers=blockers,
                **{key: snapshot['selected_scope'].get(key, 'EQUITY' if key == 'instrument_type' else None)
                   for key in ('instrument_type', 'region', 'delay', 'universe')})


def _latest_source_metadata(source: Path) -> dict[str, Any]:
    """Input: source run directory. Output: latest run metadata dict. Read source provenance for compatibility checks."""
    rows = _read_jsonl(source / "run_meta.jsonl")
    return dict(rows[-1]) if rows else {}


def _source_scope(metadata: dict[str, Any]) -> dict[str, Any]:
    """Input: source run metadata. Output: normalized scope dict. Read explicit scope or legacy data-fields query metadata."""
    query = parse_qs(urlparse(str(metadata.get("data_fields_path", ""))).query)

    def value(name: str, query_name: str | None = None) -> Any:
        direct = metadata.get(name)
        if direct not in (None, ""):
            return direct
        values = query.get(query_name or name, [])
        return values[0] if values else ""

    try:
        delay = int(value("delay"))
    except (TypeError, ValueError):
        return {}
    region = str(value("region")).strip().upper()
    universe = str(value("universe")).strip().upper()
    instrument_type = str(value("instrument_type", "instrumentType")).strip().upper()
    if not region or not universe or delay < 0:
        return {}
    return {
        "instrument_type": instrument_type or "EQUITY",
        "region": region,
        "delay": delay,
        "universe": universe,
    }


def _source_is_compatible(source: Path, expected: dict[str, Any]) -> bool:
    """Input: source directory and active expectations. Output: bool. Require matching field, dataset, stage, and scope provenance."""
    metadata = _latest_source_metadata(source)
    if expected.get('hypothesis_binding_version') == 2:
        from wqb.hypothesis_selection import select_hypothesis_batch
        try:
            if (metadata.get('hypothesis_binding_version') != 2
                    or metadata.get('research_round_id') != expected['research_round_id']
                    or metadata.get('workflow_stage') != 'scout'
                    or _source_scope(metadata) != {key: expected.get(key) for key in (
                        'instrument_type', 'region', 'delay', 'universe')}):
                return False
            receipt_path = Path(metadata['ai_plan_receipt']).resolve()
            if receipt_path.parent != Path(expected['workflow_run_dir']).resolve() / 'runtime/research_plans':
                return False
            receipt = _read_json(receipt_path)
            rows = metadata['hypothesis_bindings']
            if (not rows or receipt.get('status') != 'ready'
                    or any(row not in receipt['config_patch']['hypothesis_bindings'] for row in rows)):
                return False
            if receipt['config_patch'].get('hypothesis_snapshot') != expected['hypothesis_snapshot']:
                return False
            allowed = expected['hypothesis_allowed_refs']
            from wqb.hypothesis_selection import binding_group_id
            if any(not any(all(ref[key] == row[key] for key in ('template_id', 'hypothesis_id', 'hypothesis_version'))
                           and ('binding_id' not in ref or ref['binding_id'] == binding_group_id(row))
                           for ref in allowed) for row in rows):
                return False
            published_maximum = receipt['config_patch']['max_alphas_per_round']
            if type(published_maximum) is not int or not 0 < published_maximum <= expected['scheduled_batch_maximum']:
                return False
            selected = select_hypothesis_batch(expected['hypothesis_snapshot'], rows, published_maximum)
            return len(selected['selected']) == len(rows)
        except (OSError, ValueError, TypeError, KeyError):
            return False
    round_id = expected.get('research_round_id', 'round-0001')
    if round_id != 'round-0001' and metadata.get('research_round_id') != round_id:
        return False
    template = expected.get('template_provenance') or {}
    captured_template = metadata.get('template_provenance') or {}
    if captured_template and any(captured_template.get(key) != template.get(key)
                                 for key in ('template_id', 'skeleton', 'hypothesis')):
        return False
    source_field = str(metadata.get("exact_field_id", "")).strip()
    if not source_field:
        source_field = str(metadata.get("field_search", "")).strip()
    expected_field = str(expected.get("exact_field_id", "")).strip()
    if not metadata or not expected_field or source_field != expected_field:
        return False
    if str(metadata.get("dataset_id", "")).strip() != str(
        expected.get("dataset_id", "")
    ).strip():
        return False
    if str(metadata.get("workflow_stage", "")).strip().lower() != "scout":
        return False
    return _source_scope(metadata) == {
        key: expected.get(key) for key in ("instrument_type", "region", "delay", "universe")
    }


def _planned_candidate_state(source: Path) -> tuple[bool, bool]:
    """Input: source run directory. Output: has-planned and has-unresolved flags. Subtract submitted or terminal identities."""
    from wqb.submission_attempts import terminal_submission_event
    planned_rows = _read_jsonl(source / "planned_candidates.jsonl")
    planned_hashes = {
        str(row.get("expression_hash", "")).strip()
        for row in planned_rows
        if str(row.get("expression_hash", "")).strip()
        and str(row.get("expression", "")).strip()
    }
    completed_hashes = {
        str(row.get("expression_hash", "")).strip()
        for row in _read_jsonl(source / "simulation_events.jsonl")
        if terminal_submission_event(row)
        and str(row.get("expression_hash", "")).strip()
    }
    return bool(planned_rows), bool(planned_hashes - completed_hashes)


def _binding_path(active_run_dir: Path) -> Path:
    """Input: active workflow directory. Output: binding path. Locate durable source-run selection evidence."""
    return active_run_dir / SOURCE_BINDING_RELATIVE_PATH


def _read_binding(active_run_dir: Path) -> tuple[str, dict[str, Any]]:
    """Input: active workflow directory. Output: binding status and data. Distinguish missing from malformed evidence."""
    path = _binding_path(active_run_dir)
    if not path.exists():
        return "none", {}
    row = _read_json(path)
    source_run_id = str(row.get("source_run_id", "")).strip()
    if not row or not source_run_id or Path(source_run_id).name != source_run_id:
        return "invalid", {}
    return "bound", row


def _persist_binding(
    active_run_dir: Path,
    source: Path,
    expected: dict[str, Any],
    now: str,
) -> Path:
    """Input: active run, compatible source, expected metadata, timestamp. Output: binding path. Persist first source selection."""
    path = _binding_path(active_run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path
    payload = {
        "source_run_id": source.name,
        "source_run_dir": str(source),
        "bound_at": now,
        "expected_metadata": dict(expected),
        "source_metadata": _latest_source_metadata(source),
        "provenance_paths": [
            str(active_run_dir / "run_manifest.json"),
            str(active_run_dir / "stages" / "schedule" / "research_schedule.json"),
            str(source / "run_meta.jsonl"),
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    append_workflow_event(
        active_run_dir,
        "source_run_bound",
        {
            "source_run_id": source.name,
            "source_run_dir": str(source),
            "binding_path": str(path),
            "expected_metadata": dict(expected),
        },
        now,
    )
    return path


def _pending_checks_decision(source: Path, now: str) -> SourceBridgeDecision:
    """Input: completed source Path/time str. Output: bounded existing-ID check recovery or persisted wait/blocker."""
    from wqb.pending_check_recovery import CHECK_RECOVERY_RECEIPT
    path = source / CHECK_RECOVERY_RECEIPT
    saved = _read_json(path)
    metadata = {'pending_check_recovery': True}
    reason = ''
    if path.exists() and (not saved or saved.get('run_id') != source.name):
        reason = 'existing Alpha check recovery receipt is invalid'
    elif saved.get('status') == 'paused' and saved.get('recovery_eligible') is not True:
        reason = 'existing Alpha check recovery attempts exhausted'
    retry_at = saved.get('rate_limit_retry_at')
    if retry_at and _parse_time(retry_at) is None:
        reason = 'existing Alpha check recovery retry time is invalid'
    if reason:
        return SourceBridgeDecision('maintenance_blocker', reason, source.name, str(source), [str(path)], metadata)
    checks_source = source / 'stages/backtest/checks'
    cooldown = read_rate_limit_state(checks_source / 'rate_limit_state.json')
    rate_metadata = _rate_limit_metadata(cooldown, now)
    metadata.update(rate_metadata)
    if rate_limit_requires_maintenance(cooldown, now):
        return SourceBridgeDecision('maintenance_blocker', 'existing Alpha check recovery rate limit threshold reached',
            source.name, str(source), [str(path)], metadata)
    if cooldown_is_active(cooldown, now):
        return SourceBridgeDecision('rate_limit_wait', 'existing Alpha check recovery cooldown active',
            source.name, str(source), [str(path)], metadata)
    if retry_at and _parse_time(retry_at) > (_parse_time(now) or datetime.now(timezone.utc)):
        return SourceBridgeDecision('rate_limit_wait', 'existing Alpha checks await paced recovery',
            source.name, str(source), [str(path)], {**metadata, 'retry_at': retry_at})
    return SourceBridgeDecision('complete_in_flight', 'existing Alpha identities need check recovery',
        source.name, str(source), [str(source / 'all_alphas.jsonl'), str(path)], metadata)


def _decision_for_source(source: Path, now: str, *, require_complete_batch: bool = False) -> SourceBridgeDecision | None:
    """Input: one compatible source and timestamp. Output: recovery decision or none. Classify durable source evidence."""
    events_path = source / "simulation_events.jsonl"
    events = _read_jsonl(events_path)
    uncertain = uncertain_submission_hashes(events)
    if uncertain:
        return SourceBridgeDecision(
            "maintenance_blocker", "uncertain simulation submission requires platform reconciliation",
            source.name, str(source), [str(events_path)],
            {"uncertain_expression_hashes": sorted(uncertain)},
        )
    candidate_path = source / "candidates.csv"
    complete = not _has_in_flight_simulation(events_path) and not _planned_candidate_state(source)[1]
    rejections = _settled_platform_rejections(source, events) if require_complete_batch and complete else {}
    can_import = not require_complete_batch or complete
    outcome = None
    if require_complete_batch and complete:
        try:
            outcome = research_outcome(source)
        except (OSError, ValueError):
            outcome = {"outcome": "missing_results"}
        if outcome['outcome'] == 'pending_review':
            can_import = False
    if _candidate_file_valid(source) and can_import and not rejections:
        return SourceBridgeDecision(
            "import_existing",
            "valid source candidates found",
            source.name,
            str(source),
            [str(candidate_path)],
        )
    if candidate_path.exists() and not _candidate_file_valid(source):
        return SourceBridgeDecision(
            "maintenance_blocker",
            "source candidates artifact is invalid",
            source.name,
            str(source),
            [str(candidate_path)],
        )
    if outcome is None:
        try:
            outcome = research_outcome(source)
        except (OSError, ValueError):
            outcome = {"outcome": "missing_results"}
    events_path = source / "simulation_events.jsonl"
    _, unresolved = _planned_candidate_state(source)
    if (outcome["outcome"] in {"repairable_signal", "qualified", "no_signal"}
            and not _has_in_flight_simulation(events_path)
            and (outcome["outcome"] != "no_signal" or not unresolved) and can_import and not rejections):
        return SourceBridgeDecision(
            "import_research_outcome", "checked source research ready for triage",
            source.name, str(source), [str(source / "all_alphas.jsonl")],
            {key: value for key, value in outcome.items() if key != "rows"},
        )
    cooldown_path = source / "rate_limit_state.json"
    cooldown = read_rate_limit_state(cooldown_path)
    rate_metadata = _rate_limit_metadata(cooldown, now)
    if rate_limit_requires_maintenance(cooldown, now):
        retry_at = str(rate_metadata.get("retry_at", ""))
        expired = bool(rate_metadata.get("cooldown_expired"))
        threshold_reason = "rate limit threshold still blocks retry"
        if retry_at and not expired:
            threshold_reason = "consecutive platform rate limit threshold reached"
        return SourceBridgeDecision(
            "maintenance_blocker",
            threshold_reason,
            source.name,
            str(source),
            [str(cooldown_path)],
            rate_metadata,
        )
    if cooldown_is_active(cooldown, now):
        return SourceBridgeDecision(
            "rate_limit_wait",
            "platform cooldown active",
            source.name,
            str(source),
            [str(cooldown_path)],
            rate_metadata,
        )
    events_path = source / "simulation_events.jsonl"
    if events_path.exists() and _has_in_flight_simulation(events_path):
        return SourceBridgeDecision(
            "complete_in_flight",
            "submitted simulation needs recovery",
            source.name,
            str(source),
            [str(events_path)],
        )
    if require_complete_batch and complete and outcome['outcome'] == 'pending_review':
        return _pending_checks_decision(source, now)
    if rejections:
        return SourceBridgeDecision(
            'platform_validation_rejected', 'platform rejected a frozen experiment',
            source.name, str(source), [str(events_path)], {'rejections': rejections})
    planned_path = source / "planned_candidates.jsonl"
    has_planned, has_unresolved = _planned_candidate_state(source)
    if has_unresolved:
        if rate_metadata.get("operator_acknowledgement_required") is True:
            return SourceBridgeDecision(
                "maintenance_blocker",
                "near rate limit threshold requires acknowledgement before retry",
                source.name,
                str(source),
                [str(cooldown_path), str(planned_path)],
                rate_metadata,
            )
        return SourceBridgeDecision(
            "retry_planned",
            "planned source candidates remain",
            source.name,
            str(source),
            [str(planned_path)],
            rate_metadata or None,
        )
    if planned_path.exists() or has_planned:
        return SourceBridgeDecision(
            "maintenance_blocker",
            "source run exhausted without hard-pass candidates",
            source.name,
            str(source),
            [str(planned_path), str(events_path)],
        )
    return None


def _settled_platform_rejections(source: Path, events: list[dict]) -> dict:
    """Input: source Path and durable events. Output: planned rejected identities and categories."""
    from wqb.submission_attempts import terminal_submission_event
    planned = {row.get('expression_hash') for row in _read_jsonl(source / 'planned_candidates.jsonl')}
    started, rejected, accepted = set(), {}, set()
    for event in events:
        identity, attempt = event.get('expression_hash'), event.get('attempt_id')
        if not isinstance(identity, str) or identity not in planned:
            continue
        kind = event.get('event')
        if kind in ('SUBMITTED', 'CHECKED'):
            accepted.add(identity)
        if not isinstance(attempt, str) or not attempt:
            continue
        if kind == 'SUBMISSION_STARTED':
            started.add((attempt, identity))
        elif kind == 'SUBMISSION_REJECTED' and (attempt, identity) in started and terminal_submission_event(event):
            rejected[identity] = event['platform_validation']
    return {identity: category for identity, category in sorted(rejected.items()) if identity not in accepted}


def _bind_decision(
    active: Path,
    source: Path,
    expected: dict[str, Any],
    decision: SourceBridgeDecision,
    now: str,
) -> SourceBridgeDecision:
    """Input: active/source runs, expectations, decision, timestamp. Output: bound decision. Attach durable binding evidence."""
    binding = _persist_binding(active, source, expected, now)
    return SourceBridgeDecision(
        decision.action,
        decision.reason,
        decision.source_run_id,
        decision.source_run_dir,
        [*(decision.evidence_paths or []), str(binding)],
        decision.metadata,
    )


def inspect_scout_seed_source_bridge(
    runs_root: str | Path,
    active_run_dir: str | Path,
    now: str,
) -> SourceBridgeDecision:
    """Input: runs root, active run dir, timestamp. Output: bridge decision. Choose source artifact recovery action."""
    root = Path(runs_root)
    active = Path(active_run_dir)
    metadata = _source_batch_metadata(active)
    schedule_path = active / "stages" / "schedule" / "research_schedule.json"
    excluded = _read_json(schedule_path).get("excluded_source_run_ids", [])
    if not isinstance(excluded, list) or any(not isinstance(item, str) for item in excluded):
        return SourceBridgeDecision("maintenance_blocker", "invalid round source exclusion evidence")
    binding_status, binding = _read_binding(active)
    binding_path = _binding_path(active)
    if binding_status == "invalid":
        return SourceBridgeDecision(
            "maintenance_blocker",
            "source run binding evidence is invalid",
            evidence_paths=[str(binding_path)],
        )
    if binding_status == "bound":
        source_run_id = str(binding.get("source_run_id", ""))
        if source_run_id in excluded:
            return SourceBridgeDecision("maintenance_blocker", "bound source belongs to a completed round")
        source = root / source_run_id
        if not source.is_dir() or source.resolve().parent != root.resolve():
            return SourceBridgeDecision(
                "maintenance_blocker",
                "bound source run is missing or outside the runs root",
                source_run_id,
                str(source),
                [str(binding_path)],
            )
        if not _source_is_compatible(source, metadata):
            return SourceBridgeDecision(
                "maintenance_blocker",
                "bound source run metadata no longer matches the active workflow",
                source_run_id,
                str(source),
                [str(binding_path), str(source / "run_meta.jsonl")],
            )
        decision = _decision_for_source(source, now)
        if decision is not None:
            return SourceBridgeDecision(
                decision.action,
                decision.reason,
                decision.source_run_id,
                decision.source_run_dir,
                [*(decision.evidence_paths or []), str(binding_path)],
                decision.metadata,
            )
        return SourceBridgeDecision(
            "maintenance_blocker",
            "bound source run has no recoverable evidence",
            source_run_id,
            str(source),
            [str(binding_path), str(source / "run_meta.jsonl")],
        )
    if (metadata.get("field_search") or metadata.get('hypothesis_binding_version') == 2) and _selected_scope(active):
        sources = [
            source
            for source in _source_runs(root, active)
            if source.name not in excluded and _source_is_compatible(source, metadata)
        ]
        decisions = [
            (source, decision)
            for source in sources
            for decision in [_decision_for_source(source, now)]
            if decision is not None
        ]
        action_priority = {
            "import_existing": 0,
            "import_research_outcome": 0,
            "rate_limit_wait": 1,
            "complete_in_flight": 2,
            "retry_planned": 3,
            "maintenance_blocker": 4,
        }
        if decisions:
            source, decision = min(
                decisions,
                key=lambda item: action_priority.get(item[1].action, 99),
            )
            return _bind_decision(active, source, metadata, decision, now)
        if metadata.get("local_construction_ready") is False:
            return SourceBridgeDecision(
                "maintenance_blocker",
                "local construction provenance is required before starting source batch",
                "",
                "",
                [str(schedule_path)],
                metadata,
            )
        return SourceBridgeDecision(
            "start_source_batch",
            "no recoverable source run exists",
            "",
            "",
            [str(schedule_path)],
            metadata,
        )
    return SourceBridgeDecision(
        "maintenance_blocker",
        "research schedule or selected scope has no source batch metadata",
        "",
        "",
        [str(schedule_path)],
        {},
    )


def import_existing_source_artifacts(
    active_run_dir: str | Path,
    decision: SourceBridgeDecision,
    imported_at: str,
) -> dict[str, object]:
    """Input: active run dir, bridge decision, timestamp. Output: import summary. Import valid source candidates once."""
    if decision.action not in {"import_existing", "import_research_outcome"} or not decision.source_run_dir:
        raise ValueError("source bridge decision is not importable")
    return import_scout_seed_artifacts(active_run_dir, decision.source_run_dir, imported_at)
