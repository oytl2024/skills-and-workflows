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
    attempts=receipt.get('attempts',[])
    if (receipt.get('input_sha256')!=hashlib.sha256(raw).hexdigest()
            or receipt.get('checkpoint_type')!='retrieval_research_plan'
            or not isinstance(attempts,list) or not 1<=len(attempts)<=4
            or any(row.get('status')!='measured' for row in attempts)):
        raise ValueError('Scout rejected draft receipt is not input-bound and measured')
    usage=_planning_tokens(paths)
    if (usage['measured_attempts']!=len(attempts) or usage['uncertain_attempts'] or usage['unreadable_receipts']
            or usage['measured_input_plus_output_tokens'] is None):
        raise ValueError('Scout rejected draft usage is uncertain')
    raw_draft,draft_hash=_document(attempt/'planning_last_draft.json')
    feedback,feedback_hash=_document(attempt/'planning_feedback.json')
    phases=[row.get('phase','draft') for row in attempts]
    if not phases or phases[0]!='draft' or phases.count('draft')>2 or any(
            phase not in ('draft','economic_audit') or (phase=='economic_audit' and phases[i-1]!='draft')
            for i,phase in enumerate(phases)):
        raise ValueError('invalid economic review attempt order')
    audit_hashes=[]
    from wqb.scout_economic_audit import digest,validate_audit
    for ordinal,row in enumerate(attempts,1):
        if row.get('phase')!='economic_audit':continue
        context,_=_document(attempt/f'audit-input-{ordinal}.json')
        reply,_=_document(attempt/f'audit-result-{ordinal}.json');reply=validate_audit(reply)
        if (context.get('task_input_sha256')!=task['input_sha256'] or context.get('draft_sha256')!=row.get('draft_sha256')
                or digest(context)!=row.get('audit_input_sha256') or digest(reply)!=row.get('audit_result_sha256')
                or reply['verdict']!=row.get('verdict')):
            raise ValueError('economic rejected draft audit evidence changed')
        audit_hashes.append(digest(dict(context=context,reply=reply)))
        if ordinal==len(attempts) and row['draft_sha256']!=digest(raw_draft):
            raise ValueError('economic audit does not bind returned rejected draft')
    if (not isinstance(raw_draft,dict) or not isinstance(feedback,list) or len(feedback)!=phases.count('draft')
            or not all(isinstance(item,dict) and item.get('attempt')==index and
                       isinstance(item.get('diagnostics'),list) and item['diagnostics']
                       for index,item in enumerate(feedback,1))):
        raise ValueError('Scout rejected draft lacks returned JSON or explicit diagnostics')
    summary='planning_incomplete: '+json.dumps(feedback[-1],ensure_ascii=False)[:1000]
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
                output_sha256=output_hash,outcome_sha256=outcome_hash,
                **({'economic_audit_hashes':audit_hashes} if audit_hashes else {}))


def verified_interrupted_audit_rejection(directory, claim_sha):
    """Recover a metered non-pass audit rejected by the former local byte cap.

    This is not an inferred provider result: both returned JSON messages, the
    audit input and usage receipt must agree. Never authorize execution, replay,
    or repair the old checkpoint. A pass, unknown transport, missing evidence,
    or any other local error still fails closed.
    """
    from wqb.retrieval_research_planning import read_design_task
    from wqb.model_preflight import _owner, _checkpoint_matches
    from wqb.ai_checkpoints import load_ai_checkpoints
    from wqb.research_task_report import _planning_tokens
    from wqb.research_group import _digest
    from wqb.scout_economic_audit import digest, validate_audit, build_task_audit_context

    directory=_safe(Path(directory))
    if any(_safe(directory/name).exists() for name in ('package.json','execution.json','checked.json','results.json','unresolved.json')):
        raise ValueError('interrupted audit has execution evidence')
    task=read_design_task(directory)
    error='executor exit 1: ValueError: economic audit requires bounded nonempty rationale'
    if (task['status']!='unknown' or task.get('result') is not None or task.get('answer') is not None
            or task.get('reason','').strip()!='model_outcome_unknown: RuntimeError: retrieval model failed: '+error):
        raise ValueError('not a known local economic audit contract interruption')
    owner=task['identity']['config'].get('retrieval_review_owner',{})
    if owner.get('mode')!='incremental_scout' or owner.get('claim_sha256')!=claim_sha:
        raise ValueError('interrupted economic audit owner changed')
    paths=list(directory.rglob('planning_token_usage.json'))
    sources=list(directory.glob('stages/ai/ai_checkpoint_runs/*/*/input.json'))
    if len(paths)!=1 or len(sources)!=1 or list(directory.rglob('model_token_usage.json')):
        raise ValueError('interrupted audit needs unique metering evidence')
    source,raw,owned_task=_owner(sources[0])
    attempt=source.parent
    if paths[0]!=attempt/'planning_token_usage.json' or owned_task!=task or not _checkpoint_matches(source,'failed'):
        raise ValueError('interrupted audit checkpoint owner changed')
    checkpoints=[r for r in load_ai_checkpoints(source.parents[3]) if r.get('checkpoint_id')==source.parent.parent.name]
    if len(checkpoints)!=1 or checkpoints[0].get('error','').strip()!=error:
        raise ValueError('interrupted audit failure does not match checkpoint')
    if any(_safe(attempt/name).exists() for name in ('output.json','planning_fault.json','economic_audit_pass.json')):
        raise ValueError('interrupted audit has conflicting output evidence')
    receipt,receipt_hash=_document(paths[0])
    attempts=receipt.get('attempts',[])
    phases=[r.get('phase','draft') for r in attempts]
    if (receipt.get('input_sha256')!=hashlib.sha256(raw).hexdigest()
            or receipt.get('checkpoint_type')!='retrieval_research_plan'
            or phases not in (['draft','economic_audit'],['draft','economic_audit','draft','economic_audit'])
            or any(r.get('status')!='measured' or r.get('attempt')!=i for i,r in enumerate(attempts,1))):
        raise ValueError('interrupted audit usage receipt is not input-bound and measured')
    usage=_planning_tokens(paths)
    if (usage['measured_attempts']!=len(attempts) or usage['uncertain_attempts'] or usage['unreadable_receipts']
            or usage['measured_input_plus_output_tokens'] is None):
        raise ValueError('interrupted audit usage is uncertain')
    raw_draft,draft_hash=_document(attempt/'codex_last_message.json')
    if not isinstance(raw_draft,dict) or raw_draft.get('action')!='fork':
        raise ValueError('interrupted audit has no returned fork')
    audit_hashes=[]
    for ordinal,row in enumerate(attempts,1):
        if row.get('phase')!='economic_audit':continue
        context,_=_document(attempt/f'audit-input-{ordinal}.json')
        reply,_=_document(attempt/f'audit-result-{ordinal}.json')
        reply=validate_audit(reply)
        if (context.get('task_input_sha256')!=task['input_sha256'] or context.get('draft_sha256')!=row.get('draft_sha256')
                or digest(context)!=row.get('audit_input_sha256')):
            raise ValueError('interrupted audit input evidence changed')
        if ordinal==len(attempts):
            if (reply['verdict'] not in ('revise','reject')
                    or not any(len(v.encode('utf-8'))>720 for v in reply.values())
                    or 'audit_result_sha256' in row or 'verdict' in row
                    or context!=dict(draft_sha256=digest(raw_draft),task_input_sha256=task['input_sha256'],
                                    context=build_task_audit_context(task,raw_draft,
                                         include_compiler_semantics='compiler_semantics' in context.get('context',{}),
                                         include_effective_graph='effective_graph' in context.get('context',{}).get('compiler_semantics',{})))):
                raise ValueError('interrupted audit is not a locally blocked non-pass decision')
        elif digest(reply)!=row.get('audit_result_sha256') or reply['verdict']!=row.get('verdict'):
            raise ValueError('preceding audit receipt changed')
        audit_hashes.append(digest(dict(context=context,reply=reply)))
    outcome,outcome_hash=_document(directory/'outcome.json')
    record=dict(status='unknown',dispatch_allowed=False,claim_sha256=claim_sha,usage=usage)
    if outcome!=dict(status='unknown',record_sha256=_digest(record),claim_sha256=claim_sha,usage=usage,error_type=None):
        raise ValueError('interrupted audit has conflicting round status')
    return dict(task_sha256=task['state_sha256'],input_sha256=hashlib.sha256(raw).hexdigest(),
                usage_sha256=receipt_hash,draft_sha256=draft_hash,outcome_sha256=outcome_hash,
                economic_audit_hashes=audit_hashes,interruption='local_audit_rationale_bound')
