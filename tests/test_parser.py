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
    return "kaam int32 main() {\n" + body + "\n}"


class ParserTests(unittest.TestCase):
    def test_demo_parses(self):
        with open(DEMO) as f:
            prog = parse(f.read())
        self.assertEqual([i.kind for i in prog.items],
                         ["StructDef", "VarDecl", "FuncDef", "FuncDef"])

    def test_prototype(self):
        self.assertEqual(parse("kaam int32 f(int32 a, char b);").items[0].kind, "FuncProto")

    def test_precedence(self):
        prog = parse(in_main("int32 x;\nx meindalo 1 + 2 * 3;"))
        expr = prog.items[0].body.stmts[0].value
        self.assertEqual((expr.op, expr.right.op), ("+", "*"))

    def test_left_associativity(self):
        prog = parse(in_main("int32 x;\nx meindalo 8 - 2 - 1;"))
        expr = prog.items[0].body.stmts[0].value
        self.assertEqual((expr.op, expr.left.op), ("-", "-"))

    def test_else_if_chain(self):
        prog = parse(in_main("agar (1) { nikal; } warna agar (2) { nikal; } warna { nikal; }"))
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
                      errors(in_main("jabtak (1) nikal;"))[0])
        self.assertIn("braces are mandatory",
                      errors(in_main("agar (1) { nikal; } warna nikal;"))[0])

    def test_declaration_after_statement_rejected(self):
        msgs = errors(in_main("int32 a;\na meindalo 1;\nint32 b;"))
        self.assertIn("top of a block", msgs[0])

    def test_class_and_do_rejected(self):
        self.assertIn("classes are not supported", errors("class A { }")[0])
        self.assertIn("do while is not supported", errors(in_main("do { } jabtak (1);"))[0])

    def test_bad_assignment_target_and_useless_statement(self):
        self.assertIn("left side", errors(in_main("1 meindalo 2;"))[0])
        self.assertIn("does nothing", errors(in_main("1 + 2;"))[0])

    def test_recovers_and_reports_several_errors(self):
        msgs = errors(in_main("int32 a;\na meindalo ;\na meindalo 1\nnikal;"))
        self.assertGreaterEqual(len(msgs), 2)

    def test_garbage_never_hangs(self):
        for junk in ("}", "{{{", "int32", "dhancha", "int32 f(", "agar", ")))", ";;;"):
            with self.assertRaises(CompileErrors):
                parse(junk)

class UrduSyntaxTests(unittest.TestCase):
    """citu surface words map onto fixed internal operator names in the tree."""

    def cond(self, text):
        return parse(in_main(f"agar ({text}) {{ nikal; }}")).items[0].body.stmts[0].cond

    def test_equals_compares_and_meindalo_assigns(self):
        stmt = parse(in_main("int32 x;\nx meindalo 1;")).items[0].body.stmts[0]
        self.assertEqual(stmt.kind, "Assign")
        self.assertEqual(self.cond("x = 1").op, "==")
        self.assertIn("use 'meindalo' to assign", errors(in_main("int32 x;\nx = 1;"))[0])

    def test_nahi_binds_below_comparisons(self):
        c = self.cond("nahi i < 5")
        self.assertEqual((c.kind, c.op, c.operand.op), ("UnOp", "!", "<"))

    def test_ya_is_lowest_then_aur(self):
        c = self.cond("a = 1 ya b = 2 aur c = 3")
        self.assertEqual((c.op, c.right.op), ("||", "&&"))

    def test_c_operators_get_a_citu_hint(self):
        self.assertIn("use '=' to compare", errors(in_main("agar (a == 1) { }"))[0])
        self.assertIn("use 'aur'", errors(in_main("agar (a < 1 && b < 2) { }"))[0])
        self.assertIn("use 'nahi'", errors(in_main("agar (!a) { }"))[0])

    def test_functions_need_kaam(self):
        self.assertIn("must start with 'kaam'", errors("int32 main() { wapis 0; }")[0])

    def test_dhancha_semicolon_is_optional_and_bahar_is_extern(self):
        prog = parse("dhancha P { int32 x; }\ndhancha Q { int32 y; };\nbahar int32 g;")
        self.assertEqual([i.kind for i in prog.items], ["StructDef", "StructDef", "VarDecl"])
        self.assertTrue(prog.items[2].extern)


if __name__ == "__main__":
    unittest.main()