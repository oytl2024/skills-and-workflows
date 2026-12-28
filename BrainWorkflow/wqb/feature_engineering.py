"""Feature measurement semantics: scoped description hints and executable AST transforms.

This layer owns measurement, not economic hypotheses or portfolio settings.
No market distributions, PIT, exact units, or returns are inferred from names.
The existing scoped compiler independently validates every emitted operator.
"""
import re


def literal(value):
    return dict(kind='literal',value=value)


def call(name,*args):
    return dict(kind='call',operator=name,args=list(args),kwargs={})


def binary(operator,left,right):
    return dict(kind='binary',operator=operator,left=left,right=right)


FEATURE_TEMPORAL={'change','lag','smooth','history_level','history_deviation','relative_change'}
FEATURE_SIGNATURES={
    'magnitude':(('number',),'strength'),
    'positive_part':(('number',),'strength'),
    'peer_level':(('number',),'relative'),
    'peer_deviation':(('number',),'number'),
    'robust_peer_deviation':(('number',),'number'),
    'relative_to_scale':(('number','number'),'number'),
    **{k:(('number','window'),'relative' if k=='history_level' else 'number') for k in sorted(FEATURE_TEMPORAL)}
}


def field_measurement_hints(row):
    """Small, explicitly advisory features from complete returned descriptions.

    Amount-like means that size comparability deserves attention; never a
    claim of a particular currency or a ban on absolute levels. Period is a
    reported reference horizon, not the arrival time/frequency or PIT proof.
    """
    if not isinstance(row,dict) or row.get('description_truncated') is True:
        return {}
    desc=row.get('description',row.get('field_description'))
    if not isinstance(desc,str) or not desc.strip() or len(desc)>2000:return {}
    s=' '.join(desc.lower().split())
    hint={}
    if re.search(r'\b(?:number of|count of)\b',s):
        hint['measure_hint']='count'
    elif re.search(r'\bpercentile(?: rank)?\b|\bpercentile-ranked\b',s):
        hint['measure_hint']='ordinal_like'
    elif re.search(r'\b(?:ratio|percentage|percent|yield|return on|growth rate)\b|%',s):
        hint['measure_hint']='ratio_like'
    elif re.search(r'\b(?:pre[- ]?tax profit|gross profit|net income|total assets|cash flow|purchase price|revenue|market cap(?:italization)?|monetary amount)\b',s):
        hint['measure_hint']='amount_like'
    period=re.search(r'\b(?:last quarter|last fiscal quarter|trailing (?:twelve|12) months|past (?:twelve|12) months|last (?:twelve|12) months|daily|monthly|annual(?:ly)?|quarterly)\b',s)
    if period:hint['period_hint']=period.group(0)
    return hint


def documented_strength_kind(description):
    """Conservative sign evidence for explicit 0-100 percentile descriptions."""
    if not isinstance(description,str):return 'scalar'
    match=re.match(r'^Current value \(([0-9]{1,3})\s*[-–—]\s*([0-9]{1,3}) percentile rank\) for ',description,re.IGNORECASE)
    if match and 0<=int(match[1])<int(match[2])<=100:
        if not re.search(r'\b(?:negative|sentinel|missing|unavailable|invalid)\b|(?<![\w])[-−]\s*[0-9]',
                         description[match.end():],re.IGNORECASE):
            return 'nonnegative'
    return 'scalar'


def relative_to_scale(numerator,denominator):
    """Explicit scale-relative measurement, neutral at an observed zero scale.

    Does not establish validity of an economic denominator, currency matching,
    or BRAIN NaN behavior. The model selects the scale role and zero policy
    by choosing this primitive rather than a raw/open division.
    """
    scale=call('abs',denominator)
    return call('if_else',binary('>',scale,literal(0)),binary('/',numerator,scale),literal(0))


def bounded_relative_strength(weight,kind,*,qualitative):
    """Qualitative modulation with raw data uses peer-relative, zero-neutral strength.

    No change to explicit numeric coefficients, literals or already relative
    scores. The original economic measurement remains available to open IR.
    """
    if qualitative and kind=='nonnegative' and weight['kind']!='literal':
        return call('if_else',binary('>',weight,literal(0)),call('rank',weight),literal(0))
    return weight


def compile_feature(op,nodes,kinds):
    """Compile one explicitly chosen measurement; carry sign/range categories."""
    if op not in FEATURE_SIGNATURES:raise ValueError('unknown feature measurement')
    if any(k=='condition' for k in kinds):raise ValueError('IR numeric relation requires scalar values')
    if op=='magnitude':return call('abs',nodes[0]),'relative' if kinds[0]=='relative' else 'nonnegative'
    if op=='positive_part':return call('max',nodes[0],literal(0)),'relative' if kinds[0]=='relative' else 'nonnegative'
    if op=='peer_level':return call('rank',nodes[0]),'relative'
    if op=='peer_deviation':return call('zscore',nodes[0]),'scalar'
    if op=='robust_peer_deviation':return call('zscore',call('winsorize',nodes[0])),'scalar'
    if op=='relative_to_scale':return relative_to_scale(*nodes),'scalar'
    if op=='relative_change':return relative_to_scale(call('ts_delta',*nodes),call('ts_delay',*nodes)),'scalar'
    temporal={'change':'ts_delta','lag':'ts_delay','smooth':'ts_mean','history_level':'ts_rank',
              'history_deviation':'ts_zscore'}
    return call(temporal[op],*nodes),'relative' if op=='history_level' else 'scalar'
