"""Bounded, scope-owned metadata acquisition; exclusively script-side GETs.

Each page is an immutable receipt with exact URL and raw payload hash. The next
page is derived from the verified prefix, never guessed from a local row count.
A partial prefix remains valid after cancellation or provider failure. A catalog
is complete only after the exact counted dataset and every dataset-field page.
"""
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
import re
import hashlib
import json

from wqb.data_catalog import _payload_rows_and_count
from wqb.expression_tools import expression_digest
from wqb.live_research_resources import LiveResearchResources, _check_field_scope, MAX_PAGE_SIZE
from wqb.knowledge_age_policy import KNOWLEDGE_MAX_AGE_DAYS
from wqb.lockfile import json_lock_transition_guard
from wqb.research_tasks import _safe
from wqb.runtime_control import _write
from wqb.scout_semantic_catalog import field_catalog

KEYS = ('instrument_type', 'region', 'delay', 'universe')
REFRESH_DAYS=KNOWLEDGE_MAX_AGE_DAYS
MAX_RECEIPT_BYTES=4_000_000

class CatalogDriftError(ValueError):
    pass


def _key(scope):
    # Reuse the live reader's scope validation, including strict delay type.
    LiveResearchResources(None, scope)
    return {k: scope[k] for k in KEYS}


def _directory(root, scope):
    return _safe(Path(root) / '.resource_catalog' / ('scoped-pages-' + expression_digest(_key(scope))))


def _state(scope, page_size):
    return dict(scope=scope, page_size=page_size, operators=None, datasets={},
                dataset_count=None, dataset_offset=0, field_counts={}, field_offsets={},
                fields={}, pages=0,captured_from=None,captured_to=None)


def _next(state):
    n=state['page_size']
    if state['operators'] is None:
        return 'get_operators', dict(limit=n)
    if state['dataset_count'] is None or state['dataset_offset'] < state['dataset_count']:
        return 'get_datasets', dict(limit=n,offset=state['dataset_offset'])
    pending=[d for d in state['datasets'] if d not in state['field_counts'] or
             state['field_offsets'].get(d,0)<state['field_counts'][d]]
    if not pending: return None
    # Breadth-first: see each dataset before deeply enumerating a large one.
    d=min(pending,key=lambda item:(state['field_offsets'].get(item,0),item))
    return 'get_datafields', dict(dataset_id=d,limit=n,offset=state['field_offsets'].get(d,0))


def _ingest(state, receipt):
    expected=_next(state)
    if expected is None or (receipt['tool'],receipt['arguments'])!=expected:
        raise ValueError('scope index page sequence changed')
    if receipt['page_size']!=state['page_size'] or _key(receipt['response']['scope'])!=_key(state['scope']):
        raise ValueError('scope index page scope changed')
    tool,args=expected; response=receipt['response']; payload=response['payload']; source=response['source']
    path=LiveResearchResources(None,state['scope'])._path(tool,args)
    raw=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if (source['method']!='GET' or source['path']!=path or response['tool']!=tool or
            source['sha256']!=hashlib.sha256(raw).hexdigest()):
        raise ValueError('scope index page provenance changed')
    observed=datetime.fromisoformat(source['captured_at'].replace('Z','+00:00'))
    if observed.tzinfo is None or (observed-datetime.now(timezone.utc)).total_seconds()>300:
        raise ValueError('scope index source timestamp invalid')
    stamp=observed.astimezone(timezone.utc).isoformat()
    if tool=='get_operators':
        rows=payload if isinstance(payload,list) else payload.get('operators',payload.get('results'))
        if not isinstance(rows,list) or not rows or any(not isinstance(r,dict) for r in rows):
            raise ValueError('scope operator payload invalid')
        if isinstance(payload,dict) and 'count' in payload and payload['count']!=len(rows):
            raise ValueError('scope operator payload count differs')
        state['operators']=rows
    else:
        rows,count=_payload_rows_and_count(payload)
        offset=args['offset']
        previous=state['dataset_count'] if tool=='get_datasets' else state['field_counts'].get(args['dataset_id'])
        if previous is not None and count!=previous:raise CatalogDriftError('scope catalog count changed')
        if (count is None or offset+len(rows)>count or len(rows)>args['limit'] or
                (offset+len(rows)<count and len(rows)!=args['limit'])):
            raise ValueError('scope index page lacks consistent authoritative count')
        if tool=='get_datasets':
            previous=state['dataset_count']
            if previous is not None and count!=previous: raise CatalogDriftError('scope dataset count changed')
            seen=state['datasets']; incoming={}
            for row in rows:
                _check_field_scope(row,state['scope'])
                id_=row.get('id')
                if not isinstance(id_,str) or not id_ or id_ in seen or id_ in incoming:
                    raise CatalogDriftError('scope dataset identity missing or duplicated')
                incoming[id_]=row
            seen.update(incoming);state['dataset_count']=count;state['dataset_offset']=offset+len(rows)
        else:
            d=args['dataset_id'];previous=state['field_counts'].get(d)
            if previous is not None and count!=previous:raise CatalogDriftError('scope field count changed')
            seen=state['fields']; incoming={}
            for row in rows:
                _check_field_scope(row,state['scope'])
                dataset=row.get('dataset_id') or (row.get('dataset') or {}).get('id')
                id_=row.get('field_id',row.get('id'))
                if dataset!=d or not isinstance(id_,str) or not id_ or (d,id_) in seen or (d,id_) in incoming:
                    raise CatalogDriftError('scope field identity missing, duplicated or dataset differs')
                incoming[d,id_]=row
            seen.update(incoming);state['field_counts'][d]=count;state['field_offsets'][d]=offset+len(rows)
    state['captured_from']=min(state['captured_from'] or stamp,stamp)
    state['captured_to']=max(state['captured_to'] or stamp,stamp)
    state['pages']+=1


def _load(directory, scope, page_size=None):
    pages=sorted(directory.glob('page-*.json'))
    if not pages:
        return None if page_size is None else _state(scope,page_size)
    state=None
    for i,path in enumerate(pages):
        if path.name!=f'page-{i:08d}.json': raise ValueError('scope index page prefix has a gap')
        path=_safe(path)
        if path.stat().st_size>MAX_RECEIPT_BYTES:raise ValueError('scope index receipt exceeds byte bound')
        receipt=json.loads(path.read_bytes())
        if state is None:
            size=receipt['page_size']
            if type(size) is not int or not 1<=size<=MAX_PAGE_SIZE or (page_size is not None and size!=page_size):
                raise ValueError('scope index page size changed')
            state=_state(scope,size)
        _ingest(state,receipt)
    return state


def _catalog(state):
    complete=_next(state) is None
    fields=list(state['fields'].values())
    cat=field_catalog(fields,state['scope'],coverage=dict(complete=complete,observed_count=len(fields),verified_pagination=complete))
    cat['coverage'].update(verified_pages=state['pages'],observed_datasets=len(state['datasets']),
        completed_datasets=sum(state['field_offsets'].get(d,0)==count for d,count in state['field_counts'].items()),
        expected_datasets=state['dataset_count'],verified_pagination=complete,
        captured_from=state['captured_from'],captured_to=state['captured_to'],
        operator_count=len(state['operators'] or []))
    # Raw operator observations are for script verification of alpha-type legality.
    cat['operators']=deepcopy(state['operators'] or [])
    return cat


def _active(directory):
    pointer=_safe(directory/'current.json')
    if not pointer.exists():return None
    ident=json.loads(pointer.read_bytes())['generation']
    if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{32}',ident):
        raise ValueError('scope index generation identity invalid')
    result=_safe(directory/('generation-'+ident))
    if not result.is_dir():raise ValueError('scope index generation missing')
    return result


def _expired(coverage):
    stamp=coverage.get('captured_to')
    if not stamp:return False
    observed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
    return (datetime.now(timezone.utc)-observed).total_seconds()>REFRESH_DAYS*86400


def read_scope_index(root, scope):
    directory=_directory(root,scope);active=_active(directory)
    state=_load(active,scope) if active is not None else None
    if state is None:return None
    result=_catalog(state)
    if _expired(result['coverage']):
        result['coverage'].update(complete=False,verified_pagination=False,refresh_required=True)
    return result


def advance_scope_index(root, reader, *, max_pages, page_size=MAX_PAGE_SIZE,refresh=False):
    if (type(max_pages) is not int or not 1<=max_pages<=50 or
            type(page_size) is not int or not 1<=page_size<=MAX_PAGE_SIZE or type(refresh) is not bool):
        raise ValueError('scope index requires bounded pages')
    directory=_directory(root,reader.scope)
    directory.mkdir(parents=True,exist_ok=True)
    with json_lock_transition_guard(directory/'capture',5,.05,'scope metadata capture busy'):
        prior=_active(directory)
        state=_load(prior,reader.scope,page_size) if prior is not None else None
        failed=prior is not None and (prior/'drift.json').exists()
        stale=state is not None and _next(state) is None and _expired({'captured_to':state['captured_to']})
        if state is None or refresh or failed or stale:
            active=_safe(directory/('generation-'+uuid4().hex))
            active.mkdir(exist_ok=False);state=_state(reader.scope,page_size)
        else:active=prior
        for _ in range(max_pages):
            target=_next(state)
            if target is None:break
            tool,args=target
            reader.query(tool,args)
            response=deepcopy(reader.cache[reader._path(tool,args)])
            # Store the raw authoritative payload once, not duplicated preview rows.
            response={k:response[k] for k in ('tool','scope','payload','source','authority')}
            receipt=dict(tool=tool,arguments=args,page_size=page_size,response=response)
            i=state['pages']
            try:_ingest(state,receipt)
            except CatalogDriftError:
                _write(active/'drift.json',dict(captured_at=datetime.now(timezone.utc).isoformat(),page=i))
                raise
            path=_safe(active/f'page-{i:08d}.json')
            if path.exists():raise ValueError('scope index page already exists')
            reader.check_cancelled()
            _write(path,receipt)
            if active!=prior and i==0:
                _write(directory/'current.json',dict(generation=active.name.removeprefix('generation-')))
        result=_catalog(state)
        _write(directory/'summary.json',dict(generation=active.name.removeprefix('generation-'),
                                           scope=_key(reader.scope),coverage=result['coverage']))
        return result


def _matrix_choices(response, instrument_type):
    from wqb.multiplier_scope import compile_scope_choices
    source=response['source'];payload=response['payload']
    raw=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if (response['tool']!='get_platform_setting_options' or source['method']!='OPTIONS'
            or source['path']!='/simulations' or source['sha256']!=hashlib.sha256(raw).hexdigest()
            or response['scope']['instrument_type']!=instrument_type):
        raise ValueError('scope matrix provenance changed')
    observed=datetime.fromisoformat(source['captured_at'].replace('Z','+00:00'))
    if observed.tzinfo is None or (observed-datetime.now(timezone.utc)).total_seconds()>300:
        raise ValueError('scope matrix source timestamp invalid')
    if _expired({'captured_to':source['captured_at']}):return []
    return [dict(instrument_type=instrument_type,**choice,as_of=source['captured_at'])
            for choice in compile_scope_choices(payload,instrument_type)]


def _finished_hint(root,scope):
    # This summary is a scheduling hint only. Research replays actual receipts.
    try:
        directory=_directory(root,scope);active=_active(directory)
        if active is None or (active/'drift.json').exists():return False
        summary=json.loads(_safe(directory/'summary.json').read_bytes())
        coverage=summary['coverage']
        return (summary['scope']==_key(scope) and summary['generation']==active.name.removeprefix('generation-')
                and coverage['complete'] is True and not _expired(coverage)
                and coverage['verified_pages']==sum(1 for _ in active.glob('page-*.json')))
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return False


def advance_scope_matrix(root,response,selected_scope,client,*,max_pages,check_cancelled):
    """One bounded background scope; only actual legal OPTIONS choices, never Cartesian guesses."""
    instrument=_key(selected_scope)['instrument_type']
    base=_safe(Path(root)/'.resource_catalog'/('scope-matrix-'+expression_digest(instrument)))
    base.mkdir(parents=True,exist_ok=True)
    with json_lock_transition_guard(base/'matrix',5,.05,'scope matrix index busy'):
        check_cancelled()
        matrix=_safe(base/'source.json')
        if response is not None:
            choices=_matrix_choices(response,instrument)
            if choices:_write(matrix,response)
        elif matrix.exists():
            response=json.loads(matrix.read_bytes());choices=_matrix_choices(response,instrument)
        else:choices=[]
        if not choices:return dict(status='unavailable',legal_scope_count=0)
        keyset=[_key(c) for c in choices]
        revision=expression_digest(keyset);cursor=_safe(base/'cursor.json')
        progress=json.loads(cursor.read_bytes()) if cursor.exists() else {}
        start=progress.get('next',0) if progress.get('revision')==revision else 0
        if type(start) is not int or not 0<=start<len(choices):start=0
        for i in range(len(choices)):
            index=(start+i)%len(choices);scope=choices[index]
            if _key(scope)==_key(selected_scope) or _finished_hint(root,scope):continue
            # Advance round-robin ownership before transport. A crashed task cannot
            # repeatedly monopolize one scope; its page receipts still resume.
            _write(cursor,dict(revision=revision,next=(index+1)%len(choices)))
            reader=LiveResearchResources(client,scope,max_requests=max_pages,check_cancelled=check_cancelled)
            result=advance_scope_index(root,reader,max_pages=max_pages)
            return dict(status='complete' if result['coverage']['complete'] else 'partial',scope=scope,
                        legal_scope_count=len(choices),coverage=result['coverage'],requests=reader.requests)
        return dict(status='no_other_scope_pending',legal_scope_count=len(choices))


# Ordinary Start owns a single bounded maintenance slice. A new task may
# continue the durable scope prefix; replay of the same Start cannot spend it again.
START_SCOPE_PAGES=8
BACKGROUND_SCOPE_PAGES=4

def advance_start_scope_index(start_directory, root, scope, client_factory, *, check_cancelled, owned_cache=None, matrix_response=None):
    from datetime import datetime,timezone
    import requests
    from wqb.simulation_request_policy import retry_after_seconds
    from wqb.campaign_pending_read import respect_capture_cooldown
    marker=_safe(Path(start_directory)/'scope-index-progress.json')
    with json_lock_transition_guard(marker,5,.05,'Start scope index progress busy'):
        check_cancelled()
        if marker.exists():
            value=json.loads(marker.read_bytes())
            if value['scope']!=scope:raise ValueError('Start scope index identity changed')
        else:
            value=dict(scope=deepcopy(scope),status='started',captured_at=datetime.now(timezone.utc).isoformat(),
                       result=dict(errors=[]))
            _write(marker,value)
            try:
                client=client_factory()
                reader=LiveResearchResources(client,scope,max_requests=START_SCOPE_PAGES,check_cancelled=check_cancelled)
                if owned_cache is not None:
                    reader.cache=deepcopy(owned_cache)
                catalog=advance_scope_index(root,reader,max_pages=START_SCOPE_PAGES)
                value.update(status='complete' if catalog['coverage']['complete'] else 'partial',
                             coverage=catalog['coverage'],requests=reader.requests)
                # The normal preparation's already-owned actual OPTIONS response
                # supplies the legal matrix. No extra options request or model call.
                try:
                    value['background']=advance_scope_matrix(root,matrix_response,scope,client,
                        max_pages=BACKGROUND_SCOPE_PAGES,check_cancelled=check_cancelled)
                except (InterruptedError,requests.RequestException):
                    raise
                except (ValueError,OSError,TypeError,KeyError,AttributeError) as error:
                    value['background']=dict(status='deferred',error_type=type(error).__name__)
            except InterruptedError:
                raise
            except requests.RequestException as error:
                response=error.response
                status=response.status_code if response is not None else None
                detail=dict(error_type=type(error).__name__,http_status=status)
                if status==429:
                    detail['retry_after_seconds']=retry_after_seconds(response.headers.get('Retry-After','60'))
                value.update(status='deferred',captured_at=datetime.now(timezone.utc).isoformat(),result=dict(errors=[detail]))
            except (ValueError,OSError,TypeError,KeyError,AttributeError,TimeoutError) as error:
                value.update(status='deferred',result=dict(errors=[dict(error_type=type(error).__name__)]))
            check_cancelled()
            _write(marker,value)
        respect_capture_cooldown(value,check_cancelled)
        return value
