"""Run model-written Python with its tests in a child interpreter."""

import secrets
import subprocess
import sys
import tempfile

# What the child runs: OLMES's `unsafe_execute` with its `reliability_guard`, `swallow_io` and
# `time_limit` (`oe_eval/metrics/code_evals/code_execution_local.py`, from HumanEval's
# `execution.py`), which disable destructive calls before the program runs. Like theirs it is
# not a sandbox. OLMES's worker is forked from a process that has numpy and pandas loaded, so its
# programs import them after the guard as a lookup; the child loads those a program names first,
# as loading them calls what the guard disables. The child prints the nonce on the stdout it kept
# only after the program ran to its end, so a program that exits early, even with `os._exit(0)`,
# fails.
_CHILD = """
import builtins, faulthandler, importlib, io, os, shutil, signal, subprocess, sys, time

nonce, timeout = sys.argv[1], float(sys.argv[2])
program = sys.stdin.buffer.read().decode()
for name in ("numpy", "pandas"):
    if name in program:
        importlib.import_module(name)
out = os.fdopen(os.dup(1), "w")
# What the program writes, even to the descriptors themselves, never reaches the parent.
null = os.open(os.devnull, os.O_WRONLY)
os.dup2(null, 1)
os.dup2(null, 2)

class WriteOnly(io.StringIO):
    # Kept nowhere, so a program that prints in a loop holds no memory.
    def write(self, text):
        return len(text)
    def writelines(self, lines):
        pass
    def read(self, *args, **kwargs):
        raise OSError
    def readline(self, *args, **kwargs):
        raise OSError
    def readlines(self, *args, **kwargs):
        raise OSError
    def readable(self, *args, **kwargs):
        return False

faulthandler.disable()
builtins.exit = builtins.quit = builtins.help = None
for name in (
    "kill", "system", "putenv", "remove", "removedirs", "rmdir", "fchdir", "setuid", "fork",
    "forkpty", "killpg", "rename", "renames", "truncate", "replace", "unlink", "fchmod",
    "fchown", "chmod", "chown", "chroot", "lchflags", "lchmod", "lchown", "getcwd", "chdir",
):
    setattr(os, name, None)
shutil.rmtree = shutil.move = shutil.chown = None
subprocess.Popen = None
for name in ("ipdb", "joblib", "resource", "psutil", "tkinter"):
    sys.modules[name] = None

def stop(signum, frame):
    raise TimeoutError

sys.stdin = sys.stdout = sys.stderr = WriteOnly()
signal.signal(signal.SIGALRM, stop)
# Kept here, so a program that catches the alarm, or replaces `time.monotonic`, still fails
# once its time is up.
clock = time.monotonic
start = clock()
signal.setitimer(signal.ITIMER_REAL, timeout)
try:
    exec(program, {})
except BaseException:
    pass
else:
    signal.setitimer(signal.ITIMER_REAL, 0)
    if clock() - start <= timeout:
        out.write(nonce)
        out.flush()
"""


def passes(program: str, timeout: float = 3.0) -> bool:
    """
    Whether `program`, a model's code followed by its tests, runs to its end without raising within `timeout` seconds, as OLMES's `check_correctness` decides a code sample passes.

    It runs in a fresh `python -I` in an empty temporary directory, with no environment but one thread per numerical library, so no token reaches it, under OLMES's guard against destructive calls. That guard is not a sandbox: run untrusted programs only where losing the job's files is acceptable.

    Args:
        program (`str`):
            The Python source to run.
        timeout (`float`, *optional*, defaults to `3.0`):
            Seconds the program may run, OLMES's default, counted from when the program starts, after the interpreter has. A program still running then fails.
    """
    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as directory:
        try:
            child = subprocess.run(
                [sys.executable, "-I", "-c", _CHILD, nonce, str(timeout)],
                input=program.encode(),
                capture_output=True,
                # A failing program exits non-zero; only the nonce says it passed.
                check=False,
                cwd=directory,
                env={"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"},
                # The interpreter's start and the program's imports come on top of `timeout`.
                timeout=timeout + 10,
            )
        except subprocess.TimeoutExpired:
            return False
    # Bytes, as a program may write anything to its own file descriptors.
    return child.stdout == nonce.encode()
