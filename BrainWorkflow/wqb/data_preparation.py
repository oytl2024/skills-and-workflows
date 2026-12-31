"""Typed, source-bound data preparation before feature construction.
No data values or PIT proof exist locally. Every transform is explicit and
subject to the same exact scoped expression compiler and WQ measurement.
"""
from copy import deepcopy
import re

from wqb.feature_engineering import call,literal,documented_strength_kind,field_measurement_hints

BACKFILL_SIGNATURES={'ts_backfill(x,d)','ts_backfill(x,lookback=d)',
                    'ts_backfill(x,lookback=d,k=1,ignore="NAN")',
                    "ts_backfill(x,lookback=d,k=1,ignore='NAN')"}
WINSOR_SIGNATURES={'winsorize(x,std=4)','winsorize(x)'}


def measurement_semantics(description):
    """Identify what is being measured, not which words occur in a field name.

    Confidence is intentionally asymmetric: positive nominal evidence blocks
    meaningless arithmetic, while incomplete descriptions remain researchable.
    """
    if not isinstance(description,str) or not description.strip():return 'unknown'
    meaning=' '.join(description.lower().strip().split())
    # Numeric statistics of names/IDs/events are not identifiers themselves.
    if re.search(r'^(?:the )?(?:number|count|frequency|proportion|percentage|ratio) of\b',meaning):
        return 'event' if re.search(r'\b(?:news|articles?|events?|transactions?|announcements?)\b',meaning) else 'numeric'
    if ((re.search(r'\b(?:flag|indicator|binary)\b',meaning) and
            re.search(r'\b(?:0|zero)\b',meaning) and re.search(r'\b(?:1|one)\b',meaning))
            or re.search(r'^binary (?:flag|indicator)',meaning)):
        return 'binary'
    nominal=(
        r'^(?:the )?(?:(?:main|unique|global|compustat global) )?(?:company|security|issuer|instrument|transaction|entity) identifier\b',
        r'^(?:the )?(?:unique )?identifier (?:for|of)\b',
        r'^(?:the )?(?:unique )?ticker symbol(?: representing| for| of|$)',
        r'^isin(?: for| of|$)',
        r'^(?:exchange code|ticker map)(?: for| of|$)',
        r'^(?:three-letter )?(?:iso )?currency code(?: for| of|$)',
    )
    if any(re.search(pattern,meaning) for pattern in nominal):return 'nominal'
    if re.search(r'\b(?:per[- ]event|per[- ]transaction|one record per|news items?|news articles?|event occurrence)\b',meaning):
        return 'event'
    return 'numeric_or_unknown'


def prepare_observations(row,signatures,leaf):
    """Return alternative numeric measurements, never a silent imputation.

    The primary raw/mean card remains available. Alternative collection
    statistics are descriptive, not proof that they convey an alpha signal.
    """
    if not isinstance(row,dict) or not isinstance(signatures,set) or not isinstance(leaf,dict):
        raise ValueError('data preparation requires exact field observation and scoped signatures')
    typ=row.get('type',row.get('field_type'))
    desc=row.get('description',row.get('field_description'))
    complete=(isinstance(desc,str) and 0<len(desc)<=2000 and not row.get('description_truncated'))
    meaning=' '.join(desc.lower().split()) if complete else ''
    hints=field_measurement_hints(row) if complete else {}
    semantics=measurement_semantics(meaning)
    if semantics=='nominal':return []
    variants=[]
    def add(name,ast,measurement,*,kind='scalar',missing_policy='preserve',projection='level',scope_hint='existing field units unknown'):
        variants.append(dict(preparation_id=name,ast=deepcopy(ast),measurement=measurement,kind=kind,
            missing_policy=missing_policy,projection=projection,scale_status=scope_hint,timing_status='unknown',
            source_measurement_hint=hints.get('measure_hint'),source_period_hint=hints.get('period_hint')))
    if typ=='MATRIX':
        add('raw',leaf,'original scalar observation',
            kind=documented_strength_kind(desc) if complete else 'scalar')
    elif typ=='VECTOR':
        if 'vec_avg(x)' in signatures:
            add('vector_mean',call('vec_avg',leaf),'average of vector elements',projection='level')
        # Sum/count are distinct source-grain measurements, not interchangeable
        # ways to coerce an arbitrary vector. Only explicit element semantics
        # can suggest additive exposure or event-count alternatives.
        if complete and 'vec_sum(x)' in signatures and re.search(
                r'\b(?:individual|per[- ]event|per[- ]transaction|each)\b',meaning) and re.search(
                r'\b(?:amounts?|volume|quantity|quantities|cash flows?)\b',meaning) and not re.search(
                r'\b(?:percentage|ratio|score|yield|percentile)\b',meaning):
            add('vector_total',call('vec_sum',leaf),'total across additive vector elements',projection='raw')
        if complete and 'vec_count(x)' in signatures and re.search(
                r'\b(?:one (?:record|element|value) per (?:event|transaction|article)|individual (?:events|transactions|articles)|list of (?:events|transactions|articles))\b',meaning):
            add('vector_count',call('vec_count',leaf),'number of vector elements',kind='nonnegative',projection='raw',
                scope_hint='count of elements, not verified unique events')
    else:
        return []
    if not variants:return variants
    primary=variants[0]
    base=primary['ast']
    # Bounded past fill is an alternative to the original, not a declaration
    # that imputation is economically correct. Explicit persistence determines
    # a longer trial; event and binary values are not blindly carried forward.
    persistence=complete and re.search(
        r'\b(?:last observation remains valid|carry forward until|carried forward until|unchanged until next release)\b',meaning)
    frequency= re.search(r'\b(?:updated|reported|published) (weekly|monthly|quarterly)\b',meaning) if persistence else None
    if typ=='MATRIX' and semantics not in ('event','binary') and signatures.intersection(BACKFILL_SIGNATURES):
        lookback=20 if frequency and frequency.group(1) in ('monthly','quarterly') else 5
        add('carry_forward_'+str(lookback),call('ts_backfill',base,literal(lookback)),
            'bounded past observation alternative; effectiveness unmeasured',kind=primary['kind'],
            missing_policy='bounded_past_fill_not_pit_proof')
    if primary['projection']=='level' and {'is_nan(x)','if_else(condition,x,y)'}<=signatures:
        add('missing_indicator',call('if_else',call('is_nan',base),literal(1),literal(0)),
            'missingness indicator of original measurement',kind='nonnegative',missing_policy='indicator_only',
            projection=primary['projection'],scope_hint='binary indicator')
    if primary['projection']=='level' and semantics!='binary' and signatures.intersection(WINSOR_SIGNATURES):
        add('winsorized',call('winsorize',base),'cross-sectional clipped alternative',
            missing_policy='preserve',projection=primary['projection'])
    return variants
