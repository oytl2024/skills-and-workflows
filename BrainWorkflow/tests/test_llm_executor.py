"""One registered adapter boundary without a provider-specific research path."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from wqb import llm_executor
from wqb.workflow_driver import resolve_ai_executor_argv
from wqb.retrieval_research_planning import create_retrieval_model_runner


class LLMExecutorTests(unittest.TestCase):
    def test_codex_default_and_unknown_unregistered_live_provider(self):
        adapter=llm_executor.require_adapter(dict(ai_executor='codex'))
        self.assertEqual(adapter.worker_module,'wqb.codex_ai_worker')
        self.assertEqual(adapter.argv(),resolve_ai_executor_argv(dict(ai_executor='codex')))
        for config in ({},{'ai_executor':'unregistered'},{'ai_executor_argv':['untrusted']}):
            with self.subTest(config=config),self.assertRaisesRegex(ValueError,'registered'):
                create_retrieval_model_runner(Path('.'),config,lambda:None)

    def test_replacing_adapter_changes_only_the_worker_invocation(self):
        fixture=llm_executor.LLMAdapter('fictional','tests.fictional_model_worker')
        with patch.dict(llm_executor._ADAPTERS,{'fictional':fixture}):
            self.assertEqual(resolve_ai_executor_argv(dict(ai_executor='fictional')),
                             [sys.executable,'-m','tests.fictional_model_worker','{input}','{output}'])
            runner=create_retrieval_model_runner(Path('.'),dict(ai_executor='fictional'),lambda:None)
            self.assertTrue(callable(runner))
            self.assertEqual(llm_executor.worker_modules(),{'wqb.codex_ai_worker','tests.fictional_model_worker'})
