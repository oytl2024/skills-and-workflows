"""Offline provider-object contract and lossless optional-field transport tests."""
import json
import unittest

from wqb.semantic_compilation import _check_schema
from wqb.full_semantic_model_worker import strict_worker_schema, normalize_worker_answer


def assert_closed_provider_objects(schema):
    """Input: JSON schema dict. Output: None; reject objects missing provider-required property declarations."""
    if isinstance(schema, dict):
        if schema.get('type') == 'object':
            if schema.get('additionalProperties') is not False or set(schema.get('required', [])) != set(schema.get('properties', {})):
                raise AssertionError('provider object requires every property')
        for value in schema.values():
            assert_closed_provider_objects(value)
    elif isinstance(schema, list):
        for value in schema:
            assert_closed_provider_objects(value)


def wire_answer(schema, answer):
    """Input: canonical schema/value. Output: strict fake-provider value, retaining deliberate unknown properties."""
    if schema == {}:
        return json.dumps(answer)
    if 'anyOf' in schema:
        for branch in schema['anyOf']:
            try:
                _check_schema(branch, answer)
            except ValueError:
                continue
            return wire_answer(branch, answer)
        raise ValueError('fixture has no schema branch')
    if schema.get('type') == 'object':
        result = {key: wire_answer(value, answer[key]) if key in answer else None
                  for key, value in schema['properties'].items()}
        result.update({key: value for key, value in answer.items() if key not in schema['properties']})
        return result
    if schema.get('type') == 'array':
        return [wire_answer(schema['items'], value) for value in answer]
    return answer


def fictional_scout_hypothesis(text):
    """Test fixture only; real economic claims are supplied by the software LLM."""
    return dict(omission='Fictional omitted condition.',mechanism=text,
        state_a='Higher observed condition',state_b='Lower observed condition',
        expected_return_a_vs_b='higher',alternative='Fictional alternative.',
        falsifier='Reject if state A has no higher return.')


def rendered_fictional_hypothesis(text):
    from wqb.scout_hypothesis import render_economic_hypothesis
    return render_economic_hypothesis(fictional_scout_hypothesis(text))


def scout_wire_answer(canonical, answer):
    """Fake current provider proposes a local edit derived from fictional test fixtures only."""
    from wqb.compact_tree import scout_wire_schema
    from wqb.scout_hypothesis import (children,contains,same,walk,exact_fields,
        require_economic_extension,_relation)
    if not answer['designs']:
        value=dict(action='stop',hypothesis=answer['summary'],baseline='null',extension=None,repair_recipe={})
    else:
        design,=answer['designs']
        base,child=design['baseline'],design['treatment']
        try:
            semantic=require_economic_extension(base,child)
            kind={'new_economic_variable':'variable','new_economic_decision_logic':'decision','new_economic_interaction':'interaction'}[semantic]
        except ValueError:
            kind='decision'
        a,b=base,child; path=[]
        while True:
            if any(contains(part,a) for _,part in children(b)):
                break
            ac,bc=children(a),children(b)
            if not ac or [k for k,_ in ac]!=[k for k,_ in bc]:break
            shape=lambda n:{k:v for k,v in n.items() if k not in ('args','kwargs','input','left','right')}
            if not same(shape(a),shape(b)):break
            diffs=[(i,x,y) for i,((_,x),(_,y)) in enumerate(zip(ac,bc)) if not same(x,y)]
            if len(diffs)!=1:break
            i,a,b=diffs[0];path.append(i)
        feature=next((part for part in walk(b) if part.get('kind')=='field' and
                      (part['dataset_id'],part['field_id']) not in exact_fields(base)),None) if kind=='variable' else None
        relation=_relation(a) if kind=='interaction' else None
        def template(n):
            if same(n,a):return dict(kind='local')
            if feature is not None and same(n,feature):return dict(kind='new')
            if relation is not None:
                for i,arg in enumerate(relation[1]):
                    if same(n,arg):return dict(kind='operand',index=i)
            from copy import deepcopy
            target=deepcopy(n)
            for keys,part in children(n):
                slot=target
                for k in keys[:-1]:slot=slot[k]
                slot[keys[-1]]=template(part)
            return target
        edit=dict(path=path,template=json.dumps(template(b),ensure_ascii=False))
        if kind=='variable':edit['new_feature']=json.dumps(feature,ensure_ascii=False)
        value=dict(action='fork',hypothesis=fictional_scout_hypothesis(design['hypothesis']),
                   baseline=json.dumps(base,ensure_ascii=False),extension=edit,repair_recipe=design['repair_recipe'])
    return wire_answer(scout_wire_schema(canonical),value)


class ModelSchemaTransportTests(unittest.TestCase):
    def test_all_initial_and_retrieval_wire_objects_declare_all_properties(self):
        from wqb.initial_research_planning import _output_schema
        from wqb.retrieval_research_planning import design_schema
        for canonical in [_output_schema(1), _output_schema(2, include_vector=True), design_schema()]:
            assert_closed_provider_objects(strict_worker_schema(canonical))

    def test_optional_reverse_roundtrip_absent_single_and_both_arms(self):
        from wqb.initial_research_planning import _output_schema
        schema = _output_schema(2)['properties']['tree']['properties']['nodes']['items']['properties']['reverse']
        reverse = dict(design_index=1, arm_id='baseline', interpretation='A hypothesis.', targets=[])
        for answer in ({}, {'baseline': reverse}, {'baseline': reverse, 'treatment': dict(reverse, arm_id='treatment')}):
            transported = wire_answer(schema, answer)
            self.assertEqual(normalize_worker_answer(schema, transported), answer)
        with self.assertRaises(ValueError):
            normalize_worker_answer(schema, dict(baseline=None))
