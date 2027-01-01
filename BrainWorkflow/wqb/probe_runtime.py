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
    from wqb.probe_resource_preparation import verify_probe_preparation, verify_frozen_probe_preparation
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
    if readonly:
        return verify_frozen_probe_preparation(bundle, manifest['start_snapshot']['probe_preparation_sha256'])
    if bundle.get('campaign_source') or bundle.get('campaign_reverse_source'):
        from wqb.research_campaign import verify_campaign_bundle
        verify_frozen_probe_preparation(bundle,manifest['start_snapshot']['probe_preparation_sha256'])
        return verify_campaign_bundle(run.parent,bundle,sealed=True)
    return verify_probe_preparation(bundle,root=run.parent)


def _child_path(workdir, identity):
    return _safe(workdir, 'child-' + identity + '.json')


def _window_conflict_record(workdir,claim,location,candidate,period,alpha_id,detail,pnl,*,write=False):
    """Bind raw contradictory observation to the original accepted slot, never a checked result."""
    from wqb.measurement_window import make_window_conflict_evidence,verified_conflict_proof
    identity=candidate['simulation_identity']
    proof=make_window_conflict_evidence(alpha_id,detail,pnl)
    if identity not in claim['candidates'] or not verified_conflict_proof(proof,alpha_id,candidate['expression'],candidate['settings']):
        raise ValueError('probe window conflict does not match its original candidate')
    row=dict(status='UNSCORABLE',alpha_id=alpha_id,expression_hash=identity,expression=candidate['expression'],
        settings=candidate['settings'],scope=candidate['scope'],requested_period=period,hard_pass=False,
        window_conflict=proof)
    body=dict(claim=claim,location_sha256=_digest(location),identity=identity,alpha_detail=detail,pnl_recordset=pnl,proof=proof)
    record=dict(body,sha256=_digest(body))
    path=_safe(workdir,'window-conflict-'+identity+'.json')
    if write and not path.exists():_write(path,record)
    if _read(path,max_bytes=4_016_384)!=record:raise ValueError('probe raw window conflict receipt changed')
    return row


def _verify_conflict_child(workdir,claim,location,candidate,period,row):
    raw=_read(_safe(workdir,'window-conflict-'+candidate['simulation_identity']+'.json'),max_bytes=4_016_384)
    exact=_window_conflict_record(workdir,claim,location,candidate,period,row['alpha_id'],raw['alpha_detail'],raw['pnl_recordset'])
    if exact!=row:raise ValueError('probe window conflict row changed')


def _validate_child(plan, row, period, run):
    bad=unscorable_probe_reason(row) is not None
    select_probe_anchor(plan, [] if bad else [row], period, run_dir=run,
                        unscorable=[row] if bad else [])


def _read_child(workdir, claim, location, candidate, plan, period, run):
    identity=candidate['simulation_identity']
    path=_child_path(workdir,identity)
    if not path.is_file():
        return None
    receipt=_read(path)
    body=dict(claim=claim,location_sha256=_digest(location),identity=identity,row=receipt['row'])
    if receipt!=dict(body,sha256=_digest(body)) or receipt['row'].get('expression_hash')!=identity:
        raise ValueError('probe child checkpoint changed')
    _validate_child(plan,receipt['row'],period,run)
    if receipt['row'].get('status')=='UNSCORABLE':
        _verify_conflict_child(workdir,claim,location,candidate,period,receipt['row'])
    return receipt


def _failure_receipt(error):
    # Persist classified local diagnostics only, never arbitrary exception text,
    # remote response bodies, credentials, or URLs.
    result={'error_type':type(error).__name__}
    if getattr(error,'measurement_window_pending',False) is True:
        reason=getattr(error,'measurement_reason',None)
        known={'invalid Alpha or local cache','total deadline exhausted','invalid request timeout',
               'GET attempts exhausted','GET exceeded total deadline','PNL response byte budget exceeded',
               'invalid PNL response or cache write','PNL not ready within bounded attempts/deadline','PNL not ready'}
        result['measurement_reason']=reason if reason in known else 'unknown measurement reason'
        alpha=getattr(error,'alpha_id',None)
        if isinstance(alpha,str) and 0<len(alpha)<=128 and all(c.isascii() and (c.isalnum() or c in '_-') for c in alpha):
            result['alpha_id']=alpha
    return result


def _poll_batch(client, run, candidates, location, period, *, workdir, claim, plan):
    from wqb import cli, simulator, checker
    from wqb.tree_runtime import measured_row
    from requests import RequestException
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
    pending = None
    for event, alpha_id, detail in matches:
        check_submission_allowed()
        candidate = by_identity[event['expression_hash']]
        cached=_read_child(workdir,claim,location,candidate,plan,period,run)
        if cached is not None:
            if cached['row']['alpha_id']!=alpha_id:
                raise ValueError('probe child Alpha identity changed')
            rows.append(cached['row'])
            continue
        try:
            summary = checker.fetch_check_summary(client, alpha_id, alpha_detail=detail)
            from wqb.submission_routes import bind_route_fields
            summary=bind_route_fields(summary,candidate)
        except RequestException as error:
            # Only the shared measurement-window pending contract permits
            # another independently matched child to be measured. Global
            # cancellation/deadline checks remain in force.
            if not getattr(error,'measurement_window_pending',False):
                raise
            payload=getattr(error,'window_conflict_payload',None)
            if (getattr(error,'measurement_reason',None)=='verified PNL date conflict'
                    and getattr(error,'alpha_id',None)==alpha_id and isinstance(payload,dict)):
                check_submission_allowed()
                row=_window_conflict_record(workdir,claim,location,candidate,period,alpha_id,
                    payload['alpha_detail'],payload['pnl_recordset'],write=True)
                _validate_child(plan,row,period,run)
                body=dict(claim=claim,location_sha256=_digest(location),identity=candidate['simulation_identity'],row=row)
                _write(_child_path(workdir,candidate['simulation_identity']),dict(body,sha256=_digest(body)))
                rows.append(row)
                continue
            if pending is None: pending=error
            continue
        row=measured_row(dict(status='CHECKED', alpha_id=alpha_id,
            scope=candidate['scope'], expression=candidate['expression'],
            expression_hash=candidate['simulation_identity'], settings=candidate['settings'],
            hard_pass=summary.hard_pass, metrics=summary.metrics,
            failed=[c.name for c in summary.failed], pending=[c.name for c in summary.pending],
            warnings=[c.name for c in summary.warnings]), run.name)
        _validate_child(plan,row,period,run)
        check_submission_allowed()
        body=dict(claim=claim,location_sha256=_digest(location),identity=candidate['simulation_identity'],row=row)
        _write(_child_path(workdir,candidate['simulation_identity']),dict(body,sha256=_digest(body)))
        rows.append(row)
    if pending is not None:
        raise pending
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


def _checked_batch_observations(workdir,claim,location,*,batch=None,plan=None,run=None):
    record=_checked_record(workdir,claim,location)
    rows=record['rows'];unscorable=record.get('unscorable',[])
    all_rows=rows+unscorable
    if len(all_rows)!=len(claim['candidates']) or {r['expression_hash'] for r in all_rows}!=set(claim['candidates']):
        raise ValueError('probe checked batch outcomes incomplete')
    for row in unscorable:
        if row.get('status')=='UNSCORABLE':
            if batch is None or plan is None or run is None:raise ValueError('window conflict needs original batch proof')
            candidate=next((c for c in batch if c['simulation_identity']==row['expression_hash']),None)
            if candidate is None:raise ValueError('window conflict candidate missing')
            receipt=_read_child(workdir,claim,location,candidate,plan,plan['measurement_period'],run)
            if not receipt or receipt['row']!=row:raise ValueError('window conflict child checkpoint changed')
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
    if bundle.get('campaign_source'):raise ValueError('historical campaign parent has no probe POST authority')
    root = _safe(run, 'probe_runtime')
    if _verify_plan_dispatch(run,bundle,root,payloads):return True
    base=_read_plan_measurements(run,bundle,root,allow_partial=False)
    reverse=_reverse_bundle(run,bundle,base,readonly=False)
    if reverse and _verify_plan_dispatch(run,reverse,_safe(root,'reverse'),payloads):return True
    raise ValueError('probe has no further sealed simulation reservations')


def _verify_plan_dispatch(run,bundle,root,payloads):
    from wqb.generator import simulation_payload
    plan=bundle['plan']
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
            valid,bad=_checked_batch_observations(workdir,claim,_batch_location(run,batch),batch=batch,plan=plan,run=run)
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
    return False


def execute_probe_step(run, config):
    """One bounded batch (or one accepted read reconciliation) per driver step."""
    run = Path(run).absolute()
    if os.environ.get(CONTROL_ENV) != str(run) or not os.environ.get(DEADLINE_ENV):
        raise ValueError('probe requires ordinary owned driver runtime')
    if float(os.environ[DEADLINE_ENV]) <= time.monotonic():
        return {'status': 'budget_exhausted'}
    check_submission_allowed()
    root = _safe(run, 'probe_runtime')
    with json_lock_transition_guard(_safe(root, 'driver'), 5, .05, 'probe driver busy'):
        bundle = _authority(run)
        if bundle.get('campaign_source'):
            from wqb.research_campaign import campaign_parent_proof
            marker=_safe(root,'campaign_use.json')
            if not marker.exists():
                check_submission_allowed()
                _exclusive(marker,dict(preparation_sha256=bundle['receipt_sha256'],source_reference=bundle['campaign_source']['source_reference']))
            return campaign_parent_proof(run,bundle)['result']
        base_result=_execute_plan_step(run,config,bundle,root,original=bundle)
        if base_result['status'] not in ('anchor_selected','no_promising_signal'):
            return base_result
        base=_read_plan_measurements(run,bundle,root,allow_partial=False)
        reverse=_reverse_bundle(run,bundle,base,readonly=False)
        if reverse is None:
            if not _seal_reverse(run,bundle,base):
                return base_result
            return dict(status='checked_batch',measured_count=len(base['rows']))
        result=_execute_plan_step(run,config,reverse,_safe(root,'reverse'),original=bundle)
        if result['status'] not in ('anchor_selected','no_promising_signal'):
            return result
        return read_measured_probe(run)['result']


def _execute_plan_step(run,config,bundle,root,*,original):
    from wqb import cli, simulator
    from wqb.generator import simulation_payload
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
            valid,bad=_checked_batch_observations(workdir,claim,_batch_location(run,batch),batch=batch,plan=plan,run=run)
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
            if (resuming or Path(lane).absolute() != run or _authority(run) != original
                    or _read(seal) != claim or (actual if isinstance(actual, list) else [actual]) != payloads):
                raise ValueError('probe submission differs from frozen owned batch')
        client.before_simulation_reservation = fence
        try:
            if not resuming:
                location = (simulator.submit_simulation(client, payloads[0]) if len(batch) == 1
                            else simulator.submit_multisimulation(client, payloads))
            if location != _batch_location(run, batch):
                raise ValueError('probe accepted location changed')
            measured = _poll_batch(client, run, batch, location, period, workdir=workdir, claim=claim, plan=plan)
            check_submission_allowed()
            if _authority(run) != original:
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
                   _failure_receipt(error))
            return {'status': 'unresolved' if resuming else 'awaiting_recovery'}
    return select_probe_anchor(plan, rows, period, run_dir=run,technical_rejections=rejected,unscorable=unscorable)

def read_measured_probe(run, *, allow_partial=False):
    """Rebuild complete descriptive evidence from exact owned WQ receipts.

    No dispatch, re-query, or fabricated economic comparison. Can authenticate
    retired (read-only) authority; incomplete or changed evidence is rejected
    by default. Partial projection only preserves proved observations and
    reports unresolved work; never grants dispatch or submission authority.
    """
    run=Path(run).absolute()
    bundle=_authority(run,readonly=True)
    if bundle.get('campaign_source'):
        from wqb.research_campaign import campaign_parent_proof
        return campaign_parent_proof(run,bundle,allow_partial=allow_partial)
    root=_safe(run,'probe_runtime')
    base=_read_plan_measurements(run,bundle,root,allow_partial=allow_partial)
    reverse=_reverse_bundle(run,bundle,base,readonly=True)
    if reverse is None:return base
    measured=_read_plan_measurements(run,reverse,_safe(root,'reverse'),allow_partial=allow_partial)
    plan={k:v for k,v in bundle['plan'].items() if k!='plan_sha256'}
    plan['candidates']=plan['candidates']+reverse['plan']['candidates']
    plan['reverse_plan_sha256']=reverse['plan']['plan_sha256']
    plan['plan_sha256']=_digest(plan)
    output=dict(base)
    output['rows']=base['rows']+measured['rows']
    output['evidence']=base['evidence']+[dict(item,phase='reverse') for item in measured['evidence']]
    for key in ('technical_rejections','unscorable'):
        values=base.get(key,[])+measured.get(key,[])
        if values:output[key]=values
    incomplete=base.get('incomplete_batches',[])+[dict(item,phase='reverse') for item in measured.get('incomplete_batches',[])]
    if incomplete:output['incomplete_batches']=incomplete
    output['result']=select_probe_anchor(plan,output['rows'],plan['measurement_period'],run_dir=run,
        technical_rejections=output.get('technical_rejections',[]),unscorable=output.get('unscorable',[]))
    output['reverse_plan']=reverse['plan']
    return output


def read_proven_probe_source(run,bundle,identity):
    """Read the exact measured original candidate from its sealed owning batch.

    Caller has already authenticated original preparation against group/Start.
    Reverse children retain full base-plan derivation verification. Unresolved,
    rejected and unscorable observations are never imported as measured parents.
    """
    run=Path(run).absolute()
    plan=bundle['plan']
    matches=[i for i,c in enumerate(plan['candidates']) if c['simulation_identity']==identity]
    if not matches:
        proof=read_measured_probe(run,allow_partial=True)
        candidates=[c for c in proof.get('reverse_plan',{}).get('candidates',[]) if c['simulation_identity']==identity]
        rows=[r for r in proof['rows'] if r['expression_hash']==identity]
        if len(candidates)!=1 or len(rows)!=1:raise ValueError('source probe measurement missing or ambiguous')
        return dict(candidate=candidates[0],row=rows[0])
    if len(matches)!=1:raise ValueError('duplicate source probe identity')
    index=matches[0];candidate=plan['candidates'][index]
    offset=index//CONSERVATIVE_BATCH_CEILING*CONSERVATIVE_BATCH_CEILING
    batch=plan['candidates'][offset:offset+CONSERVATIVE_BATCH_CEILING]
    workdir=_safe(run,f'probe_runtime/batch-{offset}')
    claim=dict(preparation_sha256=bundle['receipt_sha256'],offset=offset,candidates=[c['simulation_identity'] for c in batch])
    if _read(_safe(workdir,'execution.json'))!=claim or _safe(workdir,'technical_rejection.json').is_file():
        raise ValueError('source probe batch execution binding unavailable')
    location=_batch_location(run,batch)
    if _safe(workdir,'checked.json').is_file():
        rows,bad=_checked_batch_observations(workdir,claim,location,batch=batch,plan=plan,run=run)
        select_probe_anchor(plan,rows,plan['measurement_period'],run_dir=run,unscorable=bad)
        found=[r for r in rows if r['expression_hash']==identity]
    else:
        child=_read_child(workdir,claim,location,candidate,plan,plan['measurement_period'],run)
        found=[child['row']] if child and unscorable_probe_reason(child['row']) is None else []
    if len(found)!=1:raise ValueError('source probe has no unique checked observation')
    return dict(candidate=candidate,row=found[0])


def _read_plan_measurements(run,bundle,root,*,allow_partial):
    plan=bundle['plan']
    rows=[]; evidence=[]; rejected=[];unscorable=[];incomplete=[]
    for offset in range(0,len(plan['candidates']),CONSERVATIVE_BATCH_CEILING):
        batch=plan['candidates'][offset:offset+CONSERVATIVE_BATCH_CEILING]
        workdir=_safe(root,f'batch-{offset}')
        claim=dict(preparation_sha256=bundle['receipt_sha256'],offset=offset,
                   candidates=[c['simulation_identity'] for c in batch])
        seal=_safe(workdir,'execution.json')
        if allow_partial and not seal.is_file():
            if workdir.exists() and any(workdir.iterdir()):
                raise ValueError('probe artifacts lack execution binding')
            incomplete.append(dict(offset=offset,status='not_started',identities=claim['candidates']))
            continue
        if _read(seal)!=claim:
            raise ValueError('probe execution binding changed')
        if _safe(workdir,'technical_rejection.json').is_file():
            rejected.extend(_checked_rejection(run,workdir,claim,batch))
            evidence.append(dict(offset=offset,technical_rejection_sha256=_digest(_read(
                _safe(workdir,'technical_rejection.json')))))
            continue
        if allow_partial and not _safe(workdir,'checked.json').is_file():
            try:
                _batch_location(run,batch)
            except (OSError,ValueError,KeyError,TypeError):
                status='unresolved_acceptance'
            else:
                status='accepted_unresolved'
                location=_batch_location(run,batch)
                proved=[]
                for candidate in batch:
                    receipt=_read_child(workdir,claim,location,candidate,plan,plan['measurement_period'],run)
                    if receipt is None:continue
                    child=receipt['row']
                    (unscorable if unscorable_probe_reason(child) is not None else rows).append(child)
                    proved.append(candidate['simulation_identity'])
                    evidence.append(dict(offset=offset,identity=candidate['simulation_identity'],child_sha256=receipt['sha256']))
                incomplete.append(dict(offset=offset,status=status,identities=[i for i in claim['candidates'] if i not in proved]))
                continue
            incomplete.append(dict(offset=offset,status=status,identities=claim['candidates']))
            continue
        location=_batch_location(run,batch)
        measured,bad=_checked_batch_observations(workdir,claim,location,batch=batch,plan=plan,run=run)
        rows.extend(measured);unscorable.extend(bad)
        evidence.append(dict(offset=offset,results_sha256=_read(_safe(workdir,'checked.json'))['results_sha256']))
    result=select_probe_anchor(plan,rows,plan['measurement_period'],run_dir=run,technical_rejections=rejected,unscorable=unscorable)
    if result['status'] not in ('anchor_selected','no_promising_signal') and not (allow_partial and result['status']=='awaiting_evidence'):
        raise ValueError('probe evidence incomplete')
    proof=dict(preparation_sha256=bundle['receipt_sha256'],evidence=evidence,rows=rows,result=result)
    if incomplete:proof['incomplete_batches']=incomplete
    if rejected:proof['technical_rejections']=rejected
    if unscorable:proof['unscorable']=unscorable
    return proof


def verified_probe_observations(run, *, allow_partial=False):
    """Descriptive memory facts with exact compiler bindings, never fake pairs."""
    from copy import deepcopy
    run=Path(run).absolute()
    proof=read_measured_probe(run,allow_partial=allow_partial)
    bundle=_authority(run,readonly=True)
    if bundle['receipt_sha256']!=proof['preparation_sha256']:
        raise ValueError('probe resource memory preparation changed')
    by_identity={c['simulation_identity']:c for c in bundle['plan']['candidates']+proof.get('reverse_plan',{}).get('candidates',[])}
    return [dict(deepcopy(row),bindings=deepcopy(by_identity[row['expression_hash']]
                     ['compiler_receipt']['binding']['bindings'])) for row in proof['rows']]


def _negative_signal(row):
    m=row['metrics']
    return m['sharpe']<=-.6 and m['returns']<0 and abs(m['fitness'])>=.15 and m['turnover']>0


def _seal_reverse(run,bundle,base):
    from wqb.probe_plan import prepare_reverse_probe_plan
    from wqb.scout_rounds import _ledger
    if not any(_negative_signal(row) for row in base['rows']):return False
    limit=min(8,max(0,_allowance(run)-2))
    if not limit:return False
    excluded=sorted(_ledger(run))
    plan=prepare_reverse_probe_plan(bundle['plan'],base['rows'],bundle['inputs']['resources'],
                                   bundle['plan']['measurement_period'],limit=limit,excluded=excluded,run_dir=run)
    if not plan['candidates']:return False
    body=dict(original_preparation_sha256=bundle['receipt_sha256'],parent_evidence_sha256=_digest(base),
              excluded=excluded,limit=limit,plan=plan)
    _exclusive(_safe(run,'probe_runtime/reverse/plan.json'),dict(body,receipt_sha256=_digest(body)))
    return True


def _reverse_bundle(run,bundle,base,*,readonly):
    from wqb.probe_plan import prepare_reverse_probe_plan
    from wqb.cli import simulation_identity_hash
    path=_safe(run,'probe_runtime/reverse/plan.json')
    if not path.is_file():return None
    saved=_read(path,max_bytes=16_000_000)
    body={k:v for k,v in saved.items() if k!='receipt_sha256'}
    plan=saved['plan']
    if (saved['receipt_sha256']!=_digest(body) or saved['original_preparation_sha256']!=bundle['receipt_sha256']
            or saved['parent_evidence_sha256']!=_digest(base) or base['result']['status']=='awaiting_evidence'
            or plan['plan_sha256']!=_digest({k:v for k,v in plan.items() if k!='plan_sha256'})
            or plan['parent_plan_sha256']!=bundle['plan']['plan_sha256'] or plan['parent_measurements_sha256']!=_digest(base['rows'])
            or plan['measurement_period']!=bundle['plan']['measurement_period']
            or not 0<saved['limit']<=8 or not 0<len(plan['candidates'])<=saved['limit']):
        raise ValueError('reverse probe source or seal changed')
    parents={c['simulation_identity']:c for c in bundle['plan']['candidates']}
    eligible={row['expression_hash'] for row in base['rows'] if _negative_signal(row)}
    seen=set(parents)|set(saved['excluded'])
    for c in plan['candidates']:
        parent=parents.get(c['parent_simulation_identity'])
        compiled=c['compiler_receipt']
        if (parent is None or c['parent_simulation_identity'] not in eligible
                or c['probe_kind']!='sign_confirmation' or c['settings']!=parent['settings'] or c['scope']!=parent['scope']
                or compiled['ast']!=dict(kind='unary',operator='-',input=parent['compiler_receipt']['ast'])
                or not compiled['valid'] or c['expression']!=compiled['expression']
                or c['simulation_identity']!=simulation_identity_hash(c['expression'],c['settings'])
                or c['simulation_identity'] in seen):
            raise ValueError('reverse trial differs from measured parent')
        seen.add(c['simulation_identity'])
    if not readonly:
        expected=prepare_reverse_probe_plan(bundle['plan'],base['rows'],bundle['inputs']['resources'],
            plan['measurement_period'],limit=saved['limit'],excluded=saved['excluded'],run_dir=run)
        if expected!=plan:raise ValueError('reverse live trial differs from deterministic compilation')
    return dict(plan=plan,receipt_sha256=saved['receipt_sha256'])
