"""Model-free prepared state for the normal two-phase research group.

A probe phase is not an economic tree. The initial manifest is immutable and
binds only the source preparation receipt and original research policy.
"""
from copy import deepcopy
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from wqb.benchmark_rules import (START_SNAPSHOT_VERSION, benchmark_rule_to_dict,
                                 benchmark_rulebook_digest, default_benchmark_rules)
from wqb.generator import build_settings
from wqb.group_preparation import TREE_COMPARISON_POLICY
from wqb.preplanned_start import _parameters
from wqb.probe_resource_preparation import verify_probe_preparation
from wqb.research_group import create_group, read_group, _read, _write, _digest
from wqb.semantic_compilation import _safe
from wqb.workflow_state import create_initial_state, write_run_state


def _prepared_settings_match(bundle,config):
    from wqb.research_campaign import _stage_settings_compatible
    measured=bundle['inputs']['settings'];current=build_settings(config)
    ref=(bundle.get('campaign_source') or bundle.get('campaign_reverse_source') or {}).get('source_reference',{})
    return (_stage_settings_compatible(measured,current) if 'source_kind' in ref else measured==current)


def _check_bundles(bundles, config, *, root=None):
    scope, period, policy = _parameters(config)
    cap = config.get('task_simulation_cap')
    if (config.get('deterministic_probe') is not True or config.get('incremental_scout') is not True
            or config.get('scout_launch') is not True or type(cap) is not int
            or not isinstance(bundles, list) or len(bundles) != policy['parallel_workflows']):
        raise ValueError('probe needs an ordinary incremental Start with exact lane count and cap')
    identities = set()
    requested = 0
    for bundle in bundles:
        verify_probe_preparation(bundle,root=root)
        inputs = bundle['inputs']
        if (inputs['scope'] != scope or inputs['period'] != period
                or not _prepared_settings_match(bundle,config)):
            raise ValueError('probe resource and simulation settings differ from Start')
        if not bundle.get('campaign_source'):requested += inputs['limit']
        for candidate in bundle['plan']['candidates']:
            identity = candidate['simulation_identity']
            if identity in identities:
                raise ValueError('duplicate candidate across probe lanes')
            identities.add(identity)
    if requested + 2 * len(bundles) > cap:
        raise ValueError('probe plan must retain theory budget for every lane')
    return scope, period, policy


def _manifest(paths,run,bundle,selected_option,config,scope,period,policy,now):
    rules = default_benchmark_rules()
    from wqb.preplanned_start import _repair_policy
    repair=_repair_policy(bundle['inputs']['resources'],config.get('repair_search_policy'),diagnostic_catalog=config.get('repair_diagnostic_catalog'))
    frozen_policy=dict(config.get('research_policy',{}), **policy,
                       paired_scout=True, exploration_scout=True,
                       exploration_policy_version=1, preplanned_tree_version=1,
                       deterministic_repair=True, seed_selection_limit=8, live_mcp_version=1)
    snapshot=dict(artifact_binding_version=START_SNAPSHOT_VERSION,
        selected_option=deepcopy(selected_option), selected_scope=deepcopy(scope),
        measurement_period=deepcopy(period), research_policy=frozen_policy,
        tree_comparison_policy=deepcopy(TREE_COMPARISON_POLICY),repair_search_policy=repair,
        probe_preparation_sha256=bundle['receipt_sha256'],
        benchmark_rulebook=dict(path='script/default-benchmark-rules-v1',
            sha256=benchmark_rulebook_digest(rules), rules=[benchmark_rule_to_dict(r) for r in rules]))
    from wqb.campaign_pending_read import read_start_capture
    capture=read_start_capture(paths.run_root,scope)
    if capture is not None:
        # Independent group initialization binds this historical read receipt
        # without changing the current lane's probe plan or simulation budget.
        snapshot['campaign_reconciliation']=capture['reference']
    return dict(run_id=run.name, knowledge_root=str(Path(paths.knowledge_root).resolve()),
        selected_option_id=selected_option['option_id'], selected_scope=scope,
        objective=selected_option.get('title',selected_option['option_id']),
        created_at=now,start_snapshot=snapshot)


def prepare_probe_group(paths,bundles,selected_option,authority,config):
    """Create a paused group only after all probe receipts are verified.

    No model, simulation, runtime authority, or live worker is started here.
    """
    from wqb.option_cards import option_card_from_row
    option_card_from_row(selected_option)
    scope,period,policy=_check_bundles(bundles,config,root=paths.run_root)
    plans=[dict(run_id='lane-'+uuid4().hex,plan_digest=b['receipt_sha256'],
                minimum_attempts=(0 if b.get('campaign_source') else len(b['plan']['candidates']))+2) for b in bundles]
    # Recovery after a local group creation is only allowed for the exact
    # existing paused group. Never allocate a replacement research group.
    groups=Path(paths.run_root)/'research_groups'
    existing=[p for p in groups.iterdir() if p.is_dir()] if groups.exists() else []
    if existing:
        if len(existing)!=1:
            raise ValueError('probe Start owns more than one group')
        group=read_group(existing[0])
        if (group['desired_state']!='paused' or group['authority']!=authority
                or group.get('task_simulation_cap')!=config['task_simulation_cap']
                or group.get('scout_fork_limit')!=policy['plan_depth']
                or group.get('scout_launch') is not True
                or [lane['plan_digest'] for lane in group['lanes']]!=[b['receipt_sha256'] for b in bundles]
                or [lane.get('minimum_attempts') for lane in group['lanes']]!=[(0 if b.get('campaign_source') else len(b['plan']['candidates']))+2 for b in bundles]):
            raise ValueError('existing probe group differs from original Start')
    else:
        group=create_group(paths.run_root,plans,authority,task_simulation_cap=config['task_simulation_cap'],
                           scout_fork_limit=policy['plan_depth'],scout_launch=True)
    now=group['created_at']
    for lane,bundle in zip(group['lanes'],bundles):
        run=Path(paths.run_root)/lane['run_id']
        manifest=_manifest(paths,run,bundle,selected_option,config,scope,period,policy,now)
        for relative,value in (('runtime/probe_preparation.json',bundle),('run_manifest.json',manifest)):
            path=_safe(run,relative)
            if path.exists():
                if _read(path,max_bytes=16_000_000)!=value:
                    raise ValueError('existing probe preparation changed')
            else:
                _write(path,value)
        if (run/'run_state.json').exists():
            from wqb.research_group import discover_group_lane
            discovery=discover_group_lane(paths.run_root,run)
            if discovery.diagnostics or discovery.state.current_stage!='objective_selected':
                raise ValueError('existing probe Start no longer awaiting launch')
            continue
        state=create_initial_state(run.name,run,manifest['objective'],now)
        stages=dict(state.stages)
        stages['objective_selected']=replace(stages['objective_selected'],status='completed',
                                              started_at=now,completed_at=now)
        write_run_state(run/'run_state.json',replace(state,stages=stages,current_stage='objective_selected',
                        last_completed_stage='objective_selected',next_action='workflow-continue'))
    return dict(group=group,preparation_status='completed')


def verify_prepared_probe_lane(paths,run,manifest,group,config,*,readonly=False):
    """Read-only proof of a prepared descriptive lane (before or after Start)."""
    from wqb.probe_runtime import verify_probe_binding
    bundle=_read(_safe(run,'runtime/probe_preparation.json'),max_bytes=16_000_000)
    verify_probe_binding(run,bundle,manifest,group,config)
    marker=_safe(run,'runtime/group_initialization.json')
    if marker.exists() and _read(marker)!=dict(group_id=group['group_id'],
            manifest_sha256=group['manifest_sha256'],start_manifest_sha256=_digest(manifest)):
        raise ValueError('probe initialized manifest changed')
    if readonly and marker.exists():
        from wqb.probe_resource_preparation import verify_frozen_probe_preparation
        return verify_frozen_probe_preparation(bundle,manifest['start_snapshot']['probe_preparation_sha256'])
    verify_probe_preparation(bundle,root=run.parent)
    scope,period,policy=_parameters(config)
    expected=_manifest(paths,run,bundle,manifest['start_snapshot']['selected_option'],config,
                       scope,period,policy,manifest['created_at'])
    if expected!=manifest or not _prepared_settings_match(bundle,config):
        raise ValueError('probe initial manifest differs from frozen preparation')
    return bundle


class _ProbeReadPacer:
    """Conservative local pacing of all actual Start reads; not a claimed platform limit.

    A single instance spans reconciliation, foreground and background resource
    clients for the owned Start. Cache hits do not invoke it. No extra requests
    or retries are authorized; a server 429 remains a real stop.
    """
    def __init__(self, check_cancelled):
        self.check_cancelled = check_cancelled
        self.next_read = None

    def __call__(self):
        self.check_cancelled()
        while self.next_read is not None:
            delay = self.next_read - time.monotonic()
            if delay <= 0:
                break
            time.sleep(min(delay, .25))
            self.check_cancelled()
        self.next_read = time.monotonic() + 5.0


def prepare_probe_start(paths,selected_option,authority,config,*,check_cancelled):
    """Ordinary preparation entry, durable read-only metadata and group receipt."""
    from wqb.client import WQBClient
    from wqb.cli import run_root_expression_hashes
    from wqb.live_research_resources import LiveResearchResources,live_mode
    from wqb.llm_executor import assert_autonomous_research,require_adapter
    from wqb.lockfile import json_lock_transition_guard
    from wqb.probe_resource_preparation import collect_probe_preparation
    from wqb.research_tasks import canonical_runs_root
    scope,period,policy=_parameters(config)
    assert_autonomous_research(config)
    require_adapter(config)
    owner=config.get('retrieval_owner',{})
    root=Path(paths.run_root).absolute()
    if (not live_mode(config) or config.get('pause_after_seal') is not True
            or config.get('scout_launch') is not True or not authority.get('enable_live_api')
            or owner.get('runs_root')!=str(root) or not owner.get('request_id')
            or not callable(check_cancelled)
            or config.get('research_policy',{}).get('retrieval_design_version')!=1
            or config.get('research_policy',{}).get('preplanned_tree_version')!=1):
        raise ValueError('probe Start requires live ordinary owned preparation')
    lanes=policy['parallel_workflows']
    cap=config.get('task_simulation_cap')
    if type(cap) is not int or cap<3*lanes:
        raise ValueError('probe Start requires a separate descriptive allowance plus theory reserve')
    # Bounded batch, with the remaining original budget available either to
    # economic Scout/Repair or another fresh probe batch.
    allowance=min(48,cap//(2*lanes),cap//lanes-2)
    identity=dict(owner=owner,option=selected_option,authority=authority,config=config,allowance=allowance)
    directory=_safe(root,'start_preflight/probe')
    directory.mkdir(parents=True,exist_ok=True)
    with json_lock_transition_guard(directory/'prepare',5,.05,'probe preparation busy'):
        check_cancelled()
        marker=_safe(directory,'identity.json')
        if marker.exists():
            if _read(marker)!=identity:raise ValueError('probe Start input changed')
        else:
            _write(marker,identity)
        canonical=canonical_runs_root(root)
        exclusions=run_root_expression_hashes(canonical)
        reservations=canonical/'research_groups'/'simulation_reservations.json'
        if reservations.exists():
            exclusions.update(_read(reservations))
        from wqb.scout_experience import read_skill_allocation
        profile=read_skill_allocation(paths.knowledge_root,scope,build_settings(config),period)
        exposure={row[0]:row[1] for row in profile.get('probe_stats',{}).get('fields',[])}
        # Rotate between independent ordinary tasks and lanes deterministically.
        cursor=int(_digest(owner)[:8],16)
        from wqb.research_campaign import (project_probe_campaign,campaign_probe_backlog,
            collect_campaign_source_preparation,campaign_source_bundle,campaign_reverse_bundle)
        campaign=project_probe_campaign(canonical,scope,build_settings(config),period,include_stage_hints=True)
        backlog=campaign_probe_backlog(canonical,campaign)
        from wqb.campaign_pending_read import (read_start_capture,select_pending_reference,
            capture_pending_read,respect_capture_cooldown)
        capture=read_start_capture(root,scope)
        reconciliation_client=None
        pace_read=_ProbeReadPacer(check_cancelled)
        if capture is None:
            ref=select_pending_reference(canonical,backlog['read_only_pending'],
                campaign.get('reconciliation_attempts',[]),scope,build_settings(config),period)
            if ref is not None:
                reconciliation_client=WQBClient(timeout_seconds=12,max_retries=0,metrics_run_dir=directory,before_read=pace_read)
                capture_pending_read(root,scope,ref,reconciliation_client,check_cancelled=check_cancelled)
                capture=read_start_capture(root,scope)
        if capture is not None:
            respect_capture_cooldown(capture,check_cancelled)
        available=[x for x in backlog['source_candidates']
                   if x['next_stage'] in ('repair_candidate','scout_candidate','reverse_confirmation')
                   and x.get('defer_repeated_family') is not True
                   and x.get('reverse_target_identity') not in exclusions]
        selected=set();attempted_refs=set()
        bundles=[];scope_client=None;scope_cache=None
        for index in range(lanes):
            check_cancelled()
            receipt=_safe(directory,f'lane-{index}.json')
            if receipt.exists():
                bundle=verify_probe_preparation(_read(receipt,max_bytes=16_000_000),root=canonical)
            else:
                client=(reconciliation_client if index==0 and reconciliation_client is not None else
                        WQBClient(timeout_seconds=12,max_retries=0,metrics_run_dir=directory,before_read=pace_read))
                scope_client=client
                bundle=None
                attempted=0;spent_requests=0
                for source in available:
                    ref=source['source_reference']
                    if (ref['expression_hash'] in selected or ref['expression_hash'] in attempted_refs
                            or source.get('reverse_target_identity') in exclusions):continue
                    if attempted>=2 or spent_requests>=16:break
                    attempted+=1
                    attempted_refs.add(ref['expression_hash'])
                    reader=LiveResearchResources(client,scope,check_cancelled=check_cancelled,max_requests=min(12,16-spent_requests))
                    try:
                        prepared=collect_campaign_source_preparation(canonical,reader,ref,scope,source['source_settings'],period,
                            settings_choices='repair_diagnostic_catalog' in config,
                            correlation_review_enabled=config.get('research_policy',{}).get('scout_correlation_feedback') is True)
                        if source['next_stage']=='reverse_confirmation':
                            proposed=campaign_reverse_bundle(canonical,prepared)
                            if proposed['plan']['candidates'][0]['simulation_identity'] in exclusions:
                                continue
                            bundle=proposed
                        else:
                            bundle=campaign_source_bundle(canonical,prepared)
                    except ValueError:
                        # Current rebind failed; never guess missing fields or replay the historical parent.
                        continue
                    finally:
                        spent_requests+=reader.requests
                    break
                if bundle is None:
                    reader=LiveResearchResources(client,scope,check_cancelled=check_cancelled,max_requests=24-spent_requests)
                    bundle=collect_probe_preparation(reader,scope,build_settings(config),period=period,
                        limit=allowance,cursor=cursor+index,excluded=exclusions,exposure=exposure,settings_choices='repair_diagnostic_catalog' in config)
                scope_cache=reader.cache
                check_cancelled()
                _write(receipt,bundle)
            bundles.append(bundle)
            carried=bundle.get('campaign_source') or bundle.get('campaign_reverse_source')
            if carried:selected.add(carried['source_reference']['expression_hash'])
            exclusions.update(c['simulation_identity'] for c in bundle['plan']['candidates'])
        check_cancelled()
        from wqb.scoped_resource_index import advance_start_scope_index
        matrix_response=next((response for bundle in reversed(bundles)
                              for response in bundle['inputs'].get('responses',[])
                              if response.get('tool')=='get_platform_setting_options'),None)
        advance_start_scope_index(directory,paths.knowledge_root,scope,
            lambda:scope_client if scope_client is not None else WQBClient(timeout_seconds=12,max_retries=0,metrics_run_dir=directory,before_read=pace_read),
            check_cancelled=check_cancelled,owned_cache=scope_cache,matrix_response=matrix_response)
        check_cancelled()
        prepared=prepare_probe_group(paths,bundles,selected_option,authority,config)
        # The outer Console Start commit checks Stop/revision and accepts only
        # its own newly prepared lane; the original source-intent callback
        # deliberately precedes creation of any discoverable run_state.
        return dict(status='completed',reason='',missing_facts=[],warnings=[],
                    requested_lanes=lanes,prepared_lanes=lanes,group=prepared['group'])


def verified_probe_initials(root):
    """Positive no-dispatch origin: reconstruct every original probe receipt.

    This returns only actual source-plan paths, never fabricated checkpoint
    inputs or simulated LLM usage. Unexpected/invalid provenance fails closed.
    """
    from types import SimpleNamespace
    from wqb.console_start import read_start_request
    start=read_start_request(root)
    config=start.get('preplanned_config',{})
    if config.get('deterministic_probe') is not True:
        return []
    group=read_group(Path(start['group_dir']))
    if Path(group['group_dir']).parent.parent!=Path(root).absolute():
        raise ValueError('probe origins belong to another task')
    origins=[]
    for lane in group['lanes']:
        run=Path(root)/lane['run_id']
        manifest=_read(_safe(run,'run_manifest.json'))
        paths=SimpleNamespace(run_root=Path(root),knowledge_root=Path(manifest['knowledge_root']))
        bundle=verify_prepared_probe_lane(paths,run,manifest,group,config,readonly=True)
        if bundle.get('model_dispatch')!='not_requested':
            raise ValueError('probe initial planning was not model-free')
        origins.append(_safe(run,'runtime/probe_preparation.json'))
    return origins


def schedule_probe_lane(knowledge,run,manifest,selected_option_id,selected_scope):
    """Normal schedule evidence for an actual probe plan, not an LLM hypothesis."""
    from types import SimpleNamespace
    from wqb.console_start import read_start_request
    from wqb.research_group import group_for_run
    from wqb.benchmark_rules import load_run_benchmark_rules
    run=Path(run).absolute()
    group=group_for_run(run)
    config=read_start_request(run.parent).get('preplanned_config',{})
    if (group is None or selected_option_id!=manifest['selected_option_id']
            or selected_scope!=manifest['selected_scope']):
        raise ValueError('probe schedule differs from the owning Start')
    paths=SimpleNamespace(run_root=run.parent,knowledge_root=Path(knowledge))
    bundle=verify_prepared_probe_lane(paths,run,manifest,group,config)
    scope=manifest['selected_scope']
    rules=load_run_benchmark_rules(run)
    path=_safe(run,'stages/schedule/research_schedule.json')
    result=dict(stage='schedule',origin='deterministic_probe',hypothesis_status='not_proposed',
        selected_option_id=selected_option_id,selected_option=manifest['start_snapshot']['selected_option'],
        scope=scope,region=scope['region'],delay=scope['delay'],universe=scope['universe'],
        selected_data=bundle['inputs']['resources']['field_rows'],template_matches=[],
        probe_preparation_sha256=bundle['receipt_sha256'],probe_candidate_count=len(bundle['plan']['candidates']),
        benchmark_rule_ids=[r.rule_id for r in rules],schedule_path=str(path))
    if path.exists():
        if _read(path,max_bytes=16_000_000)!=result:
            raise ValueError('probe schedule evidence changed')
    else:
        _write(path,result)
    return dict(result,evidence_paths=[str(path)])


def project_probe_rows(run,manifest):
    """Read-only Console projection of actual prepared/checked probe evidence."""
    from types import SimpleNamespace
    from wqb.console_start import read_start_request
    from wqb.research_group import group_for_run
    from wqb.probe_runtime import _batch_location,_checked_batch_observations,_checked_rejection,_read_child,_child_path
    from wqb.probe_plan import select_probe_anchor,unscorable_probe_reason
    from wqb.simulation_request_policy import CONSERVATIVE_BATCH_CEILING
    from wqb.scout_rounds import _history
    run=Path(run).absolute()
    config=read_start_request(run.parent).get('preplanned_config',{})
    group=group_for_run(run)
    paths=SimpleNamespace(run_root=run.parent,knowledge_root=Path(manifest['knowledge_root']))
    bundle=verify_prepared_probe_lane(paths,run,manifest,group,config,readonly=True)
    plan=bundle['plan']
    if bundle.get('campaign_source'):
        from wqb.research_campaign import campaign_parent_proof
        proof=campaign_parent_proof(run,bundle,allow_partial=True)
        source=bundle['campaign_source']['source_reference']
        c=plan['candidates'][0]
        rows=[dict(expression_hash=c['simulation_identity'],expression=c['expression'],settings=c['settings'],
                   layer=0,hypothesis=c.get('lineage',{}).get('hypothesis'),reason='Historical measured parent; no new simulation',
                   state='CHECKED' if proof['rows'] else 'PLANNED',campaign_source_reference=source)]
        if proof['rows']:rows[0].update(proof['rows'][0])
        index=1
        while _safe(run,f'scout_rounds/round-{index}/checked.json').is_file():index+=1
        if index>1:
            from wqb.scout_rounds import _history
            rows.extend(dict(row,state='CHECKED',layer=None,reason='Measured economic Scout') for row in _history(run,index,readonly=True)['rows'] if row['expression_hash']!=source['expression_hash'])
        return rows
    rows=[];checked=[];rejected=[];unscorable=[]
    for offset in range(0,len(plan['candidates']),CONSERVATIVE_BATCH_CEILING):
        batch=plan['candidates'][offset:offset+CONSERVATIVE_BATCH_CEILING]
        workdir=_safe(run,f'probe_runtime/batch-{offset}')
        seal=_safe(workdir,'execution.json')
        claim=dict(preparation_sha256=bundle['receipt_sha256'],offset=offset,
                   candidates=[c['simulation_identity'] for c in batch])
        status='PLANNED'
        measured={}
        if seal.exists():
            if _read(seal)!=claim:raise ValueError('probe Console execution seal changed')
            status='UNRESOLVED' if _safe(workdir,'unresolved.json').exists() else 'RUNNING'
            if _safe(workdir,'technical_rejection.json').exists():
                rejected.extend(_checked_rejection(run,workdir,claim,batch))
                status='TECHNICAL_REJECTED'
            elif _safe(workdir,'checked.json').exists():
                items,bad=_checked_batch_observations(workdir,claim,_batch_location(run,batch),batch=batch,plan=plan,run=run)
                checked.extend(items);unscorable.extend(bad)
                measured={r['expression_hash']:dict(r,state='CHECKED') for r in items}
                measured.update({r['expression_hash']:dict(r,state='UNSCORABLE') for r in bad})
            elif any(_child_path(workdir,c['simulation_identity']).is_file() for c in batch):
                location=_batch_location(run,batch)
                for c in batch:
                    receipt=_read_child(workdir,claim,location,c,plan,plan['measurement_period'],run)
                    if receipt is None:continue
                    row=receipt['row']
                    bad=unscorable_probe_reason(row) is not None
                    (unscorable if bad else checked).append(row)
                    measured[row['expression_hash']]=dict(row,state='UNSCORABLE' if bad else 'CHECKED')

        for c in batch:
            base=dict(expression_hash=c['simulation_identity'],expression=c['expression'],
                      settings=c['settings'],layer=0,hypothesis=None,reason='Descriptive data probe',
                      state=status)
            if c['simulation_identity'] in measured:
                base.update(measured[c['simulation_identity']])
            rows.append(base)
    select_probe_anchor(plan,checked,plan['measurement_period'],run_dir=run,technical_rejections=rejected,unscorable=unscorable)
    from wqb.probe_runtime import _read_plan_measurements,_reverse_bundle
    root=_safe(run,'probe_runtime')
    if _safe(root,'reverse/plan.json').is_file():
        base=_read_plan_measurements(run,bundle,root,allow_partial=False)
        reverse=_reverse_bundle(run,bundle,base,readonly=True)
        rproof=_read_plan_measurements(run,reverse,_safe(root,'reverse'),allow_partial=True)
        measured={r['expression_hash']:dict(r,state='CHECKED') for r in rproof['rows']}
        measured.update({r['expression_hash']:dict(r,state='UNSCORABLE') for r in rproof.get('unscorable',[])})
        pending={identity:('PLANNED' if batch['status']=='not_started' else 'UNRESOLVED')
                 for batch in rproof.get('incomplete_batches',[]) for identity in batch['identities']}
        for c in reverse['plan']['candidates']:
            identity=c['simulation_identity']
            state='TECHNICAL_REJECTED' if identity in rproof.get('technical_rejections',[]) else pending.get(identity,'PLANNED')
            row=dict(expression_hash=identity,expression=c['expression'],settings=c['settings'],layer=0,
                     hypothesis=None,reason='Sign confirmation probe',state=state)
            row.update(measured.get(identity,{}))
            rows.append(row)
    # Display only verified measured economic children. Pending model/POST
    # evidence is represented by ordinary driver status, not a guessed node.
    index=1
    while _safe(run,f'scout_rounds/round-{index}/checked.json').is_file():
        index+=1
    if index>1:
        history=_history(run,index,readonly=True)
        known={r['expression_hash'] for r in rows}
        for row in history['rows']:
            if row['expression_hash'] not in known:
                rows.append(dict(row,state='CHECKED',layer=None,reason='Measured economic Scout'))
    return rows
