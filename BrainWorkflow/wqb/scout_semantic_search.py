"""Owner-side semantic slot search and model-facing typed Scout context.

All metadata comes from the ordinary bounded scoped broker. The model receives
semantic resources, no concrete candidate field IDs. A resolution receipt can be
replayed offline against the exact raw broker response prefix; subsequent reads
cannot change the chosen bindings. No simulation, account write or model call.
"""
from copy import deepcopy
from pathlib import Path
import ast
import hashlib
import json
import re
from wqb.expression_tools import expression_ast,expression_digest
from wqb.scout_semantic_catalog import operator_cards,field_catalog,semantic_field_index,match_fields,operator_families
from wqb.scout_typed_template import abstract_parent,abstract_call,ABSTRACT_BINARY_NAMES,ABSTRACT_UNARY_NAMES,lower_typed_template,SLOT_KEYS

MAX_SCOPE_SEARCH_QUERIES=8
MAX_CONTEXT_BYTES=28500


def _source_digest(response):
    raw=json.dumps(response['payload'],ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    source=response['source']
    if hashlib.sha256(raw).hexdigest()!=source['sha256'] or source['method'] not in ('GET','OPTIONS'):
        raise ValueError('semantic resource payload provenance changed')
    return expression_digest(response)


def _observed(records,scope):
    from wqb.data_catalog import _payload_rows_and_count
    field_rows=[];op_rows=[];digests=[]
    for r in records:
        if r['scope']!=scope:raise ValueError('semantic resource scope changed')
        digests.append(_source_digest(r))
        if r['tool']=='get_datafields':field_rows.extend(_payload_rows_and_count(r['payload'])[0])
        elif r['tool']=='get_operators':
            payload=r['payload'];op_rows.extend(payload if isinstance(payload,list) else payload.get('results',payload.get('operators',[])))
    return field_catalog(field_rows,scope),operator_cards(op_rows),digests


def _slot(slot):
    if not isinstance(slot,dict) or set(slot)!=SLOT_KEYS:raise ValueError('semantic slot must not contain concrete field ID or dataset')
    return {k:v for k,v in slot.items() if k!='id'}


def _slot_binding_diagnostic(catalog,slot):
    """A grounded correction hint, never a relaxed match or dispatch authority."""
    from wqb.field_semantic_cards import field_semantic_card, _tokens, _normalize, _has
    required=_tokens(' '.join(slot['required_terms']))
    meaning=_tokens(slot['meaning'])
    excluded=[_normalize(t) for t in slot['excluded_terms']]
    ranked=[]
    # Word-prefix recall is solely for ranking diagnostic wording, not binding.
    # It brings inflections such as expected/expectations into consideration.
    stems=lambda words:{w[:5] if len(w)>5 else w for w in words}
    required_stems=stems(required);meaning_stems=stems(meaning)
    for f in catalog['fields']:
        if (f['scope']!=catalog['scope'] or f['field_type']!=slot['field_type']
                or f.get('description_truncated') or 'metadata.identifier' in f['categories']):
            continue
        card=field_semantic_card(f);primary=card['primary_definition'];tokens=_tokens(primary)
        if not primary or any(_has(_normalize(primary),t) for t in excluded):continue
        overlap=required & tokens
        if len(overlap)<min(2,len(required)) or not meaning.intersection(tokens):continue
        exact=sum(_has(_normalize(primary),_normalize(t)) for t in slot['required_terms'])
        # Lexical recall only: close wording may describe a different economic
        # measurement. The model must preserve its original hypothesis, choose
        # literal definition terms, and still pass ordinary live binding/audit.
        ranked.append(((-len(required_stems&stems(tokens)),-exact,-len(overlap),
                        -len(meaning_stems&stems(tokens)),-len(meaning&tokens),primary,f['field_type']),f,primary))
    prefix='no scoped field description satisfies semantic variable: '
    if not ranked:return (prefix+slot['meaning'][:75]+'. No nearby source wording observed for this storage type; partial index is not proof of absence. Do not repeat unsupported terms; stop if no same-hypothesis measurement can be grounded.')
    _,f,primary=min(ranked,key=lambda x:x[0])
    primary=_strip_field_ids(primary,{f['field_id'],f['dataset_id']})
    # Without a literal taxonomy match, the existing open category is the
    # correct search route; no new field or semantic equivalence is asserted.
    category=slot['category'] if slot['category'] in f['categories'] else 'unclassified'
    message=(prefix+slot['meaning'][:25]+'. Nearby source wording (NOT bound; preserve hypothesis; use literal terms): '
             +f['field_type']+'/'+category+': ')
    return message+primary[:max(0,300-len(message))]


def search_semantic_slots(scope,variables,query,read_records,*,max_queries=MAX_SCOPE_SEARCH_QUERIES,index_catalog=None,semantic_cards=False):
    """Script-only bounded semantic searches, then match exact descriptions.

    Query terms are the selected semantic requirements, not field names.
    Search across the current platform scope rather than the model's sampled
    field list; the current receipt explicitly remains a partial catalog.
    """
    if type(max_queries) is not int or not 0<=max_queries<=MAX_SCOPE_SEARCH_QUERIES:raise ValueError('invalid semantic metadata budget')
    if not isinstance(variables,list) or len(variables)>4:raise ValueError('bounded semantic variables required')
    specs=[_slot(v) for v in variables];catalog,_,_=_observed(read_records(),scope)
    # Validate every semantic slot even before making an external lookup.
    for s in specs:match_fields(catalog,s,limit=4,semantic_cards=semantic_cards)
    # Round robin so the first variable cannot consume the whole query allowance.
    terms=[sorted(set(s['required_terms']),key=lambda v:(-len(v.strip()),v.casefold()))[:2] for s in specs]
    if index_catalog is not None and index_catalog['scope']!=scope:raise ValueError('semantic search index scope differs')
    indexed=[match_fields(index_catalog,s,limit=4,semantic_cards=semantic_cards) if index_catalog is not None else [] for s in specs]
    attempted=set();spent=0
    for i in range(2):
        for j,s in enumerate(specs):
            if spent>=max_queries:break
            current={(f['dataset_id'],f['field_id']) for f in catalog['fields']}
            # A prior scope index is a search hint. Only a fresh task-owned
            # exact read can establish binding authority. The model never sees
            # the concrete ID selected by this local lookup.
            choice=next((r for r in indexed[j] if (r['dataset_id'],r['field_id']) not in current
                         and ('exact',r['dataset_id'],r['field_id']) not in attempted),None)
            if choice is not None:
                k=('exact',choice['dataset_id'],choice['field_id']);args=dict(dataset_id=k[1],search=k[2],limit=6,offset=0)
            else:
                if i>=len(terms[j]) or (i and len(match_fields(catalog,s,limit=4,semantic_cards=semantic_cards))>=2):continue
                term=terms[j][i].strip();k=('semantic',term.casefold());args=dict(search=term,limit=12,offset=0)
            if k in attempted:continue
            attempted.add(k);spent+=1
            # One scoped page per term. A provider error is not negative evidence;
            # do not retry blindly or claim the whole field inventory is covered.
            query('get_datafields',args)
            catalog,_,_=_observed(read_records(),scope)
    for s in specs:
        if not match_fields(catalog,s,limit=4,semantic_cards=semantic_cards):
            hints=_merged_index(catalog,index_catalog) if index_catalog is not None else catalog
            raise ValueError(_slot_binding_diagnostic(hints,s))
    return catalog


def _operator_index(cards):
    out=[]
    for n,c in cards.items():
        out.append([n,c['signature'],c['abstract_signature'],
                    ('repair_only' if c.get('research_stage')=='repair' else 'bindable') if c['binding_eligible'] else 'unresolved',
                    (' '.join(c['description'].split())[:100]+(' Implicit: '+','.join(c['implicit_datasets']) if c.get('implicit_datasets') else '')
                     +(' Named range XOR buckets; ranked input' if c.get('exclusive_named_arguments') else ''))])
    return out


def _abstract_attempt(expr,catalog,cards):
    """Use observed facts when available; unknown leaves are anonymous, never invented."""
    try:
        resources=dict(field_rows=catalog['fields']);return abstract_parent(expression_ast(expr,resources),catalog,cards,historical=True)['model_view']
    except (ValueError,KeyError,TypeError,SyntaxError):
        from wqb.brain_expression_syntax import parse_expression
        try:root=parse_expression(expr)
        except (ValueError,SyntaxError,RecursionError):return dict(expression='unavailable',variables=[])
        aliases={}
        binary={ast.Add:'+',ast.Sub:'-',ast.Mult:'*',ast.Div:'/',ast.Gt:'>',ast.GtE:'>=',ast.Lt:'<',ast.LtE:'<=',ast.Eq:'==',ast.NotEq:'!='}
        def visit(n,depth=0):
            if depth>24:return '?'
            if isinstance(n,ast.Name):
                if n.id not in aliases:aliases[n.id]='historical_v'+str(len(aliases))
                return 'slot('+json.dumps(aliases[n.id])+')'
            if isinstance(n,ast.Constant):return json.dumps(n.value,ensure_ascii=False)
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name):
                return abstract_call(n.func.id,[visit(v,depth+1) for v in n.args]+[str(k.arg)+'='+visit(k.value,depth+1) for k in sorted(n.keywords,key=lambda k:str(k.arg))],cards)
            if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
                return ABSTRACT_UNARY_NAMES['-' if isinstance(n.op,ast.USub) else '+']+'('+visit(n.operand,depth+1)+')'
            if isinstance(n,ast.BinOp) and type(n.op) in binary:
                return ABSTRACT_BINARY_NAMES[binary[type(n.op)]]+'('+visit(n.left,depth+1)+','+visit(n.right,depth+1)+')'
            if isinstance(n,ast.Compare) and len(n.ops)==1 and type(n.ops[0]) in binary:
                return ABSTRACT_BINARY_NAMES[binary[type(n.ops[0])]]+'('+visit(n.left,depth+1)+','+visit(n.comparators[0],depth+1)+')'
            return '?'
        return dict(expression=visit(root),variables=[dict(alias=v,category='unclassified',reference='slot('+json.dumps(v)+')') for v in aliases.values()],reference='historical_only')


def _strip_field_ids(value,identities):
    if isinstance(value,str):
        for fid in sorted(identities,key=len,reverse=True):
            if len(fid)>2:value=re.sub(r'(?<!\w)'+re.escape(fid)+r'(?!\w)','[measured variable]',value,flags=re.I)
        return value
    if isinstance(value,list):return [_strip_field_ids(x,identities) for x in value]
    if isinstance(value,dict):return {k:_strip_field_ids(v,identities) for k,v in value.items() if k not in ('field_id','dataset_id','fields','expression','expression_prefix')}
    return value


def owned_probe_catalog(task):
    path=task['identity'].get('task_directory')
    if not path:return None  # pure unit tests have no live lane owner
    from wqb.probe_runtime import _authority
    from wqb.research_tasks import _safe
    directory=_safe(Path(path));lane=_safe(directory.parent.parent)
    if directory.parent.name!='scout_rounds' or not (lane/'runtime/probe_preparation.json').is_file():return None
    bundle=_authority(lane,readonly=True);source=bundle['inputs']
    scope=task['identity']['scope']
    if source['scope']!=scope:raise ValueError('current probe semantic index scope changed')
    from wqb.live_research_resources import verify_resources
    verify_resources(source['resources'],scope)
    facts=[]
    for raw in source['resources']['source_texts'].values():
        row=json.loads(raw)
        if row.get('kind')=='field' and row.get('scope')==scope:facts.append(row['fact'])
    _accumulate_owned_probe_hints(task,lane,bundle)
    return field_catalog(facts,scope)


def _semantic_scope_key(scope):
    keys=('instrument_type','region','delay','universe')
    return {k:scope[k] for k in keys}


def _hint_rows(bundle,task_id,run_id):
    observed=bundle['inputs']['scope'];receipt=bundle['receipt_sha256']
    for raw in bundle['inputs']['resources']['source_texts'].values():
        row=json.loads(raw)
        if row.get('kind')!='field' or row.get('scope')!=observed:continue
        fact=row['fact'];source=row['origin']
        if source['method']!='GET' or not source['path'].startswith('/data-fields?'):continue
        fid=fact.get('field_id',fact.get('id'));dataset=fact.get('dataset_id') or (fact.get('dataset') or {}).get('id')
        if not isinstance(fid,str) or not isinstance(dataset,str):continue
        yield (dataset,fid),dict(fact=fact,source=source,task_id=task_id,run_id=run_id,source_scope=observed,preparation_sha256=receipt)


def _accumulate_owned_probe_hints(task,lane,bundle):
    """Normal software grows its private resource cache from actual reads.

    This is not Skill learning or a field binding receipt. An auxiliary cache
    failure cannot block the authoritative current metadata path.
    """
    from wqb.research_tasks import task_for_root,_safe
    from wqb.runtime_control import _write
    from wqb.lockfile import json_lock_transition_guard
    if bundle.get('campaign_source') or bundle.get('campaign_reverse_source'):return
    root=task['identity'].get('knowledge_root')
    if not root:return
    try:
        owner=task_for_root(lane.parent)
        if not owner:return
        task_id=owner[1]['task_id'];scope=bundle['inputs']['scope']
        key=_semantic_scope_key(scope)
        path=_safe(Path(root)/'.resource_catalog'/('field-catalog-'+expression_digest(key)+'.json'))
        path.parent.mkdir(parents=True,exist_ok=True)
        with json_lock_transition_guard(path,5,.05,'semantic metadata index maintenance busy'):
            old={}
            if path.is_file() and path.stat().st_size<=64_000_000:
                try:
                    old=json.loads(path.read_bytes())
                    if _semantic_scope_key(old['scope'])!=key:old={}
                except (ValueError,TypeError,KeyError,AttributeError):old={}
            proofs=old.get('source_proofs',[])
            receipt=bundle['receipt_sha256']
            if any(p.get('task_id')==task_id and p.get('lane')==lane.name and p.get('receipt_sha256')==receipt for p in proofs):return
            fields={}
            for item in old.get('fields',[]):
                fact=item['fact'];identity=(fact.get('dataset_id') or (fact.get('dataset') or {}).get('id'),fact.get('field_id',fact.get('id')))
                if _semantic_scope_key(item['source_scope'])==key and all(isinstance(v,str) for v in identity):fields[identity]=item
            incoming=list(_hint_rows(bundle,task_id,lane.name))
            if not incoming:return
            for identity,item in incoming:
                if identity not in fields or item['source']['captured_at']>=fields[identity]['source']['captured_at']:fields[identity]=item
            proofs.append(dict(task_id=task_id,lane=lane.name,receipt_sha256=receipt,count=len(incoming)))
            snapshot=dict(scope=deepcopy(scope),coverage=dict(complete=False,observed_count=len(fields),scope_mismatch_count=0,
                catalog_status='historical_scoped_observations_partial_requires_live_rebind',verified_probe_lanes=len(proofs)),
                source_proofs=proofs,unverified_lanes=old.get('unverified_lanes',[]),
                fields=[fields[k] for k in sorted(fields)])
            if len(json.dumps(snapshot,ensure_ascii=False,indent=2).encode())<=64_000_000:_write(path,snapshot)
    except (OSError,ValueError,KeyError,TypeError,AttributeError,TimeoutError):
        return


def refresh_historical_scope_index(knowledge_root,runs_root,scope,*,max_tasks=128):
    """Independent resource maintenance, not a research-model input or writer.

    Rebuild from independently authenticated ordinary probe preparations.
    No network, no backtest, no model call. Same-scope metadata only;
    historical rows are hints, never current binding authority.
    """
    from wqb.research_tasks import canonical_runs_root,list_tasks,_safe
    from wqb.probe_runtime import _authority
    from wqb.live_research_resources import verify_resources
    from wqb.runtime_control import _write
    from wqb.lockfile import json_lock_transition_guard
    scope_key=_semantic_scope_key(scope)
    if type(max_tasks) is not int or not 1<=max_tasks<=512:raise ValueError('invalid catalog maintenance bound')
    root=canonical_runs_root(Path(runs_root));knowledge=_safe(Path(knowledge_root))
    path=_safe(knowledge/'.resource_catalog'/('field-catalog-'+expression_digest(scope_key)+'.json'))
    fields={};proofs=[];unverified=[];scanned=0
    for task in list_tasks(root)[:max_tasks]:
        if task.get('unreadable') or not task.get('runs_root'):continue
        owner=_safe(Path(task['runs_root']))
        if not owner.is_dir():continue
        for lane in sorted(owner.glob('lane-*')):
            scanned+=1
            if scanned>512:break
            try:
                lane=_safe(lane)
                if not (lane/'runtime/probe_preparation.json').is_file():continue
                bundle=_authority(lane,readonly=True)
                if bundle.get('campaign_source') or bundle.get('campaign_reverse_source'):continue
                observed=bundle['inputs']['scope']
                if _semantic_scope_key(observed)!=scope_key:continue
                resources=bundle['inputs']['resources'];verify_resources(resources,observed)
                receipt=bundle['receipt_sha256'];count=0
                for identity,item in _hint_rows(bundle,task['task_id'],lane.name):
                    existing=fields.get(identity)
                    if existing is None or str(item['source']['captured_at'])>str(existing['source']['captured_at']):fields[identity]=item
                    count+=1
                if count:proofs.append(dict(task_id=task['task_id'],lane=lane.name,receipt_sha256=receipt,count=count))
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                unverified.append(dict(task_id=task['task_id'],lane=lane.name))
        if scanned>512:break
    ordered=[fields[k] for k in sorted(fields)]
    snapshot=dict(scope=deepcopy(scope),coverage=dict(complete=False,observed_count=len(ordered),scope_mismatch_count=0,
        catalog_status='historical_scoped_observations_partial_requires_live_rebind',verified_probe_lanes=len(proofs)),
        source_proofs=proofs,unverified_lanes=unverified,fields=ordered)
    # Do not overwrite a usable cache with an empty or oversized snapshot.
    if ordered and len(json.dumps(snapshot,ensure_ascii=False,indent=2).encode())<=64_000_000:
        path.parent.mkdir(parents=True,exist_ok=True)
        with json_lock_transition_guard(path,5,.05,'semantic metadata index maintenance busy'):
            _write(path,snapshot)
    return snapshot


def historical_scope_catalog(task):
    """Read an optional private, exact-scope historical search hint.

    The catalog is never binding authority, even when its previous pages were
    verified. Returned facts must still pass a fresh current broker lookup.
    Missing, corrupt, or cross-scope cached hints cannot block open search.
    """
    scope=task['identity']['scope'];root=task['identity'].get('knowledge_root')
    if not root:return None
    try:
        from wqb.research_tasks import _safe
        key=_semantic_scope_key(scope)
        path=_safe(Path(root)/'.resource_catalog'/('field-catalog-'+expression_digest(key)+'.json'))
        if not path.is_file() or path.stat().st_size>64_000_000:return None
        raw=json.loads(path.read_bytes())
        if _semantic_scope_key(raw['scope'])!=key:return None
        proofs={(r['task_id'],r['lane'],r['receipt_sha256']) for r in raw['source_proofs']
                if isinstance(r['receipt_sha256'],str) and re.fullmatch(r'[0-9a-f]{64}',r['receipt_sha256'])}
        facts=[]
        for item in raw['fields']:
            source=item['source']
            if (_semantic_scope_key(item['source_scope'])!=key or
                (item['task_id'],item['run_id'],item['preparation_sha256']) not in proofs or
                source['method']!='GET' or not source['path'].startswith('/data-fields?') or
                not re.fullmatch(r'[0-9a-f]{64}',source['sha256'])):continue
            facts.append(item['fact'])
        catalog=field_catalog(facts,scope)
        catalog['coverage']['historical_hint_count']=len(catalog['fields'])
        return catalog
    except (OSError,TypeError,KeyError,ValueError,AttributeError):
        return None


def available_scope_index(task):
    """Current owned evidence and exact-scope index; no cross-scope defaults."""
    from wqb.scoped_resource_index import read_scope_index
    scope=task['identity']['scope'];root=task['identity'].get('knowledge_root')
    current=owned_probe_catalog(task);historical=historical_scope_catalog(task)
    captured=None
    if root:
        try: captured=read_scope_index(root,scope)
        except (OSError,TypeError,KeyError,ValueError,AttributeError):
            # A corrupt/incomplete maintenance artifact cannot certify completeness.
            # Authoritative current metadata remains usable for this task.
            captured=None
    if captured is not None and captured['coverage']['complete']:
        # Never revive stale identities outside a complete verified snapshot.
        return captured if current is None else _merged_index(current,captured)
    hints=historical if captured is None else _merged_index(captured,historical)
    if current is None:return hints
    return _merged_index(current,hints)


def _merged_index(current,historical):
    if historical is None:return current
    if historical['scope']!=current['scope']:raise ValueError('semantic index scope changed')
    def by_id(catalog):return {(f['dataset_id'],f['field_id']):f for f in catalog['fields']}
    old=by_id(historical);new=by_id(current);fields={**old,**new}
    # Only a complete counted capture may establish completeness; a newly
    # observed identity outside it means the snapshot is no longer complete.
    authority=next((c for c in (current,historical) if c['coverage'].get('complete')),None)
    best=authority or max((current,historical),key=lambda c:c['coverage'].get('verified_pages',0))
    coverage=dict(best['coverage'])
    complete=authority is not None and set(by_id(authority))==set(fields)
    coverage.update(complete=complete,observed_count=len(fields),scope_mismatch_count=0,
                    historical_hint_count=historical['coverage'].get('historical_hint_count',0))
    if not complete:coverage['verified_pagination']=False
    return dict(scope=current['scope'],fields=[fields[k] for k in sorted(fields)],coverage=coverage)


def typed_planning_context(task,query,read_records):
    """Mandatory complete operator snapshot, scoped semantic categories and Skill."""
    scope=task['identity']['scope'];brief=task['brief'];review=task['identity']['objective']['scout_review'];parent=review['parent']
    limits=brief['tool_limits'];fields=parent['fields'];max_queries=limits['max_queries']
    if not fields or len(fields)+4>=max_queries:raise ValueError('typed Scout needs exact parent resources plus semantic binding query reserve')
    # The broker stores the entire /operators payload even if its preview is a page.
    query('get_operators',dict(limit=35));guidance=query('skill',dict(guidance=True,length=2200))
    if not isinstance(guidance.get('text'),str) or not guidance['text'].strip():raise ValueError('mandatory current Scout Skill guidance unavailable')
    # Exact parent rebind is technical, not an invitation for the model to select IDs.
    for dataset,fid,typ in fields:query('get_datafields',dict(dataset_id=dataset,search=fid,limit=6))
    cat,cards,_=_observed(read_records(),scope)
    if not cards:raise ValueError('complete observed operator payload is unavailable')
    kinds={(f['dataset_id'],f['field_id']):f['field_type'] for f in cat['fields']}
    if any(kinds.get((d,f))!=t for d,f,t in fields):raise ValueError('parent exact field metadata missing or type changed')
    # The script supplies only real observed semantic categories. Dataset-level
    # labels without a field observation do not prove any usable data semantics.
    index=semantic_field_index(_merged_index(cat,available_scope_index(task)),semantic_cards=cards_model_task(task))
    index['categories']={k:v for k,v in index['categories'].items() if v['observed_count']>0}
    index['index_note']='Only observed categories in the current exact scope; partial coverage is not absence evidence.'
    parent_ast=expression_ast(parent['expression'],dict(field_rows=cat['fields']))
    view=abstract_parent(parent_ast,cat,cards)['model_view'];identities={r['field_id'] for r in cat['fields']}
    feedback=_strip_field_ids(review,identities);feedback['parent']['expression']=view['expression'];feedback['parent']['variables']=view['variables']
    for original,shown in zip(review.get('attempts',[]),feedback.get('attempts',[])):
        if isinstance(original.get('expression'),str):shown['abstract_expression']=_abstract_attempt(original['expression'],cat,cards)
    data=dict(scope=scope,measurement_period=brief['measurement_period'],scout_fork_limit=brief['scout_fork_limit'],
              feedback=feedback,operators=_operator_index(cards),operator_columns=['name','platform_signature','abstract_signature','binding_status','description'],operator_families=operator_families(cards),semantic_field_index=index,skill=_strip_field_ids(guidance['text'],identities),
              remaining_model_lookups=0,script_binding='Script searches selected semantic slots after your template. Do not choose concrete dataset or field IDs.')
    if cards_model_task(task):
        # Preserve every category and every operator contract. A concise
        # row schema removes repeated property names before shedding examples.
        size=lambda:len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())
        if size()>MAX_CONTEXT_BYTES:
            for card in data['operators']:
                if not ('Implicit:' in card[-1] or 'XOR' in card[-1]):card[-1]=''
            index['category_columns']=['observed_count','storage_types','semantic_card_count','semantic_card_examples']
            index['semantic_card_example_columns']=['primary_definition','forms','objects','horizon','storage_type','count']
            index['categories']={name:[entry['observed_count'],entry.get('storage_types',{}),entry.get('semantic_card_count',0),
                [[e['primary_definition'][:75],e['forms'],e['objects'],e['horizon'],e['storage_type'],e['count']] for e in entry.get('semantic_card_examples',[])[:1]]]
                for name,entry in index['categories'].items()}
            index.pop('scope',None)  # already identical in the task header
        if size()>MAX_CONTEXT_BYTES:
            for name,entry in index['categories'].items():
                if name.startswith('source.'):entry[3]=[]
        if size()>MAX_CONTEXT_BYTES:
            for row in feedback.get('attempts',[]):row.pop('abstract_expression',None)
        if size()>MAX_CONTEXT_BYTES:
            # Keep category/count/storage shape, and remove the least
            # observed representative examples first. Search is still open.
            for name,entry in sorted(index['categories'].items(),key=lambda kv:(kv[1][0],kv[0])):
                entry[3]=[]
                if size()<=MAX_CONTEXT_BYTES:break
    else:
        if len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())>MAX_CONTEXT_BYTES:
            for card in data['operators']:
                if not ('Implicit:' in card[-1] or 'XOR' in card[-1]):card[-1]=card[-1][:35]
        if len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())>MAX_CONTEXT_BYTES:
            for row in feedback.get('attempts',[]):row.pop('abstract_expression',None)
        if len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())>MAX_CONTEXT_BYTES:
            for card in data['operators']:
                if not ('Implicit:' in card[-1] or 'XOR' in card[-1]):card[-1]=''
            for entry in data['semantic_field_index']['categories'].values():
                entry.pop('meaning',None);entry.pop('definition_terms',None)
    if len(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())>MAX_CONTEXT_BYTES:raise ValueError('typed Scout essential context exceeds bound')
    return data


def resolve_template_draft(task,proposed,records,*,query=None,read_records=None,max_queries=MAX_SCOPE_SEARCH_QUERIES,proof=None):
    """Bind model semantic draft to exact current graph, replayably and immutably."""
    scope=task['identity']['scope'];parent=task['identity']['objective']['scout_review']['parent']
    if proof is not None:
        n=len(proof['resource_response_sha256s']);records=records[:n]
    elif proposed.get('action')=='fork' and query is not None:
        if read_records is None:raise ValueError('semantic resolver requires task-owned raw response reader')
        search_semantic_slots(scope,proposed['variables'],query,read_records,max_queries=max_queries,index_catalog=available_scope_index(task),semantic_cards=cards_model_task(task));records=read_records()
    cat,cards,digests=_observed(records,scope)
    parent_ast=expression_ast(parent['expression'],dict(field_rows=[dict(dataset_id=d,field_id=f,field_type=t) for d,f,t in parent['fields']]))
    value=lower_typed_template(proposed,parent_ast,cat,cards,semantic_cards=cards_model_task(task))
    value['resource_response_sha256s']=digests;value['draft']=deepcopy(proposed);value['resolution_sha256']=expression_digest(value)
    if proof is not None and value!=proof:raise ValueError('semantic template resolution evidence changed')
    return value


def typed_template_instructions(*,semantic_cards=False,research_intent=None):
    from wqb.scout_hypothesis import HYPOTHESIS_FIELD_MAX_BYTES,HYPOTHESIS_TOTAL_MAX_BYTES
    prefix=('Each semantic card example is a primary economic measurement, not a field ID or a closed vocabulary. Use observed data categories and propose freely within their economic measurements; examples are representative, not exhaustive. Never invent unavailable data; the script verifies the selected measurement. Define required_terms describing the primary measurement (not incidental usage); specify object/form/horizon/direction in meaning where economically necessary. The script retrieves current definitions, rejects clearly different measurements, and selects a coherent candidate family. Direction, units and timing are not assumed. ' if semantic_cards else '')
    if research_intent=='signal_construction':
        prefix+=('Research intent: construct incremental predictive signal. Correlation context is actual platform evidence: '
                 'Do not infer a missing correlation coefficient or limit. Full check and summary-only provenance differ; '
                 'pending and unknown are not evidence of independence. Use known checks to inform the hypothesis; not to mechanically tune for a check. ')
    elif research_intent=='decorrelation':
        prefix+=('Research intent: propose an independently predictive economic extension after measured high actual correlation persisted under bounded Repair. '
                 'Do not infer a missing correlation coefficient or limit. Distinguish actual PROD and SELF; pending and unknown are not evidence of independence. '
                 'Use the supplied Repair evidence to reason about plausible common exposure, information measurement, trading time or holdings overlap; do not invent the cause. '
                 'Do not repeat measured unsuccessful Repair variants or mechanically add ranks, smoothing, multipliers or gates. '
                 'Specify the economically justified new measurement, source, conditional state or effective holding subset, holding original predictors fixed where applicable. '
                 'Explain why both incremental prediction and less common PnL are plausible, with a falsifiable control or ablation. '
                 'Preserve coverage, investment viability, concentration and robustness; an arbitrary decorrelation artifact is not an economic extension. ')
    elif research_intent is not None:
        raise ValueError('unrecognized verified Scout research intent')
    return (prefix+'Propose only one economic extension in the current measured scope. Output strict JSON with action, hypothesis, variables, template. '
            'Variables are semantic slots: id (local alias), category from semantic_field_index or unclassified, meaning, required_terms and excluded_terms from field definitions, field_type MATRIX/VECTOR/GROUP. '
            'Do not choose concrete field IDs, dataset IDs or arbitrary proxies. The script searches and binds them from actual scoped definitions. If a new variable is not needed, variables=[]; use parent or parent_part("0.1") to refer to exact original components. '
            'The parent expression, historical structure, and your proposed template use the SAME recursive function dialect. Copy function names and typed argument shapes from each operator abstract_signature (type labels are placeholders, not literal syntax). parent_part("path") reuses exact original components; slot("alias") references a declared semantic variable; historical_only slots are explanatory and not prebound. parent is immutable measured signal; identity(x) returns x unchanged. Functional families let the script try compatible concrete operators. '
            'For example temporal_change(vector_mean(slot("event_values")),parameter("w","window","days")); conditional_selection(greater(slot("news"),0),product_interaction(parent,1.25),parent). '
            'Parameters: parameter("alias","window","days"|"weeks"|"months") or parameter("alias","scale","small"|"moderate") and threshold low/high; same alias means same parameter. Use explicit numeric constants only if meaningful. '
            'No numbered graph, no exact fields, no raw data, no further tools, no shell/network/simulation/submission. Operators with unresolved local contracts or Repair only are not auto-bound for Scout. Structural change must add economic information, conditional logic, meaningful new measurement or interaction, not cosmetic tuning. '
            'Use the mandatory Skill and measured feedback. Hypothesis: one short clause per field; no repetition. '
            f'Hard bounds: {HYPOTHESIS_FIELD_MAX_BYTES} UTF-8 bytes per field, {HYPOTHESIS_TOTAL_MAX_BYTES} UTF-8 bytes total; aim below 200 bytes each. '
            'Keep original predictors fixed, distinguish A/B states and direction, alternative and falsifier. For action=fork the new measurement or condition must appear in the template; do not return the unchanged parent template. '
            'Unknown timing/units remain unknown. Stop requires a plain reason, variables=[] and template=null. Task facts (data):\n')


def cards_model_task(task):
    return task['identity'].get('design_contract',{}).get('model_wire')=='semantic_template_cards'

def typed_model_task(task):
    return task['identity'].get('design_contract',{}).get('model_wire') in ('semantic_template','semantic_template_cards')


def owned_records(task):
    from wqb.retrieval_research_planning import LIVE_RESPONSES_PATH
    from wqb.research_tasks import _safe
    path=_safe(Path(task['identity']['task_directory'])/LIVE_RESPONSES_PATH)
    if not path.is_file():return []
    if path.stat().st_size>16_000_000:raise ValueError('semantic resource receipt exceeds bound')
    raw=json.loads(path.read_bytes())
    if raw['input_sha256']!=task['input_sha256'] or not isinstance(raw['responses'],list):raise ValueError('semantic source owner changed')
    return raw['responses']


def resolution_path(task,draft):
    from wqb.research_tasks import _safe
    return _safe(Path(task['identity']['task_directory'])/'runtime/retrieval_research_planning'/('semantic-resolution-'+expression_digest(draft)+'.json'))


def verify_task_template_resolution(task,draft):
    if not typed_model_task(task):raise ValueError('task did not seal typed semantic model wire')
    path=resolution_path(task,draft)
    if not path.is_file() or path.stat().st_size>1_000_000:raise ValueError('missing bounded semantic template resolution')
    proof=json.loads(path.read_bytes())
    return resolve_template_draft(task,draft,owned_records(task),proof=proof)


def ensure_task_template_resolution(task,draft,query):
    """Once per exact returned model draft, followed solely by pure replay."""
    from wqb.research_tool_service import PROGRESS_PATH
    from wqb.research_tasks import _safe
    from wqb.runtime_control import _write
    from wqb.semantic_compilation import _check_schema
    from wqb.scout_typed_template import typed_template_schema
    _check_schema(typed_template_schema(),draft)
    if not typed_model_task(task):raise ValueError('task did not seal typed semantic model wire')
    path=resolution_path(task,draft)
    if path.is_file():return verify_task_template_resolution(task,draft)
    progress=_safe(Path(task['identity']['task_directory'])/PROGRESS_PATH)
    budget=json.loads(progress.read_bytes())
    if budget['input_sha256']!=task['input_sha256']:raise ValueError('semantic binding budget owner changed')
    remaining=max(0,min(MAX_SCOPE_SEARCH_QUERIES,budget['max_queries']-budget['queries']-1))
    proof=resolve_template_draft(task,draft,owned_records(task),query=query,
        read_records=lambda:owned_records(task),max_queries=remaining)
    _write(path,proof)
    return verify_task_template_resolution(task,draft)


def allowed_typed_treatments(task,proof):
    from wqb.scout_relation_graph import generate_graph_pairs
    parent=task['identity']['objective']['scout_review']['parent']
    base=expression_ast(parent['expression'],dict(field_rows=[dict(dataset_id=d,field_id=f) for d,f,t in parent['fields']]))
    if proof['graph'] is None:return set()
    # Typed lowering uses raw roles and fully explicit transformations; the
    # exact graph/proxy candidates can therefore be replayed with pure leaves.
    return {expression_digest(child) for graph in proof.get('operator_graphs',[proof['graph']]) for _,child in generate_graph_pairs(graph,base,lambda f:f,
        incremental=True,role_projection=lambda f,mode:(f,'scalar'))}


def typed_family_authority(task,answer):
    """Authenticate canonical family against the exact resolved semantic draft."""
    from wqb.scout_hypothesis import render_economic_hypothesis
    from wqb.research_tasks import _safe
    m=re.search(r'\[semantic-template:([0-9a-f]{64})\]',answer['summary'])
    if m is None:raise ValueError('missing semantic template family provenance')
    path=_safe(Path(task['identity']['task_directory'])/'runtime/retrieval_research_planning'/('semantic-resolution-'+m[1]+'.json'))
    if not path.is_file() or path.stat().st_size>1_000_000:raise ValueError('missing bounded semantic family proof')
    raw=json.loads(path.read_bytes())['draft']
    if expression_digest(raw)!=m[1]:raise ValueError('semantic template family identity changed')
    proof=verify_task_template_resolution(task,raw)
    prefix=render_economic_hypothesis(raw['hypothesis']);marker=m[0]
    if not answer['summary'].startswith(prefix) or any(not d['hypothesis'].startswith(prefix) or marker not in d['hypothesis'] for d in answer['designs']):
        raise ValueError('canonical family changed model-originated semantic hypothesis')
    return allowed_typed_treatments(task,proof)
