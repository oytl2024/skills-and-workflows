"""Verify the sealed incremental fork and fetch the exact checked measurement."""
from wqb.experiment_tree import validate_tree
from wqb.research_group import _digest, _read
from wqb.semantic_compilation import _safe
from wqb.tree_runtime import measured_row


def _nodes(run, package, claim, *, directory):
    from wqb.retrieval_research_planning import read_design_task
    task = read_design_task(directory)
    outcome = _read(_safe(directory, 'outcome.json'))
    output = task['result']
    tree = validate_tree(output['review_tree'], output['review_resources'])['tree']
    from wqb.scout_implementation import current_nodes
    nodes=current_nodes(tree,claim['limits'].get('simulations',1))
    if (claim['feedback_sha256'] != _digest(claim['feedback']) or outcome['claim_sha256'] != _digest(claim)
            or claim['run_id'] != run.name
            or package['claim_sha256'] != _digest(claim) or outcome['status'] != 'sealed'
            or outcome['record_sha256'] != _digest(package) or task['status'] != 'completed'
            or task['state_sha256'] != package['task_sha256'] or package['tree'] != output['review_tree']
            or tree['scope'] != claim['scope'] or tree['period'] != claim['period']
            or sorted(package['identities']) != tree['simulation_identities'] or len(set(package['identities'])) != 1+len(nodes)
            or any(v['settings'] != claim['settings'] for n in nodes for v in n['expected'].values())):
        raise ValueError('review seal changed')
    if task['identity']['config'].get('deterministic_probe') is True:
        from wqb.scout_economic_audit import verify_passed_audit
        if package.get('economic_audit')!=verify_passed_audit(directory,task):
            raise ValueError('economic audit seal changed')
    return nodes


def _node(run,package,claim,*,directory,identity=None):
    nodes=_nodes(run,package,claim,directory=directory)
    if identity is not None:
        nodes=[n for n in nodes if n['expected']['treatment']['simulation_identity']==identity]
    if len(nodes)!=1:raise ValueError('Scout treatment selection is not unique')
    return nodes[0]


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
