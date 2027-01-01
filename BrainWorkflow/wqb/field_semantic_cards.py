"""Open, evidence-backed field semantic cards and conservative proxy grouping.

This is a local description parser, not a claim of point-in-time availability
or economic equivalence. It distinguishes the primary measurement from an
explicit secondary purpose or composite score ingredients. Unclassified
concepts remain searchable. Unsupported facets retain uncertainty.
"""
from copy import deepcopy
import re
from wqb.expression_tools import expression_digest

_PURPOSE=re.compile(r'(?:[,;.]\s*|\s+)(?:used (?:for|to)|intended (?:for|to)|designed (?:for|to)|serves? as|to assess|to predict|for assessment of|for prediction of)\b',re.I)
_COMPOSITE=re.compile(r'\b(?:combined|composite|aggregate|blended|integrated|multi[- ]factor|weighted integration|weighted combination)\b',re.I)
_COMPOSITION=re.compile(r'(?:[,;.]\s*|\s+)(?:calculated as|computed as|derived from|based on|combining|integrating)\b',re.I)
_DIRECTION=re.compile(r'\b(?:with )?(?:higher|lower|positive|negative) (?:values?|scores?|readings?)\s+(?:indicat(?:e|es|ing)|mean(?:s)?|represent(?:s|ing)?|reflect(?:s|ing)?|correspond(?:s|ing)? to)\b[^.;]{1,180}',re.I)
_HORIZON=re.compile(r'\b(?:(?:trailing|past|last|previous|next|forward)\s+)?(?:\d+\s*[- ]?\s*(?:minutes?|hours?|days?|weeks?|months?|quarters?|years?)|daily|weekly|monthly|quarterly|annual(?:ly)?|intraday|fiscal quarter)\b',re.I)
_UNIT=re.compile(r'\b(?:basis points?|bps|percentage points?|percent(?:age)?|USD|EUR|CNY|dollars?|shares?|notional|currency|index points?|contracts?)\b|%',re.I)
_REFERENCE=re.compile(r'\b(?:compared (?:with|to)|relative to|versus|vs\.?|against)\s+[^,;.]{1,90}',re.I)
_FORMS={
    'composite':r'\b(?:combined|composite|blended|integrated|multi[- ]factor|weighted integration|weighted combination)\b',
    'shock':r'\b(?:shocks?|surprises?|unexpected)\b',
    'change':r'\b(?:changes?|growth|deltas?|revisions?|acceleration|deceleration)\b',
    'volatility':r'\b(?:volatility|variance|dispersion|standard deviation)\b',
    'rank':r'\b(?:percentile[- ]ranked|percentile|ranking|ranked|rank)\b',
    'ratio':r'\b(?:ratio|yield|percentage|percent|rate|return on)\b|%',
    'count':r'\b(?:number of|count of|frequency of)\b',
    'volume':r'\b(?:volumes?|shares traded|contracts traded)\b',
    'spread':r'\b(?:spreads?|bid[- ]ask)\b',
    'depth':r'\b(?:market depth|order book depth)\b',
    'relative':r'\b(?:relative|compared (?:with|to)|versus|vs\.?|against|peer[- ]relative)\b',
    'forecast':r'\b(?:forecast|estimate|expected|consensus|projected)\b',
    'price':r'\b(?:price|price level)\b',
    'return':r'\breturns?\b',
    'event':r'\b(?:events?|announcements?|transactions?)\b',
    'level':r'\b(?:level|absolute value|raw value|amount)\b',
}
_OBJECTS={
    'option':r'\boptions?\b',
    'stock':r'\b(?:equities|equity|stocks?|shares?)\b',
    'security':r'\bsecurit(?:y|ies)\b',
    'company':r'\b(?:company|companies|firms?|corporations?|issuers?)\b',
    'bond':r'\b(?:bonds?|fixed income)\b',
    'credit':r'\b(?:credit|debt|default)\b',
    'currency':r'\b(?:currency|foreign exchange|fx)\b',
    'analyst':r'\banalysts?\b',
    'market':r'\bmarket\b',
    'industry':r'\b(?:industries|industry|sector)\b',
    'supplier':r'\b(?:suppliers?|supply chain)\b',
}
_STOP=set('a an the of for from to in on at by is are as and or its it this that which with measuring measures measure measured measurement represents representing represent value indicator factor metric data statistic computed calculated based field current index captures capturing capture denotes defined shows provides the extent'.split())


def _normalize(text):
    # Same narrow verified lexical alias normalization as retrieval.
    from wqb.scout_semantic_catalog import _lexical_semantic_form
    return _lexical_semantic_form(text)


def _tokens(text):
    return set(re.findall(r'[a-z0-9]+',_normalize(text)))-_STOP


def _evidence(regex,text):
    return sorted({m.group(0).strip().lower() for m in regex.finditer(text)})


def _primary(text):
    cutoff=len(text)
    for regex in (_PURPOSE,_DIRECTION):
        m=regex.search(text)
        if m:cutoff=min(cutoff,m.start())
    if _COMPOSITE.search(text[:cutoff]):
        m=_COMPOSITION.search(text[:cutoff])
        if m:cutoff=min(cutoff,m.start())
    return text[:cutoff].strip(' ,;.') or text


def field_semantic_card(field):
    """Expose source text and explicitly observed qualifiers; no guessed facts."""
    desc=field.get('description','')
    if field.get('description_truncated') or not isinstance(desc,str) or not desc.strip():
        return dict(primary_definition='',storage_type=field.get('field_type','UNKNOWN'),measurement_forms=[],measurement_objects=[],horizon_evidence=[],unit_evidence=[],reference_evidence=[],direction_evidence=[],concept_key=expression_digest('unknown'),evidence_status='unknown')
    primary=_primary(' '.join(desc.split()))
    forms=sorted(k for k,pat in _FORMS.items() if re.search(pat,primary,re.I))
    objects=sorted(k for k,pat in _OBJECTS.items() if re.search(pat,primary,re.I))
    card=dict(primary_definition=primary,storage_type=field['field_type'],measurement_forms=forms,
              measurement_objects=objects,horizon_evidence=_evidence(_HORIZON,primary),
              unit_evidence=_evidence(_UNIT,primary),reference_evidence=_evidence(_REFERENCE,primary),
              direction_evidence=_evidence(_DIRECTION,desc),evidence_status='source_description')
    card['concept_key']=expression_digest(dict(tokens=sorted(_tokens(primary)),facets=_facets(card)))
    return card


def _facets(c):
    return {k:c[k] for k in ('storage_type','measurement_forms','measurement_objects','horizon_evidence','unit_evidence','reference_evidence','direction_evidence')}


def _same_semantic_measurement(a,b):
    # Treat differences in explicitly documented facets as different concepts.
    # Lexical overlap is not proof, only a conservative candidate family; the
    # existing independent economic audit must still review it.
    if a['concept_key']==b['concept_key']:return True
    if _facets(a)!=_facets(b):return False
    ta,tb=_tokens(a['primary_definition']),_tokens(b['primary_definition'])
    return len(ta&tb)>=2 and len(ta&tb)/len(ta|tb)>=.80


def _period_signatures(evidence):
    """Reported period wording, not an inferred release frequency."""
    out=set()
    simple={'daily':('day',1),'weekly':('week',1),'monthly':('month',1),
            'quarterly':('quarter',1),'annual':('year',1),'annually':('year',1),'intraday':('intraday',1)}
    for text in evidence:
        x=text.strip().lower()
        if x in simple:out.add(simple[x]);continue
        m=re.search(r'(\d+)\s*[- ]?\s*(minutes?|hours?|days?|weeks?|months?|quarters?|years?)',x)
        if m:out.add((m[2].rstrip('s'),int(m[1])))
        elif 'fiscal quarter' in x:out.add(('quarter',1))
    return out


def _has(text,term):
    return re.search(r'(?<!\w)'+re.escape(term)+r'(?!\w)',text) is not None


def _taxonomy_terms(category):
    from wqb.scout_semantic_catalog import _TAXONOMY
    return sorted(set(_normalize(t) for t in _TAXONOMY.get(category,())))


def _category_specificity(category,primary):
    matches=[t for t in _taxonomy_terms(category) if _has(_normalize(primary),t)]
    return sum(len(t) for t in matches)


def coherent_field_matches(candidates,slot,*,limit):
    """Require primary measurement evidence and a coherent proxy family.

    Broad lexical recall is provided by the existing catalog. The best
    source-observed primary match anchors the family. An ambiguous definition
    remains a single candidate for economic audit, not a silently substituted
    composite or correlated concept.
    """
    required=[_normalize(t) for t in slot['required_terms']]
    requested=_primary(' '.join(slot['meaning'].split()))
    want=_tokens(requested)
    request_periods=_period_signatures(_evidence(_HORIZON,requested))
    explicit_anchors=[term for term in _taxonomy_terms(slot['category']) if ' ' in term and _has(_normalize(requested),term)]
    ranked=[]
    for rank,field in enumerate(candidates):
        card=field_semantic_card(field)
        primary=_normalize(card['primary_definition'])
        if not all(_has(primary,t) for t in required):continue
        if explicit_anchors and not any(_has(primary,t) for t in explicit_anchors):continue
        reported=_period_signatures(card['horizon_evidence'])
        if request_periods and reported and request_periods.isdisjoint(reported):continue
        score=len(want&_tokens(primary))
        # Preserve source descriptions and the prior candidate ordering.
        enriched=deepcopy(field);enriched['semantic_card']=card
        enriched['match_evidence']['primary_definition_match']=True
        ranked.append((-score,rank,enriched))
    if not ranked:return []
    ranked.sort(key=lambda x:(x[0],x[1]));first=ranked[0][2];anchor=first['semantic_card']
    family=[f for _,_,f in ranked if _same_semantic_measurement(anchor,f['semantic_card'])]
    for item in family:
        item['match_evidence']['coherent_family_key']=anchor['concept_key']
        item['match_evidence']['semantic_equivalence_proved']=False
    return family[:limit]


def add_semantic_card_index(categories,fields,*,examples_per_category=2):
    """Present examples and coverage, not all per-field descriptions or IDs.

    Every observed category remains addressable and the full private field
    index is searched even when some examples do not fit the model prompt.
    """
    groups={k:{} for k in categories}
    for field in fields:
        card=field_semantic_card(field)
        key=card['concept_key']
        # Private field IDs must not appear as identifiers in card examples.
        primary=card['primary_definition']
        for identifier in (field.get('field_id'),field.get('dataset_id')):
            if isinstance(identifier,str) and len(identifier)>2 and (re.search(r'[_0-9]',identifier) or len(identifier)>24):
                primary=re.sub(re.escape(identifier),'[field]',primary,flags=re.I)
        example=dict(primary_definition=primary[:105],forms=card['measurement_forms'],objects=card['measurement_objects'],
                     horizon=card['horizon_evidence'][:2],storage_type=card['storage_type'],count=0)
        for category in field['categories']:
            g=groups[category]
            if key not in g:g[key]=example.copy()
            g[key]['count']+=1
    for category,g in groups.items():
        rows=sorted(g.values(),key=lambda r:(-_category_specificity(category,r['primary_definition']),-len(r['forms'])-len(r['objects'])-len(r['horizon']),-r['count'],r['primary_definition'],r['storage_type']))
        categories[category]['semantic_card_count']=len(rows)
        categories[category]['semantic_card_examples']=rows[:examples_per_category]
    return categories
