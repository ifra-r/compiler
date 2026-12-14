"""The icc driver: compile, assemble and link like gcc.

    icc a.citu b.citu -o prog        compile every file separately, then link
    icc -c a.citu                    stop after the object file (a.o)
    icc -S a.citu                    stop after the assembly (a.s)
    icc a.o b.o -o prog              link objects made earlier

Every .citu file goes through the phases one at a time, and each phase is the
very same command you can run by hand (`icc lex`, `icc parse`, ...): it reads
the file the previous phase wrote and writes its own. The driver is only the
trigger that runs them in order. Assembling and linking are delegated to the
GNU `as` and `ld`; a hand written linker is a later phase.
"""
import argparse
import io
import os
import platform
import shutil
import subprocess
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "lib" / "runtime.s"

STAGES = ("lex", "parse", "sema", "gen1", "gen2", "opt1", "opt2")
SUFFIX = {"lex": ".tokens.json", "parse": ".ast.json", "sema": ".sema.json",
          "gen1": ".gen1.s", "gen2": ".gen2.s", "opt1": ".opt1.s", "opt2": ".opt2.s"}
STAGES_AT_LEVEL = {0: 4, 1: 5, 2: 6, 3: 7}      # -O0 stops after gen1 ... -O3 runs everything


class DriverError(Exception):
    """Something the user needs to know about; printed as `icc: error: ...`."""


@dataclass
class Unit:
    path: Path
    kind: str                     # "citu", "asm" or "obj"
    stem: str                     # unique name used for the files in the build directory
    asm: Optional[Path] = None
    obj: Optional[Path] = None


# ---- inputs -----------------------------------------------------------------
def _units(paths) -> List[Unit]:
    used, units = set(), []
    for raw in paths:
        p = Path(raw)
        kind = {".citu": "citu", ".s": "asm", ".o": "obj"}.get(p.suffix)
        if kind is None:
            raise DriverError(f"{raw}: unrecognized file type (expected .citu, .s or .o)")
        if not p.is_file():
            raise DriverError(f"{raw}: no such file")
        stem, n = p.stem, 2
        while stem in used:
            stem = f"{p.stem}_{n}"
            n += 1
        used.add(stem)
        units.append(Unit(p, kind, stem))
    return units


# ---- running phases and tools -----------------------------------------------
def _run_stage(argv, verbose) -> int:
    from . import cli
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli.main(argv)
    if verbose:
        sys.stdout.write(buf.getvalue())
    return rc


def _compile_unit(unit, build, level, cpu, verbose) -> Path:
    prev = unit.path
    for stage in STAGES[:STAGES_AT_LEVEL[level]]:
        out = build / f"{unit.stem}{SUFFIX[stage]}"
        argv = [stage, str(prev), "-o", str(out)]
        if stage == "opt2":
            argv += ["--cpu", cpu]
        if _run_stage(argv, verbose) != 0:
            raise DriverError(f"{unit.path}: compilation failed in the {stage} phase")
        prev = out
    return prev


def _tool(name) -> str:
    if not (sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")):
        raise DriverError("assembling and linking need Linux on x86-64 (use -S to stop at assembly)")
    path = shutil.which(name)
    if not path:
        raise DriverError(f"'{name}' not found, icc needs the GNU binutils (assembler and linker)")
    return path


def _exec(cmd, verbose):
    if verbose:
        print("+ " + " ".join(str(c) for c in cmd), file=sys.stderr)
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.stderr:
        sys.stderr.write(r.stderr)
    if r.returncode != 0:
        raise DriverError(f"{os.path.basename(str(cmd[0]))} failed with exit status {r.returncode}")


# ---- whole program checks (what a linker would complain about) --------------
def check_program(units, build, need_main):
    """Looks across all .citu files at once, using the symbol tables the semantic
    phase wrote, so mistakes are reported with citu names instead of linker ones."""
    from .semantic.sema_io import read_sema
    defined, declared = {}, {}
    raw = any(u.kind != "citu" for u in units)
    for u in units:
        if u.kind != "citu":
            continue
        _, tables, _ = read_sema(build / f"{u.stem}.sema.json")
        scope_kind = {s["id"]: s["kind"] for s in tables["scopes"]}
        for s in tables["symbols"]:
            if s["kind"] == "func":
                target = defined if s["defined"] else declared
                target.setdefault(("function", s["name"]), []).append(u.path.name)
            elif s["kind"] == "var" and scope_kind[s["scope"]] == "global":
                defined.setdefault(("global variable", s["name"]), []).append(u.path.name)
            elif s["kind"] == "extern":
                declared.setdefault(("global variable", s["name"]), []).append(u.path.name)
    errors = []
    for (kind, name), files in sorted(defined.items()):
        if len(files) > 1:
            hint = " (define it in one file, use 'bahar' in the others)" if kind != "function" else ""
            errors.append(f"{kind} '{name}' is defined in more than one file: {', '.join(files)}{hint}")
    if not raw:
        for (kind, name), files in sorted(declared.items()):
            if (kind, name) not in defined:
                errors.append(f"undefined {kind} '{name}' (declared in {files[0]}, defined nowhere)")
        if need_main and ("function", "main") not in defined:
            errors.append("no function 'main' is defined, a program needs one")
    if errors:
        raise DriverError("\nicc: error: ".join(errors))


# ---- command line -----------------------------------------------------------
def _parser():
    p = argparse.ArgumentParser(
        prog="icc", description="ITU compiler collection: compile, assemble and link citu programs.",
        epilog="Single phases can still be run by hand: icc lex | parse | sema | gen1 | gen2 | opt1 | opt2 FILE")
    p.add_argument("inputs", nargs="*", metavar="FILE", help=".citu sources, .s assembly or .o objects")
    p.add_argument("-o", dest="output", metavar="FILE", help="output file (default a.out)")
    p.add_argument("-c", dest="compile_only", action="store_true", help="compile and assemble, do not link")
    p.add_argument("-S", dest="asm_only", action="store_true", help="compile only, leave the assembly")
    p.add_argument("-O", dest="level", type=int, choices=range(4), default=3, metavar="LEVEL",
                   help="0 = direct translation only, 1 = + code generation 2, 2 = + optimizer 1, "
                        "3 = + optimizer 2 (default)")
    p.add_argument("--cpu", choices=("native", "generic"), default="native",
                   help="what optimizer 2 tunes for (default: this machine)")
    p.add_argument("-B", "--build-dir", default="build", metavar="DIR",
                   help="where the files passed between phases are kept (default: build)")
    p.add_argument("--clean", action="store_true", help="delete the files in the build directory when done")
    p.add_argument("--run", action="store_true", help="run the program after linking and return its exit status")
    p.add_argument("-v", "--verbose", action="store_true", help="show every phase and every tool command")
    return p


def main(argv) -> int:
    args = _parser().parse_args(argv)
    try:
        return _build(args)
    except DriverError as e:
        print(f"icc: error: {e}", file=sys.stderr)
        return 1


def _build(args) -> int:
    if not args.inputs:
        raise DriverError("no input files")
    if args.compile_only and args.asm_only:
        raise DriverError("-c and -S cannot be used together")
    stop_early = args.compile_only or args.asm_only
    if stop_early and args.output and len(args.inputs) > 1:
        raise DriverError("-o cannot be used with -c or -S and several input files")
    if args.run and stop_early:
        raise DriverError("--run needs a linked program, do not combine it with -c or -S")
    units = _units(args.inputs)
    build = Path(args.build_dir)
    build.mkdir(parents=True, exist_ok=True)
    created = []

    for u in units:
        if u.kind == "citu":
            u.asm = _compile_unit(u, build, args.level, args.cpu, args.verbose)
            created += [build / f"{u.stem}{SUFFIX[s]}" for s in STAGES[:STAGES_AT_LEVEL[args.level]]]
        elif u.kind == "asm":
            u.asm = u.path
    if not stop_early:
        check_program(units, build, need_main=True)

    if args.asm_only:
        for u in units:
            if u.asm is None:
                print(f"icc: warning: {u.path}: not a source file, ignored by -S", file=sys.stderr)
                continue
            dest = Path(args.output) if args.output else Path(f"{u.path.stem}.s")
            shutil.copyfile(u.asm, dest)
        return _finish(args, created, None)

    assembler = _tool("as")
    for u in units:
        if u.kind == "obj":
            u.obj = u.path
            if args.compile_only:
                print(f"icc: warning: {u.path}: object file unused because linking is not done", file=sys.stderr)
            continue
        u.obj = Path(args.output) if (args.compile_only and args.output) else \
            (Path(f"{u.path.stem}.o") if args.compile_only else build / f"{u.stem}.o")
        _exec([assembler, "-o", u.obj, u.asm], args.verbose)
        if not args.compile_only:
            created.append(u.obj)
    if args.compile_only:
        return _finish(args, created, None)

    if not RUNTIME.is_file():
        raise DriverError(f"runtime not found at {RUNTIME}")
    runtime_obj = build / "runtime.o"
    _exec([assembler, "-o", runtime_obj, RUNTIME], args.verbose)
    created.append(runtime_obj)
    exe = Path(args.output or "a.out")
    _exec([_tool("ld"), "-o", exe] + [u.obj for u in units] + [runtime_obj], args.verbose)
    return _finish(args, created, exe)


def _finish(args, created, exe) -> int:
    if args.clean:
        for f in created:
            try:
                f.unlink()
            except OSError:
                pass
        try:
            Path(args.build_dir).rmdir()
        except OSError:
            pass
    if args.run and exe is not None:
        rc = subprocess.run([os.path.abspath(exe)]).returncode
        return rc if rc >= 0 else 128 - rc
    return 0