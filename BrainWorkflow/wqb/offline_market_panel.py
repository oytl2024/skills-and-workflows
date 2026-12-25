"""Optional NumPy rank-IC proxy on a caller-supplied market panel, not a BRAIN simulator.

No network, model, account or production workflow access. The local operator
contract deliberately does not claim equivalence to FASTEXPR.
"""
import argparse
from datetime import date
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from wqb.expression_tools import MAX_AST_BYTES, MAX_AST_DEPTH, MAX_AST_NODES, expression_digest

DATASET = "local_ohlcv"
FIELDS = {"open", "high", "low", "close", "volume"}
VERSION = 1


def _dates(values):
    values = list(values)
    if not values or any(not isinstance(x, str) or date.fromisoformat(x).isoformat() != x for x in values):
        raise ValueError("canonical trading dates needed")
    if any(a >= b for a, b in zip(values, values[1:])):
        raise ValueError("dates must be strictly increasing")
    return tuple(values)


class Panel:
    """Aligned day x asset inputs; membership is known at signal date."""
    def __init__(self, dates, symbols, membership, fields):
        self.dates = _dates(dates)
        self.symbols = tuple(symbols)
        if (not self.symbols or any(not isinstance(s, str) or not s for s in self.symbols)
                or len(set(self.symbols)) != len(self.symbols)):
            raise ValueError("unique nonempty symbols required")
        self.shape = (len(self.dates), len(self.symbols))
        if not isinstance(fields, dict) or "close" not in fields or set(fields) - FIELDS:
            raise ValueError("only explicit OHLCV fields; close required")
        membership = np.asarray(membership)
        if membership.dtype.kind != "b" or membership.shape != self.shape:
            raise ValueError("aligned boolean membership required")
        self.membership = membership.copy()
        self.fields = {}
        for name, values in fields.items():
            values = np.asarray(values)
            if values.shape != self.shape or values.dtype.kind not in "fiu":
                raise ValueError("aligned numeric field required")
            values = np.array(values, dtype="<f8", copy=True)
            if np.isinf(values).any() or (values < 0 if name == "volume" else values <= 0).any():
                raise ValueError("finite positive prices/nonnegative volume or missing NaN required")
            values[np.isnan(values)] = np.nan
            self.fields[name] = values
        for array in [self.membership, *self.fields.values()]:
            array.setflags(write=False)

    def prefix(self, length):
        return Panel(self.dates[:length], self.symbols, self.membership[:length],
                     {k: v[:length] for k, v in self.fields.items()})

    def digest(self):
        h = hashlib.sha256()
        h.update(expression_digest(dict(dates=self.dates, symbols=self.symbols,
                                        fields=sorted(self.fields), shape=self.shape)).encode())
        h.update(self.membership.tobytes())
        for name in sorted(self.fields):
            h.update(self.fields[name].tobytes())
        return h.hexdigest()


def load_panel(path):
    with np.load(path, allow_pickle=False) as data:
        if (len(data.files) != len(set(data.files))
                or not {"dates", "symbols", "membership", "close"} <= set(data.files)
                or set(data.files) - (FIELDS | {"dates", "symbols", "membership"})):
            raise ValueError("NPZ must contain only aligned OHLCV, dates, symbols and membership")
        if data["dates"].ndim != 1 or data["symbols"].ndim != 1:
            raise ValueError("expected one-dimensional dates and symbols")
        return Panel(data["dates"].tolist(), data["symbols"].tolist(), data["membership"],
                     {name: data[name] for name in FIELDS if name in data.files})


def _ranks(values):
    """Zero-to-one average ties. One observation has no cross-sectional rank."""
    result = np.full(values.shape, np.nan)
    idx = np.flatnonzero(np.isfinite(values))
    if len(idx) < 2:
        return result
    ordered = idx[np.argsort(values[idx], kind="stable")]
    start = 0
    while start < len(idx):
        end = start + 1
        while end < len(idx) and values[ordered[start]] == values[ordered[end]]:
            end += 1
        result[ordered[start:end]] = (start + end - 1) / (2 * (len(idx) - 1))
        start = end
    return result


def signals(panel, ast):
    """Evaluate only causal operators on exact local fields, no Python eval."""
    if len(json.dumps(ast, allow_nan=False).encode()) > MAX_AST_BYTES:
        raise ValueError("AST input too large")
    nodes = 0

    def matrix(x):
        if not isinstance(x, np.ndarray) or x.shape != panel.shape:
            raise ValueError("matrix input required")
        return x

    def delay(x, n):
        out = np.full(panel.shape, np.nan)
        if n < len(out):
            out[n:] = x[:-n]
        return out

    def visit(node, depth=0):
        value = compute(node, depth)
        if isinstance(value, np.ndarray):
            return np.where(np.isfinite(value), value, np.nan)
        return value if np.isfinite(value) else np.nan

    def compute(node, depth):
        nonlocal nodes
        nodes += 1
        if nodes > MAX_AST_NODES or depth > MAX_AST_DEPTH or not isinstance(node, dict):
            raise ValueError("invalid or excessive AST")
        kind = node.get("kind")
        keys = {"field": {"kind","dataset_id","field_id"}, "literal": {"kind","value"},
                "call": {"kind","operator","args","kwargs"}, "unary": {"kind","operator","input"},
                "binary": {"kind","operator","left","right"}}
        if not isinstance(kind, str) or kind not in keys or set(node) != keys[kind]:
            raise ValueError("unsupported AST node")
        if kind == "field":
            if node["dataset_id"] != DATASET or not isinstance(node["field_id"],str) or node["field_id"] not in panel.fields:
                raise ValueError("unknown exact local field binding")
            return panel.fields[node["field_id"]]
        if kind == "literal":
            value = node["value"]
            if type(value) not in (int, float) or abs(value) > 1e12 or not math.isfinite(value):
                raise ValueError("finite bounded numeric literal required")
            return value
        op = node["operator"]
        if not isinstance(op,str):
            raise ValueError("invalid operator")
        if kind == "unary":
            if op not in ("+","-"):
                raise ValueError("unsupported unary operator")
            x = visit(node["input"], depth+1)
            return x if op == "+" else -x
        if kind == "binary":
            args = [node["left"], node["right"]]
            op = {"+":"add","-":"subtract","*":"multiply","/":"divide"}.get(op, "")
            if not op:
                raise ValueError("unsupported binary operator")
        else:
            if not isinstance(node["args"],list) or node["kwargs"] != {}:
                raise ValueError("only positional local operator arguments supported")
            args = node["args"]
        arities = {"rank": 1,"abs": 1,"reverse": 1,"add": 2,"subtract": 2,
                   "multiply": 2,"divide": 2,"ts_delay": 2,"ts_delta": 2,"ts_mean": 2}
        if op not in arities or len(args) != arities[op]:
            raise ValueError("unsupported local operator or arity")
        values = [visit(arg, depth+1) for arg in args]
        a = values[0]
        if op == "rank":
            return np.stack([_ranks(row) for row in np.where(panel.membership, matrix(a), np.nan)])
        if op == "abs":
            return np.abs(a)
        if op == "reverse":
            return -a
        b = values[1]
        if op.startswith("ts_"):
            a = matrix(a)
            if (args[1].get("kind") != "literal" or type(b) is not int or not 1 <= b <= 252):
                raise ValueError("positive literal lookback of at most 252 sessions required")
            if op == "ts_delay":
                return delay(a,b)
            if op == "ts_delta":
                return a - delay(a,b)
            result = np.full(panel.shape, np.nan)
            if b <= len(result):
                # Strict full-window missing-data policy, no forward filling.
                windows = np.lib.stride_tricks.sliding_window_view(a,b,axis=0)
                result[b-1:] = windows.mean(axis=-1)
            return result
        if op == "add":
            return np.add(a,b)
        if op == "subtract":
            return np.subtract(a,b)
        if op == "multiply":
            return np.multiply(a,b)
        return np.divide(a,b)

    with np.errstate(all="ignore"):
        result = matrix(visit(ast))
    return np.where(panel.membership & np.isfinite(result), result, np.nan)


def freeze(panel, spec):
    """Hash the exact data and chronological protocol, not proof of pre-registration."""
    keys = {"source","adjustment","universe","train_window","holdout_window","horizon","min_names"}
    if not isinstance(spec,dict) or set(spec) != keys:
        raise ValueError("explicit data provenance and evaluation protocol required")
    if any(not isinstance(spec[k],str) or not spec[k].strip() for k in ("source","adjustment","universe")):
        raise ValueError("explicit provenance required")
    for key in ("horizon","min_names"):
        if type(spec[key]) is not int or not 1 <= spec[key] <= (252 if key == "horizon" else len(panel.symbols)):
            raise ValueError("invalid evaluation bound")
    if spec["min_names"] < 3:
        raise ValueError("at least three names required")
    for key in ("train_window","holdout_window"):
        window = spec[key]
        if not isinstance(window,list) or len(window) != 2 or len(_dates(window)) != 2:
            raise ValueError("explicit two-date window needed")
        if window[0] < panel.dates[0] or window[1] > panel.dates[-1]:
            raise ValueError("window outside input panel")
        if sum(window[0] <= d <= window[1] for d in panel.dates) <= 1 + spec["horizon"]:
            raise ValueError("window too short for purged labels")
    if spec["train_window"][1] >= spec["holdout_window"][0]:
        raise ValueError("overlapping chronological windows")
    payload = dict(version=VERSION, panel_sha256=panel.digest(), target="next_close_to_horizon_close",
                   spec=json.loads(json.dumps(spec, allow_nan=False)))
    return dict(payload=payload,sha256=expression_digest(payload))


def _verify_frozen(frozen):
    if (not isinstance(frozen,dict) or set(frozen) != {"payload","sha256"}
            or expression_digest(frozen["payload"]) != frozen["sha256"]):
        raise ValueError("market manifest changed")


def seal_candidate(frozen, ast):
    _verify_frozen(frozen)
    if not isinstance(ast,dict) or len(json.dumps(ast,allow_nan=False).encode()) > MAX_AST_BYTES:
        raise ValueError("bounded canonical AST required")
    payload = dict(manifest_sha256=frozen["sha256"],ast=json.loads(json.dumps(ast,allow_nan=False)))
    return dict(**payload,sha256=expression_digest(payload))


def _score_prefix(panel, frozen, candidate, phase):
    """Score an already verified, privately truncated evaluation snapshot."""
    if seal_candidate(frozen,candidate["ast"]) != candidate:
        raise ValueError("candidate seal changed")
    spec = frozen["payload"]["spec"]
    lo = spec[phase+"_window"][0]
    end = len(panel.dates)
    factor = signals(panel,candidate["ast"])
    close = panel.fields["close"]
    horizon = spec["horizon"]
    ics = []
    eligible = members = labels = joint = 0
    for i,d in enumerate(panel.dates):
        if d < lo or i + 1 + horizon >= end:
            continue
        eligible += 1
        with np.errstate(all="ignore"):
            target = close[i+1+horizon] / close[i+1] - 1
        member = panel.membership[i]
        label_ok = member & np.isfinite(target)
        valid = label_ok & np.isfinite(factor[i])
        members += int(member.sum())
        labels += int(label_ok.sum())
        joint += int(valid.sum())
        if valid.sum() < spec["min_names"]:
            continue
        x,y = _ranks(factor[i,valid]),_ranks(target[valid])
        if np.ptp(x) > 0 and np.ptp(y) > 0:
            ics.append(float(np.clip(np.corrcoef(x,y)[0,1],-1,1)))
    return dict(evaluator="local_rank_ic_proxy_v1",phase=phase,manifest_sha256=frozen["sha256"],
                candidate_sha256=candidate["sha256"],eligible_signal_days=eligible,
                rank_ic_days=len(ics),mean_rank_ic=float(np.mean(ics)) if ics else None,
                member_pairs=members,label_pairs=labels,joint_pairs=joint,
                worldquant_qualification=False,realized_usd=None,independent_holdout_proven=False)


def _verified_prefix(panel, frozen, phase):
    _verify_frozen(frozen)
    if freeze(panel,frozen["payload"]["spec"]) != frozen:
        raise ValueError("panel or evaluator manifest changed")
    if phase not in ("train","holdout"):
        raise ValueError("explicit train or holdout phase required")
    hi = frozen["payload"]["spec"][phase+"_window"][1]
    return panel.prefix(sum(d <= hi for d in panel.dates))


def score(panel, frozen, candidate, phase):
    """Rank-IC on purged, in-window labels; missing outcomes reported, not imputed."""
    return _score_prefix(_verified_prefix(panel,frozen,phase),frozen,candidate,phase)


def training_scorer(panel, frozen):
    """Verify once, detach only the training prefix; never score holdout here."""
    prefix = _verified_prefix(panel,frozen,"train")
    manifest = json.loads(json.dumps(frozen,allow_nan=False))
    def evaluate(candidate):
        return _score_prefix(prefix,manifest,candidate,"train")
    return evaluate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command",required=True)
    for command, names in [("freeze",("panel","spec","output")),("seal",("manifest","ast","output")),
                           ("score",("panel","manifest","candidate","phase","output"))]:
        p = sub.add_parser(command)
        for name in names:
            p.add_argument(name)
    args = parser.parse_args(argv)
    read = lambda name: json.loads(Path(name).read_text(encoding="utf-8"))
    if args.command == "freeze":
        result = freeze(load_panel(args.panel), read(args.spec))
    elif args.command == "seal":
        result = seal_candidate(read(args.manifest),read(args.ast))
    else:
        result = score(load_panel(args.panel),read(args.manifest),read(args.candidate),args.phase)
    with Path(args.output).open("x",encoding="utf-8") as stream:
        json.dump(result,stream,allow_nan=False,indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
