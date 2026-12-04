"""Run `erawan phone list` and timestamp each output line and the exit (plan steps 28 and 30).

Prints every line with its elapsed time, then the exit time. If the command is
still running at 20 s it sends SIGABRT (with PYTHONFAULTHANDLER=1, for a stack
dump), and kills it at 35 s. Run with core dumps off: ``ulimit -c 0``.
"""
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

REPO = Path(__file__).resolve().parents[3]
t0 = time.monotonic()
env = dict(os.environ, PYTHONFAULTHANDLER='1', PYTHONUNBUFFERED='1')
p = subprocess.Popen([str(REPO / 'bin' / 'erawan'), 'phone', 'list'], stdout=subprocess.PIPE,
                     stderr=subprocess.STDOUT, text=True, env=env, cwd=REPO)


def reader():
    for line in p.stdout:
        print(f'[{time.monotonic() - t0:6.2f}s] {line.rstrip()}', flush=True)


th = threading.Thread(target=reader)
th.start()
try:
    p.wait(timeout=20)
except subprocess.TimeoutExpired:
    print(f'[{time.monotonic() - t0:6.2f}s] still running at 20 s: SIGABRT for a stack dump',
          flush=True)
    p.send_signal(signal.SIGABRT)
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill()
th.join()
print(f'[{time.monotonic() - t0:6.2f}s] exit={p.returncode}', flush=True)
