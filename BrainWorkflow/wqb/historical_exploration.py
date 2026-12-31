"""Private workspace history -> small, non-authorizing same-scope research hint."""
import ast
from collections import Counter
import json
import math
import re
from pathlib import Path

from wqb.account_identity_inventory import _read, _digest, _identity_sets
from wqb.research_tasks import canonical_runs_root, _safe


# Public documented names observed in the motivating audit. Other call names
# are deliberately anonymized: this is not an operator allowlist for research.
DISPLAY_CALLS = frozenset({'rank', 'vec_avg', 'ts_rank', 'ts_zscore', 'ts_delta'})
INTERPRETATION = ('Partial ordered IS inventory, projected identities; call patterns collapse other names. '
                  'Frequency is not failure probability or proof of economic meaning. '
                  'Consider a distinct evidence-supported mechanism; no operator exclusions.')
MAX_PROFILE_BYTES = 900
MAX_RECEIPTS = 8
MAX_TOTAL_BYTES = 32_000_000
MAX_ROWS = 10_000


def _pattern(expression):
    """A Python-compatible call-token view only, not FASTEXPR validation."""
    if len(expression) > 4096:
        return None
    try:
        node = ast.parse(expression.strip(), mode='eval')
        nodes = list(ast.walk(node))
        if len(nodes) > 256:
            return None
        calls = [item.func for item in nodes if isinstance(item, ast.Call)]
        if len(calls) > 6 or any(not isinstance(call, ast.Name) for call in calls):
            return None
        return tuple(call.id if call.id in DISPLAY_CALLS else 'OTHER' for call in calls)
    except (SyntaxError, ValueError, RecursionError):
        return None


def valid_profile(value):
    """Bound what can reach the planner even when a stored summary is damaged."""
    if (type(value) is not dict or set(value) != {'kind','unique_projected_identities','parsed',
            'unknown','top_call_patterns','interpretation'}
            or value['kind'] != 'partial_IS_attempts' or value['interpretation'] != INTERPRETATION
            or any(type(value[k]) is not int or not 0 <= value[k] <= MAX_ROWS
                   for k in ('unique_projected_identities','parsed','unknown'))
            or value['unique_projected_identities'] != value['parsed'] + value['unknown']
            or not value['unique_projected_identities']
            or type(value['top_call_patterns']) is not list or len(value['top_call_patterns']) > 5):
        return False
    total = 0
    seen = set()
    for item in value['top_call_patterns']:
        if (type(item) is not dict or set(item) != {'calls','count'} or type(item['count']) is not int
                or item['count'] <= 0 or type(item['calls']) is not list or len(item['calls']) > 6
                or any(type(call) is not str or call not in DISPLAY_CALLS | {'OTHER'} for call in item['calls'])
                or tuple(item['calls']) in seen):
            return False
        seen.add(tuple(item['calls']))
        total += item['count']
    return total <= value['parsed'] and len(json.dumps(value, ensure_ascii=False).encode()) <= MAX_PROFILE_BYTES


def workspace_exploration_profile(root: Path, scope: dict) -> dict | None:
    """Read committed, verified local IS receipts once for a new initial fork.

    No history or invalid/oversized evidence is simply no hint. No raw
    expression, field, account, path, or identity is included. The partial
    observed distribution is deduplicated on the existing projected key.
    """
    try:
        root = canonical_runs_root(root)
        directory = _safe(root / 'research_groups/account_identity_inventory')
        if not directory.is_dir():
            return None
        owner = _read(directory / 'owner.json')
        if type(owner) is not dict or set(owner) != {'owner_sha256'}:
            return None
        paths = sorted(p for p in directory.glob('*.json') if p.name != 'owner.json')
        if len(paths) > MAX_RECEIPTS or sum(_safe(p).stat().st_size for p in paths) > MAX_TOTAL_BYTES:
            return None
        expected = {key: scope[name] for key,name in (
            ('instrumentType','instrument_type'),('region','region'),('universe','universe'),('delay','delay'))}
        rows_seen = 0
        selected = {}
        for path in paths:
            envelope = _read(path)
            state = envelope['state']
            lease = state['lease']
            if (envelope['sha256'] != _digest(state) or state['schema_version'] != 1
                    or lease['owner_sha256'] != owner['owner_sha256'] or lease['scope'] != 'IS'
                    or lease['root'] != str(root) or lease['generation'] + '.json' != path.name):
                return None
            _identity_sets(state)
            for page in state['pages']:
                rows_seen += len(page['rows'])
                if rows_seen > MAX_ROWS:
                    return None
                for row in page['rows']:
                    identity = row.get('identity') or row.get('possible_identity')
                    settings = row.get('settings', {})
                    if identity and all(type(settings.get(k)) is type(v) and settings[k] == v
                                        for k,v in expected.items()):
                        selected.setdefault(identity,row['expression'])
        if not selected:
            return None
        counts = Counter()
        unknown = 0
        for expression in selected.values():
            pattern = _pattern(expression)
            if pattern is None:
                unknown += 1
            else:
                counts[pattern] += 1
        profile = dict(kind='partial_IS_attempts',unique_projected_identities=len(selected),
                       parsed=len(selected)-unknown,unknown=unknown,
                       top_call_patterns=[dict(calls=list(pattern),count=count)
                                          for pattern,count in sorted(counts.items(),key=lambda x:(-x[1],x[0]))[:5]],
                       interpretation=INTERPRETATION)
        return profile if valid_profile(profile) else None
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        return None


RECENT_SCOUT_INTERPRETATION = ('Recent measured same-scope/window nonqualified Scout pairs; avoid either already measured exact arm '
    'when proposing a new initial contrast. Explore a distinct mechanism. Observations are not causal or independent validation.')
MAX_RECENT_PAIRS = 2
MAX_RECENT_TASKS = 8
MAX_RESOURCE_TASKS = 32
MAX_RECENT_EXPRESSION_BYTES = 256


def _recent_expression(value):
    return (isinstance(value,str) and 0 < len(value) <= MAX_RECENT_EXPRESSION_BYTES
            and re.fullmatch(r'[A-Za-z0-9_.,()+*/%<>=!\- ]+',value) is not None)


def valid_recent_scout_outcomes(profile):
    """Only bounded, structured measured results, not text directives or account identities."""
    if (type(profile) is not dict or set(profile)!={'kind','pairs','interpretation'}
            or profile['kind']!='recent_measured_scout_pairs'
            or profile['interpretation']!=RECENT_SCOUT_INTERPRETATION
            or type(profile['pairs']) is not list or not 1 <= len(profile['pairs']) <= MAX_RECENT_PAIRS):
        return False
    seen=set()
    for row in profile['pairs']:
        if (type(row) is not dict or set(row)!={'baseline','child','sharpe','fitness','turnover','outcome'}
                or not _recent_expression(row['baseline']) or not _recent_expression(row['child'])
                or row['baseline']==row['child'] or row['outcome'] not in ('accepted','rejected')):
            return False
        key=row['baseline'],row['child']
        if key in seen:return False
        seen.add(key)
        if any(type(row[metric]) is not list or len(row[metric])!=2 or not all(
                type(v) in (int,float) and abs(v)<=1_000_000 and math.isfinite(v) for v in row[metric])
                for metric in ('sharpe','fitness','turnover')):
            return False
    return len(json.dumps(profile,ensure_ascii=False).encode('utf-8'))<=MAX_PROFILE_BYTES


def _scope_task_rows(tasks,scope):
    """Known incompatible scopes cannot consume the bounded local scan.

    Unknown legacy selection metadata is not treated as a match: later
    input-bound comparison/exposure checks must establish exact scope.
    """
    for task in tasks:
        selection=task.get('selection')
        actual=selection.get('scope') if isinstance(selection,dict) else None
        if not isinstance(actual,dict) or all(key not in actual or (
                type(actual[key]) is type(scope[target]) and actual[key]==scope[target])
                for key,target in (('region','region'),('universe','universe'),('delay','delay'),
                                   ('instrument_type','instrument_type'),('instrumentType','instrument_type'))):
            yield task

def _completed_scout_views(root, tasks, measurement_period, *, limit=MAX_RECENT_TASKS):
    """Bounded owning autonomous completed lanes, excluding externally seeded diagnostics."""
    from wqb.console_start import read_start_request
    from wqb.research_group import read_group
    from wqb.console_api import _lane
    from wqb.llm_executor import EXTERNAL_RESEARCH_INPUTS
    from itertools import islice
    for task in islice((row for row in tasks if row.get('status') in ('completed_no_candidate','awaiting_submission')),limit):
        try:
            run_root=_safe(Path(task['runs_root'])); group_path=_safe(Path(task['group_dir']))
            if (run_root.name!='runs' or run_root.parent.parent!=root/'research_tasks'
                    or group_path.parent!=run_root/'research_groups'):
                continue
            request=read_start_request(run_root); config=request['preplanned_config']
            if (request.get('status')!='completed' or request.get('passed') is not True
                    or request.get('group_dispatch',{}).get('status')!='acknowledged'
                    or request.get('group_dir')!=str(group_path)
                    or config.get('scout_launch') is not True or not config.get('ai_executor')
                    or EXTERNAL_RESEARCH_INPUTS.intersection(config)
                    or config.get('measurement_period')!=measurement_period):
                continue
            group=read_group(group_path)
            if group.get('scout_launch') is not True:
                continue
            for lane in group['lanes'][:2]:
                run=_safe(run_root/lane['run_id'])
                if run.parent!=run_root:continue
                view=_lane(run)
                if view.get('status')=='completed' and view.get('stage')=='complete':
                    yield run,view
        except (OSError,KeyError,ValueError,TypeError,AttributeError,RecursionError,RuntimeError):
            continue


def _verified_unretired_rounds(run):
    """Read the same sealed evidence before archival; never trust raw results.

    The normal adaptive import verifier authenticates the finish, original
    control, every checked result and the hash chain in read-only mode.
    Match each subsequently read record against the verified digest; a race
    or damaged record invalidates the entire additional history, not just one
    convenient arm. The caller may retain the original root comparison.
    """
    if not _safe(run/'scout_rounds'/'finish.json').is_file():
        return []
    from wqb.tree_runtime import verify_adaptive_import
    from wqb.research_group import _digest as result_digest
    _,history=verify_adaptive_import(run,require_publication=False)
    digests=history['rounds']
    if history.get('status')!='finished' or not isinstance(digests,list) or len(digests)>16:
        raise ValueError('unverified or excessive adaptive history')
    records=[]
    for index,digest in enumerate(digests,1 if history.get('origin')=='deterministic_probe' else 2):
        path=_safe(run/'scout_rounds'/f'round-{index}'/'results.json')
        if not path.is_relative_to(run) or path.stat().st_size>2_000_000:
            raise ValueError('adaptive history result outside bounded run')
        record=json.loads(path.read_text(encoding='utf-8'))
        if result_digest(record)!=digest:
            raise ValueError('adaptive history changed after verification')
        records.append(record)
    return records


def _resource_comparisons(run,view):
    """Use exact compiled bindings when retained, including verified archived feedback."""
    nodes=view.get('nodes')
    if not isinstance(nodes,list):return
    comparisons=[node.get('comparison') for node in nodes[:16]
                 if isinstance(node,dict) and node.get('state') in ('finished','inconclusive')
                 and isinstance(node.get('comparison'),dict)]
    bindings={}
    try:
        from wqb.execution_package_lifecycle import RETIRED_RECEIPT,load_retired_summary
        if _safe(run/RETIRED_RECEIPT).is_file():
            summary=load_retired_summary(run)
            tree=summary['tree']
            # Some weak pairs are routed inconclusive for continuation even
            # though their archived paired measurement is complete/rejected.
            comparisons=list(summary['comparisons'].values())[:16]
            rounds=summary.get('adaptive_scout',{}).get('round_decisions',[])
        else:
            from wqb.research_tree import _load
            tree=_load(run)[0]['tree']
            rounds=_verified_unretired_rounds(run)
        for node in tree['nodes'][:16]:
            for arm in node['pair_receipt']['experiment']['arms']:
                expected=node['expected'][arm['arm_id']]
                binding=arm['binding']
                if binding['bound_expression']==expected['expression']:
                    bindings[expected['simulation_identity']]=binding['bindings']
        # Both the archived and unretired paths authenticate every completed adaptive result.
        for record in rounds[:16]:
            for realization in record.get('implementations',[record]):
                child=realization['child']
                bindings[child['row']['expression_hash']]={str(i):dict(dataset_id=d,field_id=f)
                    for i,(d,f,_) in enumerate(child['fields'])}
                comparisons.append(realization['comparison'])
    except (OSError,KeyError,ValueError,TypeError,AttributeError,RecursionError,RuntimeError):
        # Missing archived field bindings do not invalidate the original checked
        # outcome. Do not invent a dataset from an expression field name.
        pass
    for comparison in comparisons:
        item=dict(outcome=comparison.get('outcome'))
        for key in ('baseline','measured_child'):
            row=comparison.get(key)
            if not isinstance(row,dict):
                continue
            # Keep only the identity, measured dimensions, two quality
            # metrics and binding evidence needed by allocation statistics.
            # Never copy huge unrelated per-Alpha metadata into a planning scan.
            arm={field:row[field] for field in ('status','alpha_id','expression','expression_hash',
                'settings','scope','measurement_period','test_period','hard_pass') if field in row}
            metrics=row.get('metrics')
            if isinstance(metrics,dict):
                arm['metrics']={field:metrics[field] for field in ('sharpe','fitness') if field in metrics}
            for field in ('failed','pending'):
                if row.get(field)==[]:arm[field]=[]
            identity=row.get('expression_hash')
            arm['bindings']=bindings.get(identity,row.get('bindings')) if isinstance(identity,str) else None
            item[key]=arm
        yield item


def _recent_catalog_exposures(root,tasks,scope):
    """Rotate pages from real model exposures even when no hypothesis compiled.

    This is *not* performance evidence: only the measured, input-bound card
    allocation receipt can advance its exact scope cursor. Failed or stopped
    tasks never enter the measured-pair quality statistics on this basis.
    """
    from wqb.console_start import read_start_request
    from wqb.llm_executor import EXTERNAL_RESEARCH_INPUTS
    from wqb.research_tasks import TERMINAL
    from wqb.resource_feedback import previous_catalog_pages,KINDS
    from itertools import islice
    pages={}
    for task in islice((row for row in _scope_task_rows(tasks,scope) if row.get('status') in TERMINAL),MAX_RESOURCE_TASKS):
        try:
            run_root=_safe(Path(task['runs_root']))
            if run_root.name!='runs' or run_root.parent.parent!=root/'research_tasks':continue
            request=read_start_request(run_root)
            config=request['preplanned_config']
            if config.get('scout_launch') is not True or not config.get('ai_executor') or EXTERNAL_RESEARCH_INPUTS.intersection(config):
                continue
            offered=previous_catalog_pages(run_root,scope)
            if offered:
                for kind,page in offered.items():pages.setdefault(kind,page)
            if set(pages)==set(KINDS):break
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,RuntimeError):
            continue
    return pages or None


def _recent_probe_observations(root,tasks,scope,current_probe_run=None):
    """Verified descriptive evidence, separate from measured economic pairs.

    Prefer the current measured parent search and then bounded same-scope
    terminal task receipts. The validator later checks exact settings/period;
    no external source, model call, or simulation occurs here.
    """
    from itertools import islice
    from wqb.research_tasks import TERMINAL
    from wqb.research_group import read_group
    from wqb.resource_feedback import MAX_PROBES
    runs=[]
    if current_probe_run is not None:
        try:
            run=_safe(Path(current_probe_run))
            if canonical_runs_root(run.parent)==root:
                runs.append(run)
        except (OSError,ValueError,TypeError,KeyError):pass
    for task in islice((t for t in _scope_task_rows(tasks,scope) if t.get('status') in TERMINAL),MAX_RESOURCE_TASKS):
        try:
            run_root=_safe(Path(task['runs_root']))
            if run_root.name!='runs' or run_root.parent.parent!=root/'research_tasks':continue
            group=read_group(_safe(Path(task['group_dir'])))
            if Path(group['group_dir']).parent.parent!=run_root:continue
            runs.extend(_safe(run_root/lane['run_id']) for lane in group['lanes'])
        except (OSError,ValueError,TypeError,KeyError,RuntimeError):continue
    observations=[]
    for run in dict.fromkeys(runs):
        if len(observations)>=MAX_PROBES:break
        try:
            if not _safe(run/'runtime/probe_preparation.json').is_file():continue
            from wqb.probe_runtime import verified_probe_observations
            observations.extend(islice(verified_probe_observations(run,allow_partial=True),MAX_PROBES-len(observations)))
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,RecursionError):
            continue
    return observations


def workspace_scout_feedback(root: Path,scope: dict,measurement_period: dict,settings: dict | None,*,current_probe_run=None):
    """One bounded local scan for recent contrasts and card-allocation history."""
    from wqb.research_tasks import list_tasks
    from wqb.resource_feedback import summarize,MAX_PAIRS
    try:
        root=canonical_runs_root(root)
        expected={key:scope[name] for key,name in (('instrumentType','instrument_type'),
            ('region','region'),('universe','universe'),('delay','delay'))}
        tasks=list_tasks(root)
    except (OSError,KeyError,ValueError,TypeError,RecursionError):
        return None,None
    profile=dict(kind='recent_measured_scout_pairs',pairs=[],interpretation=RECENT_SCOUT_INTERPRETATION)
    comparisons=[]
    pages=_recent_catalog_exposures(root,tasks,scope) if settings is not None else None
    for run,view in _completed_scout_views(root,list(_scope_task_rows(tasks,scope)),measurement_period,
                                               limit=MAX_RESOURCE_TASKS if settings is not None else MAX_RECENT_TASKS):
        if settings is not None:
            if len(comparisons)<MAX_PAIRS:
                from itertools import islice
                comparisons.extend(islice(_resource_comparisons(run,view),MAX_PAIRS-len(comparisons)))
        nodes=view.get('nodes')
        if not isinstance(nodes,list):continue
        for node in reversed(nodes[:16]):
            if not isinstance(node,dict):continue
            comparison=node.get('comparison') or {}
            if not isinstance(comparison,dict):continue
            if node.get('state') not in ('finished','inconclusive') or comparison.get('submission_qualified') is not False:
                continue
            arms=[comparison.get('baseline'),comparison.get('measured_child')]
            if any(not isinstance(a,dict) or a.get('status')!='CHECKED'
                    or not isinstance(a.get('settings'),dict) or not isinstance(a.get('metrics'),dict) or any(
                    type(a.get('settings',{}).get(k)) is not type(v) or a['settings'][k]!=v
                    for k,v in expected.items()) for a in arms):
                continue
            pair=dict(baseline=arms[0].get('expression'),child=arms[1].get('expression'),outcome=comparison.get('outcome'))
            for metric in ('sharpe','fitness','turnover'):
                values=[a.get('metrics',{}).get(metric) for a in arms]
                pair[metric]=[round(v,5) if type(v) in (int,float) and abs(v)<=1_000_000 and math.isfinite(v) else None for v in values]
            candidate=dict(profile,pairs=[*profile['pairs'],pair])
            if valid_recent_scout_outcomes(candidate):
                profile=candidate
            if len(profile['pairs'])>=MAX_RECENT_PAIRS:break
        if settings is None and len(profile['pairs'])>=MAX_RECENT_PAIRS:break
    probes=_recent_probe_observations(root,tasks,scope,current_probe_run) if settings is not None else []
    priority=summarize(comparisons,scope,settings,measurement_period,min(len(tasks),1_000_000),pages=pages,
                       probes=probes) if settings is not None else None
    return profile if valid_recent_scout_outcomes(profile) else None,priority


def workspace_recent_scout_outcomes(root: Path, scope: dict, measurement_period: dict) -> dict | None:
    """Prior completed autonomous task evidence; optional, never a simulation or model call."""
    return workspace_scout_feedback(root,scope,measurement_period,None)[0]


INITIAL_DISCOVERY_PAGE = 24
MAX_INITIAL_ARM_HINTS = 12
MAX_INITIAL_ARM_HINT_BYTES = 700


def initial_root_sample(task, page, limit):
    """Prefer diverse unconflicted simple roots from one bounded catalog page.

    This is sample ordering and exact-expression no-replay guidance, never
    field exclusion, a novelty certificate, or permission to submit. All raw
    returned cards remain in the owning broker; the final identity gate wins.
    """
    from wqb.cli import simulation_identity_hash, read_compact_identity_history, compact_identity_exclusions
    from wqb.generator import build_settings
    from wqb.live_research_resources import _check_field_scope
    from wqb.research_group import _read as read_claims
    from wqb.research_tasks import task_for_root
    from collections import defaultdict
    identity=task['identity']
    scope=identity['scope']
    rows=page.get('items',[])
    if not isinstance(rows,list):
        return [], []
    if page.get('scope')!=scope:
        return rows[:limit], []
    try:
        owner=task_for_root(Path(identity['config']['retrieval_owner']['runs_root']))
        if not owner:
            return rows[:limit], []
        root=owner[0]
        ledger=_safe(root/'research_groups/simulation_reservations.json')
        claims=read_claims(ledger) if ledger.exists() else {}
        conflict={key for key,value in claims.items() if isinstance(value,dict)
                  and value.get('submission_status') in ('sent','unknown')}
        conflict.update(compact_identity_exclusions(read_compact_identity_history(root)))
        settings=build_settings({**identity['config'],**{key:scope[key] for key in
            ('instrument_type','region','delay','universe')}})
    except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
        return rows[:limit], []
    def excluded(expression):
        return simulation_identity_hash(expression,settings) in conflict
    hints=[]
    def note(expression):
        if (expression not in hints and len(hints)<MAX_INITIAL_ARM_HINTS
                and len(json.dumps([*hints,expression],ensure_ascii=False).encode('utf-8'))<=MAX_INITIAL_ARM_HINT_BYTES):
            hints.append(expression)
    recent=task.get('brief',{}).get('recent_scout_outcomes')
    if valid_recent_scout_outcomes(recent):
        for pair in recent['pairs']:
            for key in ('baseline','child'):
                if excluded(pair[key]):
                    note(pair[key])
    buckets=[defaultdict(list),defaultdict(list)]
    seen=set()
    for row in rows[:INITIAL_DISCOVERY_PAGE]:
        try:
            dataset=row['dataset']['id']; field=row['id']; kind=row.get('type')
            if (not isinstance(dataset,str) or not isinstance(field,str)
                    or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',field)
                    or (dataset,field) in seen):
                continue
            _check_field_scope(row,scope)
        except (KeyError,TypeError,AttributeError,ValueError):
            continue
        seen.add((dataset,field))
        base=field if kind=='MATRIX' else ('vec_avg('+field+')' if kind=='VECTOR' else None)
        already=bool(base and excluded(base))
        if already:note(base)
        if base and excluded('rank('+base+')'):
            note('rank('+base+')')
        # GROUP and unknown remain visible but are not priority scalar seeds.
        buckets[int(already or base is None)][dataset].append(row)
    sample=[]
    from wqb.resource_feedback import order_field_buckets
    feedback=task.get('brief',{}).get('resource_feedback')
    for bucket in buckets:
        bucket=order_field_buckets(bucket,feedback)
        # Round-robin dataset categories: a popular catalog page does not
        # consume every hint. This never changes the underlying catalog.
        while len(sample)<limit and any(bucket.values()):
            for group in bucket.values():
                if group and len(sample)<limit:
                    sample.append(group.pop(0))
        if len(sample)>=limit:break
    return sample,hints
