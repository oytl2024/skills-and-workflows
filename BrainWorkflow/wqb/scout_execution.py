"""Verify the sealed incremental fork and fetch the exact checked measurement."""
from wqb.experiment_tree import validate_tree
from wqb.research_group import _digest, _read
from wqb.semantic_compilation import _safe
from wqb.tree_runtime import measured_row


def _node(run, package, claim, *, directory):
    from wqb.retrieval_research_planning import read_design_task
    task = read_design_task(directory)
    outcome = _read(_safe(directory, 'outcome.json'))
    output = task['result']
    tree = validate_tree(output['review_tree'], output['review_resources'])['tree']
    node, = tree['nodes']
    if (claim['feedback_sha256'] != _digest(claim['feedback']) or outcome['claim_sha256'] != _digest(claim)
            or claim['run_id'] != run.name
            or package['claim_sha256'] != _digest(claim) or outcome['status'] != 'sealed'
            or outcome['record_sha256'] != _digest(package) or task['status'] != 'completed'
            or task['state_sha256'] != package['task_sha256'] or package['tree'] != output['review_tree']
            or tree['scope'] != claim['scope'] or tree['period'] != claim['period']
            or sorted(package['identities']) != tree['simulation_identities'] or len(set(package['identities'])) != 2
            or any(v['settings'] != claim['settings'] for v in node['expected'].values())):
        raise ValueError('review seal changed')
    return node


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
