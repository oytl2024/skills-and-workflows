"""Measured root exhaustion; a read-only scientific allocation decision, not submission authority."""
from wqb.benchmark import SIGNAL_SHARPE_FLOOR, SIGNAL_FITNESS_FLOOR, benchmark_alpha_record
from wqb.checker import SUBMISSION_ONLY_CHECKS
from wqb.seed_policy import REQUIRED_METRICS, _check_names, _finite


def root_exhaustion(history, forks, *, run_dir=None):
    """Admit a root switch only after two distinct measured, rejected forks.

    Caller supplies the authenticated history; a single poor observation or
    absent/incomplete evidence never justifies exhausting a root. Existing
    benchmark signal floors and weak-discard labels guide allocation only.
    """
    try:
        if len(forks)<2:
            return None
        parent=history['parent']['row']['expression_hash']
        rows=history['rows']
        identities={r['expression_hash'] for r in rows}
        if (parent not in identities or len(identities)!=len(rows)
                or len(rows)<len(forks)+1 or forks[0]['baseline_identity']!=parent):
            return None
        children=set(); contrasts=[]
        for index,fork in enumerate(forks,1):
            child=fork['treatment_identity']
            if (fork['round']!=index or fork['outcome']!='rejected'
                    or fork['baseline_identity']!=parent or child==parent
                    or child not in identities or child in children):
                return None
            children.add(child)
            structure=fork.get('contrast_structure_sha256')
            hypothesis=fork.get('hypothesis')
            if (fork.get('hypothesis_status')=='proposed_unverified'
                    and isinstance(structure,str) and len(structure)==64
                    and all(c in '0123456789abcdef' for c in structure)
                    and isinstance(hypothesis,str) and hypothesis.strip()):
                contrasts.append((index,structure,' '.join(hypothesis.casefold().split())))
        # A different simulation hash is insufficient: a threshold/window
        # change alone preserves the measurement fingerprint, and identical
        # declared predictions are not distinct even if implemented differently.
        # These are conservative structural/proposed contrasts, not proof of
        # economic independence, which no syntactic check can establish.
        distinct=next(((a,b) for i,a in enumerate(contrasts) for b in contrasts[i+1:]
                       if a[1]!=b[1] and a[2]!=b[2]),None)
        if distinct is None:
            return None
        for row in rows:
            metrics=row['metrics']
            failed=_check_names(row['failed'],'FAIL')
            pending=_check_names(row['pending'],'PENDING')
            if (row['status']!='CHECKED' or row['hard_pass'] is not False
                    or row.get('benchmark_label','weak_discard')!='weak_discard' or not failed
                    or pending is None or pending-SUBMISSION_ONLY_CHECKS or failed & pending
                    or not all(_finite(metrics.get(key)) for key in REQUIRED_METRICS)
                    or metrics['sharpe']>=SIGNAL_SHARPE_FLOOR
                    or metrics['fitness']>=SIGNAL_FITNESS_FLOOR
                    or benchmark_alpha_record(row,run_dir=run_dir).label!='weak_discard'):
                return None
        return dict(reason='all_measured_arms_weak_after_two_rejected_forks',
                    parent_identity=parent,measured_count=len(rows),forks_completed=len(forks),
                    distinct_contrast_rounds=[v[0] for v in distinct],
                    contrast_structure_sha256=[v[1] for v in distinct])
    except (OSError,TypeError,KeyError,AttributeError,ValueError):
        return None


def remaining_root_config(config, budget, cost, *, elapsed_seconds, initial_tokens):
    """Narrow all three original budgets; never treat unknown charges as zero.

    initial_tokens is the observed cost of a previous initial planning attempt,
    an admission estimate only, not a provider-side maximum.
    """
    from copy import deepcopy
    try:
        cap=config['task_simulation_cap'];limit=config['planning_token_budget'];runtime=config['max_runtime_seconds']
        used=budget['task_used'];daily=budget['remaining'];tokens=cost['used_tokens']
        values=(cap,limit,runtime,used,daily,tokens,elapsed_seconds,initial_tokens)
        if (config.get('scout_root_rotation') is not True or cost['reason'] is not None
                or any(type(v) is not int or v<0 for v in values)
                or (initial_tokens<1 and config.get('deterministic_probe') is not True)
                or budget['task_limit']!=cap or cost['limit']!=limit):
            return None
        sims=min(cap-used,daily);remaining_tokens=limit-tokens;seconds=runtime-elapsed_seconds if runtime else 0
        if sims<3 or remaining_tokens<max(1,initial_tokens) or (runtime and seconds<240):
            return None
        result=deepcopy(config)
        # Every new economic root begins with fresh descriptive probes under
        # the original remaining budget; no theory-only escape path.
        result['deterministic_probe']=True
        result.update(task_simulation_cap=sims,planning_token_budget=remaining_tokens,
                      max_runtime_seconds=seconds,parallel_workflows=1,initial_hypotheses=1)
        result['research_policy'].update(parallel_workflows=1,initial_hypotheses=1)
        return result
    except (TypeError,KeyError,AttributeError,ValueError):
        return None
