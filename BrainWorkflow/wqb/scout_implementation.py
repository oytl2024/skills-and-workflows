"""One semantic hypothesis per economic fork; bounded deterministic implementations.

Pure local contracts only. A family never confers WQ submission authority.
"""
import math
from wqb.expression_tools import expression_digest

MAX_IMPLEMENTATIONS=4
DEFAULT_IMPLEMENTATIONS=3


def bounded_width(allowance, remaining_depth, *, initial=False, maximum=DEFAULT_IMPLEMENTATIONS):
    """Balance sibling search with future Scout depth and one Repair slot."""
    if (type(allowance) is not int or allowance<0 or type(remaining_depth) is not int
            or remaining_depth<1 or type(maximum) is not int or not 1<=maximum<=MAX_IMPLEMENTATIONS):
        raise ValueError('invalid Scout implementation allowance')
    available=allowance-int(initial)
    if available<=0:return 0
    # A scarce budget may only afford one treatment; never fabricate variants
    # or skip an economic hypothesis to fill a numerical target.
    return min(maximum,available,max(1,available-(remaining_depth-1)-1))


def validate_design_family(answer,width,*,allowed_treatments=None):
    """Require current-fork siblings, same AST control and exact hypothesis.

    The model never directly returns this family. The compiler alone creates
    siblings from one graph; exact field identities stay unchanged across its
    implementations, rather than using a different proxy as a parameter test.
    """
    from wqb.scout_hypothesis import exact_fields,same
    designs=answer['designs'];graph=answer['tree'];nodes=graph['nodes']
    if (type(width) is not int or not 1<=width<=MAX_IMPLEMENTATIONS or not 1<=len(designs)<=width
            or len(nodes)!=len(designs) or graph['roots']!=[n['node_id'] for n in nodes]
            or len(set(graph['roots']))!=len(nodes)):
        raise ValueError('design only the current Scout fork; bounded sibling implementations')
    base=designs[0]['baseline'];hypothesis=designs[0]['hypothesis'];fields=exact_fields(designs[0]['treatment'])
    if not isinstance(hypothesis,str) or not hypothesis.strip():
        raise ValueError('current Scout fork requires an explicit hypothesis')
    seen=set()
    for index,(d,n) in enumerate(zip(designs,nodes)):
        if (n['parent_id'] is not None or n['parent_arm_id'] is not None or n['design_index']!=index
                or n['fallback'] or n['reverse'] or any(n['targets'].values())):
            raise ValueError('design only the current Scout fork; no future targets, fallback or reverse')
        identity=expression_digest(d['treatment'])
        if (d['hypothesis']!=hypothesis or not same(d['baseline'],base) or (exact_fields(d['treatment'])!=fields if allowed_treatments is None else identity not in allowed_treatments)
                or same(d['treatment'],base) or identity in seen):
            raise ValueError('Scout implementations must share hypothesis, exact control and variables; no duplicates')
        seen.add(identity)


def select_comparison(comparisons):
    """Choose an accepted treatment; otherwise best rejected contrast.

    All candidates share the same measured control and are already verified.
    Prefer accepted, passing, fewer failures, Fitness then Sharpe; do not
    allow a larger IS score to override a paired rejection. Stable ties use
    presealed order. Comparison measures exploratory, not independent uplift.
    """
    if not comparisons or any(c.get('outcome') not in ('accepted','rejected') and
            not (c.get('outcome')=='inconclusive' and c.get('reasons')==['platform_pnl_window_conflict']
                 and c.get('submission_qualified') is False and c.get('metric_changes')=={}
                 and c.get('window_conflict',{}).get('comparable') is False) for c in comparisons):
        raise ValueError('implementation selection needs complete comparable or proved unscorable results')
    comparable=[i for i,c in enumerate(comparisons) if c['outcome']!='inconclusive']
    if not comparable:return 0  # retain parent; select only an audit receipt, not a measured winner
    def finite(value,default):
        return value if type(value) in (float,int) and math.isfinite(value) else default
    def rank(index):
        c=comparisons[index]; r=c['measured_child'];m=r['metrics']
        return (c['outcome']=='accepted',r.get('hard_pass') is True,-len(r.get('failed',[])),
                finite(m.get('fitness'),-math.inf),finite(m.get('sharpe'),-math.inf),
                finite(m.get('returns'),-math.inf),-finite(m.get('turnover'),math.inf),
                -finite(m.get('drawdown'),math.inf),-index)
    return max(comparable,key=rank)


def current_nodes(tree,width=MAX_IMPLEMENTATIONS):
    """Authenticated tree projection: sibling-only current fork, same control."""
    nodes={n['node_id']:n for n in tree['nodes']}
    root_ids=tree['roots']
    if not 1<=len(root_ids)<=width or len(nodes)!=len(root_ids) or set(nodes)!=set(root_ids):
        raise ValueError('Scout tree must contain only the current implementation family')
    ordered=[nodes[k] for k in root_ids]
    control=ordered[0]['expected']['baseline'];identities=set()
    for node in ordered:
        if (node['reverse'] or node['fallback'] or any(node['targets'].values())
                or node['parent_id'] is not None or node['parent_arm_id'] is not None
                or node['expected']['baseline']!=control):
            raise ValueError('Scout siblings must share one exact frozen baseline')
        identity=node['expected']['treatment']['simulation_identity']
        if identity==control['simulation_identity'] or identity in identities:
            raise ValueError('Scout treatment identities must be distinct')
        identities.add(identity)
    return ordered
