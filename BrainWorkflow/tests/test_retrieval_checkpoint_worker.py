"""The new checkpoint must use existing read-only process boundaries without live calls."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


class RetrievalCheckpointWorkerTests(unittest.TestCase):
    def test_worker_supplies_retrieval_tools_and_returns_strict_complete_answer(self):
        from wqb import codex_ai_worker as worker
        from wqb import retrieval_research_planning as planning
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            input_path = run / 'stages/ai/ai_checkpoint_runs/test/attempt/input.json'
            input_path.parent.mkdir(parents=True)
            input_path.write_text(json.dumps(dict(checkpoint_type=planning.CHECKPOINT_TYPE,
                evidence_paths=[planning.TASK_PATH], reason='Offline test.')), encoding='utf-8')
            schema = dict(type='object', properties=dict(summary=dict(type='string'),
                selection=dict(type='array', items=dict(type='string')),
                reverse=dict(type='object', properties=dict(baseline=dict(type='string')),
                    required=[], additionalProperties=False)),
                required=['summary', 'selection'], additionalProperties=False)
            task = dict(brief=dict(output_schema=schema),identity=dict(config={}))
            task['input_sha256'] = planning._digest(task['identity'])
            planning._save(run, task)
            answer = dict(summary='An offline plan.', selection=['field'], reverse={})
            commands = []

            def execute(argv, *args):
                """Input: owned Codex argv/options. Output: fake successful process and strict answer file."""
                commands.append(argv)
                from tests.test_model_schema_transport import assert_closed_provider_objects, wire_answer
                sent = json.loads(Path(argv[argv.index('--output-schema') + 1]).read_text())
                assert_closed_provider_objects(sent)
                Path(argv[argv.index('--output-last-message') + 1]).write_text(json.dumps(wire_answer(schema, answer)), encoding='utf-8')
                return subprocess.CompletedProcess(argv, 0, '', '')

            with patch.object(planning, 'authenticated_design_task', return_value=task), \
                    patch.object(planning, 'query_design_task', return_value=dict(valid=True)) as query, \
                    patch.object(planning, 'retrieval_projection', return_value=dict(query_command=['local-query'])), \
                    patch.object(worker.shutil, 'which', return_value='codex'), \
                    patch('wqb.ai_checkpoints._run_cancellable', side_effect=execute):
                result = worker.run_worker(input_path, input_path.parent / 'result.json')
            self.assertEqual(result, answer)
            self.assertEqual(len(commands), 1)
            query.assert_called_once_with(run, 'validate', dict(
                selection=answer['selection'], answer=answer, history_selection=[]), origin='worker_final_validation')
            self.assertIn('read-only', commands[0])
            self.assertEqual(commands[0][commands[0].index('--model') + 1], 'gpt-6-luna')
            self.assertEqual([arg for arg in commands[0] if arg.startswith('model_reasoning_effort=')],
                             ['model_reasoning_effort=low'])
            self.assertIn('local-query', commands[0][-1])
            self.assertNotIn('Read full source_texts', commands[0][-1])

    def test_empty_plan_reports_missing_designs_before_field_lookup(self):
        from wqb import codex_ai_worker as worker
        from wqb import retrieval_research_planning as planning
        from tests.test_model_schema_transport import wire_answer

        schema = planning.design_schema(expression_tool=True)
        task = dict(brief=dict(output_schema=schema), identity=dict(config=dict(expression_tool_version=1)))
        task['input_sha256'] = planning._digest(task['identity'])
        draft = dict(summary='No compatible input found.', selection=[], history_selection=[],
                     designs=[], tree=dict(roots=[], nodes=[]), data_characteristics=[])
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            source = run / 'stages/ai/ai_checkpoint_runs/test/attempt/input.json'
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(dict(checkpoint_type=planning.CHECKPOINT_TYPE,
                evidence_paths=[planning.TASK_PATH], reason='Offline test.')), encoding='utf-8')
            planning._save(run, task)

            def execute(argv, *args):
                output = Path(argv[argv.index('--output-last-message') + 1])
                output.write_text(json.dumps(wire_answer(schema, draft)), encoding='utf-8')
                return subprocess.CompletedProcess(argv, 0, '', '')

            with (patch.object(planning, 'authenticated_design_task', return_value=task),
                  patch.object(planning, 'query_design_task', return_value=dict(valid=True)) as query,
                  patch.object(planning, 'retrieval_projection', return_value=dict(query_command=['local-query'])),
                  patch.object(worker.shutil, 'which', return_value='codex'),
                  patch('wqb.ai_checkpoints._run_cancellable', side_effect=execute) as model):
                result = worker.run_worker(source, source.parent / 'result.json')
                model.assert_called_once()
                query.assert_not_called()
                self.assertIn('model_returned_no_plan', result['summary'])
                self.assertEqual(result['designs'], [])
                # This deliberately minimal authenticated-task fixture has no real
                # knowledge generation. Exercise the empty-plan check after the
                # generation boundary rather than letting the missing fixture root
                # mask the intended diagnostic.
                task['identity']['knowledge_root'] = str(run)
                with (patch.object(planning, '_validate_generation'),
                      patch.object(planning, '_resolved_context') as resolve):
                    receipt = planning._query_design_task_local(run, 'validate', dict(answer=draft))
                resolve.assert_not_called()
                self.assertFalse(receipt['valid'])
                self.assertIn('model_returned_no_plan', receipt['diagnostics'][0]['message'])
