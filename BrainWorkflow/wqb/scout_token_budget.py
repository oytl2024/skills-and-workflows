"""Task-wide post-receipt admission budget, not a provider-side token ceiling."""
from pathlib import Path
from wqb.research_tasks import _safe
from wqb.research_task_report import _checkpoint_model_costs


def token_limit(config, lanes):
    if type(lanes) is not int or not 1 <= lanes <= 16:
        raise ValueError('Scout planning lanes must be a bounded positive integer')
    value = config.get('planning_token_budget', 18000 * lanes)
    if type(value) is not int or value <= 0:
        raise ValueError('planning_token_budget must be a positive integer')
    return value


def inspect_budget(root, limit, expected_initial):
    """Count bound checkpoint receipts once; never admit a new model on uncertain cost.

    The caller serializes admission + the model invocation across the task.
    A single admitted invocation can overshoot the budget; it cannot be metered
    until the provider returns its receipt.
    """
    root = _safe(Path(root))
    inputs, receipts, origins = [], [], {}
    try:
        for name in ('input.json','planning_token_usage.json','model_token_usage.json'):
            for path in root.rglob(name):
                _safe(path)
                if name == 'input.json':
                    if path.parts[-6:-3] != ('stages','ai','ai_checkpoint_runs'):
                        continue
                    inputs.append(path)
                    parts = path.relative_to(root).parts
                    if len(parts) == 11 and parts[:2] == ('start_preflight','preplanned') and parts[3]=='retrieval':
                        origins.setdefault(parts[4], []).append(path)
                else:
                    receipts.append(path)
        from wqb.scout_field_contract import verified_preregistered_initials
        for directory in verified_preregistered_initials(root):
            origins.setdefault(directory.name, []).append(directory)
        from wqb.probe_start import verified_probe_initials
        for index,path in enumerate(verified_probe_initials(root)):
            origins.setdefault(f'lane-{index}', []).append(path)
        # A claimed but interrupted peer round without any checkpoint is not
        # proof of a free call. The task guard prevents racing an active model.
        rounds = [_safe(p) for p in root.glob('*/scout_rounds/round-*')]
        missing_round = any(sum(path.is_relative_to(round_dir) for path in inputs) != 1
                            for round_dir in rounds)
        costs = _checkpoint_model_costs(inputs, receipts)
        used = costs['measured_input_plus_output_tokens']
        unknown = (missing_round or set(origins) != {f'lane-{i}' for i in range(expected_initial)}
                   or any(len(paths)!=1 for paths in origins.values())
                   or any(costs[k] for k in ('missing_or_unbound_checkpoint_receipts','ambiguous_duplicate_attempt_directories',
                                            'detached_receipts','unreadable_receipts','uncertain_attempts'))
                   or costs['measured_attempts']+costs['confirmed_no_dispatch'] < len(inputs))
        if unknown:
            return dict(limit=limit,used_tokens=used,reason='token_usage_unknown')
        used = used or 0
        return dict(limit=limit,used_tokens=used,reason='token_budget' if used>=limit else None)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return dict(limit=limit,used_tokens=None,reason='token_usage_unknown')
