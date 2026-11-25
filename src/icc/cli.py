"""icc command line. Each subcommand is one standalone phase that reads a file
and writes a file. Nothing here calls a later phase."""
import argparse
import os
import sys

from .errors import CompileErrors
from .lexer.lexer import tokenize_file
from .lexer.token_io import read_tokens, write_tokens
from .parser.ast import format_tree
from .parser.ast_io import read_ast, write_ast
from .parser.parser import parse_tokens
from .semantic.analyzer import analyze
from .semantic.sema_io import write_sema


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


def main(argv=None):
    p = argparse.ArgumentParser(prog="icc", description="ITU compiler collection (front end)")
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
    args = p.parse_args(argv)
    return args.func(args)