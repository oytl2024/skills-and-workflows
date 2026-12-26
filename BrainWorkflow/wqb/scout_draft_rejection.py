"""Proof of a completed, rejected feedback draft that never became a simulation plan."""
import hashlib
import json
from pathlib import Path

from wqb.research_tasks import _safe


def _document(path):
    path=_safe(Path(path))
    if path.stat().st_size>64_000:
        raise ValueError('oversized Scout draft evidence')
    raw=path.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()


def verified_returned_rejection(directory, claim_sha):
    """Return derived digests only for a metered, completed invalid JSON draft.

    Unknown provider results, missing receipts, invalid owner, missing raw draft,
    execution authority, and any occupied execution slot fail closed. The rejected
    draft is never edited, accepted, retransmitted or reclassified as model stop.
    """
    from wqb.retrieval_research_planning import read_design_task
    from wqb.model_preflight import _owner, _checkpoint_matches
    from wqb.research_task_report import _planning_tokens
    from wqb.research_group import _digest
    directory=_safe(Path(directory))
    if any(_safe(directory/name).exists() for name in ('package.json','execution.json','checked.json','results.json','unresolved.json')):
        raise ValueError('rejected Scout draft has execution evidence')
    task=read_design_task(directory)
    if task['status']!='blocked' or task.get('result') is not None:
        raise ValueError('Scout draft is not terminal blocked planning')
    owner=task['identity']['config'].get('retrieval_review_owner',{})
    if owner.get('mode')!='incremental_scout' or owner.get('claim_sha256')!=claim_sha:
        raise ValueError('Scout rejected draft owner changed')
    paths=list(directory.rglob('planning_token_usage.json'))
    sources=list(directory.glob('stages/ai/ai_checkpoint_runs/*/*/input.json'))
    if len(paths)!=1 or len(sources)!=1 or list(directory.rglob('model_token_usage.json')):
        raise ValueError('Scout returned rejection requires exactly one checkpoint usage receipt')
    source,raw,owned_task=_owner(sources[0])
    attempt=source.parent
    if paths[0]!=attempt/'planning_token_usage.json' or owned_task!=task or not _checkpoint_matches(source,'completed'):
        raise ValueError('Scout rejected draft completion checkpoint differs from task')
    if any(_safe(attempt/name).exists() for name in ('planning_fault.json','codex_last_message.json')):
        raise ValueError('Scout returned rejection has unknown or conflicting worker evidence')
    receipt,receipt_hash=_document(paths[0])
    if (receipt.get('input_sha256')!=hashlib.sha256(raw).hexdigest()
            or receipt.get('checkpoint_type')!='retrieval_research_plan'
            or len(receipt.get('attempts',[]))!=1
            or receipt['attempts'][0].get('status')!='measured'):
        raise ValueError('Scout rejected draft receipt is not input-bound and measured')
    usage=_planning_tokens(paths)
    if (usage['measured_attempts']!=1 or usage['uncertain_attempts'] or usage['unreadable_receipts']
            or usage['measured_input_plus_output_tokens'] is None):
        raise ValueError('Scout rejected draft usage is uncertain')
    raw_draft,draft_hash=_document(attempt/'planning_last_draft.json')
    feedback,feedback_hash=_document(attempt/'planning_feedback.json')
    if (not isinstance(raw_draft,dict) or not isinstance(feedback,list) or len(feedback)!=1
            or not isinstance(feedback[0],dict) or feedback[0].get('attempt')!=1
            or not isinstance(feedback[0].get('diagnostics'),list) or not feedback[0]['diagnostics']):
        raise ValueError('Scout rejected draft lacks returned JSON or explicit diagnostics')
    summary='planning_incomplete: '+json.dumps(feedback[0],ensure_ascii=False)[:1000]
    expected=dict(summary=summary,selection=[],history_selection=[],designs=[],
                  tree=dict(roots=[],nodes=[]),data_characteristics=[])
    output,output_hash=_document(attempt/'output.json')
    if task.get('answer')!=expected or output!=expected or task.get('reason')!='model_returned_no_plan: '+summary[:1000]:
        raise ValueError('Scout terminal rejected draft sentinel changed')
    outcome,outcome_hash=_document(directory/'outcome.json')
    record=dict(status='blocked',dispatch_allowed=False,claim_sha256=claim_sha,usage=usage)
    expected_outcome=dict(status='blocked',record_sha256=_digest(record),claim_sha256=claim_sha,
                          usage=usage,error_type=None)
    if outcome!=expected_outcome:
        raise ValueError('Scout rejected outcome does not prove a blocked, undispatched draft')
    return dict(task_sha256=task['state_sha256'],input_sha256=hashlib.sha256(raw).hexdigest(),
                usage_sha256=receipt_hash,draft_sha256=draft_hash,feedback_sha256=feedback_hash,
                output_sha256=output_hash,outcome_sha256=outcome_hash)
