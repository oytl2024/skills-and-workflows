"""Recover checks for existing Alpha identities without submitting simulations."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wqb.stage_outcomes import checked_research_rows, research_benchmark_label
from wqb.runtime_control import _write


MAX_CHECK_RECOVERY_ROWS = 30
MAX_CHECK_ATTEMPTS = 3
CHECK_PENDING_RETRY_SECONDS = 60
CHECK_RECOVERY_RECEIPT = 'stages/backtest/check_recovery.json'


def _require_unique_alphas(rows: list[dict]) -> None:
    """Input: validated observations. Output: reject ambiguous check lookup before fetching or writing."""
    if len({row['alpha_id'] for row in rows}) != len(rows):
        raise ValueError('ambiguous Alpha identity for check recovery')



def _adaptive_original(root):
    """Read only the immutable original Scout publication, never the mutable output."""
    from wqb.research_group import group_for_run
    group=group_for_run(root)
    if not group or group.get('scout_fork_limit') is None:
        return None
    from wqb.tree_runtime import verify_adaptive_import, _canonical_rows
    _, view=verify_adaptive_import(root,require_publication=False)
    return [json.loads(line) for line in _canonical_rows(view['rows']).splitlines()]


def _bytes(rows, *, canonical=False):
    if canonical:
        from wqb.tree_runtime import _canonical_rows
        return _canonical_rows(rows).encode('utf-8')
    return ''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows).encode('utf-8')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _same_measurement(root, original, metrics):
    """Check fresh actual dates and economic metrics; never mutate the frozen Scout measurement."""
    from wqb.stage_outcomes import REQUIRED_RESEARCH_METRICS
    from wqb.research_seed_stage import normalize_measured_row
    from wqb.measurement_window import _same_json
    import math
    if not isinstance(metrics,dict) or any(type(metrics.get(k)) not in (int,float)
            or not math.isfinite(metrics[k]) or not _same_json(metrics[k],original['metrics'].get(k))
            for k in REQUIRED_RESEARCH_METRICS):
        raise ValueError('adaptive check recovery measurement metrics changed or missing')
    fresh=normalize_measured_row({**{k:v for k,v in original.items()
        if k not in ('test_period','measurement_period','measurement_scope')},'metrics':metrics},root.name)
    if (fresh.get('test_period') is None or fresh['test_period']!=original.get('test_period')
            or fresh.get('measurement_scope')!=original.get('measurement_scope')):
        raise ValueError('adaptive check recovery measurement window changed or missing')



def _recovered_metrics(original, observed):
    """Only the checker audit and raw check list may be refreshed in this view."""
    from copy import deepcopy
    metrics=deepcopy(original['metrics'])
    for key in ('checks','candidate_evidence','theme_check_observations','submission_routes','platform_full_checks'):
        metrics.pop(key,None)
        if key in observed:
            metrics[key]=deepcopy(observed[key])
    return metrics

def _generation(receipt):
    return {key:receipt[key] for key in ('results','observed_metrics','attempts')}


def _validated_generation(root, originals, targets, generation):
    from wqb.stage_outcomes import validate_checked_rows
    from wqb.seed_policy import _check_names
    from wqb.measurement_window import _same_json
    if not isinstance(generation,dict) or set(generation)!={'results','observed_metrics','attempts'}:
        raise ValueError('adaptive check recovery invalid generation')
    results,metrics,attempts=(generation[k] for k in ('results','observed_metrics','attempts'))
    if (not all(isinstance(v,dict) for v in (results,metrics,attempts))
            or set(results)!=set(metrics) or set(results)-set(attempts)
            or set(attempts)-set(targets) or any(type(n) is not int or not 1<=n<=MAX_CHECK_ATTEMPTS for n in attempts.values())):
        raise ValueError('adaptive check recovery invalid targets or attempts')
    for original in originals:
        identity=original['alpha_id']
        if identity not in results:
            continue
        result=results[identity]
        _same_measurement(root,original,metrics[identity])
        # Only check evidence, including the fresh candidate audit, can change.
        # Economic and technical metadata remain equivalent to the measured row.
        mutable={'hard_pass','failed','pending','warnings','metrics'}
        protected=lambda row:{k:v for k,v in row.items() if k not in mutable}
        if (not isinstance(result,dict) or not _same_json(protected(result),protected(original))
                or not _same_json(result.get('metrics'),_recovered_metrics(original,metrics[identity]))
                or not all(_check_names(result.get(k),status) is not None for k,status in
                    (('failed','FAIL'),('pending','PENDING'),('warnings','WARNING')))
                or not validate_checked_rows([result])):
            raise ValueError('adaptive check recovery changed protected evidence')
    rows=[results.get(row['alpha_id'],row) for row in originals]
    return rows,_bytes(rows)



def _validate_extension(root, previous, current):
    """A retry may extend attempts, never undo a measured terminal check."""
    if previous is None:
        return
    for identity,count in previous['attempts'].items():
        if current['attempts'].get(identity,0)<count:
            raise ValueError('adaptive check recovery attempts rolled back')
    for identity,row in previous['results'].items():
        successor=current['results'].get(identity)
        if successor is None:
            raise ValueError('adaptive check recovery lost a result')
        old_attempts,new_attempts=previous['attempts'][identity],current['attempts'][identity]
        changed=(successor!=row or previous['observed_metrics'][identity]!=current['observed_metrics'][identity])
        if (research_benchmark_label(row,root)!='pending_review' and (changed or new_attempts!=old_attempts)
                or changed and new_attempts<=old_attempts):
            raise ValueError('adaptive check recovery generation changed without an authorized retry')

def verify_adaptive_check_recovery(root, originals, *, require_publication=True):
    """Read-only checked-view proof. Prepared interruption accepts only the two exact byte views.

    With require_publication=False the completed recovered Scout prefix can be
    reconstructed even when Repair has appended additional rows.
    """
    from wqb.semantic_compilation import _safe
    from wqb.measurement_window import _same_json
    from wqb.tree_runtime import _canonical_rows
    root=Path(root)
    originals=[json.loads(line) for line in _canonical_rows(originals).splitlines()]
    initial=_bytes(originals,canonical=True)
    path=_safe(root,CHECK_RECOVERY_RECEIPT)
    data=_safe(root,'all_alphas.jsonl')
    if not path.exists():
        if require_publication and data.read_bytes()!=initial:
            raise ValueError('incremental Scout cumulative publication changed')
        return originals
    receipt=json.loads(path.read_text(encoding='utf-8'))
    targets=[row['alpha_id'] for row in originals if research_benchmark_label(row,root)=='pending_review']
    if (receipt.get('adaptive_check_version')!=1 or receipt.get('run_id')!=root.name
            or receipt.get('input_sha256')!=_sha(initial) or not _same_json(receipt.get('rows'),originals)
            or not targets or len(targets)>MAX_CHECK_RECOVERY_ROWS or receipt.get('target_ids')!=targets
            or receipt.get('status') not in ('running','paused','prepared','completed')):
        raise ValueError('adaptive check recovery source or targets changed')
    _validated_generation(root,originals,targets,_generation(receipt))
    published=receipt.get('published')
    previous=receipt.get('previous_published')
    if published is None:
        if previous is not None or 'output_sha256' in receipt or receipt['status'] in ('prepared','completed'):
            raise ValueError('adaptive check recovery publication missing')
        rows,output=originals,initial
    else:
        rows,output=_validated_generation(root,originals,targets,published)
        prior_rows,prior=(_validated_generation(root,originals,targets,previous) if previous is not None else (originals,initial))
        _validate_extension(root,previous,published)
        _validate_extension(root,published,_generation(receipt))
        if (receipt.get('output_sha256')!=_sha(output) or receipt.get('publication_input_sha256')!=_sha(prior)
                or (receipt['status'] in ('prepared','completed') and published!=_generation(receipt))):
            raise ValueError('adaptive check recovery publication digest changed')
        pending=any(research_benchmark_label(row,root)=='pending_review' for row in rows)
        if receipt['status'] in ('prepared','completed') and (
                receipt.get('publish_status')!=('paused' if pending else 'completed')
                or receipt['status']=='completed' and pending):
            raise ValueError('adaptive check recovery completion status changed')
        if require_publication and receipt['status']=='prepared' and data.read_bytes()==prior:
            return prior_rows
    if require_publication and data.read_bytes()!=output:
        raise ValueError('adaptive check recovery checked publication changed')
    return rows

def recover_pending_checks(root: Path, fetch) -> dict:
    """Input: run Path and (alpha_id:str)->CheckSummary callable. Output: receipt dict. Journal bounded checks and publish atomically."""
    originals=_adaptive_original(root)
    adaptive=originals is not None
    path = root / CHECK_RECOVERY_RECEIPT
    data = root / 'all_alphas.jsonl'
    digest = hashlib.sha256(data.read_bytes()).hexdigest()
    receipt = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if adaptive:
        verify_adaptive_check_recovery(root,originals)
        if receipt and receipt['status']=='prepared':
            # The prior bytes or new bytes were both independently verified.
            # Finalize the prepared write before any further retrieval.
            output=_bytes([receipt['published']['results'].get(r['alpha_id'],r) for r in receipt['rows']])
            if digest!=receipt['output_sha256']:
                temporary=data.with_suffix('.recovery.tmp')
                temporary.write_bytes(output)
                temporary.replace(data)
                digest=_sha(output)
            receipt['status']=receipt['publish_status']
            _write(path,receipt)
        if receipt and receipt.get('status')=='paused' and receipt.get('recovery_eligible') is False:
            return receipt
    if receipt:
        _require_unique_alphas(receipt['rows'])
        if receipt.get('run_id') != root.name:
            raise ValueError('check recovery belongs to another run')
        if digest == receipt.get('output_sha256') and receipt.get('status') == 'prepared':
            receipt['status'] = receipt.get('publish_status', 'completed')
            _write(path, receipt)
        if digest == receipt.get('output_sha256') and receipt.get('status') == 'completed':
            return receipt
        if digest not in {receipt.get('input_sha256'), receipt.get('publication_input_sha256'), receipt.get('output_sha256')}:
            raise ValueError('check recovery input changed; preserve evidence')
        if receipt.get('rate_limit_retry_at') and receipt.get('status') == 'paused':
            if datetime.now(timezone.utc) < datetime.fromisoformat(receipt['rate_limit_retry_at']):
                return receipt
    else:
        rows = checked_research_rows(root)
        _require_unique_alphas(rows)
        targets = [row for row in rows if research_benchmark_label(row, root) == 'pending_review']
        if not rows or not targets or len(targets) > MAX_CHECK_RECOVERY_ROWS:
            raise ValueError('bounded checked identities required for check recovery')
        receipt = {'run_id': root.name, 'input_sha256': digest, 'rows': rows,
                   'target_ids': [row['alpha_id'] for row in targets], 'results': {}, 'attempts': {}, 'status': 'running'}
        if adaptive:
            receipt.update(adaptive_check_version=1,observed_metrics={})
        _write(path, receipt)
    for row in receipt['rows']:
        identity = row['alpha_id']
        if identity not in receipt['target_ids']:
            continue
        saved = receipt['results'].get(identity)
        if saved is not None and research_benchmark_label(saved, root) != 'pending_review':
            continue
        attempts = receipt.setdefault('attempts', {}).get(identity, 0)
        if attempts >= MAX_CHECK_ATTEMPTS:
            continue
        if adaptive:
            # Count a bounded lookup before the request, including a lost response.
            receipt['attempts'][identity]=attempts+1
            _write(path,receipt)
        try:
            summary = fetch(identity)
            if summary.alpha_id != identity:
                raise ValueError('check recovery returned another Alpha identity')
            if adaptive:
                _same_measurement(root,row,summary.metrics)
        except ValueError as error:
            if adaptive:
                receipt.update(status='paused',recovery_eligible=False,blocker=str(error))
                _write(path,receipt)
            raise
        if adaptive:
            receipt['observed_metrics'][identity]=summary.metrics
        receipt['results'][identity] = {**row, 'hard_pass': summary.hard_pass,
            'failed': [item.name for item in summary.failed],
            'pending': [item.name for item in summary.pending],
            'warnings': [item.name for item in summary.warnings], 'metrics': _recovered_metrics(row,summary.metrics) if adaptive else summary.metrics}
        receipt['attempts'][identity] = attempts + 1
        _write(path, receipt)
    rows = [receipt['results'].get(row['alpha_id'], row) for row in receipt['rows']]
    output = _bytes(rows)
    if adaptive:
        _validated_generation(root,receipt['rows'],receipt['target_ids'],_generation(receipt))
    if hashlib.sha256(data.read_bytes()).hexdigest() != digest:
        raise ValueError('checked research changed while recovering checks')
    pending = [row for row in rows if research_benchmark_label(row, root) == 'pending_review']
    retryable = bool(pending) and any(receipt['attempts'].get(row['alpha_id'], 0) < MAX_CHECK_ATTEMPTS for row in pending)
    if adaptive:
        from copy import deepcopy
        receipt['previous_published']=receipt.get('published')
        receipt['published']=deepcopy(_generation(receipt))
    receipt.update(status='prepared', publication_input_sha256=digest,
                   publish_status='paused' if pending else 'completed',
                   blocker='existing Alpha checks remain pending' if pending else '',
                   recovery_eligible=retryable,
                   rate_limit_retry_at=(datetime.now(timezone.utc) + timedelta(seconds=CHECK_PENDING_RETRY_SECONDS)).isoformat() if retryable else '',
                   rate_limit_source_run_dir=str(root / 'stages/backtest/checks') if retryable else '',
                   output_sha256=hashlib.sha256(output).hexdigest())
    _write(path, receipt)
    temporary = data.with_suffix('.recovery.tmp')
    temporary.write_bytes(output)
    temporary.replace(data)
    receipt['status'] = receipt['publish_status']
    _write(path, receipt)
    return receipt
