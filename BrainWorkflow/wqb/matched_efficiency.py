"""Offline matched research accounting. No network, trading, or model dispatch.

Task report observations cannot by themselves attest to matched execution or a
prospective independent test. Only the controlled synthetic policy fixture is
eligible for this module's matched comparison flag.
"""
from copy import deepcopy
from datetime import date
import hashlib
import json
import random
from pathlib import Path
import re

ARMS = ('static', 'visible', 'masked')
REGIMES = ('signal', 'null', 'reverse')
TERMINAL = {'stopped', 'failed', 'stalled', 'awaiting_submission', 'completed_no_candidate'}
HEX = re.compile(r'[0-9a-f]{64}\Z')
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')
CONDITIONS = {'model', 'reasoning', 'cache_sha256', 'resource_sha256', 'validator_sha256',
              'simulation_cap', 'checkpoint_token_cap', 'wall_seconds_cap', 'train_window', 'holdout_window'}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
        separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _count(value):
    return type(value) is int and value >= 0


def _number(value):
    return (type(value) in (int, float) and 0 <= value < 1e15)


def _sha(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def _id(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def _window(value):
    if not isinstance(value, list) or len(value) != 2 or not all(type(x) is str for x in value):
        raise ValueError('explicit chronological window required')
    start, end = (date.fromisoformat(x) for x in value)
    if [start.isoformat(), end.isoformat()] != value or start > end:
        raise ValueError('invalid chronological window')
    return start, end


def freeze_cohort(spec):
    """Validate and detach the prospective cohort. Digest integrity, not a trusted timestamp."""
    if (not isinstance(spec, dict) or set(spec) != {'schema_version', 'source', 'cohort_id', 'conditions', 'episodes'}
            or type(spec['schema_version']) is not int or spec['schema_version'] != 1
            or spec['source'] not in ('synthetic', 'task_report') or not _id(spec['cohort_id'])):
        raise ValueError('invalid cohort spec')
    conditions = spec['conditions']
    if not isinstance(conditions, dict) or set(conditions) != CONDITIONS:
        raise ValueError('explicit common conditions required')
    if (not all(_id(conditions[key]) for key in ('model', 'reasoning'))
            or not all(_sha(conditions[key]) for key in ('cache_sha256', 'resource_sha256', 'validator_sha256'))
            or any(not _count(conditions[k]) or conditions[k] < (2 if k == 'simulation_cap' else 1)
                   for k in ('simulation_cap', 'checkpoint_token_cap', 'wall_seconds_cap'))
            or _window(conditions['train_window'])[1] >= _window(conditions['holdout_window'])[0]):
        raise ValueError('invalid common budget, configuration or holdout')
    episodes = spec['episodes']
    if not isinstance(episodes, list) or not 1 <= len(episodes) <= 10_000:
        raise ValueError('explicit bounded cohort required')
    ids, tasks = set(), set()
    for episode in episodes:
        if (not isinstance(episode, dict) or set(episode) != {'episode_id', 'regime', 'initial_pair_sha256', 'scenario_sha256', 'tasks'}
                or not _id(episode['episode_id']) or not _id(episode['regime']) or episode['episode_id'] in ids
                or not all(_sha(episode[k]) for k in ('initial_pair_sha256', 'scenario_sha256'))
                or not isinstance(episode['tasks'], dict) or set(episode['tasks']) != set(ARMS)):
            raise ValueError('invalid matched episode')
        ids.add(episode['episode_id'])
        for task in episode['tasks'].values():
            if not _id(task) or task in tasks:
                raise ValueError('duplicate or invalid predeclared task identity')
            tasks.add(task)
    return dict(spec=deepcopy(spec), sha256=_hash(spec))


def _verified(manifest):
    if (not isinstance(manifest, dict) or set(manifest) != {'spec', 'sha256'}
            or freeze_cohort(manifest['spec'])['sha256'] != manifest['sha256']):
        raise ValueError('cohort manifest changed')
    return manifest['spec']


def _condition(spec, episode):
    return _hash(dict(common=spec['conditions'], episode_id=episode['episode_id'],
                     initial_pair_sha256=episode['initial_pair_sha256'], scenario_sha256=episode['scenario_sha256']))


def condition_hash(manifest, episode_id):
    spec = _verified(manifest)
    matches = [e for e in spec['episodes'] if e['episode_id'] == episode_id]
    if len(matches) != 1:
        raise ValueError('unknown episode')
    return _condition(spec, matches[0])


def _project_report(report):
    """Read the existing terminal-task metadata, retain only recognized numeric evidence."""
    if not isinstance(report, dict):
        raise ValueError('report metadata object required')
    http = report.get('http_cost_evidence')
    http = http if isinstance(http,dict) else {}
    cost = report.get('model_cost_evidence')
    cost = cost if isinstance(cost, dict) else {}
    efficiency = report.get('observed_efficiency')
    efficiency = efficiency if isinstance(efficiency, dict) else {}
    coverage = efficiency.get('lane_attempt_coverage')
    coverage = coverage if isinstance(coverage, dict) else {}
    measured = cost.get('measured_input_plus_output_tokens')
    subtotal = cost.get('measured_subtotal')
    from wqb.model_preflight import REASONS
    no_dispatch = cost.get('confirmed_no_dispatch', 0)
    reasons = cost.get('no_dispatch_reasons', {})
    no_dispatch_valid = (_count(no_dispatch) and isinstance(reasons, dict)
        and all(key in REASONS and _count(n) and n > 0 for key, n in reasons.items())
        and sum(reasons.values()) == no_dispatch)
    complete = (cost.get('coverage') == 'checkpoint_bound_reported_cli_usage_only'
                and _count(measured) and isinstance(subtotal, dict)
                and all(_count(subtotal.get(k)) for k in ('input_tokens', 'cached_input_tokens', 'output_tokens'))
                and subtotal['input_tokens'] + subtotal['output_tokens'] == measured
                and subtotal['cached_input_tokens'] <= subtotal['input_tokens']
                and _count(cost.get('checkpoint_attempt_directories')) and cost['checkpoint_attempt_directories'] > 0
                and _count(cost.get('receipts_found')) and cost['receipts_found'] == cost['checkpoint_attempt_directories']
                and no_dispatch_valid and no_dispatch < cost['receipts_found']
                and _count(cost.get('measured_attempts'))
                and cost['measured_attempts'] >= cost['receipts_found'] - no_dispatch
                and all(_count(cost.get(k)) and cost[k] == 0 for k in
                        ('missing_or_unbound_checkpoint_receipts', 'unreadable_receipts', 'detached_receipts', 'uncertain_attempts')))
    attempts = efficiency.get('recorded_simulation_attempts')
    attempts_complete = (_count(attempts) and _count(coverage.get('lanes_found')) and coverage['lanes_found'] > 0
                         and _count(coverage.get('lanes_measured')) and coverage['lanes_found'] == coverage['lanes_measured'])
    checked = report.get('unique_checked_simulation_identity_count')
    passed = efficiency.get('unique_gate_pass_expression_count')
    wall = efficiency.get('wall_seconds')
    return dict(terminal=isinstance(report.get('status'),str) and report['status'] in TERMINAL,
        tokens=measured if _count(measured) else None, tokens_complete=complete,
        attempts=attempts if _count(attempts) else None, attempts_complete=attempts_complete,
        checked=checked if _count(checked) else None, passed=passed if _count(passed) else None,
        wall=wall if _number(wall) else None,
        http_attempts=http['recorded_http_attempts'] if _count(http.get('recorded_http_attempts')) else None,
        submit_payloads=http['recorded_simulation_submit_payload_count'] if _count(http.get('recorded_simulation_submit_payload_count')) else None)


def receipt_from_report(report):
    """An observational adapter, deliberately does not claim matched conditions or holdout."""
    if not isinstance(report, dict) or not _id(report.get('task_id')):
        raise ValueError('task report identity required')
    fields = ('task_id','status','unique_checked_simulation_identity_count','observed_efficiency','model_cost_evidence','http_cost_evidence')
    return dict(task_id=report['task_id'], report={key:deepcopy(report[key]) for key in fields if key in report})


def load_task_report(path):
    """Read only the first JSON metadata block from the existing Markdown report."""
    from wqb.research_tasks import _safe
    path = _safe(Path(path))
    with path.open('rb') as stream:
        header = stream.read(256_000).decode('utf-8', errors='replace')
    match = re.match(r'<!-- research-task-report:v1 -->\s*# ([A-Za-z0-9_-]{1,128})\s*```json\r?\n(.*?)\r?\n```',header,re.S)
    if not match:
        raise ValueError('missing or oversized task report header')
    metadata = json.loads(match.group(2))
    if (not isinstance(metadata,dict) or type(metadata.get('report_version')) is not int
            or metadata['report_version'] != 1 or metadata.get('task_id') != match.group(1)):
        raise ValueError('task report metadata identity mismatch')
    return receipt_from_report(metadata)


def _inspect(spec, episode, receipt, digest):
    report = receipt.get('report')
    if not isinstance(report, dict) or report.get('task_id') != receipt['task_id']:
        raise ValueError('receipt and report task identity differ')
    evidence = _project_report(report)
    conditions = spec['conditions']
    problems = []
    if not evidence['terminal']:
        problems.append('nonterminal')
    if not evidence['tokens_complete']:
        problems.append('checkpoint_tokens_incomplete')
    if not evidence['attempts_complete']:
        problems.append('simulation_charges_incomplete')
    if (evidence['checked'] is None or evidence['passed'] is None or
            (evidence['checked'] is not None and evidence['passed'] is not None and evidence['passed'] > evidence['checked']) or
            (evidence['checked'] is not None and evidence['attempts'] is not None and evidence['checked'] > evidence['attempts'])):
        problems.append('outcome_counts_unverified')
    if evidence['wall'] is None or evidence['wall'] <= 0:
        problems.append('wall_time_unknown')
    if any(evidence[key] is not None and evidence[key] > conditions[cap] for key, cap in
           (('tokens', 'checkpoint_token_cap'), ('attempts', 'simulation_cap'), ('wall', 'wall_seconds_cap'))):
        problems.append('over_budget')
    independent = None
    evidence['holdout_tested'] = None
    if spec['source'] != 'synthetic':
        problems.append('actual_execution_and_holdout_unverified')
    else:
        if receipt.get('manifest_sha256') != digest or receipt.get('condition_sha256') != _condition(spec, episode):
            problems.append('condition_binding_mismatch')
        checked = receipt.get('checked_identities')
        gate = receipt.get('gate_pass_identities')
        selection = receipt.get('selection')
        if (not isinstance(checked, list) or any(not _sha(x) for x in checked)
                or len(set(checked)) != len(checked) or len(checked) != evidence['checked']
                or not isinstance(gate,list) or any(not _sha(x) for x in gate)
                or len(set(gate)) != len(gate) or len(gate) != evidence['passed'] or not set(gate) <= set(checked)
                or not isinstance(selection, dict) or selection.get('holdout_window') != conditions['holdout_window']):
            problems.append('selection_or_holdout_unverified')
        elif selection.get('identity') is None and evidence['passed'] == 0 and selection.get('independent_pass') is None:
            independent = False  # no candidate selected, not an observed negative holdout
            evidence['holdout_tested'] = False
        elif selection.get('identity') in gate and type(selection.get('independent_pass')) is bool:
            independent = selection['independent_pass']
            evidence['holdout_tested'] = True
        else:
            problems.append('selection_or_holdout_unverified')
    return evidence, independent, problems


def _subtotal(rows, key):
    values = [row[key] for row in rows if row[key] is not None]
    return sum(values) if values else None


def assess_cohort(manifest, receipts):
    """Aggregate every predeclared episode, withholding arm ratios if ANY comparison arm is unverified."""
    spec = _verified(manifest)
    expected = {task for episode in spec['episodes'] for task in episode['tasks'].values()}
    received = {}
    for row in receipts:
        if not isinstance(row, dict) or not _id(row.get('task_id')) or row['task_id'] not in expected or row['task_id'] in received:
            raise ValueError('unexpected or duplicate task receipt')
        received[row['task_id']] = row
    by_arm = {}
    paired = {arm:{} for arm in ARMS}
    problems_by_task = {}
    for arm in ARMS:
        rows, independent = [], []
        missing = 0
        for episode in spec['episodes']:
            task = episode['tasks'][arm]
            if task not in received:
                missing += 1
                problems_by_task[task] = ['missing_episode']
                continue
            evidence, passed_holdout, problems = _inspect(spec, episode, received[task], manifest['sha256'])
            rows.append(evidence)
            independent.append(passed_holdout)
            paired[arm][episode['episode_id']] = (evidence,passed_holdout)
            if problems:
                problems_by_task[task] = problems
        by_arm[arm] = dict(expected_episodes=len(spec['episodes']), missing_episodes=missing,
            terminal_episodes=sum(row['terminal'] for row in rows),
            observed_checkpoint_token_subtotal=_subtotal(rows,'tokens'),
            observed_simulation_attempt_subtotal=_subtotal(rows,'attempts'),
            observed_checked_identity_subtotal=_subtotal(rows,'checked'),
            observed_historical_pass_subtotal=_subtotal(rows,'passed'),
            observed_wall_subtotal=_subtotal(rows,'wall'),
            observed_http_attempt_subtotal=_subtotal(rows,'http_attempts'),
            observed_submit_payload_subtotal=_subtotal(rows,'submit_payloads'),
            independent_passes=(sum(independent) if not missing and all(x is not None for x in independent) else None),
            holdout_tested_episodes=(sum(row['holdout_tested'] for row in rows) if not missing
                                    and all(row['holdout_tested'] is not None for row in rows) else None),
            no_selection_episodes=(sum(not row['holdout_tested'] for row in rows) if not missing
                                    and all(row['holdout_tested'] is not None for row in rows) else None))
    matched = spec['source'] == 'synthetic' and not problems_by_task
    for out in by_arm.values():
        passed = out['observed_historical_pass_subtotal']
        tokens = out['observed_checkpoint_token_subtotal']
        checked = out['observed_checked_identity_subtotal']
        wall = out['observed_wall_subtotal']
        out.update(historical_passes_per_checkpoint_token=passed/tokens if matched and tokens else None,
                   historical_passes_per_checked_identity=passed/checked if matched and checked else None,
                   historical_passes_per_wall_hour=3600*passed/wall if matched and wall else None,
                   independent_passes_per_episode=out['independent_passes']/out['expected_episodes'] if matched else None)
        if not matched:
            for key in ('independent_passes','holdout_tested_episodes','no_selection_episodes'):
                out[key] = None
    contrasts = None
    if matched:
        contrasts = {}
        for left,right in (('visible','static'),('visible','masked'),('masked','static')):
            differences = []
            for episode in spec['episodes']:
                left_row,left_pass = paired[left][episode['episode_id']]
                right_row,right_pass = paired[right][episode['episode_id']]
                differences.append((left_row['passed']-right_row['passed'],
                    int(left_pass)-int(right_pass),left_row['tokens']-right_row['tokens']))
            contrasts[f'{left}_vs_{right}'] = dict(
                historical_pass_delta_total=sum(row[0] for row in differences),
                independent_pass_delta_total=sum(row[1] for row in differences),
                independent_wins=sum(row[1]>0 for row in differences),
                independent_ties=sum(row[1]==0 for row in differences),
                independent_losses=sum(row[1]<0 for row in differences),
                checkpoint_token_delta_total=sum(row[2] for row in differences))
    return dict(manifest_sha256=manifest['sha256'], source=spec['source'],
        units='synthetic_fixture_units_not_measured_tokens_or_seconds' if spec['source']=='synthetic' else 'observed_report_subtotals',
        matched_synthetic_comparison=matched, by_arm=by_arm, paired_contrasts=contrasts, problems_by_task=problems_by_task,
        full_workflow_tokens=None, all_http_attempts=None, realized_usd_per_full_workflow_token=None)


def _synthetic_tables(seed, regime):
    """Pre-generate a shared finite candidate table; policies receive only training observations."""
    rng = random.Random(seed)
    preferred = rng.randrange(2)
    target = preferred if regime == 'signal' else 1-preferred if regime == 'reverse' else None
    train, holdout = {}, {}
    for branch in range(2):
        for child in range(5):
            identity = _hash([seed, regime, branch, child])
            train[identity] = (1.25 if branch == preferred else -.25) + rng.gauss(0,.35)
            holdout[identity] = (1.25 if branch == target else -.25 if target is not None else .5) + rng.gauss(0,.7)
    return train, holdout


def _policy(observe_train, seed, regime, arm):
    """All policies share the initial pair; only branch selection is ablated, not final selection."""
    seen = []
    branch_scores = [float('-inf'),float('-inf')]
    counts = [0,0]
    fixed_schedule = (0,1,0,1)  # sealed before the starting pair is observed
    def observe(branch):
        identity = _hash([seed,regime,branch,counts[branch]])
        counts[branch] += 1
        score = observe_train(identity)
        seen.append((identity,score))
        branch_scores[branch] = max(branch_scores[branch],score)
    observe(0)
    observe(1)
    for step in range(4):
        branch = max(range(2),key=branch_scores.__getitem__) if arm == 'visible' else fixed_schedule[step]
        observe(branch)
    gate = [(identity,score) for identity,score in seen if score >= .75]
    chosen = max(gate,key=lambda item:item[1])[0] if gate else None
    return [identity for identity,_ in seen], [identity for identity,_ in gate], chosen


def run_synthetic_cohort(*, seed=123, episodes_per_regime=64, include_evidence=False):
    """Deterministic toy branch-selection benchmark with known information structure.

    Cost and wall units are fictional fixed schedule values. The held-out table
    is hashed before policy execution and not supplied to the policy.
    """
    if not _count(seed) or not _count(episodes_per_regime) or not 1 <= episodes_per_regime <= 1000:
        raise ValueError('bounded synthetic seed and episode count required')
    result, exported = {}, {}
    for regime in REGIMES:
        tables, episodes = {}, []
        for index in range(episodes_per_regime):
            episode_seed = seed*100_000+index
            episode_id = f'{regime}-{index}'
            train, holdout = _synthetic_tables(episode_seed,regime)
            tables[episode_id] = (episode_seed,train,holdout)
            episodes.append(dict(episode_id=episode_id,regime=regime,
                initial_pair_sha256=_hash([_hash([episode_seed,regime,b,0]) for b in range(2)]),
                scenario_sha256=_hash([train,holdout]),tasks={arm: f'{episode_id}-{arm}' for arm in ARMS}))
        m=freeze_cohort(dict(schema_version=1,source='synthetic',cohort_id=f'fixture-{regime}',
            conditions=dict(model='toy-policy',reasoning='fixed',cache_sha256=_hash('fixed-cache'),
                resource_sha256=_hash('fictional-two-branches'),validator_sha256=_hash('fictional-threshold-.75'),
                simulation_cap=6,checkpoint_token_cap=500,wall_seconds_cap=100,
                train_window=['2000-01-01','2000-12-31'],holdout_window=['2001-01-01','2001-12-31']),episodes=episodes))
        receipts=[]
        for episode in m['spec']['episodes']:
            episode_seed,train,holdout=tables[episode['episode_id']]
            for arm in ARMS:
                checked,gate,chosen=_policy(train.__getitem__,episode_seed,regime,arm)
                passed=len(gate)
                # Holdout read occurs only after final training selection; no feedback from it.
                independent=holdout[chosen]>=.75 if chosen is not None else None
                calls=1 if arm=='static' else 5
                tokens=120+40*4 if arm!='static' else 160
                wall=6*5+calls
                report=dict(task_id=episode['tasks'][arm],status='awaiting_submission' if passed else 'completed_no_candidate',
                    unique_checked_simulation_identity_count=len(checked),
                    observed_efficiency=dict(wall_seconds=wall,unique_gate_pass_expression_count=passed,
                        recorded_simulation_attempts=len(checked),lane_attempt_coverage=dict(lanes_found=1,lanes_measured=1)),
                    model_cost_evidence=dict(coverage='checkpoint_bound_reported_cli_usage_only',checkpoint_attempt_directories=calls,
                        receipts_found=calls,measured_attempts=calls,measured_input_plus_output_tokens=tokens,
                        measured_subtotal=dict(input_tokens=tokens,output_tokens=0,cached_input_tokens=0),
                        missing_or_unbound_checkpoint_receipts=0,unreadable_receipts=0,detached_receipts=0,uncertain_attempts=0))
                receipts.append(dict(task_id=report['task_id'],manifest_sha256=m['sha256'],
                    condition_sha256=_condition(m['spec'],episode),report=report,checked_identities=checked,gate_pass_identities=gate,
                    selection=dict(identity=chosen,holdout_window=m['spec']['conditions']['holdout_window'],independent_pass=independent)))
        result[regime]=assess_cohort(m,receipts)
        if include_evidence:
            exported[regime]=dict(manifest=m,receipts=receipts)
    output=dict(source='synthetic_policy_fixture_not_market_or_llm',seed=seed,episodes_per_regime=episodes_per_regime,
                by_regime=result)
    if include_evidence:
        output['evidence']=exported
    return output


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--synthetic',action='store_true',help='run fictional policy fixture, never live')
    mode.add_argument('--freeze-spec',type=Path,help='validate a prospective cohort spec JSON and print digest-bound manifest')
    mode.add_argument('--manifest',type=Path,help='read existing task-report cohort; never claims comparability')
    parser.add_argument('--report',type=Path,action='append',default=[],help='local Markdown task report (repeat)')
    parser.add_argument('--seed',type=int,default=123)
    parser.add_argument('--episodes-per-regime',type=int,default=64)
    parser.add_argument('--include-evidence',action='store_true',help='export synthetic manifest and fictional receipts for replay')
    args=parser.parse_args()
    from wqb.research_tasks import _safe
    def read_json(path):
        path=_safe(path)
        if path.stat().st_size>4_000_000:
            raise ValueError('oversized cohort JSON')
        return json.loads(path.read_text(encoding='utf-8'))
    if args.synthetic:
        if args.report:
            parser.error('synthetic fixture does not import actual reports')
        output=run_synthetic_cohort(seed=args.seed,episodes_per_regime=args.episodes_per_regime,include_evidence=args.include_evidence)
    elif args.freeze_spec:
        if args.report:
            parser.error('freeze happens before report ingestion')
        output=freeze_cohort(read_json(args.freeze_spec))
    else:
        manifest=read_json(args.manifest)
        if _verified(manifest)['source']!='task_report':
            parser.error('only task report observational cohorts can be imported')
        output=assess_cohort(manifest,[load_task_report(path) for path in args.report])
    print(json.dumps(output,indent=2,allow_nan=False))
