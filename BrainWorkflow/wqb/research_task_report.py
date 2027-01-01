"""Script-owned terminal Markdown report; no model calls or parallel research ledger."""
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
from uuid import uuid4

from wqb.atomic_publication import replace_staged

from wqb.lockfile import json_lock_transition_guard
from wqb.research_tasks import read_task, update_task, TERMINAL, _safe


POINT_FILES = frozenset({'all_alphas.jsonl', 'repair_attempts.jsonl'})
ERROR_FILES = frozenset({'run_errors.jsonl'})
PLANNING_USAGE_MAX_BYTES = 64_000
POINT_KEYS = frozenset({'expression', 'regular', 'settings', 'alpha_id', 'expression_hash', 'parent_alpha_id',
    'parent_expression_hash', 'metrics', 'is', 'checks', 'failed', 'pending', 'hard_pass', 'score', 'signal',
    'status', 'outcome', 'decision', 'comparison', 'reason', 'node_id', 'arm_id', 'timestamp', 'created_at',
    'error', 'errors', 'benchmark_label', 'classification', 'check_summary','campaign_source_reference','campaign_original_scope','campaign_resume_stage','campaign_prior_seed_sha256','campaign_stage_lineage','campaign_stage_seal_sha256','campaign_correlation_review'})
SECRET_KEYS = re.compile(r'password|credential|cookie|authorization|api_key|access_token|secret', re.I)


def _clean(value):
    """Input: report JSON value. Output: recursively sanitized JSON; do not export credentials or request URLs."""
    if type(value) is float and not math.isfinite(value):
        return 'UNDEFINED(' + str(value) + ')'
    if isinstance(value, dict):
        return {key: _clean(part) for key, part in value.items() if not SECRET_KEYS.search(str(key))}
    if isinstance(value, list):
        return [_clean(part) for part in value]
    if isinstance(value, str):
        value = re.sub(r'https?://\S+', '[request URL omitted]', value)
        return re.sub(r'(?i)(password|token|secret|api_key)\s*[:=]\s*[^\s,;]+', r'\1=[redacted]', value)
    return value


def _json_block(value) -> str:
    """Input: report JSON value. Output: complete safe Markdown JSON block; no point-count truncation."""
    return '\n```json\n' + json.dumps(_clean(value), ensure_ascii=False, indent=2, allow_nan=False).replace('```', '\\u0060\\u0060\\u0060') + '\n```\n'


def _platform_rejections(status: dict) -> list[dict]:
    """Input: persisted runtime status. Output: unique typed rejection inputs, never raw responses."""
    result = status.get('last_result')
    if not isinstance(result, dict) or result.get('next_action') != 'platform-validation-rejected':
        return []
    feedback = result.get('platform_feedback')
    if not isinstance(feedback, list):
        return []
    accepted = {}
    for source in feedback:
        inputs = source.get('correction_inputs') if isinstance(source, dict) else None
        for item in inputs if isinstance(inputs, list) else []:
            if not isinstance(item, dict) or item.get('category') not in ('expression', 'settings', 'scope'):
                continue
            identity = item.get('simulation_identity')
            if (isinstance(identity, str) and re.fullmatch('[0-9a-f]{64}', identity)
                    and isinstance(item.get('expression'), str) and isinstance(item.get('settings'), dict)):
                accepted.setdefault(identity, {key: item[key] for key in
                    ('simulation_identity', 'category', 'expression', 'settings')})
    return list(accepted.values())


def _planning_tokens(paths: list[Path]) -> dict:
    """Input: task-local usage receipt paths. Output: measured subtotal and explicit coverage gaps."""
    from wqb.llm_executor import PLANNING_TOKEN_FIELDS
    subtotal = dict.fromkeys(PLANNING_TOKEN_FIELDS, 0)
    measured = uncertain = unreadable = 0
    no_dispatch_reasons = {}
    from wqb.model_preflight import verified_preflight
    for path in paths:
        try:
            if path.stat().st_size > PLANNING_USAGE_MAX_BYTES:
                raise ValueError('oversized planning receipt')
            receipt = json.loads(path.read_text(encoding='utf-8'))
            attempts = receipt['attempts']
            if type(receipt.get('schema_version')) is not int or receipt['schema_version'] != 1 or not isinstance(attempts, list):
                raise ValueError('invalid planning receipt')
            if not attempts or 'outcome' in receipt:
                proof = verified_preflight(path.parent / 'input.json') if path.name == 'planning_token_usage.json' else None
                if not proof:
                    raise ValueError('missing or unverified no-dispatch evidence')
                reason = proof['reason']
                no_dispatch_reasons[reason] = no_dispatch_reasons.get(reason, 0) + 1
                continue
            if any(not isinstance(row, dict) or type(row.get('attempt')) is not int or row['attempt'] != number
                   for number, row in enumerate(attempts, 1)):
                raise ValueError('invalid attempt order')
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            unreadable += 1
            continue
        for row in attempts:
            usage = row.get('usage')
            if (row.get('status') != 'measured' or not isinstance(usage, dict)
                    or any(type(usage.get(key)) is not int or usage[key] < 0 for key in PLANNING_TOKEN_FIELDS)
                    or usage['cached_input_tokens'] > usage['input_tokens']):
                uncertain += 1
                continue
            measured += 1
            for key in subtotal:
                subtotal[key] += usage[key]
    return dict(receipts_found=len(paths), unreadable_receipts=unreadable,
                measured_attempts=measured, uncertain_attempts=uncertain,
                measured_subtotal=subtotal if measured else None,
                measured_input_plus_output_tokens=(subtotal['input_tokens'] + subtotal['output_tokens']
                                                  if measured else None),
                # Keep the original wire for previously sealed measured/unknown Scout packages.
                **(dict(confirmed_no_dispatch=sum(no_dispatch_reasons.values()),
                        no_dispatch_reasons=no_dispatch_reasons) if no_dispatch_reasons else {}))


def _checkpoint_model_costs(inputs: list[Path], receipts: list[Path]) -> dict:
    """Count only input-bound model receipts once; unknown executor work is not zero."""
    by_attempt = {}
    for path in inputs:
        by_attempt.setdefault((path.parent.parent.name, path.parent.name), []).append(path)
    by_parent = {}
    for path in receipts:
        by_parent.setdefault(path.parent, []).append(path)
    bound, stages, missing, ambiguous, legacy = [], {}, 0, 0, 0
    by_adapter={}
    wire_sizes = dict(receipts_with_sizes=0,initial_prompt_utf8_bytes=0,output_schema_utf8_bytes=0)
    tool_scopes=dict(receipts_with_scope=0,configured_servers=0,disabled_unrelated_servers=0,brain_enabled_receipts=0)
    resource_allocations=[]
    for owners in by_attempt.values():
        if len(owners) != 1:
            missing += len(owners)
            ambiguous += len(owners)
            continue
        source = owners[0]
        candidates = by_parent.get(source.parent, [])
        if len(candidates) != 1:
            missing += 1
            continue
        path = candidates[0]
        try:
            if max(source.stat().st_size, path.stat().st_size) > PLANNING_USAGE_MAX_BYTES:
                raise ValueError('oversized checkpoint receipt')
            raw = source.read_bytes()
            kind = json.loads(raw)['checkpoint_type']
            receipt = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(receipt, dict) or not isinstance(kind, str) or not re.fullmatch('[a-z_]{1,64}', kind):
                raise ValueError('invalid checkpoint kind')
            if 'input_sha256' not in receipt and 'checkpoint_type' not in receipt:
                legacy += 1
                raise ValueError('legacy receipt lacks input binding')
            if receipt.get('checkpoint_type') != kind or receipt.get('input_sha256') != hashlib.sha256(raw).hexdigest():
                raise ValueError('checkpoint receipt binding mismatch')
            if not isinstance(receipt.get('attempts'), list):
                raise ValueError('invalid checkpoint usage')
            if not receipt['attempts'] or 'outcome' in receipt:
                from wqb.model_preflight import verified_preflight
                if path.name != 'planning_token_usage.json' or not verified_preflight(source):
                    raise ValueError('unverified empty checkpoint usage')
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            missing += 1
            continue
        bound.append(path)
        from wqb.llm_executor import registered
        adapter=receipt.get('requested_adapter')
        if registered(adapter):
            by_adapter.setdefault(adapter,[]).append(path)
        stages.setdefault(kind, []).append(path)
        scope=receipt.get('research_tool_scope')
        if (adapter=='codex' and kind=='retrieval_research_plan' and isinstance(scope,dict)
                and set(scope)=={'configured_servers','disabled_unrelated_servers','brain_research_enabled'}
                and all(type(scope[key]) is int for key in ('configured_servers','disabled_unrelated_servers'))
                and 0 <= scope['disabled_unrelated_servers'] < scope['configured_servers'] <= 128
                and type(scope['brain_research_enabled']) is bool):
            tool_scopes['receipts_with_scope']+=1
            tool_scopes['configured_servers']+=scope['configured_servers']
            tool_scopes['disabled_unrelated_servers']+=scope['disabled_unrelated_servers']
            tool_scopes['brain_enabled_receipts']+=int(scope['brain_research_enabled'])
        from wqb.resource_feedback import valid_allocation
        allocation=receipt.get('resource_allocation')
        if kind=='retrieval_research_plan' and valid_allocation(allocation):
            resource_allocations.append(allocation)
        if all(type(receipt.get(key)) is int and receipt[key]>0 for key in
               ('initial_prompt_utf8_bytes','output_schema_utf8_bytes')):
            wire_sizes['receipts_with_sizes'] += 1
            for key in ('initial_prompt_utf8_bytes','output_schema_utf8_bytes'):
                wire_sizes[key] += receipt[key]
    totals = _planning_tokens(bound)
    totals.setdefault('confirmed_no_dispatch', 0)
    totals.setdefault('no_dispatch_reasons', {})
    if totals['measured_subtotal'] is not None:
        measured=totals['measured_subtotal']
        totals['measured_uncached_input_plus_output_tokens']=(measured['input_tokens']-measured['cached_input_tokens']+measured['output_tokens'])
    parents = {source.parent for source in inputs}
    return dict(**totals, checkpoint_attempt_directories=len(inputs),
                missing_or_unbound_checkpoint_receipts=missing,
                ambiguous_duplicate_attempt_directories=ambiguous,
                legacy_unbound_receipts=legacy,
                detached_receipts=sum(path.parent not in parents for path in receipts),
                by_checkpoint_type={key: _planning_tokens(paths) for key, paths in sorted(stages.items())},
                full_workflow_tokens=None,
                coverage='checkpoint_bound_reported_cli_usage_only',
                **(dict(observed_wire_sizes=wire_sizes) if wire_sizes['receipts_with_sizes'] else {}),
                **(dict(observed_research_tool_scope=tool_scopes) if tool_scopes['receipts_with_scope'] else {}),
                **(dict(observed_resource_allocations=resource_allocations) if resource_allocations else {}),
                **(dict(by_adapter={key:_planning_tokens(values) for key,values in sorted(by_adapter.items())},
                        adapter_unattributed_receipts=len(bound)-sum(map(len,by_adapter.values()))) if by_adapter else {}))


def _http_costs(paths: list[Path]) -> dict:
    """Observed diagnostic records, not exhaustive dispatch accounting."""
    from wqb.request_metrics import summarize_requests
    count = payloads = rate_limited = transport_errors = malformed = unreadable = 0
    by_endpoint = {}
    truncated = 0
    for path in paths:
        try:
            result = summarize_requests(path.parent.parent)
        except (OSError, ValueError, TypeError):
            unreadable += 1
            continue
        count += result['request_count']
        payloads += result['submitted_payload_count']
        rate_limited += result['rate_limited']
        transport_errors += result['transport_errors']
        malformed += result['malformed_records']
        truncated += int(result['truncated'])
        for endpoint, n in result['by_endpoint'].items():
            by_endpoint[endpoint] = by_endpoint.get(endpoint, 0) + n
    return dict(logs_found=len(paths), unreadable_logs=unreadable, truncated_logs=truncated,
                malformed_records=malformed, recorded_http_attempts=count if paths and len(paths)>unreadable else None,
                recorded_simulation_submit_payload_count=payloads if paths and len(paths)>unreadable else None,
                rate_limited=rate_limited if paths and len(paths)>unreadable else None,
                transport_errors=transport_errors if paths and len(paths)>unreadable else None,
                by_endpoint=by_endpoint, all_http_attempts=None, coverage='best_effort_diagnostic_records')


def _planning_tool_usage(path: Path, identity, root: Path, *, model_stopped=False) -> dict:
    """Project one owner-bound recorded snapshot, not a reconstruction of total calls."""
    from wqb.research_tool_service import ORIGINS, OPERATIONS, RESOURCE_TOOLS
    result = dict(path=path.relative_to(root).as_posix(), recorded_queries=None,
        recorded_validations=None, snapshot_stage=None, charged_queries_by_origin=None, resource_usage=None,
        recorded_returned_bytes=None, returned_bytes_by_origin=None, scout_preview=None,
        model_stop_observation='preview_outcome_unknown' if model_stopped else None)

    def count(value):
        return type(value) is int and value >= 0

    try:
        progress = _safe(path.with_name('progress.json'))
        if not isinstance(identity, str) or not re.fullmatch('[0-9a-f]{64}', identity):
            return result
        if progress.stat().st_size > PLANNING_USAGE_MAX_BYTES:
            return result
        row = json.loads(progress.read_text(encoding='utf-8'))
        if (not isinstance(row, dict) or row.get('input_sha256') != identity
                or row.get('stage') not in ('planning', 'retrieving', 'validating')
                or not all(count(row.get(key)) for key in ('queries', 'validations'))
                or row['validations'] > row['queries']):
            return result
        result.update(recorded_queries=row['queries'], recorded_validations=row['validations'],
                      snapshot_stage=row['stage'])
        origins = row.get('charged_queries_by_origin')
        if (isinstance(origins, dict) and set(origins) <= ORIGINS
                and all(isinstance(ops, dict) and set(ops) <= OPERATIONS
                        and all(count(n) for n in ops.values()) for ops in origins.values())
                and sum(n for ops in origins.values() for n in ops.values()) == row['queries']
                and sum(n for ops in origins.values() for op, n in ops.items()
                        if op in ('validate', 'compile')) == row['validations']):
            result['charged_queries_by_origin'] = origins
        # This is an observation about the one charged draft, not permission
        # to retry or proof that the model received/obeyed the preview.
        preview=row.get('scout_preview')
        if result['charged_queries_by_origin'] is not None and isinstance(preview,dict):
            charged=origins.get('mcp',{}).get('validate',0)
            status=preview.get('status')
            if (charged==0 and row['stage']=='planning' and preview=={'status':'not_called'}):
                result['scout_preview']=preview
            elif (charged==1 and status in ('valid','invalid','unknown')
                    and set(preview)=={'status','draft_sha256','diagnostic_codes'}
                    and isinstance(preview['draft_sha256'],str) and re.fullmatch('[0-9a-f]{64}',preview['draft_sha256'])
                    and isinstance(preview['diagnostic_codes'],list) and len(preview['diagnostic_codes'])<=8
                    and all(isinstance(code,str) and re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,79}',code)
                            for code in preview['diagnostic_codes'])
                    and len(set(preview['diagnostic_codes']))==len(preview['diagnostic_codes'])):
                result['scout_preview']=preview
            if model_stopped and result['scout_preview'] is not None:
                result['model_stop_observation']={'valid':'after_valid_preview','invalid':'after_invalid_preview',
                    'not_called':'without_preview','unknown':'preview_outcome_unknown'}[status]
        if count(row.get('returned_bytes')):
            result['recorded_returned_bytes']=row['returned_bytes']
        by_bytes=row.get('returned_bytes_by_origin')
        if (result['charged_queries_by_origin'] is not None and result['recorded_returned_bytes'] is not None
                and isinstance(by_bytes,dict) and set(by_bytes)<=set(origins)
                and all(isinstance(ops,dict) and set(ops)<=set(origins[origin])
                    and all(count(n) for n in ops.values()) for origin,ops in by_bytes.items())
                and sum(n for ops in by_bytes.values() for n in ops.values())==row['returned_bytes']):
            result['returned_bytes_by_origin']=by_bytes
        resources = row.get('resource_usage')
        keys = {'client_dispatches', 'lane_cache_hits', 'shared_cache_hits'}
        limit = (sum(n for ops in origins.values() for op, n in ops.items() if op in RESOURCE_TOOLS)
                 if result['charged_queries_by_origin'] is not None else row['queries'])
        if (isinstance(resources, dict) and set(resources) == keys
                and all(count(n) for n in resources.values()) and sum(resources.values()) <= limit):
            result['resource_usage'] = resources
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return result


def _lane_attempt_counts(lanes: list[Path]) -> dict:
    """Summarize persisted per-lane budget charges, not receipts of platform completion."""
    from wqb.daily_simulation_budget import has_shared_policy, read_daily_budget
    counts = []
    for lane in lanes:
        try:
            status_path = lane / 'runtime_status.json'
            status = json.loads(status_path.read_text(encoding='utf-8')) if status_path.exists() else {}
            control_path = lane / 'runtime_control.json'
            control = json.loads(control_path.read_text(encoding='utf-8')) if control_path.exists() else {}
            if not isinstance(status, dict) or not isinstance(control, dict):
                continue
            if control.get('simulation_budget_mode') == 'daily' or has_shared_policy(lane):
                # The ledger can be ahead of the status file after an interrupted charge.
                value = read_daily_budget(lane)['lifetime_attempts']
            else:
                value = status.get('simulation_attempts')
            if type(value) is int and value >= 0:
                counts.append(value)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            continue
    return dict(recorded_simulation_attempts=sum(counts) if counts else None,
                lane_attempt_coverage=dict(lanes_found=len(lanes), lanes_measured=len(counts)))


def _observed_efficiency(task: dict, records: list[dict], lanes: list[Path]) -> dict:
    """Count distinct historical gate passes, never fresh submission eligibility or realized payout."""
    passed = set()
    for record in records:
        decisions = record.get('candidate_gate')
        for item in decisions if isinstance(decisions, list) else ():
            if not isinstance(item, dict) or item.get('decision') != 'ready_for_approval':
                continue
            digest, alpha_id = item.get('expression_hash'), item.get('platform_alpha_id')
            if (isinstance(digest, str) and re.fullmatch('[0-9a-f]{64}', digest)
                    and isinstance(alpha_id, str) and alpha_id.strip()):
                passed.add(digest)
    elapsed = None
    try:
        start, end = (datetime.fromisoformat(task[key]) for key in ('created_at', 'ended_at'))
        if start.utcoffset() is not None and end.utcoffset() is not None and end > start:
            elapsed = (end - start).total_seconds()
    except (TypeError, ValueError, OverflowError):
        pass
    complete = ((task['status'] == 'awaiting_submission' and bool(passed))
                or task['status'] == 'completed_no_candidate')
    attempts = _lane_attempt_counts(lanes)
    coverage = attempts['lane_attempt_coverage']
    count = attempts['recorded_simulation_attempts']
    return dict(wall_seconds=elapsed, unique_gate_pass_expression_count=len(passed),
                gate_pass_expressions_per_hour=(len(passed) * 3600 / elapsed if complete and elapsed else None),
                recorded_simulation_attempts_per_hour=(count * 3600 / elapsed
                    if complete and elapsed and count is not None and coverage['lanes_measured'] == coverage['lanes_found']
                    else None),
                realized_usd_per_full_workflow_token=None, **attempts)


def _submission_route_opportunities(points):
    """Show distinct recorded non-Regular route hits, never authorize submission.

    Contradictory copies of a checked identity cannot establish a shortlist hit.
    Route receipts are observations; no model, external reads or KPI mutation.
    """
    by_identity={}
    for point in points:
        if point.get('status')!='CHECKED':continue
        identity=point.get('expression_hash');alpha_id=point.get('alpha_id')
        if not isinstance(identity,str) or not identity or not isinstance(alpha_id,str) or not alpha_id:continue
        metrics=point.get('metrics')
        routes=metrics.get('submission_routes') if isinstance(metrics,dict) else None
        if not isinstance(routes,dict):continue
        by_identity.setdefault((alpha_id,identity),[]).append(routes)
    hits=[]
    for (alpha_id,identity),versions in sorted(by_identity.items()):
        routes=versions[0]
        if any(v!=routes for v in versions[1:]):continue
        for key,label,status in (('atom','ATOM','platform_checks_pass'),('power_pool','Power Pool','basic_checks_pass')):
            route=routes.get(key)
            if not isinstance(route,dict) or route.get('status')!=status or route.get('submission_qualified') is not False:continue
            hits.append(dict(alpha_id=alpha_id,expression_hash=identity,route=label,
                observed_status=status,unresolved=route.get('unresolved',[]),submission_qualified=False))
    return hits


def render_report(task: dict) -> str:
    """Input: terminal task dict. Output: Markdown trajectory/errors with explicit missing or unknown observations."""
    root = _safe(Path(task['runs_root']))
    points, errors, trees, repairs, finals, routing, usage_paths = [], [], [], [], [], [], []
    lanes, tool_usage, window_conflicts, probe_conflicts, qualification_watch = [], [], [], [], []
    checkpoint_inputs, model_usage_paths, http_paths = [], [], []
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or path.is_junction():
            raise ValueError('linked report evidence')
        if not path.is_file():
            continue
        if path.name == 'run_manifest.json' and path.parent.parent == root:
            lanes.append(path.parent)
        if path.name == 'planning_token_usage.json':
            usage_paths.append(path)
        if path.name in ('planning_token_usage.json', 'model_token_usage.json'):
            model_usage_paths.append(path)
        if path.name == 'input.json' and path.parts[-6:-3] == ('stages', 'ai', 'ai_checkpoint_runs'):
            checkpoint_inputs.append(path)
        if path.name == 'request_metrics.jsonl' and path.parent.name == 'runtime':
            http_paths.append(path)
        if path.name in POINT_FILES | ERROR_FILES:
            with path.open(encoding='utf-8') as stream:
                for number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                        if not isinstance(row, dict):
                            raise ValueError('not an object')
                    except (ValueError, UnicodeError):
                        errors.append(dict(code='unreadable_observation', path=str(path.relative_to(root)), line=number))
                        continue
                    source = dict(path=str(path.relative_to(root)), line=number)
                    if path.name in POINT_FILES:
                        points.append(dict(source=source, **{key: row[key] for key in POINT_KEYS if key in row}))
                    else:
                        errors.append(dict(source=source, **{key: row[key] for key in ('code', 'error', 'error_type', 'exception_type', 'message', 'reason', 'stage', 'status', 'status_code', 'response_detail', 'timestamp') if key in row}))
        elif path.name.startswith('tree-decision-') and path.suffix == '.json':
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                routing.append(dict(path=str(path.relative_to(root)), **{key: row[key] for key in
                    ('routes', 'comparisons', 'selected_node_ids', 'status', 'stop_reason') if key in row}))
            except (ValueError, TypeError):
                errors.append(dict(code='unreadable_routing_decision', path=str(path.relative_to(root))))
        elif path.name == 'experiment_tree.json' and path.parent.name == 'runtime':
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                trees.append(dict(path=str(path.relative_to(root)), tree={key: row[key]
                    for key in ('plan', 'tree', 'nodes', 'roots', 'node_states', 'status') if key in row}))
            except (ValueError, UnicodeError, TypeError):
                errors.append(dict(code='unreadable_tree', path=str(path.relative_to(root))))
        elif path.name == 'task.json' and path.parent.name == 'retrieval_research_planning':
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                answer = row.get('answer')
                resolved=row.get('result') or {}
                model_stopped=(row.get('status')=='completed' and isinstance(resolved,dict)
                    and isinstance(resolved.get('scout_stop_reason'),str) and bool(resolved['scout_stop_reason'])
                    and isinstance(answer,dict) and answer.get('designs')==[]
                    and answer.get('tree')==dict(roots=[],nodes=[]))
                tool_usage.append(_planning_tool_usage(path, row.get('input_sha256'), root,
                                                       model_stopped=model_stopped))
                if row.get('status') == 'blocked' and str(row.get('reason','')).startswith('model_not_dispatched:'):
                    # Diagnostic only; cost accounting independently validates the receipt.
                    errors.append(dict(path=str(path.relative_to(root)), status='blocked', reason=row['reason']))
                if isinstance(answer, dict):
                    trees.append(dict(path=str(path.relative_to(root)), initial_design={key: answer[key]
                        for key in ('summary', 'designs', 'tree', 'data_characteristics') if key in answer}))
            except (ValueError, UnicodeError, TypeError):
                errors.append(dict(code='unreadable_initial_design', path=str(path.relative_to(root))))
        elif path.name in {'research_record.json', 'repair_execution.json', 'runtime_status.json'}:
            try:
                row = json.loads(path.read_text(encoding='utf-8'))
                if path.name == 'research_record.json':
                    finals.append(dict(path=str(path.relative_to(root)), **{key: row[key] for key in
                        ('candidate_gate', 'approved_queue', 'user_approval', 'manual_submission_status') if key in row}))
                    if isinstance(row.get('repair'), dict):
                        repairs.append(dict(path=str(path.relative_to(root)), repair=row['repair']))
                elif path.name == 'runtime_status.json' and row.get('status') in {'blocked', 'failed'}:
                    error = dict(path=str(path.relative_to(root)), **{key: row[key] for key in
                        ('status', 'reason', 'current_stage', 'recovery_case') if key in row})
                    rejections = _platform_rejections(row)
                    if rejections:
                        error['platform_rejections'] = rejections
                    errors.append(error)
                elif path.name == 'repair_execution.json':
                    if isinstance(row.get('frontiers'),dict):
                        repairs.append(dict(path=str(path.relative_to(root)),research_frontiers=row['frontiers'],
                                            submission_qualified=False))
                    for attempt in row.get('attempts', []):
                        plan = attempt.get('plan', {})
                        if attempt.get('phase')=='unscorable':
                            from wqb.repair_unknown import window_conflict_source
                            conflict=window_conflict_source(path.parent.parent.parent,attempt)
                            if conflict is not None:
                                window_conflicts.append(conflict[1])
                                from wqb.repair_unknown import pending_window_qualification
                                watch=pending_window_qualification(path.parent.parent.parent,attempt)
                                if watch is not None: qualification_watch.append(watch)
                            else:
                                errors.append(dict(code='unverified_repair_window_conflict',path=str(path.relative_to(root))))
                        repairs.append(dict(path=str(path.relative_to(root)),
                            **{key: attempt[key] for key in ('phase', 'status', 'trace', 'comparison', 'reason') if key in attempt},
                            variants=[{key: variant[key] for key in POINT_KEYS if key in variant} for variant in plan.get('variants', [])],
                            children=[{key: child[key] for key in POINT_KEYS if key in child} for child in attempt.get('children', [])]))
            except (ValueError, TypeError, KeyError):
                errors.append(dict(code='unreadable_runtime_record', path=str(path.relative_to(root))))
    for lane in lanes:
        manifest=json.loads((lane/'run_manifest.json').read_text(encoding='utf-8'))
        probe_lane='probe_preparation_sha256' in manifest.get('start_snapshot',{})
        # Qualification must be discoverable independently of the economic
        # comparison and of the task's later research/report state.
        from wqb.qualification_watch import pending_probe_qualification,pending_scout_qualification
        for project in (pending_probe_qualification,pending_scout_qualification):
            try:
                qualification_watch.extend(project(lane))
            except (OSError,ValueError,TypeError,KeyError,StopIteration,RuntimeError):
                errors.append(dict(code='unverified_qualification_source',lane=lane.name))

        if probe_lane or (lane / 'scout_rounds').exists():
            from wqb.tree_runtime import verify_adaptive_import
            from wqb.workflow_stage_adapters import research_evidence_blocker
            try:
                from wqb.execution_package_lifecycle import RETIRED_RECEIPT,load_retired_summary
                if (lane/RETIRED_RECEIPT).is_file():
                    summary=load_retired_summary(lane)
                    archived=summary['adaptive_scout']
                    trees.append(dict(lane=lane.name,archived_tree=summary['tree']))
                    routing.append(dict(lane=lane.name,adaptive_scout=dict({key:archived[key] for key in
                        ('forks_completed','stop_reason','incumbent_identity','round_record_sha256','independent_confirmation','same_window_selection')},
                        cumulative_checked=len(archived['original_checked_rows'])),
                        adaptive_round_decisions=[dict(round=index,comparison=row['comparison'],
                            **(dict(implementation_comparisons=[r['comparison'] for r in row['implementations']],selected_implementation=row['selected_implementation']) if row.get('implementations') else {}),
                            observed_uplift=row['observed_uplift'],independent_confirmation=row['independent_confirmation'],
                            **{k:row[k] for k in ('economic_audit','ablation') if k in row})
                            for index,row in enumerate(archived['round_decisions'],2)]))
                    continue
                tree, view = verify_adaptive_import(lane, require_publication=False)
                if probe_lane and tree.get('unscorable_count',0):
                    from wqb.probe_runtime import read_measured_probe
                    probe_conflicts.extend(row['window_conflict'] for row in read_measured_probe(lane)['unscorable']
                        if row.get('status')=='UNSCORABLE')
                if research_evidence_blocker(lane):
                    raise ValueError('incremental Scout publication is unresolved')
                from wqb.historical_exploration import _verified_unretired_rounds
                decisions=_verified_unretired_rounds(lane)
                routing.append(dict(lane=lane.name, adaptive_scout=dict(
                    forks_completed=view.get('forks_completed',1+len(view['rounds'])), stop_reason=view['stop_reason'],
                    incumbent_identity=view['incumbent']['expression_hash'] if view['incumbent'] else None,
                    round_record_sha256=view['rounds'], cumulative_checked=len(view['rows']),
                    independent_confirmation='untested', same_window_selection=True,
                    **{k:tree[k] for k in ('unscorable_count','technical_rejected_count') if k in tree}),
                    adaptive_round_decisions=[dict(round=index,comparison=row['comparison'],
                        **(dict(implementation_comparisons=[r['comparison'] for r in row['implementations']],selected_implementation=row['selected_implementation']) if row.get('implementations') else {}),
                        observed_uplift=row['observed_uplift'],independent_confirmation=row['independent_confirmation'],
                            **{k:row[k] for k in ('economic_audit','ablation') if k in row})
                        for index,row in enumerate(decisions,1 if view.get('origin')=='deterministic_probe' else 2)]))
            except (OSError, ValueError, TypeError, KeyError, StopIteration, RuntimeError):
                errors.append(dict(code='unverified_incremental_scout', lane=lane.name))
    metadata = {key: task[key] for key in ('task_id', 'selection', 'status', 'reason', 'created_at', 'ended_at')}
    checked_identities = {(point['alpha_id'], point['expression_hash']) for point in points
        if point.get('status') == 'CHECKED' and isinstance(point.get('alpha_id'), str) and point['alpha_id'].strip()
        and isinstance(point.get('expression_hash'), str) and re.fullmatch('[0-9a-f]{64}', point['expression_hash'])}
    carried_identities={point['expression_hash'] for point in points if point.get('campaign_source_reference') and point.get('expression_hash')}
    unique_identities = len({digest for _, digest in checked_identities}-carried_identities)
    cost_evidence = _checkpoint_model_costs(checkpoint_inputs, model_usage_paths)
    try:
        from wqb.console_start import read_start_request
        from wqb.llm_executor import EXTERNAL_RESEARCH_INPUTS
        if EXTERNAL_RESEARCH_INPUTS.intersection(read_start_request(root).get('preplanned_config',{})):
            metadata['research_origin']='externally_seeded_backend_diagnostic'
    except (OSError,ValueError,TypeError,KeyError):
        pass
    try:
        from wqb.scout_field_contract import verified_preregistered_initials
        sources=verified_preregistered_initials(root)
        if sources:
            cost_evidence['preregistered_contrast_without_cli_model_count']=len(sources)
            cost_evidence['preregistered_external_research_tokens']=None
            metadata['research_origin']='externally_seeded_backend_diagnostic'
    except (OSError,ValueError,TypeError,KeyError):
        cost_evidence['preregistered_source_verification']='unknown'
    try:
        from wqb.probe_start import verified_probe_initials
        probe_sources=verified_probe_initials(root)
        if probe_sources:
            cost_evidence['model_free_probe_preparations']=len(probe_sources)
            cost_evidence['probe_preparation_model_tokens']=0
            metadata['research_origin']='descriptive_probe_then_autonomous_economic_scout'
    except (OSError,ValueError,TypeError,KeyError):
        cost_evidence['probe_source_verification']='unknown'
    # A ratio for bound checkpoint work only; unknown/partial receipts never become zero cost.
    measured = cost_evidence['measured_input_plus_output_tokens']
    complete_local = (measured is not None and metadata.get('research_origin')!='externally_seeded_backend_diagnostic'
                      and not cost_evidence.get('preregistered_contrast_without_cli_model_count')
                      and not cost_evidence.get('preregistered_source_verification')
                      and all(cost_evidence[key] == 0 for key in
        ('missing_or_unbound_checkpoint_receipts', 'unreadable_receipts', 'uncertain_attempts', 'detached_receipts')))
    cost_evidence['checkpoint_tokens_per_checked_identity'] = (
        measured / unique_identities if complete_local and unique_identities else None)
    metadata.update(report_version=1, point_count=len(points), error_count=len(errors),
                      **(dict(reused_historical_identity_count=len(carried_identities),checked_context_count=len(checked_identities)) if carried_identities else {}),
                    unique_checked_observation_count=len({pair for pair in checked_identities if pair[1] not in carried_identities}),
                    unique_checked_simulation_identity_count=unique_identities,
                    planning_tokens=_planning_tokens(usage_paths), planning_tool_usage=tool_usage,
                    model_cost_evidence=cost_evidence,
                    http_cost_evidence=_http_costs(http_paths),
                    observed_efficiency=_observed_efficiency(task, finals, lanes))
    lines = ['<!-- research-task-report:v1 -->', '# ' + task['task_id'], _json_block(metadata),
        '## Initial Hypotheses And Planned Tree', _json_block(trees) if trees else 'No sealed tree was recorded.',
        '## Submission Route Opportunities',
        'Recorded ATOM and Power Pool screening hits, not current submission eligibility or Regular gate passes. They do not authorize submission.',
        _json_block(_submission_route_opportunities(points)),
        '## Optimization Trajectory',
        'Every point below is a recorded observation, not proof of economic causality. Missing metrics or Alpha IDs remain unknown.']
    if qualification_watch:
        lines.extend(['## Independent Platform Qualification Watch',
            'Completed Alphas with potential type-specific qualification whose measurement windows are not comparable. '
            'A fresh complete platform check is still required; no comparison credit or approval authority.',
            _json_block(qualification_watch)])
    if not points:
        lines.append('No measured experiment was recorded; this is not evidence of no signal.')
    for index, point in enumerate(points, 1):
        lines.extend(['### Point ' + str(index), _json_block(point)])
    for stage,conflicts in (('Probe',probe_conflicts),('Repair',window_conflicts)):
        if not conflicts:continue
        lines.append('## Unscorable '+stage+' Observations')
        for proof in conflicts:
            lines.append(f"- Unscorable Alpha: {_clean(proof['alpha_id'])}; reported IS start {_clean(proof['reported_start'])}; raw PNL {_clean(proof['observed_first'])} to {_clean(proof['observed_last'])}; not comparable or qualified.")
            for metric in ('sharpe','fitness','turnover','returns'):
                if metric in proof['reported_metrics']:
                    lines.append(f"- Platform-reported (not comparable) {metric}: {_clean(str(proof['reported_metrics'][metric]))}")
    lines.extend(['## Branch Decisions And Fallbacks', _json_block(routing),
        '## Repair Decisions And Rollbacks', _json_block(repairs),
        '## Errors And Blockers', _clean(task.get('reason', '')) or 'No terminal cause recorded.',
        _json_block(errors), '## Final Outcome And Limitations',
        'Terminal status: ' + task['status'] + '. Qualification is only established by complete valid check evidence. '
        'Recorded simulation attempts are local budget charges, not platform-confirmed completions. '
        'Measured planning tokens are a legacy receipt subtotal; cached input is already included in input tokens. '
        'Input-bound model cost evidence separates confirmed pre-dispatch blocks from measured model calls and unknown outcomes; missing or unbound receipts '
        'and external model/maintenance costs prevent full workflow token attribution. HTTP cost evidence is diagnostic only. '
        'Planning tool usage is a recorded per-plan snapshot; missing attribution is unknown, and resource '
        'client dispatches are not physical HTTP attempts. '
        'Historical gate-pass throughput is not current submission eligibility. Realized USD per full-workflow token is '
        'unknown without payout attribution and complete token accounting. Unknown external outcomes remain unresolved; '
        'this report grants no submission permission.', _json_block(finals)])
    return '\n\n'.join(lines) + '\n'


def report_path(knowledge: Path, task_id: str) -> Path:
    """Input: knowledge Path and safe task ID str. Output: canonical MD path or an existing legacy report path."""
    if not isinstance(task_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',task_id):
        raise ValueError('invalid report task identity')
    path = _safe(Path(knowledge)/'researchreport'/(task_id+'.md'))
    legacy = _safe(Path(knowledge)/'machine/researchreport'/(task_id+'.md'))
    return legacy if not path.exists() and legacy.exists() else path


def publish_report(root: Path, task_id: str, knowledge: Path) -> Path:
    """Input: workspace runs Path/task ID/vault Path. Output: one idempotent terminal report Path, without models or raw copies."""
    task = read_task(root, task_id)
    if task['status'] not in TERMINAL:
        raise ValueError('report requires a terminal task')
    path = report_path(knowledge,task_id)
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    with json_lock_transition_guard(Path(task['runs_root']).parent / 'report', 5, .02, 'report publication busy'):
        if not path.exists() or task.get('recovery_generation', 0) > task.get('report_recovery_generation', 0):
            body = render_report(task)
            temporary = _safe(directory / ('.' + uuid4().hex + '.tmp'))
            try:
                temporary.write_text(body, encoding='utf-8')
                replace_staged(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        update_task(root, task_id, report_path=str(path), report_error='',
            report_recovery_generation=task.get('recovery_generation', 0))
    return path


def _historical_outcomes(text: str) -> dict:
    """Read only explicit persisted final decisions; no checked row confers candidate authority."""
    tail = text.rsplit('## Final Outcome And Limitations\n', 1)
    if len(tail) != 2:
        raise ValueError('missing final outcome section')
    block = re.search(r'```json\n(.*?)\n```\s*\Z', tail[1], re.S)
    finals = json.loads(block.group(1)) if block else None
    if not isinstance(finals, list) or any(not isinstance(row, dict) for row in finals):
        raise ValueError('invalid final outcome records')
    result = {}
    for key in ('candidate_gate', 'approved_queue', 'user_approval', 'manual_submission_status'):
        rows = {}
        for final in finals:
            values = final.get(key, [])
            if not isinstance(values, list) or any(not isinstance(row, dict) for row in values):
                raise ValueError('invalid historical ' + key)
            for row in values:
                rows.setdefault(json.dumps(row, sort_keys=True, ensure_ascii=False), row)
        result[key] = list(rows.values())
    return result


def _historical_case_reason(points: list[dict], outcomes: dict) -> str:
    """Rank observed case evidence without promoting weak measurements or candidate proposals."""
    if any(row.get('status') in ('manually_submitted', 'api_submitted', 'queued')
           for key in ('manual_submission_status', 'approved_queue') for row in outcomes[key]):
        return 'submitted_or_approved'
    if any(row.get('decision') == 'ready_for_approval'
           and isinstance(row.get('platform_alpha_id'), str) and row['platform_alpha_id'].strip()
           and isinstance(row.get('expression_hash'), str) and re.fullmatch('[0-9a-f]{64}', row['expression_hash'])
           for row in outcomes['candidate_gate']):
        return 'candidate_ready'
    if any(row.get('benchmark_label') in ('near_miss', 'repairable_signal') for row in points):
        return 'near_miss'
    return 'representative_failure'


def load_report_records(knowledge: Path, *, max_reports: int | None = None) -> list[dict]:
    """Input: vault Path. Output: in-memory research rows for existing summary readers; no duplicate ledger writes."""
    directories = [_safe(Path(knowledge) / name) for name in ('researchreport', 'machine/researchreport')]
    paths = {}
    for directory in directories:
        if directory.exists():
            for path in sorted(directory.glob('*.md')):
                paths.setdefault(path.stem, path)
    rows = []
    selected = list(paths.values())
    if max_reports is not None:
        if type(max_reports) is not int or max_reports <= 0:
            raise ValueError('report limit must be positive')
        selected = sorted(selected,key=lambda path:path.stat().st_mtime_ns)[-max_reports:]
    for path in selected:
        _safe(path)
        text = path.read_text(encoding='utf-8')
        if not text.startswith('<!-- research-task-report:v1 -->'):
            continue
        try:
            first = re.search(r'```json\n(.*?)\n```', text, re.S)
            metadata = json.loads(first.group(1))
            points = [json.loads(match) for match in re.findall(r'### Point \d+\s+```json\n(.*?)\n```', text, re.S)]
            if metadata['task_id'] != path.stem or metadata['status'] not in TERMINAL or len(points) != metadata['point_count']:
                raise ValueError('report metadata/point count mismatch')
            if any(not isinstance(point, dict) for point in points):
                raise ValueError('invalid measured point')
            outcomes = _historical_outcomes(text)
            rows.append(dict(run_id=path.stem, objective=json.dumps(metadata['selection'], ensure_ascii=False),
                final_state=metadata['status'], synced_at=metadata['ended_at'], task_report_path=path.relative_to(knowledge).as_posix(),
                backtest=points, triage=[point for point in points if point.get('hard_pass') is False], repair={},
                case_reason=_historical_case_reason(points, outcomes), **outcomes))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            rows.append(dict(run_id=path.stem, final_state='report_parse_error', backtest=[], repair={},
                task_report_path=path.relative_to(knowledge).as_posix(), reason=str(error)))
    return rows
