"""Seal one feedback-driven Scout fork; the caller owns execution authority."""
from pathlib import Path
from wqb.research_group import _digest, _read
from wqb.scout_rounds import verify_round_owner, verify_round_liveness


def seal_review(run, claim, config, directory, owner, objective, verify_source):
    """Shared one-model broker and immutable seal; never dispatch a simulation here."""
    from wqb.retrieval_research_planning import (create_retrieval_model_runner, prepare_retrieval_design,
                                                read_design_task, _resolve_answer)
    from wqb.research_task_report import _planning_tokens
    from wqb.research_tool_service import PROGRESS_PATH
    from wqb.runtime_control import _write
    limits = claim['limits']
    bounded = dict(config, retrieval_review_owner=owner, measurement_period=claim['period'],
        plan_depth=1, initial_hypotheses=1, retrieval_max_queries=limits['resource_queries'],
        retrieval_max_validations=limits['validations'], retrieval_max_returned_bytes=limits['returned_bytes'])
    settings = claim['settings']
    for key, wire in [('decay', 'decay'), ('neutralization', 'neutralization'), ('truncation', 'truncation'),
                      ('pasteurization', 'pasteurization'), ('unit_handling', 'unitHandling'),
                      ('nan_handling', 'nanHandling'), ('language', 'language')]:
        bounded[key] = settings[wire]
    bounded['scout_fork_limit'] = claim['fork_limit']
    if 'scout_implementation_width' in config:
        bounded['scout_implementation_width']=limits['simulations']
    bounded.update({key: claim['scope'][key] for key in ('instrument_type','region','delay','universe')})
    bounded.pop('planning_contrast', None)
    bounded.pop('planning_hypothesis', None)
    bounded.pop('planning_required_fields', None)  # previous measured parent, not a rejected initial contrast, governs extension
    bounded.pop('retrieval_owner', None)
    bounded.pop('retrieval_correction_owner', None)
    def check():
        verify_round_owner(directory, owner)

    def resource_check():
        verify_round_liveness(directory, owner)

    status = 'unknown'
    detail = {}
    try:
        check()
        runner = create_retrieval_model_runner(directory, bounded, check)
        result = prepare_retrieval_design(directory, Path(_read(run / 'run_manifest.json')['knowledge_root']),
            claim['scope'], objective, bounded, model_runner=runner, check_cancelled=check,
            resource_check_cancelled=resource_check)
        task = read_design_task(directory)
        if result['status'] != 'completed':
            status = 'blocked' if task['status'] == 'blocked' else 'unknown'
            if task.get('reason', '').startswith('model_not_dispatched:'):
                detail = dict(reason=task['reason'])
        else:
            check()
            verify_source()
            resolved = _resolve_answer(task, task['answer'])
            progress = _read(directory / PROGRESS_PATH)
            if progress['charged_queries_by_origin'].get('worker_final_validation') != {'validate': 1}:
                raise ValueError('missing final validation')
            if 'scout_stop_reason' in resolved:
                detail = dict(task_sha256=task['state_sha256'],tools=progress,stop_reason=resolved['scout_stop_reason'])
                status = 'stopped'
            else:
                ids=sorted({value for node in resolved['review_tree']['nodes'] for value in node['expected_simulation_identities'].values()})
                detail = dict(identities=ids, task_sha256=task['state_sha256'], tools=progress,
                              tree=resolved['review_tree'], independent_confirmation='untested',
                              platform_qualification='untested', observed_uplift=None)
                if config.get('deterministic_probe') is True:
                    from wqb.scout_economic_audit import verify_passed_audit
                    detail['economic_audit']=verify_passed_audit(directory,task)
                    from wqb.scout_ablation import plan_ablation
                    from wqb.scout_rounds import _history
                    detail['ablation']=plan_ablation(detail['economic_audit']['ablation'],task['answer']['designs'][0],
                        resolved['resources'],claim,_history(run,claim['round']))
                    if detail['ablation']['source']=='fresh' and len(resolved['review_tree']['nodes'])!=1:
                        raise ValueError('extra ablation needs one exact treatment implementation')
                status = 'sealed'
    except Exception as error:
        detail = dict(error_type=type(error).__name__)
    paths = list(directory.rglob('planning_token_usage.json'))
    if not paths:
        # A lost worker receipt cannot be booked as a free attempt.
        missing = directory / 'planning_token_usage.json'
        _write(missing, dict(schema_version=1, attempts=[dict(attempt=1, status='unknown', usage=None)]))
        paths = [missing]
    usage = _planning_tokens(paths)
    record = dict(status=status, dispatch_allowed=False, claim_sha256=owner['claim_sha256'],
                  usage=usage, **detail)
    if status in ('sealed','stopped'):
        check()
        _write(directory / 'package.json', record)
    _write(directory / 'outcome.json', dict(status=status, record_sha256=_digest(record),
           claim_sha256=owner['claim_sha256'], usage=usage, error_type=detail.get('error_type'),
           **({'reason': detail['reason']} if 'reason' in detail else {})))
    return record
