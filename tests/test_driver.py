import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asmtools import HAVE_TOOLCHAIN, ROOT

BIN = os.path.join(ROOT, "bin", "icc")

LIB = "kaam int32 add(int32 a, int32 b) { wapis a + b; }\nkaam int32 twice(int32 x) { wapis add(x, x); }\n"
MAIN = ("kaam int32 add(int32 a, int32 b);\nkaam int32 twice(int32 x);\n"
        "kaam int32 main() {\n likho add(2, 3);\n likho twice(21);\n wapis 7;\n}\n")


class DriverCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return name

    def icc(self, *args):
        r = subprocess.run([sys.executable, BIN, *args], cwd=self.dir, capture_output=True, text=True, timeout=60)
        return r

    def read(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return f.read()

    def exists(self, name):
        return os.path.exists(os.path.join(self.dir, name))

    def run_exe(self, name):
        r = subprocess.run([os.path.join(self.dir, name)], capture_output=True, text=True, timeout=10)
        return r.stdout, r.returncode


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class BuildTests(DriverCase):
    def test_two_files_compiled_separately_then_linked(self):
        self.write("lib.citu", LIB)
        self.write("main.citu", MAIN)
        r = self.icc("main.citu", "lib.citu", "-o", "prog")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.run_exe("prog"), ("5\n42\n", 7))
        for f in ("main.tokens.json", "main.ast.json", "main.sema.json", "main.gen1.s", "main.gen2.s",
                  "main.opt1.s", "main.opt2.s", "lib.opt2.s", "main.o", "lib.o", "runtime.o"):
            self.assertTrue(self.exists(os.path.join("build", f)), f)

    def test_default_output_is_a_out_and_quiet_like_gcc(self):
        self.write("main.citu", "kaam int32 main() { likho 1; wapis 0; }")
        r = self.icc("main.citu")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.run_exe("a.out"), ("1\n", 0))

    def test_compile_to_objects_then_link_them_later(self):
        self.write("lib.citu", LIB)
        self.write("main.citu", MAIN)
        self.assertEqual(self.icc("-c", "main.citu", "lib.citu").returncode, 0)
        self.assertTrue(self.exists("main.o") and self.exists("lib.o"))
        self.assertEqual(self.icc("main.o", "lib.o", "-o", "prog").returncode, 0)
        self.assertEqual(self.run_exe("prog"), ("5\n42\n", 7))

    def test_stop_at_assembly_and_assemble_it_later(self):
        self.write("main.citu", "kaam int32 main() { likho 4 + 5; wapis 0; }")
        self.assertEqual(self.icc("-S", "main.citu").returncode, 0)
        self.assertIn("fn_main:", self.read("main.s"))
        self.assertEqual(self.icc("main.s", "-o", "prog").returncode, 0)
        self.assertEqual(self.run_exe("prog"), ("9\n", 0))

    def test_optimization_levels_change_the_code_but_not_the_behaviour(self):
        self.write("main.citu", "kaam int32 main() {\n int32 i;\n int32 s;\n i meindalo 0;\n s meindalo 0;\n"
                                " jabtak (i < 10) { s meindalo s + i * 2; i meindalo i + 1; }\n likho s;\n wapis 0;\n}\n")
        sizes = {}
        for level in range(4):
            r = self.icc(f"-O{level}", "-S", "--cpu", "generic", "main.citu", "-o", f"o{level}.s")
            self.assertEqual(r.returncode, 0, r.stderr)
            text = self.read(f"o{level}.s")
            sizes[level] = sum(1 for l in text.splitlines() if l.startswith("    ") and not l.strip().startswith(("#", ".")))
            self.assertEqual(self.icc(f"o{level}.s", "-o", f"p{level}").returncode, 0)
            self.assertEqual(self.run_exe(f"p{level}"), ("90\n", 0))
        self.assertGreater(sizes[0], sizes[1])
        self.assertGreaterEqual(sizes[1], sizes[2])
        self.assertIn("optimizer 2", self.read("o3.s"))
        self.assertNotIn("optimizer", self.read("o0.s"))

    def test_run_returns_the_programs_exit_status(self):
        self.write("main.citu", "kaam int32 main() { likho 3; wapis 9; }")
        r = self.icc("main.citu", "--run")
        self.assertEqual((r.returncode, r.stdout), (9, "3\n"))

    def test_clean_removes_the_files_between_phases(self):
        self.write("main.citu", "kaam int32 main() { wapis 0; }")
        self.assertEqual(self.icc("main.citu", "--clean", "-o", "prog").returncode, 0)
        self.assertTrue(self.exists("prog"))
        self.assertFalse(self.exists("build"))

    def test_custom_build_directory(self):
        self.write("main.citu", "kaam int32 main() { wapis 0; }")
        self.assertEqual(self.icc("main.citu", "-B", "work/tmp", "-o", "prog").returncode, 0)
        self.assertTrue(self.exists("work/tmp/main.opt2.s"))

    def test_same_file_name_in_two_directories(self):
        self.write("a/util.citu", "kaam int32 add(int32 a, int32 b) { wapis a + b; }")
        self.write("b/util.citu", "kaam int32 add(int32 a, int32 b);\nkaam int32 main() { likho add(40, 2); wapis 0; }")
        r = self.icc("b/util.citu", "a/util.citu", "-o", "prog")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_exe("prog"), ("42\n", 0))
        self.assertTrue(self.exists("build/util.o") and self.exists("build/util_2.o"))

    def test_bahar_global_shared_between_files(self):
        self.write("lib.citu", "int32 calls;\nkaam khali bump() { calls meindalo calls + 1; }\n")
        self.write("main.citu", "bahar int32 calls;\nkaam khali bump();\n"
                                "kaam int32 main() {\n bump();\n bump();\n likho(calls);\n wapis 0;\n}\n")
        r = self.icc("main.citu", "lib.citu", "-o", "prog")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.run_exe("prog"), ("2\n", 0))

    def test_original_example_programs(self):
        ex = os.path.join(ROOT, "examples")
        cases = (("01_basics.citu",), ("02_structs.citu",), ("03_main.citu", "03_lib.citu"))
        expected = ("285 5 5 7 4 5 8 -6 4000000000 7.250000 B", "40 255 103", "120 6 10 -1 0 1 11 5")
        for files, want in zip(cases, expected):
            r = self.icc(*[os.path.join(ex, f) for f in files], "-o", "prog")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.run_exe("prog")[0].split(), want.split())

    def test_phases_still_work_one_by_one(self):
        self.write("main.citu", "kaam int32 main() { wapis 0; }")
        r = self.icc("lex", "main.citu")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(self.exists("main.tokens.json"))


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class ErrorTests(DriverCase):
    def fails(self, *args, text=None):
        r = self.icc(*args)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        if text:
            self.assertIn(text, r.stderr)
        return r

    def test_function_declared_but_defined_nowhere(self):
        self.write("main.citu", MAIN)
        self.fails("main.citu", "-o", "prog", text="undefined function 'add' (declared in main.citu")
        self.assertFalse(self.exists("prog"))

    def test_bahar_global_defined_nowhere(self):
        self.write("main.citu", "bahar int32 missing;\nkaam int32 main() { likho(missing); wapis 0; }")
        self.fails("main.citu", "-o", "prog", text="undefined global variable 'missing' (declared in main.citu")

    def test_function_defined_in_two_files(self):
        self.write("a.citu", LIB)
        self.write("b.citu", LIB + "kaam int32 main() { wapis 0; }")
        self.fails("a.citu", "b.citu", text="function 'add' is defined in more than one file: a.citu, b.citu")

    def test_global_variable_defined_in_two_files(self):
        self.write("a.citu", "int32 total;\nkaam int32 f() { wapis 1; }")
        self.write("b.citu", "int32 total;\nkaam int32 main() { wapis 0; }")
        self.fails("a.citu", "b.citu", text="global variable 'total' is defined in more than one file")

    def test_no_main(self):
        self.write("lib.citu", LIB)
        self.fails("lib.citu", text="no function 'main'")
        self.assertEqual(self.icc("-c", "lib.citu").returncode, 0)            # fine as an object

    def test_errors_in_a_source_file_are_reported_with_position(self):
        self.write("bad.citu", "kaam int32 main() {\n x meindalo 1;\n wapis 0;\n}\n")
        r = self.fails("bad.citu", text="bad.citu:2:")
        self.assertIn("undeclared variable 'x'", r.stderr)
        self.assertIn("failed in the sema phase", r.stderr)

    def test_one_bad_file_stops_the_build_before_linking(self):
        self.write("main.citu", "kaam int32 main() { wapis 0; }")
        self.write("bad.citu", "kaam int32 f( {")
        self.fails("main.citu", "bad.citu", "-o", "prog")
        self.assertFalse(self.exists("prog"))

    def test_usage_errors(self):
        self.write("a.citu", "kaam int32 main() { wapis 0; }")
        self.write("b.citu", "kaam int32 g() { wapis 0; }")
        self.fails(text="no input files")
        self.fails("a.citu", "b.citu", "-c", "-o", "x.o", text="-o cannot be used")
        self.fails("-c", "-S", "a.citu", text="cannot be used together")
        self.fails("--run", "-c", "a.citu", text="--run needs")
        self.fails("nothere.citu", text="no such file")
        self.write("notes.txt", "hi")
        self.fails("notes.txt", text="unrecognized file type")


if __name__ == "__main__":
    unittest.main()