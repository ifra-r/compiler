import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from icc.errors import CompileErrors
from icc.lexer.lexer import tokenize_string
from icc.parser.parser import parse_tokens
from icc.semantic.analyzer import analyze
from icc.semantic.sema_io import read_sema, write_sema

DEMO = os.path.join(os.path.dirname(__file__), "..", "examples", "demo.citu")


def run(text):
    toks, _ = tokenize_string(text)
    return analyze(parse_tokens(toks))


def errors(text):
    try:
        run(text)
    except CompileErrors as e:
        return [d.message for d in e.diagnostics if d.severity == "error"]
    raise AssertionError("expected semantic errors")


def warnings(text):
    return [d.message for d in run(text).warnings]


def body(code, decls=""):
    return "kaam int32 main() {\n" + decls + "\n" + code + "\nwapis 0;\n}"


def first_stmt(result):
    return result.program.items[-1].body.stmts[0]


class SemanticTests(unittest.TestCase):
    def assertHas(self, msgs, fragment):
        self.assertTrue(any(fragment in m for m in msgs), msgs)

    def test_demo_is_clean_and_annotated(self):
        with open(DEMO) as f:
            result = run(f.read())
        self.assertEqual(result.warnings, [])
        names = {s["name"]: s for s in result.tables["symbols"]}
        self.assertEqual(names["total"]["type"], "int32")
        self.assertTrue(names["square"]["defined"])
        self.assertEqual(result.tables["structs"][0]["name"], "Point")
        self.assertEqual(first_stmt(result).kind, "Assign")
        self.assertEqual(first_stmt(result).value.etype, "int32")

    # names and scopes
    def test_undeclared_and_redeclared(self):
        self.assertHas(errors(body("x meindalo 1;")), "undeclared variable 'x'")
        self.assertHas(errors(body("", "int32 a;\nint32 a;")), "redeclaration of 'a'")

    def test_shadowing_is_allowed_but_param_clash_is_not(self):
        run("int32 g;\nkaam int32 main() { int32 g;\n g meindalo 1; agar (g) { int32 g;\n g meindalo 2; } wapis 0; }")
        self.assertHas(errors("kaam int32 f(int32 a) { int32 a; wapis a; }"), "redeclaration of 'a'")

    def test_errors_do_not_cascade(self):
        msgs = errors(body("x meindalo y + 1;"))
        self.assertEqual(len(msgs), 2)

    # types and conversions
    def test_widening_inserts_cast_without_warning(self):
        r = run(body("f meindalo i;", "float f;\nint32 i;"))
        self.assertEqual(r.warnings, [])
        self.assertEqual(first_stmt(r).value.kind, "Cast")

    def test_narrowing_warns(self):
        self.assertHas(warnings(body("i meindalo f;", "float f;\nint32 i;")), "may lose information")
        self.assertHas(warnings(body("h meindalo i;", "int16 h;\nint32 i;")), "may lose information")

    def test_fitting_literal_is_silent_and_retyped(self):
        r = run(body("h meindalo 5;", "int16 h;"))
        self.assertEqual(r.warnings, [])
        v = first_stmt(r).value
        self.assertEqual((v.kind, v.etype), ("IntLit", "int16"))

    def test_oversized_literal_warns(self):
        self.assertHas(warnings(body("h meindalo 70000;", "int16 h;")), "does not fit")

    def test_literal_adopts_other_operand_type(self):
        r = run(body("c meindalo c + 1;", "char c;"))
        self.assertEqual(r.warnings, [])
        self.assertEqual(first_stmt(r).value.etype, "char")

    def test_mixed_arithmetic_result_types(self):
        r = run(body("x meindalo a + b;", "int16 a;\nint32 b;\nint32 x;"))
        self.assertEqual(first_stmt(r).value.etype, "int32")
        r = run(body("x meindalo a + b;", "int32 a;\nuint32 b;\nuint32 x;"))
        self.assertEqual(first_stmt(r).value.etype, "uint32")

    def test_comparison_is_int32(self):
        r = run(body("x meindalo a < b;", "float a;\nfloat b;\nint32 x;"))
        self.assertEqual(first_stmt(r).value.etype, "int32")

    def test_modulo_needs_integers_and_division_by_zero(self):
        self.assertHas(errors(body("f meindalo f % 2;", "float f;")), "integer operands")
        self.assertHas(errors(body("i meindalo i / 0;", "int32 i;")), "division by zero")

    # structs and arrays
    def test_struct_rules(self):
        s = "dhancha P { int32 x; };\n"
        self.assertHas(errors("dhancha A { dhancha A a; };"), "cannot contain itself")
        self.assertHas(errors("dhancha A { dhancha B b; };"), "unknown dhancha 'B'")
        self.assertHas(errors(s + body("p.z meindalo 1;", "dhancha P p;")), "no field 'z'")
        self.assertHas(errors(s + body("i meindalo p;", "dhancha P p;\nint32 i;")), "cannot convert")
        self.assertHas(errors(s + "kaam int32 f(dhancha P p) { wapis 0; }"), "passed by value")
        run(s + body("p meindalo q;", "dhancha P p;\ndhancha P q;"))

    def test_array_rules(self):
        self.assertHas(errors(body("i meindalo a;", "int32 a[3];\nint32 i;")), "must be used with an index")
        self.assertHas(errors(body("a[3] meindalo 1;", "int32 a[3];")), "out of bounds")
        self.assertHas(errors(body("a[f] meindalo 1;", "int32 a[3];\nfloat f;")), "must be an integer")
        self.assertHas(errors(body("i[0] meindalo 1;", "int32 i;")), "cannot index")
        run("dhancha P { int32 v[2]; };\n" + body("p.v[1] meindalo 1;", "dhancha P p;"))

    # functions
    def test_call_checks(self):
        f = "kaam int32 f(int32 a) { wapis a; }\n"
        self.assertHas(errors(body("g(1);")), "undeclared function 'g'")
        self.assertHas(errors(f + body("f(1, 2);")), "takes 1 argument")
        self.assertHas(errors(f + body("f meindalo 1;")), "used as a value")
        self.assertHas(errors(body("i(1);", "int32 i;")), "not a function")

    def test_void_function_rules(self):
        v = "kaam khali p() { wapis; }\n"
        self.assertHas(errors(v + body("i meindalo p();", "int32 i;")), "khali")
        self.assertHas(errors("kaam khali p() { wapis 1; }"), "cannot return a value")
        self.assertHas(errors("kaam int32 f() { wapis; }"), "must return a value")
        run(v + body("p();"))

    def test_prototype_then_definition(self):
        run("kaam int32 f(int32 a);\nkaam int32 f(int32 a) { wapis a; }\n" + body("f(1);"))
        self.assertHas(errors("kaam int32 f(int32 a);\nkaam int32 f(char a) { wapis 0; }"), "conflicting types")
        self.assertHas(errors("kaam int32 f() { wapis 0; }\nkaam int32 f() { wapis 1; }"), "redefinition")

    def test_defined_flag_tells_the_linker_what_is_external(self):
        syms = run("kaam int32 ext(int32 a);\nkaam int32 mine() { wapis 0; }").tables["symbols"]
        self.assertEqual({s["name"]: s["defined"] for s in syms}, {"ext": False, "mine": True})

    def test_main_signature(self):
        self.assertHas(errors("kaam khali main() { }"), "main must be")

    def test_missing_return_warning(self):
        self.assertHas(warnings("kaam int32 f(int32 a) { agar (a) { wapis 1; } }"), "end of non-khali")
        self.assertEqual(warnings("kaam int32 f(int32 a) { agar (a) { wapis 1; } warna { wapis 2; } }"), [])

    # statements
    def test_break_outside_loop(self):
        self.assertHas(errors(body("nikal;")), "outside of a jabtak loop")
        run(body("jabtak (1) { agar (1) { nikal; } }"))

    def test_conditions_and_likho_need_numbers(self):
        s = "dhancha P { int32 x; };\n"
        self.assertHas(errors(s + body("agar (p) { }", "dhancha P p;")), "must be a number")
        self.assertHas(errors(s + body("likho p;", "dhancha P p;")), "likho needs")

    # file format
    def test_sema_file_roundtrip(self):
        with open(DEMO) as f:
            r = run(f.read())
        expect = r.program.to_dict()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            write_sema(p, r.program, r.tables, "demo.citu", "demo.ast.json")
            prog, tables, src = read_sema(p)
        self.assertEqual(prog.to_dict(), expect)
        self.assertEqual(tables, r.tables)
        self.assertEqual(src, "demo.citu")


if __name__ == "__main__":
    unittest.main()