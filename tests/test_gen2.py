import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from icc.codegen.asm import format_line, parse_line
from icc.codegen.gen2 import count_instructions, revise
from icc.codegen.peephole import dead_after, offset_mem
from icc.lexer.lexer import tokenize_string
from icc.parser.parser import parse_tokens
from icc.semantic.analyzer import analyze
from icc.codegen.gen1 import generate

DEMO = os.path.join(ROOT, "examples", "demo.citu")


def asm(text):
    return [parse_line(l) for l in text.strip("\n").splitlines()]


def code(lines):
    """Instruction and label text only, one string per line, for easy comparison."""
    return [format_line(l).strip() for l in lines if l.kind in ("instr", "label")]


def rev(text):
    return code(revise(asm(text))[0])


def gen2_of(src):
    toks, _ = tokenize_string(src)
    r = analyze(parse_tokens(toks))
    return revise(generate(r.program, r.tables, "t.citu"))[0]


def main_body(code_, decls=""):
    return "kaam int32 main() {\n" + decls + "\n" + code_ + "\nwapis 0;\n}"


class RuleTests(unittest.TestCase):
    def test_leave(self):
        self.assertEqual(rev("    mov rsp, rbp\n    pop rbp\n    ret"), ["leave", "ret"])

    def test_jump_to_next_label_removed(self):
        self.assertEqual(rev("    jmp .L1\n    # c\n.L1:\n    ret"), [".L1:", "ret"])

    def test_jump_over_something_kept(self):
        self.assertIn("jmp .L1", rev("    jmp .L1\n    ret\n.L1:\n    ret"))

    def test_reload_removed_across_a_comment_but_not_a_label(self):
        s = "    mov dword ptr [rbp - 4], eax\n    # line 2: next\n    mov eax, dword ptr [rbp - 4]"
        self.assertEqual(rev(s), ["mov dword ptr [rbp - 4], eax"])
        self.assertEqual(len(rev(s.replace("    # line 2: next", ".L9:"))), 3)

    def test_push_pop_around_a_simple_operand_and_folding(self):
        s = ("    mov eax, dword ptr [rbp - 4]\n    push rax\n    mov eax, 1\n    mov ecx, eax\n"
             "    pop rax\n    add eax, ecx\n    # line 3: next")
        self.assertEqual(rev(s), ["mov eax, dword ptr [rbp - 4]", "add eax, 1"])

    def test_memory_operand_folded_into_the_operation(self):
        s = ("    mov eax, dword ptr [rbp - 4]\n    mov ecx, dword ptr [rbp - 8]\n    imul eax, ecx\n"
             "    # line 3: next")
        self.assertEqual(rev(s), ["mov eax, dword ptr [rbp - 4]", "imul eax, dword ptr [rbp - 8]"])

    def test_large_unsigned_immediate_becomes_signed_form(self):
        s = "    mov ecx, 4294967295\n    add eax, ecx\n    # line 1: x"
        self.assertEqual(rev(s), ["add eax, -1"])

    def test_scratch_register_still_needed_blocks_folding(self):
        s = "    mov ecx, 5\n    add eax, ecx\n    mov dword ptr [rbp - 4], ecx"
        self.assertIn("mov ecx, 5", rev(s))

    def test_compare_and_branch_fused(self):
        s = ("    cmp eax, 5\n    setl al\n    movzx eax, al\n    test eax, eax\n    jz .L2\n"
             "    # line 4: body")
        self.assertEqual(rev(s), ["cmp eax, 5", "jge .L2"])
        self.assertEqual(rev(s.replace("jz", "jnz")), ["cmp eax, 5", "jl .L2"])

    def test_unsigned_and_float_branches_use_the_right_condition(self):
        s = "    cmp eax, ecx\n    setb al\n    movzx eax, al\n    test eax, eax\n    jz .L2\n    # line 1: x"
        self.assertEqual(rev(s)[-1], "jae .L2")
        f = "    ucomiss xmm1, xmm0\n    seta al\n    movzx eax, al\n    test eax, eax\n    jz .L2\n    # line 1: x"
        self.assertEqual(rev(f)[-1], "jbe .L2")

    def test_float_equality_is_not_fused(self):
        f = ("    ucomiss xmm0, xmm1\n    sete al\n    setnp cl\n    and al, cl\n    movzx eax, al\n"
             "    test eax, eax\n    jz .L2\n    # line 1: x")
        self.assertIn("setnp cl", rev(f))

    def test_fusion_blocked_when_the_value_is_used_afterwards(self):
        s = ("    cmp eax, 5\n    setl al\n    movzx eax, al\n    test eax, eax\n    jz .L2\n"
             "    mov dword ptr [rbp - 4], eax")
        self.assertIn("setl al", rev(s))

    def test_small_frame_zeroing(self):
        s = "    mov rdi, rsp\n    mov ecx, 2\n    xor eax, eax\n    rep stosq"
        self.assertEqual(rev(s), ["mov qword ptr [rsp], 0", "mov qword ptr [rsp + 8], 0"])
        big = s.replace("ecx, 2", "ecx, 40")
        self.assertIn("rep stosq", rev(big))

    def test_constant_index_becomes_one_lea(self):
        s = ("    lea rax, [rbp - 20]\n    push rax\n    mov eax, 2\n    movsxd rax, eax\n"
             "    imul rax, rax, 4\n    pop rcx\n    add rax, rcx")
        self.assertEqual(rev(s), ["lea rax, [rbp - 12]"])

    def test_variable_index_loses_the_push_and_pop(self):
        s = ("    lea rax, [rbp - 20]\n    push rax\n    mov eax, dword ptr [rbp - 4]\n    movsxd rax, eax\n"
             "    imul rax, rax, 4\n    pop rcx\n    add rax, rcx")
        self.assertEqual(rev(s), ["mov eax, dword ptr [rbp - 4]", "movsxd rax, eax", "imul rax, rax, 4",
                                  "lea rcx, [rbp - 20]", "add rax, rcx"])

    def test_struct_field_store_is_a_single_instruction(self):
        s = ("    push rax\n    lea rax, [rbp - 12]\n    add rax, 4\n    pop rcx\n"
             "    mov dword ptr [rax], ecx\n    # line 9: next")
        self.assertEqual(rev(s), ["mov dword ptr [rbp - 8], eax"])

    def test_load_through_a_simple_lea_becomes_a_direct_load(self):
        self.assertEqual(rev("    lea rax, [rbp - 8]\n    mov eax, dword ptr [rax]\n    call __icc_print_int"),
                         ["mov eax, dword ptr [rbp - 8]", "call __icc_print_int"])
        self.assertEqual(rev("    lea rax, [rbp - 8]\n    movsx eax, byte ptr [rax]\n    call __icc_print_int"),
                         ["movsx eax, byte ptr [rbp - 8]", "call __icc_print_int"])

    def test_push_immediate_and_store_immediate(self):
        self.assertEqual(rev("    mov eax, 7\n    push rax\n    call fn_f"), ["push 7", "call fn_f"])
        self.assertEqual(rev("    mov eax, 5\n    mov dword ptr [rbp - 4], eax\n    # line 2: x"),
                         ["mov dword ptr [rbp - 4], 5"])
        self.assertEqual(rev("    mov eax, 70000\n    mov word ptr [rbp - 2], ax\n    # line 2: x"),
                         ["mov word ptr [rbp - 2], 4464"])

    def test_float_operand_stays_in_xmm1(self):
        s = ("    movss xmm0, dword ptr [rbp - 4]\n    sub rsp, 8\n    movss dword ptr [rsp], xmm0\n"
             "    movss xmm0, dword ptr [rbp - 8]\n    movaps xmm1, xmm0\n    movss xmm0, dword ptr [rsp]\n"
             "    add rsp, 8\n    mulss xmm0, xmm1\n    # line 2: x")
        self.assertEqual(rev(s), ["movss xmm0, dword ptr [rbp - 4]", "mulss xmm0, dword ptr [rbp - 8]"])

    def test_offset_mem(self):
        self.assertEqual(offset_mem("[rbp - 20]", 8), "[rbp - 12]")
        self.assertEqual(offset_mem("[rbp - 8]", 8), "[rbp]")
        self.assertEqual(offset_mem("[rip + gv_g]", 12), "[rip + gv_g + 12]")
        self.assertEqual(offset_mem("[rip + gv_g + 4]", -4), "[rip + gv_g]")

    def test_liveness_contract(self):
        lines = asm("    mov ecx, 1\n    # line 2: x\n    mov eax, 1\n    call __icc_print_int\n.L1:\n    ret")
        self.assertTrue(dead_after(lines, 0, "rcx"))
        self.assertTrue(dead_after(lines, 0, "rax"))            # statement marker
        self.assertFalse(dead_after(lines[2:], 0, "rax"))        # a print reads eax
        self.assertTrue(dead_after(lines[2:], 0, "rcx"))


class WholeProgramTests(unittest.TestCase):
    def test_demo_gets_much_shorter_and_stays_stable(self):
        with open(DEMO) as f:
            toks, _ = tokenize_string(f.read())
        r = analyze(parse_tokens(toks))
        gen1 = generate(r.program, r.tables, "demo.citu")
        gen2, stats = revise(gen1)
        self.assertLess(count_instructions(gen2), 0.7 * count_instructions(gen1))
        self.assertEqual([format_line(l) for l in revise(gen2)[0] if l.kind == "instr"],
                         [format_line(l) for l in gen2 if l.kind == "instr"])
        self.assertGreater(sum(stats.values()), 20)

    def test_no_push_pop_pair_left_around_simple_arithmetic(self):
        lines = gen2_of(main_body("i meindalo i + 1;\nj meindalo i * 2 - 3;", "int32 i;\nint32 j;"))
        text = code(lines)
        self.assertNotIn("push rax", text)
        self.assertNotIn("setl al", text)

    def test_loop_condition_becomes_compare_and_jump(self):
        text = code(gen2_of(main_body("jabtak (i < 5) { i meindalo i + 1; }", "int32 i;")))
        self.assertIn("cmp eax, 5", text)
        self.assertIn("jge .Lmain_endwhile2", text)

    def test_big_frame_keeps_rep_stosq(self):
        text = code(gen2_of(main_body("a[0] meindalo 1;", "int32 a[100];")))
        self.assertIn("rep stosq", text)


if __name__ == "__main__":
    unittest.main()