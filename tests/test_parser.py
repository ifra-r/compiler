import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from icc.errors import CompileErrors
from icc.lexer.lexer import tokenize_string
from icc.parser.ast_io import read_ast, write_ast
from icc.parser.parser import parse_tokens

DEMO = os.path.join(os.path.dirname(__file__), "..", "examples", "demo.citu")


def parse(text):
    toks, _ = tokenize_string(text)
    return parse_tokens(toks)


def errors(text):
    with unittest.TestCase().assertRaises(CompileErrors) as cm:
        parse(text)
    return [d.message for d in cm.exception.diagnostics]


def in_main(body):
    return "int32 main() {\n" + body + "\n}"


class ParserTests(unittest.TestCase):
    def test_demo_parses(self):
        with open(DEMO) as f:
            prog = parse(f.read())
        self.assertEqual([i.kind for i in prog.items],
                         ["StructDef", "VarDecl", "FuncDef", "FuncDef"])

    def test_prototype(self):
        self.assertEqual(parse("int32 f(int32 a, char b);").items[0].kind, "FuncProto")

    def test_precedence(self):
        prog = parse(in_main("int32 x;\nx = 1 + 2 * 3;"))
        expr = prog.items[0].body.stmts[0].value
        self.assertEqual((expr.op, expr.right.op), ("+", "*"))

    def test_left_associativity(self):
        prog = parse(in_main("int32 x;\nx = 8 - 2 - 1;"))
        expr = prog.items[0].body.stmts[0].value
        self.assertEqual((expr.op, expr.left.op), ("-", "-"))

    def test_else_if_chain(self):
        prog = parse(in_main("if (1) { break; } else if (2) { break; } else { break; }"))
        stmt = prog.items[0].body.stmts[0]
        self.assertEqual(stmt.orelse.kind, "If")
        self.assertEqual(stmt.orelse.orelse.kind, "Block")

    def test_ast_file_roundtrip(self):
        with open(DEMO) as f:
            prog = parse(f.read())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.json")
            write_ast(p, prog, "demo.citu", "demo.tokens.json")
            back, _ = read_ast(p)
        self.assertEqual(back.to_dict(), prog.to_dict())

    def test_braces_are_mandatory(self):
        self.assertIn("braces are mandatory",
                      errors(in_main("while (1) break;"))[0])
        self.assertIn("braces are mandatory",
                      errors(in_main("if (1) { break; } else break;"))[0])

    def test_declaration_after_statement_rejected(self):
        msgs = errors(in_main("int32 a;\na = 1;\nint32 b;"))
        self.assertIn("top of a block", msgs[0])

    def test_class_and_do_rejected(self):
        self.assertIn("classes are not supported", errors("class A { }")[0])
        self.assertIn("do while is not supported", errors(in_main("do { } while (1);"))[0])

    def test_bad_assignment_target_and_useless_statement(self):
        self.assertIn("left side", errors(in_main("1 = 2;"))[0])
        self.assertIn("does nothing", errors(in_main("1 + 2;"))[0])

    def test_recovers_and_reports_several_errors(self):
        msgs = errors(in_main("int32 a;\na = ;\na = 1\nbreak;"))
        self.assertGreaterEqual(len(msgs), 2)

    def test_garbage_never_hangs(self):
        for junk in ("}", "{{{", "int32", "struct", "int32 f(", "if", ")))", ";;;"):
            with self.assertRaises(CompileErrors):
                parse(junk)


if __name__ == "__main__":
    unittest.main()