"""Operand parsing and a read/write model of the x86-64 subset icc emits.

The optimizers never look at instruction text directly. They ask this module
what an instruction reads and writes (registers, flags, memory) and whether it
may be removed. Anything the model does not understand raises `Unknown`, and
the caller then leaves that whole function untouched.
"""
import re
from dataclasses import dataclass, field
from typing import List, Optional


class Unknown(Exception):
    """An instruction or operand outside the modelled subset."""


# ---- registers --------------------------------------------------------------
REG = {}                       # name -> (family, bits)
for _fam, _names in {"rax": ("rax", "eax", "ax", "al"), "rcx": ("rcx", "ecx", "cx", "cl"),
                     "rdx": ("rdx", "edx", "dx", "dl"), "rbx": ("rbx", "ebx", "bx", "bl"),
                     "rsi": ("rsi", "esi", "si", "sil"), "rdi": ("rdi", "edi", "di", "dil"),
                     "rbp": ("rbp", "ebp", "bp", "bpl"), "rsp": ("rsp", "esp", "sp", "spl")}.items():
    for _n, _b in zip(_names, (64, 32, 16, 8)):
        REG[_n] = (_fam, _b)
for _i in range(8, 16):
    for _suffix, _b in (("", 64), ("d", 32), ("w", 16), ("b", 8)):
        REG[f"r{_i}{_suffix}"] = (f"r{_i}", _b)
for _i in range(16):
    REG[f"xmm{_i}"] = (f"xmm{_i}", 128)

CALLER_SAVED = {"rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11"} | {f"xmm{i}" for i in range(16)}
CALLEE_SAVED = ("rbx", "r12", "r13", "r14", "r15")
RET_LIVE = {"rax", "xmm0"} | set(CALLEE_SAVED)
_IGNORED = ("rbp", "rsp", "rip")


@dataclass(frozen=True)
class Reg:
    text: str
    fam: str
    bits: int


@dataclass(frozen=True)
class Imm:
    text: str
    value: int


@dataclass(frozen=True)
class Mem:
    text: str
    size: Optional[int]
    base: Optional[str]
    index: Optional[str]
    scale: int
    disp: int
    sym: Optional[str]


@dataclass(frozen=True)
class Lab:
    text: str


_MEM = re.compile(r"^(?:(byte|word|dword|qword) ptr )?\[(.*)\]$")
_SIZES = {"byte": 1, "word": 2, "dword": 4, "qword": 8}


def parse_operand(text):
    t = text.strip()
    r = REG.get(t)
    if r:
        return Reg(t, r[0], r[1])
    m = _MEM.match(t)
    if m:
        size = _SIZES[m.group(1)] if m.group(1) else None
        base = index = sym = None
        scale, disp = 1, 0
        for term in m.group(2).replace(" - ", " + -").split(" + "):
            term = term.strip()
            if "*" in term:
                name, sc = term.split("*")
                index, scale = REG[name.strip()][0], int(sc)
            elif term == "rip":
                base = "rip"
            elif term in REG:
                if base is None:
                    base = REG[term][0]
                else:
                    index = REG[term][0]
            else:
                try:
                    disp += int(term, 0)
                except ValueError:
                    sym = term
        return Mem(t, size, base, index, scale, disp, sym)
    try:
        return Imm(t, int(t, 0))
    except ValueError:
        return Lab(t)


# ---- effects ----------------------------------------------------------------
@dataclass
class Eff:
    reads: set = field(default_factory=set)       # register families read
    writes: set = field(default_factory=set)      # families fully overwritten
    partial: set = field(default_factory=set)     # families partly overwritten (8 / 16 bit)
    mem_r: list = field(default_factory=list)
    mem_w: list = field(default_factory=list)
    flags_r: bool = False
    flags_w: bool = False
    kind: str = "plain"                           # plain, jump, cjump, call, ret
    target: Optional[str] = None
    side: bool = False                            # must never be deleted on its own
    stack: bool = False                           # touches rsp


_ALU2 = {"add", "sub", "and", "or", "xor"}
_SHIFT = {"shl", "shr", "sar"}
_UNARY = {"neg", "not", "inc", "dec"}
_MOVES = {"mov", "movsx", "movzx", "movsxd", "movss", "movd", "movq", "movaps",
          "cvtsi2ss", "cvttss2si", "cvtss2si"}
_FARITH = {"addss", "subss", "mulss", "divss"}
JCC = {"jz", "jnz", "je", "jne", "jl", "jle", "jg", "jge", "jb", "jbe", "ja", "jae", "js", "jns", "jp", "jnp"}
SETCC = {"sete", "setne", "setl", "setg", "setle", "setge", "setb", "seta", "setbe", "setae",
         "setz", "setnz", "setp", "setnp"}


def effects(line) -> Eff:
    if line.kind != "instr":
        raise Unknown(line)
    op = line.text
    args = [parse_operand(a) for a in line.args]
    E = Eff()

    def addr(o):
        for f in (o.base, o.index):
            if f == "rsp":
                E.stack = True
            elif f and f not in _IGNORED:
                E.reads.add(f)

    def rd(o):
        if isinstance(o, Reg):
            if o.fam == "rsp":
                E.stack = True
            elif o.fam != "rbp":
                E.reads.add(o.fam)
        elif isinstance(o, Mem):
            addr(o)
            E.mem_r.append(o)

    def wr(o, keep=False):
        if isinstance(o, Reg):
            if o.fam == "rsp":
                E.stack = True
            elif o.fam == "rbp":
                pass
            elif o.bits >= 32:
                E.writes.add(o.fam)
                if keep:
                    E.reads.add(o.fam)
            else:
                E.partial.add(o.fam)
                E.reads.add(o.fam)
        elif isinstance(o, Mem):
            addr(o)
            E.mem_w.append(o)
            if keep:
                E.mem_r.append(o)
        else:
            raise Unknown(line)

    try:
        if op in _MOVES:
            d, s = args
            wr(d, keep=(op == "movss" and isinstance(d, Reg) and isinstance(s, Reg)))
            rd(s)
        elif op == "lea":
            wr(args[0])
            addr(args[1])
        elif op in _ALU2 or (op == "imul" and len(args) == 2):
            d, s = args
            if op in ("xor", "sub") and isinstance(d, Reg) and d == s:
                wr(d)
            else:
                wr(d, keep=True)
                rd(s)
            E.flags_w = True
        elif op == "imul" and len(args) == 3:
            wr(args[0])
            rd(args[1])
            E.flags_w = True
        elif op in _UNARY:
            wr(args[0], keep=True)
            E.flags_w = op != "not"
        elif op in _SHIFT:
            wr(args[0], keep=True)
            rd(args[1])
            E.flags_w = True
        elif op in ("cmp", "test"):
            rd(args[0])
            rd(args[1])
            E.flags_w = True
        elif op in ("cdq", "cqo"):
            E.reads.add("rax")
            E.writes.add("rdx")
        elif op in ("idiv", "div"):
            rd(args[0])
            E.reads.update(("rax", "rdx"))
            E.writes.update(("rax", "rdx"))
            E.flags_w = True
            E.side = True                              # may trap
        elif op in SETCC:
            wr(args[0])
            E.flags_r = True
        elif op in JCC:
            E.flags_r = True
            E.kind, E.target, E.side = "cjump", args[0].text, True
        elif op == "jmp":
            E.kind, E.target, E.side = "jump", args[0].text, True
        elif op == "call":
            E.kind, E.side = "call", True
            E.target = args[0].text
            if E.target.startswith("__icc_"):
                E.reads.update(("rax", "xmm0"))
            E.writes |= CALLER_SAVED
            E.flags_w = True
        elif op == "ret":
            E.kind, E.side, E.stack = "ret", True, True
            E.reads |= RET_LIVE
        elif op == "leave":
            E.side = E.stack = True
        elif op == "push":
            rd(args[0])
            E.side = E.stack = True
        elif op == "pop":
            wr(args[0])
            E.side = E.stack = True
        elif op in ("xorps", "pxor"):
            d, s = args
            if d == s:
                wr(d)
            else:
                wr(d, keep=True)
                rd(s)
        elif op in _FARITH:
            wr(args[0], keep=True)
            rd(args[1])
        elif op in ("ucomiss", "comiss"):
            rd(args[0])
            rd(args[1])
            E.flags_w = True
        elif op == "rep":
            E.reads.update(("rax", "rcx", "rdi", "rsi"))
            E.writes.update(("rcx", "rdi", "rsi"))
            E.mem_w.append(Mem("[rdi]", None, "rdi", None, 1, 0, None))
            E.side = True
        elif op == "nop":
            pass
        else:
            raise Unknown(line)
    except (ValueError, IndexError, KeyError):
        raise Unknown(line)
    if E.stack:
        E.side = True
    for o in args:                                    # [rsp + k] operands also touch the stack
        if isinstance(o, Mem) and o.base == "rsp":
            E.stack = E.side = True
    return E