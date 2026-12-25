"""Local, training-only matched Scout driver; caller supplies a JSON policy adapter.

No model/API calls are implemented here. In-process callbacks are not a
security sandbox; an actual experiment must isolate the policy/holdout.
"""
import json
from time import perf_counter

from wqb.expression_tools import expression_digest, MAX_AST_BYTES
from wqb.offline_market_panel import seal_candidate, training_scorer

ARMS = ("static", "masked", "v1", "v2")
METRICS = ("mean_rank_ic","eligible_signal_days","rank_ic_days","member_pairs","label_pairs","joint_pairs")


def _copy(value):
    return json.loads(json.dumps(value,allow_nan=False))


def _proposal(value):
    if (not isinstance(value,dict) or set(value) != {"ast","hypothesis"}
            or not isinstance(value["ast"],dict)
            or len(json.dumps(value["ast"],allow_nan=False).encode()) > MAX_AST_BYTES
            or not isinstance(value["hypothesis"],str)
            or not 1 <= len(value["hypothesis"].encode()) <= 1024
            or not value["hypothesis"].strip()):
        raise ValueError("one bounded AST and an explicit hypothesis required")
    return _copy(value)


def _settings(value):
    keys = {"candidate_cap","min_rank_ic","min_day_fraction","min_pair_fraction",
            "checkpoint_token_cap","wall_seconds_cap","policy_id","common_context","usage_source"}
    if not isinstance(value,dict) or set(value) != keys:
        raise ValueError("explicit common local trial configuration required")
    for k,lo,hi in (("candidate_cap",3,16),("checkpoint_token_cap",1,10**9),("wall_seconds_cap",1,86400)):
        if type(value[k]) is not int or not lo <= value[k] <= hi:
            raise ValueError("invalid common trial cap")
    for k,lo,hi in (("min_rank_ic",-1,1),("min_day_fraction",0,1),("min_pair_fraction",0,1)):
        if type(value[k]) not in (int,float) or not lo <= value[k] <= hi:
            raise ValueError("invalid selection threshold")
    for k in ("policy_id","common_context"):
        if not isinstance(value[k],str) or not 1 <= len(value[k].encode()) <= 8192:
            raise ValueError("explicit shared policy and resource context required")
    if value["usage_source"] not in ("fixture","adapter_reported"):
        raise ValueError("explicit usage provenance required")
    return _copy(value)


def _usage(value):
    if (not isinstance(value,dict) or set(value) != {"input_tokens","output_tokens"}
            or any(type(n) is not int or not 0 <= n <= 10**9 for n in value.values())
            or not sum(value.values())):
        return None
    return sum(value.values())


def _eligible(result, cfg):
    return (result is not None and result["mean_rank_ic"] is not None
            and result["mean_rank_ic"] >= cfg["min_rank_ic"]
            and result["eligible_signal_days"] > 0 and result["member_pairs"] > 0
            and result["rank_ic_days"] / result["eligible_signal_days"] >= cfg["min_day_fraction"]
            and result["joint_pairs"] / result["member_pairs"] >= cfg["min_pair_fraction"])


def _run_arm(score_train, frozen, roots, cfg, arm, policy_factory):
    started = perf_counter()
    calls, evaluated, attempted, history = [], [], set(), []
    tokens = 0
    usage_unknown = False
    stop = None
    try:
        policy = policy_factory(arm)
        if not callable(policy):
            raise ValueError("missing policy adapter")
    except Exception:
        policy = None
        usage_unknown = True
        stop = "adapter_unavailable"

    def elapsed():
        return perf_counter()-started

    def choose(limit):
        nonlocal tokens,usage_unknown,stop
        # Current candidate indices are local, not data-/holdout-bound digests.
        request = dict(version=1, mode="static" if arm=="static" else "incremental",
            proposal_limit=limit, candidate_cap=cfg["candidate_cap"],
            context=cfg["common_context"], roots=[p["ast"] for p in roots],
            root_hypotheses=[p["hypothesis"] for p in roots],
            previous_asts=[p["ast"] for p in history[2:]],
            selection_thresholds={k:cfg[k] for k in ("min_rank_ic","min_day_fraction","min_pair_fraction")})
        if arm in ("v1","v2"):
            request["measurements"] = [
                {k: row["metrics"][k] for k in METRICS} if row["status"]=="measured" else None
                for row in evaluated]
            # Neither success thresholds nor result-selected parents enter masked requests.
            eligible = [i for i,row in enumerate(evaluated) if _eligible(row.get("metrics"),cfg)]
            request["incumbent"] = max(eligible,key=lambda i:evaluated[i]["metrics"]["mean_rank_ic"]) if eligible else None
        if arm in ("masked","v2"):
            request["hypotheses"] = [p["hypothesis"] for p in history]
        wire = json.dumps(request,sort_keys=True,allow_nan=False,separators=(",",":"))
        entry = dict(request_sha256=expression_digest(request),request_bytes=len(wire.encode()),
                     proposal_limit=limit,usage=None,request=request)
        calls.append(entry)
        try:
            answer = policy(wire)
        except Exception:
            usage_unknown = True
            stop = "policy_error"
            return []
        # Meter even an invalid returned plan; missing usage never means zero.
        n = _usage(answer.get("usage")) if isinstance(answer,dict) else None
        entry["usage"] = n
        if n is None:
            usage_unknown = True
            stop = "usage_unknown"
            return []
        tokens += n
        if tokens > cfg["checkpoint_token_cap"]:
            stop = "checkpoint_token_cap"
            return []
        if elapsed() > cfg["wall_seconds_cap"]:
            stop = "wall_seconds_cap"
            return []
        try:
            if (set(answer) != {"proposals","usage"} or not isinstance(answer["proposals"],list)
                    or len(answer["proposals"]) > limit):
                raise ValueError("invalid proposal count")
            proposals = [_proposal(p) for p in answer["proposals"]]
        except (ValueError,TypeError,KeyError,RecursionError):
            stop = "invalid_plan"
            return []
        if not proposals:
            stop = "policy_stop"
        return proposals

    def evaluate(proposal):
        nonlocal stop
        sealed = seal_candidate(frozen,proposal["ast"])
        identity = sealed["sha256"]
        if identity in attempted:
            stop = "duplicate_candidate"
            return False
        attempted.add(identity)
        history.append(proposal)
        row = dict(candidate_sha256=identity,status="invalid",metrics=None)
        evaluated.append(row)
        try:
            result = score_train(sealed)
        except (ValueError,TypeError,KeyError,RecursionError):
            stop = "evaluation_error"
            return False
        row.update(status="measured",metrics={k:result[k] for k in METRICS})
        return True

    # Static commits all its proposed extensions before any result is measured.
    static = choose(cfg["candidate_cap"]-2) if arm=="static" and stop is None else []
    initial_stop = stop
    # Always count the common pair, even when the static proposal call failed.
    # Invalid common roots terminate the arm rather than silently replacing a root.
    for root in roots:
        if not evaluate(root):
            break
    if stop is None or stop==initial_stop:
        stop = initial_stop
        if stop is None:
            if arm=="static":
                for proposal in static:
                    if elapsed()>cfg["wall_seconds_cap"]:
                        stop = "wall_seconds_cap"
                        break
                    if not evaluate(proposal):
                        break
                if stop is None:
                    stop = "candidate_cap" if len(evaluated)==cfg["candidate_cap"] else "static_plan_exhausted"
            else:
                while len(evaluated)<cfg["candidate_cap"] and stop is None:
                    if elapsed()>cfg["wall_seconds_cap"]:
                        stop = "wall_seconds_cap"
                        break
                    if tokens>=cfg["checkpoint_token_cap"]:
                        stop = "checkpoint_token_cap"
                        break
                    proposals = choose(1)
                    if not proposals or not evaluate(proposals[0]):
                        break
                if stop is None:
                    stop = "candidate_cap"
    # Common final analysis uses measured training metrics even in masked arm.
    eligible = [i for i,row in enumerate(evaluated) if _eligible(row.get("metrics"),cfg)]
    selected = max(eligible,key=lambda i:evaluated[i]["metrics"]["mean_rank_ic"]) if eligible else None
    return dict(stop_reason=stop,evaluations=evaluated,policy_calls=calls,
                history=history,eligible_count=len(eligible),
                selected=seal_candidate(frozen,history[selected]["ast"]) if selected is not None else None,
                known_checkpoint_token_subtotal=tokens,
                observed_checkpoint_tokens=None if usage_unknown else tokens,
                usage_source=cfg["usage_source"],wall_seconds=elapsed(),holdout=None)


def run_trial(panel, frozen, roots, settings, policy_factory):
    """One matched logical episode; returns seals, not evaluated holdout outcomes.

    Common root generation is external and unmetered here. A policy factory
    must supply fresh adapters with identical model/cache/validator conditions.
    Requests are JSON strings that never contain held-out metrics or panel bytes.
    The caller is responsible for process/file isolation and actual model costs.
    """
    cfg = _settings(settings)
    score_train = training_scorer(panel,frozen)
    if not isinstance(roots,list) or len(roots)!=2:
        raise ValueError("exact common root pair required")
    roots = [_proposal(p) for p in roots]
    if expression_digest(roots[0]["ast"])==expression_digest(roots[1]["ast"]):
        raise ValueError("distinct common roots required")
    spec = dict(panel_manifest_sha256=frozen["sha256"],settings=cfg,roots=roots)
    arms = {}
    for arm in ARMS:
        arms[arm] = _run_arm(score_train,frozen,roots,cfg,arm,policy_factory)
    return dict(spec=spec,sha256=expression_digest(spec),arms=arms,
                independent_holdout_proven=False,actual_model_comparison_proven=False,
                full_workflow_tokens=None,realized_usd=None)
