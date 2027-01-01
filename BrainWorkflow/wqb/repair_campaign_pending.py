"""Read-only recovery of explicitly accepted, unsettled deterministic Repair arms.

Only a terminal original task with an exited worker may be recovered. The
original accepted claim, frozen plan, journal and scientific dispatch lineage
are independently authenticated. This never reopens the source task.
"""
from pathlib import Path
import json
import hashlib
import re

from wqb.research_tasks import _safe


def _accepted_arm(run,attempt):
    from wqb.repair_unknown import _attempt_source,_bound_original_submission,UNKNOWN_FILE
    from wqb.repair_identity import identity_hash_scheme
    from wqb.scout_rounds import _accepted_location,_ledger
    if (attempt.get('phase') not in ('ready','waiting') or attempt.get('legacy') is not False
            or attempt.get('max_simulations')!=1 or attempt.get('children')
            or attempt.get('actions')!=[{'repair_plan':attempt.get('plan')}]
            or attempt.get('plan',{}).get('planner_kind')!='deterministic'
            or len(attempt['plan'].get('variants',[]))!=1):
        raise ValueError('not an original unresolved deterministic Repair arm')
    source=_safe(_attempt_source(run,attempt));variant=attempt['plan']['variants'][0]
    if any((source/name).stat().st_size>16_000_000 for name in ('repair_plan.json','simulation_events.jsonl','planned_candidates.jsonl')):
        raise ValueError('Repair source exceeds bound')
    proof=_bound_original_submission(source,attempt['parent_alpha_id'],attempt['parent_expression_hash'])
    if ((source/UNKNOWN_FILE).exists() or (source/'all_alphas.jsonl').exists()
            or not re.fullmatch(r'(?:https://api\.worldquantbrain\.com)?/simulations/[A-Za-z0-9_-]+',proof['progress_url'])
            or not identity_hash_scheme(variant)):
        raise ValueError('unresolved Repair arm is not a clean accepted poll')
    events=[json.loads(x) for x in (source/'simulation_events.jsonl').read_bytes().splitlines() if x.strip()]
    if ([json.loads(x) for x in (source/'planned_candidates.jsonl').read_bytes().splitlines() if x.strip()]!=[variant]
            or len(events)<2 or events[0]!=dict(event='SUBMIT_INTENT',**variant)
            or events[1].get('event')!='SUBMITTED' or any(events[1].get(k)!=v for k,v in variant.items())
            or any(e.get('event')!='PROGRESS_WAIT' or e.get('phase')!='poll'
                or e.get('http_status') not in (200,202) or e.get('error_type')!='SimulationPollTimeout'
                or e.get('expression_hash')!=variant['expression_hash'] for e in events[2:])):
        raise ValueError('accepted Repair arm journal differs')
    if (_accepted_location(run,variant['expression_hash'])!=proof['progress_url']
            or _ledger(run).get(variant['expression_hash'],{}).get('status_code')!=201):
        raise ValueError('accepted Repair arm location differs')
    binding=variant.get('binding',{})
    if binding.get('bound_expression')!=variant['expression'] or not binding.get('bindings'):
        raise ValueError('accepted Repair arm lacks exact typed binding')
    return variant,proof


def _verified_receipt(task,run,bundle):
    from wqb.research_group import _read
    from wqb.tree_runtime import verify_adaptive_import,_canonical_rows
    from wqb.execution_retirement import _seed_and_repair,_checked
    from wqb.repair_frontier import enabled
    from wqb.repair_scheduler import _root_parent_key,_frontier_state
    from wqb.repair_search import _historical_policy_replay
    if task['status'] not in ('failed','stalled','stopped') or _read(_safe(run/'runtime/group_worker.json')).get('status')!='exited':
        raise ValueError('accepted Repair reconciliation needs a terminal exited original owner')
    receipt=_read(_safe(run/'stages/repair/repair_execution.json'))
    if receipt.get('status')=='completed' or not any(a.get('phase') in ('ready','waiting') for a in receipt['attempts']):
        return receipt,[]
    if not enabled(run):raise ValueError('unresolved Repair requires sealed deterministic frontier')
    tree,view=verify_adaptive_import(run,require_publication=False)
    refs={};checked=_checked(run,refs)
    snapshot=_read(_safe(run/'run_manifest.json'))['start_snapshot']
    prefix=hashlib.sha256(_canonical_rows(view['rows']).encode()).hexdigest()
    with _historical_policy_replay(run):
        selection,verified=_seed_and_repair(run,dict(snapshot=snapshot),
            dict(tree,adaptive_scout=dict(checked_prefix_sha256=prefix)),view['rows'],refs,checked,confirmed_prefix_only=True)
        parents={(row['alpha_id'],row['expression_hash']):{k:v for k,v in row.items() if k!='benchmark_label'}
                 for row in selection['seed_rows'] if row['benchmark_label']=='repairable_signal'}
        for key,parent in parents.items():
            siblings=[a for a in receipt['attempts'] if tuple(_root_parent_key(a))==key]
            _frontier_state(run,parent,siblings)
        pending=[]
        for a in receipt['attempts']:
            if a.get('phase') not in ('ready','waiting'):continue
            if tuple(_root_parent_key(a)) not in parents:raise ValueError('unresolved Repair parent outside verified seeds')
            try:variant,proof=_accepted_arm(run,a)
            except (ValueError,OSError,KeyError,TypeError):continue
            if any(row['expression_hash']==variant['expression_hash'] for row in checked):
                raise ValueError('pending Repair already has measured publication')
            pending.append((a,variant,proof))
    return receipt,pending


def pending_repair_references(root,task,run,bundle,scope):
    from wqb.research_campaign import _same_campaign
    if task['status'] not in ('failed','stalled','stopped') or not _same_campaign(scope,bundle['inputs']['scope']):return []
    _,pending=_verified_receipt(task,run,bundle)
    return [dict(task_id=task['task_id'],run_id=run.name,preparation_sha256=bundle['receipt_sha256'],
                 expression_hash=v['expression_hash'],source_kind='pending_repair') for _,v,_ in pending]


def verify_pending_repair_batch(root,reference,scope):
    from wqb.research_tasks import read_task,canonical_runs_root
    from wqb.probe_runtime import _authority
    from wqb.research_campaign import _same_campaign
    if (set(reference)!={'task_id','run_id','preparation_sha256','expression_hash','source_kind'}
            or reference['source_kind']!='pending_repair' or any(not isinstance(v,str) or not v for v in reference.values())):
        raise ValueError('invalid pending Repair reference')
    task=read_task(canonical_runs_root(root),reference['task_id'])
    owner=_safe(Path(task['runs_root']));run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('pending Repair outside original owner')
    bundle=_authority(run,readonly=True)
    if bundle['receipt_sha256']!=reference['preparation_sha256'] or not _same_campaign(scope,bundle['inputs']['scope']):
        raise ValueError('pending Repair original scope/preparation changed')
    receipt,pending=_verified_receipt(task,run,bundle)
    items=[(a,v,p) for a,v,p in pending if v['expression_hash']==reference['expression_hash']]
    if len(items)!=1:raise ValueError('pending Repair source missing or ambiguous')
    attempt,variant,proof=items[0];identity=variant['expression_hash'];period=bundle['inputs']['period']
    if variant['test_period']!=period or variant['measurement_scope']!={k:scope[k] for k in ('region','universe','delay')}:
        raise ValueError('pending Repair measurement context changed')
    candidate=dict(simulation_identity=identity,expression=variant['expression'],settings=variant['settings'],
        scope=bundle['inputs']['scope'],compiler_receipt=dict(binding=variant['binding']))
    return dict(source_reference=reference,original_scope=bundle['inputs']['scope'],phase='repair',
        claim=dict(preparation_sha256=bundle['receipt_sha256'],offset=receipt['attempts'].index(attempt),
            candidates=[identity],original_submission=proof,plan_digest=attempt['plan']['evidence_digest']),
        plan=attempt['plan'],candidates=[candidate],known_rows=[],pending_identities=[identity],
        period=period,original_location=proof['progress_url'],variant=variant,
        read_only=True,dispatch_authority=False)
