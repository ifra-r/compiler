import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asmtools import HAVE_TOOLCHAIN, body_of, code, compile_source, func, run_lines

from icc.codegen.asm import format_line
from icc.codegen.gen2 import revise
from icc.optimizer.cpu import GENERIC, CpuProfile, detect
from icc.optimizer.opt1 import optimize as optimize1
from icc.optimizer.opt2 import optimize

FAST = CpuProfile("test", vendor="GenuineIntel", break_cvt_dependency=True)


def opt(body, profile=GENERIC):
    return body_of(optimize(func(body), profile)[0])


def main_body(code_, decls=""):
    return "kaam int32 main() {\n" + decls + "\n" + code_ + "\nwapis 0;\n}"


def pipeline(src, profile=GENERIC):
    o1 = optimize1(revise(compile_source(src))[0])[0]
    return o1, optimize(o1, profile)[0]


class InstructionSelectionTests(unittest.TestCase):
    def test_zero_idiom_only_when_flags_are_dead(self):
        self.assertEqual(opt("    mov eax, 0"), ["xor eax, eax"])
        out = opt("    cmp eax, ecx\n    mov edx, 0\n    jl .L1\n.L1:")
        self.assertIn("mov edx, 0", out)
        self.assertEqual(opt("    mov eax, 0", CpuProfile("x", zero_idiom=False)), ["mov eax, 0"])

    def test_cmp_with_zero_becomes_test(self):
        self.assertIn("test ebx, ebx", opt("    cmp ebx, 0\n    jl .L1\n.L1:"))

    def test_multiply_by_constants(self):
        self.assertEqual(opt("    imul eax, eax, 8"), ["shl eax, 3"])
        self.assertEqual(opt("    imul eax, eax, 5"), ["lea eax, [rax + rax*4]"])
        self.assertEqual(opt("    imul eax, eax, 5", CpuProfile("x", fast_lea=False)), ["imul eax, eax, 5"])
        self.assertEqual(opt("    imul eax, eax, 7"), ["imul eax, eax, 7"])

    def test_signed_division_by_power_of_two(self):
        out = opt("    mov ecx, 8\n    cdq\n    idiv ecx")
        self.assertEqual(out, ["cdq", "and edx, 7", "add eax, edx", "sar eax, 3"])

    def test_signed_division_is_left_alone_when_the_remainder_is_needed(self):
        out = opt("    mov ecx, 8\n    cdq\n    idiv ecx\n    mov eax, edx")
        self.assertIn("idiv ecx", out)

    def test_unsigned_division_by_power_of_two(self):
        out = opt("    mov ecx, 16\n    xor edx, edx\n    div ecx")
        self.assertEqual(out, ["mov edx, eax", "and edx, 15", "shr eax, 4"])

    def test_float_division_by_a_power_of_two_becomes_a_multiplication(self):
        out = opt("    mov eax, 0x40800000\n    movd xmm1, eax\n    divss xmm0, xmm1")
        self.assertIn("mulss xmm0, xmm1", out)
        self.assertNotIn("divss xmm0, xmm1", out)
        self.assertIn("mov eax, 1048576000", out)               # 0.25 as float bits
        keep = opt("    mov eax, 0x40400000\n    movd xmm1, eax\n    divss xmm0, xmm1")   # 3.0 is not a power of two
        self.assertIn("divss xmm0, xmm1", keep)

    def test_dependency_breaking_depends_on_the_profile(self):
        body = "    cvtsi2ss xmm0, eax"
        self.assertEqual(opt(body, FAST), ["xorps xmm0, xmm0", "cvtsi2ss xmm0, eax"])
        self.assertEqual(opt(body), ["cvtsi2ss xmm0, eax"])


class SpillAndFuseTests(unittest.TestCase):
    def test_push_pop_becomes_register_moves(self):
        out = opt("    mov eax, dword ptr [rbp + 16]\n    push rax\n    mov eax, 2\n    pop rcx\n    add eax, ecx")
        self.assertEqual(out[1:2], ["mov r8, rax"])
        self.assertIn("mov rcx, r8", out)
        self.assertNotIn("push rax", out)

    def test_no_spill_to_register_across_a_call(self):
        out = opt("    push rax\n    call fn_g\n    pop rcx")
        self.assertIn("push rax", out)

    def test_nested_spills_get_different_registers(self):
        out = opt("    push rax\n    mov eax, 1\n    push rax\n    mov eax, 2\n    pop rcx\n    pop rdx")
        self.assertIn("mov r8, rax", out)
        self.assertIn("mov r9, rax", out)

    def test_float_spill_uses_an_xmm_register(self):
        out = opt("    sub rsp, 8\n    movss dword ptr [rsp], xmm0\n    mov eax, 5\n    movd xmm1, eax\n"
                  "    movss xmm0, dword ptr [rsp]\n    add rsp, 8\n    addss xmm0, xmm1")
        self.assertIn("movaps xmm2, xmm0", out)
        self.assertNotIn("sub rsp, 8", out)

    def test_register_operations_are_fused(self):
        out = opt("    mov eax, ebx\n    add eax, 1\n    mov ebx, eax\n    mov eax, 7")
        self.assertEqual(out, ["add ebx, 1", "mov eax, 7"])
        self.assertEqual(opt("    mov eax, ebx\n    cmp eax, 5\n    jl .L1\n.L1:\n    mov eax, 7")[0], "cmp ebx, 5")
        # eax is the return value register, so a value still needed there must not be fused away
        self.assertEqual(opt("    mov eax, ebx\n    add eax, 1\n    mov ebx, eax"),
                         ["mov eax, ebx", "add eax, 1", "mov ebx, eax"])


class PromotionTests(unittest.TestCase):
    LOOP = main_body("i meindalo 0;\ns meindalo 0;\njabtak (i < 10) { s meindalo s + i; i meindalo i + 1; }\nlikho s;", "int32 i;\nint32 s;")

    def test_loop_variables_move_into_callee_saved_registers(self):
        _, o2 = pipeline(self.LOOP)
        text = code(o2)
        self.assertTrue(any("ebx" in t for t in text))
        self.assertTrue(any(t.startswith("mov qword ptr [rbp - 8], rbx") for t in text))
        self.assertTrue(any(t.startswith("mov rbx, qword ptr [rbp - 8]") for t in text))
        self.assertIn("add ebx, 1", text)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o2), ("45\n", 0))

    def test_cold_variables_stay_in_memory(self):
        _, o2 = pipeline(main_body("a meindalo 1;\nb meindalo a + 2;\nlikho b;", "int32 a;\nint32 b;"))
        self.assertFalse(any("rbx" in t for t in code(o2)))

    def test_no_registers_available_means_no_promotion(self):
        _, o2 = pipeline(self.LOOP, CpuProfile("x", callee_saved=()))
        self.assertFalse(any("ebx" in t for t in code(o2)))

    def test_parameters_are_promoted_and_registers_survive_calls(self):
        src = ("kaam int32 g(int32 n) {\n int32 i;\n int32 s;\n i meindalo 0;\n s meindalo 0;\n"
               " jabtak (i < n) { s meindalo s + i * 2; i meindalo i + 1; }\n"
               " agar (n > 0) { s meindalo s + g(n - 1); }\n wapis s;\n}\n" + main_body("likho g(6);\nlikho g(0);"))
        o1, o2 = pipeline(src)
        loads = [t for t in code(o2) if t.startswith("mov") and t.endswith("dword ptr [rbp + 16]")]
        self.assertTrue(loads and loads[0].split()[1].rstrip(",") in ("ebx", "r12d", "r13d", "r14d", "r15d"), loads)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o2), run_lines(o1))
            self.assertEqual(run_lines(o2)[0], "70\n0\n")

    def test_frame_with_arrays_and_structs_is_shifted_consistently(self):
        src = ("dhancha P { int32 x; int32 y; };\n" + main_body(
            "i meindalo 0;\njabtak (i < 5) { arr[i] meindalo i * i; p.x meindalo p.x + arr[i]; i meindalo i + 1; }\nlikho p.x;\nlikho arr[4];",
            "int32 i;\nint32 arr[5];\ndhancha P p;"))
        o1, o2 = pipeline(src)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o2), ("30\n16\n", 0))


class AlignmentTests(unittest.TestCase):
    def test_functions_and_loop_heads_are_aligned(self):
        src = main_body("i meindalo 0;\njabtak (i < 3) { i meindalo i + 1; }\nlikho i;", "int32 i;")
        _, o2 = pipeline(src)
        text = [format_line(l).strip() for l in o2]
        self.assertIn(".p2align 4", text)
        self.assertIn(".p2align 4, , 10", text)
        _, plain = pipeline(src, CpuProfile("x", align_functions=0, align_loops=0))
        self.assertFalse(any(".p2align" in format_line(l) for l in plain))


class ProfileTests(unittest.TestCase):
    def test_detection_reads_cpuinfo(self):
        import tempfile
        text = "processor : 0\nvendor_id : GenuineIntel\nmodel name : Test Core i7\nflags : fpu sse4_2 avx2\n\nprocessor : 1\n"
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write(text)
        p = detect(f.name)
        os.unlink(f.name)
        self.assertEqual((p.name, p.vendor, p.fast_lea, p.break_cvt_dependency), ("Test Core i7", "GenuineIntel", True, True))

    def test_old_or_unknown_cpus_get_conservative_settings(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("vendor_id : GenuineIntel\nmodel name : Old Atom\nflags : fpu sse2\n")
        p = detect(f.name)
        os.unlink(f.name)
        self.assertFalse(p.fast_lea)
        self.assertFalse(p.break_cvt_dependency)

    def test_missing_cpuinfo_falls_back_to_generic(self):
        self.assertEqual(detect("/nonexistent/cpuinfo"), GENERIC)


@unittest.skipUnless(HAVE_TOOLCHAIN, "needs Linux x86-64 with as and ld")
class ArithmeticEquivalenceTests(unittest.TestCase):
    """Strength reduced arithmetic must agree with the plain version for awkward values."""

    def same(self, src):
        o1, o2 = pipeline(src, FAST)
        self.assertEqual(run_lines(o2), run_lines(o1))
        return run_lines(o2)

    def test_signed_division_and_multiplication_by_constants(self):
        body = "".join(f"x meindalo {v};\nlikho x / 4;\nlikho x / 8;\nlikho x * 8;\nlikho x * 3;\nlikho x * 5;\nlikho x * 9;\n"
                        f"likho x % 4;\n" for v in (0, 1, 7, -1, -7, -8, 100, -100, 2147483647, -2147483647))
        out, code_ = self.same(main_body(body, "int32 x;"))
        self.assertEqual(code_, 0)
        self.assertEqual(out.split("\n")[:3], ["0", "0", "0"])

    def test_unsigned_division_by_constants(self):
        body = "".join(f"u meindalo {v};\nlikho u / 4;\nlikho u / 16;\nlikho u % 8;\nlikho u * 4;\n" for v in (0, 5, 4294967295, 2147483648))
        self.same(main_body(body, "uint32 u;"))

    def test_small_types_still_wrap(self):
        body = "h meindalo 20000;\nh meindalo h * 3;\nlikho h;\nc meindalo 100;\nc meindalo c * 2;\nlikho c;\nw meindalo 40000;\nw meindalo w * 2;\nlikho w;"
        self.same(main_body(body, "int16 h;\nchar c;\nuint16 w;"))

    def test_float_division_and_conversions(self):
        body = ("f meindalo 10.0;\nlikho f / 4.0;\nlikho f / 0.5;\nlikho f / 3.0;\ni meindalo 7;\nf meindalo i;\nlikho f / 2.0;\n"
                "i meindalo f;\nlikho i;\nf meindalo -9.0;\nlikho f / 8.0;")
        out, _ = self.same(main_body(body, "float f;\nint32 i;"))
        self.assertTrue(out.startswith("2.500000\n20.000000\n3.333333\n3.500000\n"))


if __name__ == "__main__":
    unittest.main()