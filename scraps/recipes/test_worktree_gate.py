"""Exercise admission with fake measurements and child commands."""
import contextlib
import io
import tempfile
import threading
import time
from pathlib import Path
import unittest
from unittest.mock import patch
import worktree_gate as gate

class GateTests(unittest.TestCase):
    def test_target_is_50_gibibytes(self):
        self.assertEqual(gate.TARGET, 52_428_800 * 1024)

    def test_thresholds_in_gibibytes(self):
        for size, code, warning in [(78_643_200 * 1024 - 1, 0, False), (78_643_200 * 1024, 0, True), (104_857_600 * 1024 - 1, 0, True), (104_857_600 * 1024, 1, True)]:
            with self.subTest(size=size), patch.object(gate, 'measure', return_value=size), patch.object(gate, 'cleanup'), patch.object(gate.subprocess, 'call', return_value=0) as call, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(gate.admit(['git', 'worktree', 'add']), code)
                self.assertEqual('WARNING' in err.getvalue(), warning)
                self.assertEqual(call.called, code == 0)

    def test_measure_failure_refuses_creation(self):
        with patch.object(gate, 'measure', side_effect=OSError('failed')), patch.object(gate.subprocess, 'call') as call, contextlib.redirect_stderr(io.StringIO()):
            self.assertNotEqual(gate.admit(['git']), 0)
            call.assert_not_called()

    def test_lock_serializes_competing_admissions(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(gate.Path, 'home', return_value=Path(directory)):
            active = 0
            peak = 0
            mutex = threading.Lock()
            def run():
                nonlocal active, peak
                with gate.creation_lock():
                    with mutex:
                        active += 1
                        peak = max(peak, active)
                    time.sleep(.1)
                    with mutex:
                        active -= 1
            threads = [threading.Thread(target=run) for _ in range(2)]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
            self.assertEqual(peak, 1)

    def test_child_failure_propagates(self):
        with patch.object(gate, 'measure', return_value=0), patch.object(gate.subprocess, 'call', return_value=42):
            self.assertEqual(gate.admit(['git']), 42)

if __name__ == '__main__':
    unittest.main()
