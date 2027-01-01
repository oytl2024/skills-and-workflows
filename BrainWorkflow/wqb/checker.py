import time
from dataclasses import replace
import math
import requests
from typing import Any

from wqb.candidate_evidence import (capture_evidence_revision, load_candidate_evidence, save_candidate_evidence,
    check_identity_matches, _checks, merge_checks, _theme_occurrences, REQUIRED_BASELINE_CHECKS, REQUIRED_CORRELATION_CHECKS, SUBMISSION_CHECKS)
from wqb.models import CheckItem, CheckSummary
from wqb.measurement_window import EVIDENCE_KEY, fetch_window_evidence


CHECK_RESPONSE_RETRIES = 3
CHECK_RESPONSE_RETRY_SECONDS = 5.0
WARNING_RESULTS = {"WARNING"}
PASS_RESULTS = {"PASS"}
PENDING_RESULTS = {"PENDING"}
SUBMISSION_ONLY_CHECKS = SUBMISSION_CHECKS
BASELINE_REQUIRED_CHECKS = REQUIRED_BASELINE_CHECKS


def _window_metrics(client, alpha_id: str, metrics: dict, alpha: dict | None = None) -> dict:
    """Input: client, Alpha ID, metrics and optional raw detail. Output: copied metrics with opt-in actual proof."""
    if getattr(client, 'measurement_window_required', False) is not True or metrics.get('endDate'):
        return metrics
    if alpha is None:
        alpha = client.get_json(f'/alphas/{alpha_id}')
    return {**metrics, EVIDENCE_KEY: fetch_window_evidence(client, alpha_id, alpha)}


def reported_baseline_shortfalls(metrics):
    """Research-only diagnostic from numeric platform WARNING threshold evidence."""
    checks=_checks({'is':metrics}) or []
    names=set()
    for item in checks:
        if (item['name'] not in ('LOW_SHARPE','LOW_FITNESS','LOW_2Y_SHARPE')
                or item['result'].upper()!='WARNING'):
            continue
        value=item.get('value')
        limit=next((item[key] for key in ('limit','threshold','cutoff') if item.get(key) is not None),None)
        try:
            if (type(value) in (int,float) and type(limit) in (int,float)
                    and math.isfinite(value) and math.isfinite(limit) and value<limit):
                names.add(item['name'])
        except OverflowError:
            continue
    return names


def research_failed_view(row):
    """Add numeric shortfalls only to an analysis copy, never platform check evidence."""
    items=list(row.get('failed',[]))
    names={item.get('name') if isinstance(item,dict) else item for item in items}
    metrics=row.get('metrics',{})
    try:
        complete_metrics=isinstance(metrics,dict) and all(type(metrics.get(key)) in (int,float) and math.isfinite(metrics[key])
            for key in ('sharpe','fitness','returns','turnover'))
    except OverflowError:
        complete_metrics=False
    if not row.get('hard_pass') and complete_metrics:
        # A newer platform summary may have updated a stale detail warning.
        raw_warnings=row.get('warnings',[])
        confirmed=set()
        if isinstance(raw_warnings,list):
            for item in raw_warnings:
                name=item if isinstance(item,str) else (item.get('name') if isinstance(item,dict)
                    and item.get('result')=='WARNING' else None)
                if isinstance(name,str):
                    confirmed.add(name)
        items.extend(sorted((reported_baseline_shortfalls(metrics) & confirmed)-names))
    return items


def classify_check_response(alpha_id: str, check_response: dict[str, Any], metrics: dict[str, Any]) -> CheckSummary:
    """Input: alpha id, check JSON, metrics. Output: classified check summary for candidate gating."""
    checks = _checks(check_response) or []
    failed: list[CheckItem] = []
    warnings: list[CheckItem] = []
    pending: list[CheckItem] = []

    if not checks:
        pending.append(CheckItem(name="NO_CHECKS", result="PENDING"))

    for item in checks:
        name = str(item.get("name", "UNKNOWN"))
        result = str(item.get("result", "UNKNOWN")).upper()
        check_item = CheckItem(
            name=name,
            result=result,
            value=item.get("value"),
            limit=next((item[key] for key in ("limit", "threshold", "cutoff") if item.get(key) is not None), None),
        )
        if result in PASS_RESULTS:
            continue
        if result in WARNING_RESULTS:
            warnings.append(check_item)
            continue
        if result in PENDING_RESULTS:
            pending.append(check_item)
            continue
        failed.append(check_item)

    hard_pass = not failed and not pending
    return CheckSummary(
        alpha_id=alpha_id,
        hard_pass=hard_pass,
        failed=failed,
        warnings=warnings,
        pending=pending,
        metrics=metrics,
    )


def fetch_check_summary(
    client,
    alpha_id: str,
    max_check_retries: int = CHECK_RESPONSE_RETRIES,
    sleep_seconds: float = CHECK_RESPONSE_RETRY_SECONDS,
    sleep_func=time.sleep,
    *,
    alpha_detail: dict | None = None,
    submission_route_screen: bool = True,
) -> CheckSummary:
    """Input: WQB client and alpha id. Output: classified check summary. Fetch alpha detail and check JSON."""
    cached = load_candidate_evidence(client, alpha_id)
    if cached is not None:
        metrics=_window_metrics(client, alpha_id, cached[1], alpha_detail)
        summary=classify_check_response(alpha_id,cached[0],metrics)
        # Cached evidence is still bound to its exact Alpha; do not invent a
        # fresh type-specific correlation if the full response was not retained.
        if submission_route_screen and alpha_detail is not None:
            from wqb.submission_routes import screen_routes
            routes=screen_routes(alpha_id,alpha_detail,_checks(cached[0]) or [],full_check=False,
                                 regular_hard_pass=summary.hard_pass)
            if routes is not None:summary=replace(summary,metrics={**metrics,'submission_routes':routes})
        return summary
    evidence_revision = capture_evidence_revision(client, alpha_id)
    alpha = alpha_detail if alpha_detail is not None else client.get_json(f"/alphas/{alpha_id}")
    metrics = alpha.get("is", {}) if isinstance(alpha, dict) else {}
    if not isinstance(metrics, dict):
        metrics = {}
    metrics = _window_metrics(client, alpha_id, metrics, alpha)
    audit = {"evidence_source": "fresh", "checked_at": time.time(),
             "expires_at": None, "persistence_status": "ineligible"}
    # This local evidence key is never accepted from the detail endpoint;
    # only a validated full response may install authoritative check facts.
    metrics = {k:v for k,v in metrics.items() if k!='platform_full_checks'}
    baseline_checks = _checks(alpha) or []
    if not check_identity_matches(alpha_id, alpha, {}):
        baseline_checks = []
    baseline = [item for item in baseline_checks if isinstance(item, dict)
                and item.get("name") not in SUBMISSION_ONLY_CHECKS]
    names = {item.get("name") for item in baseline if isinstance(item.get("name"), str)}
    baseline_ready = (BASELINE_REQUIRED_CHECKS.issubset(names)
                      and all(str(item.get("result", "UNKNOWN")).upper() in PASS_RESULTS | WARNING_RESULTS
                              for item in baseline))
    from wqb.submission_routes import power_pool_screen,atom_screen,screen_routes
    pp_precheck=power_pool_screen(alpha_id,alpha,baseline_checks) if submission_route_screen else None
    pp_needs_check=bool(pp_precheck and pp_precheck['should_check'])
    atom_precheck=atom_screen(alpha_id,alpha,baseline_checks) if submission_route_screen else None
    atom_needs_check=bool(atom_precheck and atom_precheck['should_check'])
    route_needs_check=pp_needs_check or atom_needs_check
    def baseline_result(optional_unavailable=False):
        summary = classify_check_response(alpha_id, {"is": {"checks": baseline_checks}}, metrics)
        if baseline_checks and not BASELINE_REQUIRED_CHECKS.issubset(names):
            summary = replace(summary, hard_pass=False, pending=[
                *summary.pending, CheckItem(name="NO_CHECKS", result="PENDING")])
        routes=screen_routes(alpha_id,alpha,baseline_checks,full_check=False,regular_hard_pass=summary.hard_pass) if submission_route_screen else None
        if routes is not None and optional_unavailable:
            if pp_needs_check:routes['power_pool']['unresolved'].append('power_pool_full_check_unavailable')
            if atom_needs_check:routes['atom']['unresolved'].append('atom_full_check_unavailable')
        return replace(summary, metrics={**metrics, "candidate_evidence": audit,
            **(dict(submission_routes=routes) if routes is not None else {})})
    if not baseline_ready and not route_needs_check:
        return baseline_result()
    check_response = None
    for attempt in range(max_check_retries + 1):
        try:
            check_response = client.get_json(f"/alphas/{alpha_id}/check")
            break
        except ValueError:
            if attempt >= max_check_retries:
                if not baseline_ready and route_needs_check:return baseline_result(optional_unavailable=True)
                # Completed baseline evidence must survive an empty full-check
                # response. The same missing-check projection as a malformed
                # full payload is recoverable, never qualification.
                if baseline_ready:
                    check_response = {}
                    break
                raise
            sleep_func(sleep_seconds)
        except requests.RequestException as error:
            response=getattr(error,'response',None)
            status=getattr(response,'status_code',None)
            if (status!=429 and (status in {404,500,502,503,504}
                    or isinstance(error,(requests.Timeout,requests.ConnectionError)))):
                if not baseline_ready and route_needs_check:return baseline_result(optional_unavailable=True)
                if baseline_ready:
                    check_response = {}
                    break
            raise
    if not isinstance(check_response, dict):
        check_response = {}
    latest_checks = _checks(check_response) if check_identity_matches(alpha_id, alpha, check_response) else None
    if not latest_checks and not baseline_ready and route_needs_check:
        return baseline_result(optional_unavailable=True)
    merged = {item["name"]: item for item in baseline_checks}
    if not latest_checks:
        merged["NO_CHECKS"] = {"name": "NO_CHECKS", "result": "PENDING"}
    else:
        latest = {item['name']: item for item in latest_checks}
        merged=merge_checks(alpha,check_response,baseline_checks,latest_checks)
        if len(_theme_occurrences(alpha))>1 or len(_theme_occurrences(check_response))>1:
            metrics={**metrics,'theme_check_observations':dict(detail=_theme_occurrences(alpha),check_response=_theme_occurrences(check_response))}
        for name in sorted(REQUIRED_CORRELATION_CHECKS):
            if name not in latest or latest[name]['result'].upper() == 'WARNING':
                merged[name] = {'name': name, 'result': 'PENDING'}
    if latest_checks:
        # Keep the actual full endpoint distinct from the original detail.
        # Do not store auxiliary account peers or theme payloads in model facts.
        from wqb.candidate_evidence import project_full_check_facts
        facts=project_full_check_facts(check_response)
        metrics={**metrics,'platform_full_checks':facts}
    summary = classify_check_response(alpha_id, {"is": {"checks": list(merged.values())}}, metrics)
    if not baseline_ready:
        # Extra type-specific checks may never bypass the existing Regular evidence gate.
        summary=replace(summary,hard_pass=False)
    pp_full_check=bool(latest_checks and any(item.get('name')=='POWER_POOL_CORRELATION' for item in latest_checks))
    routes=screen_routes(alpha_id,alpha,list(merged.values()),full_check=pp_full_check,regular_hard_pass=summary.hard_pass,
        atom_full_names={item['name'] for item in latest_checks or []}) if submission_route_screen else None
    if routes is not None:metrics={**metrics,'submission_routes':routes}
    if summary.hard_pass:
        audit = save_candidate_evidence(client, alpha_id, alpha, check_response, evidence_revision)
    else:
        audit["checked_at"] = time.time()
    return replace(summary, metrics={**metrics, "candidate_evidence": audit})
