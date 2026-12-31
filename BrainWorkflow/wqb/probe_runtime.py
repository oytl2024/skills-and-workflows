"""Execute frozen descriptive probes through the ordinary group-owned WQ SDK.

No model, private market data, new authorization, or separate simulation budget.
The normal Start must bind the preparation digest before entering this driver.
"""
import json
import os
import time
from pathlib import Path

from wqb.lockfile import json_lock_transition_guard
from wqb.probe_plan import select_probe_anchor, unscorable_probe_reason
from wqb.research_group import _read, _write
from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV, check_submission_allowed
from wqb.scout_rounds import (_accepted_location,
                              _allowance, _RECOVERABLE_ACCEPTED_READ_ERRORS)
from wqb.semantic_compilation import _safe
from wqb.simulation_request_policy import CONSERVATIVE_BATCH_CEILING
from wqb.probe_plan import _digest


def verify_probe_binding(run, bundle, manifest, group, config):
    """The immutable lane plan digest must bind the actual probe receipt.

    The mutable snapshot alone is not authority. A self-rehashed replacement
    cannot become a new submission plan after ordinary Start.
    """
    inputs = bundle.get('inputs', {})
    snapshot = manifest.get('start_snapshot', {})
    lanes = group.get('lanes', [])
    owned = [lane for lane in lanes if lane['run_id'] == run.name]
    receipt = bundle.get('receipt_sha256')
    limit = inputs.get('limit')
    if (config.get('deterministic_probe') is not True
            or manifest.get('run_id') != run.name
            or len(owned) != 1 or owned[0]['plan_digest'] != receipt
            or snapshot.get('probe_preparation_sha256') != receipt
            or not isinstance(receipt, str) or not receipt
            or inputs.get('scope') != snapshot.get('selected_scope')
            or inputs.get('scope') != config.get('selected_scope')
            or inputs.get('period') != snapshot.get('measurement_period')
            or inputs.get('period') != config.get('measurement_period')
            or type(limit) is not int or limit < 1
            or limit > group['task_simulation_cap'] - 2 * len(lanes)):
        raise ValueError('probe preparation is not bound to the original Start')


def _authority(run, *, readonly=False):
    from wqb.probe_resource_preparation import verify_probe_preparation
    from wqb.research_group import _digest as group_digest
    from wqb.scout_rounds import _authority as scout_authority
    group, task, start, config = scout_authority(run, readonly=readonly)
    manifest = _read(_safe(run, 'run_manifest.json'))
    marker = _read(_safe(run, 'runtime/group_initialization.json'))
    if marker != dict(group_id=group['group_id'], manifest_sha256=group['manifest_sha256'],
                      start_manifest_sha256=group_digest(manifest)):
        raise ValueError('probe lane initialization authority changed')
    bundle = _read(_safe(run, 'runtime/probe_preparation.json'), max_bytes=16_000_000)
    verify_probe_binding(run, bundle, manifest, group, config)
    return verify_probe_preparation(bundle)


def _poll_batch(client, run, candidates, location, period):
    from wqb import cli, simulator, checker
    from wqb.tree_runtime import measured_row
    progress = simulator.poll_simulation(client, location)
    ids = ([simulator.extract_alpha_id(progress)] if len(candidates) == 1 else
           simulator.resolve_multisimulation_alpha_ids(client, progress, len(candidates)))
    by_identity = {c['simulation_identity']: c for c in candidates}
    events = [dict(expression_hash=c['simulation_identity'], expression=c['expression'],
                   settings=c['settings']) for c in candidates]
    matches = cli._match_frozen_inflight(client, events, ids)
    if len(matches) != len(candidates):
        raise ValueError('probe measurement batch did not exactly match frozen candidates')
    rows = []
    for event, alpha_id, detail in matches:
        candidate = by_identity[event['expression_hash']]
        summary = checker.fetch_check_summary(client, alpha_id, alpha_detail=detail)
        rows.append(measured_row(dict(status='CHECKED', alpha_id=alpha_id,
            scope=candidate['scope'], expression=candidate['expression'],
            expression_hash=candidate['simulation_identity'], settings=candidate['settings'],
            hard_pass=summary.hard_pass, metrics=summary.metrics,
            failed=[c.name for c in summary.failed], pending=[c.name for c in summary.pending],
            warnings=[c.name for c in summary.warnings]), run.name))
    return rows


def _batch_location(run, candidates):
    locations = {_accepted_location(run, c['simulation_identity']) for c in candidates}
    if len(locations) != 1:
        raise ValueError('probe batch does not own one accepted WQ location')
    return locations.pop()


def _exclusive(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as stream:
        json.dump(data, stream, allow_nan=False)


def _checked_record(workdir, claim, location):
    record = _read(_safe(workdir, 'results.json'))
    if (record.get('claim') != claim or record.get('location_sha256') != _digest(location)
            or _read(_safe(workdir, 'checked.json')) != {'results_sha256': _digest(record)}):
        raise ValueError('probe checked receipt changed')
    return record


def _checked(workdir,claim,location):
    return _checked_record(workdir,claim,location)['rows']


def _checked_batch_observations(workdir,claim,location):
    record=_checked_record(workdir,claim,location)
    rows=record['rows'];unscorable=record.get('unscorable',[])
    all_rows=rows+unscorable
    if len(all_rows)!=len(claim['candidates']) or {r['expression_hash'] for r in all_rows}!=set(claim['candidates']):
        raise ValueError('probe checked batch outcomes incomplete')
    return rows,unscorable


def _rejection_binding(run,claim,batch):
    """Only positive HTTP 400 ledger evidence; never infer it from timeout."""
    from wqb.scout_rounds import _ledger
    from wqb.research_group import group_for_run
    ledger=_ledger(run)
    group=group_for_run(run)
    entries=[]
    for candidate in batch:
        identity=candidate['simulation_identity']
        entry=ledger.get(identity,{})
        expected='rejected_batch_400' if len(batch)>1 else 'sent'
        if (entry.get('group_id')!=group['group_id'] or entry.get('run_id')!=run.name
                or entry.get('submission_status')!=expected or entry.get('status_code')!=400
                or entry.get('progress_url')):
            raise ValueError('probe failure does not have exact terminal HTTP 400 evidence')
        entries.append(dict(identity=identity,ledger=entry))
    return dict(claim=claim,status='technical_rejected',http_status=400,ledger_sha256=_digest(entries))


def _checked_rejection(run,workdir,claim,batch):
    saved=_read(_safe(workdir,'technical_rejection.json'))
    expected=_rejection_binding(run,claim,batch)
    if saved!=expected:
        raise ValueError('probe technical rejection receipt changed')
    return list(claim['candidates'])


def verify_probe_dispatch(run, payloads):
    """Reservation-side proof of the exact next sealed descriptive batch.

    This is not a substitute for the account/group budget, identity reserve,
    or network gate. Reconciliation is strictly read-only.
    """
    from wqb.generator import simulation_payload
    run = Path(run).absolute()
    if os.environ.get(CONTROL_ENV) != str(run) or not os.environ.get(DEADLINE_ENV):
        raise ValueError('probe reservation lacks owned runtime')
    check_submission_allowed()
    bundle = _authority(run)
    plan = bundle['plan']
    root = _safe(run, 'probe_runtime')
    actual = payloads if isinstance(payloads, list) else [payloads]
    rows = []
    rejected=[];unscorable=[]
    for offset in range(0, len(plan['candidates']), CONSERVATIVE_BATCH_CEILING):
        batch = plan['candidates'][offset:offset + CONSERVATIVE_BATCH_CEILING]
        workdir = _safe(root, f'batch-{offset}')
        claim = dict(preparation_sha256=bundle['receipt_sha256'], offset=offset,
                     candidates=[c['simulation_identity'] for c in batch])
        seal = _safe(workdir, 'execution.json')
        if not seal.is_file() or _read(seal) != claim:
            raise ValueError('no exact sealed probe reservation')
        if _safe(workdir,'technical_rejection.json').is_file():
            rejected.extend(_checked_rejection(run,workdir,claim,batch))
            continue
        if _safe(workdir, 'checked.json').is_file():
            valid,bad=_checked_batch_observations(workdir,claim,_batch_location(run,batch))
            rows.extend(valid);unscorable.extend(bad)
            continue
        if any(_safe(workdir, name).exists() for name in ('unresolved.json', 'resume.json', 'results.json', 'resume_failure.json')):
            raise ValueError('unresolved probe batch is not submission authority')
        expected = [simulation_payload(c['settings'], c['expression']) for c in batch]
        if actual != expected:
            raise ValueError('probe reservation differs from exact frozen batch')
        if rows or rejected or unscorable:
            select_probe_anchor(plan, rows, plan['measurement_period'], run_dir=run,
                                technical_rejections=rejected,unscorable=unscorable)
        return True
    raise ValueError('probe has no further sealed simulation reservations')


def execute_probe_step(run, config):
    """One bounded batch (or one accepted read reconciliation) per driver step."""
    from wqb import cli, simulator
    from wqb.generator import simulation_payload
    run = Path(run).absolute()
    if os.environ.get(CONTROL_ENV) != str(run) or not os.environ.get(DEADLINE_ENV):
        raise ValueError('probe requires ordinary owned driver runtime')
    if float(os.environ[DEADLINE_ENV]) <= time.monotonic():
        return {'status': 'budget_exhausted'}
    check_submission_allowed()
    root = _safe(run, 'probe_runtime')
    with json_lock_transition_guard(_safe(root, 'driver'), 5, .05, 'probe driver busy'):
        bundle = _authority(run)
        plan = bundle['plan']
        period = plan['measurement_period']
        candidates = plan['candidates']
        rows = []
        rejected=[];unscorable=[]
        for offset in range(0, len(candidates), CONSERVATIVE_BATCH_CEILING):
            batch = candidates[offset:offset + CONSERVATIVE_BATCH_CEILING]
            workdir = _safe(root, f'batch-{offset}')
            claim = dict(preparation_sha256=bundle['receipt_sha256'], offset=offset,
                         candidates=[c['simulation_identity'] for c in batch])
            seal = _safe(workdir, 'execution.json')
            done = _safe(workdir, 'checked.json')
            if _safe(workdir,'technical_rejection.json').is_file():
                if _read(seal)!=claim:raise ValueError('probe rejected execution binding changed')
                rejected.extend(_checked_rejection(run,workdir,claim,batch))
                continue
            if done.exists():
                if _read(seal) != claim:
                    raise ValueError('probe execution binding changed')
                valid,bad=_checked_batch_observations(workdir,claim,_batch_location(run,batch))
                rows.extend(valid);unscorable.extend(bad)
                continue
            resuming = seal.exists()
            if resuming:
                if _read(seal) != claim:
                    raise ValueError('probe execution binding changed')
                error = _read(_safe(workdir, 'unresolved.json'))
                # A local result-contract ValueError may be repaired without
                # a new simulation. This is a bounded read-only re-entry only
                # after every original child has a positively accepted ledger.
                # Measurement-window pending is raised as RequestException by
                # the shared checker. The exact accepted-location proof below
                # is mandatory even for this generic exception; no POST replay.
                if (error.get('error_type') not in (_RECOVERABLE_ACCEPTED_READ_ERRORS | {'ValueError', 'RequestException'})
                        or _safe(workdir, 'resume.json').exists()):
                    return {'status': 'unresolved'}
                try:
                    location = _batch_location(run, batch)
                except (ValueError, OSError, KeyError):
                    return {'status': 'unresolved'}
                _exclusive(_safe(workdir, 'resume.json'), dict(claim=claim, location_sha256=_digest(location)))
            else:
                if _allowance(run) < len(batch):
                    return {'status': 'budget_exhausted'}
                _exclusive(seal, claim)
            client = cli.build_client(dict(request_timeout_seconds=config.get('request_timeout_seconds', 30),
                max_retries=config.get('max_retries', 1), base_backoff_seconds=config.get('base_backoff_seconds', 3),
                active_workflow_run_dir=str(run)))
            client.measurement_window_required = True
            payloads = [simulation_payload(c['settings'], c['expression']) for c in batch]
            def fence(lane, actual):
                check_submission_allowed()
                if (resuming or Path(lane).absolute() != run or _authority(run) != bundle
                        or _read(seal) != claim or (actual if isinstance(actual, list) else [actual]) != payloads):
                    raise ValueError('probe submission differs from frozen owned batch')
            client.before_simulation_reservation = fence
            try:
                if not resuming:
                    location = (simulator.submit_simulation(client, payloads[0]) if len(batch) == 1
                                else simulator.submit_multisimulation(client, payloads))
                if location != _batch_location(run, batch):
                    raise ValueError('probe accepted location changed')
                measured = _poll_batch(client, run, batch, location, period)
                check_submission_allowed()
                if _authority(run) != bundle:
                    raise ValueError('probe preparation changed during measurement')
                # Validate exact full evidence before publishing terminal receipt.
                valid=[row for row in measured if unscorable_probe_reason(row) is None]
                bad=[row for row in measured if unscorable_probe_reason(row) is not None]
                result = select_probe_anchor(plan, rows + valid, period, run_dir=run,
                                            technical_rejections=rejected,unscorable=unscorable+bad)
                if len(measured)!=len(claim['candidates']) or {r['expression_hash'] for r in measured}!=set(claim['candidates']):
                    raise ValueError('probe checked batch incomplete')
                record = dict(claim=claim, location_sha256=_digest(location), rows=valid)
                if bad:record['unscorable']=bad
                _write(_safe(workdir, 'results.json'), record)
                _write(done, {'results_sha256': _digest(record)})
                if result['status'] != 'awaiting_evidence':
                    return result
                return dict(status='checked_batch', measured_count=len(rows)+len(valid),unscorable_count=len(unscorable)+len(bad))
            except Exception as error:
                from requests import HTTPError
                response=getattr(error,'response',None)
                if not resuming and isinstance(error,HTTPError) and response is not None and response.status_code==400:
                    try:
                        binding=_rejection_binding(run,claim,batch)
                    except (OSError,ValueError,KeyError,TypeError):
                        pass # no proven outcome; retain the unresolved fence
                    else:
                        _write(_safe(workdir,'technical_rejection.json'),binding)
                        rejected.extend(claim['candidates'])
                        result=select_probe_anchor(plan,rows,period,run_dir=run,technical_rejections=rejected,unscorable=unscorable)
                        if result['status']!='awaiting_evidence':return result
                        return dict(status='checked_batch',measured_count=len(rows),technical_rejected_count=len(rejected))
                _write(_safe(workdir, 'resume_failure.json' if resuming else 'unresolved.json'),
                       {'error_type': type(error).__name__})
                return {'status': 'unresolved' if resuming else 'awaiting_recovery'}
        return select_probe_anchor(plan, rows, period, run_dir=run,technical_rejections=rejected,unscorable=unscorable)


def read_measured_probe(run):
    """Rebuild complete descriptive evidence from exact owned WQ receipts.

    No dispatch, re-query, or fabricated economic comparison. Can authenticate
    retired (read-only) authority; incomplete or changed evidence is rejected.
    """
    run=Path(run).absolute()
    bundle=_authority(run,readonly=True)
    plan=bundle['plan']
    rows=[]; evidence=[]; rejected=[];unscorable=[]
    root=_safe(run,'probe_runtime')
    for offset in range(0,len(plan['candidates']),CONSERVATIVE_BATCH_CEILING):
        batch=plan['candidates'][offset:offset+CONSERVATIVE_BATCH_CEILING]
        workdir=_safe(root,f'batch-{offset}')
        claim=dict(preparation_sha256=bundle['receipt_sha256'],offset=offset,
                   candidates=[c['simulation_identity'] for c in batch])
        if _read(_safe(workdir,'execution.json'))!=claim:
            raise ValueError('probe execution binding changed')
        if _safe(workdir,'technical_rejection.json').is_file():
            rejected.extend(_checked_rejection(run,workdir,claim,batch))
            evidence.append(dict(offset=offset,technical_rejection_sha256=_digest(_read(
                _safe(workdir,'technical_rejection.json')))))
            continue
        location=_batch_location(run,batch)
        measured,bad=_checked_batch_observations(workdir,claim,location)
        rows.extend(measured);unscorable.extend(bad)
        evidence.append(dict(offset=offset,results_sha256=_read(_safe(workdir,'checked.json'))['results_sha256']))
    result=select_probe_anchor(plan,rows,plan['measurement_period'],run_dir=run,technical_rejections=rejected,unscorable=unscorable)
    if result['status'] not in ('anchor_selected','no_promising_signal'):
        raise ValueError('probe evidence incomplete')
    proof=dict(preparation_sha256=bundle['receipt_sha256'],evidence=evidence,rows=rows,result=result)
    if rejected:proof['technical_rejections']=rejected
    if unscorable:proof['unscorable']=unscorable
    return proof


def verified_probe_observations(run):
    """Descriptive memory facts with exact compiler bindings, never fake pairs."""
    from copy import deepcopy
    run=Path(run).absolute()
    proof=read_measured_probe(run)
    bundle=_authority(run,readonly=True)
    if bundle['receipt_sha256']!=proof['preparation_sha256']:
        raise ValueError('probe resource memory preparation changed')
    by_identity={c['simulation_identity']:c for c in bundle['plan']['candidates']}
    return [dict(deepcopy(row),bindings=deepcopy(by_identity[row['expression_hash']]
                     ['compiler_receipt']['binding']['bindings'])) for row in proof['rows']]
