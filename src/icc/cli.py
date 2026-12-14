"""icc command line. Each subcommand is one standalone phase that reads a file
and writes a file. Nothing here calls a later phase."""
import argparse
import os
import sys

from .codegen.asm import read_asm, write_asm
from .codegen.gen2 import count_instructions, revise
from .optimizer import cpu as cpu_profiles
from .optimizer.opt1 import optimize as optimize1
from .optimizer.opt2 import optimize as optimize2
from .codegen.gen1 import generate
from .errors import CompileErrors
from .lexer.lexer import tokenize_file
from .lexer.token_io import read_tokens, write_tokens
from .parser.ast import format_tree
from .parser.ast_io import read_ast, write_ast
from .parser.parser import parse_tokens
from .semantic.analyzer import analyze
from .semantic.sema_io import read_sema, write_sema


def _swap_suffix(path, old, new):
    base = path[:-len(old)] if path.endswith(old) else os.path.splitext(path)[0]
    return base + new


def cmd_lex(args):
    out = args.output or _swap_suffix(args.input, ".citu", ".tokens.json")
    try:
        tokens, symtab = tokenize_file(args.input)
    except CompileErrors as e:
        for d in e.diagnostics:
            print(d.format(args.input), file=sys.stderr)
        return 1
    write_tokens(out, tokens, symtab, args.input)
    print(f"icc lex: {len(tokens)} tokens -> {out}")
    return 0


def cmd_parse(args):
    out = args.output or _swap_suffix(args.input, ".tokens.json", ".ast.json")
    tokens, _symbols, source = read_tokens(args.input)
    try:
        program = parse_tokens(tokens)
    except CompileErrors as e:
        for d in e.diagnostics:
            print(d.format(source), file=sys.stderr)
        return 1
    write_ast(out, program, source, args.input)
    print(f"icc parse: {len(program.items)} top level items -> {out}")
    if args.tree:
        print(format_tree(program))
    return 0


def cmd_sema(args):
    out = args.output or _swap_suffix(args.input, ".ast.json", ".sema.json")
    program, source = read_ast(args.input)
    try:
        result = analyze(program)
    except CompileErrors as e:
        for d in e.diagnostics:
            print(d.format(source), file=sys.stderr)
        return 1
    for d in result.warnings:
        print(d.format(source), file=sys.stderr)
    write_sema(out, result.program, result.tables, source, args.input)
    print(f"icc sema: {len(result.tables['symbols'])} symbols, "
          f"{len(result.warnings)} warning(s) -> {out}")
    if args.tree:
        print(format_tree(result.program))
    return 0


def cmd_gen1(args):
    out = args.output or _swap_suffix(args.input, ".sema.json", ".gen1.s")
    program, tables, source = read_sema(args.input)
    try:
        lines = generate(program, tables, source)
    except CompileErrors as e:
        for d in e.diagnostics:
            print(d.format(source), file=sys.stderr)
        return 1
    write_asm(out, lines)
    count = sum(1 for l in lines if l.kind == "instr")
    print(f"icc gen1: {count} instructions -> {out}")
    return 0


def cmd_gen2(args):
    out = args.output or _swap_suffix(args.input, ".gen1.s", ".gen2.s")
    lines = read_asm(args.input)
    before = count_instructions(lines)
    revised, stats = revise(lines)
    write_asm(out, revised)
    after = count_instructions(revised)
    saved = 100 * (before - after) // before if before else 0
    print(f"icc gen2: {before} -> {after} instructions ({saved}% fewer) -> {out}")
    if args.stats:
        for name, n in sorted(stats.items(), key=lambda kv: -kv[1]):
            print(f"  {name}: {n}")
    return 0


def _report(name, before, after, out, stats, show):
    saved = 100 * (before - after) // before if before else 0
    print(f"icc {name}: {before} -> {after} instructions ({saved}% fewer) -> {out}")
    if show:
        for rule, n in sorted(stats.items(), key=lambda kv: -kv[1]):
            print(f"  {rule}: {n}")


def cmd_opt1(args):
    out = args.output or _swap_suffix(args.input, ".gen2.s", ".opt1.s")
    lines = read_asm(args.input)
    new, stats = optimize1(lines)
    write_asm(out, new)
    _report("opt1", count_instructions(lines), count_instructions(new), out, stats, args.stats)
    return 0


def cmd_opt2(args):
    out = args.output or _swap_suffix(args.input, ".opt1.s", ".opt2.s")
    profile = cpu_profiles.GENERIC if args.cpu == "generic" else cpu_profiles.detect()
    lines = read_asm(args.input)
    new, stats = optimize2(lines, profile)
    write_asm(out, new)
    print(f"icc opt2: tuned for {profile.name}")
    _report("opt2", count_instructions(lines), count_instructions(new), out, stats, args.stats)
    return 0


SUBCOMMANDS = ("lex", "parse", "sema", "gen1", "gen2", "opt1", "opt2")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] not in SUBCOMMANDS:           # gcc style: icc a.citu b.citu -o prog
        from . import driver
        return driver.main(argv)
    p = argparse.ArgumentParser(prog="icc", description="ITU compiler collection, one phase at a time")
    sub = p.add_subparsers(dest="cmd", required=True)
    lex = sub.add_parser("lex", help="source.citu -> tokens file")
    lex.add_argument("input")
    lex.add_argument("-o", "--output")
    lex.set_defaults(func=cmd_lex)
    par = sub.add_parser("parse", help="tokens file -> ast file")
    par.add_argument("input")
    par.add_argument("-o", "--output")
    par.add_argument("--tree", action="store_true", help="also print a readable tree")
    par.set_defaults(func=cmd_parse)
    sem = sub.add_parser("sema", help="ast file -> annotated ast and symbol table file")
    sem.add_argument("input")
    sem.add_argument("-o", "--output")
    sem.add_argument("--tree", action="store_true", help="also print a readable tree")
    sem.set_defaults(func=cmd_sema)
    g1 = sub.add_parser("gen1", help="sema file -> x86-64 assembly (direct translation)")
    g1.add_argument("input")
    g1.add_argument("-o", "--output")
    g1.set_defaults(func=cmd_gen1)
    g2 = sub.add_parser("gen2", help="gen1 assembly -> revised assembly (peephole)")
    g2.add_argument("input")
    g2.add_argument("-o", "--output")
    g2.add_argument("--stats", action="store_true", help="show how often each rule fired")
    g2.set_defaults(func=cmd_gen2)
    o1 = sub.add_parser("opt1", help="gen2 assembly -> optimized assembly (machine independent)")
    o1.add_argument("input")
    o1.add_argument("-o", "--output")
    o1.add_argument("--stats", action="store_true", help="show how often each optimization fired")
    o1.set_defaults(func=cmd_opt1)
    o2 = sub.add_parser("opt2", help="opt1 assembly -> assembly tuned for this CPU")
    o2.add_argument("input")
    o2.add_argument("-o", "--output")
    o2.add_argument("--cpu", choices=("native", "generic"), default="native",
                    help="tune for the CPU icc runs on (default) or for a generic x86-64")
    o2.add_argument("--stats", action="store_true", help="show how often each optimization fired")
    o2.set_defaults(func=cmd_opt2)
    args = p.parse_args(argv)
    return args.func(args)