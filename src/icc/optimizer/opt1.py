"""Optimizer 1: machine independent optimization of the assembly.

Works on the text from code generation 2, one function at a time, and only
does things that would be valid for any target: constant folding and
propagation, redundant load and store removal, copy propagation, folding of
branches whose outcome is known, removal of push and pop pairs, dead code and
dead store elimination, jump threading and unreachable code removal.

The facts it needs come from `flow.py` (liveness, frame slots, basic blocks)
and `x86.py` (what each instruction reads and writes). A function containing
anything outside that model is left exactly as it was.
"""
from collections import Counter

from ..codegen.asm import AsmLine
from ..codegen.peephole import I
from .flow import analyze, dead_defs, header_params, match_pop, split_functions
from .x86 import Imm, Mem, Reg, effects, parse_operand

M32, M64 = 0xFFFFFFFF, (1 << 64) - 1
_FAM32 = {"rax": "eax", "rcx": "ecx", "rdx": "edx", "rbx": "ebx", "rsi": "esi", "rdi": "edi"}


def s32(v):
    v &= M32
    return v - (1 << 32) if v >> 31 else v


def fam32(fam):
    return _FAM32.get(fam) or (fam + "d" if fam.startswith("r") else None)


def alu32(op, a, b):
    if op == "add":
        r = a + b
    elif op == "sub":
        r = a - b
    elif op == "and":
        r = a & b
    elif op == "or":
        r = a | b
    elif op == "xor":
        r = a ^ b
    else:                                   # imul
        r = s32(a) * s32(b)
    return r & M32


def eval_cc(op, flags):
    """Outcome of a conditional jump given known flags, or None."""
    kind, a, b = flags
    if kind == "sub":
        r = (a - b) & M32
        zf, sf, cf = r == 0, bool(r >> 31), a < b
        of = bool(((a ^ b) & (a ^ r)) >> 31)
    else:
        r = a & b
        zf, sf, cf, of = r == 0, bool(r >> 31), False, False
    table = {"jz": zf, "je": zf, "jnz": not zf, "jne": not zf, "jl": sf != of, "jge": sf == of,
             "jle": zf or sf != of, "jg": not zf and sf == of, "jb": cf, "jae": not cf,
             "jbe": cf or zf, "ja": not cf and not zf, "js": sf, "jns": not sf}
    return table.get(op)


# ---- knowledge about values inside one basic block --------------------------
class State:
    def __init__(self, an):
        self.an = an
        self.regs = {}          # family -> known 64 bit value
        self.mem = {}           # memory key -> known 32 bit value
        self.same = {}          # memory key -> family whose low 32 bits equal that memory
        self.stack = []         # known values of pushed slots (None = unknown)
        self.flags = None       # ("sub" | "and", a, b) from the last cmp / test

    def key(self, m):
        if m.size != 4:
            return None
        c = self.an.frame.classify(m)
        if c[0] == "slot":
            return ("s", c[1])
        if c[0] == "global":
            return ("g", c[1], c[2])
        return None

    def val(self, o, bits=32):
        if isinstance(o, Imm):
            return o.value & (M32 if bits == 32 else M64)
        if isinstance(o, Reg):
            v = self.regs.get(o.fam)
            if v is None or o.bits == 128:
                return None
            return v if o.bits == 64 else v & ((1 << o.bits) - 1)
        if isinstance(o, Mem):
            k = self.key(o)
            return self.mem.get(k) if k else None
        return None

    def _drop_globals(self, sym=None):
        for k in [k for k in list(self.mem) + list(self.same) if k[0] == "g" and (sym is None or k[1] == sym)]:
            self.mem.pop(k, None)
            self.same.pop(k, None)

    def apply(self, line):
        e = effects(line)
        op = line.text
        a = [parse_operand(x) for x in line.args]
        d = a[0] if a else None
        s = a[1] if len(a) > 1 else None
        reg_new, mem_new, same_new, flags_new = {}, {}, None, None
        if op == "mov" and len(a) == 2:
            if isinstance(d, Reg) and d.bits in (32, 64):
                v = self.val(s, d.bits)
                if v is not None:
                    reg_new[d.fam] = v
                if isinstance(s, Mem) and d.bits == 32 and self.key(s):
                    same_new = (self.key(s), d.fam)
            elif isinstance(d, Mem) and self.key(d):
                v = self.val(s, 32)
                if v is not None:
                    mem_new[self.key(d)] = v
                if isinstance(s, Reg) and s.bits == 32:
                    same_new = (self.key(d), s.fam)
        elif op == "movss" and len(a) == 2:
            if isinstance(d, Reg) and isinstance(s, Mem) and self.key(s):
                same_new = (self.key(s), d.fam)
            elif isinstance(d, Mem) and isinstance(s, Reg) and self.key(d):
                same_new = (self.key(d), s.fam)
        elif op in ("movsx", "movzx") and isinstance(d, Reg) and d.bits == 32 and isinstance(s, Reg):
            x = self.val(s)
            if x is not None:
                if op == "movsx" and x >> (s.bits - 1):
                    x |= M32 ^ ((1 << s.bits) - 1)
                reg_new[d.fam] = x & M32
        elif op == "movsxd" and isinstance(d, Reg) and isinstance(s, Reg) and s.bits == 32:
            x = self.val(s)
            if x is not None:
                reg_new[d.fam] = (x | (M64 ^ M32)) if x >> 31 else x
        elif op in ("add", "sub", "and", "or", "xor", "imul") and len(a) == 2 and isinstance(d, Reg) and d.bits == 32:
            if op in ("xor", "sub") and d == s:
                reg_new[d.fam] = 0
            else:
                x, y = self.val(d), self.val(s)
                if x is not None and y is not None:
                    reg_new[d.fam] = alu32(op, x, y)
        elif op == "imul" and len(a) == 3 and isinstance(a[2], Imm):
            y = self.val(a[1])
            if y is not None:
                reg_new[d.fam] = alu32("imul", y, a[2].value & M32)
        elif op in ("neg", "not", "inc", "dec") and isinstance(d, Reg) and d.bits == 32:
            x = self.val(d)
            if x is not None:
                reg_new[d.fam] = {"neg": -x, "not": ~x, "inc": x + 1, "dec": x - 1}[op] & M32
        elif op in ("shl", "shr", "sar") and isinstance(d, Reg) and d.bits == 32 and isinstance(s, Imm):
            x, c = self.val(d), s.value & 31
            if x is not None:
                reg_new[d.fam] = {"shl": x << c, "shr": x >> c, "sar": s32(x) >> c}[op] & M32
        elif op == "cdq":
            x = self.regs.get("rax")
            if x is not None:
                reg_new["rdx"] = M32 if (x & M32) >> 31 else 0
        elif op in ("cmp", "test") and len(a) == 2:
            x, y = self.val(d), self.val(s)
            if x is not None and y is not None:
                flags_new = ("sub" if op == "cmp" else "and", x, y)
        elif op == "push":
            self.stack.append(self.val(d, 64) if isinstance(d, (Reg, Imm)) else None)
        elif op == "pop":
            v = self.stack.pop() if self.stack else None
            if v is not None and isinstance(d, Reg):
                reg_new[d.fam] = v
        elif op in ("sub", "add") and isinstance(d, Reg) and d.fam == "rsp" and isinstance(s, Imm):
            n = s.value // 8
            if op == "sub":
                self.stack.extend([None] * n)
            else:
                del self.stack[max(len(self.stack) - n, 0):]
        # invalidate everything this instruction overwrites
        for f in e.writes | e.partial:
            self.regs.pop(f, None)
            for k in [k for k, v in self.same.items() if v == f]:
                del self.same[k]
        if e.kind == "call":
            self._drop_globals()
        for m in e.mem_w:
            c = self.an.frame.classify(m)
            if c[0] == "slot":
                self.mem.pop(("s", c[1]), None)
                self.same.pop(("s", c[1]), None)
            elif c[0] == "global":
                self._drop_globals(c[1])
            else:
                self._drop_globals()
        if e.flags_w:
            self.flags = None
        self.regs.update(reg_new)
        self.mem.update(mem_new)
        if same_new:
            self.same[same_new[0]] = same_new[1]
        if flags_new:
            self.flags = flags_new


# ---- pass 1: value tracking -------------------------------------------------
def _zero_end(an):
    """Line index right after the frame zeroing in the entry block, or None."""
    lines, entry = an.lines, an.blocks[0].instrs
    seen_sub = False
    for k, i in enumerate(entry):
        l = lines[i]
        if l.text == "sub" and l.args and l.args[0] == "rsp":
            seen_sub = True
            continue
        if not seen_sub:
            continue
        zero = (l.text == "mov" and l.args[0].startswith("qword ptr [rsp") and l.args[1] == "0") or \
            (l.text, l.args) in (("mov", ("rdi", "rsp")), ("xor", ("eax", "eax")), ("rep", ("stosq",))) or \
            (l.text == "mov" and l.args[0] == "ecx")
        if not zero:
            return i
    return None


def value_pass(region, params):
    an = analyze(region, params)
    stats = Counter()
    if an is None:
        return region, stats
    lines, effs = an.lines, an.effs
    blk_of = {i: b for b, blk in enumerate(an.blocks) for i in blk.instrs}
    pending, out = {}, []
    zero_at = _zero_end(an)
    for b, blk in enumerate(an.blocks):
        st = State(an)
        for i in blk.idx:
            l = lines[i]
            if l.kind != "instr":
                out.append(l)
                continue
            if b == 0 and i == zero_at:
                for off, sl in an.frame.slots.items():
                    if not sl.param and sl.size == 4 and off not in an.frame.escaped:
                        st.mem[("s", off)] = 0
            if i in pending:
                new = pending.pop(i)
            else:
                new = _rewrite(i, l, an, st, blk, pending, stats)
            for nl in new:
                st.apply(nl)
            out.extend(new)
    return out, stats


def _imm(v):
    return str(s32(v))


def _rewrite(i, l, an, st, blk, pending, stats):
    op, e = l.text, an.effs[i]
    a = [parse_operand(x) for x in l.args]
    d = a[0] if a else None
    s = a[1] if len(a) > 1 else None
    live = an.live_after[i]
    flags_dead = "flags" not in live
    keep = [l]

    if e.kind == "cjump" and st.flags is not None:
        taken = eval_cc(op, st.flags)
        if taken is not None:
            stats["branch_folding"] += 1
            return [I("jmp", e.target)] if taken else []

    if op == "mov" and len(a) == 2:
        if isinstance(d, Reg) and d.bits == 32 and isinstance(s, Mem) and st.key(s):
            k = st.key(s)
            if k in st.mem:
                stats["store_to_load"] += 1
                return [I("mov", d.text, st.mem[k])]
            if st.same.get(k) == d.fam:
                stats["redundant_load"] += 1
                return []
            src = st.same.get(k)
            if src and not src.startswith("xmm") and fam32(src):
                stats["copy_propagation"] += 1
                return [I("mov", d.text, fam32(src))]
        if isinstance(d, Reg) and d.bits == 32 and isinstance(s, Reg) and s.bits == 32 and st.val(s) is not None:
            stats["constant_propagation"] += 1
            return [I("mov", d.text, st.val(s))]
        if isinstance(d, Reg) and d.bits == 32 and isinstance(s, Imm) and st.regs.get(d.fam) == s.value & M32:
            stats["redundant_load"] += 1
            return []
        if isinstance(d, Mem) and st.key(d):
            k = st.key(d)
            if isinstance(s, Imm) and st.mem.get(k) == s.value & M32:
                stats["redundant_store"] += 1
                return []
            if isinstance(s, Reg) and s.bits == 32 and (st.same.get(k) == s.fam or
                                                       (st.val(s) is not None and st.mem.get(k) == st.val(s))):
                stats["redundant_store"] += 1
                return []
        return keep
    if op == "movss" and isinstance(d, Reg) and isinstance(s, Mem) and st.key(s) and st.same.get(st.key(s)) == d.fam:
        stats["redundant_load"] += 1
        return []
    if op == "movss" and isinstance(d, Mem) and isinstance(s, Reg) and st.key(d) and st.same.get(st.key(d)) == s.fam:
        stats["redundant_store"] += 1
        return []

    if op in ("movsx", "movzx") and isinstance(d, Reg) and d.bits == 32 and isinstance(s, Reg):
        x = st.val(s)
        if x is not None:
            if op == "movsx" and x >> (s.bits - 1):
                x |= M32 ^ ((1 << s.bits) - 1)
            stats["constant_folding"] += 1
            return [I("mov", d.text, x & M32)]
    if op == "movsxd" and isinstance(d, Reg) and isinstance(s, Reg) and s.bits == 32:
        x = st.val(s)
        if x is not None:
            stats["constant_folding"] += 1
            return [I("mov", "rax" if d.fam == "rax" else d.text, s32(x))] if x >> 31 else [I("mov", fam32(d.fam), x)]

    if op in ("add", "sub", "and", "or", "xor", "imul", "cmp", "test") and len(a) == 2 \
            and isinstance(d, Reg) and d.bits == 32:
        x, y = st.val(d), st.val(s)
        if op in ("xor", "sub") and d == s:
            return keep
        if x is not None and y is not None and op not in ("cmp", "test") and flags_dead:
            stats["constant_folding"] += 1
            return [I("mov", d.text, alu32(op, x, y))]
        if isinstance(s, Imm) and flags_dead:
            if op in ("add", "sub") and s.value == 0:
                stats["algebraic"] += 1
                return []
        if y is not None and not isinstance(s, Imm) and s32(y) == y - ((y >> 31) << 32):
            stats["operand_to_immediate"] += 1
            if op == "imul":
                return [I("imul", d.text, d.text, _imm(y))]
            return [I(op, d.text, _imm(y))]
        return keep
    if op == "imul" and len(a) == 3 and isinstance(a[2], Imm) and isinstance(d, Reg) and d.bits == 32:
        k = a[2].value
        if k == 1 and d == a[1] and flags_dead:
            stats["algebraic"] += 1
            return []
        if k == 0 and flags_dead:
            stats["algebraic"] += 1
            return [I("mov", d.text, 0)]
        y = st.val(a[1])
        if y is not None and flags_dead:
            stats["constant_folding"] += 1
            return [I("mov", d.text, alu32("imul", y, k & M32))]
        return keep
    if op in ("neg", "not", "inc", "dec") and isinstance(d, Reg) and d.bits == 32 and flags_dead:
        x = st.val(d)
        if x is not None:
            stats["constant_folding"] += 1
            return [I("mov", d.text, {"neg": -x, "not": ~x, "inc": x + 1, "dec": x - 1}[op] & M32)]
    if op in ("idiv", "div") and isinstance(d, Reg) and d.bits == 32:
        n_lo, n_hi, dv = st.regs.get("rax"), st.regs.get("rdx"), st.val(d)
        if None not in (n_lo, n_hi, dv) and dv != 0:
            n = ((n_hi & M32) << 32) | (n_lo & M32)
            if op == "idiv":
                n = n - (1 << 64) if n >> 63 else n
                dd = s32(dv)
                q = abs(n) // abs(dd) * (1 if (n < 0) == (dd < 0) else -1)
                r = n - q * dd
                ok = -(1 << 31) <= q < (1 << 31)
            else:
                q, r = divmod(n, dv)
                ok = q <= M32
            if ok:
                stats["constant_folding"] += 1
                return [I("mov", "eax", q & M32), I("mov", "edx", r & M32)]

    if op == "push" and isinstance(d, (Reg, Imm)):
        j = match_pop(an, i, blk)
        if j is not None:
            pop = parse_operand(an.lines[j].args[0])
            val = st.val(d, 64)
            src_fam = d.fam if isinstance(d, Reg) else None
            if isinstance(pop, Reg) and pop.bits == 64:
                if pop.fam not in an.live_after[j]:
                    pending[j] = []
                    stats["spill_elimination"] += 1
                    return []
                if val is not None and 0 <= val <= M32:
                    pending[j] = [I("mov", fam32(pop.fam), val)]
                    stats["spill_elimination"] += 1
                    return []
                if src_fam and not any(src_fam in (an.effs[k].writes | an.effs[k].partial)
                                       for k in blk.instrs if i < k < j):
                    pending[j] = [] if pop.fam == src_fam else [I("mov", pop.text, d.text)]
                    stats["spill_elimination"] += 1
                    return []
    return keep


# ---- pass 2: dead code ------------------------------------------------------
def dce_pass(region, params):
    an = analyze(region, params)
    stats = Counter()
    if an is None:
        return region, stats
    dead = {i for i in an.effs if dead_defs(an, i)}
    if not dead:
        return region, stats
    stats["dead_code"] += len(dead)
    return [l for i, l in enumerate(region) if i not in dead], stats


# ---- pass 3: jumps and unreachable code ------------------------------------
_INVERT = {"jz": "jnz", "jnz": "jz", "je": "jne", "jne": "je", "jl": "jge", "jge": "jl", "jle": "jg",
           "jg": "jle", "jb": "jae", "jae": "jb", "jbe": "ja", "ja": "jbe", "js": "jns", "jns": "js"}


def _unreachable(region, params, stats):
    an = analyze(region, params)
    if an is None:
        return None
    seen, todo = set(), [0]
    while todo:
        b = todo.pop()
        if b not in seen:
            seen.add(b)
            todo.extend(an.blocks[b].succ)
    dead = {i for b, blk in enumerate(an.blocks) if b not in seen for i in blk.idx}
    if not dead:
        return None
    stats["unreachable_code"] += sum(1 for i in dead if region[i].kind == "instr")
    return [l for i, l in enumerate(region) if i not in dead]


def _thread(region, params, stats):
    an = analyze(region, params)
    if an is None:
        return None
    lines = list(region)
    for i, e in an.effs.items():
        if e.kind not in ("jump", "cjump"):
            continue
        target, seen = e.target, set()
        while target not in seen:
            seen.add(target)
            blk = an.blocks[an.block_of_label[target]]
            if len(blk.instrs) == 1 and an.effs[blk.instrs[0]].kind == "jump":
                target = an.effs[blk.instrs[0]].target
            else:
                break
        if target != e.target:
            lines[i] = I(lines[i].text, target)
            stats["jump_threading"] += 1
            return lines
    return None


def _next_code(lines, i):
    j = i + 1
    while j < len(lines) and lines[j].kind in ("comment", "blank"):
        j += 1
    return j if j < len(lines) else None


def _invert(region, params, stats):
    for i, l in enumerate(region):
        if l.kind == "instr" and l.text in _INVERT:
            j = _next_code(region, i)
            if j is None or not (region[j].kind == "instr" and region[j].text == "jmp"):
                continue
            k = j + 1
            while k < len(region) and region[k].kind in ("comment", "blank", "label"):
                if region[k].kind == "label" and region[k].text == l.args[0]:
                    stats["branch_inversion"] += 1
                    new = list(region)
                    new[i] = I(_INVERT[l.text], region[j].args[0])
                    del new[j]
                    return new
                k += 1
    return None


def _jump_to_next(region, params, stats):
    for i, l in enumerate(region):
        if l.kind == "instr" and l.text == "jmp":
            k = i + 1
            while k < len(region) and region[k].kind in ("comment", "blank", "label"):
                if region[k].kind == "label" and region[k].text == l.args[0]:
                    stats["jump_to_next"] += 1
                    return region[:i] + region[i + 1:]
                k += 1
    return None


def _unused_labels(region, params, stats):
    used = set()
    for l in region:
        if l.kind == "instr" and (l.text == "jmp" or l.text in _INVERT):
            used.add(l.args[0])
    dead = [i for i, l in enumerate(region) if l.kind == "label" and l.text.startswith(".L") and l.text not in used]
    if not dead:
        return None
    stats["unused_labels"] += len(dead)
    return [l for i, l in enumerate(region) if i not in set(dead)]


def jump_pass(region, params):
    stats = Counter()
    while True:
        for step in (_unreachable, _thread, _invert, _jump_to_next, _unused_labels):
            new = step(region, params, stats)
            if new is not None:
                region = new
                break
        else:
            return region, stats


# ---- driver -----------------------------------------------------------------
def optimize(lines):
    """Returns (new lines, Counter of what was done)."""
    lines = list(lines)
    stats = Counter()
    for a, b in reversed(split_functions(lines)):
        params = header_params(lines, a)
        region = lines[a:b]
        for _ in range(30):
            progressed = 0
            for fn in (value_pass, dce_pass, jump_pass):
                region, got = fn(region, params)
                stats.update(got)
                progressed += sum(got.values())
            if not progressed:
                break
        lines[a:b] = region
    for k, l in enumerate(lines):
        if l.kind == "comment":
            lines.insert(k + 1, AsmLine("comment", "revised by icc optimizer 1 (machine independent)"))
            break
    return lines, stats