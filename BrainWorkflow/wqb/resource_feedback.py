"""Bounded empirical resource-card ordering; never a hypothesis or simulation gate."""
import ast
from collections import defaultdict
import json
import math
import re

KINDS = ('datasets', 'fields', 'operators')
MAX_ROWS = 64
MAX_PAIRS = 128
MAX_PROBES = 128
MAX_BYTES = 28_000
ID = re.compile(r'[A-Za-z0-9_.-]{1,120}\Z')
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,239}\Z')
INTERPRETATION = ('Bounded comparable measured arms; exposure, novel-resource pairs, positive accepted pairs, '
                  'historical check passes, bounded positive risk-adjusted quality points. Associations, not resource causality. Unknown or unshown remains searchable.')


def _key_ok(kind, key):
    if kind == 'fields':
        return (isinstance(key,str) and len(key.split('/'))==2
                and ID.fullmatch(key.split('/')[0]) is not None
                and NAME.fullmatch(key.split('/')[1]) is not None)
    return isinstance(key,str) and (ID if kind=='datasets' else NAME).fullmatch(key) is not None


def valid_feedback(value):
    required={'cursor','pairs','interpretation','pages',*KINDS}
    if (type(value) is not dict or set(value) not in (required,required|{'probe_observations','probe_stats'})
            or value['interpretation'] != INTERPRETATION
            or type(value['cursor']) is not int or not 0<=value['cursor']<=1_000_000
            or type(value['pairs']) is not int or not 0<=value['pairs']<=MAX_PAIRS):
        return False
    if not _valid_pages(value['pages']):
        return False
    for kind in KINDS:
        rows=value[kind]
        if type(rows) is not list or len(rows)>MAX_ROWS:
            return False
        seen=set()
        for row in rows:
            if (type(row) is not list or len(row)!=6 or not _key_ok(kind,row[0])
                    or row[0] in seen or any(type(n) is not int or not 0<=n<=2*MAX_PAIRS for n in row[1:5])
                    or type(row[5]) is not int or not 0<=row[5]<=100*row[1]
                    or not 0<row[1]<=2*value['pairs'] or not 0<=row[3]<=row[2]<=min(row[1],value['pairs'])
                    or row[4]>row[1]):
                return False
            seen.add(row[0])
    if 'probe_stats' in value:
        total=value['probe_observations']
        stats=value['probe_stats']
        if (type(total) is not int or not 1<=total<=MAX_PROBES
                or not isinstance(stats,dict) or set(stats)!=set(KINDS)):
            return False
        for kind,rows in stats.items():
            if not isinstance(rows,list) or len(rows)>MAX_ROWS:return False
            seen=set()
            for row in rows:
                if (not isinstance(row,list) or len(row)!=4 or not _key_ok(kind,row[0]) or row[0] in seen
                        or any(type(n) is not int for n in row[1:])
                        or not 1<=row[1]<=total or not 0<=row[2]<=row[1] or not 0<=row[3]<=100*row[1]):
                    return False
                seen.add(row[0])
    return len(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode())<=MAX_BYTES


def _scope(value):
    # Scope-selection timestamps are not market dimensions. Preserve exact
    # four-way identity and actual measured period independently.
    return {key:value[key] for key in ('instrument_type','region','universe','delay')}


def _same(a,b):
    return json.dumps(a,sort_keys=True,allow_nan=False,separators=(',',':')) == json.dumps(b,sort_keys=True,allow_nan=False,separators=(',',':'))


def _resources(row):
    """Field names alone never establish their dataset; use exact bound identities."""
    from wqb.brain_expression_syntax import parse_expression
    if not isinstance(row.get('expression'),str) or len(row['expression'].encode())>4096:
        raise ValueError('unbounded expression')
    nodes=list(ast.walk(parse_expression(row['expression'])))
    if len(nodes)>512:
        raise ValueError('unbounded expression')
    calls={node.func.id for node in nodes if isinstance(node,ast.Call) and isinstance(node.func,ast.Name)
           and _key_ok('operators',node.func.id)}
    names={node.id for node in nodes if isinstance(node,ast.Name)}-calls
    bindings=row.get('bindings')
    fields=defaultdict(set)
    if isinstance(bindings,dict) and len(bindings)<=64:
        for binding in bindings.values():
            if isinstance(binding,dict):
                dataset,field=binding.get('dataset_id'),binding.get('field_id')
                if isinstance(dataset,str) and isinstance(field,str) and field in names and _key_ok('fields',dataset+'/'+field):
                    fields[field].add(dataset)
    keys={dataset+'/'+field for field,datasets in fields.items() if len(datasets)==1 for dataset in datasets}
    return dict(datasets={key.split('/')[0] for key in keys},fields=keys,operators=calls,
                field_bindings_complete=names=={key.split('/')[1] for key in keys})


def _valid_arm(row,scope,settings,period):
    from wqb.cli import simulation_identity_hash
    return (isinstance(row,dict) and row.get('status')=='CHECKED'
            and isinstance(row.get('alpha_id'),str) and bool(row['alpha_id'].strip())
            and _same(row.get('settings'),settings) and _same(_scope(row['scope']),_scope(scope))
            and _same(row.get('measurement_period'),period) and _same(row.get('test_period'),period)
            and isinstance(row.get('expression'),str)
            and row.get('expression_hash')==simulation_identity_hash(row['expression'],settings)
            and isinstance(row.get('metrics'),dict)
            and all(type(row['metrics'].get(k)) in (int,float) and math.isfinite(row['metrics'][k])
                    for k in ('sharpe','fitness')))


def summarize(comparisons, scope, settings, period, cursor, *, pages=None, probes=()):
    """Do not count incomplete/technical outcomes or repeated measured children."""
    stats={kind:defaultdict(lambda:[0,0,0,0,0]) for kind in KINDS}
    seen=set()
    children=set()
    pairs=0
    for comparison in comparisons:
        if pairs>=MAX_PAIRS:
            break
        try:
            if comparison.get('outcome') not in ('accepted','rejected'):
                continue
            a,b=comparison['baseline'],comparison['measured_child']
            if not all(_valid_arm(row,scope,settings,period) for row in (a,b)):
                continue
            if a['expression_hash']==b['expression_hash'] or a['alpha_id']==b['alpha_id'] or b['expression_hash'] in children:
                continue
            ar,br=_resources(a),_resources(b)
            positive=(comparison['outcome']=='accepted'
                      and all(b['metrics'][k]>0 and b['metrics'][k]>=a['metrics'][k] for k in ('sharpe','fitness')))
            children.add(b['expression_hash'])
            pairs+=1
            for arm,resources in ((a,ar),(b,br)):
                for kind in KINDS:
                    for key in resources[kind]:
                        identity=(arm['expression_hash'],kind,key)
                        if identity not in seen:
                            seen.add(identity)
                            stats[kind][key][0]+=1
                            # A rejected increment can still be a useful absolute signal.
                            # Bounded positive fitness/Sharpe agreement, not a submission proxy.
                            stats[kind][key][4]+=round(100*max(0,min(1,arm['metrics']['sharpe'],arm['metrics']['fitness'])))
                            if arm.get('hard_pass') is True and arm.get('failed')==[] and arm.get('pending')==[]:
                                stats[kind][key][3]+=1
            # Do not assume a missing baseline binding proves novelty.
            # A new field can inform its source even when that dataset was
            # already present in the parent; this is an association only.
            new_fields=br['fields']-ar['fields'] if ar['field_bindings_complete'] and br['field_bindings_complete'] else set()
            introduced=dict(fields=new_fields,datasets={key.split('/')[0] for key in new_fields},
                            operators=br['operators']-ar['operators'])
            for kind in KINDS:
                for key in introduced[kind]:
                    stats[kind][key][1]+=1
                    stats[kind][key][2]+=int(positive)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError,SyntaxError):
            continue
    result=dict(cursor=cursor,pairs=pairs,interpretation=INTERPRETATION,pages=pages or {})
    for kind in KINDS:
        result[kind]=[[key,*counts] for key,counts in sorted(stats[kind].items(),
            key=lambda x:(-x[1][3],-x[1][4]/x[1][0],-x[1][2],-x[1][0],x[0]))[:MAX_ROWS]]
    # Descriptive measurements are not paired economic experiments. Keep
    # their frequency and absolute-quality association explicitly separate;
    # measurements already represented as a pair arm are not scored twice.
    probe_stats={kind:defaultdict(lambda:[0,0,0]) for kind in KINDS}
    probe_identities=set()
    for row in probes:
        if len(probe_identities)>=MAX_PROBES:break
        try:
            if not _valid_arm(row,scope,settings,period):continue
            identity=row['expression_hash']
            if identity in probe_identities:continue
            resources=_resources(row)
            probe_identities.add(identity)
            for kind in KINDS:
                for key in resources[kind]:
                    if (identity,kind,key) in seen:continue
                    values=probe_stats[kind][key]
                    values[0]+=1
                    values[1]+=int(row.get('hard_pass') is True and row.get('failed')==[] and row.get('pending')==[])
                    values[2]+=round(100*max(0,min(1,row['metrics']['sharpe'],row['metrics']['fitness'])))
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError,SyntaxError):
            continue
    if probe_identities:
        result['probe_observations']=len(probe_identities)
        result['probe_stats']={kind:[[key,*counts] for key,counts in sorted(table.items(),
            key=lambda x:(-x[1][1],-x[1][2]/x[1][0],-x[1][0],x[0]))[:MAX_ROWS]]
            for kind,table in probe_stats.items()}
    # Bounded historical hints are optional if unusual identifiers exhaust bytes.
    tables=[result[kind] for kind in KINDS]+list(result.get('probe_stats',{}).values())
    while not valid_feedback(result) and any(tables):
        max(tables,key=lambda rows:len(json.dumps(rows))).pop()
    return result if valid_feedback(result) else None


def combined_counts(feedback,kind):
    """Unique observed arms, novel/accepted pairs, passes, quality points."""
    combined={row[0]:row[1:] for row in feedback[kind]}
    for key,n,passes,points in feedback.get('probe_stats',{}).get(kind,[]):
        count=combined.setdefault(key,[0,0,0,0,0])
        count[0]+=n;count[3]+=passes;count[4]+=points
    return combined


def resource_order(keys, feedback, kind):
    """Interleave positive evidence with low-observation resources, rotate ties.

    A positive pair is only an association; require two novel comparisons
    before exploitation. All input keys survive, including unmeasured ones.
    """
    keys=list(dict.fromkeys(keys))
    if not valid_feedback(feedback) or kind not in KINDS or not keys:
        return keys
    stats=combined_counts(feedback,kind)
    ordered=sorted(keys)
    offset=feedback['cursor']%len(ordered)
    tie={key:i for i,key in enumerate(ordered[offset:]+ordered[:offset])}
    def counts(key):
        return stats.get(key,[0,0,0,0,0])
    evidence=sorted((key for key in keys if (counts(key)[1]>=2 and counts(key)[2]>0)
                                           or (counts(key)[0]>=2 and (counts(key)[3]>0 or counts(key)[4]>0))),
        key=lambda key:(-counts(key)[3]/max(1,counts(key)[0]),
                        -counts(key)[4]/max(1,counts(key)[0]),-counts(key)[2]/max(1,counts(key)[1]),-counts(key)[2],tie[key]))
    remaining=sorted((key for key in keys if key not in evidence),key=lambda key:(counts(key)[0],tie[key]))
    result=[]
    while evidence or remaining:
        if evidence:
            result.append(evidence.pop(0))
        if remaining:
            result.append(remaining.pop(0))
    return result


def preferred_quality_field(feedback, offered):
    """Alternate one exact measured-quality card with ordinary exploration.

    Only repeated scoped measurements qualify for a soft allocation hint.
    The owner must still freshly retrieve the exact field; this is not a
    hypothesis, proof of causality, or a substitute for current scope checks.
    """
    if not valid_feedback(feedback) or feedback['cursor']%2:
        return None
    offered=set(offered)
    choices=[key for key,counts in combined_counts(feedback,'fields').items()
             if counts[0]>=2 and counts[4]>0 and tuple(key.split('/')) not in offered]
    order=resource_order(choices,feedback,'fields')
    return tuple(order[0].split('/')) if order else None


def category_key(row):
    """Only a bounded category ID/name explicitly present in a catalog row."""
    if not isinstance(row,dict):return None
    category=row.get('category')
    if isinstance(category,dict):category=category.get('id') or category.get('name')
    return category if isinstance(category,str) and 0<len(category)<=120 else None


def concentrated_categories(rows):
    """A dominant observed category can justify another source sample.

    Unknown categories do not count as observed concentration. This only
    allocates context; it does not classify a strategy or exclude fields.
    """
    from collections import Counter
    counts=Counter(key for row in rows if (key:=category_key(row)) is not None)
    return bool(rows and counts and max(counts.values())*4>=3*len(rows)),set(counts)

def supplemental_dataset(page, scope, existing, feedback, observed_categories=()):
    """Select one observed source from a different category when available.

    Only prioritize a supplementary sample; no resource is excluded from model
    discovery. Category IDs are catalog observations, not inferred economics.
    """
    if page.get('scope')!=scope or not isinstance(page.get('items'),list):
        return None
    categories={}
    for row in page['items']:
        if not isinstance(row,dict) or not _key_ok('datasets',row.get('id')):
            continue
        categories[row['id']]=category_key(row)
    observed=set(observed_categories)|{categories[key] for key in existing if categories.get(key) is not None}
    choices=resource_order([key for key in categories if key not in existing],feedback,'datasets')
    return next((key for key in choices if categories[key] is not None and categories[key] not in observed),
                choices[0] if choices else None)


def order_field_buckets(bucket,feedback):
    """Round-robin source groups, ranked exact fields within each source."""
    result={}
    for dataset in resource_order(bucket,feedback,'datasets'):
        rows=bucket[dataset]
        keys=[dataset+'/'+row['id'] for row in rows]
        if valid_feedback(feedback):
            positions={key:i for i,key in enumerate(resource_order(keys,feedback,'fields'))}
            rows=sorted(rows,key=lambda row:positions[dataset+'/'+row['id']])
        result[dataset]=rows
    return result



def _valid_page(page):
    if (type(page) is not dict or set(page)!={'offset','limit','returned','count','next_offset'}
            or any(type(page[k]) is not int for k in ('offset','limit','returned','count'))):
        return False
    offset,limit,returned,count=(page[k] for k in ('offset','limit','returned','count'))
    if not (0<=offset<=count<=1_000_000 and 1<=limit<=50 and 0<=returned<=limit
            and offset+returned<=count):
        return False
    expected=offset+returned if offset+returned<count and returned==limit else None
    return ((expected is not None or offset+returned==count)
            and (page['next_offset'] is None if expected is None else
                 type(page['next_offset']) is int and page['next_offset']==expected))


def _valid_pages(pages):
    return type(pages) is dict and set(pages)<= set(KINDS) and all(_valid_page(p) for p in pages.values())


def observed_page(page,args):
    """Only an unfiltered, counted page supports a future discovery offset."""
    if set(args)-{'limit','offset'} or not isinstance(page.get('items'),list):
        return None
    facts=dict(offset=args.get('offset',0),limit=args.get('limit',50),returned=len(page['items']),
               count=page.get('count'),next_offset=page.get('next_offset'))
    return facts if _valid_page(facts) else None


def next_page_offset(feedback,kind):
    if valid_feedback(feedback):
        return feedback['pages'].get(kind,{}).get('next_offset') or 0
    return 0


def valid_allocation(value):
    """Bounded receipt of cards actually offered, not the model's choices."""
    if (type(value) is not dict or set(value)!={'scope','pairs','cursor','pages','fields','signatures'}
            or type(value['scope']) is not dict or set(value['scope'])!={'instrument_type','region','universe','delay'}
            or any(not isinstance(value['scope'][key],str) or not ID.fullmatch(value['scope'][key])
                   for key in ('instrument_type','region','universe'))
            or type(value['scope']['delay']) is not int or not 0<=value['scope']['delay']<=30
            or type(value['pairs']) is not int or not 0<=value['pairs']<=MAX_PAIRS
            or type(value['cursor']) is not int or not 0<=value['cursor']<=1_000_000
            or not _valid_pages(value['pages']) or type(value['fields']) is not list or len(value['fields'])>64
            or type(value['signatures']) is not list or len(value['signatures'])>50):
        return False
    return (all(type(pair) is list and len(pair)==2 and all(isinstance(x,str) for x in pair)
                and _key_ok('fields','/'.join(pair)) for pair in value['fields'])
            and all(isinstance(x,str) and 0<len(x)<=180 for x in value['signatures'])
            and len(json.dumps(value,ensure_ascii=False).encode())<=MAX_BYTES)


def allocation_snapshot(data,profile):
    if not valid_feedback(profile) or not isinstance(data.get('resource_allocation'),dict):
        return None
    try:
        scope=_scope(data['scope'])
    except (TypeError,KeyError):
        return None
    result=dict(scope=scope,pairs=profile['pairs'],cursor=profile['cursor'],
                pages=data['resource_allocation'].get('pages',{}),
                fields=[row[:2] for row in data.get('fields',[]) if isinstance(row,list)],
                signatures=data.get('signatures',[]))
    return result if valid_allocation(result) else None


def previous_catalog_pages(run_root,scope,*,review_directory=None):
    """Read counted, input-bound measured exposures; no research-quality credit.

    A live feedback round can only see its own earlier rounds and initial
    preflight, never its concurrent peers or later slots. Terminal task
    history may use the latest measured exposure from any owned lane.
    """
    import hashlib
    from wqb.research_tasks import _safe
    run_root=_safe(run_root)
    directory=_safe(run_root/'start_preflight/preplanned')
    initial=list(directory.glob('*/retrieval/lane-*/stages/ai/ai_checkpoint_runs/*/*/planning_token_usage.json'))
    if len(initial)>16:
        return None
    pattern='stages/ai/ai_checkpoint_runs/*/*/planning_token_usage.json'
    from wqb.console_start import read_start_request
    probe=read_start_request(run_root).get('preplanned_config',{}).get('deterministic_probe') is True
    def first_round(lane):
        manifest=_safe(lane/'run_manifest.json')
        if probe and manifest.is_file() and 'probe_preparation_sha256' in json.loads(
                manifest.read_text(encoding='utf-8')).get('start_snapshot',{}):
            return 1
        return 2
    if review_directory is not None:
        review=_safe(review_directory)
        match=re.fullmatch(r'round-([1-9]|1[0-6])',review.name)
        if (not match or review.parent.name!='scout_rounds'
                or review.parent.parent.parent!=run_root
                or not review.parent.parent.name.startswith('lane-')
                or int(match.group(1))<first_round(review.parent.parent)):
            return None
        paths=[]
        for number in range(first_round(review.parent.parent),int(match.group(1))):
            paths.extend(_safe(review.parent/f'round-{number}').glob(pattern))
    else:
        paths=[]
        for path in run_root.glob('lane-*/scout_rounds/round-*/'+pattern):
            parts=path.relative_to(run_root).parts
            match=re.fullmatch(r'round-([1-9]|1[0-6])',parts[2])
            if match and int(match.group(1))>=first_round(run_root/parts[0]):
                paths.append(path)
    if len(paths)>256:
        return None
    pages={}
    for path in sorted((_safe(p) for p in initial+paths),key=lambda p:(p.stat().st_mtime_ns,str(p)),reverse=True):
        try:
            path=_safe(path); source=_safe(path.with_name('input.json'))
            if max(path.stat().st_size,source.stat().st_size)>64_000:
                continue
            raw=source.read_bytes()
            receipt=json.loads(path.read_text(encoding='utf-8'))
            allocation=receipt.get('resource_allocation')
            if (receipt.get('input_sha256')==hashlib.sha256(raw).hexdigest()
                    and receipt.get('checkpoint_type')==json.loads(raw).get('checkpoint_type')=='retrieval_research_plan'
                    and isinstance(receipt.get('attempts'),list) and any(isinstance(a,dict) and a.get('status')=='measured' for a in receipt['attempts'])
                    and valid_allocation(allocation) and _same(allocation['scope'],_scope(scope))):
                for kind,page in allocation['pages'].items():
                    pages.setdefault(kind,page)
                if set(pages)==set(KINDS):
                    break
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
            continue
    return pages or None


def probe_exposure_counts(rows,scope,settings,period):
    """Distinct measured descriptive fields, independent of performance sign."""
    counts=defaultdict(int)
    seen=set()
    for row in rows:
        if len(seen)>=MAX_PROBES:break
        try:
            if not _valid_arm(row,scope,settings,period) or row['expression_hash'] in seen:continue
            resources=_resources(row)
            seen.add(row['expression_hash'])
            for field in resources['fields']:counts[field]+=1
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError,SyntaxError):
            continue
    return dict(sorted(counts.items()))
