"""Durable scoped evidence projection over existing task and lane receipts.

No new database, dispatch permission, submitted-pool assertion, or task revival.
A Region/Delay campaign contains distinct execution settings and periods;
comparability is narrower than membership in the campaign.
"""
from pathlib import Path
from collections import OrderedDict
from copy import deepcopy

# Process-local, bounded cache of independently reconstructed original proofs.
# Every hit still revalidates the exact source files, ledger and terminal owner.
_STAGE_SOURCE_PROOFS=OrderedDict()

from wqb.research_tasks import canonical_runs_root, list_tasks, _safe


def _same_campaign(scope, other):
    return (isinstance(other,dict) and type(other.get('delay')) is int
            and other.get('region')==scope['region'] and other['delay']==scope['delay'])


def _nominal_pairs(resources):
    from wqb.data_preparation import measurement_semantics
    return {(field.get('dataset_id'),field.get('field_id',field.get('id')))
            for field in resources.get('field_rows',[]) if not field.get('description_truncated')
            and measurement_semantics(field.get('description',field.get('field_description')))=='nominal'}


def _stage_settings_compatible(measured, current):
    """Only measured variations of trading controls, never a guessed setting."""
    return (isinstance(measured,dict) and set(measured)==set(current)
            and all(measured[k]==current[k] for k in measured
                    if k not in ('decay','truncation','neutralization')))


def _publication_stage_hints(run,task_id,original,proof,scope,settings,period):
    """Cheap untrusted hints; the selected original child must be fully proved.

    No current resource/eligibility or execution authority. A corrupt or copied
    publication can at most put a hint on the bounded candidate shortlist.
    """
    import json
    from wqb.probe_plan import _digest
    from wqb.stage_outcomes import validate_checked_rows
    from wqb.cli import simulation_identity_hash
    inputs=original['inputs']
    compare=lambda value:{k:v for k,v in value.items() if k!='as_of'}
    if compare(inputs['scope'])!=compare(scope) or inputs['period']!=period:
        return []
    path=_safe(run/'all_alphas.jsonl')
    if not path.is_file():return []
    if path.stat().st_size>32_000_000:raise ValueError('stage hint publication exceeds bound')
    lines=path.read_bytes().decode('utf-8-sig').splitlines()
    if len(lines)>10000:raise ValueError('stage hint row bound')
    rows=[json.loads(line) for line in lines if line.strip()]
    historical={row['expression_hash'] for row in proof['rows']}
    target={k:scope[k] for k in ('region','delay','universe')}
    result=[];seen=set()
    for row in rows:
        if not isinstance(row,dict) or row.get('expression_hash') in historical or row.get('campaign_source_reference'):
            continue
        if (not validate_checked_rows([row]) or row.get('expression_hash') in seen
                or row.get('measurement_scope')!=target or row.get('test_period')!=period
                or row.get('measurement_period',period)!=period
                or not _stage_settings_compatible(row.get('settings'),settings)
                or not isinstance(row.get('metrics'),dict)
                or not isinstance(row.get('expression'),str)
                or simulation_identity_hash(row['expression'],row['settings'])!=row['expression_hash']):
            continue
        import math
        if any(type(row['metrics'].get(k)) not in (int,float) or not math.isfinite(row['metrics'][k])
               for k in ('sharpe','fitness','returns','turnover')):continue
        if row.get('scope') is not None and compare(row['scope'])!=compare(scope):continue
        kind='repair' if row.get('parent_alpha_id') and row.get('repair_action') else 'scout'
        seen.add(row['expression_hash'])
        result.append(dict(task_id=task_id,run_id=run.name,row=row,kind=kind,
            comparable=row['settings']==settings,requires_source_verification=True,
            requires_resource_revalidation=True,dispatch_authority=False,submission_qualified=False,
            source_reference=dict(task_id=task_id,run_id=run.name,preparation_sha256=proof['preparation_sha256'],
                source_kind=kind,expression_hash=row['expression_hash'],alpha_id=row['alpha_id'],row_sha256=_digest(row))))
    return result


def project_probe_campaign(root, scope, settings, period, *, include_stage_measurements=False,include_stage_hints=False):
    from wqb.research_group import read_group
    from wqb.research_tasks import TERMINAL
    from wqb.probe_runtime import read_measured_probe, _authority
    from wqb.probe_plan import _digest
    if (not isinstance(scope,dict) or not isinstance(scope.get('region'),str)
            or not scope['region'] or type(scope.get('delay')) is not int
            or not isinstance(settings,dict) or not isinstance(period,dict)):
        raise ValueError('campaign requires explicit scoped comparison settings and period')
    root=canonical_runs_root(root)
    result=dict(region=scope['region'],delay=scope['delay'],dispatch_authority=False,
                attempts=[],observations=[],pending=[],unscorable=[],technical_rejections=[],quarantined=[],carried_sources=[],
                stage_observations=[],stage_hints=[],stage_quarantined=[],reconciliation_attempts=[])
    recovered_keys=set();capture_owners=set()
    for task in list_tasks(root):
        selection=task.get('selection',{})
        if not _same_campaign(scope,selection.get('scope')):continue
        task_id=task['task_id']
        attempt=dict(task_id=task_id,status=task['status'],lanes=[])
        result['attempts'].append(attempt)
        if not task.get('group_dir'):continue
        try:
            owner=_safe(Path(task['runs_root']))
            groupdir=_safe(Path(task['group_dir']))
            if owner.name!='runs' or owner.parent.parent!=root/'research_tasks' or groupdir.parent.parent!=owner:
                raise ValueError('campaign task group is outside registered owner')
            group=read_group(groupdir)
            if Path(group['group_dir'])!=groupdir:raise ValueError('campaign group identity changed')
        except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError) as error:
            result['quarantined'].append(dict(task_id=task_id,error_type=type(error).__name__))
            continue
        for lane in group['lanes']:
            run_id=lane['run_id']
            ref=dict(task_id=task_id,run_id=run_id)
            try:
                run=_safe(owner/run_id)
                if run.parent!=owner:raise ValueError('campaign lane outside owner')
                if not _safe(run/'runtime/probe_preparation.json').is_file():continue
                original=_authority(run,readonly=True)
                if task['status'] in TERMINAL and task_id not in capture_owners and (run/'run_manifest.json').is_file():
                    try:
                        from wqb.campaign_pending_read import read_sealed_capture,read_reconciled_entries
                        from wqb.probe_plan import unscorable_probe_reason
                        capture=read_sealed_capture(run)
                        if capture is not None:
                            receipt=capture['result']
                            entries=read_reconciled_entries(root,capture,scope)
                            for entry in entries:
                                row=entry['row'];source=entry['source_reference']
                                key=(source['task_id'],source['run_id'],row['expression_hash'])
                                if key in recovered_keys:continue
                                recovered_keys.add(key)
                                same_scope={k:v for k,v in entry['original_scope'].items() if k!='as_of'}=={
                                    k:v for k,v in scope.items() if k!='as_of'}
                                observation=dict(task_id=source['task_id'],run_id=source['run_id'],
                                    preparation_sha256=source['preparation_sha256'],row=row,
                                    source_reference=source,known_nominal=False,
                                    comparable=same_scope and row['settings']==settings and row['test_period']==period,
                                    requires_resource_revalidation=True,
                                    **({'requires_source_verification':True} if source.get('source_kind')=='reconciled_repair'
                                       and same_scope and row['test_period']==period and _stage_settings_compatible(row['settings'],settings) else {}))
                                (result['unscorable'] if unscorable_probe_reason(row) is not None
                                    else result['observations']).append(observation)
                            result['reconciliation_attempts'].append(dict(capture_reference=capture['reference'],
                                source_reference=receipt['source_reference'],source_claim=receipt['source_claim'],
                                source_phase=receipt['source_phase'],status=receipt['status'],
                                recovered_identities=[r['expression_hash'] for r in receipt['rows']],
                                pending_identities=receipt['pending_identities']))
                            capture_owners.add(task_id)
                    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError) as error:
                        result['stage_quarantined'].append(dict(ref,error_type=type(error).__name__))
                proof=read_measured_probe(run,allow_partial=True)
                inputs=original['inputs']
                if (include_stage_hints and task['status'] in TERMINAL
                        and (run/'runtime/tree_execution.json').is_file()):
                    try:
                        result['stage_hints'].extend(_publication_stage_hints(run,task_id,original,proof,scope,settings,period))
                    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError) as error:
                        result['stage_quarantined'].append(dict(ref,error_type=type(error).__name__))
                if (include_stage_measurements and task['status'] in TERMINAL
                        and (run/'runtime/tree_execution.json').is_file()):
                    try:
                        extra=read_campaign_stage_measurements(run)
                        same_scope={k:v for k,v in inputs['scope'].items() if k!='as_of'}=={
                            k:v for k,v in scope.items() if k!='as_of'}
                        stage_rows=[]
                        for entry in extra:
                            row=entry['row']
                            stage_rows.append(dict(ref,**entry,
                                comparable=same_scope and row['settings']==settings and row['test_period']==period,
                                requires_resource_revalidation=True))
                        result['stage_observations'].extend(stage_rows)
                    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError) as error:
                        result['stage_quarantined'].append(dict(ref,error_type=type(error).__name__))
                if task['status'] in TERMINAL and (run/'stages/repair/repair_execution.json').is_file():
                    try:
                        from wqb.repair_campaign_pending import pending_repair_references
                        result['pending'].extend(dict(ref,preparation_sha256=original['receipt_sha256'],
                            status='accepted_unresolved',phase='repair',identities=[r['expression_hash']])
                            for r in pending_repair_references(root,task,run,original,scope))
                    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError) as error:
                        result['stage_quarantined'].append(dict(ref,error_type=type(error).__name__))
                if original.get('campaign_source'):
                    attempt['lanes'].append(dict(ref,status=proof['result']['status'],measured_count=0,evidence=proof['evidence']))
                    # A completed scientific attempt spends this continuation opportunity, not its parent backtest.
                    if (task['status'] in ('completed_no_candidate','failed','stalled','awaiting_submission','stopped') and proof.get('campaign_source_reference')
                            and (run/'scout_rounds/finish.json').is_file()):
                        result['carried_sources'].append(proof['campaign_source_reference'])
                        attempt['lanes'][-1]['carried_source_identity']=proof['campaign_source_reference']['expression_hash']
                    continue
                if (proof['preparation_sha256']!=original['receipt_sha256']
                        or not _same_campaign(scope,inputs['scope'])):
                    raise ValueError('historical campaign scope or receipt changed')
                # as_of is the resource observation timestamp, not a simulation
                # setting. Preserve it in the original proof and require new
                # resource binding before using it in a new execution context.
                target_scope={k:v for k,v in scope.items() if k!='as_of'}
                historical_scope={k:v for k,v in inputs['scope'].items() if k!='as_of'}
                comparable=(historical_scope==target_scope and inputs['settings']==settings and inputs['period']==period)
                ref=dict(ref,preparation_sha256=proof['preparation_sha256'],comparable=comparable,
                         requires_resource_revalidation=inputs['scope']!=scope)
                rows=proof['rows']+proof.get('unscorable',[])
                if any(row['scope']!=inputs['scope'] or row['settings']!=inputs['settings']
                       or (row.get('requested_period')!=inputs['period'] if row.get('status')=='UNSCORABLE'
                           else row['measurement_period']!=inputs['period'] or row['test_period']!=inputs['period'])
                       for row in rows):
                    raise ValueError('campaign historical measurement context changed')
                attempt['lanes'].append(dict(ref,status=proof['result']['status'],
                    measured_count=len(proof['rows']),evidence=proof['evidence']))
                nominal=_nominal_pairs(inputs.get('resources',{}))
                nominal_ids={c['simulation_identity'] for c in original.get('plan',{}).get('candidates',[])+proof.get('reverse_plan',{}).get('candidates',[])
                             if any((f['dataset_id'],f['field_id']) in nominal for f in c['compiler_receipt'].get('used_fields',[]))}
                reverse_source=original.get('campaign_reverse_source')
                if reverse_source and task['status'] in TERMINAL:
                    target=original['plan']['candidates'][0]['simulation_identity']
                    if (any(r['expression_hash']==target for r in rows)
                            or target in proof.get('technical_rejections',[])
                            or any(target in batch['identities'] and batch['status']!='not_started'
                                   for batch in proof.get('incomplete_batches',[]))):
                        result['carried_sources'].append(reverse_source['source_reference'])
                result['observations'].extend(dict(ref,row=row,known_nominal=row['expression_hash'] in nominal_ids,
                    source_reference=dict(task_id=task_id,run_id=run_id,
                    preparation_sha256=proof['preparation_sha256'],expression_hash=row['expression_hash'],
                    alpha_id=row['alpha_id'],row_sha256=_digest(row))) for row in proof['rows'])
                result['unscorable'].extend(dict(ref,row=row) for row in proof.get('unscorable',[]))
                result['pending'].extend(dict(ref,**item) for item in proof.get('incomplete_batches',[]))
                result['technical_rejections'].extend(dict(ref,identity=identity)
                    for identity in proof.get('technical_rejections',[]))
            except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError,RecursionError) as error:
                result['quarantined'].append(dict(ref,error_type=type(error).__name__))
    # A recovered measurement belongs to the original charged identity.
    # Its old unresolved batch is still immutable, but the campaign projection
    # must not request the now-proven sibling again as unmeasured.
    result['pending']=[dict(item,identities=[identity for identity in item['identities']
        if (item['task_id'],item['run_id'],identity) not in recovered_keys])
        if item['status']=='accepted_unresolved' else item for item in result['pending']]
    result['pending']=[item for item in result['pending'] if item['identities']]
    return result


def read_campaign_stage_measurements(run):
    """Read measured Scout/Repair children under their original receipts.

    Rebuild the frozen Scout and terminal Repair publication, then require an
    accepted original ledger entry for each new identity. The carried probe
    parent and cached aliases are not new measurements. This reader grants no
    execution, qualification or current resource authority.
    """
    import hashlib
    from wqb.scout_rounds import _authority as scout_authority, _accepted_location
    from wqb.probe_runtime import read_measured_probe
    from wqb.research_tasks import TERMINAL
    from wqb.tree_runtime import verify_adaptive_import, _canonical_rows
    from wqb.execution_retirement import _seed_and_repair, _checked
    from wqb.research_group import _read
    from wqb.probe_plan import _digest
    run=_safe(Path(run).absolute())
    _,task,_,_=scout_authority(run,readonly=True)
    if task['status'] not in TERMINAL:
        raise ValueError('stage measurements require original terminal task')
    probe=read_measured_probe(run)
    tree,view=verify_adaptive_import(run,require_publication=False)
    if tree.get('origin')!='deterministic_probe':
        raise ValueError('stage measurements require authenticated probe origin')
    if _safe(run/'stages/repair/repair_execution.json').is_file():
        refs={}
        checked=_checked(run,refs)
        prefix=hashlib.sha256(_canonical_rows(view['rows']).encode()).hexdigest()
        snapshot=_read(_safe(run/'run_manifest.json'))['start_snapshot']
        partial=_read(_safe(run/'stages/repair/repair_execution.json'))['status']!='completed'
        if partial and (task['status'] not in ('failed','stalled','stopped') or
                _read(_safe(run/'runtime/group_worker.json')).get('status')!='exited'):
            raise ValueError('partial stage requires original terminal task with exited worker')
        # Every consumed plan, comparison and frontier is still replayed.
        # The frozen policy is invariant within this terminal historical read;
        # re-derive it on entry/exit rather than recursively replaying the same
        # historical Scout proof for every comparison.
        from wqb.repair_search import _historical_policy_replay
        with _historical_policy_replay(run):
            _,repair=_seed_and_repair(run,dict(snapshot=snapshot),
                dict(tree,adaptive_scout=dict(checked_prefix_sha256=prefix)),view['rows'],refs,checked,
                confirmed_prefix_only=partial)
    else:
        from wqb.pending_check_recovery import verify_adaptive_check_recovery
        verify_adaptive_check_recovery(run,view['rows'])
        repair=dict(attempts=[])
    identities={row['expression_hash'] for row in probe['rows']}
    alpha_ids={row['alpha_id'] for row in probe['rows']}
    result=[]
    # Scout's checked rows intentionally do not repeat the compiler binding.
    # Obtain each exact field triple from the already revalidated round record
    # (and diagnostic field bindings from its sealed original compiler output).
    from wqb.scout_rounds import _hypothesis_fork
    from wqb.scout_execution import _node
    from wqb.research_group import _digest as round_digest
    scout_lineage={}
    for number,expected_sha in enumerate(view['rounds'],1):
        directory=_safe(run/'scout_rounds'/f'round-{number}')
        round_record=_read(_safe(directory/'results.json'))
        if round_digest(round_record)!=expected_sha:
            raise ValueError('Scout stage round changed after original verification')
        claim=_read(_safe(directory/'claim.json'))
        package=_read(_safe(directory/'package.json'))
        for item in round_record.get('implementations',[round_record]):
            child=item['child'];row=child['row'];identity=row['expression_hash']
            if row.get('status')=='UNSCORABLE':continue
            node=_node(run,package,claim,directory=directory,identity=identity)
            lineage=dict(_hypothesis_fork(node,item['comparison'],number),
                         role='treatment',round_sha256=expected_sha)
            if identity in scout_lineage:
                raise ValueError('duplicate Scout stage source')
            scout_lineage[identity]=dict(row=row,fields=child['fields'],lineage=lineage)
        diagnostic=round_record.get('ablation')
        if diagnostic and diagnostic['source']=='fresh' and diagnostic['scorable']:
            row=diagnostic['row'];identity=row['expression_hash']
            if identity in scout_lineage:
                raise ValueError('duplicate Scout diagnostic stage source')
            binding=package['ablation']['compiler_receipt']['binding']
            fields=sorted({(v['dataset_id'],v['field_id'],v['field_type']) for v in binding['bindings'].values()})
            scout_lineage[identity]=dict(row=row,fields=[list(x) for x in fields],
                lineage=dict(role='ablation',round=number,round_sha256=expected_sha,
                    hypothesis_status='diagnostic_only',ablation=diagnostic['kind'],
                    parent_identity=claim['parent']['row']['expression_hash']))
    def add(kind,row,attempt=None):
        if row['expression_hash'] in identities or row['alpha_id'] in alpha_ids:
            raise ValueError('new stage measurement conflicts with original identity')
        location=_accepted_location(run,row['expression_hash'])
        identities.add(row['expression_hash']);alpha_ids.add(row['alpha_id'])
        if kind=='scout':
            fact=scout_lineage.get(row['expression_hash'])
            if fact is None or fact['row']!=row:
                raise ValueError('Scout stage measurement has no verified field lineage')
            fields,lineage=fact['fields'],fact['lineage']
        else:
            binding=row.get('binding',{})
            if binding.get('bound_expression')!=row['expression'] or not binding.get('bindings'):
                raise ValueError('Repair stage measurement lacks original compiler binding')
            fields=[list(x) for x in sorted({(v['dataset_id'],v['field_id'],v['field_type'])
                 for v in binding['bindings'].values()})]
            lineage=dict(role='repair',parent_identity=row['parent_expression_hash'],
                parent_alpha_id=row['parent_alpha_id'],repair_action=row.get('repair_action'),
                repair_plan_digest=attempt['plan']['evidence_digest'],
                hypothesis_status='preserved_parent_not_new_hypothesis')
        if (not fields or any(not isinstance(x,list) or len(x)!=3 or
                any(not isinstance(v,str) or not v for v in x) for x in fields)
                or len({tuple(x) for x in fields})!=len(fields)):
            raise ValueError('stage source exact typed field set invalid')
        result.append(dict(kind=kind,row=row,original_location=location,source_fields=fields,lineage=lineage,
            source_reference=dict(task_id=task['task_id'],run_id=run.name,
                preparation_sha256=probe['preparation_sha256'],
                source_kind=kind,expression_hash=row['expression_hash'],
                alpha_id=row['alpha_id'],row_sha256=_digest(row)),
            dispatch_authority=False,submission_qualified=False))
    for row in view['rows']:
        if row['expression_hash'] not in identities:
            add('scout',row)
    for attempt in repair['attempts']:
        if attempt.get('reused_existing_simulation'):continue
        for row in attempt.get('children',[]):
            add('repair',row,attempt)
    return result


def rebind_campaign_stage_measurement(run,reference,scope,settings,period,resources):
    """Rebind one fully proven historical child, preserving its measured settings.

    Original raw row and its digest are immutable. Current field/operator
    facts can authenticate an expression, not replace the realized settings,
    returns, or qualification of a historical observation.
    """
    from wqb.probe_runtime import _authority
    run=_safe(Path(run).absolute())
    original=_authority(run,readonly=True)['inputs']
    matches=[entry for entry in read_campaign_stage_measurements(run)
             if entry['source_reference']==reference]
    if len(matches)!=1:
        raise ValueError('historical stage measurement is missing or ambiguous')
    return _rebind_stage_entry(dict(matches[0],original_scope=original['scope']),scope,settings,period,resources)


def _rebind_stage_entry(entry,scope,settings,period,resources):
    from wqb.expression_tools import expression_ast,compile_expression
    from wqb.live_research_resources import verify_resources
    from wqb.cli import simulation_identity_hash
    from wqb.probe_plan import _digest
    reference=entry['source_reference'];row=entry['row']
    compare=lambda s:{k:v for k,v in s.items() if k!='as_of'}
    if (compare(entry['original_scope'])!=compare(scope) or resources.get('settings')!=settings):
        raise ValueError('historical stage rebind scope/settings differs')
    if (row['settings']!=settings or row['test_period']!=period
            or row.get('measurement_period',period)!=period
            or simulation_identity_hash(row['expression'],settings)!=reference['expression_hash']
            or row.get('measurement_scope')!={k:scope[k] for k in ('region','delay','universe')}
            or (row.get('scope') is not None and compare(row['scope'])!=compare(scope))):
        raise ValueError('historical stage measurement context changed')
    verify_resources(resources,scope)
    old_fields={tuple(x) for x in entry['source_fields']}
    compiled=compile_expression(expression_ast(row['expression'],resources),resources,scope)
    if (not compiled['valid'] or compiled['expression']!=row['expression']
            or {(v['dataset_id'],v['field_id'],v['field_type']) for v in compiled['binding']['bindings'].values()}!=old_fields):
        raise ValueError('historical stage expression cannot be rebound exactly')
    if {(d,f) for d,f,t in old_fields}&_nominal_pairs(resources):
        raise ValueError('historical stage uses known nominal identifiers')
    candidate=dict(expression=row['expression'],settings=row['settings'],scope=scope,
        simulation_identity=row['expression_hash'],compiler_receipt=compiled,
        feature_id=_digest(dict(origin='historical_stage',source_reference=reference,fields=entry['source_fields'])),
        recipe='historical_'+reference['source_kind'],probe_kind='historical_stage',
        lineage=entry['lineage'])
    return dict(entry,current_compiler_receipt=compiled,source_candidate=candidate)


def _stage_source_artifacts(run,entry):
    """Bound the immutable original selected child files, not other research lanes."""
    import hashlib,os
    from wqb.repair_runtime import _iteration_key
    unit=entry['lineage']
    relatives={'run_manifest.json','runtime/tree_execution.json','scout_rounds/finish.json','all_alphas.jsonl'}
    if entry['kind']=='scout':
        directory=_safe(run/'scout_rounds'/f"round-{unit['round']}")
    elif entry['kind']=='repair':
        digest=unit['repair_plan_digest']
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('invalid stage Repair plan digest')
        relatives.update({'stages/repair/repair_execution.json','stages/scout_seed/seed_selection.json',
            'runtime/repair_decisions/deterministic-'+digest+'.json',
            'runtime/repair_decisions/deterministic-'+digest+'.input.json'})
        directory=_safe(run/'stages/repair/parents'/(unit['parent_alpha_id']+'-'+unit['parent_identity'][:12])/'iterations'/_iteration_key(run,digest))
    else:raise ValueError('unknown stage source kind')
    if not directory.is_dir() or not directory.is_relative_to(run):
        raise ValueError('stage source artifact directory missing')
    count=0
    for parent,dirs,files in os.walk(directory,followlinks=False):
        base=_safe(Path(parent))
        if len(base.relative_to(directory).parts)>12:raise ValueError('stage source artifact depth')
        for name in dirs+files:
            count+=1
            if count>1024:raise ValueError('stage source artifact inventory bound')
            path=_safe(base/name)
            if name in files and path.suffix in ('.json','.jsonl'):
                relatives.add(path.relative_to(run).as_posix())
    records=[]
    for name in sorted(relatives):
        path=_safe(run/name)
        if not path.is_relative_to(run) or not path.is_file() or path.stat().st_size>32_000_000:
            raise ValueError('stage source artifact missing or oversized')
        records.append(dict(path=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    return records


def _read_stage_source(root,reference,*,stage_seal=None):
    if isinstance(reference,dict) and reference.get('source_kind') in ('reconciled_probe','reconciled_repair'):
        from wqb.campaign_pending_read import read_reconciled_source
        return read_reconciled_source(root,reference,stage_seal=stage_seal)
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.probe_runtime import _authority
    if (not isinstance(reference,dict) or set(reference)!={'task_id','run_id','preparation_sha256','expression_hash','alpha_id','row_sha256','source_kind'}
            or any(not isinstance(v,str) or not v for v in reference.values())
            or reference['source_kind'] not in ('scout','repair')):
        raise ValueError('invalid campaign stage source reference')
    task=read_task(canonical_runs_root(root),reference['task_id'])
    if task['status'] not in TERMINAL:raise ValueError('stage source is not terminal')
    owner=_safe(Path(task['runs_root']));run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('stage source lane outside owner')
    bundle=_authority(run,readonly=True)
    if bundle['receipt_sha256']!=reference['preparation_sha256']:
        raise ValueError('stage source preparation changed')
    from wqb.probe_plan import _digest
    cache_key=(str(run),_digest(reference))
    if stage_seal is None and cache_key in _STAGE_SOURCE_PROOFS:
        stage_seal=deepcopy(_STAGE_SOURCE_PROOFS[cache_key])
        _STAGE_SOURCE_PROOFS.move_to_end(cache_key)
    if stage_seal is None:
        entries=[entry for entry in read_campaign_stage_measurements(run) if entry['source_reference']==reference]
        if len(entries)!=1:raise ValueError('stage source is missing or ambiguous')
        entry=dict(entries[0],original_scope=bundle['inputs']['scope'])
        stage_seal=dict(entry=entry,artifacts=_stage_source_artifacts(run,entry))
        _STAGE_SOURCE_PROOFS[cache_key]=deepcopy(stage_seal)
        while len(_STAGE_SOURCE_PROOFS)>16:_STAGE_SOURCE_PROOFS.popitem(last=False)
    else:
        # The caller may use this shortcut only after the current independent
        # Start/group initialization seal has authenticated this exact receipt.
        from wqb.probe_plan import _digest
        from wqb.scout_rounds import _accepted_location
        from wqb.execution_retirement import _checked
        entry=stage_seal['entry']
        if (entry['source_reference']!=reference or entry['kind']!=reference['source_kind']
                or entry['original_scope']!=bundle['inputs']['scope']
                or _digest(entry['row'])!=reference['row_sha256']
                or entry['original_location']!=_accepted_location(run,reference['expression_hash'])
                or stage_seal['artifacts']!=_stage_source_artifacts(run,entry)):
            _STAGE_SOURCE_PROOFS.pop(cache_key,None)
            raise ValueError('sealed stage source evidence changed')
        matches=[row for row in _checked(run,{}) if row['expression_hash']==reference['expression_hash']]
        if matches!=[entry['row']]:
            raise ValueError('sealed stage measurement publication changed')
    if entry['row']['test_period']!=bundle['inputs']['period']:
        raise ValueError('stage source period changed')
    return dict(entry,stage_seal=stage_seal)


def verify_campaign_probe_source(root,reference,scope,settings,period,resources,*,narrow=False,stage_seal=None):
    """Re-authenticate one immutable historical observation and rebind its actual AST.

    This establishes a possible empirical parent, not permission to dispatch,
    current correlation evidence, or submission qualification.
    """
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.probe_plan import _digest
    from wqb.probe_runtime import _authority,read_measured_probe
    from wqb.scout_rounds import _accepted_location
    from wqb.expression_tools import compile_expression
    from wqb.cli import simulation_identity_hash
    if isinstance(reference,dict) and 'source_kind' in reference:
        if narrow and stage_seal is None:raise ValueError('narrow stage source requires independent sealed receipt')
        source=_read_stage_source(root,reference,stage_seal=stage_seal if narrow else None)
        if stage_seal is not None and stage_seal!=source['stage_seal']:
            raise ValueError('stage source differs from full original source proof')
        return _rebind_stage_entry(source,scope,settings,period,resources)
    if (not isinstance(reference,dict) or set(reference)!={'task_id','run_id','preparation_sha256','expression_hash','alpha_id','row_sha256'}
            or any(not isinstance(v,str) or not v for v in reference.values())):
        raise ValueError('invalid campaign source reference')
    root=canonical_runs_root(root)
    task=read_task(root,reference['task_id'])
    if task['status'] not in TERMINAL:raise ValueError('source task has not reached a terminal state')
    owner=_safe(Path(task['runs_root']))
    run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('campaign source lane outside original task')
    bundle=_authority(run,readonly=True)
    if bundle.get('campaign_source'):raise ValueError('historical source must reference original measurement owner')
    inputs=bundle['inputs']
    identity=reference['expression_hash']
    if (bundle['receipt_sha256']!=reference['preparation_sha256']
            or {k:v for k,v in inputs['scope'].items() if k!='as_of'}!={k:v for k,v in scope.items() if k!='as_of'}
            or inputs['settings']!=settings or inputs['period']!=period):
        raise ValueError('campaign source context is not comparable')
    if narrow:
        from wqb.probe_runtime import read_proven_probe_source
        exact=read_proven_probe_source(run,bundle,identity)
        row=exact['row'];source=exact['candidate']
    else:
        proof=read_measured_probe(run,allow_partial=True)
        if proof['preparation_sha256']!=bundle['receipt_sha256']:raise ValueError('source preparation changed')
        rows=[row for row in proof['rows'] if row['expression_hash']==identity]
        if len(rows)!=1:raise ValueError('source measurement is missing or ambiguous')
        row=rows[0]
        candidates=[c for c in bundle['plan']['candidates']+proof.get('reverse_plan',{}).get('candidates',[])
                    if c['simulation_identity']==identity]
        if len(candidates)!=1:raise ValueError('source compiler candidate is missing or ambiguous')
        source=candidates[0]
    if (_digest(row)!=reference['row_sha256'] or row['alpha_id']!=reference['alpha_id']
            or row['scope']!=inputs['scope'] or row['settings']!=settings
            or row['measurement_period']!=period or row['test_period']!=period):
        raise ValueError('campaign source measurement changed')
    if source['simulation_identity']!=identity or source['expression']!=row['expression']:
        raise ValueError('campaign source compiler receipt missing or ambiguous')
    compiled=compile_expression(source['compiler_receipt']['ast'],resources,scope)
    if (not compiled['valid'] or compiled['expression']!=row['expression']
            or simulation_identity_hash(compiled['expression'],settings)!=identity):
        raise ValueError('campaign source cannot be bound to current scoped resources')
    bindings=compiled['binding']['bindings'].values()
    used={(v['dataset_id'],v['field_id']) for v in bindings}
    if used & _nominal_pairs(resources):
        raise ValueError('nominal identifier is not a numerical research seed')
    location=_accepted_location(run,identity)
    return dict(source_reference=reference,row=row,source_candidate=source,current_compiler_receipt=compiled,
                original_location=location,submission_qualified=False)


def _pending_source_context(root,reference,scope):
    """Authenticate the original terminal owner and accepted unresolved identity."""
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.probe_runtime import _authority,read_measured_probe
    from wqb.scout_rounds import _accepted_location
    if (not isinstance(reference,dict) or set(reference)!={'task_id','run_id','preparation_sha256','expression_hash'}
            or any(not isinstance(v,str) or not v for v in reference.values())):
        raise ValueError('invalid pending source reference')
    root=canonical_runs_root(root)
    task=read_task(root,reference['task_id'])
    if task['status'] not in TERMINAL:raise ValueError('pending source task is not terminal')
    owner=_safe(Path(task['runs_root']))
    run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('pending source lane outside original task')
    bundle=_authority(run,readonly=True)
    proof=read_measured_probe(run,allow_partial=True)
    identity=reference['expression_hash']
    if (bundle['receipt_sha256']!=reference['preparation_sha256'] or proof['preparation_sha256']!=bundle['receipt_sha256']
            or not _same_campaign(scope,bundle['inputs']['scope'])):
        raise ValueError('pending source receipt or region/delay changed')
    batches=[batch for batch in proof.get('incomplete_batches',[]) if identity in batch['identities']]
    if len(batches)!=1 or batches[0]['status']!='accepted_unresolved':
        raise ValueError('pending source has no positively accepted unresolved submission')
    candidates=[c for c in bundle['plan']['candidates']+proof.get('reverse_plan',{}).get('candidates',[])
                if c['simulation_identity']==identity]
    if len(candidates)!=1:raise ValueError('pending candidate identity missing or ambiguous')
    location=_accepted_location(run,identity)
    return run,bundle,proof,batches[0],candidates[0],location


def verify_campaign_pending_source(root,reference,scope):
    """Resolve only a positively accepted, unresolved historical simulation.

    The returned original candidate and location are for a bounded read-only
    reconciliation, never a simulation POST or mutation of the old task.
    """
    _,_,_,_,candidate,location=_pending_source_context(root,reference,scope)
    return dict(source_reference=reference,candidate=candidate,original_location=location,
                read_only=True,dispatch_authority=False)


def verify_campaign_pending_batch(root,reference,scope):
    """Reconstruct every original batch slot; already checked siblings are not lost.

    A batch-level poll must match the complete frozen candidate set, not the
    subset that still lacks checks. This returns read authority only, never
    a new simulation plan or a current measured anchor.
    """
    from wqb.research_group import _read
    from wqb.scout_rounds import _accepted_location
    from wqb.simulation_request_policy import CONSERVATIVE_BATCH_CEILING
    if isinstance(reference,dict) and reference.get('source_kind')=='pending_repair':
        from wqb.repair_campaign_pending import verify_pending_repair_batch
        return verify_pending_repair_batch(root,reference,scope)
    run,bundle,proof,batch,_,location=_pending_source_context(root,reference,scope)
    phase=batch.get('phase','base')
    if phase=='base':
        source=bundle;workroot=_safe(run/'probe_runtime')
    elif phase=='reverse':
        workroot=_safe(run/'probe_runtime/reverse')
        saved=_read(_safe(workroot/'plan.json'),max_bytes=16_000_000)
        if saved['plan']!=proof.get('reverse_plan'):
            raise ValueError('pending reverse plan changed after verification')
        source=dict(plan=saved['plan'],receipt_sha256=saved['receipt_sha256'])
    else:
        raise ValueError('unknown pending probe phase')
    plan=source['plan'];offset=batch['offset'];width=CONSERVATIVE_BATCH_CEILING
    if (type(offset) is not int or not 0<=offset<len(plan['candidates']) or offset%width):
        raise ValueError('pending batch offset is not an original frozen batch')
    candidates=plan['candidates'][offset:offset+width]
    identities=[c['simulation_identity'] for c in candidates]
    claim=dict(preparation_sha256=source['receipt_sha256'],offset=offset,candidates=identities)
    workdir=_safe(workroot/f'batch-{offset}')
    if (_read(_safe(workdir/'execution.json'))!=claim
            or _safe(workdir/'checked.json').exists() or _safe(workdir/'technical_rejection.json').exists()):
        raise ValueError('pending original execution binding changed')
    if len(set(identities))!=len(identities) or {_accepted_location(run,i) for i in identities}!={location}:
        raise ValueError('pending original batch does not own one exact accepted location')
    known=[row for row in proof['rows']+proof.get('unscorable',[]) if row['expression_hash'] in identities]
    known_ids=[r['expression_hash'] for r in known]
    pending=[i for i in identities if i not in known_ids]
    if (len(set(known_ids))!=len(known_ids) or len({r['alpha_id'] for r in known})!=len(known)
            or any(r.get('status')!='CHECKED' for r in known)
            or pending!=batch['identities'] or reference['expression_hash'] not in pending
            or plan['measurement_period']!=bundle['inputs']['period']):
        raise ValueError('pending original batch membership or measurement period changed')
    return dict(source_reference=reference,original_scope=bundle['inputs']['scope'],
                phase=phase,claim=claim,plan=plan,candidates=candidates,known_rows=known,
                pending_identities=pending,period=plan['measurement_period'],original_location=location,
                read_only=True,dispatch_authority=False)


def _reverse_identity_hint(row):
    """Cheap duplicate exclusion only; live typed compiler still proves any inverse."""
    import ast
    from wqb.brain_expression_syntax import parse_expression,render_expression
    from wqb.cli import simulation_identity_hash
    try:
        expression=render_expression(ast.UnaryOp(op=ast.USub(),operand=parse_expression(row['expression'])))
        return simulation_identity_hash(expression,row['settings'])
    except (KeyError,TypeError,ValueError,SyntaxError,RecursionError):return None


def _recent_repeated_concentration_family(snapshot,terminal):
    """Advisory rotation from exact repair ancestry and repeated terminal use.

    Stage publication rows are only hints, never scientific or dispatch proof.
    A recent family can yield one Start to independent evidence; the next
    ordinary fresh probe (even with weak results) allows reconsideration.
    """
    from collections import defaultdict
    from wqb.seed_policy import _check_names
    entries={};ambiguous=set()
    for observation in snapshot['observations']+snapshot.get('stage_hints',[]):
        row=observation['row'];ref=observation.get('source_reference',{})
        identity=row.get('expression_hash')
        if (observation['task_id'] not in terminal or observation.get('known_nominal')
                or not (observation.get('comparable') or observation.get('requires_source_verification'))
                or not isinstance(identity,str) or not identity or ref.get('expression_hash')!=identity
                or ref.get('alpha_id')!=row.get('alpha_id') or row.get('status')!='CHECKED'
                or not isinstance(row.get('measurement_scope'),dict)
                or not isinstance(row.get('test_period'),dict)
                or not isinstance(row.get('settings'),dict)):
            continue
        if identity in entries and (entries[identity]['row']!=row or entries[identity]['source_reference']!=ref):
            ambiguous.add(identity)
        else:entries[identity]=observation
    for identity in ambiguous:entries.pop(identity,None)
    parents={}
    for identity,entry in entries.items():
        row=entry['row'];parent=row.get('parent_expression_hash')
        if entry['source_reference'].get('source_kind')!='repair' or not isinstance(parent,str) or parent not in entries:
            continue
        other=entries[parent]['row']
        if (row.get('parent_alpha_id')==other.get('alpha_id') and isinstance(row.get('repair_action'),str) and row['repair_action']
                and row['measurement_scope']==other['measurement_scope'] and row['test_period']==other['test_period']
                and _stage_settings_compatible(row['settings'],other['settings'])):
            parents[identity]=parent
    roots={}
    def family(identity):
        path=set()
        while identity in parents:
            if identity in path:return None
            if identity in roots:return roots[identity]
            path.add(identity);identity=parents[identity]
        for member in path:roots[member]=identity
        return identity
    def concentration_failed(row):
        failed=_check_names(row.get('failed'),'FAIL')
        pending=_check_names(row.get('pending'),'PENDING')
        return (row.get('hard_pass') is not True and failed is not None and pending is not None
                and 'CONCENTRATED_WEIGHT' in failed and 'CONCENTRATED_WEIGHT' not in pending)
    consumed={ref.get('expression_hash') for ref in snapshot.get('carried_sources',[])
              if ref.get('expression_hash') in entries and entries[ref['expression_hash']]['source_reference']==ref}
    families=defaultdict(set)
    for identity in entries:
        origin=family(identity)
        if origin is not None:families[origin].add(identity)
    children_by_owner=defaultdict(list)
    for child,parent in parents.items():
        children_by_owner[(entries[child]['task_id'],entries[child]['run_id'],parent)].append(entries[child]['row'])
    repeated=defaultdict(set)
    attempts=[a for a in snapshot['attempts'] if a['task_id'] in terminal]
    for attempt in attempts:
        for lane in attempt.get('lanes',[]):
            anchor=lane.get('carried_source_identity')
            if not isinstance(anchor,str) or anchor not in consumed:continue
            children=children_by_owner.get((attempt['task_id'],lane.get('run_id'),anchor),[])
            if (len(children)>=2 and len({row['repair_action'] for row in children})>=2
                    and concentration_failed(entries[anchor]['row']) and all(concentration_failed(row) for row in children)):
                repeated[family(anchor)].add((attempt['task_id'],anchor))
    recent={family(lane['carried_source_identity']) for lane in attempts[0].get('lanes',[])
            if lane.get('carried_source_identity') in entries} if attempts else set()
    deferred={}
    for origin in recent:
        uses=repeated[origin]
        if (origin is None or len({task for task,_ in uses})<2 or len({anchor for _,anchor in uses})<2
                or not all(concentration_failed(entries[member]['row']) for member in families[origin])):
            continue
        deferred.update({member:origin for member in families[origin]})
    return deferred


def campaign_probe_backlog(root,snapshot):
    """Priorities for a subsequent normal Start; never dispatch authority.

    Pending accepted reads are distinct from measured signals. The historical
    source must still be re-proved and rebound before use, and submission-only
    checks must be refreshed independently.
    """
    from wqb.research_tasks import TERMINAL,read_task
    from wqb.benchmark import benchmark_alpha_record
    terminal={t['task_id'] for t in snapshot['attempts'] if t['status'] in TERMINAL}
    pending=[]
    for batch in snapshot['pending']:
        if batch['task_id'] not in terminal or batch['status']!='accepted_unresolved':continue
        pending.extend(dict(task_id=batch['task_id'],run_id=batch['run_id'],
                       preparation_sha256=batch['preparation_sha256'],expression_hash=identity,
                       **({'source_kind':'pending_repair'} if batch.get('phase')=='repair' else {}))
                       for identity in batch['identities'])
    ranked=[]
    deferred=_recent_repeated_concentration_family(snapshot,terminal)
    used={ref['expression_hash'] for ref in snapshot.get('carried_sources',[])}
    for observation in snapshot['observations']+snapshot.get('stage_hints',[]):
        hint=observation.get('requires_source_verification') is True
        if ((not hint and not observation['comparable']) or observation['task_id'] not in terminal or observation.get('known_nominal')):continue
        row=observation['row'];m=row['metrics']
        if row['expression_hash'] in used:continue
        run=_safe(Path(read_task(root,observation['task_id'])['runs_root'])/observation['run_id'])
        record=benchmark_alpha_record(row,run_dir=run)
        if m['returns']>0 and record.label=='hard_pass':
            stage='qualification_recheck';priority=0
        elif m['returns']>0 and record.label=='repairable_signal':
            stage='repair_candidate';priority=1
        elif (m['returns']>0 and m['sharpe']>=.6 and m['fitness']>=.15 and .01<=m['turnover']<=.70
              and not any(r.startswith('non_repairable_check:') for r in record.reasons)):
            stage='scout_candidate';priority=2
        elif m['sharpe']<=-.6 and m['returns']<0 and abs(m['fitness'])>=.15 and m['turnover']>0:
            stage='reverse_confirmation';priority=3
        else:continue
        item=dict(source_reference=observation['source_reference'],next_stage=stage,
                  benchmark_label=record.label,submission_qualified=False)
        if stage=='reverse_confirmation':
            hint_identity=_reverse_identity_hint(row)
            if hint_identity:item['reverse_target_identity']=hint_identity
        defer=priority in (1,2) and row['expression_hash'] in deferred
        if defer:
            item.update(defer_repeated_family=True,repair_family_identity=deferred[row['expression_hash']],
                        allocation_reason='recent_repeated_concentration_failure_hint')
        ranked.append(((defer,priority,-record.score,-abs(m['sharpe']),row['expression_hash']),item,hint,row.get('settings')))
    ranked.sort(key=lambda x:x[0])
    # Verified probe observations remain a distinct public projection. Stage
    # hints can compete for selection, but must first pass complete source
    # verification and current-resource binding before ordinary Start seals.
    return dict(read_only_pending=pending,measured_candidates=[item for _,item,hint,_ in ranked if not hint],
        source_candidates=[dict(item,requires_source_verification=hint,source_settings=controls)
                           for _,item,hint,controls in ranked],dispatch_authority=False)


def _verify_original_source(root,reference):
    if isinstance(reference,dict) and 'source_kind' in reference:
        return _read_stage_source(root,reference)
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.probe_runtime import _authority
    task=read_task(canonical_runs_root(root),reference['task_id'])
    if task['status'] not in TERMINAL:raise ValueError('original source is not terminal')
    owner=_safe(Path(task['runs_root']))
    run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('source lane outside original owner')
    inputs=_authority(run,readonly=True)['inputs']
    return verify_campaign_probe_source(root,reference,inputs['scope'],inputs['settings'],inputs['period'],inputs['resources'])


def validated_source_decorrelation_review(root,reference,expected_row):
    """Re-derive bounded theory handoff only from the original verified family."""
    from wqb.correlation_research import observed_correlation,verified_family_decorrelation
    from wqb.research_tasks import read_task
    if reference.get('source_kind')!='repair':return None
    if not any(f['source']=='full_check' and f['status']=='FAIL'
               for f in observed_correlation(expected_row).values()):return None
    task=read_task(canonical_runs_root(root),reference['task_id'])
    owner=_safe(Path(task['runs_root']));run=_safe(owner/reference['run_id'])
    if run.parent!=owner:raise ValueError('correlation review lane outside original owner')
    family=read_campaign_stage_measurements(run)
    selected=[item for item in family if item['source_reference']==reference]
    if len(selected)!=1 or selected[0]['row']!=expected_row:
        raise ValueError('correlation handoff source differs from verified original family')
    # The highest-quality historical Repair row can itself be the parent of
    # a later bounded Repair family. Do not lose that direct evidence just
    # because the selected row also has an older parent in its lineage.
    identity=expected_row['expression_hash']
    direct=[item for item in family if item.get('kind')=='repair'
            and item.get('lineage',{}).get('parent_identity')==identity
            and item['row'].get('parent_expression_hash')==identity
            and item['row'].get('measurement_scope')==expected_row.get('measurement_scope')
            and item['row'].get('test_period')==expected_row.get('test_period')]
    if direct:
        review=verified_family_decorrelation(direct[0],family,parent_row=expected_row)
        return {**review,'selected_identity':identity} if review is not None else None
    parent_identity=selected[0]['lineage']['parent_identity']
    parent_rows=[item['row'] for item in family if item['row']['expression_hash']==parent_identity]
    if not parent_rows:
        # Finite Repair may stop after two stagnant attempts; the original
        # measured parent plus the two independent children is three facts.
        from wqb.probe_runtime import read_measured_probe
        parent_rows=[row for row in read_measured_probe(run)['rows']
                     if row['expression_hash']==parent_identity]
    if len(parent_rows)>1:raise ValueError('correlation repair parent is ambiguous')
    return verified_family_decorrelation(selected[0],family,parent_row=parent_rows[0] if parent_rows else None)


def collect_campaign_source_preparation(root,reader,reference,scope,settings,period,*,settings_choices=False,correlation_review_enabled=False):
    """Refresh exact source fields through an owned, bounded scoped catalog reader.

    General exploration does not scan hundreds of unrelated fields just to
    continue an existing measured hypothesis. No POST or research authority.
    """
    from wqb.live_research_resources import selected_resources,verify_resources
    from wqb.probe_plan import _digest
    if reader.scope!=scope or reader.cache or reader.requests:
        raise ValueError('campaign preparation requires a fresh scoped resource reader')
    original=_verify_original_source(root,reference)
    if 'source_kind' in reference and (original['row']['settings']!=settings or original['row']['test_period']!=period
            or {k:v for k,v in original['original_scope'].items() if k!='as_of'}!={k:v for k,v in scope.items() if k!='as_of'}):
        raise ValueError('selected stage source differs from its measured scope/settings/period')
    fields=(sorted({tuple(x[:2]) for x in original['source_fields']}) if 'source_kind' in reference
            else sorted({(x['dataset_id'],x['field_id']) for x in original['current_compiler_receipt']['used_fields']}))
    if not fields or len(fields)+1>reader.max_requests:
        raise ValueError('campaign source exceeds bounded current resource allowance')
    reader.query('get_operators',{})
    for dataset,field in fields:
        reader.query('get_datafields',dict(dataset_id=dataset,search=field,limit=50,offset=0))
    if settings_choices and reader.requests<reader.max_requests:
        import requests
        try:reader.query('get_platform_setting_options',{})
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code not in (400,404,405):raise
    resources=selected_resources(list(reader.cache.values()),fields,scope,settings,operators=None)
    verify_resources(resources,scope)
    current=(_rebind_stage_entry(original,scope,settings,period,resources) if 'source_kind' in reference
             else verify_campaign_probe_source(root,reference,scope,settings,period,resources))
    body=dict(source_reference=reference,scope=scope,settings=settings,period=period,
              resources=resources,responses=list(reader.cache.values()),current_compiler_receipt=current['current_compiler_receipt'],
              dispatch_authority=False,submission_qualified=False,
              **({'stage_seal':current['stage_seal']} if 'source_kind' in reference else {}))
    if correlation_review_enabled:
        review=validated_source_decorrelation_review(root,reference,current['row'])
        if review is not None:body['correlation_review']=review
    return dict(body,receipt_sha256=_digest(body))


def prior_seed_receipt(root,reference,row):
    """Authenticate a prior selected Repair incumbent without rewriting old Seed."""
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.research_group import _read
    from wqb.tree_runtime import verify_adaptive_import
    from wqb.benchmark_rules import load_run_benchmark_rules
    from wqb.seed_policy import select_seeds
    from wqb.probe_plan import _digest
    try:
        task=read_task(canonical_runs_root(root),reference['task_id'])
        if task['status'] not in TERMINAL:return None
        owner=_safe(Path(task['runs_root']));run=_safe(owner/reference['run_id'])
        if run.parent!=owner:return None
        path=_safe(run/'stages/scout_seed/seed_selection.json')
        if not path.is_file():return None
        saved=_read(path)
        measured=lambda r:{k:v for k,v in r.items() if k!='benchmark_label'}
        # A later stage child is usually not the original measured Seed.
        # A cheap mismatch can only reject prior-Seed authority, never grant it.
        if (saved['run_id']!=run.name or len(saved['seed_rows'])!=1
                or measured(saved['seed_rows'][0])!=measured(row)):
            return None
        tree,view=verify_adaptive_import(run,require_publication=False)
        incumbent=view['incumbent']
        if (incumbent is None or measured(incumbent)!=measured(row)
                or saved['tree_digest']!=tree['tree_digest']):
            return None
        rules=load_run_benchmark_rules(run)
        if rules is None:return None
        expected=select_seeds([row],{},benchmark_rules=rules)
        if (expected.get('status')!='selected' or len(expected['selected'])!=1
                or {k:v for k,v in saved.items() if k not in ('seed_rows','run_id','tree_digest')}!=expected):
            return None
        return _digest(saved)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,RecursionError):
        return None


def sealed_prior_seed_receipt(root,reference,row,expected):
    """Verify previously fully authenticated Seed evidence from an independent Start seal.

    Current research admission is still independently re-evaluated by the
    active lane's Seed gate. Only use this after Start/group/initialization
    marker authentication, not during ordinary preparation.
    """
    if expected is None:return None
    from wqb.research_tasks import read_task,TERMINAL
    from wqb.research_group import _read
    from wqb.probe_plan import _digest
    task=read_task(canonical_runs_root(root),reference['task_id'])
    owner=_safe(Path(task['runs_root']));run=_safe(owner/reference['run_id'])
    if task['status'] not in TERMINAL or run.parent!=owner:raise ValueError('sealed prior Seed owner changed')
    saved=_read(_safe(run/'stages/scout_seed/seed_selection.json'))
    measured=lambda r:{k:v for k,v in r.items() if k!='benchmark_label'}
    if (_digest(saved)!=expected or saved.get('status')!='selected' or saved.get('run_id')!=run.name
            or len(saved.get('seed_rows',[]))!=1 or measured(saved['seed_rows'][0])!=measured(row)
            or len(saved.get('selected',[]))!=1
            or saved['selected'][0]['identity']!=dict(alpha_id=row['alpha_id'],expression_hash=row['expression_hash'],lane_id=run.name)):
        raise ValueError('sealed prior Seed receipt changed')
    return expected


_UNSEALED=object()


def campaign_source_bundle(root,prepared):
    return _campaign_source_bundle_and_proof(root,prepared)[0]

def _verified_campaign_preparation(root,prepared,*,narrow=False):
    """Verify immutable source and current resource binding without dispatch authority."""
    from wqb.live_research_resources import verify_resources,selected_resources
    from wqb.probe_plan import _digest
    if prepared.get('receipt_sha256')!=_digest({k:v for k,v in prepared.items() if k!='receipt_sha256'}):
        raise ValueError('campaign resource receipt changed')
    scope,settings,period,resources=(prepared[k] for k in ('scope','settings','period','resources'))
    verify_resources(resources,scope)
    fields=sorted({(x['dataset_id'],x['field_id']) for x in prepared['current_compiler_receipt']['used_fields']})
    rebuilt=selected_resources(prepared['responses'],fields,scope,settings,operators=None)
    if narrow and resources.get('neutralization_options')==[] and 'neutralization_options' in rebuilt:
        # The independently sealed original Start may have granted no choices.
        # verify_resources has already authenticated the empty historical grant;
        # reconstruct the original without widening its authority.
        rebuilt['neutralization_options']=[]
    if rebuilt!=resources:
        raise ValueError('campaign current field provenance differs from response evidence')
    verified=verify_campaign_probe_source(root,prepared['source_reference'],scope,settings,period,resources,
        **(dict(narrow=True) if narrow else {}),
        **(dict(stage_seal=prepared['stage_seal']) if 'source_kind' in prepared['source_reference'] else {}))
    if (prepared['current_compiler_receipt']!=verified['current_compiler_receipt']
            or prepared.get('dispatch_authority') is not False or prepared.get('submission_qualified') is not False):
        raise ValueError('campaign source authority or compiler evidence changed')
    if 'correlation_review' in prepared:
        actual=validated_source_decorrelation_review(root,prepared['source_reference'],verified['row'])
        if actual is None or actual!=prepared['correlation_review']:
            raise ValueError('campaign correlation review is not authentic')
    return verified


def _campaign_ephemeral_parent(prepared,verified):
    from copy import deepcopy
    from wqb.probe_plan import _digest
    scope,period=prepared['scope'],prepared['period']
    candidate=dict(deepcopy(verified['source_candidate']),scope=deepcopy(scope),
                   compiler_receipt=deepcopy(verified['current_compiler_receipt']))
    plan=dict(origin='deterministic_probe',model_dispatch='not_requested',
              status='prepared',limit=1,measurement_period=deepcopy(period),candidates=[candidate],
              campaign_source_sha256=prepared['receipt_sha256'])
    plan['plan_sha256']=_digest(plan)
    row=dict(deepcopy(verified['row']),scope=deepcopy(scope),
             **(dict(measurement_period=deepcopy(period)) if 'source_kind' in prepared['source_reference'] else {}))
    return plan,row


def _campaign_inputs(prepared):
    from copy import deepcopy
    return {**{k:deepcopy(prepared[k]) for k in ('scope','settings','period','resources','responses')},'limit':1}


def _campaign_source_bundle_and_proof(root,prepared,*,narrow=False,sealed_seed=_UNSEALED):
    """Bind earlier positive measurement; zero new simulation payloads."""
    from copy import deepcopy
    from wqb.probe_plan import _digest,select_probe_anchor
    verified=_verified_campaign_preparation(root,prepared,narrow=narrow)
    if verified['row'].get('hard_pass') is not False or verified['row']['metrics']['returns']<=0:
        raise ValueError('campaign parent is not current non-qualified positive research evidence')
    plan,row=_campaign_ephemeral_parent(prepared,verified)
    if select_probe_anchor(plan,[row],prepared['period'])['status']!='anchor_selected':
        raise ValueError('campaign parent is not a promising measured anchor')
    inputs=_campaign_inputs(prepared)
    seed=(prior_seed_receipt(root,prepared['source_reference'],verified['row']) if sealed_seed is _UNSEALED
          else sealed_prior_seed_receipt(root,prepared['source_reference'],verified['row'],sealed_seed))
    body=dict(status='prepared',origin='deterministic_probe',model_dispatch='not_requested',
              inputs=inputs,plan=plan,campaign_source=deepcopy(prepared),
              **(dict(prior_seed_sha256=seed) if seed else {}))
    return dict(body,receipt_sha256=_digest(body)),verified


def campaign_reverse_bundle(root,prepared,*,narrow=False):
    """One new inverse payload from an independently accepted measured negative parent."""
    from copy import deepcopy
    from wqb.probe_plan import _digest,prepare_reverse_probe_plan
    verified=_verified_campaign_preparation(root,prepared,narrow=narrow)
    parent,row=_campaign_ephemeral_parent(prepared,verified)
    if row.get('hard_pass') is not False:
        raise ValueError('campaign reverse requires an unqualified negative original')
    plan=prepare_reverse_probe_plan(parent,[row],prepared['resources'],prepared['period'],limit=1)
    if len(plan['candidates'])!=1:raise ValueError('campaign reverse has no new eligible inverse candidate')
    body=dict(status='prepared',origin='deterministic_probe',model_dispatch='not_requested',
        inputs=_campaign_inputs(prepared),plan=plan,campaign_reverse_source=deepcopy(prepared))
    return dict(body,receipt_sha256=_digest(body))


def verify_campaign_bundle(root,bundle,*,sealed=False):
    if bundle.get('campaign_reverse_source'):
        expected=campaign_reverse_bundle(root,bundle['campaign_reverse_source'],narrow=sealed)
    else:
        expected,unused=_campaign_source_bundle_and_proof(root,bundle['campaign_source'],narrow=sealed,
            sealed_seed=bundle.get('prior_seed_sha256') if sealed else _UNSEALED)
    if expected!=bundle:raise ValueError('campaign prepared parent differs from original receipt')
    return expected


def campaign_parent_proof(run,bundle,*,allow_partial=False):
    """Produce a local comparison view of the old observation, never new WQ evidence."""
    from copy import deepcopy
    from wqb.probe_plan import _digest,select_probe_anchor
    from wqb.research_group import _read
    source=bundle['campaign_source']
    ref=source['source_reference']
    marker=run/'probe_runtime/campaign_use.json'
    use=dict(preparation_sha256=bundle['receipt_sha256'],source_reference=ref)
    plan=bundle['plan']
    if not marker.is_file():
        if not allow_partial:raise ValueError('campaign parent not admitted by owning worker')
        return dict(preparation_sha256=bundle['receipt_sha256'],rows=[],evidence=[],
                    result=select_probe_anchor(plan,[],plan['measurement_period'],run_dir=run))
    if _read(marker)!=use:raise ValueError('campaign parent use receipt changed')
    from wqb.probe_runtime import _authority
    if _authority(run,readonly=True)!=bundle:raise ValueError('campaign current Start binding changed')
    expected,original=_campaign_source_bundle_and_proof(run.parent,source,narrow=True,sealed_seed=bundle.get('prior_seed_sha256'))
    if expected!=bundle:raise ValueError('campaign prepared source differs from original receipt')
    # Only the resource as_of and local comparison lane change. The original
    # measurement, expression, settings, metrics, period and receipt are intact.
    stage='source_kind' in ref
    row=dict(deepcopy(original['row']),scope=deepcopy(source['scope']),lane_id=run.name,
             campaign_source_reference=deepcopy(ref),
             campaign_original_scope=deepcopy(original['original_scope'] if stage else original['row']['scope']),
             **(dict(measurement_period=deepcopy(source['period']),campaign_stage_lineage=deepcopy(original['lineage']),
                     campaign_stage_seal_sha256=_digest(source['stage_seal'])) if stage else {}),
             **(dict(campaign_resume_stage='repair',campaign_prior_seed_sha256=bundle['prior_seed_sha256']) if bundle.get('prior_seed_sha256') else
                dict(campaign_resume_stage='repair') if stage and ref['source_kind'] in ('repair','reconciled_repair') else {}))
    if source.get('correlation_review'):
        row.update(campaign_resume_stage='scout',campaign_correlation_review=deepcopy(source['correlation_review']))
    result=select_probe_anchor(plan,[row],source['period'],run_dir=run)
    if result['status']!='anchor_selected':raise ValueError('campaign measured parent no longer eligible')
    return dict(preparation_sha256=bundle['receipt_sha256'],rows=[row],result=result,
                evidence=[dict(campaign_source_reference=ref,use_sha256=_digest(use))],
                campaign_source_reference=ref,original_location=original['original_location'])
