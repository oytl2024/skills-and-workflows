"""One synchronous review batch under the existing grouped client POST fence."""

import json
import os
import time

from wqb.experiment_tree import validate_tree, route_pair
from wqb.research_group import _digest, _read, group_for_run
from wqb.research_tasks import task_for_root
from wqb.research_tree import _comparison, _measurements
from wqb.runtime_control import CONTROL_ENV, DEADLINE_ENV, _write, check_submission_allowed
from wqb.scout_review import _verified_lane, verify_review_owner
from wqb.semantic_compilation import _safe
from wqb.stage_outcomes import checked_research_rows, validate_checked_rows
from wqb.tree_runtime import measured_row


def _node(run, package, claim, *, directory=None, version=3):
    from wqb.retrieval_research_planning import read_design_task
    directory = directory if directory is not None else _safe(run, 'scout_review')
    task = read_design_task(directory)
    outcome = _read(_safe(directory, 'outcome.json'))
    output = task['result']
    tree = validate_tree(output['review_tree'], output['review_resources'])['tree']
    node, = tree['nodes']
    if (claim['feedback_sha256'] != _digest(claim['feedback']) or outcome['claim_sha256'] != _digest(claim)
            or claim.get('execution_version') != version or claim['run_id'] != run.name
            or package['claim_sha256'] != _digest(claim) or outcome['status'] != 'sealed'
            or outcome['record_sha256'] != _digest(package) or task['status'] != 'completed'
            or task['state_sha256'] != package['task_sha256'] or package['tree'] != output['review_tree']
            or tree['scope'] != claim['scope'] or tree['period'] != claim['period']
            or sorted(package['identities']) != tree['simulation_identities'] or len(set(package['identities'])) != 2
            or any(v['settings'] != claim['settings'] for v in node['expected'].values())):
        raise ValueError('review seal changed')
    return node


def _results(run, package, claim, rows, location):
    node = _node(run, package, claim)
    shared = _safe(task_for_root(run.parent)[0], 'research_groups/simulation_reservations.json')
    ledger = _read(shared)
    if len(validate_checked_rows(rows)) != 2 or len({r['alpha_id'] for r in rows}) != 2:
        raise ValueError('incomplete review evidence')
    for row, arm in zip(rows, ('baseline', 'treatment'), strict=True):
        expected = node['expected'][arm]
        entry = ledger[expected['simulation_identity']]
        if (entry['group_id'] != claim['group_id'] or entry['run_id'] != run.name
                or entry['submission_status'] != 'sent' or not location or entry['progress_url'] != location
                or row['expression_hash'] != expected['simulation_identity'] or row['pending']
                or row['expression'] != expected['expression'] or row['settings'] != expected['settings']
                or row['scope'] != claim['scope'] or row['test_period'] != claim['period']):
            raise ValueError('unverified review source')
    route = route_pair(node, _measurements(rows))
    snapshot = _read(_safe(run, 'run_manifest.json'))['start_snapshot']
    comparison = _comparison(node, rows, route, snapshot)
    if comparison['outcome'] == 'inconclusive':
        raise ValueError('inconclusive review evidence')
    original = checked_research_rows(run)
    if not original or {r['alpha_id'] for r in rows} & {r['alpha_id'] for r in original}:
        raise ValueError('missing or reused original evidence')
    return dict(original_sha256=_digest(original), package_sha256=_digest(package), location=location, rows=rows,
        platform_qualification=[row['hard_pass'] for row in rows],
        comparison=comparison['outcome'], independent_confirmation='untested',
        observed_uplift='exploratory' if comparison['outcome'] == 'accepted' else None)


def verified_results(run, package, claim):
    directory = _safe(run, 'scout_review')
    result = _read(_safe(directory, 'results.json'))
    group = group_for_run(run)
    if (group.get('scout_review_version') != 3 or group['manifest_sha256'] != claim['manifest_sha256']
            or group['group_id'] != claim['group_id']
            or _read(_safe(directory, 'execution.json')) != dict(package_sha256=_digest(package))
            or _read(_safe(directory, 'checked.json')) != dict(results_sha256=_digest(result))
            or result != _results(run, package, claim, result['rows'], result['location'])):
        raise ValueError('review result changed')
    return result


def execute_review(run, owner, package, config):
    from wqb import cli, checker, simulator
    from wqb.generator import simulation_payload
    directory = _safe(run, 'scout_review')
    claim = _read(_safe(run.parent, 'scout_review_claim.json'))
    node = _node(run, package, claim)
    arms = [node['expected'][arm] for arm in ('baseline', 'treatment')]
    payloads = [simulation_payload(a['settings'], a['expression']) for a in arms]
    prior = os.environ.get(DEADLINE_ENV)
    if (os.environ.get(CONTROL_ENV) != str(run) or not prior
            or config.get('source_submit_mode', 'multi') != 'multi' or _digest(config) != claim['config_sha256']):
        return 'unresolved'
    deadline = min(float(prior), time.monotonic() + claim['limits']['execution_seconds'])

    def fence(lane, actual):
        if (lane != run or actual != [simulation_payload(a['settings'], a['expression']) for a in arms] or time.monotonic() >= deadline
                or group_for_run(run)['scout_review_version'] != 3
                or _read(_safe(directory, 'package.json')) != package
                or _node(run, package, claim) != node or _verified_lane(run)[1] != claim['feedback']):
            raise ValueError('review authority changed')
        verify_review_owner(directory, owner, sealed=True)

    with _safe(directory, 'execution.json').open('x', encoding='utf8') as stream:
        json.dump(dict(package_sha256=_digest(package)), stream)
    try:
        os.environ[DEADLINE_ENV] = str(deadline)
        fence(run, payloads)
        client = cli.build_client(dict(request_timeout_seconds=config.get('request_timeout_seconds', 30),
            max_retries=config.get('max_retries', 1), base_backoff_seconds=config.get('base_backoff_seconds', 3),
            active_workflow_run_dir=str(run)))
        client.measurement_window_required = True
        client.before_simulation_reservation = fence
        location = simulator.submit_multisimulation(client, payloads)
        progress = simulator.poll_simulation(client, location, max_retry_after_wait_seconds=120)
        ids = simulator.resolve_multisimulation_alpha_ids(client, progress, expected_count=2)
        rows = []
        for alpha_id, arm in zip(ids, arms, strict=True):
            rows.append(fetch_measured_arm(client, alpha_id, arm, claim['scope'], run.name))
        result = _results(run, package, claim, rows, location)
        if _verified_lane(run)[1] != claim['feedback']:
            raise ValueError('original feedback changed')
        check_submission_allowed()
        _write(directory / 'results.json', result)
        _write(directory / 'checked.json', dict(results_sha256=_digest(result)))
        return 'checked'
    except Exception as error:
        _write(directory / 'unresolved.json', dict(error_type=type(error).__name__))
        return 'unresolved'
    finally:
        os.environ[DEADLINE_ENV] = prior


def fetch_measured_arm(client, alpha_id, arm, scope, lane_id):
    """Shared exact checked Alpha measurement, never a new POST."""
    from wqb import checker
    detail = client.get_json('/alphas/' + alpha_id)
    if (detail['id'] != alpha_id or detail['regular']['code'] != arm['expression']
            or any(detail['settings'].get(k) != v for k, v in arm['settings'].items())):
        raise ValueError('returned Alpha differs from sealed arm')
    summary = checker.fetch_check_summary(client, alpha_id, alpha_detail=detail)
    return measured_row(dict(status='CHECKED', alpha_id=alpha_id, scope=scope,
        expression=arm['expression'], expression_hash=arm['simulation_identity'], settings=arm['settings'],
        hard_pass=summary.hard_pass, metrics=summary.metrics, failed=[c.name for c in summary.failed],
        pending=[c.name for c in summary.pending], warnings=[c.name for c in summary.warnings]), lane_id)


def review_view(run):
    """Read-only cumulative Scout view. Never enqueue Repair or change candidate gates."""
    from wqb.benchmark_rules import load_run_benchmark_rules
    from wqb.seed_policy import select_seeds
    directory = _safe(run, 'scout_review')
    claim = _read(_safe(run.parent, 'scout_review_claim.json'))
    result = verified_results(run, _read(_safe(directory, 'package.json')), claim)
    original = checked_research_rows(run)
    rows = result['rows']
    retained = _read(_safe(run, 'runtime/tree_execution.json'))['retained_expression_hashes']
    eligible = [row for row in original if row['expression_hash'] in retained]
    eligible.append(rows[int(result['comparison'] == 'accepted')])
    rules = load_run_benchmark_rules(run)
    seeds = select_seeds(eligible, {}, benchmark_rules=rules) if rules is not None else None
    return dict(rows=rows, comparison=result['comparison'], observed_uplift=result['observed_uplift'],
        independent_confirmation='untested', cumulative_checked=len(original) + len(rows),
        cumulative_hard_pass=sum(row['hard_pass'] for row in original + rows),
        seed_identities=[item['identity']['expression_hash'] for item in seeds['selected']] if seeds else None)
