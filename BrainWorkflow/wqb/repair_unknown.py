"""Original-submission quarantine; no platform requests or resubmission authority."""

import hashlib
import json
from pathlib import Path

from wqb.runtime_control import _write
from wqb.repair_identity import identity_hash_scheme


UNKNOWN_FILE = 'result_unknown.json'
LEGACY_POLL_404 = 'RuntimeError: repair poll terminal HTTP 404; preserve submitted identity'
CHECK_CONTRACT_FAILURE = 'RuntimeError: repair check non-transient RequestException; preserve submitted identity'


def _bound_original_submission(subrun: Path, parent_id: str, parent_hash: str, *, completed: bool = False) -> dict:
    """Input: source Path/parent identifiers. Output: bound evidence dict. Require exactly one original submission and no completion."""
    plan_path, events_path = subrun / 'repair_plan.json', subrun / 'simulation_events.jsonl'
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    if (plan.get('parent_alpha_id') != parent_id or plan.get('parent_expression_hash') != parent_hash
            or plan.get('maximum') != 1 or len(plan.get('variants', [])) != 1):
        raise ValueError('Unknown-result plan identity differs')
    variant = plan['variants'][0]
    if (not identity_hash_scheme(variant) or variant.get('parent_alpha_id') != parent_id
            or variant.get('parent_expression_hash') != parent_hash):
        raise ValueError('Unknown-result variant identity differs')
    events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    relevant = [event for event in events if event.get('expression_hash') == variant['expression_hash']]
    submitted = [event for event in relevant if event.get('event') == 'SUBMITTED']
    completion = [event for event in relevant if event.get('event') == 'SIMULATION_COMPLETED']
    if (len(submitted) != 1 or not isinstance(submitted[0].get('progress_url'), str)
            or not submitted[0]['progress_url'] or not identity_hash_scheme(submitted[0])):
        raise ValueError('Unknown-result submission missing, duplicated or already completed')
    if completed:
        alpha_ids = {event.get('alpha_id') for event in completion}
        if (len(alpha_ids) != 1 or not all(isinstance(value, str) and value.isalnum() for value in alpha_ids)
                or any(not identity_hash_scheme(event) or event.get('parent_alpha_id') != parent_id
                       or event.get('parent_expression_hash') != parent_hash for event in completion)):
            raise ValueError('Exact original completion is unavailable')
    elif any(event.get('alpha_id') or event.get('event') in {'SIMULATION_COMPLETED', 'CHECKED'} for event in relevant):
        raise ValueError('Original result already has completion evidence')
    if any(submitted[0].get(key) != variant.get(key) for key in
            ('expression', 'settings', 'parent_alpha_id', 'parent_expression_hash')):
        raise ValueError('Unknown-result submission differs from plan')
    if not completed and (subrun / 'all_alphas.jsonl').exists():
        if any(json.loads(line).get('expression_hash') == variant['expression_hash']
               for line in (subrun / 'all_alphas.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()):
            raise ValueError('Unknown-result checked evidence already exists')
    return {'parent_alpha_id': parent_id, 'parent_expression_hash': parent_hash,
        'expression_hash': variant['expression_hash'], 'progress_url': submitted[0]['progress_url'],
        'plan_sha256': hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        'events_sha256': hashlib.sha256(events_path.read_bytes()).hexdigest()}


def bound_unknown_evidence(subrun: Path, parent_id: str, parent_hash: str, *, completed: bool = False) -> dict:
    return {'schema_version': 1, 'status': 'result_unknown', 'http_status': 404, 'phase': 'poll',
        **_bound_original_submission(subrun, parent_id, parent_hash, completed=completed),
        'automatic_resubmission_allowed': False, 'budget_refunded': False,
        'remeasurement_requires_separate_authorization': True, 'remeasurement_attempt_limit_if_authorized': 1}


def record_unknown(subrun: Path, parent_id: str, parent_hash: str) -> Path:
    """Input: original source and parent identities. Output: immutable receipt Path. Do not alter journals or quota."""
    payload = bound_unknown_evidence(subrun, parent_id, parent_hash)
    path = subrun / UNKNOWN_FILE
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8')) != payload:
            raise ValueError('Unknown-result evidence changed')
    else:
        _write(path, payload)
    return path


def _attempt_source(root: Path, attempt: dict) -> Path:
    """Input: run and attempt. Output: exact source Path. Bind legacy base or AI iteration plus full variant."""
    base = (root / 'stages/repair/parents' /
        (attempt['parent_alpha_id'] + '-' + attempt['parent_expression_hash'][:12])).resolve()
    subrun = Path(attempt['source_run_dir']).resolve()
    if not subrun.is_relative_to((root / 'stages/repair/parents').resolve()) or attempt.get('max_simulations') != 1:
        raise ValueError('Unknown-result source outside attempt')
    if attempt.get('legacy') is True:
        if subrun != base:
            raise ValueError('Legacy attempt cannot use another iteration')
    else:
        plan = attempt.get('plan', {})
        digest = plan.get('evidence_digest', '')
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('Unknown-result AI iteration identity missing')
        from wqb.repair_runtime import _iteration_key
        if subrun != (base / 'iterations' / _iteration_key(root, digest)).resolve():
            raise ValueError('Unknown-result AI iteration differs')
        source_plan = json.loads((subrun / 'repair_plan.json').read_text(encoding='utf-8'))
        if json.dumps(source_plan.get('variants'), sort_keys=True, allow_nan=False) != json.dumps(plan.get('variants'), sort_keys=True, allow_nan=False):
            raise ValueError('Unknown-result attempt variant differs')
    return subrun


def submitted_progress_source(root: Path, attempt: dict) -> Path | None:
    """Prove one original accepted poll/check contract recovery, never a new POST."""
    completed = attempt.get('blocker') == CHECK_CONTRACT_FAILURE
    if (attempt.get('phase') != 'blocked' or attempt.get('legacy') is not False
            or (not completed and attempt.get('blocker') != 'SimulationResultError: simulation progress missing alpha id')
            or attempt.get('progress_contract_recovery_used') is True
            or attempt.get('actions') != [{'repair_plan': attempt.get('plan')}]):
        return None
    try:
        import re
        subrun = _attempt_source(root, attempt)
        proof = _bound_original_submission(subrun, attempt['parent_alpha_id'], attempt['parent_expression_hash'], completed=completed)
        if not re.fullmatch(r'https://api\.worldquantbrain\.com/simulations/[A-Za-z0-9_-]+', proof['progress_url']):
            return None
        if (subrun / UNKNOWN_FILE).exists():
            return None
        events = [json.loads(line) for line in (subrun/'simulation_events.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        variants = attempt['plan']['variants']
        expected = ['SUBMIT_INTENT','SUBMITTED'] + (['SIMULATION_COMPLETED'] if completed else [])
        if ([json.loads(line) for line in (subrun/'planned_candidates.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()] != variants
                or [e['event'] for e in events if e['event'] != 'PROGRESS_WAIT'] != expected
                or any(e.get('expression_hash') != proof['expression_hash'] for e in events)
                or any({k:e.get(k) for k in variants[0]} != variants[0] for e in events if e['event'] != 'PROGRESS_WAIT')):
            return None
        if completed:
            # Old check failures did not retain a typed reason. Only a complete
            # journal *and* an independent accepted ledger permit one diagnostic
            # check replay under repaired code. Unknown claims stay fenced.
            from wqb.research_group import group_for_run, _shared_directory
            group = group_for_run(root)
            if group is None or (subrun/'all_alphas.jsonl').exists():
                return None
            group_id = group['group_id']
            shared = _shared_directory(root.parent/'research_groups'/group_id)
            claim = json.loads((shared/'simulation_reservations.json').read_text(encoding='utf-8')).get(proof['expression_hash'], {})
            if any(claim.get(k) != v for k,v in dict(group_id=group_id,run_id=root.name,
                    submission_status='sent',status_code=201,progress_url=proof['progress_url']).items()):
                return None
        return subrun
    except (OSError, ValueError, KeyError, TypeError):
        return None


DEFERRED_PROGRESS_MIN_WAIT_SECONDS=1800


def deferred_progress_proof(root,attempt):
    """Bind a long-running accepted arm to its immutable original journal prefix.

    Later completion may append evidence, never rewrite the accepted prefix.
    This proves only pending deferral eligibility, not a result or new POST.
    """
    from datetime import datetime
    import re
    from wqb.research_group import group_for_run,_shared_directory
    try:
        saved=attempt.get('deferred_progress')
        if (saved is None and (attempt.get('phase')!='waiting' or attempt.get('children'))
                or attempt.get('legacy') is not False or attempt.get('max_simulations')!=1
                or attempt.get('plan',{}).get('planner_kind')!='deterministic'
                or attempt.get('actions')!=[{'repair_plan':attempt.get('plan')}]
                or len(attempt['plan'].get('variants',[]))!=1):return None
        subrun=_attempt_source(Path(root),attempt);variant=attempt['plan']['variants'][0]
        identity=variant['expression_hash'];plan_path=subrun/'repair_plan.json'
        plan=json.loads(plan_path.read_bytes())
        if (plan!=dict(parent_alpha_id=attempt['parent_alpha_id'],parent_expression_hash=attempt['parent_expression_hash'],maximum=1,variants=[variant])
                or not identity_hash_scheme(variant)
                or [json.loads(line) for line in (subrun/'planned_candidates.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]!=[variant]):return None
        journal=subrun/'simulation_events.jsonl'
        if not journal.is_file() or journal.stat().st_size>16_000_000:return None
        lines=journal.read_bytes().splitlines(keepends=True)
        n=saved['journal_prefix_lines'] if isinstance(saved,dict) else len(lines)
        if type(n) is not int or n<4 or n>len(lines):return None
        prefix=b''.join(lines[:n]);events=[json.loads(x) for x in lines[:n]]
        submitted=events[1];url=submitted.get('progress_url')
        if (events[0]!=dict(event='SUBMIT_INTENT',**variant) or submitted.get('event')!='SUBMITTED'
                or any(submitted.get(k)!=v for k,v in variant.items())
                or not isinstance(url,str) or not re.fullmatch(r'(?:https://api\.worldquantbrain\.com)?/simulations/[A-Za-z0-9_-]+',url)
                or any(e.get('event')!='PROGRESS_WAIT' or e.get('phase')!='poll'
                       or e.get('http_status') not in (200,202) or e.get('error_type')!='SimulationPollTimeout'
                       or e.get('expression_hash')!=identity for e in events[2:])):return None
        waits=[datetime.fromisoformat(e['next_poll_at']) for e in events[2:]]
        if any(x.tzinfo is None for x in waits) or any(a>=b for a,b in zip(waits,waits[1:])):return None
        span=(waits[-1]-waits[0]).total_seconds()
        if span<DEFERRED_PROGRESS_MIN_WAIT_SECONDS:return None
        group=group_for_run(Path(root))
        if group is None:return None
        gid=group['group_id'];shared=_shared_directory(Path(root).parent/'research_groups'/gid)
        claim=json.loads((shared/'simulation_reservations.json').read_bytes()).get(identity,{})
        if any(claim.get(k)!=v for k,v in dict(group_id=gid,run_id=Path(root).name,submission_status='sent',status_code=201,progress_url=url).items()):return None
        proof=dict(expression_hash=identity,progress_url=url,group_id=gid,run_id=Path(root).name,
                   parent_alpha_id=attempt['parent_alpha_id'],parent_expression_hash=attempt['parent_expression_hash'],
                   plan_sha256=hashlib.sha256(plan_path.read_bytes()).hexdigest(),
                   journal_prefix_sha256=hashlib.sha256(prefix).hexdigest(),journal_prefix_lines=n,
                   first_wait_at=waits[0].isoformat(),last_wait_at=waits[-1].isoformat(),wait_span_seconds=span,
                   automatic_resubmission_allowed=False,budget_refunded=False)
        return proof if saved is None or proof==saved else None
    except (OSError,ValueError,KeyError,TypeError,OverflowError):return None


WINDOW_CONFLICT_FILE = 'measurement_window_conflict.json'
WINDOW_CONFLICT_BLOCKER = ('RuntimeError: repair check non-transient RequestException: '
    'measurement window invalid PNL response or cache write; preserve submitted identity')


def _completed_window_source(root, attempt):
    """Bind exact completed single arm, accepted account reservation and journal; no write or network."""
    import re
    from wqb.research_group import group_for_run, _shared_directory
    if (attempt.get('legacy') is not False or attempt.get('actions') != [{'repair_plan':attempt.get('plan')}]
            or attempt.get('children')):
        raise ValueError('window conflict attempt is not an original unchecked deterministic arm')
    subrun=_attempt_source(root,attempt)
    variant=attempt['plan']['variants'][0]
    source=_bound_original_submission(subrun,attempt['parent_alpha_id'],attempt['parent_expression_hash'],completed=True)
    events=[json.loads(line) for line in (subrun/'simulation_events.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    completion=[e for e in events if e.get('event')=='SIMULATION_COMPLETED']
    if (not re.fullmatch(r'(?:https://api\.worldquantbrain\.com)?/simulations/[A-Za-z0-9_-]+',source['progress_url'])
            or (subrun/UNKNOWN_FILE).exists() or (subrun/'all_alphas.jsonl').exists()
            or [json.loads(line) for line in (subrun/'planned_candidates.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]!=[variant]
            or [e['event'] for e in events if e['event']!='PROGRESS_WAIT']!=['SUBMIT_INTENT','SUBMITTED','SIMULATION_COMPLETED']
            or any(e.get('expression_hash')!=source['expression_hash'] for e in events)
            or any({k:e.get(k) for k in variant}!=variant for e in events if e['event']!='PROGRESS_WAIT')
            or len(completion)!=1):
        raise ValueError('window conflict original completed journal differs')
    group=group_for_run(root)
    if group is None:raise ValueError('window conflict needs verified group')
    gid=group['group_id']
    shared=_shared_directory(root.parent/'research_groups'/gid)
    claim=json.loads((shared/'simulation_reservations.json').read_text(encoding='utf-8')).get(source['expression_hash'],{})
    if any(claim.get(k)!=v for k,v in dict(group_id=gid,run_id=root.name,
            submission_status='sent',status_code=201,progress_url=source['progress_url']).items()):
        raise ValueError('window conflict accepted claim differs')
    return subrun,source,completion[0]['alpha_id'],variant


def _conflict_envelope(root,attempt,detail,pnl):
    from wqb.measurement_window import make_window_conflict_evidence,_same_json
    from wqb.simulation_settings_contract import reported_mode_conflicts
    subrun,source,aid,variant=_completed_window_source(root,attempt)
    proof=make_window_conflict_evidence(aid,detail,pnl)
    settings=proof['reported_settings']
    if (proof['reported_expression']!=variant['expression'] or reported_mode_conflicts(variant['settings'],settings)
            or any(k not in settings or not _same_json(v,settings[k]) for k,v in variant['settings'].items())):
        raise ValueError('window conflict detail is not the exact original arm')
    from wqb.measurement_window import _hash
    proof=dict(proof,original_submission=source)
    proof['receipt_sha256']=_hash(proof)
    return subrun,dict(alpha_detail=detail,pnl_recordset=pnl,proof=proof)


def record_window_conflict(root,attempt,detail,pnl):
    """Capture factual raw contradictory data for an exact accepted completed arm; no checked row."""
    subrun,envelope=_conflict_envelope(root,attempt,detail,pnl)
    path=subrun/WINDOW_CONFLICT_FILE
    if path.exists():
        if json.loads(path.read_text(encoding='utf-8'))!=envelope:
            raise ValueError('window conflict receipt changed')
    else:_write(path,envelope)
    return envelope['proof']


def window_conflict_source(root,attempt):
    """Independently re-prove immutable incompatible observation; no simulation authority."""
    if not (attempt.get('phase')=='unscorable' or
            (attempt.get('phase')=='blocked' and attempt.get('blocker')==WINDOW_CONFLICT_BLOCKER)
            or attempt.get('phase') in {'ready','waiting'}):
        return None
    try:
        subrun=_attempt_source(root,attempt)
        path=subrun/WINDOW_CONFLICT_FILE
        if not path.is_file() or path.stat().st_size>4_016_384:return None
        saved=json.loads(path.read_text(encoding='utf-8'))
        bound,envelope=_conflict_envelope(root,attempt,saved['alpha_detail'],saved['pnl_recordset'])
        if bound!=subrun or saved!=envelope:return None
        if attempt.get('phase')=='unscorable' and attempt.get('window_conflict')!=envelope['proof']:
            return None
        return subrun,envelope['proof']
    except (OSError,ValueError,KeyError,TypeError,OverflowError,RecursionError):return None


def pending_window_qualification(root, attempt):
    """Nominate an exact accepted but noncomparable alpha for independent read-only checks.

    No checked experiment, approval, or submission authority is created. The raw
    snapshot is historical; a separate fresh full server check is still required.
    """
    from wqb.candidate_evidence import _checks, SUBMISSION_CHECKS
    from wqb.measurement_window import _hash
    if attempt.get('phase') != 'unscorable':
        return None
    conflict = window_conflict_source(Path(root), attempt)
    if conflict is None:
        return None
    subrun, proof = conflict
    try:
        detail = json.loads((subrun / WINDOW_CONFLICT_FILE).read_text(encoding='utf-8'))['alpha_detail']
        aid = proof['alpha_id']
        if (_hash(detail) != proof['alpha_sha256'] or detail.get('id') != aid
                or detail.get('status') != 'UNSUBMITTED' or detail.get('type') != 'REGULAR'):
            return None
        checks = _checks(detail)
        if checks is None:
            return None
        baseline = {c['name']: c['result'].upper() for c in checks if c['name'] not in SUBMISSION_CHECKS}
        required = {'LOW_SHARPE', 'LOW_FITNESS', 'LOW_TURNOVER', 'HIGH_TURNOVER',
                    'CONCENTRATED_WEIGHT', 'LOW_SUB_UNIVERSE_SHARPE'}
        if (any(baseline.get(name) != 'PASS' for name in required)
                or any(status not in {'PASS', 'WARNING'} for status in baseline.values())):
            return None
        submission = {c['name']: c['result'].upper() for c in checks if c['name'] in SUBMISSION_CHECKS}
        if any(submission.get(name) not in {None, 'PASS', 'WARNING', 'PENDING'}
               for name in ('SELF_CORRELATION', 'PROD_CORRELATION', 'REGULAR_SUBMISSION')):
            return None
        pending = {name for name, result in submission.items() if result == 'PENDING'}
        pending.update(name for name in ('SELF_CORRELATION', 'PROD_CORRELATION', 'REGULAR_SUBMISSION')
                       if submission.get(name) != 'PASS')
        return dict(alpha_id=aid, expression_hash=proof['original_submission']['expression_hash'],
                    expression=proof['reported_expression'], settings=proof['reported_settings'],
                    metrics=proof['reported_metrics'], baseline_checks=baseline, pending=sorted(pending),
                    status='awaiting_full_check', comparable=False, submission_qualified=False,
                    original_receipt_sha256=proof['receipt_sha256'])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None

def window_conflict_trace(parent,proof):
    return dict(schema_version=1,baseline=parent,outcome='inconclusive',metric_changes={},
                submission_qualified=False,reason='Server PNL and reported IS window conflict; not a comparable experiment',
                window_conflict=proof)


def quarantine_source(root: Path, attempt: dict) -> Path | None:
    """Input: run Path and attempt dict. Output: validated source or None. Read-only eligibility, never treats404 as failure."""
    if not (attempt.get('phase') == 'result_unknown' or
            (attempt.get('phase') == 'blocked' and attempt.get('blocker') == LEGACY_POLL_404)):
        return None
    try:
        subrun = _attempt_source(root, attempt)
        payload = bound_unknown_evidence(subrun, attempt['parent_alpha_id'], attempt['parent_expression_hash'])
        if attempt.get('phase') == 'result_unknown' or (subrun / UNKNOWN_FILE).exists():
            if json.loads((subrun / UNKNOWN_FILE).read_text(encoding='utf-8')) != payload:
                return None
        return subrun
    except (OSError, ValueError, KeyError, TypeError):
        return None


def local_completion_source(root: Path, attempt: dict) -> Path | None:
    """Input: run and exact blocked404 attempt. Output: bound completion source or None. Never polls or submits."""
    if attempt.get('phase') != 'blocked' or attempt.get('blocker') != LEGACY_POLL_404:
        return None
    try:
        subrun = _attempt_source(root, attempt)
        bound_unknown_evidence(subrun, attempt['parent_alpha_id'], attempt['parent_expression_hash'], completed=True)
        return subrun
    except (OSError, ValueError, KeyError, TypeError):
        return None
