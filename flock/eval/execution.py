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
import ast, builtins, copy, faulthandler, importlib, io, os, shutil, signal, subprocess, sys, time

nonce, timeout = sys.argv[1], float(sys.argv[2])
program = sys.stdin.buffer.read().decode()

def eager(body, in_function):
    # Python 3.14 defers annotations (PEP 649) and OLMES's 3.12 evaluates them where they stand,
    # so there `def f(x: List[int])` with no `List` in scope fails. Each function's annotations
    # are evaluated just before it, and a variable's outside a function just after it.
    kept = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            given = [*a.posonlyargs, *a.args, a.vararg, *a.kwonlyargs, a.kwarg]
            notes = [arg.annotation for arg in given if arg is not None and arg.annotation]
            notes += [node.returns] if node.returns else []
            # A generic function's annotations name its type parameters, in scope only within.
            if notes and not node.type_params:
                kept.append(ast.Expr(ast.Tuple(copy.deepcopy(notes), ast.Load())))
            in_body = True
        elif isinstance(node, ast.AnnAssign) and not in_function:
            # After its value, as 3.12 evaluates it.
            kept += [node, ast.Expr(copy.deepcopy(node.annotation))]
            continue
        else:
            in_body = in_function and not isinstance(node, ast.ClassDef)
        for field, value in ast.iter_fields(node):
            if isinstance(value, list) and value and isinstance(value[0], ast.stmt):
                setattr(node, field, eager(value, in_body))
            elif isinstance(value, list):
                for part in value:
                    if isinstance(part, (ast.ExceptHandler, ast.match_case)):
                        part.body = eager(part.body, in_body)
        kept.append(node)
    return kept

try:
    tree = ast.parse(program)
except (SyntaxError, ValueError):
    code = program  # Fails as it is, when run.
else:
    future = any(
        isinstance(node, ast.ImportFrom) and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    )
    if not future:
        tree.body = eager(tree.body, False)
    code = compile(ast.fix_missing_locations(tree), "<string>", "exec")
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
    exec(code, {})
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
