"""Peephole rules for code generation 2.

Each rule looks at a short window of instructions starting at line `i`,
and if the window matches a known wasteful pattern from code generation 1 it
rewrites it in place and returns True. Comments and blank lines are skipped
when matching, labels are never crossed.

Contract with code generation 1 (this is what makes the rules safe):
  * rcx and xmm1 are scratch. They never hold a value across a label, a jump,
    a call, a return or a "# line N" statement marker.
  * rax and xmm0 carry an expression value from the code that computes it to
    the code that consumes it, and never across a "# line N" statement marker.
    A call to a runtime routine (__icc_*) consumes them; a call to a citu
    function does not (arguments travel on the stack).
"""
import re

from .asm import AsmLine

# ---- register families and liveness ---------------------------------------
_NAMES = {"rax": ("rax", "eax", "ax", "al", "ah"), "rcx": ("rcx", "ecx", "cx", "cl", "ch"),
          "xmm0": ("xmm0",), "xmm1": ("xmm1",), "rsp": ("rsp", "esp")}
_FULL = {"rax": ("rax", "eax"), "rcx": ("rcx", "ecx"), "xmm0": ("xmm0",), "xmm1": ("xmm1",)}
_WORD = {fam: re.compile(r"\b(?:" + "|".join(names) + r")\b") for fam, names in _NAMES.items()}
_SCRATCH = ("rcx", "xmm1")
_PURE_WRITE = ("mov", "movsx", "movzx", "movsxd", "lea", "movss", "movd", "movq", "movaps",
               "cvtsi2ss", "cvttss2si", "cvtss2si", "pop")


def _mentions(line, fam):
    return any(_WORD[fam].search(a) for a in line.args)


def _touch(line, fam):
    """How does this instruction use register family `fam`: "read", "write" or None."""
    op, args = line.text, line.args
    if op == "rep":
        return "read" if fam in ("rax", "rcx") else None
    if op in ("cdq", "cqo"):
        return "read" if fam == "rax" else None
    if op in ("idiv", "div", "mul") and fam == "rax":
        return "read"
    full = _FULL.get(fam, ())
    if op in _PURE_WRITE and args and args[0] in full:
        return "read" if any(_WORD[fam].search(a) for a in args[1:]) else "write"
    if op in ("xor", "xorps") and len(args) == 2 and args[0] == args[1] and args[0] in full:
        return "write"
    return "read" if _mentions(line, fam) else None


def dead_after(lines, i, fam):
    """True when nothing reads `fam` after line i before it is overwritten."""
    scratch = fam in _SCRATCH
    for line in lines[i + 1:]:
        if line.kind == "blank":
            continue
        if line.kind == "comment":
            if line.text.startswith("line "):      # statement boundary
                return True
            continue
        if line.kind != "instr":                   # label or directive
            return scratch
        op = line.text
        if op == "call":
            if line.args[0].startswith("__icc_"):  # runtime routines read eax / xmm0
                return scratch
            return True                            # citu calls: stack arguments, result clobbers
        if op == "ret" or op.startswith("j"):
            return scratch
        use = _touch(line, fam)
        if use == "read":
            return False
        if use == "write":
            return True
    return True


# ---- operand helpers -------------------------------------------------------
_RBP = re.compile(r"^\[rbp(?: ([+-]) (\d+))?\]$")
_RIP = re.compile(r"^\[rip \+ ([A-Za-z_.][\w.]*)(?: ([+-]) (\d+))?\]$")
_SIZED = re.compile(r"^((?:byte|word|dword|qword) ptr )?(\[.*\])$")
_STORE_RAX = re.compile(r"^(byte|word|dword) ptr \[rax\]$")
_INT_REG = {"byte": "al", "word": "ax", "dword": "eax"}
_MASK = {"byte": 0xFF, "word": 0xFFFF, "dword": 0xFFFFFFFF}


def pure_mem(m):
    """A frame or global slot: no register other than rbp / rip is involved."""
    return bool(_RBP.match(m) or _RIP.match(m))


def offset_mem(m, delta):
    r = _RBP.match(m)
    if r:
        v = (int(r.group(2)) * (1 if r.group(1) == "+" else -1) if r.group(2) else 0) + delta
        return "[rbp]" if v == 0 else (f"[rbp + {v}]" if v > 0 else f"[rbp - {-v}]")
    r = _RIP.match(m)
    cur = int(r.group(3)) * (-1 if r.group(2) == "-" else 1) if r.group(3) else 0
    v = cur + delta
    sym = r.group(1)
    return f"[rip + {sym}]" if v == 0 else (f"[rip + {sym} + {v}]" if v > 0 else f"[rip + {sym} - {-v}]")


def _int(s):
    try:
        return int(s, 0)
    except (ValueError, TypeError):
        return None


def _imm32(v):
    """An unsigned 32 bit constant as the signed form 32 bit instructions accept."""
    if -(1 << 31) <= v <= (1 << 31) - 1:
        return v
    if v <= (1 << 32) - 1:
        return v - (1 << 32)
    return None


def _simple_src(op):
    """An operand that can be loaded without touching registers."""
    if _int(op) is not None:
        return True
    m = _SIZED.match(op)
    return bool(m and m.group(1) and pure_mem(m.group(2)))


# ---- window helpers --------------------------------------------------------
def I(op, *args):
    return AsmLine("instr", op, tuple(str(a) for a in args))


def _is(line, op, *args):
    return line.kind == "instr" and line.text == op and (not args or line.args == args)


def _next(lines, i):
    """Index of the next instruction, skipping comments; None across a label."""
    j = i + 1
    while j < len(lines):
        k = lines[j].kind
        if k in ("comment", "blank"):
            j += 1
            continue
        return j if k == "instr" else None
    return None


def _run(lines, i, n):
    """Indices of n consecutive instructions starting at line i, or None."""
    idx = [i]
    for _ in range(n - 1):
        j = _next(lines, idx[-1])
        if j is None:
            return None
        idx.append(j)
    return idx


def _take(lines, cur, pred):
    j = _next(lines, cur)
    return j if j is not None and pred(lines[j]) else None


def _replace(lines, idx, new):
    for j in sorted(idx[1:], reverse=True):
        del lines[j]
    lines[idx[0]:idx[0] + 1] = new


# ---- rules -----------------------------------------------------------------
def r_leave(lines, i):
    """mov rsp, rbp ; pop rbp  ->  leave"""
    if not _is(lines[i], "mov", "rsp", "rbp"):
        return False
    j = _next(lines, i)
    if j is None or not _is(lines[j], "pop", "rbp"):
        return False
    _replace(lines, [i, j], [I("leave")])
    return True


def r_jmp_next(lines, i):
    """A jump to the label that comes right after it does nothing."""
    if not _is(lines[i], "jmp"):
        return False
    target = lines[i].args[0]
    for k in lines[i + 1:]:
        if k.kind in ("comment", "blank"):
            continue
        if k.kind == "label":
            if k.text == target:
                del lines[i]
                return True
            continue
        return False
    return False


def r_reload(lines, i):
    """Store a register, then load the same slot straight back: drop the load."""
    st = lines[i]
    if st.kind != "instr" or len(st.args) != 2:
        return False
    if st.text == "mov" and st.args[1] == "eax" and st.args[0].startswith("dword ptr "):
        load = I("mov", "eax", st.args[0])
    elif st.text == "movss" and st.args[1] == "xmm0" and st.args[0].startswith("dword ptr "):
        load = I("movss", "xmm0", st.args[0])
    else:
        return False
    if not pure_mem(_SIZED.match(st.args[0]).group(2)):
        return False
    j = _next(lines, i)
    if j is None or lines[j] != load:
        return False
    del lines[j]
    return True


_JCC = {"setl": "jl", "setg": "jg", "setle": "jle", "setge": "jge", "sete": "je",
        "setne": "jne", "setb": "jb", "seta": "ja", "setbe": "jbe", "setae": "jae"}
_JCC_INV = {"setl": "jge", "setg": "jle", "setle": "jg", "setge": "jl", "sete": "jne",
            "setne": "je", "setb": "jae", "seta": "jbe", "setbe": "ja", "setae": "jb"}


def r_fuse_branch(lines, i):
    """cmp ; setcc al ; movzx eax, al ; test eax, eax ; jz L  ->  cmp ; jncc L"""
    if lines[i].kind != "instr" or lines[i].text not in ("cmp", "ucomiss"):
        return False
    idx = _run(lines, i, 5)
    if not idx:
        return False
    _, s, m, t, j = (lines[k] for k in idx)
    if not (s.kind == "instr" and s.text in _JCC and s.args == ("al",) and _is(m, "movzx", "eax", "al")
            and _is(t, "test", "eax", "eax") and j.kind == "instr" and j.text in ("jz", "jnz")):
        return False
    if lines[i].text == "ucomiss" and s.text not in ("seta", "setae"):
        return False
    if not dead_after(lines, idx[4], "rax"):
        return False
    table = _JCC_INV if j.text == "jz" else _JCC
    _replace(lines, idx[1:], [I(table[s.text], j.args[0])])
    return True


def r_push_pop(lines, i):
    """push rax ; load eax <- simple ; mov ecx, eax ; pop rax   ->   load ecx <- simple"""
    if not _is(lines[i], "push", "rax"):
        return False
    idx = _run(lines, i, 4)
    if not idx:
        return False
    _, ld, mv, po = (lines[k] for k in idx)
    if not (ld.kind == "instr" and ld.text in ("mov", "movsx", "movzx") and len(ld.args) == 2
            and ld.args[0] == "eax" and _simple_src(ld.args[1])
            and _is(mv, "mov", "ecx", "eax") and _is(po, "pop", "rax")):
        return False
    _replace(lines, idx, [I(ld.text, "ecx", ld.args[1])])
    return True


def r_push_pop_float(lines, i):
    """Same idea for floats: keep the right operand in xmm1 instead of spilling the left."""
    if not _is(lines[i], "sub", "rsp", "8"):
        return False
    head = _run(lines, i, 2)
    if not head or not _is(lines[head[1]], "movss", "dword ptr [rsp]", "xmm0"):
        return False
    cur, mid = head[1], []
    for _ in range(4):
        j = _next(lines, cur)
        if j is None:
            return False
        if _is(lines[j], "movaps", "xmm1", "xmm0"):
            break
        mid.append(j)
        cur = j
    else:
        return False
    tail = _run(lines, j, 3)
    if not (1 <= len(mid) <= 3 and tail and _is(lines[tail[1]], "movss", "xmm0", "dword ptr [rsp]")
            and _is(lines[tail[2]], "add", "rsp", "8")):
        return False
    for k in mid:
        if _mentions(lines[k], "rsp") or _mentions(lines[k], "xmm1"):
            return False
    last = lines[mid[-1]]
    if last.text not in ("movss", "movd", "cvtsi2ss") or last.args[0] != "xmm0":
        return False
    if any(_mentions(lines[k], "xmm0") for k in mid[:-1]) or _WORD["xmm0"].search(" ".join(last.args[1:])):
        return False
    lines[mid[-1]] = I(last.text, "xmm1", *last.args[1:])
    for k in sorted(head + tail, reverse=True):
        del lines[k]
    return True


_ALU = ("add", "sub", "imul", "cmp")


def r_fold_alu(lines, i):
    """mov ecx, SRC ; op eax, ecx  ->  op eax, SRC   (SRC an immediate or a 32 bit slot)"""
    l = lines[i]
    if not (_is(l, "mov") and len(l.args) == 2 and l.args[0] == "ecx"):
        return False
    j = _next(lines, i)
    if j is None or not (lines[j].kind == "instr" and lines[j].text in _ALU and lines[j].args == ("eax", "ecx")):
        return False
    u, src = lines[j], l.args[1]
    v = _int(src)
    if v is not None:
        v = _imm32(v)
        if v is None:
            return False
        new = I("imul", "eax", "eax", v) if u.text == "imul" else I(u.text, "eax", v)
    elif src.startswith("dword ptr ") and pure_mem(src[len("dword ptr "):]):
        new = I(u.text, "eax", src)
    else:
        return False
    if not dead_after(lines, j, "rcx"):
        return False
    _replace(lines, [i, j], [new])
    return True


def r_fold_float(lines, i):
    """movss xmm1, [slot] ; op xmm0, xmm1  ->  op xmm0, [slot]"""
    l = lines[i]
    if not (_is(l, "movss") and l.args[0] == "xmm1" and l.args[1].startswith("dword ptr ")
            and pure_mem(l.args[1][len("dword ptr "):])):
        return False
    j = _next(lines, i)
    if j is None or not (lines[j].kind == "instr" and lines[j].args == ("xmm0", "xmm1")
                         and lines[j].text in ("addss", "subss", "mulss", "divss", "ucomiss")):
        return False
    if not dead_after(lines, j, "xmm1"):
        return False
    _replace(lines, [i, j], [I(lines[j].text, "xmm0", l.args[1])])
    return True


def r_zero_frame(lines, i):
    """Zeroing a small frame with plain stores beats setting up rep stosq."""
    idx = _run(lines, i, 4)
    if not idx:
        return False
    a, b, c, d = (lines[k] for k in idx)
    if not (_is(a, "mov", "rdi", "rsp") and _is(b, "mov") and b.args[0] == "ecx"
            and _is(c, "xor", "eax", "eax") and _is(d, "rep", "stosq")):
        return False
    k = _int(b.args[1])
    if k is None or not 1 <= k <= 4:
        return False
    stores = [I("mov", f"qword ptr [rsp + {8 * n}]" if n else "qword ptr [rsp]", 0) for n in range(k)]
    _replace(lines, idx, stores)
    return True


def r_index(lines, i):
    """Array element addressing without the push and pop around the index."""
    l = lines[i]
    if not (_is(l, "lea") and l.args[0] == "rax" and pure_mem(l.args[1])):
        return False
    idx = _run(lines, i, 3)
    if not idx or not _is(lines[idx[1]], "push", "rax"):
        return False
    ld_i = idx[2]
    ld = lines[ld_i]
    if not (ld.kind == "instr" and ld.text in ("mov", "movsx", "movzx") and len(ld.args) == 2
            and ld.args[0] == "eax" and _simple_src(ld.args[1])):
        return False
    const = _int(ld.args[1]) if ld.text == "mov" else None
    if const is not None and const < 0:
        return False
    cur = ld_i
    ext = _take(lines, cur, lambda x: _is(x, "movsxd", "rax", "eax"))
    cur = ext if ext is not None else cur
    mul = _take(lines, cur, lambda x: x.kind == "instr" and x.text == "imul" and len(x.args) == 3
                and x.args[:2] == ("rax", "rax") and _int(x.args[2]) is not None)
    cur = mul if mul is not None else cur
    pop = _take(lines, cur, lambda x: _is(x, "pop", "rcx"))
    if pop is None:
        return False
    add = _take(lines, pop, lambda x: _is(x, "add", "rax", "rcx"))
    if add is None:
        return False
    used = [k for k in (i, idx[1], ld_i, ext, mul, pop, add) if k is not None]
    if const is not None:
        scale = _int(lines[mul].args[2]) if mul is not None else 1
        new = [I("lea", "rax", offset_mem(l.args[1], const * scale))]
    else:
        new = [lines[ld_i]] + [lines[k] for k in (ext, mul) if k is not None] + \
              [I("lea", "rcx", l.args[1]), I("add", "rax", "rcx")]
    _replace(lines, used, new)
    return True


def r_lea(lines, i):
    """Fold a constant offset or the memory access itself into a preceding lea."""
    l = lines[i]
    if not (_is(l, "lea") and l.args[0] == "rax" and pure_mem(l.args[1])):
        return False
    j = _next(lines, i)
    if j is None or lines[j].kind != "instr":
        return False
    n, m = lines[j], l.args[1]
    if n.text == "add" and len(n.args) == 2 and n.args[0] == "rax" and _int(n.args[1]) is not None:
        _replace(lines, [i, j], [I("lea", "rax", offset_mem(m, _int(n.args[1])))])
        return True
    if n.text not in ("mov", "movsx", "movzx", "movss") or len(n.args) != 2:
        return False
    dst, src = n.args
    if src.endswith(" ptr [rax]"):
        if dst == "eax" or (dst == "xmm0" and dead_after(lines, j, "rax")):
            _replace(lines, [i, j], [I(n.text, dst, src.replace("[rax]", m))])
            return True
    elif dst.endswith(" ptr [rax]"):
        if not _WORD["rax"].search(src) and dead_after(lines, j, "rax"):
            _replace(lines, [i, j], [I(n.text, dst.replace("[rax]", m), src)])
            return True
    return False


def r_store_via_stack(lines, i):
    """Value saved on the stack while the target address is built, but the address is simple."""
    l = lines[i]
    # integer: push rax|IMM ; lea rax, M ; pop rcx ; mov X ptr [rax], cl|cx|ecx
    if _is(l, "push") and len(l.args) == 1 and (l.args[0] == "rax" or _int(l.args[0]) is not None):
        idx = _run(lines, i, 4)
        if not idx:
            return False
        _, lea, po, st = (lines[k] for k in idx)
        if not (_is(lea, "lea") and lea.args[0] == "rax" and pure_mem(lea.args[1]) and _is(po, "pop", "rcx")
                and st.kind == "instr" and st.text == "mov" and len(st.args) == 2):
            return False
        m = _STORE_RAX.match(st.args[0])
        if not m or st.args[1] not in ("cl", "cx", "ecx"):
            return False
        if not (dead_after(lines, idx[3], "rax") and dead_after(lines, idx[3], "rcx")):
            return False
        if l.args[0] == "rax":
            value = _INT_REG[m.group(1)]
        else:
            value = _int(l.args[0]) & _MASK[m.group(1)]
            if m.group(1) == "dword":
                value = _imm32(value)
        _replace(lines, idx, [I("mov", f"{m.group(1)} ptr {lea.args[1]}", value)])
        return True
    # float: sub rsp,8 ; movss [rsp],xmm0 ; lea rax,M ; movss xmm0,[rsp] ; add rsp,8 ; movss [rax],xmm0
    if _is(l, "sub", "rsp", "8"):
        idx = _run(lines, i, 6)
        if not idx:
            return False
        a, b, lea, ld, ad, st = (lines[k] for k in idx)
        if not (_is(b, "movss", "dword ptr [rsp]", "xmm0") and _is(lea, "lea") and lea.args[0] == "rax"
                and pure_mem(lea.args[1]) and _is(ld, "movss", "xmm0", "dword ptr [rsp]")
                and _is(ad, "add", "rsp", "8") and _is(st, "movss", "dword ptr [rax]", "xmm0")):
            return False
        if not dead_after(lines, idx[5], "rax"):
            return False
        _replace(lines, idx, [I("movss", f"dword ptr {lea.args[1]}", "xmm0")])
        return True
    return False


def r_push_imm(lines, i):
    """mov eax, IMM ; push rax  ->  push IMM"""
    l = lines[i]
    if not (_is(l, "mov") and len(l.args) == 2 and l.args[0] == "eax"):
        return False
    v = _int(l.args[1])
    if v is None or not 0 <= v <= (1 << 31) - 1:
        return False
    j = _next(lines, i)
    if j is None or not _is(lines[j], "push", "rax") or not dead_after(lines, j, "rax"):
        return False
    _replace(lines, [i, j], [I("push", l.args[1])])
    return True


def r_store_imm(lines, i):
    """mov eax, IMM ; mov X ptr [slot], eax  ->  mov X ptr [slot], IMM"""
    l = lines[i]
    if not (_is(l, "mov") and len(l.args) == 2 and l.args[0] == "eax"):
        return False
    v = _int(l.args[1])
    if v is None or not 0 <= v <= (1 << 32) - 1:
        return False
    j = _next(lines, i)
    if j is None or not (lines[j].kind == "instr" and lines[j].text == "mov" and len(lines[j].args) == 2):
        return False
    dst, src = lines[j].args
    m = _SIZED.match(dst)
    if not (m and m.group(1) and pure_mem(m.group(2))):
        return False
    size = m.group(1).split()[0]
    if size not in _INT_REG or src != _INT_REG[size] or not dead_after(lines, j, "rax"):
        return False
    value = v & _MASK[size]
    if size == "dword":
        value = _imm32(value)
    _replace(lines, [i, j], [I("mov", dst, value)])
    return True


RULES = (
    ("leave", r_leave),
    ("jmp_to_next_label", r_jmp_next),
    ("redundant_reload", r_reload),
    ("push_pop_int", r_push_pop),
    ("push_pop_float", r_push_pop_float),
    ("fold_operand", r_fold_alu),
    ("fold_float_operand", r_fold_float),
    ("fuse_compare_branch", r_fuse_branch),
    ("small_frame_zeroing", r_zero_frame),
    ("array_index", r_index),
    ("fold_address", r_lea),
    ("direct_store", r_store_via_stack),
    ("push_immediate", r_push_imm),
    ("store_immediate", r_store_imm),
)