"""Bounded GET-only reconciliation of positively accepted historical probe batches.

This reader grants no dispatch or current qualification authority, never
touches the original task, and returns actual raw successful response evidence
alongside newly measured rows for a later ordinary Start-owned receipt.
"""
from copy import deepcopy
from datetime import datetime,timezone
import json
import math
import os
import re
from urllib.parse import urlsplit

import requests

from wqb.client import wqb_api_url
from wqb.runtime_control import CONTROL_ENV
from wqb import simulator
from wqb.probe_runtime import _failure_receipt, _validate_child
from wqb.probe_plan import _digest


MAX_READS=24
MAX_RESPONSE_BYTES=2_000_000
MAX_TOTAL_BYTES=12_000_000


class _ReadBudgetExhausted(requests.RequestException):
    pass


def _read_failure(error):
    result=_failure_receipt(error)
    response=getattr(error,'response',None)
    if response is not None and type(response.status_code) is int and 100<=response.status_code<=599:
        result['http_status']=response.status_code
        retry=response.headers.get('Retry-After')
        if retry is not None:
            from wqb.simulation_request_policy import retry_after_seconds
            try:result['retry_after_seconds']=retry_after_seconds(retry)
            except requests.exceptions.InvalidHeader:pass
    return result


class _ReadOnlyClient:
    """One exact API-origin, bounded logical read transport; no simulation POST."""
    measurement_window_required=True

    def __init__(self,client,check_cancelled,limit):
        if type(limit) is not int or not 1<=limit<=MAX_READS or not callable(check_cancelled):
            raise ValueError('invalid historical read scope or budget')
        self._client=client
        self._cancel=check_cancelled
        self.limit=limit
        self.reads=0
        self.bytes=0
        self.responses=[]
        self.timeout_seconds=min(12,client.timeout_seconds)

    def request(self,method,path,*,respect_retry_after=False,max_attempts=1,request_timeout_seconds=None):
        # Authentication, if necessary, stays with the ordinary SDK.
        target=urlsplit(wqb_api_url(path))
        if (method!='GET' or target.query or target.fragment
                or not re.fullmatch(r'/(?:simulations/[A-Za-z0-9_-]{1,128}|alphas/[A-Za-z0-9_-]{1,128}(?:/check|/recordsets/pnl)?)',target.path)):
            raise ValueError('historical reconciliation allows only exact result GET endpoints')
        self._cancel()
        if self.reads>=self.limit:
            raise _ReadBudgetExhausted('historical read budget exhausted')
        timeout=min(self.timeout_seconds,request_timeout_seconds or self.timeout_seconds)
        self.reads+=1
        response=self._client.request('GET',path,respect_retry_after=False,
            max_attempts=1,request_timeout_seconds=timeout,allow_redirects=False)
        self._cancel()
        response.raise_for_status()
        if not 200<=response.status_code<300:
            raise requests.RequestException('unexpected result response',response=response)
        retry=response.headers.get('Retry-After')
        if target.path.startswith('/simulations/') and (retry is not None or response.status_code==202):
            raise simulator.SimulationPollTimeout('original simulation progress is pending',response=response)
        body=response.content
        self.bytes+=len(body)
        if len(body)>MAX_RESPONSE_BYTES or self.bytes>MAX_TOTAL_BYTES:
            raise _ReadBudgetExhausted('historical response byte budget exhausted')
        # Keep only successful complete response JSON; no headers, credentials
        # or arbitrary failure bodies. The caller may seal these private facts.
        if retry is None and response.status_code!=202 and body.strip():
            payload=response.json()
            self.responses.append(dict(endpoint=target.path,status=response.status_code,payload=payload))
        return response

    def get_json(self,path):
        response=self.request('GET',path)
        if response.headers.get('Retry-After') is not None or response.status_code==202:
            raise requests.RequestException('historical result read is pending',response=response)
        return response.json()


def _measured_pending_row(source,candidate,summary,alpha_id,lane_id):
    from wqb.tree_runtime import measured_row
    if summary.alpha_id!=alpha_id:
        raise ValueError('historical check returned a different Alpha identity')
    row=measured_row(dict(status='CHECKED',alpha_id=alpha_id,scope=candidate['scope'],
        expression=candidate['expression'],expression_hash=candidate['simulation_identity'],
        settings=candidate['settings'],hard_pass=summary.hard_pass,metrics=summary.metrics,
        failed=[c.name for c in summary.failed],pending=[c.name for c in summary.pending],
        warnings=[c.name for c in summary.warnings]),lane_id)
    if source['phase']=='repair':
        from wqb.seed_policy import _research_errors,_measurement_errors
        if (_research_errors(row) or _measurement_errors(row) or row['test_period']!=source['period']
                or row['measurement_period']!=source['period'] or row['expression_hash']!=source['variant']['expression_hash']):
            raise ValueError('reconciled Repair result differs from its original measurement context')
    else:_validate_child(source['plan'],row,source['period'],None)
    return row


def read_pending_batch(root,reference,scope,client,*,check_cancelled,read_limit=MAX_READS):
    """Input: original reference and Start-owned SDK; output: measured receipt facts.

    All candidate slots are matched by exact expression/settings and returned
    Alpha ID before reading any new checks. An existing checked sibling is
    validated against its original ID and never reclassified. Unknown or
    unavailable results remain unresolved, not simulated negatives.
    """
    from wqb.research_campaign import verify_campaign_pending_batch
    from wqb import cli,checker
    # The original terminal lane must never become a managed live owner.
    if os.environ.get(CONTROL_ENV):
        raise ValueError('historical read must not run inside a live lane')
    source=verify_campaign_pending_batch(root,reference,scope)
    proxy=_ReadOnlyClient(client,check_cancelled,read_limit)
    try:
        candidates=source['candidates'];identities=[c['simulation_identity'] for c in candidates]
        events=[dict(expression_hash=c['simulation_identity'],expression=c['expression'],settings=c['settings']) for c in candidates]
        rows=[];errors=[]
        try:
            progress=simulator.poll_simulation(proxy,source['original_location'],max_retry_after_polls=0)
            ids=([simulator.extract_alpha_id(progress)] if len(candidates)==1 else
                 simulator.resolve_multisimulation_alpha_ids(proxy,progress,len(candidates)))
            matches=cli._match_frozen_inflight(proxy,events,ids)
        except (requests.RequestException,simulator.SimulationResultError) as error:
            errors.append(_read_failure(error));matches=None
        if matches is not None:
            if len(matches)!=len(candidates):
                raise ValueError('historical result does not exactly match frozen batch')
            known={r['expression_hash']:r for r in source['known_rows']}
            if any(event['expression_hash'] in known and known[event['expression_hash']]['alpha_id']!=alpha
                   for event,alpha,detail in matches):
                raise ValueError('historical known Alpha sibling identity changed')
            by_identity=dict(zip(identities,candidates))
            for event,alpha_id,detail in matches:
                identity=event['expression_hash']
                if identity not in source['pending_identities']:
                    continue
                check_cancelled()
                candidate=by_identity[identity]
                try:
                    summary=checker.fetch_check_summary(proxy,alpha_id,max_check_retries=0,alpha_detail=detail,submission_route_screen=False)
                except requests.RequestException as error:
                    errors.append(dict(_read_failure(error),expression_hash=identity))
                    if getattr(error,'measurement_window_pending',False) is not True:
                        break
                    continue
                rows.append(_measured_pending_row(source,candidate,summary,alpha_id,reference['run_id']))
        check_cancelled()
    except ValueError as error:
        # A positively accepted old batch can return conflicting evidence.
        # Keep the exact attempted read count but quarantine every new row.
        if proxy.reads:
            error.reconciliation_receipt=_read_result(source,reference,proxy,[],
                [dict(error_type=type(error).__name__)],[])
        raise
    return _read_result(source,reference,proxy,rows,errors,proxy.responses)


def _read_result(source,reference,proxy,rows,errors,responses):
    measured={r['expression_hash'] for r in rows}
    pending=[i for i in source['pending_identities'] if i not in measured]
    return dict(status='complete' if not pending else 'partial' if rows else 'unresolved',
        source_reference=reference,source_claim=source['claim'],source_phase=source['phase'],
        source_location_sha256=_digest(source['original_location']),period=source['period'],
        rows=rows,pending_identities=pending,reads=proxy.reads,errors=errors,
        responses=responses,read_only=True,dispatch_authority=False,submission_qualified=False)


class _RecordedResponses:
    """Offline-only transport for independent replay of captured successful reads."""
    measurement_window_required=False
    timeout_seconds=12

    def __init__(self,entries,reads):
        if type(reads) is not int or not 0<=reads<=MAX_READS or not isinstance(entries,list) or len(entries)>reads:
            raise ValueError('historical read accounting changed')
        self.entries={}
        total=0
        for item in entries:
            if (not isinstance(item,dict) or set(item)!={'endpoint','status','payload'}
                    or type(item['status']) is not int or not 200<=item['status']<300
                    or item['status']==202 or not isinstance(item['endpoint'],str)):
                raise ValueError('invalid historical raw response receipt')
            path=item['endpoint']
            if not re.fullmatch(r'/(?:simulations/[A-Za-z0-9_-]{1,128}|alphas/[A-Za-z0-9_-]{1,128}(?:/check|/recordsets/pnl)?)',path):
                raise ValueError('invalid historical raw response endpoint')
            encoded=json.dumps(item['payload'],ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
            total+=len(encoded)
            if len(encoded)>MAX_RESPONSE_BYTES or total>MAX_TOTAL_BYTES:
                raise ValueError('historical raw response exceeds byte bound')
            current=(item['status'],encoded)
            if path in self.entries and current!=self.entries[path]:
                raise ValueError('conflicting historical raw response')
            self.entries[path]=current

    def request(self,method,path,**kwargs):
        url=urlsplit(wqb_api_url(path))
        if method!='GET' or url.query or url.fragment or url.path not in self.entries:
            raise ValueError('missing exact recorded historical result GET')
        status,body=self.entries[url.path]
        response=requests.Response()
        response.status_code=status
        response._content=body
        return response

    def get_json(self,path):
        return self.request('GET',path).json()


def _same_measurement(left,right):
    # The capture clock is not a backtest result. Every other check/metric,
    # reported setting, raw window digest and exact identity must match.
    left,right=deepcopy(left),deepcopy(right)
    for row in (left,right):
        audit=row['metrics'].get('candidate_evidence',{})
        stamp=audit.pop('checked_at',None)
        if type(stamp) not in (float,int) or not math.isfinite(stamp) or stamp<=0:
            return False
    return left==right


def verify_pending_read(root,receipt,scope):
    """Independently replay positive measurements, with no actual network access.

    A raw-response receipt is not itself execution authority. Only the owning
    normal Start can seal it; the original accepted batch must remain proved.
    """
    from wqb.research_campaign import verify_campaign_pending_batch
    from wqb import cli,checker
    reference=receipt['source_reference'];source=verify_campaign_pending_batch(root,reference,scope)
    if (receipt['source_claim']!=source['claim'] or receipt['source_phase']!=source['phase']
            or receipt['source_location_sha256']!=_digest(source['original_location'])
            or receipt['period']!=source['period'] or receipt.get('read_only') is not True
            or receipt.get('dispatch_authority') is not False or receipt.get('submission_qualified') is not False):
        raise ValueError('historical read source evidence changed')
    proxy=_RecordedResponses(receipt['responses'],receipt['reads'])
    rows=receipt['rows'];ids=[r['expression_hash'] for r in rows]
    pending=[i for i in source['pending_identities'] if i not in ids]
    if (len(set(ids))!=len(ids) or ids!=[i for i in source['pending_identities'] if i in ids]
            or receipt['pending_identities']!=pending
            or receipt['status']!=('complete' if not pending else 'partial' if rows else 'unresolved')):
        raise ValueError('historical read measurement membership changed')
    if not rows:
        return []
    candidates=source['candidates']
    progress=simulator.poll_simulation(proxy,source['original_location'],max_retry_after_polls=0)
    alphas=([simulator.extract_alpha_id(progress)] if len(candidates)==1 else
            simulator.resolve_multisimulation_alpha_ids(proxy,progress,len(candidates)))
    events=[dict(expression_hash=c['simulation_identity'],expression=c['expression'],settings=c['settings']) for c in candidates]
    matches=cli._match_frozen_inflight(proxy,events,alphas)
    if len(matches)!=len(candidates):
        raise ValueError('recorded historical results do not exactly match frozen batch')
    by_match={event['expression_hash']:(alpha,detail) for event,alpha,detail in matches}
    if any(by_match[r['expression_hash']][0]!=r['alpha_id'] for r in source['known_rows']):
        raise ValueError('recorded historical known Alpha changed')
    by_identity={c['simulation_identity']:c for c in candidates}
    for row in rows:
        identity=row['expression_hash'];alpha,detail=by_match[identity]
        summary=checker.fetch_check_summary(proxy,alpha,max_check_retries=0,alpha_detail=detail,submission_route_screen=False)
        if not summary.metrics.get('endDate'):
            # Verify the stored raw PNL directly, not the live cache-writing
            # fetcher. Historical replay is pure even within a managed lane.
            from dataclasses import replace
            from wqb.measurement_window import make_window_evidence,EVIDENCE_KEY
            pnl=proxy.get_json(f'/alphas/{alpha}/recordsets/pnl')
            summary=replace(summary,metrics={**summary.metrics,
                EVIDENCE_KEY:make_window_evidence(alpha,detail,pnl)})
        rebuilt=_measured_pending_row(source,by_identity[identity],summary,alpha,reference['run_id'])
        if not _same_measurement(row,rebuilt):
            raise ValueError('historical raw response measurement differs')
    return deepcopy(rows)


CAPTURE_PATH='start_preflight/probe/reconciliation.json'


def _capture_owner(root,scope):
    from pathlib import Path
    from wqb.research_tasks import task_for_root,_safe
    from wqb.research_group import _read
    from wqb.console_start import read_start_request
    root=_safe(Path(root))
    owned=task_for_root(root)
    if owned is None:raise ValueError('reconciliation requires an ordinary Start task owner')
    canonical,task=owned
    marker=_read(_safe(root/'start_preflight/probe/identity.json'))
    request=read_start_request(root)
    owner=marker.get('owner',{})
    if (owner.get('runs_root')!=str(root) or not owner.get('request_id')
            or owner['request_id']!=request.get('request_id')
            or marker.get('config',{}).get('selected_scope')!=scope):
        raise ValueError('reconciliation Start intent changed')
    return root,canonical,task,_digest(marker)


def read_start_capture(root,scope):
    """Prove the private capture and exact preparation owner, without network."""
    from pathlib import Path
    from wqb.research_tasks import _safe
    from wqb.research_group import _read
    path=_safe(Path(root)/CAPTURE_PATH)
    if not path.is_file():return None
    root,canonical,task,marker_sha=_capture_owner(root,scope)
    saved=_read(path,max_bytes=16_000_000)
    captured=datetime.fromisoformat(saved['captured_at'])
    if captured.tzinfo is None:raise ValueError('reconciliation capture requires UTC time')
    expected=dict(schema_version=1,owner_task_id=task['task_id'],identity_sha256=marker_sha,
                  scope=scope,captured_at=saved['captured_at'],result=saved['result'])
    if saved!=dict(expected,receipt_sha256=_digest(expected)):
        raise ValueError('reconciliation capture or owner evidence changed')
    verify_pending_read(canonical,saved['result'],scope)
    return dict(reference=dict(owner_task_id=task['task_id'],receipt_sha256=saved['receipt_sha256']),
                result=saved['result'],captured_at=saved['captured_at'])


def capture_pending_read(root,scope,reference,client,*,check_cancelled):
    """Capture at most one accepted historical batch per ordinary Start owner.

    The existing preparation lock and this narrower capture lock prevent
    repeated reads on preparation replay. A later independent group
    initialization must seal the returned reference before research can use it.
    """
    from wqb.research_tasks import _safe
    from wqb.atomic_publication import replace_staged
    from uuid import uuid4
    from wqb.lockfile import json_lock_transition_guard
    root,canonical,task,marker_sha=_capture_owner(root,scope)
    if task['status'] not in ('accepted','preparing','planning'):
        raise ValueError('reconciliation requires a preparing ordinary Start')
    path=_safe(root/CAPTURE_PATH)
    with json_lock_transition_guard(path,5,.05,'historical read capture busy'):
        check_cancelled()
        saved=read_start_capture(root,scope)
        if saved is not None:
            if saved['result']['source_reference']!=reference:
                raise ValueError('existing reconciliation source changed')
            return saved['reference']
        try:
            result=read_pending_batch(canonical,reference,scope,client,check_cancelled=check_cancelled)
        except ValueError as error:
            result=getattr(error,'reconciliation_receipt',None)
            if result is None:raise
        check_cancelled()
        verify_pending_read(canonical,result,scope)
        body=dict(schema_version=1,owner_task_id=task['task_id'],identity_sha256=marker_sha,
                  scope=scope,captured_at=datetime.now(timezone.utc).isoformat(),result=result)
        saved=dict(body,receipt_sha256=_digest(body))
        raw=json.dumps(saved,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
        if len(raw)>16_000_000:
            # Keep the attempt but refuse publication of oversized raw evidence.
            from wqb.research_campaign import verify_campaign_pending_batch
            original=verify_campaign_pending_batch(canonical,reference,scope)
            result=dict(result,status='unresolved',rows=[],responses=[],
                pending_identities=original['pending_identities'],
                errors=[*result['errors'],dict(error_type='CaptureByteBudget')])
            body['result']=result
            saved=dict(body,receipt_sha256=_digest(body))
            raw=json.dumps(saved,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
        temp=path.with_name(uuid4().hex+'.tmp')
        try:
            with temp.open('xb') as stream:
                stream.write(raw);stream.flush();os.fsync(stream.fileno())
            replace_staged(temp,path)
        finally:
            temp.unlink(missing_ok=True)
        return dict(owner_task_id=task['task_id'],receipt_sha256=saved['receipt_sha256'])


def read_sealed_capture(run):
    """Read an independently initialized, terminal normal Start capture."""
    from pathlib import Path
    from wqb.research_tasks import task_for_root,TERMINAL,_safe
    from wqb.research_group import _read
    from wqb.probe_runtime import _authority
    run=_safe(Path(run))
    manifest=_read(_safe(run/'run_manifest.json'))
    snapshot=manifest['start_snapshot']
    ref=snapshot.get('campaign_reconciliation')
    if ref is None:return None
    owned=task_for_root(run.parent)
    if owned is None or owned[1]['status'] not in TERMINAL:
        raise ValueError('historical capture requires a terminal ordinary Start')
    _authority(run,readonly=True)
    capture=read_start_capture(run.parent,snapshot['selected_scope'])
    if capture is None or capture['reference']!=ref:
        raise ValueError('independently sealed historical capture changed')
    return capture


def read_reconciled_entries(root,capture,scope):
    """Return exact original typed candidate evidence for recovered measurements.

    The caller must authenticate capture ownership via read_sealed_capture.
    The original ledger and raw response replay are verified again here;
    no historical POST, model or current qualification is implied.
    """
    from wqb.research_campaign import verify_campaign_pending_batch
    receipt=capture['result']
    rows=verify_pending_read(root,receipt,scope)
    source=verify_campaign_pending_batch(root,receipt['source_reference'],scope)
    candidates={c['simulation_identity']:c for c in source['candidates']}
    original=receipt['source_reference'];ref=capture['reference']
    entries=[]
    repair=source['phase']=='repair'
    kind='reconciled_repair' if repair else 'reconciled_probe'
    for row in rows:
        identity=row['expression_hash'];candidate=candidates[identity]
        binding=candidate['compiler_receipt']['binding']
        if binding.get('bound_expression')!=row['expression'] or not binding.get('bindings'):
            raise ValueError('recovered probe lacks original field binding')
        fields=[list(x) for x in sorted({(v['dataset_id'],v['field_id'],v['field_type'])
                for v in binding['bindings'].values()})]
        source_reference=dict(original,expression_hash=identity,alpha_id=row['alpha_id'],
            row_sha256=_digest(row),source_kind=kind,
            capture_task_id=ref['owner_task_id'],capture_sha256=ref['receipt_sha256'])
        entries.append(dict(kind=kind,row=row,original_location=source['original_location'],
            original_scope=source['original_scope'],source_fields=fields,
            lineage=(dict(role='repair_reconciliation',hypothesis_status='preserved_parent_not_new_hypothesis',
                parent_alpha_id=source['variant']['parent_alpha_id'],parent_identity=source['variant']['parent_expression_hash'],
                repair_plan_digest=source['claim']['plan_digest'],original_phase=source['phase']) if repair else
                dict(role='probe_reconciliation',hypothesis_status='not_proposed',
                original_batch_offset=source['claim']['offset'],original_phase=source['phase'])),
            source_reference=source_reference,dispatch_authority=False,submission_qualified=False))
    return entries


def read_reconciled_source(root,reference,*,stage_seal=None):
    """Verify one recovered historical child through its sealed capture owner."""
    from pathlib import Path
    from wqb.research_tasks import canonical_runs_root,read_task,TERMINAL,_safe
    from wqb.research_group import read_group
    keys={'task_id','run_id','preparation_sha256','expression_hash','alpha_id','row_sha256',
          'source_kind','capture_task_id','capture_sha256'}
    if (not isinstance(reference,dict) or set(reference)!=keys or reference['source_kind'] not in ('reconciled_probe','reconciled_repair')
            or any(not isinstance(v,str) or not v for v in reference.values())):
        raise ValueError('invalid recovered probe reference')
    root=canonical_runs_root(root)
    task=read_task(root,reference['capture_task_id'])
    if task['status'] not in TERMINAL:raise ValueError('recovery capture has not reached terminal state')
    owner=_safe(Path(task['runs_root']));groupdir=_safe(Path(task['group_dir']))
    if groupdir.parent.parent!=owner:raise ValueError('recovery capture outside registered group')
    group=read_group(groupdir)
    if Path(group['group_dir'])!=groupdir:raise ValueError('recovery capture group changed')
    capture=None
    for lane in group['lanes']:
        run=_safe(owner/lane['run_id'])
        if run.parent!=owner:raise ValueError('capture lane outside original owner')
        current=read_sealed_capture(run)
        if current is not None:
            if current['reference']!=dict(owner_task_id=reference['capture_task_id'],
                                          receipt_sha256=reference['capture_sha256']):
                raise ValueError('recovery capture reference changed')
            capture=current
            break
    if capture is None:raise ValueError('recovery capture is not independently sealed')
    scope=task['selection']['scope']
    entries=[entry for entry in read_reconciled_entries(root,capture,scope)
             if entry['source_reference']==reference]
    if len(entries)!=1:raise ValueError('recovered source row missing or ambiguous')
    entry=entries[0]
    expected=dict(entry=entry,capture_reference=capture['reference'])
    if stage_seal is not None and stage_seal!=expected:
        raise ValueError('sealed recovered probe evidence changed')
    return dict(entry,stage_seal=expected)


def select_pending_reference(root,references,attempts,scope,settings,period):
    """Bounded policy: one matching historical batch per Start, at most two captures.

    Unavailable accepted outcomes stay in the campaign, never become negative
    examples and never authorize a simulation retry.
    """
    from wqb.research_campaign import verify_campaign_pending_batch
    seen=set()
    for ref in references[:16]:
        try:
            source=verify_campaign_pending_batch(root,ref,scope)
        except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError):
            continue
        key=(ref['task_id'],ref['run_id'],source['phase'],_digest(source['claim']))
        if key in seen:continue
        seen.add(key)
        compare=lambda s:{k:v for k,v in s.items() if k!='as_of'}
        from wqb.research_campaign import _stage_settings_compatible
        comparable=lambda measured: _stage_settings_compatible(measured,settings) if source['phase']=='repair' else measured==settings
        if (compare(source['original_scope'])!=compare(scope) or source['period']!=period
                or any(not comparable(c['settings']) for c in source['candidates'])):
            continue
        spent=sum((a['source_reference']['task_id'],a['source_reference']['run_id'],
                   a['source_phase'],_digest(a['source_claim']))==key for a in attempts)
        if spent<2:return ref
    return None


def respect_capture_cooldown(capture,check_cancelled):
    """Do not issue fresh metadata immediately after a historical HTTP 429."""
    import time
    errors=[e for e in capture['result'].get('errors',[]) if e.get('http_status')==429]
    if not errors:return
    delay=max(float(e.get('retry_after_seconds',60)) for e in errors)
    remaining=(datetime.fromisoformat(capture['captured_at']).timestamp()+max(1.,delay)-time.time())
    if remaining>300:
        raise RuntimeError('historical result rate limit exceeds ordinary Start wait budget; preserve capture')
    until=time.monotonic()+max(0.,remaining)
    while time.monotonic()<until:
        check_cancelled()
        time.sleep(max(0.,min(1.,until-time.monotonic())))
    check_cancelled()
