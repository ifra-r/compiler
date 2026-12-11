"""Helpers shared by the optimizer tests."""
import os
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from icc.codegen.asm import format_line, parse_line, write_asm
from icc.codegen.gen1 import generate
from icc.lexer.lexer import tokenize_string
from icc.parser.parser import parse_tokens
from icc.semantic.analyzer import analyze

RUNTIME = os.path.join(ROOT, "lib", "runtime.s")
HAVE_TOOLCHAIN = bool(sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")
                      and shutil.which("as") and shutil.which("ld"))
_RT = {}


def asm(text):
    return [parse_line(l) for l in text.strip("\n").splitlines()]


def code(lines):
    """Instructions and labels only, as plain strings."""
    return [format_line(l).strip() for l in lines if l.kind in ("instr", "label")]


def func(body, header="function f() -> int32  (line 1)"):
    """Wrap a body into a complete function the optimizers will accept."""
    return asm(f"    # {header}\n    .globl fn_f\nfn_f:\n    push rbp\n    mov rbp, rsp\n"
               + body.strip("\n") + "\n    leave\n    ret")


def body_of(lines):
    """Everything between the standard prologue and the final leave / ret."""
    c = code(lines)
    start = c.index("mov rbp, rsp") + 1
    return c[start:-2]


def compile_source(text):
    toks, _ = tokenize_string(text)
    r = analyze(parse_tokens(toks))
    return generate(r.program, r.tables, "t.citu")


def _runtime_object(d):
    if "o" not in _RT:
        _RT["dir"] = tempfile.mkdtemp()
        _RT["o"] = os.path.join(_RT["dir"], "rt.o")
        subprocess.run(["as", "-o", _RT["o"], RUNTIME], check=True, capture_output=True)
    return _RT["o"]


def run_lines(lines):
    """Assemble, link with the runtime and run. Returns (stdout, exit status)."""
    with tempfile.TemporaryDirectory() as d:
        s, o, exe = (os.path.join(d, n) for n in ("p.s", "p.o", "p"))
        write_asm(s, lines)
        subprocess.run(["as", "-o", o, s], check=True, capture_output=True)
        subprocess.run(["ld", "-o", exe, o, _runtime_object(d)], check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, timeout=20)
        return r.stdout.decode("latin-1"), r.returncode