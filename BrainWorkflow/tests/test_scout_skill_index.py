from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from wqb.scout_experience import import_experience
from wqb.research_skill_resources import query_skill


def entry(identifier,title,categories,action,scope='general'):
    return dict(id=identifier,title=title,categories=categories,kind='method',scope=scope,
                condition='When researching matching evidence',action=action,rationale='Test the mechanism',
                boundary='No causal proof',next_research='Run a measured contrast',
                evidence=[dict(type='forum_experience',ref='https://example.org/thread',
                               observation='Consultant methodology')],
                status='advisory')


class ScoutSkillIndexTests(unittest.TestCase):
    def test_category_index_has_no_body_and_reads_only_selected_category(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);(root/'skills/brain-research').mkdir(parents=True)
            one=entry('contrast','Contrast',['method/contrast','signal/info'],'CONTRAST BODY')
            two=entry('risk','Risk',['signal/risk'],'RISK BODY',scope='USA')
            import_experience(root,dict(lessons=[one,two],limitations=[]))
            listing=query_skill(root,dict(index=True),autonomous=True)
            self.assertEqual(set(row['category'] for row in listing['items']),{'method/contrast','signal/info','signal/risk'})
            self.assertNotIn('CONTRAST BODY',str(listing))
            self.assertNotIn('RISK BODY',str(listing))
            found=query_skill(root,dict(category='signal/info'),autonomous=True)
            self.assertEqual([row['id'] for row in found['items']],['contrast'])
            self.assertEqual(found['items'][0]['action'],'CONTRAST BODY')
            self.assertEqual(query_skill(root,dict(category='unknown'),autonomous=True)['items'],[])
            self.assertEqual(query_skill(root,dict(lesson_id='risk'),autonomous=True)['items'],[two])

    def test_category_and_index_paging_and_schema_validation(self):
        with TemporaryDirectory() as temp:
            root=Path(temp);(root/'skills/brain-research').mkdir(parents=True)
            rows=[entry(f'item-{n}',f'Item {n}',['open/category'],str(n)) for n in range(4)]
            import_experience(root,dict(lessons=rows,limitations=[]))
            self.assertEqual(query_skill(root,dict(category='open/category',limit=2),autonomous=True)['next_offset'],2)
            self.assertEqual([r['id'] for r in query_skill(root,dict(category='open/category',offset=2,limit=2),autonomous=True)['items']],['item-2','item-3'])
            for bad in (dict(rows[0],categories=[]),dict(rows[0],categories=['same','same'])):
                with self.assertRaises(ValueError):
                    import_experience(root,dict(lessons=[bad],limitations=[]))
