import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from icc.codegen.asm import AsmLine, format_line, parse_line, read_asm, write_asm
from icc.codegen.gen1 import generate
from icc.codegen.gen2 import revise
from icc.optimizer.cpu import GENERIC, CpuProfile
from icc.optimizer.opt1 import optimize as optimize1
from icc.optimizer.opt2 import optimize as optimize2
from icc.codegen.layout import Layout
from icc.lexer.lexer import tokenize_string
from icc.parser.parser import parse_tokens
from icc.semantic.analyzer import analyze
from icc.semantic.types import CType

RUNTIME = os.path.join(ROOT, "lib", "runtime.s")
DEMO = os.path.join(ROOT, "examples", "demo.citu")
HAVE_TOOLCHAIN = (sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")
                  and shutil.which("as") and shutil.which("ld"))


def compile_source(text):
    toks, _ = tokenize_string(text)
    result = analyze(parse_tokens(toks))
    return generate(result.program, result.tables, "test.citu")


def through(lines, level, profile=GENERIC):
    """Run assembly through the later phases: 1 = gen2, 2 = + optimizer 1, 3 = + optimizer 2."""
    if level >= 1:
        lines, _ = revise(lines)
    if level >= 2:
        lines, _ = optimize1(lines)
    if level >= 3:
        lines, _ = optimize2(lines, profile)
    return lines


def run_program(text, level=0, profile=GENERIC):
    """Compile, assemble, link and run. Returns (stdout, exit status)."""
    lines = through(compile_source(text), level, profile)
    with tempfile.TemporaryDirectory() as d:
        s, o1, o2, exe = (os.path.join(d, n) for n in ("p.s", "p.o", "rt.o", "p"))
        write_asm(s, lines)
        for cmd in (["as", "-o", o1, s], ["as", "-o", o2, RUNTIME], ["ld", "-o", exe, o1, o2]):
            subprocess.run(cmd, check=True, capture_output=True)
        r = subprocess.run([exe], capture_output=True, text=True, timeout=10)
        return r.stdout, r.returncode


def main_body(code, decls=""):
    return "kaam int32 main() {\n" + decls + "\n" + code + "\nwapis 0;\n}"


class AsmFormatTests(unittest.TestCase):
    def test_line_roundtrip(self):
        for line in (AsmLine("blank"), AsmLine("comment", "hello"), AsmLine("label", ".L1"),
                     AsmLine("directive", "globl", ("fn_main",)),
                     AsmLine("instr", "mov", ("eax", "dword ptr [rbp - 4]"), "note"),
                     AsmLine("instr", "rep", ("stosq",)), AsmLine("instr", "ret")):
            self.assertEqual(parse_line(format_line(line)), line)

    def test_file_roundtrip_of_a_whole_program(self):
        with open(DEMO) as f:
            lines = compile_source(f.read())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.s")
            write_asm(p, lines)
            self.assertEqual(read_asm(p), lines)


class LayoutTests(unittest.TestCase):
    def test_struct_layout_matches_c(self):
        structs = [
            {"name": "Inner", "fields": [{"name": "a", "type": "int16"}, {"name": "b", "type": "int32"}]},
            {"name": "Outer", "fields": [{"name": "c", "type": "char"},
                                         {"name": "in", "type": "struct Inner"},
                                         {"name": "arr", "type": "int32[2]"}]}]
        lay = Layout(structs)
        self.assertEqual(lay.size(CType("struct Inner")), 8)
        self.assertEqual(lay.field("Outer", "in")[0], 4)
        self.assertEqual(lay.field("Outer", "arr")[0], 12)
        self.assertEqual(lay.size(CType("struct Outer")), 20)
        self.assertEqual(lay.size(CType("struct Outer", 3)), 60)


class StructureTests(unittest.TestCase):
    def test_labels_and_externs(self):
        lines = compile_source("kaam int32 ext(int32 a);\nkaam int32 main() { likho 1; wapis 0; }")
        texts = [(l.kind, l.text, l.args) for l in lines]
        self.assertIn(("label", "fn_main", ()), texts)
        self.assertIn(("directive", "globl", ("fn_main",)), texts)
        self.assertIn(("directive", "extern", ("fn_ext",)), texts)
        self.assertIn(("directive", "extern", ("__icc_print_int",)), texts)

    def test_no_em_dash_in_output(self):
        with open(DEMO) as f:
            lines = compile_source(f.read())
        text = "\n".join(format_line(l) for l in lines)
        self.assertNotIn("\u2014", text)


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTests(unittest.TestCase):
    level = 0
    profile = GENERIC

    def check(self, src, expected, status=0):
        out, code = run_program(src, self.level, self.profile)
        self.assertEqual(out, expected)
        self.assertEqual(code, status)

    def test_demo(self):
        with open(DEMO) as f:
            self.check(f.read(), "-3\n-4\n0\n")

    def test_arithmetic(self):
        self.check(main_body("likho 1 + 2 * 3;\nlikho (10 - 4) / 2;\nlikho -7 / 2;\nlikho -7 % 2;\nlikho 17 % 5;"),
                   "7\n3\n-3\n-1\n2\n")

    def test_exit_status_is_what_main_returns(self):
        self.check("kaam int32 main() { wapis 42; }", "", 42)

    def test_recursion(self):
        src = ("kaam int32 fact(int32 n) { agar (n < 2) { wapis 1; } wapis n * fact(n - 1); }\n"
               "kaam int32 fib(int32 n) { agar (n < 2) { wapis n; } wapis fib(n - 1) + fib(n - 2); }\n"
               + main_body("likho fact(5);\nlikho fib(10);"))
        self.check(src, "120\n55\n")

    def test_while_and_break(self):
        code = ("i meindalo 1; s meindalo 0;\njabtak (i < 11) { s meindalo s + i; i meindalo i + 1; }\nlikho s;\n"
                "i meindalo 0;\njabtak (1) { agar (i = 5) { nikal; } i meindalo i + 1; }\nlikho i;")
        self.check(main_body(code, "int32 i;\nint32 s;"), "55\n5\n")

    def test_else_if_chain(self):
        src = ("kaam int32 grade(int32 x) { agar (x > 89) { wapis 4; } warna agar (x > 79) { wapis 3; }"
               " warna agar (x > 69) { wapis 2; } warna { wapis 0; } }\n"
               + main_body("likho grade(95);\nlikho grade(85);\nlikho grade(75);\nlikho grade(10);"))
        self.check(src, "4\n3\n2\n0\n")

    def test_argument_order(self):
        src = "kaam int32 sub3(int32 a, int32 b, int32 c) { wapis a - b * c; }\n" + main_body("likho sub3(10, 3, 2);")
        self.check(src, "4\n")

    def test_structs_copy_and_arrays_of_structs(self):
        src = "dhancha P { int32 x; int16 y; char c; };\n" + main_body(
            "a.x meindalo 100; a.y meindalo -5; a.c meindalo 'Z';\nb meindalo a;\nb.x meindalo b.x + 1;\n"
            "likho a.x;\nlikho b.x;\nlikho b.y;\nlikho b.c;\n"
            "i meindalo 0;\njabtak (i < 3) { arr[i].x meindalo i * 10; arr[i].y meindalo 2; i meindalo i + 1; }\n"
            "likho arr[2].x + arr[1].x + arr[2].y;",
            "dhancha P a;\ndhancha P b;\ndhancha P arr[3];\nint32 i;")
        self.check(src, "100\n101\n-5\nZ\n32\n")

    def test_nested_struct_with_array_field(self):
        src = ("dhancha Inner { int16 a; int32 b; };\ndhancha Outer { char c; dhancha Inner in; int32 arr[2]; };\n"
               + main_body("o.in.b meindalo 77;\no.arr[1] meindalo 5;\nlikho o.in.b + o.arr[1];", "dhancha Outer o;"))
        self.check(src, "82\n")

    def test_floats(self):
        src = "kaam float half(float x) { wapis x / 2.0; }\n" + main_body(
            "f meindalo 1.5;\nf meindalo f * 2.0 + 0.25;\nlikho f;\nlikho 1.0 / 3.0;\nlikho half(5);\nlikho -f;\n"
            "agar (f > 2.0) { likho 1; } warna { likho 0; }\nagar (f < 2.0) { likho 1; } warna { likho 0; }\n"
            "n meindalo 7.9;\nlikho n;\ng meindalo 2;\nlikho g + 0.5;\nagar (f = 3.25) { likho 1; }",
            "float f;\nfloat g;\nint32 n;")
        self.check(src, "3.250000\n0.333333\n2.500000\n-3.250000\n1\n0\n7\n2.500000\n1\n")

    def test_narrow_types_wrap_and_unsigned_compare(self):
        code = ("h meindalo 32767; h meindalo h + 1; likho h;\nu meindalo 65535; u meindalo u + 1; likho u;\n"
                "c meindalo 'A'; c meindalo c + 1; likho c;\nw meindalo 0; w meindalo w - 1; likho w;\n"
                "a meindalo -1; b meindalo 1; likho a < b;\nlikho 5 > 3;")
        self.check(main_body(code, "int16 h;\nuint16 u;\nchar c;\nuint32 w;\nint32 a;\nuint32 b;"),
                   "-32768\n0\nB\n4294967295\n0\n1\n")

    def test_short_circuit_and_globals(self):
        src = ("int32 hits;\nkaam int32 bump() { hits meindalo hits + 1; wapis 1; }\n"
               + main_body("agar (0 aur bump()) { }\nlikho hits;\nagar (1 ya bump()) { }\nlikho hits;\n"
                           "agar (1 aur bump()) { }\nlikho hits;\nagar (0 ya bump()) { }\nlikho hits;\nlikho nahi hits;"))
        self.check(src, "0\n0\n1\n2\n0\n")

    def test_bubble_sort(self):
        code = ("a[0] meindalo 5; a[1] meindalo 2; a[2] meindalo 9; a[3] meindalo 1; a[4] meindalo 7;\ni meindalo 0;\n"
                "jabtak (i < 4) { j meindalo 0; jabtak (j < 4 - i) { agar (a[j] > a[j + 1]) {"
                " t meindalo a[j]; a[j] meindalo a[j + 1]; a[j + 1] meindalo t; } j meindalo j + 1; } i meindalo i + 1; }\n"
                "i meindalo 0;\njabtak (i < 5) { likho a[i]; i meindalo i + 1; }")
        self.check(main_body(code, "int32 a[5];\nint32 i;\nint32 j;\nint32 t;"), "1\n2\n5\n7\n9\n")

    def test_locals_and_globals_start_zeroed(self):
        src = "int32 g[4];\n" + main_body("likho z;\nlikho q[2];\nlikho g[3];\ng[3] meindalo 9;\nlikho g[3];",
                                           "int32 z;\nint16 q[3];")
        self.check(src, "0\n0\n0\n9\n")

    def test_float_param_from_int_variable(self):
        src = "kaam float half(float x) { wapis x / 2.0; }\n" + main_body("n meindalo 7;\nlikho half(n);", "int32 n;")
        self.check(src, "3.500000\n")


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTestsAfterGen2(RunTests):
    """Every program above must behave identically after code generation 2."""
    level = 1


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTestsAfterOptimizer1(RunTests):
    """... and after optimizer 1."""
    level = 2


INTEL_LIKE = CpuProfile("test cpu", vendor="GenuineIntel", break_cvt_dependency=True, align_loops=5)
NO_TRICKS = CpuProfile("plain cpu", zero_idiom=False, fast_lea=False, align_loops=0, align_functions=0,
                       callee_saved=(), scratch_gpr=(), scratch_xmm=())


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTestsAfterOptimizer2(RunTests):
    """... and after optimizer 2 with a generic CPU."""
    level = 3


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTestsAfterOptimizer2Intel(RunTests):
    """... and with a profile that switches different tricks on."""
    level = 3
    profile = INTEL_LIKE


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class RunTestsAfterOptimizer2NoTricks(RunTests):
    """... and with every machine specific trick switched off."""
    level = 3
    profile = NO_TRICKS


if __name__ == "__main__":
    unittest.main()