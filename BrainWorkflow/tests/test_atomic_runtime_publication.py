"""Shared Windows atomic publication, never retry external work."""
import json
import os
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from wqb.runtime_control import _write


def sharing_error(code):
    error=PermissionError('fictional Windows sharing denial')
    error.winerror=code
    return error


class AtomicRuntimePublicationTests(unittest.TestCase):
    def test_task_state_transient_sharing_error_retries_same_staged_bytes(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'task.json'
            _write(path,{'status':'outcome_received'})
            import os
            replace=os.replace
            attempted=[]
            def once(source,target):
                attempted.append((source,Path(source).read_bytes()))
                if len(attempted)==1:
                    self.assertEqual(json.loads(path.read_bytes()),{'status':'outcome_received'})
                    raise sharing_error(5)
                return replace(source,target)
            with patch('wqb.runtime_control.os.replace',side_effect=once):
                _write(path,{'status':'completed'})
            self.assertEqual(len(attempted),2)
            self.assertEqual(attempted[0],attempted[1])
            self.assertEqual(json.loads(path.read_bytes()),{'status':'completed'})
            self.assertEqual(list(Path(d).glob('*.tmp')),[])

    def test_persistent_windows_denial_keeps_old_state_and_cleans_stage(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'task.json'
            _write(path,{'status':'outcome_received'})
            with patch('wqb.runtime_control.os.replace',side_effect=sharing_error(32)) as replacement, patch('time.sleep'):
                with self.assertRaises(PermissionError):
                    _write(path,{'status':'completed'})
            self.assertGreater(replacement.call_count,1)
            self.assertLessEqual(replacement.call_count,10)
            self.assertEqual(json.loads(path.read_bytes()),{'status':'outcome_received'})
            self.assertEqual(list(Path(d).glob('*.tmp')),[])

    @unittest.skipUnless(os.name=='nt','Windows reader sharing behavior')
    def test_actual_windows_reader_lock_releases_before_completed_task_publication(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'task.json'
            _write(path,{'status':'outcome_received'})
            locked=path.open('rb')
            # Observe the genuine filesystem sharing denial before releasing it.
            staged=Path(d)/'probe.tmp'
            staged.write_text('probe')
            try:
                with self.assertRaises(PermissionError) as caught:
                    os.replace(staged,path)
                self.assertIn(caught.exception.winerror,(5,32,33))
                def release():
                    time.sleep(.05)
                    locked.close()
                thread=threading.Thread(target=release)
                thread.start()
                try:
                    _write(path,{'status':'completed'})
                finally:
                    thread.join()
                self.assertEqual(json.loads(path.read_bytes()),{'status':'completed'})
            finally:
                locked.close()
                staged.unlink(missing_ok=True)

    def test_unrelated_permission_and_io_errors_are_not_retried(self):
        for error in (sharing_error(87),PermissionError('ordinary denial'),OSError('disk failure')):
            with self.subTest(error=error), TemporaryDirectory() as d:
                path=Path(d)/'task.json'
                _write(path,{'status':'old'})
                with patch('wqb.runtime_control.os.replace',side_effect=error) as replacement:
                    with self.assertRaises(OSError):
                        _write(path,{'status':'new'})
                replacement.assert_called_once()
                self.assertEqual(json.loads(path.read_bytes()),{'status':'old'})

