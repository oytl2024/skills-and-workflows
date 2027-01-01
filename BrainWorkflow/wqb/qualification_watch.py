"""Independent nomination from authenticated noncomparable WQ receipts.

The inspection view is not a research measurement, candidate approval, or
submission qualification. It never replays a simulation or queries WQ.
"""
from pathlib import Path
import re

from wqb.candidate_evidence import _checks, SUBMISSION_CHECKS
from wqb.measurement_window import _hash
from wqb.research_group import _read
from wqb.semantic_compilation import _safe

CORE = {'LOW_SHARPE','LOW_FITNESS','LOW_TURNOVER','HIGH_TURNOVER',
        'CONCENTRATED_WEIGHT','LOW_SUB_UNIVERSE_SHARPE'}
REGULAR_FULL = {'SELF_CORRELATION','PROD_CORRELATION','REGULAR_SUBMISSION'}


def nominate_verified_conflict(detail, proof, expression_hash, receipt_sha256):
    """Caller must first verify the original accepted owner and raw proof."""
    from wqb.submission_routes import power_pool_screen, atom_screen
    try:
        aid=proof['alpha_id']
        if (_hash(detail)!=proof['alpha_sha256'] or detail.get('id')!=aid
                or detail.get('status')!='UNSUBMITTED' or detail.get('type')!='REGULAR'
                or detail['regular']['code']!=proof['reported_expression']
                or detail['settings']!=proof['reported_settings']
                or proof.get('comparable') is not False
                or proof.get('submission_qualified') is not False):
            return None
        checks=_checks(detail)
        if checks is None:return None
        baseline={c['name']:c['result'].upper() for c in checks if c['name'] not in SUBMISSION_CHECKS}
        submission={c['name']:c['result'].upper() for c in checks if c['name'] in SUBMISSION_CHECKS}
        regular=(all(baseline.get(n)=='PASS' for n in CORE)
                 and all(v in {'PASS','WARNING'} for v in baseline.values())
                 and all(submission.get(n) in {None,'PASS','WARNING','PENDING'} for n in REGULAR_FULL))
        pp=power_pool_screen(aid,detail,checks)
        atom=atom_screen(aid,detail,checks)
        routes=[]
        if regular:routes.append('regular')
        if pp and pp['should_check']:routes.append('power_pool')
        if atom and atom['should_check']:routes.append('atom')
        if not routes:return None
        pending={n for n,v in submission.items() if v=='PENDING'}
        if regular or 'atom' in routes:pending.update(n for n in REGULAR_FULL if submission.get(n)!='PASS')
        if 'power_pool' in routes:pending.add('POWER_POOL_CORRELATION')
        return dict(alpha_id=aid,expression_hash=expression_hash,
                    expression=proof['reported_expression'],settings=proof['reported_settings'],
                    metrics=proof['reported_metrics'],baseline_checks=baseline,pending=sorted(pending),
                    route_candidates=routes,status='awaiting_full_check',comparable=False,
                    submission_qualified=False,original_receipt_sha256=receipt_sha256)
    except (OSError,ValueError,KeyError,TypeError,OverflowError):
        return None


def _from_rows(root, rows):
    """Locate raw bytes only after the owner verifier returned exact rows."""
    from wqb.probe_plan import _digest
    from wqb.measurement_window import make_window_conflict_evidence
    results=[]
    for row in rows:
        if row.get('status')!='UNSCORABLE':continue
        identity=row.get('expression_hash')
        if not isinstance(identity,str) or re.fullmatch('[0-9a-f]{64}',identity) is None:continue
        try:
            paths=list(root.rglob('window-conflict-'+identity+'.json'))
            if len(paths)!=1:continue
            raw=_read(_safe(root,paths[0].relative_to(root).as_posix()),max_bytes=4_016_384)
            proof=row['window_conflict']
            if (raw['identity']!=identity or raw['proof']!=proof
                    or raw['sha256']!=_digest({k:v for k,v in raw.items() if k!='sha256'})
                    or make_window_conflict_evidence(row['alpha_id'],raw['alpha_detail'],raw['pnl_recordset'])!=proof):
                continue
            watch=nominate_verified_conflict(raw['alpha_detail'],proof,identity,raw['sha256'])
            if watch is not None:results.append(watch)
        except (OSError,ValueError,KeyError,TypeError,OverflowError):
            continue
    # An ambiguous same-Alpha identity does not erase unrelated verified items.
    counts={}
    for row in results:counts[row['alpha_id']]=counts.get(row['alpha_id'],0)+1
    return [row for row in results if counts[row['alpha_id']]==1]


def pending_probe_qualification(run):
    """Use the ordinary probe reader (including partial accepted-child proofs)."""
    from wqb.probe_runtime import read_measured_probe
    run=Path(run).absolute();root=_safe(run,'probe_runtime')
    if not root.is_dir() or not any(root.rglob('window-conflict-*.json')):return []
    # Do not accept an externally supplied verification result: the public
    # projection always obtains its own owning proof.
    proof=read_measured_probe(run,allow_partial=True)
    return _from_rows(root,proof.get('unscorable',[]))


def pending_scout_qualification(run):
    """Use the existing fully authenticated finished Scout hash-chain reader."""
    from wqb.historical_exploration import _verified_unretired_rounds
    run=Path(run).absolute();root=_safe(run,'scout_rounds')
    if not root.is_dir() or not any(root.rglob('window-conflict-*.json')):return []
    rows=[]
    for record in _verified_unretired_rounds(run):
        for arm in record.get('implementations',[record]):
            rows.append(arm['child']['row'])
        ablation=record.get('ablation')
        if ablation and ablation.get('source')=='fresh':rows.append(ablation['row'])
    return _from_rows(root,rows)
