"""Differential fuzzing: random programs must print the same thing at every pipeline stage."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asmtools import HAVE_TOOLCHAIN, compile_source, run_lines

from icc.codegen.gen2 import revise
from icc.errors import CompileErrors
from icc.optimizer.cpu import GENERIC, CpuProfile
from icc.optimizer.opt1 import optimize as optimize1
from icc.optimizer.opt2 import optimize as optimize2

INTEL_LIKE = CpuProfile("fuzz cpu", vendor="GenuineIntel", break_cvt_dependency=True)
HELPERS = """\
int32 gl;
int32 gm;
kaam int32 mix(int32 x, int32 y) {
    int32 t;
    t meindalo x * 3 - y;
    agar (t > 100) { t meindalo t - 100; }
    wapis t + 1;
}
kaam int32 acc(int32 n) {
    int32 i;
    int32 s;
    i meindalo 0;
    s meindalo 0;
    jabtak (i < n) { s meindalo s + i * 2; i meindalo i + 1; }
    wapis s;
}
kaam int32 rec(int32 n) {
    agar (n < 2) { wapis 1; }
    wapis n + rec(n - 1);
}
"""
DECLS = ("int32 a;\nint32 b;\nint32 c;\nint32 d;\nint16 h;\nchar ch;\nuint32 u;\nfloat f;\n"
         "int32 i0;\nint32 i1;\nint32 arr[4];\n")


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.depth = 0

    def pick(self, seq):
        return self.r.choice(seq)

    def leaf(self):
        k = self.r.random()
        if k < 0.30:
            return str(self.pick([0, 1, 2, 3, 5, 7, 10, 16, 33, 100, 255, 1000, 65536, 100000]))
        if k < 0.75:
            return self.pick(["a", "b", "c", "d", "h", "ch", "gl", "gm", "i0", "i1"])
        if k < 0.85:
            return f"arr[{self.r.randrange(4)}]"
        if k < 0.9 and self.depth > 0:
            return f"arr[i{self.r.randrange(self.depth)}]"
        if k < 0.95:
            return f"mix({self.pick(['a', 'b', '3', 'gl'])}, {self.pick(['c', '7', 'i0'])})"
        return f"rec({self.r.randrange(1, 7)})"

    def expr(self, d=0):
        if d >= 3 or self.r.random() < 0.3:
            return self.leaf()
        k = self.r.random()
        l = self.expr(d + 1)
        if k < 0.45:
            return f"({l} {self.pick(['+', '-', '*'])} {self.expr(d + 1)})"
        if k < 0.6:
            return f"({l} {self.pick(['/', '%'])} {self.pick([2, 3, 4, 5, 7, 8, 16, 1000])})"
        if k < 0.65:
            return f"({l} / -{self.pick([2, 4, 5])})"
        if k < 0.8:
            return f"({l} {self.pick(['<', '>', '<=', '>=', '=', '!='])} {self.expr(d + 1)})"
        if k < 0.9:
            return f"({l} {self.pick(['aur', 'ya'])} {self.expr(d + 1)})"
        return f"({self.pick(['-', 'nahi '])}{l})"

    def uexpr(self):
        return f"(u {self.pick(['+', '-', '*', '/', '%'])} {self.pick([1, 3, 4, 8, 16, 100])})" \
            if self.r.random() < 0.7 else f"(u + {self.expr(2)})"

    def fexpr(self):
        k = self.r.random()
        if k < 0.3:
            return f"(f * {self.pick(['1.5', '2.0', '0.5', '3.0'])})"
        if k < 0.5:
            return f"(f + {self.pick(['0.25', '1.0', '2.5'])})"
        if k < 0.7:
            return f"(f / {self.pick(['2.0', '4.0', '0.5', '3.0', '8.0'])})"
        if k < 0.85:
            return f"(f - {self.expr(2)})"
        return f"{self.pick(['a', 'b', 'i0'])} + 0.5"

    def stmt(self, depth=0):
        k = self.r.random()
        if k < 0.30:
            return f"{self.pick(['a', 'b', 'c', 'd', 'gl', 'gm'])} meindalo {self.expr()};"
        if k < 0.38:
            return f"{self.pick(['h', 'ch'])} meindalo {self.expr()};"
        if k < 0.46:
            return f"u meindalo {self.uexpr()};"
        if k < 0.53:
            return f"f meindalo {self.fexpr()};"
        if k < 0.60:
            return f"arr[{self.r.randrange(4)}] meindalo {self.expr()};"
        if k < 0.80:
            return f"likho {self.pick(['a', 'b', 'c', 'd', 'h', 'ch', 'u', 'f', 'gl', 'gm', 'arr[1]'])};"
        if k < 0.84:
            return f"likho {self.expr()};"
        if k < 0.88:
            return f"a meindalo acc({self.r.randrange(0, 7)});"
        if k < 0.94 and depth < 2:
            then = self.block(depth + 1, 3)
            if self.r.random() < 0.5:
                return f"agar ({self.expr()}) {{\n{then}\n}} warna {{\n{self.block(depth + 1, 3)}\n}}"
            return f"agar ({self.expr()}) {{\n{then}\n}}"
        if depth < 2:
            ctr = f"i{depth}"
            self.depth = depth + 1
            body = self.block(depth + 1, 4)
            self.depth = depth
            return (f"{ctr} meindalo 0;\njabtak ({ctr} < {self.r.randrange(1, 5)}) {{\n{body}\n{ctr} meindalo {ctr} + 1;\n}}")
        return f"likho {self.expr(2)};"

    def block(self, depth, n):
        return "\n".join(self.stmt(depth) for _ in range(self.r.randrange(1, n + 1)))

    def program(self):
        init = ("a meindalo 3;\nb meindalo -7;\nc meindalo 100;\nd meindalo 0;\nh meindalo 5;\n"
                "ch meindalo 'k';\nu meindalo 40;\nf meindalo 1.5;\n")
        body = self.block(0, 12)
        tail = "likho a;\nlikho b;\nlikho c;\nlikho d;\nlikho h;\nlikho u;\nlikho f;\nlikho gl;\nlikho arr[0];\n"
        return HELPERS + "kaam int32 main() {\n" + DECLS + init + body + "\n" + tail + "wapis 0;\n}\n"


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class FuzzTests(unittest.TestCase):
    def check(self, seed):
        src = Gen(seed).program()
        try:
            g1 = compile_source(src)
        except CompileErrors as e:
            self.fail(f"seed {seed}: generator produced an invalid program: {e.diagnostics[0].message}\n{src}")
        g2 = revise(g1)[0]
        o1 = optimize1(g2)[0]
        results = {"gen1": run_lines(g1), "gen2": run_lines(g2), "opt1": run_lines(o1),
                   "opt2": run_lines(optimize2(o1, GENERIC)[0]),
                   "opt2-intel": run_lines(optimize2(o1, INTEL_LIKE)[0])}
        base = results["gen1"]
        for stage, got in results.items():
            self.assertEqual(got, base, f"seed {seed}: {stage} differs from gen1\n{src}")

    def test_random_programs(self):
        for seed in range(int(os.environ.get("ICC_FUZZ_RUNS", "60"))):
            with self.subTest(seed=seed):
                self.check(seed)


if __name__ == "__main__":
    unittest.main()