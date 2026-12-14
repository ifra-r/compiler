import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from asmtools import HAVE_TOOLCHAIN, asm, body_of, code, compile_source, func, run_lines

from icc.codegen.gen2 import count_instructions, revise
from icc.optimizer.opt1 import eval_cc, optimize, s32


def opt(body, **kw):
    return body_of(optimize(func(body, **kw))[0])


def main_body(code_, decls=""):
    return "kaam int32 main() {\n" + decls + "\n" + code_ + "\nwapis 0;\n}"


def pipeline(src):
    g2 = revise(compile_source(src))[0]
    return g2, optimize(g2)[0]


class Opt1AsmTests(unittest.TestCase):
    def test_constant_folding_through_registers(self):
        self.assertEqual(opt("    mov eax, 2\n    mov ecx, 3\n    add eax, ecx\n    imul eax, eax, 4"), ["mov eax, 20"])

    def test_flags_that_are_still_needed_block_folding(self):
        out = opt("    mov eax, 1\n    add eax, 2\n    jz .L1\n    mov eax, 9\n.L1:")
        self.assertIn("add eax, 2", out)

    def test_known_comparison_removes_the_branch_and_dead_code(self):
        out = opt("    mov eax, 2\n    cmp eax, 3\n    jge .L1\n    mov eax, 10\n.L1:\n    mov eax, 11")
        self.assertEqual(out, ["mov eax, 11"])

    def test_branch_that_is_always_taken_becomes_a_jump_and_kills_the_dead_side(self):
        out = opt("    mov eax, 5\n    cmp eax, 3\n    jg .L1\n    mov eax, 100\n    jmp .L2\n.L1:\n    mov eax, 7\n.L2:")
        self.assertEqual(out, ["mov eax, 7"])

    def test_store_to_load_forwarding_and_dead_store(self):
        out = opt("    sub rsp, 16\n    # local int32 x at [rbp - 4]\n    mov dword ptr [rbp - 4], 5\n"
                  "    mov eax, dword ptr [rbp - 4]")
        self.assertEqual(out, ["sub rsp, 16", "mov eax, 5"])

    def test_redundant_load_and_copy_propagation(self):
        out = opt("    sub rsp, 16\n    # local int32 x at [rbp - 4]\n    mov dword ptr [rbp - 4], eax\n"
                  "    mov ecx, dword ptr [rbp - 4]\n    mov eax, dword ptr [rbp - 4]\n    add eax, ecx")
        self.assertNotIn("mov eax, dword ptr [rbp - 4]", out)
        self.assertIn("mov ecx, eax", out)

    def test_call_clobbers_what_was_known(self):
        out = opt("    mov eax, 5\n    call fn_g\n    add eax, 1")
        self.assertIn("add eax, 1", out)
        self.assertNotIn("mov eax, 6", out)

    def test_push_pop_of_a_known_value(self):
        out = opt("    mov eax, 7\n    push rax\n    mov eax, 1\n    pop rcx\n    add eax, ecx")
        self.assertEqual(out, ["mov eax, 8"])

    def test_push_pop_with_unknown_value_and_unchanged_register(self):
        out = opt("    push rax\n    mov ecx, 3\n    pop rax\n    add eax, ecx")
        self.assertNotIn("push rax", out)
        self.assertNotIn("pop rax", out)

    def test_division_is_folded_but_never_when_it_would_trap(self):
        out = opt("    mov eax, 17\n    mov ecx, 5\n    cdq\n    idiv ecx\n    mov eax, edx")
        self.assertEqual(out, ["mov eax, 2"])
        self.assertIn("idiv ecx", opt("    mov eax, 17\n    mov ecx, 0\n    cdq\n    idiv ecx"))
        self.assertIn("idiv ecx", opt("    mov eax, 2147483648\n    mov ecx, 4294967295\n    cdq\n    idiv ecx"))

    def test_algebraic_identities(self):
        self.assertEqual(opt("    add eax, 0\n    sub eax, 0\n    imul eax, eax, 1"), [])
        self.assertEqual(opt("    imul eax, eax, 0"), ["mov eax, 0"])

    def test_jump_threading_and_unreachable_code(self):
        out = opt("    jmp .L1\n    mov eax, 5\n.L1:\n    jmp .L2\n    mov eax, 6\n.L2:\n    mov eax, 7")
        self.assertEqual(out, ["mov eax, 7"])

    def test_branch_over_a_jump_is_inverted(self):
        out = opt("    cmp eax, ecx\n    jl .L1\n    jmp .L2\n.L1:\n    mov eax, 1\n.L2:\n    mov eax, 2")
        self.assertIn("jge .L2", out)
        self.assertNotIn("jmp .L2", out)

    def test_unknown_instruction_leaves_the_function_alone(self):
        text = "    mov eax, 2\n    cpuid\n    add eax, 3"
        self.assertEqual(opt(text), ["mov eax, 2", "cpuid", "add eax, 3"])

    def test_second_run_changes_nothing(self):
        once = optimize(func("    mov eax, 2\n    add eax, 3\n    push rax\n    pop rcx\n    mov eax, ecx"))[0]
        twice = optimize(once)[0]
        self.assertEqual(code(once), code(twice))


class ConditionTableTests(unittest.TestCase):
    """The folding of known branches must agree with what the CPU does for every condition."""
    VALUES = [0, 1, 2, 5, 0x7FFFFFFE, 0x7FFFFFFF, 0x80000000, 0x80000001, 0xFFFFFFFE, 0xFFFFFFFF]

    def test_conditions_after_cmp(self):
        want = {"je": lambda a, b: a == b, "jz": lambda a, b: a == b, "jne": lambda a, b: a != b,
                "jnz": lambda a, b: a != b, "jl": lambda a, b: s32(a) < s32(b), "jge": lambda a, b: s32(a) >= s32(b),
                "jle": lambda a, b: s32(a) <= s32(b), "jg": lambda a, b: s32(a) > s32(b),
                "jb": lambda a, b: a < b, "jae": lambda a, b: a >= b, "jbe": lambda a, b: a <= b,
                "ja": lambda a, b: a > b}
        for op, f in want.items():
            for a in self.VALUES:
                for b in self.VALUES:
                    self.assertEqual(eval_cc(op, ("sub", a, b)), f(a, b), (op, a, b))

    def test_conditions_after_test(self):
        for a in self.VALUES:
            for b in self.VALUES:
                r = a & b
                self.assertEqual(eval_cc("jz", ("and", a, b)), r == 0)
                self.assertEqual(eval_cc("jnz", ("and", a, b)), r != 0)
                self.assertEqual(eval_cc("js", ("and", a, b)), bool(r >> 31))
                self.assertEqual(eval_cc("jns", ("and", a, b)), not r >> 31)
                self.assertEqual(eval_cc("jl", ("and", a, b)), bool(r >> 31))

    def test_unknown_conditions_are_not_guessed(self):
        self.assertIsNone(eval_cc("jp", ("sub", 1, 2)))


class Opt1ProgramTests(unittest.TestCase):
    def test_constant_program_collapses(self):
        src = main_body("a meindalo 2 + 3 * 4;\nb meindalo a * 2 - 4;\nagar (2 < 3) { likho a; } warna { likho 99; }\nlikho b;\n"
                        "likho 17 / 5;\nlikho 17 % 5;", "int32 a;\nint32 b;")
        g2, o1 = pipeline(src)
        self.assertLess(count_instructions(o1), 0.5 * count_instructions(g2))
        text = code(o1)
        self.assertNotIn("push rax", text)
        self.assertFalse(any(t.startswith("j") for t in text))
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o1), ("14\n24\n3\n2\n", 0))

    def test_while_zero_and_dead_branches_disappear(self):
        src = main_body("jabtak (0) { likho 7; }\nagar (0) { likho 8; }\nlikho 1;")
        _, o1 = pipeline(src)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o1), ("1\n", 0))
        self.assertEqual(sum(1 for t in code(o1) if t == "call __icc_print_int"), 1)

    def test_loop_variables_are_not_treated_as_constants(self):
        src = main_body("i meindalo 0;\ns meindalo 0;\njabtak (i < 5) { s meindalo s + i; i meindalo i + 1; }\nlikho s;", "int32 i;\nint32 s;")
        _, o1 = pipeline(src)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o1), ("10\n", 0))

    def test_division_by_a_known_zero_still_traps_like_before(self):
        src = main_body("z meindalo 0;\nlikho 5 / z;", "int32 z;")
        g2, o1 = pipeline(src)
        self.assertIn("idiv", " ".join(code(o1)))
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(g2)[1], run_lines(o1)[1])

    def test_int_min_divided_by_minus_one_is_not_folded(self):
        src = main_body("a meindalo -2147483647 - 1;\nb meindalo -1;\nlikho a / b;", "int32 a;\nint32 b;")
        g2, o1 = pipeline(src)
        self.assertIn("idiv", " ".join(code(o1)))
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(g2), run_lines(o1))

    def test_values_survive_calls_that_change_globals(self):
        src = ("int32 g;\nkaam int32 bump() { g meindalo g + 1; wapis g; }\n"
               + main_body("g meindalo 5;\nx meindalo g;\ny meindalo bump();\nlikho x;\nlikho y;\nlikho g;", "int32 x;\nint32 y;"))
        g2, o1 = pipeline(src)
        if HAVE_TOOLCHAIN:
            self.assertEqual(run_lines(o1), ("5\n6\n6\n", 0))


if __name__ == "__main__":
    unittest.main()