from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wqb.research_skill_resources import query_skill


class ResearchSkillResourcesTests(unittest.TestCase):
    def test_only_skill_and_report_markdown_are_readable(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / 'skills/brain-research'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text('Economic methods', encoding='utf-8')
            result = query_skill(root, dict(path='skills/brain-research/SKILL.md', start=0, length=8))
            self.assertEqual(result['text'], 'Economic')
            self.assertEqual(result['next_start'], 8)
            self.assertEqual(result['authority'], 'research_guidance_not_platform_proof')
            for path in ('raw/x.md', 'machine/x.json', 'wiki/x.md', '../AGENTS.md', '/secret.md'):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    query_skill(root, dict(path=path))

    def test_report_summary_is_small_and_reads_header_even_for_large_report(self):
        import json
        from wqb.research_task_report import render_report

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / 'run'
            run.mkdir()
            report = root / 'researchreport/case.md'
            report.parent.mkdir()
            task = dict(runs_root=str(run), task_id='case', status='completed_no_candidate',
                        selection=dict(scope=dict(region='USA', delay=1, universe='TOP3000')),
                        reason='no_signal', created_at='', ended_at='')
            report.write_text(render_report(task) + 'x' * 2_100_000, encoding='utf-8')
            result = query_skill(root, dict(path='researchreport/case.md', summary=True))
            self.assertEqual(result['summary']['status'], 'completed_no_candidate')
            self.assertEqual(result['summary']['scope']['region'], 'USA')
            self.assertEqual(result['summary']['point_count'], 0)
            self.assertIsNone(result['summary']['observed_efficiency']['realized_usd_per_full_workflow_token'])
            self.assertLess(len(json.dumps(result)), 4000)
            self.assertEqual(result['authority'], 'research_guidance_not_platform_proof')
            with self.assertRaises(ValueError):
                query_skill(root, dict(path='researchreport/case.md', summary=True, start=5))
            with self.assertRaises(ValueError):
                query_skill(root, dict(path='researchreport/case.md'))

    def test_autonomous_research_only_reads_skill_never_report_header_or_body(self):
        from unittest.mock import patch
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            directory=root/'researchreport';directory.mkdir()
            (directory/'ordinary.md').write_text('private measured trajectory',encoding='utf-8')
            skill=root/'skills/brain-research';skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('method guidance',encoding='utf-8')
            original_open=Path.open
            def guarded_open(path,*args,**kwargs):
                if path.is_relative_to(directory):
                    raise AssertionError('research must not read report headers or bodies')
                return original_open(path,*args,**kwargs)
            with patch.object(Path,'open',guarded_open):
                listed=query_skill(root,{},autonomous=True)
                self.assertEqual([item['path'] for item in listed['items']],['skills/brain-research/SKILL.md'])
                for args in (dict(path='researchreport/ordinary.md'),
                             dict(path='researchreport/ordinary.md',summary=True)):
                    with self.assertRaises(ValueError):
                        query_skill(root,args,autonomous=True)
                self.assertEqual(query_skill(root,dict(path='skills/brain-research/SKILL.md'),autonomous=True)['text'],'method guidance')
            self.assertEqual(query_skill(root,dict(path='researchreport/ordinary.md'))['text'],'private measured trajectory')

    def test_report_headers_accept_both_line_endings_without_losing_provenance(self):
        import hashlib
        import json
        for nl in (b"\n", b"\r\n"):
            with self.subTest(newline=nl), TemporaryDirectory() as temporary:
                root=Path(temporary)
                folder=root/'researchreport'
                folder.mkdir()
                metadata=dict(task_id='case',status='completed_no_candidate',
                              research_origin='externally_seeded_backend_diagnostic')
                header=nl.join((b'<!-- research-task-report:v1 -->',b'',b'# case',b'',
                                b'```json',json.dumps(metadata).encode('utf-8'),b'```'))
                (folder/'case.md').write_bytes(header+nl+b'trajectory')
                result=query_skill(root,dict(path='researchreport/case.md',summary=True))
                self.assertEqual(result['header_sha256'],hashlib.sha256(header).hexdigest())
                self.assertEqual(query_skill(root,{},autonomous=True)['items'],[])
                with self.assertRaises(ValueError):
                    query_skill(root,dict(path='researchreport/case.md',summary=True),autonomous=True)

    def test_discovery_is_bounded_and_does_not_read_other_directories(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'skills/brain-research').mkdir(parents=True)
            for name in ('SKILL.md', 'notes.md'):
                (root / 'skills/brain-research' / name).write_text('methods', encoding='utf-8')
            (root / 'skills/brain-research/private.json').write_text('{}', encoding='utf-8')
            result = query_skill(root, dict(limit=1))
            self.assertEqual(len(result['items']), 1)
            self.assertEqual(result['next_offset'], 1)
            with self.assertRaises(ValueError):
                query_skill(root, dict(path='skills/brain-research/SKILL.md', length=True))


if __name__ == '__main__':
    unittest.main()
