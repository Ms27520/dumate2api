import os
import subprocess
import sys
import time

import pytest

from dumate2api import app


@pytest.mark.skipif(os.name != "nt", reason="Windows os.kill(pid, 0) semantics")
def test_windows_pid_probe_does_not_terminate_target():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        deadline = time.time() + 3
        while proc.poll() is not None and time.time() < deadline:
            time.sleep(0.02)
        assert app._pid_alive(proc.pid) is True
        assert proc.poll() is None
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)
    assert app._pid_alive(proc.pid) is False
