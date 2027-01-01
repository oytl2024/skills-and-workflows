"""Local evidence for a narrowly identified pre-model Scout resource block.

This is not a model response, a successful plan, a retry grant, or a claim about
the rest of the workflow. A worker receipt alone is not terminal evidence.
"""
import hashlib
import json
from pathlib import Path

from wqb.research_tasks import _safe

REASONS = frozenset({'parent_binding_invalid', 'parent_binding_conflict',
    'parent_type_or_scope_changed', 'parent_observation_conflict',
    'parent_lookup_filter_limit', 'parent_resource_missing',
    'parent_lookup_budget', 'parent_lookup_failed','required_field_budget','required_field_missing',
    'required_field_type_or_scope','required_field_conflict','required_field_lookup_failed','required_operator_context_missing',
    'codex_tool_isolation_failed','local_tool_broker_failed','typed_semantic_resource_preflight'})


class ParentResourcePreflight(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ConfirmedPreflightBlock(RuntimeError):
    """Raised by the coordinator, not inferred from arbitrary worker stderr."""


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _owner(source):
    from wqb.retrieval_research_planning import read_design_task, TASK_PATH
    source = _safe(source)
    if source.name != 'input.json' or source.parts[-6:-3] != ('stages', 'ai', 'ai_checkpoint_runs'):
        raise ValueError('preflight source is not an owned checkpoint')
    if source.stat().st_size > 64_000:
        raise ValueError('oversized preflight source')
    raw = source.read_bytes()
    payload = json.loads(raw)
    task = read_design_task(source.parents[5])
    config=task['identity']['config']
    late=(config.get('retrieval_review_owner') or {}).get('mode')=='incremental_scout'
    initial=bool(config.get('scout_fork_limit') and config.get('retrieval_owner'))
    if (not isinstance(payload, dict) or payload.get('checkpoint_type') != 'retrieval_research_plan'
            or payload.get('checkpoint_id') != source.parent.parent.name
            or payload.get('evidence_paths') != [TASK_PATH]
            or not (late or initial)):
        raise ValueError('preflight source is not incremental Scout')
    return source, raw, task


def _reason_matches(task,reason):
    if reason not in REASONS:
        return False
    config=task['identity']['config']
    if reason in {'codex_tool_isolation_failed','local_tool_broker_failed'}:
        return bool(config.get('scout_fork_limit') and config.get('ai_executor') == 'codex'
                    and (config.get('retrieval_owner') or (config.get('retrieval_review_owner') or {}).get('mode')=='incremental_scout'))
    if reason.startswith('required_'):
        return bool(config.get('planning_required_fields') and not config.get('retrieval_review_owner'))
    return (config.get('retrieval_review_owner') or {}).get('mode')=='incremental_scout'


def record_preflight(source, output, source_bytes, task, error):
    """Write once under the same lock as CLI dispatch and only with the running owner."""
    from wqb.lockfile import json_lock_transition_guard
    from wqb.runtime_control import _write
    from wqb.retrieval_research_planning import authenticated_design_task
    source, raw, current = _owner(source)
    if (raw != source_bytes or task != current or current != authenticated_design_task(source.parents[5])
            or _safe(output) != source.parent / 'output.json' or not _reason_matches(current,error.code)
            or not _checkpoint_matches(source, 'running')):
        raise ValueError('preflight owner changed')
    guard = _safe(source.parent / 'model_usage')
    _safe(Path(str(guard) + '.guard'))
    with json_lock_transition_guard(guard, 0, 0, 'model usage receipt busy'):
        if any(_safe(source.parent / name).exists() for name in
               ('planning_token_usage.json', 'model_token_usage.json', 'output.json', 'codex_last_message.json')):
            raise ValueError('existing model evidence; do not overwrite or replay')
        if (source.read_bytes() != raw or authenticated_design_task(source.parents[5]) != current
                or not _checkpoint_matches(source, 'running')):
            raise ValueError('preflight owner changed before receipt')
        _write(source.parent / 'planning_token_usage.json', dict(schema_version=1,
            checkpoint_type='retrieval_research_plan', input_sha256=_sha(raw),
            task_input_sha256=current['input_sha256'], attempts=[], outcome='not_dispatched',
            preflight_reason=error.code, diagnostic=str(error)[:400]))


def _checkpoint_matches(source, status, receipt_hash=None):
    from wqb.ai_checkpoints import load_ai_checkpoints
    rows = [r for r in load_ai_checkpoints(source.parents[3])
            if r.get('checkpoint_id') == source.parent.parent.name]
    if len(rows) != 1:
        return False
    row = rows[0]
    return (row.get('status') == status and row.get('checkpoint_type') == 'retrieval_research_plan'
            and _safe(Path(row.get('input_path', ''))) == source
            and _safe(Path(row.get('output_path', ''))) == source.parent / 'output.json'
            and (receipt_hash is None or row.get('preflight_receipt_sha256') == receipt_hash))


def verified_preflight(source, *, terminal=True):
    """Return reason and receipt hash only when one matching owner and checkpoint agree."""
    try:
        source, raw, task = _owner(source)
        path = _safe(source.parent / 'planning_token_usage.json')
        if any(_safe(source.parent / name).exists() for name in
               ('model_token_usage.json', 'output.json', 'codex_last_message.json')):
            return None
        if path.stat().st_size > 4096:
            return None
        encoded = path.read_bytes()
        receipt = json.loads(encoded)
        if (set(receipt) != {'schema_version','checkpoint_type','input_sha256','task_input_sha256',
                            'attempts','outcome','preflight_reason','diagnostic'}
                or type(receipt['schema_version']) is not int or receipt['schema_version'] != 1
                or receipt['checkpoint_type'] != 'retrieval_research_plan'
                or receipt['input_sha256'] != _sha(raw) or receipt['task_input_sha256'] != task['input_sha256']
                or receipt['attempts'] != [] or receipt['outcome'] != 'not_dispatched'
                or not _reason_matches(task,receipt['preflight_reason'])
                or not isinstance(receipt['diagnostic'], str) or not 1 <= len(receipt['diagnostic']) <= 400
                or not _checkpoint_matches(source, 'failed' if terminal else 'running',
                                           _sha(encoded) if terminal else None)):
            return None
        return dict(reason=receipt['preflight_reason'], diagnostic=receipt['diagnostic'],
                    receipt_sha256=_sha(encoded))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
