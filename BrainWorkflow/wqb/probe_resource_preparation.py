"""Read-only normal Start probe preparation from owned WQ metadata.

No model, simulation, trading data, or task dispatch. The prepared bundle is
later bound to the ordinary Start's exact authorization and shared budgets.
"""
from collections import defaultdict
from copy import deepcopy

from wqb.live_research_resources import selected_resources, verify_resources, _check_field_scope
from wqb.probe_plan import prepare_probe_plan, _digest, _rotate, _interleave
from wqb.resource_feedback import category_key
from wqb.data_catalog import _payload_rows_and_count


def _dataset_order(page,cursor):
    cohorts=defaultdict(set)
    for row in page.get('items',[]):
        if isinstance(row,dict) and isinstance(row.get('id'),str) and row['id']:
            cohorts[category_key(row)].add(row['id'])
    return _interleave(_rotate(sorted(cohorts[k]),cursor)
                       for k in _rotate(sorted(cohorts,key=lambda x:(x is None,x or '')),cursor))


_TYPED_FEATURE_CONTRACT = 'scoped_typed_calls'


def _rebuild(responses,scope,settings,*,period,limit,cursor,excluded,exposure,feature_contract=None):
    """Reconstruct joined observation cards from exact response provenance."""
    datasets={};conflicts=set(); fields=[]; ops=[]
    for response in responses:
        if response['scope']!=scope:
            raise ValueError('probe metadata scope changed')
        if not (response['source']['method']=='GET' and response['tool'] in ('get_operators','get_datasets','get_datafields') or response['source']['method']=='OPTIONS' and response['tool']=='get_platform_setting_options' and response['source']['path']=='/simulations'):
            raise ValueError('unexpected probe resource operation')
        payload=response['payload']
        if response['tool']=='get_datasets':
            for row in _payload_rows_and_count(payload)[0]:
                key=row.get('id')
                if isinstance(key,str) and key:
                    cat=category_key(row)
                    if key in datasets and datasets[key]!=cat:conflicts.add(key)
                    datasets[key]=cat
        elif response['tool']=='get_datafields':
            fields.extend(_payload_rows_and_count(payload)[0])
        elif response['tool']=='get_operators':
            ops.extend(payload if isinstance(payload,list) else payload.get('results',payload.get('operators',[])))
    for key in conflicts:datasets.pop(key,None)
    enriched=[]; selection=set()
    for raw in fields:
        if not isinstance(raw,dict) or not isinstance(raw.get('dataset'),dict):continue
        d,f=raw['dataset'].get('id'),raw.get('id')
        if not all(isinstance(x,str) and x for x in (d,f)):continue
        try:_check_field_scope(raw,scope)
        except (ValueError,KeyError,TypeError):continue
        if raw.get('type') not in ('MATRIX','VECTOR'):continue
        row=deepcopy(raw)
        if category_key(row['dataset']) is None and datasets.get(d):
            row['dataset']['category']=datasets[d]
        elif datasets.get(d) and category_key(row['dataset'])!=datasets[d]:
            # Conflicting published category evidence is unknown, never guessed.
            row['dataset'].pop('category',None);row.pop('category',None)
        row['observation_sha256']=_digest(raw)
        enriched.append(row);selection.add((d,f))
    # This verifies every response's raw bytes, identity and exact scope.
    resources=selected_resources(responses,sorted(selection),scope,settings,operators=None)
    verify_resources(resources,scope)
    inputs=dict(responses=deepcopy(responses),rows=enriched,operators=deepcopy(ops),resources=resources,
                scope=deepcopy(scope),settings=deepcopy(settings),period=deepcopy(period),limit=limit,
                cursor=cursor,excluded=sorted(set(excluded)),exposure=deepcopy(exposure))
    if feature_contract is not None:
        if feature_contract!=_TYPED_FEATURE_CONTRACT:raise ValueError('unknown feature contract')
        inputs['feature_contract']=feature_contract
    plan=prepare_probe_plan(enriched,ops,resources,scope,settings,period=period,limit=limit,cursor=cursor,
                            excluded=excluded,exposure=exposure,typed_contracts=feature_contract is not None)
    body=dict(status=plan['status'],origin='deterministic_probe',model_dispatch='not_requested',
              inputs=inputs,plan=plan)
    return dict(body,receipt_sha256=_digest(body))


def collect_probe_preparation(reader,scope,settings,*,period,limit,cursor,excluded=(),exposure=None,settings_choices=False):
    """Fetch only bounded GETs via caller's task-owned resource reader."""
    if reader.scope!=scope or reader.cache or reader.requests or reader.max_requests<2:
        raise ValueError('probe preparation requires a fresh scoped resource reader with bounded GET allowance')
    reader.query('get_operators',{})
    if settings_choices and reader.max_requests>=4:
        # Optional documented settings choices; do not retry failures or assume applicability.
        import requests
        try:reader.query('get_platform_setting_options',{})
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code not in (400,404,405):raise
    chosen=[]
    page_size=50
    if reader.requests+1<reader.max_requests:
        page=reader.query('get_datasets',dict(limit=page_size,offset=0))
        chosen=_dataset_order(page,cursor)
        count=page.get('count')
        if type(count) is int and count>page_size and reader.requests+1<reader.max_requests:
            offset=(cursor%((count+page_size-1)//page_size))*page_size
            if offset:
                rotated=reader.query('get_datasets',dict(limit=page_size,offset=offset))
                chosen=list(dict.fromkeys(_dataset_order(rotated,cursor)+chosen))
    for dataset in chosen:
        if reader.requests>=reader.max_requests:break
        page=reader.query('get_datafields',dict(dataset_id=dataset,limit=page_size,offset=0))
        count=page.get('count')
        if type(count) is int and count>page_size and reader.requests<reader.max_requests:
            offset=(cursor%((count+page_size-1)//page_size))*page_size
            if offset:
                reader.query('get_datafields',dict(dataset_id=dataset,limit=page_size,offset=offset))
    if not any(r['tool']=='get_datafields' for r in reader.cache.values()) and reader.requests<reader.max_requests:
        reader.query('get_datafields',dict(limit=50,offset=0))
    return _rebuild(list(reader.cache.values()),scope,settings,period=period,limit=limit,cursor=cursor,
                    excluded=excluded,exposure={} if exposure is None else exposure,
                     feature_contract=_TYPED_FEATURE_CONTRACT)


def verify_probe_preparation(bundle,*,root=None):
    """Do not accept a self-rehashed edited candidate or category."""
    if bundle.get('campaign_source') or bundle.get('campaign_reverse_source'):
        from wqb.research_campaign import verify_campaign_bundle
        if root is None:raise ValueError('campaign verification requires exact workspace')
        return verify_campaign_bundle(root,bundle)
    i=bundle['inputs']
    expected=_rebuild(i['responses'],i['scope'],i['settings'],period=i['period'],
                      limit=i['limit'],cursor=i['cursor'],excluded=i['excluded'],exposure=i['exposure'],
                      feature_contract=i.get('feature_contract'))
    if expected!=bundle:raise ValueError('probe preparation evidence changed')
    return expected


def verify_frozen_probe_preparation(bundle, sealed_receipt):
    # Authenticate historical bytes against an independent Start seal.
    # Read-only evidence reconstruction, never dispatch authority.
    if (not isinstance(sealed_receipt,str) or len(sealed_receipt)!=64
            or bundle.get('receipt_sha256')!=sealed_receipt
            or _digest({k:v for k,v in bundle.items() if k!='receipt_sha256'})!=sealed_receipt):
        raise ValueError('historical probe preparation differs from Start seal')
    plan=bundle['plan']
    if (plan.get('plan_sha256')!=_digest({k:v for k,v in plan.items() if k!='plan_sha256'})
            or plan.get('origin')!='deterministic_probe'
            or plan.get('measurement_period')!=bundle['inputs']['period']):
        raise ValueError('historical probe plan evidence changed')
    return bundle
