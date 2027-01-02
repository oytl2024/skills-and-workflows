from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
import json
import unittest
from wqb.scout_experience import EXPERIENCE_SCHEMA, import_experience, read_experience


def method():
    return dict(id='comparable-companies',title='Comparable companies',categories=['method/contrast'],kind='method',scope='general',
                condition='When adding a variable', action='Hold original variables fixed',
                rationale='Isolate prediction increment', boundary='Observational, not causal proof',
                next_research='Test parent versus treatment with identical settings',
                evidence=[dict(type='forum_experience', ref='https://example.org/thread',
                               observation='Consultant described a thought experiment')],
                status='advisory')


class ScoutExperienceTests(unittest.TestCase):
    def test_schema_matches_portable_file_and_manual_import_is_idempotent(self):
        schema=json.loads((Path(__file__).resolve().parents[1]/'configs/scout_experience_schema.json').read_text(encoding='utf-8'))
        self.assertEqual(schema, EXPERIENCE_SCHEMA)
        with TemporaryDirectory() as temp:
            root=Path(temp)
            (root/'skills/brain-research').mkdir(parents=True)
            data=dict(lessons=[method()],limitations=['Not platform proof'])
            first=import_experience(root,data)
            second=import_experience(root,data)
            self.assertEqual(first['sha256'],second['sha256'])
            self.assertEqual(read_experience(root),data)
            self.assertFalse((root/'researchreport').exists())

    def test_forum_alone_cannot_be_promoted_to_empirical_support(self):
        with TemporaryDirectory() as temp:
            row=method();row['status']='supported'
            with self.assertRaises(ValueError):
                import_experience(Path(temp),dict(lessons=[row],limitations=[]))

    def test_empirical_experience_requires_existing_report_and_preserves_counterexample(self):
        with TemporaryDirectory() as temp:
            root=Path(temp); (root/'skills/brain-research').mkdir(parents=True)
            row=method(); row.update(id='observed-signal',kind='finding',status='limited')
            row['evidence']=[dict(type='real_report',ref='researchreport/r.md',observation='Measured contrast weak')]
            with self.assertRaises(ValueError):
                import_experience(root,dict(lessons=[row],limitations=[]))
            (root/'researchreport').mkdir();(root/'researchreport/r.md').write_text('evidence',encoding='utf-8')
            import_experience(root,dict(lessons=[row,method()],limitations=[]))
            contradiction=deepcopy(row);contradiction['boundary']='Other scope failed';contradiction['status']='contradicted'
            with self.assertRaises(ValueError):
                import_experience(root,dict(lessons=[contradiction],limitations=[]))
            self.assertEqual(len(read_experience(root)['lessons']),2)
            import_experience(root,dict(lessons=[contradiction],limitations=[]),replace=True)
            rows=read_experience(root)['lessons']
            self.assertEqual(len(rows),2)
            self.assertEqual(next(r for r in rows if r['id']=='observed-signal')['status'],'contradicted')

    def test_rejects_duplicate_id_and_unknown_shape(self):
        with TemporaryDirectory() as temp:
            root=Path(temp)
            for rows in ([method(),method()],[dict(method(),arbitrary_code='exec')]):
                with self.assertRaises(ValueError):
                    import_experience(root,dict(lessons=rows,limitations=[]))


class SkillAllocationTests(unittest.TestCase):
    def test_runtime_reads_only_precomputed_scope_bound_statistics(self):
        from unittest.mock import patch
        from wqb.scout_experience import read_skill_allocation, write_skill_allocation
        from wqb.resource_feedback import summarize
        scope={'instrument_type':'EQUITY','region':'USA','universe':'TOP3000','delay':1}
        settings={'instrumentType':'EQUITY','region':'USA','universe':'TOP3000','delay':1}
        period={'start':'2014-01-01','end':'2023-12-29'}
        profile=summarize([],scope,settings,period,7)
        with TemporaryDirectory() as temp:
            root=Path(temp);(root/'skills/brain-research').mkdir(parents=True)
            with patch('wqb.historical_exploration.workspace_scout_feedback',
                       side_effect=AssertionError('live research must not scan old runs')):
                self.assertEqual(read_skill_allocation(root,scope,settings,period)['cursor'],0)
                write_skill_allocation(root,scope,settings,period,profile)
                self.assertEqual(read_skill_allocation(root,scope,settings,period),profile)
                self.assertEqual(read_skill_allocation(root,dict(scope,region='EUR'),dict(settings,region='EUR'),period)['cursor'],0)
                self.assertEqual(read_skill_allocation(root,scope,dict(settings,decay=4),period)['cursor'],0)


class ScoutGuidanceTests(unittest.TestCase):
    def test_scout_intent_prefers_relevant_indexed_experience_across_languages(self):
        from wqb.research_skill_resources import query_skill
        with TemporaryDirectory() as temp:
            root=Path(temp);skill=root/'skills/brain-research';skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('Research method',encoding='utf-8')
            generic=dict(method(),id='generic',title='PROD_CORRELATION',condition='PROD_CORRELATION without diagnosis',categories=['general'])
            economy=dict(method(),id='economic',title='经济变量假设',condition='发现解释不足',categories=['研究方法/经济假设','研究方法/对照消融'])
            correlation=dict(method(),id='corr',title='共同风险与持仓',condition='原信号高度相关',categories=['目标/低相关','变量关系/风险暴露'])
            import_experience(root,dict(lessons=[generic,economy,correlation],limitations=[]))
            review=dict(correlation_context=dict(intent='decorrelation'),parent=dict(failed=['PROD_CORRELATION']))
            result=query_skill(root,dict(guidance=True,length=850),autonomous=True,
                context=dict(objective=dict(scout_review=review)))
            self.assertIn('Experience corr',result['text'])
            self.assertNotIn('Experience generic',result['text'])
            review=dict(correlation_context=dict(intent='signal_construction'),parent=dict(failed=['LOW_SHARPE']))
            result=query_skill(root,dict(guidance=True,length=850),autonomous=True,
                context=dict(objective=dict(scout_review=review)))
            self.assertIn('Experience economic',result['text'])
            self.assertNotIn('Experience corr',result['text'])
            review=dict(correlation_context=dict(intent='signal_construction',
                parent=dict(PROD_CORRELATION=dict(status='PENDING',value=None,limit=None))),
                parent=dict(failed=[]))
            result=query_skill(root,dict(guidance=True,length=850),autonomous=True,
                context=dict(objective=dict(scout_review=review)))
            self.assertIn('Experience economic',result['text'])
            self.assertNotIn('Experience corr',result['text'])


    def test_bounded_preload_contains_experience_with_scope_boundary_and_evidence(self):
        from wqb.research_skill_resources import query_skill
        with TemporaryDirectory() as temp:
            root=Path(temp);skill=root/'skills/brain-research';skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('Research method',encoding='utf-8')
            import_experience(root,dict(lessons=[method()],limitations=[]))
            answer=query_skill(root,dict(guidance=True,length=900),autonomous=True)
            self.assertIn('Hold original variables fixed',answer['text'])
            self.assertIn('Observational, not causal proof',answer['text'])
            self.assertIn('forum_experience',answer['text'])
            self.assertLessEqual(len(answer['text']),900)
            self.assertIn('Research method',answer['text'])

    def test_long_parent_data_quality_routing_and_whole_lesson_budget(self):
        from wqb.research_skill_resources import query_skill
        with TemporaryDirectory() as temp:
            root=Path(temp);skill=root/'skills/brain-research';skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('Generic method guidance. '*100,encoding='utf-8')
            quality=dict(method(),id='coverage',categories=['method/data-quality'],
                condition='Coverage and availability',action='Check point in time and coverage. '*9)
            regular=dict(method(),id='general')
            import_experience(root,dict(lessons=[regular,quality],limitations=[]))
            review=dict(parent=dict(expression='x'*6000,failed=['LOW_DURATION','LOW_COVERAGE']),
                correlation_context=dict(intent='signal_construction'))
            answer=query_skill(root,dict(guidance=True,length=850),autonomous=True,
                context=dict(objective=dict(scout_review=review)))
            self.assertIn('Experience coverage',answer['text'])
            self.assertIn('Observational, not causal proof',answer['text'])
            self.assertIn('coverage',answer['selection']['selected_ids'])
            self.assertLessEqual(len(answer['text']),850)

    def test_contradicted_lesson_never_becomes_positive_method(self):
        from wqb.research_skill_resources import query_skill
        with TemporaryDirectory() as temp:
            root=Path(temp);skill=root/'skills/brain-research';skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('Method guidance',encoding='utf-8')
            (root/'researchreport').mkdir()
            (root/'researchreport'/'r.md').write_text('Fixture',encoding='utf-8')
            contradicted=dict(method(),id='bad',categories=['goal/low-correlation'],
                status='contradicted',action='Multiply arbitrary unrelated variables',
                evidence=[dict(type='real_report',ref='researchreport/r.md',observation='No reduction')])
            import_experience(root,dict(lessons=[contradicted],limitations=[]))
            review=dict(parent=dict(failed=['PROD_CORRELATION']),
                correlation_context=dict(intent='decorrelation',parent=dict(PROD_CORRELATION=dict(status='FAIL',value=.9878,limit=.7))))
            answer=query_skill(root,dict(guidance=True,length=900),autonomous=True,
                context=dict(objective=dict(scout_review=review)))
            self.assertIn('Contradicted experience bad',answer['text'])
            self.assertNotIn('; method: Multiply',answer['text'])
            self.assertIn('No reduction',answer['text'])
