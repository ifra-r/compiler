"""Code generation 1: direct, template-per-node translation to x86-64.

Target: Linux x86-64, GNU assembler, Intel syntax. No libc.

The rules are deliberately naive so code generation 2 has plenty to improve:
  * every variable lives in memory (stack frame for locals, .bss for globals),
  * an expression leaves its value in eax (integers, already sign or zero
    extended to 32 bits) or xmm0 (float); a struct is only ever handled by
    address,
  * a binary operator saves the left value on the stack, computes the right
    one, then combines them,
  * all arguments go on the stack, pushed right to left, the caller cleans up;
    the result comes back in eax or xmm0.

Frame of a function (rbp based):
    [rbp + 16 + 8*i]  parameter i (one 8 byte slot each)
    [rbp + 8]         return address
    [rbp]             saved rbp
    [rbp - n ...]     locals, then the whole frame is zeroed on entry
"""
import struct

from ..errors import CompileErrors, Diagnostic
from ..semantic.types import CType
from .asm import Asm
from .layout import Layout, align_up

_PTR = {"char": "byte ptr", "int16": "word ptr", "uint16": "word ptr",
        "int32": "dword ptr", "uint32": "dword ptr", "float": "dword ptr"}
_SUBREG = {"a": {"char": "al", "int16": "ax", "uint16": "ax", "int32": "eax", "uint32": "eax"},
           "c": {"char": "cl", "int16": "cx", "uint16": "cx", "int32": "ecx", "uint32": "ecx"}}
_SIGNED = ("char", "int16", "int32")
_SETCC_SIGNED = {"<": "setl", ">": "setg", "<=": "setle", ">=": "setge", "==": "sete", "!=": "setne"}
_SETCC_UNSIGNED = {"<": "setb", ">": "seta", "<=": "setbe", ">=": "setae", "==": "sete", "!=": "setne"}
_ARITH = {"+": "add", "-": "sub", "*": "imul"}
_FARITH = {"+": "addss", "-": "subss", "*": "mulss", "/": "divss"}


def fn_label(name):
    return "fn_" + name


def gv_label(name):
    return "gv_" + name


# internal operator name -> citu spelling, so the comments read like the source
_CITU_OP = {"==": "=", "&&": "aur", "||": "ya", "!": "nahi "}


def show(n):
    """Source-like text of an expression, used for the comments in the output."""
    k = n.kind
    if k in ("IntLit", "FloatLit"):
        return str(n.value)
    if k == "CharLit":
        return repr(n.value)
    if k == "Name":
        return n.name
    if k == "Cast":
        return f"({n.to}){show(n.operand)}"
    if k == "UnOp":
        return f"{_CITU_OP.get(n.op, n.op)}{show(n.operand)}"
    if k == "BinOp":
        def side(x):
            return f"({show(x)})" if x.kind == "BinOp" else show(x)
        return f"{side(n.left)} {_CITU_OP.get(n.op, n.op)} {side(n.right)}"
    if k == "Index":
        return f"{show(n.base)}[{show(n.index)}]"
    if k == "Member":
        return f"{show(n.base)}.{n.field}"
    if k == "Call":
        return f"{n.name}({', '.join(show(a) for a in n.args)})"
    return k


class Gen1:
    def __init__(self, program, tables, source):
        self.program = program
        self.source = source
        self.symbols = tables["symbols"]
        self.layout = Layout(tables["structs"])
        self.asm = Asm()
        self._n = 0
        self._func = None
        self._ret_label = None
        self._loops = []            # break targets, innermost last
        self._where = {}            # sym id -> ("local" | "param", offset) or ("global", label)
        self._externs = []          # runtime routines and external functions used

    # ---- driver --------------------------------------------------------
    def generate(self):
        a = self.asm
        decls = [i for i in self.program.items if i.kind == "VarDecl"]
        for g in decls:
            self._where[g.sym] = ("global", gv_label(g.name))
        # bahar globals live in another file: the linker fills in their address
        for g in decls:
            if g.attrs.get("extern"):
                self._extern(gv_label(g.name))
        globals_ = [g for g in decls if not g.attrs.get("extern")]
        a.directive("text")
        for item in self.program.items:
            if item.kind == "FuncDef":
                self._function(item)
            elif item.kind == "FuncProto" and not self.symbols[item.sym]["defined"]:
                self._extern(fn_label(item.name))
        if globals_:
            a.blank()
            a.directive("bss")
            for g in globals_:
                t = CType.parse(g.etype)
                a.blank()
                a.comment(f"global {g.ctype} {g.name}" + (f"[{g.size}]" if g.size else ""))
                a.directive("balign", self.layout.align(t))
                a.directive("globl", gv_label(g.name))
                a.label(gv_label(g.name))
                a.directive("zero", self.layout.size(t))
        a.blank()
        a.directive("section", ".note.GNU-stack", '""', "@progbits")
        header = Asm()
        header.directive("intel_syntax", "noprefix")
        header.comment(f"icc code generation 1 (direct translation) of {self.source}")
        for name in self._externs:
            header.directive("extern", name)
        header.blank()
        return header.lines + a.lines

    def _extern(self, name):
        if name not in self._externs:
            self._externs.append(name)

    def _label(self, kind):
        self._n += 1
        return f".L{self._func}_{kind}{self._n}"

    # ---- functions -----------------------------------------------------
    def _function(self, node):
        a = self.asm
        self._func = node.name
        self._ret_label = f".Lret_{node.name}"
        params = ", ".join(f"{p.ctype} {p.name}" for p in node.params)
        a.blank()
        a.comment(f"function {node.name}({params}) -> {node.ret_type}  (line {node.line})")
        a.directive("globl", fn_label(node.name))
        a.label(fn_label(node.name))
        for i, p in enumerate(node.params):
            self._where[p.sym] = ("param", 16 + 8 * i)
        cur, notes = 0, []
        for d in self._collect(node.body):
            t = CType.parse(d.etype)
            cur = align_up(cur + self.layout.size(t), self.layout.align(t))
            self._where[d.sym] = ("local", -cur)
            notes.append(f"local {d.etype} {d.name} at [rbp - {cur}]")
        frame = align_up(cur, 16)
        a.ins("push", "rbp")
        a.ins("mov", "rbp", "rsp")
        if frame:
            a.ins("sub", "rsp", frame)
            for note in notes:
                a.comment(note)
            a.comment("locals start zeroed, so programs behave the same on every run")
            a.ins("mov", "rdi", "rsp")
            a.ins("mov", "ecx", frame // 8)
            a.ins("xor", "eax", "eax")
            a.ins("rep", "stosq")
        self._block(node.body)
        a.label(self._ret_label)
        a.ins("mov", "rsp", "rbp")
        a.ins("pop", "rbp")
        a.ins("ret")
        self._func = None

    def _collect(self, block):
        out = list(block.decls)
        for s in block.stmts:
            if s.kind == "Block":
                out += self._collect(s)
            elif s.kind == "While":
                out += self._collect(s.body)
            elif s.kind == "If":
                while s is not None:
                    out += self._collect(s.then)
                    if s.orelse is not None and s.orelse.kind == "Block":
                        out += self._collect(s.orelse)
                    s = s.orelse if s.orelse is not None and s.orelse.kind == "If" else None
        return out

    # ---- helpers -------------------------------------------------------
    @staticmethod
    def _ty(n):
        return CType.parse(n.etype)

    def _operand(self, sym_id):
        kind, v = self._where[sym_id]
        if kind == "global":
            return f"[rip + {v}]"
        return f"[rbp - {-v}]" if v < 0 else f"[rbp + {v}]"

    def _load(self, t, mem):
        a = self.asm
        if t.is_float:
            a.ins("movss", "xmm0", f"dword ptr {mem}")
        elif t.name == "char":
            a.ins("movsx", "eax", f"byte ptr {mem}")
        elif t.name == "int16":
            a.ins("movsx", "eax", f"word ptr {mem}")
        elif t.name == "uint16":
            a.ins("movzx", "eax", f"word ptr {mem}")
        else:
            a.ins("mov", "eax", f"dword ptr {mem}")

    def _store(self, t, mem, src="a"):
        if t.is_float:
            self.asm.ins("movss", f"dword ptr {mem}", "xmm0")
        else:
            self.asm.ins("mov", f"{_PTR[t.name]} {mem}", _SUBREG[src][t.name])

    def _normalize(self, t):
        """Wrap eax back into the range of a narrow type after arithmetic."""
        if t.name == "char":
            self.asm.ins("movsx", "eax", "al")
        elif t.name == "int16":
            self.asm.ins("movsx", "eax", "ax")
        elif t.name == "uint16":
            self.asm.ins("movzx", "eax", "ax")

    def _push(self, t):
        if t.is_float:
            self.asm.ins("sub", "rsp", 8)
            self.asm.ins("movss", "dword ptr [rsp]", "xmm0")
        else:
            self.asm.ins("push", "rax")

    # ---- addresses (result in rax) ---------------------------------------
    def _addr(self, n):
        a = self.asm
        if n.kind == "Name":
            a.ins("lea", "rax", self._operand(n.sym))
        elif n.kind == "Index":
            self._addr(n.base)
            a.ins("push", "rax")
            self._expr(n.index)
            if self._ty(n.index).name in _SIGNED:
                a.ins("movsxd", "rax", "eax")
            size = self.layout.size(self._ty(n))
            if size != 1:
                a.ins("imul", "rax", "rax", size)
            a.ins("pop", "rcx")
            a.ins("add", "rax", "rcx")
        elif n.kind == "Member":
            self._addr(n.base)
            offset, _ = self.layout.field(self._ty(n.base).tag, n.field)
            if offset:
                a.ins("add", "rax", offset)
        else:
            raise AssertionError(f"not an lvalue: {n.kind}")

    # ---- statements ----------------------------------------------------
    def _block(self, block):
        for s in block.stmts:
            self._stmt(s)

    def _stmt(self, s):
        getattr(self, "_s_" + s.kind)(s)

    def _s_Block(self, s):
        self._block(s)

    def _s_Assign(self, s):
        a = self.asm
        a.comment(f"line {s.line}: {show(s.target)} meindalo {show(s.value)}")
        t = self._ty(s.target)
        if t.is_struct:
            self._addr(s.value)
            a.ins("push", "rax")
            self._addr(s.target)
            a.ins("mov", "rdi", "rax")
            a.ins("pop", "rsi")
            a.ins("mov", "ecx", self.layout.size(t))
            a.ins("rep", "movsb")
            return
        self._expr(s.value)
        if s.target.kind == "Name":
            self._store(t, self._operand(s.target.sym))
            return
        self._push(t)
        self._addr(s.target)
        if t.is_float:
            a.ins("movss", "xmm0", "dword ptr [rsp]")
            a.ins("add", "rsp", 8)
            self._store(t, "[rax]")
        else:
            a.ins("pop", "rcx")
            self._store(t, "[rax]", src="c")

    def _s_If(self, s):
        a = self.asm
        else_l, end_l = self._label("else"), self._label("endif")
        a.comment(f"line {s.line}: agar ({show(s.cond)})")
        self._jump_if_false(s.cond, else_l)
        self._block(s.then)
        if s.orelse is None:
            a.label(else_l)
            return
        a.ins("jmp", end_l)
        a.label(else_l)
        if s.orelse.kind == "If":
            self._s_If(s.orelse)
        else:
            self._block(s.orelse)
        a.label(end_l)

    def _s_While(self, s):
        a = self.asm
        top, end = self._label("while"), self._label("endwhile")
        a.comment(f"line {s.line}: jabtak ({show(s.cond)})")
        a.label(top)
        self._jump_if_false(s.cond, end)
        self._loops.append(end)
        self._block(s.body)
        self._loops.pop()
        a.ins("jmp", top)
        a.label(end)

    def _s_Break(self, s):
        self.asm.comment(f"line {s.line}: nikal")
        self.asm.ins("jmp", self._loops[-1])

    def _s_Return(self, s):
        if s.value is None:
            self.asm.comment(f"line {s.line}: wapis")
        else:
            self.asm.comment(f"line {s.line}: wapis {show(s.value)}")
            self._expr(s.value)
        self.asm.ins("jmp", self._ret_label)

    def _s_Print(self, s):
        self.asm.comment(f"line {s.line}: likho {show(s.value)}")
        self._expr(s.value)
        t = self._ty(s.value)
        if t.is_float:
            name = "__icc_print_float"
        elif t.name == "char":
            name = "__icc_print_char"
        elif t.name in _SIGNED:
            name = "__icc_print_int"
        else:
            name = "__icc_print_uint"
        self._extern(name)
        self.asm.ins("call", name)

    def _s_ExprStmt(self, s):
        self.asm.comment(f"line {s.line}: {show(s.expr)}")
        self._expr(s.expr)

    # ---- conditions ----------------------------------------------------
    def _truth(self, n):
        """Evaluate n and set ZF so that `jz` means "false"."""
        self._expr(n)
        if self._ty(n).is_float:
            self.asm.ins("xorps", "xmm1", "xmm1")
            self.asm.ins("ucomiss", "xmm0", "xmm1")
        else:
            self.asm.ins("test", "eax", "eax")

    def _jump_if_false(self, n, label):
        self._truth(n)
        self.asm.ins("jz", label)

    # ---- expressions ---------------------------------------------------
    def _expr(self, n):
        getattr(self, "_x_" + n.kind)(n)

    def _x_IntLit(self, n):
        self.asm.ins("mov", "eax", n.value)

    def _x_CharLit(self, n):
        self.asm.ins("mov", "eax", ord(n.value))

    def _x_FloatLit(self, n):
        try:
            bits = struct.unpack("<I", struct.pack("<f", n.value))[0]
        except OverflowError:
            raise CompileErrors([Diagnostic(f"float literal {n.value} is out of range", n.line, n.col)])
        self.asm.ins("mov", "eax", f"0x{bits:08x}", note=f"{n.value} as a 32 bit float")
        self.asm.ins("movd", "xmm0", "eax")

    def _x_Name(self, n):
        self._load(self._ty(n), self._operand(n.sym))

    def _x_Index(self, n):
        self._addr(n)
        self._load(self._ty(n), "[rax]")

    def _x_Member(self, n):
        self._addr(n)
        self._load(self._ty(n), "[rax]")

    def _x_Call(self, n):
        a = self.asm
        for arg in reversed(n.args):
            self._expr(arg)
            self._push(self._ty(arg))
        a.ins("call", fn_label(n.name))
        if n.args:
            a.ins("add", "rsp", 8 * len(n.args))

    def _x_Cast(self, n):
        a = self.asm
        self._expr(n.operand)
        src, dst = self._ty(n.operand), CType.parse(n.to)
        if src == dst:
            return
        if src.is_float:                       # float -> integer
            if dst.name == "uint32":
                a.ins("cvttss2si", "rax", "xmm0")
                a.ins("mov", "eax", "eax")
            else:
                a.ins("cvttss2si", "eax", "xmm0")
                self._normalize(dst)
        elif dst.is_float:                     # integer -> float
            a.ins("cvtsi2ss", "xmm0", "rax" if src.name == "uint32" else "eax")
        else:                                  # integer -> integer
            self._normalize(dst)

    def _x_UnOp(self, n):
        a = self.asm
        t = self._ty(n)
        if n.op == "!":
            self._truth(n.operand)
            a.ins("sete", "al")
            a.ins("movzx", "eax", "al")
            return
        self._expr(n.operand)
        if t.is_float:
            a.ins("mov", "eax", "0x80000000", note="sign bit")
            a.ins("movd", "xmm1", "eax")
            a.ins("xorps", "xmm0", "xmm1")
        else:
            a.ins("neg", "eax")
            self._normalize(t)

    def _x_BinOp(self, n):
        if n.op in ("&&", "||"):
            return self._logical(n)
        a = self.asm
        t = self._ty(n.left)             # sema made both sides the same type
        self._expr(n.left)
        self._push(t)
        self._expr(n.right)
        if t.is_float:
            a.ins("movaps", "xmm1", "xmm0")
            a.ins("movss", "xmm0", "dword ptr [rsp]")
            a.ins("add", "rsp", 8)
            if n.op in _FARITH:
                a.ins(_FARITH[n.op], "xmm0", "xmm1")
            else:
                self._float_compare(n.op)
            return
        a.ins("mov", "ecx", "eax")
        a.ins("pop", "rax")
        if n.op in _ARITH:
            a.ins(_ARITH[n.op], "eax", "ecx")
            self._normalize(t)
        elif n.op in ("/", "%"):
            if t.name in _SIGNED:
                a.ins("cdq")
                a.ins("idiv", "ecx")
            else:
                a.ins("xor", "edx", "edx")
                a.ins("div", "ecx")
            if n.op == "%":
                a.ins("mov", "eax", "edx")
            self._normalize(t)
        else:
            a.ins("cmp", "eax", "ecx")
            table = _SETCC_SIGNED if t.name in _SIGNED else _SETCC_UNSIGNED
            a.ins(table[n.op], "al")
            a.ins("movzx", "eax", "al")

    def _float_compare(self, op):
        """xmm0 = left, xmm1 = right. NaN makes every comparison false except !=."""
        a = self.asm
        if op in ("<", "<="):
            a.ins("ucomiss", "xmm1", "xmm0")
            a.ins("seta" if op == "<" else "setae", "al")
        elif op in (">", ">="):
            a.ins("ucomiss", "xmm0", "xmm1")
            a.ins("seta" if op == ">" else "setae", "al")
        elif op == "==":
            a.ins("ucomiss", "xmm0", "xmm1")
            a.ins("sete", "al")
            a.ins("setnp", "cl")
            a.ins("and", "al", "cl")
        else:
            a.ins("ucomiss", "xmm0", "xmm1")
            a.ins("setne", "al")
            a.ins("setp", "cl")
            a.ins("or", "al", "cl")
        a.ins("movzx", "eax", "al")

    def _logical(self, n):
        a = self.asm
        other, end = self._label("sc"), self._label("scend")
        if n.op == "&&":
            self._jump_if_false(n.left, other)
            self._jump_if_false(n.right, other)
            a.ins("mov", "eax", 1)
            a.ins("jmp", end)
            a.label(other)
            a.ins("xor", "eax", "eax")
        else:
            self._truth(n.left)
            a.ins("jnz", other)
            self._truth(n.right)
            a.ins("jnz", other)
            a.ins("xor", "eax", "eax")
            a.ins("jmp", end)
            a.label(other)
            a.ins("mov", "eax", 1)
        a.label(end)


def generate(program, tables, source):
    """Returns the list of AsmLine for the whole translation unit."""
    return Gen1(program, tables, source).generate()