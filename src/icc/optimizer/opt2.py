"""Optimizer 2: tuning for x86-64 and for the CPU icc runs on.

Works on the output of optimizer 1. Everything here depends on the machine:
how many registers there are, which instructions are cheap, how code should
be aligned. The `CpuProfile` says which of those tricks apply.

  1. spill to registers:   push / pop pairs become moves to spare registers
  2. register promotion:   hot int32 locals and parameters live in callee saved registers
  3. fuse register ops:    mov eax, R / op eax, X / mov R, eax  ->  op R, X
  4. instruction selection: xor zeroing, shifts and lea for multiplies, shifts for
                           division by powers of two, mulss for divss by powers of two
  5. dependency breaking:  xorps before cvtsi2ss
  6. alignment:            function entries and loop heads
"""
import re
from collections import Counter

from ..codegen.asm import AsmLine
from ..codegen.peephole import I, _run
from .cpu import CpuProfile
from .flow import analyze, header_params, match_pop, split_functions
from .opt1 import fam32
from .x86 import Imm, Mem, Reg, parse_operand

PROMOTE_MIN_SCORE = 8      # weighted number of accesses before a variable earns a register


def _used_regs(an):
    """Registers the function really touches; calls and returns only model clobbers."""
    used = set()
    for e in an.effs.values():
        if e.kind not in ("call", "ret"):
            used |= e.reads | e.writes | e.partial
    return used


def _rebuild(region, edit=None, delete=(), before=None, after=None):
    out = []
    for i, l in enumerate(region):
        out.extend((before or {}).get(i, []))
        if i not in delete:
            out.append((edit or {}).get(i, l))
        out.extend((after or {}).get(i, []))
    return out


# ---- 1. spill to registers --------------------------------------------------
def _match_float(an, i, blk):
    """For `sub rsp, 8 ; movss [rsp], xmm0` at i: the (reload, add) pair that closes it."""
    lines, effs = an.lines, an.effs
    ins = [k for k in blk.instrs if k > i]
    if not ins or lines[ins[0]].text != "movss" or lines[ins[0]].args != ("dword ptr [rsp]", "xmm0"):
        return None
    depth = 0
    for n in range(1, len(ins)):
        k = ins[n]
        l = lines[k]
        if effs[k].kind != "plain" or l.text == "leave":
            return None
        if l.text == "push":
            depth += 1
        elif l.text == "pop":
            depth -= 1
            if depth < 0:
                return None
        elif l.text in ("sub", "add") and l.args[0] == "rsp":
            if depth == 0 and l.text == "add" and l.args[1] == "8" and n >= 2 and \
                    lines[ins[n - 1]].text == "movss" and lines[ins[n - 1]].args == ("xmm0", "dword ptr [rsp]"):
                return ins[n - 1], k
            m = int(l.args[1], 0) // 8
            depth += m if l.text == "sub" else -m
            if depth < 0:
                return None
        elif effs[k].stack:
            for a in l.args:
                o = parse_operand(a)
                if isinstance(o, Mem) and o.base == "rsp":
                    nxt = ins[n + 1] if n + 1 < len(ins) else None
                    is_reload = (depth == 0 and l.text == "movss" and l.args == ("xmm0", "dword ptr [rsp]")
                                 and nxt is not None and lines[nxt].text == "add" and lines[nxt].args == ("rsp", "8"))
                    if not is_reload and not (depth > 0 and 0 <= o.disp < 8 * depth):
                        return None
    return None


def spill_to_registers(region, params, profile):
    stats = Counter()
    an = analyze(region, params)
    if an is None:
        return region, stats
    used = _used_regs(an)
    gpr = [r for r in profile.scratch_gpr if r not in used]
    xmm = [r for r in profile.scratch_xmm if r not in used]
    pairs = []                                    # (lo, hi, kind, data)
    for blk in an.blocks:
        for i in blk.instrs:
            l = an.lines[i]
            if l.text == "push" and l.kind == "instr":
                j = match_pop(an, i, blk)
                if j is None or any(an.effs[k].kind == "call" for k in blk.instrs if i < k < j):
                    continue
                if isinstance(parse_operand(an.lines[j].args[0]), Reg):
                    pairs.append((i, j, "int", None))
            elif l.text == "sub" and l.args == ("rsp", "8"):
                m = _match_float(an, i, blk)
                if m and not any(an.effs[k].kind == "call" for k in blk.instrs if i < k < m[1]):
                    pairs.append((i, m[1], "float", m))
    edit, delete = {}, set()
    taken = []                                    # (lo, hi, register)
    for lo, hi, kind, data in sorted(pairs):
        pool = gpr if kind == "int" else xmm
        busy = {r for (a, b, r) in taken if a < hi and b > lo}
        reg = next((r for r in pool if r not in busy), None)
        if reg is None:
            continue
        taken.append((lo, hi, reg))
        stats["spill_to_register"] += 1
        if kind == "int":
            edit[lo] = I("mov", reg, an.lines[lo].args[0])
            edit[hi] = I("mov", an.lines[hi].args[0], reg)
        else:
            reload, add = data
            delete.update((lo, add))
            store = _run(an.lines, lo, 2)[1]
            edit[store] = I("movaps", reg, "xmm0")
            edit[reload] = I("movaps", "xmm0", reg)
    return _rebuild(region, edit, delete), stats


# ---- 2. register promotion --------------------------------------------------
def _legal(op, pos, n):
    if op in ("mov", "add", "sub", "and", "or", "xor", "cmp", "test"):
        return n == 2
    if op == "imul":
        return pos == 1 and n in (2, 3)
    if op in ("neg", "not", "inc", "dec", "idiv", "div", "shl", "shr", "sar"):
        return pos == 0
    return op in ("cvtsi2ss", "movsxd") and pos == 1


_RBP_NEG = re.compile(r"^(.*?)\[rbp - (\d+)\]$")
_LOCAL_NOTE = re.compile(r"^(local .+ at \[rbp - )(\d+)\]$")


def _loop_weights(an):
    lines, effs = an.lines, an.effs
    where = {l.text: i for i, l in enumerate(lines) if l.kind == "label"}
    spans = [(where[e.target], i) for i, e in effs.items()
             if e.kind in ("jump", "cjump") and e.target in where and where[e.target] < i]
    return {i: 8 ** min(sum(1 for lo, hi in spans if lo <= i <= hi), 3) for i in effs}


def promote_registers(region, params, profile):
    stats = Counter()
    an = analyze(region, params)
    if an is None:
        return region, stats
    lines, effs = an.lines, an.effs
    ins = sorted(effs)
    if len(ins) < 3 or lines[ins[0]].args != ("rbp",) or lines[ins[0]].text != "push" \
            or (lines[ins[1]].text, lines[ins[1]].args) != ("mov", ("rbp", "rsp")):
        return region, stats
    ret_fix = {}                                  # index to insert restores before
    for k, i in enumerate(ins):
        if effs[i].kind == "ret":
            p = ins[k - 1]
            if lines[p].text == "leave":
                ret_fix[p] = True
            elif k >= 2 and (lines[p].text, lines[p].args) == ("pop", ("rbp",)) \
                    and (lines[ins[k - 2]].text, lines[ins[k - 2]].args) == ("mov", ("rsp", "rbp")):
                ret_fix[ins[k - 2]] = True
            else:
                return region, stats
    used = _used_regs(an)
    free = [r for r in profile.callee_saved if r not in used]
    if not free:
        return region, stats
    weight = _loop_weights(an)
    cand = {}
    for i in ins:
        for pos, a in enumerate(lines[i].args):
            o = parse_operand(a)
            if isinstance(o, Mem) and o.base == "rbp" and o.index is None:
                c = an.frame.classify(o)
                if c[0] != "slot":
                    continue
                sl = an.frame.slots[c[1]]
                entry = cand.setdefault(c[1], {"score": 0, "ok": True, "sites": []})
                if sl.type not in ("int32", "uint32") or o.size != 4 or not _legal(lines[i].text, pos, len(lines[i].args)):
                    entry["ok"] = False
                entry["score"] += weight[i]
                entry["sites"].append((i, pos))
    chosen = sorted((off for off, c in cand.items() if c["ok"] and c["score"] >= PROMOTE_MIN_SCORE),
                    key=lambda off: -cand[off]["score"])[:len(free)]
    if not chosen:
        return region, stats
    sub_at = next((i for i in ins[2:5] if lines[i].text == "sub" and lines[i].args[0] == "rsp"), None)
    frame = int(lines[sub_at].args[1]) if sub_at is not None else 0
    zero_end = sub_at
    if sub_at is not None:
        k = ins.index(sub_at) + 1
        covered, rep = 0, None
        while k < len(ins):
            l = lines[ins[k]]
            if l.text == "mov" and l.args[0].startswith("qword ptr [rsp") and l.args[1] == "0":
                covered += 8
            elif (l.text, l.args) in (("mov", ("rdi", "rsp")), ("xor", ("eax", "eax"))):
                pass
            elif l.text == "mov" and l.args[0] == "ecx":
                rep = int(l.args[1], 0) * 8
            elif (l.text, l.args) == ("rep", ("stosq",)):
                covered += rep or 0
            else:
                break
            zero_end = ins[k]
            k += 1
        if covered != frame:
            return region, stats                  # prologue not in the shape we know
    elif any(sl for off, sl in an.frame.slots.items() if not sl.param):
        return region, stats
    regs = dict(zip(chosen, free))
    save = ((8 * len(chosen) + 15) // 16) * 16
    edit = {}
    sites = {site: off for off in chosen for site in cand[off]["sites"]}
    for i in ins:
        args = list(lines[i].args)
        for pos, a in enumerate(args):
            if (i, pos) in sites:
                args[pos] = fam32(regs[sites[(i, pos)]])
            else:
                m = _RBP_NEG.match(a)
                if m:
                    args[pos] = f"{m.group(1)}[rbp - {int(m.group(2)) + save}]"
        if tuple(args) != lines[i].args:
            edit[i] = AsmLine("instr", lines[i].text, tuple(args), lines[i].note)
    for i, l in enumerate(lines):
        if l.kind == "comment":
            m = _LOCAL_NOTE.match(l.text)
            if m:
                edit[i] = AsmLine("comment", f"{m.group(1)}{int(m.group(2)) + save}]")
    pro = []
    for n, off in enumerate(chosen):
        pro.append(I("mov", f"qword ptr [rbp - {8 * (n + 1)}]", regs[off]))
    for off in chosen:
        sl = an.frame.slots[off]
        if sl.param:
            pro.append(I("mov", fam32(regs[off]), f"dword ptr [rbp + {off}]"))
        else:
            pro.append(I("xor", fam32(regs[off]), fam32(regs[off])))
    after = {}
    if sub_at is not None:
        edit[sub_at] = I("sub", "rsp", frame + save)
        after[zero_end] = pro
    else:
        after[ins[1]] = [I("sub", "rsp", save)] + pro
    epi = [I("mov", regs[off], f"qword ptr [rbp - {8 * (n + 1)}]") for n, off in enumerate(chosen)]
    before = {i: epi for i in ret_fix}
    stats["register_promotion"] += len(chosen)
    return _rebuild(region, edit, (), before, after), stats


# ---- 3. fuse register operations -------------------------------------------
def _is32(o):
    return isinstance(o, Reg) and o.bits == 32 and o.fam != "rax"


def fuse_register_ops(region, params, profile):
    stats = Counter()
    an = analyze(region, params)
    if an is None:
        return region, stats
    lines = an.lines
    edit, delete, skip = {}, set(), set()
    for i in sorted(an.effs):
        if i in skip or lines[i].text != "mov" or lines[i].args[0] != "eax":
            continue
        r = parse_operand(lines[i].args[1])
        if not _is32(r):
            continue
        idx = _run(lines, i, 3) or _run(lines, i, 2)
        if not idx or any(k in skip for k in idx):
            continue
        second = lines[idx[1]]
        sargs = [parse_operand(a) for a in second.args]
        if len(idx) == 3:
            third = lines[idx[2]]
            ok = (third.text == "mov" and third.args == (r.text, "eax") and "rax" not in an.live_after[idx[2]]
                  and second.text in ("add", "sub", "and", "or", "xor") and len(sargs) == 2 and sargs[0].text == "eax"
                  and not (isinstance(sargs[1], Reg) and sargs[1].fam == "rax")
                  and not (isinstance(sargs[1], Mem) and "rax" in (sargs[1].base, sargs[1].index)))
            if ok:
                edit[idx[0]] = I(second.text, r.text, second.args[1])
                delete.update(idx[1:])
                skip.update(idx)
                stats["fused_register_op"] += 1
                continue
            if third.text == "mov" and third.args == (r.text, "eax") and second.text == "imul" and len(sargs) == 3 \
                    and second.args[:2] == ("eax", "eax") and "rax" not in an.live_after[idx[2]]:
                edit[idx[0]] = I("imul", r.text, r.text, second.args[2])
                delete.update(idx[1:])
                skip.update(idx)
                stats["fused_register_op"] += 1
                continue
        idx = idx[:2]
        second = lines[idx[1]]
        sargs = [parse_operand(a) for a in second.args]
        new = None
        if second.text == "cmp" and second.args[0] == "eax" and "rax" not in an.live_after[idx[1]] \
                and not (isinstance(sargs[1], Reg) and sargs[1].fam == "rax") \
                and not (isinstance(sargs[1], Mem) and "rax" in (sargs[1].base, sargs[1].index)):
            new = I("cmp", r.text, second.args[1])
        elif second.text == "test" and second.args == ("eax", "eax") and "rax" not in an.live_after[idx[1]]:
            new = I("test", r.text, r.text)
        elif second.text == "movsxd" and second.args == ("rax", "eax"):
            new = I("movsxd", "rax", r.text)
        elif second.text == "mov" and len(sargs) == 2 and second.args[1] == "eax" and "rax" not in an.live_after[idx[1]] \
                and ((isinstance(sargs[0], Mem) and sargs[0].size == 4 and "rax" not in (sargs[0].base, sargs[0].index))
                     or _is32(sargs[0])):
            new = I("mov", second.args[0], r.text)
        if new:
            edit[idx[0]] = new
            delete.add(idx[1])
            skip.update(idx)
            stats["fused_register_op"] += 1
    return _rebuild(region, edit, delete), stats


# ---- 4. instruction selection ----------------------------------------------
def _pow2(k):
    return k > 1 and k & (k - 1) == 0


def select_instructions(region, params, profile):
    stats = Counter()
    an = analyze(region, params)
    if an is None:
        return region, stats
    lines = an.lines
    edit, delete = {}, set()
    for i in sorted(an.effs):
        if i in delete or i in edit or ("seq", i) in edit:
            continue
        l = lines[i]
        live = an.live_after[i]
        flags_dead = "flags" not in live
        a = [parse_operand(x) for x in l.args]
        if l.text == "mov" and profile.zero_idiom and flags_dead and isinstance(a[0], Reg) and a[0].bits == 32 \
                and isinstance(a[1], Imm) and a[1].value == 0:
            edit[i] = I("xor", a[0].text, a[0].text)
            stats["zero_idiom"] += 1
        elif l.text == "cmp" and isinstance(a[0], Reg) and a[0].bits == 32 and isinstance(a[1], Imm) and a[1].value == 0:
            edit[i] = I("test", a[0].text, a[0].text)
            stats["test_instead_of_cmp"] += 1
        elif l.text == "imul" and len(a) == 3 and isinstance(a[2], Imm) and a[0] == a[1] and flags_dead:
            k, d = a[2].value, a[0]
            if _pow2(k):
                edit[i] = I("shl", d.text, k.bit_length() - 1)
                stats["shift_for_multiply"] += 1
            elif k in (3, 5, 9) and profile.fast_lea:
                r64 = d.fam
                edit[i] = I("lea", d.text, f"[{r64} + {r64}*{k - 1}]")
                stats["lea_for_multiply"] += 1
        elif l.text == "mov" and l.args[0] == "ecx" and isinstance(a[1], Imm) and _pow2(a[1].value) \
                and a[1].value <= 1 << 30:
            idx = _run(lines, i, 3)
            if not idx:
                continue
            mid, div = lines[idx[1]], lines[idx[2]]
            after = an.live_after[idx[2]]
            if "rcx" in after or "flags" in after:
                continue
            k, sh = a[1].value, a[1].value.bit_length() - 1
            if (mid.text, mid.args) == ("cdq", ()) and (div.text, div.args) == ("idiv", ("ecx",)) and "rdx" not in after:
                edit[("seq", idx[0])] = [mid, I("and", "edx", k - 1), I("add", "eax", "edx"), I("sar", "eax", sh)]
                delete.update(idx[1:])
                stats["division_by_shift"] += 1
            elif (mid.text, mid.args) == ("xor", ("edx", "edx")) and (div.text, div.args) == ("div", ("ecx",)):
                edit[("seq", idx[0])] = [I("mov", "edx", "eax"), I("and", "edx", k - 1), I("shr", "eax", sh)]
                delete.update(idx[1:])
                stats["division_by_shift"] += 1
        elif l.text == "mov" and l.args[0] == "eax" and isinstance(a[1], Imm):
            idx = _run(lines, i, 3)
            if not idx:
                continue
            mv, dv = lines[idx[1]], lines[idx[2]]
            if mv.text == "movd" and mv.args[1] == "eax" and dv.text == "divss" and dv.args[1] == mv.args[0] \
                    and dv.args[0] == "xmm0" and mv.args[0] not in an.live_after[idx[2]]:
                bits = a[1].value & 0xFFFFFFFF
                exp, man = (bits >> 23) & 0xFF, bits & 0x7FFFFF
                if man == 0 and 2 <= exp <= 252:
                    edit[idx[0]] = I("mov", "eax", (bits & 0x80000000) | ((254 - exp) << 23))
                    edit[idx[2]] = I("mulss", "xmm0", mv.args[0])
                    stats["mulss_for_divss"] += 1
    out = []
    for i, l in enumerate(region):
        if ("seq", i) in edit:
            out.extend(edit[("seq", i)])
            continue
        if i in delete:
            continue
        e = edit.get(i, l)
        if e is not None:
            out.append(e)
    return out, stats


# ---- 5. dependency breaking, 6. alignment -----------------------------------
def break_dependencies(region, params, profile):
    stats = Counter()
    if not profile.break_cvt_dependency:
        return region, stats
    out = []
    for l in region:
        if l.kind == "instr" and l.text == "cvtsi2ss":
            prev = next((p for p in reversed(out) if p.kind == "instr"), None)
            zero = I("xorps", l.args[0], l.args[0])
            if prev is None or (prev.text, prev.args) != (zero.text, zero.args):
                out.append(zero)
                stats["dependency_break"] += 1
        out.append(l)
    return out, stats


def align_loops(region, params, profile):
    stats = Counter()
    if not profile.align_loops:
        return region, stats
    where = {l.text: i for i, l in enumerate(region) if l.kind == "label"}
    heads = set()
    for i, l in enumerate(region):
        if l.kind == "instr" and (l.text == "jmp" or l.text.startswith("j")) and l.args[0] in where \
                and where[l.args[0]] < i:
            heads.add(where[l.args[0]])
    before = {h: [AsmLine("directive", "p2align", (str(profile.align_loops), "", str(profile.loop_max_skip)))]
              for h in heads}
    stats["loop_alignment"] += len(heads)
    return _rebuild(region, before=before), stats


# ---- driver -----------------------------------------------------------------
def optimize(lines, profile: CpuProfile):
    lines = list(lines)
    stats = Counter()
    for a, b in reversed(split_functions(lines)):
        params = header_params(lines, a)
        region = lines[a:b]
        for fn in (spill_to_registers, promote_registers, fuse_register_ops, select_instructions,
                   break_dependencies, align_loops):
            region, got = fn(region, params, profile)
            stats.update(got)
        lines[a:b] = region
        if profile.align_functions:
            lines.insert(a, AsmLine("directive", "p2align", (str(profile.align_functions),)))
            stats["function_alignment"] += 1
    for k, l in enumerate(lines):
        if l.kind == "comment":
            lines.insert(k + 1, AsmLine("comment", f"revised by icc optimizer 2 (tuned for {profile.name})"))
            break
    return lines, stats