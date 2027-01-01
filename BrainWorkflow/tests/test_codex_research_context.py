"""Only the task-scoped BRAIN broker is advertised to research Codex."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


def fixture_cli_inventory(argv, **kwargs):
    """Fictional metadata only; no actual Codex process or token cost."""
    if argv[-3:] != ['mcp','list','--json']:
        raise AssertionError('expected CLI metadata probe')
    brain='mcp_servers.brain_research.enabled=false' not in argv
    unrelated='mcp_servers.unrelated_fixture.enabled=false' not in argv
    rows=[dict(name='brain_research',enabled=brain),dict(name='unrelated_fixture',enabled=unrelated)]
    return subprocess.CompletedProcess(argv,0,json.dumps(rows),'')


class CodexResearchContextTests(unittest.TestCase):
    def _scope(self, rows, *, brain=True):
        from wqb import codex_ai_worker
        isolate=getattr(codex_ai_worker,'scoped_research_mcp',None)
        self.assertIsNotNone(isolate,'Scout adapter must scope its actual model invocation')
        seen=[]
        def inspect(argv, **kwargs):
            seen.append((argv,kwargs))
            self.assertEqual(argv[-3:],['mcp','list','--json'])
            self.assertIn('--disable',argv)
            self.assertIn('plugins',argv)
            self.assertIn('apps',argv)
            self.assertIn('mcp_servers.brain_research.enabled='+json.dumps(brain),argv)
            result=rows.pop(0)
            if isinstance(result,Exception): raise result
            return subprocess.CompletedProcess(argv,0,json.dumps(result),'')
        with TemporaryDirectory() as tmp:
            args,receipt=isolate('fictional-codex',Path(tmp),['-c','mcp_servers.brain_research.enabled='+json.dumps(brain)],
                brain_enabled=brain,runner=inspect)
        return args,receipt,seen

    def test_research_exec_does_not_inherit_personal_memories_subagents_or_web_search(self):
        args,receipt,seen=self._scope([[dict(name='brain_research',enabled=True)]])
        self.assertIn('--no-read-memories',args)
        self.assertIn('--no-subagents',args)
        self.assertEqual(args[args.index('--web-search')+1],'disabled')
        self.assertNotIn('--ignore-user-config',args)
        self.assertNotIn('--ignore-rules',args)
        self.assertNotIn('--no-read-memories',seen[0][0])  # exec-only options, not MCP inventory
        self.assertTrue(receipt['brain_research_enabled'])

    def test_discover_and_disable_unrelated_servers_for_this_process_only(self):
        args,receipt,seen=self._scope([[dict(name='brain_research',enabled=True),dict(name='node_repl',enabled=True,transport={'secret':'never persist'}),dict(name='other',enabled=False)],
            [dict(name='brain_research',enabled=True),dict(name='node_repl',enabled=False),dict(name='other',enabled=False)]])
        self.assertIn('mcp_servers.node_repl.enabled=false',args)
        self.assertFalse(any('required=false' in x or 'ignore-' in x for x in args))
        self.assertEqual(receipt,dict(configured_servers=3,disabled_unrelated_servers=1,brain_research_enabled=True))
        self.assertEqual(len(seen),2)
        self.assertNotIn('node_repl',json.dumps(receipt))
        self.assertNotIn('secret',json.dumps(receipt))

    def test_zero_lookup_keeps_all_mcp_servers_disabled(self):
        args,receipt,seen=self._scope([[dict(name='brain_research',enabled=False)]],brain=False)
        self.assertEqual(receipt['brain_research_enabled'],False)
        self.assertEqual(receipt['disabled_unrelated_servers'],0)
        self.assertEqual(len(seen),1)

    def test_no_model_if_discovery_is_unavailable_or_final_scope_changes(self):
        for rows in ([subprocess.TimeoutExpired('fictional',4)],
                [[dict(name='brain_research',enabled=True),dict(name='bad.key',enabled=True)]],
                [[dict(name='brain_research',enabled=True),dict(name='security',enabled=True,required=True)]],
                [[dict(name='brain_research',enabled=True),dict(name='other',enabled=True)],
                 [dict(name='brain_research',enabled=True),dict(name='other',enabled=True)]],
                [[dict(name='brain_research',enabled=False)]]):
            with self.subTest(rows=rows),self.assertRaisesRegex(ValueError,'research tool scope'):
                self._scope(rows)
