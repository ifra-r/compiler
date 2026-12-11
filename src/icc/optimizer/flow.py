"""Per function analysis: frame slots, basic blocks and liveness.

Frame facts come from the comments code generation 1 writes:
    # function NAME(int32 a, float b) -> int32
    # local int32 i at [rbp - 4]
Scalar locals and parameters are "slots" that nothing but direct [rbp +- n]
accesses can reach (citu has no pointers), so their liveness is exact. Arrays
and structs are treated as opaque memory.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .x86 import RET_LIVE, Mem, Reg, Unknown, effects, parse_operand

SCALAR = {"char": 1, "int16": 2, "uint16": 2, "int32": 4, "uint32": 4, "float": 4}
_FUNC = re.compile(r"^function (\w+)\((.*)\) -> (\S+)")
_LOCAL = re.compile(r"^local (.+) (\S+) at \[rbp - (\d+)\]$")
_STOP_DIRECTIVES = ("globl", "bss", "section", "extern", "data")


# ---- splitting the file into functions -------------------------------------
def split_functions(lines):
    """Yields (start, end) line ranges, each starting at an `fn_*:` label."""
    spans, i, n = [], 0, len(lines)
    while i < n:
        l = lines[i]
        if l.kind == "label" and l.text.startswith("fn_"):
            j = i + 1
            while j < n:
                k = lines[j]
                if (k.kind == "comment" and k.text.startswith("function ")) or \
                        (k.kind == "directive" and k.text in _STOP_DIRECTIVES):
                    break
                j += 1
            spans.append((i, j))
            i = j
        else:
            i += 1
    return spans


def header_params(lines, start):
    """Parameter types from the `# function ...` comment above the label."""
    for k in range(start - 1, max(start - 4, -1), -1):
        l = lines[k]
        if l.kind == "comment":
            m = _FUNC.match(l.text)
            if m:
                text = m.group(2).strip()
                return [p.rsplit(" ", 1)[0] for p in text.split(", ")] if text else []
    return None


# ---- frame -----------------------------------------------------------------
@dataclass
class Slot:
    off: int
    size: int
    type: str
    param: bool

    @property
    def span(self):
        return 8 if self.param else self.size


class Frame:
    def __init__(self, region, params):
        self.slots: Dict[int, Slot] = {}
        self.escaped = set()
        for i, t in enumerate(params or []):
            if t in SCALAR:
                self.slots[16 + 8 * i] = Slot(16 + 8 * i, SCALAR[t], t, True)
        for l in region:
            if l.kind == "comment":
                m = _LOCAL.match(l.text)
                if m and m.group(1) in SCALAR:
                    off = -int(m.group(3))
                    self.slots[off] = Slot(off, SCALAR[m.group(1)], m.group(1), False)

    def slot_at(self, disp):
        for s in self.slots.values():
            if s.off <= disp < s.off + s.span:
                return s
        return None

    def classify(self, m: Mem):
        """("slot", off) | ("global", sym, disp) | ("stack",) | ("agg",) | ("ptr",)"""
        if m.base == "rip":
            return ("global", m.sym, m.disp)
        if m.base == "rsp":
            return ("stack",)
        if m.base == "rbp" and m.index is None:
            s = self.slot_at(m.disp)
            if s is not None and s.off not in self.escaped and m.disp == s.off \
                    and (m.size or s.size) <= s.size:
                return ("slot", s.off)
            return ("agg",)
        return ("ptr",)

    def find_escapes(self, effs, lines_idx):
        """A lea of a slot or an odd sized access makes it untracked."""
        for i, e in lines_idx:
            ops = list(e.mem_r) + list(e.mem_w)
            for m in ops:
                if m.base == "rbp" and m.index is None:
                    s = self.slot_at(m.disp)
                    if s and (m.disp != s.off or (m.size or s.size) > s.size):
                        self.escaped.add(s.off)
        return self


# ---- basic blocks ----------------------------------------------------------
@dataclass
class Block:
    idx: List[int]                                # all line indices (comments, labels, instrs)
    instrs: List[int] = field(default_factory=list)
    labels: List[str] = field(default_factory=list)
    succ: List[int] = field(default_factory=list)


@dataclass
class Analysis:
    lines: list
    effs: Dict[int, object]
    frame: Frame
    blocks: List[Block]
    block_of_label: Dict[str, int]
    live_after: Dict[int, set]


def analyze(lines, params=None) -> Optional[Analysis]:
    """Full analysis of one function region, or None if it is outside the model."""
    try:
        effs = {i: effects(l) for i, l in enumerate(lines) if l.kind == "instr"}
    except Unknown:
        return None
    frame = Frame(lines, params).find_escapes(effs, sorted(effs.items()))
    blocks, cur = [], None
    for i, l in enumerate(lines):
        if cur is not None and l.kind == "label" and cur.instrs:
            blocks.append(cur)
            cur = None
        if cur is None:
            cur = Block([])
        cur.idx.append(i)
        if l.kind == "label":
            cur.labels.append(l.text)
        elif l.kind == "instr":
            cur.instrs.append(i)
            if effs[i].kind in ("jump", "cjump", "ret"):
                blocks.append(cur)
                cur = None
    if cur is not None:
        blocks.append(cur)
    by_label = {}
    for b, blk in enumerate(blocks):
        for name in blk.labels:
            by_label[name] = b
    for b, blk in enumerate(blocks):
        last = effs[blk.instrs[-1]] if blk.instrs else None
        if last is not None and last.kind in ("jump", "cjump"):
            if last.target not in by_label:
                return None
            blk.succ.append(by_label[last.target])
        if (last is None or last.kind not in ("jump", "ret")) and b + 1 < len(blocks):
            blk.succ.append(b + 1)
    an = Analysis(lines, effs, frame, blocks, by_label, {})
    an.live_after = _liveness(an)
    return an


def _uses_defs(an, i):
    """(uses, kills) of instruction i as sets of resource names."""
    e = an.effs[i]
    uses = set(e.reads) | set(e.partial)
    kills = set(e.writes)
    if e.flags_r:
        uses.add("flags")
    if e.flags_w:
        kills.add("flags")
    for m in e.mem_r:
        c = an.frame.classify(m)
        if c[0] == "slot":
            uses.add(f"s{c[1]}")
    for m in e.mem_w:
        c = an.frame.classify(m)
        if c[0] == "slot":
            s = an.frame.slots[c[1]]
            if (m.size or s.size) >= s.size:
                kills.add(f"s{c[1]}")
    return uses, kills


def _liveness(an):
    blocks = an.blocks
    live_in = [set() for _ in blocks]
    live_out = [set() for _ in blocks]
    changed = True
    while changed:
        changed = False
        for b in range(len(blocks) - 1, -1, -1):
            out = set()
            if not blocks[b].succ:
                out |= RET_LIVE
            for s in blocks[b].succ:
                out |= live_in[s]
            live = set(out)
            for i in reversed(blocks[b].instrs):
                uses, kills = _uses_defs(an, i)
                live = (live - kills) | uses
            if out != live_out[b] or live != live_in[b]:
                live_out[b], live_in[b] = out, live
                changed = True
    after = {}
    for b, blk in enumerate(blocks):
        live = set(live_out[b])
        for i in reversed(blk.instrs):
            after[i] = set(live)
            uses, kills = _uses_defs(an, i)
            live = (live - kills) | uses
    return after


def dead_defs(an, i):
    """True when every register, flag and slot instruction i defines is dead after it."""
    e = an.effs[i]
    live = an.live_after[i]
    if e.side:
        return False
    for f in e.writes | e.partial:
        if f in live:
            return False
    if e.flags_w and "flags" in live:
        return False
    for m in e.mem_w:
        c = an.frame.classify(m)
        if c[0] != "slot" or f"s{c[1]}" in live:
            return False
    return bool(e.writes or e.partial or e.flags_w or e.mem_w)


# ---- matching push / pop ---------------------------------------------------
def match_pop(an, i, block):
    """Index of the pop that closes the `push` at line i inside the same block, or None.
    The code between them must keep the stack balanced and never address our slot."""
    lines, effs = an.lines, an.effs
    depth = 0
    for j in block.instrs:
        if j <= i:
            continue
        l, e = lines[j], effs[j]
        if e.kind in ("jump", "cjump", "ret") or l.text == "leave":
            return None
        if l.text == "push":
            depth += 1
        elif l.text == "pop":
            if depth == 0:
                return j
            depth -= 1
        elif l.text in ("sub", "add") and l.args[0] == "rsp":
            try:
                n = int(l.args[1], 0)
            except ValueError:
                return None
            if n % 8:
                return None
            depth += n // 8 if l.text == "sub" else -(n // 8)
            if depth < 0:
                return None
        elif e.stack and e.kind != "call":
            for a in l.args:
                o = parse_operand(a)
                if isinstance(o, Mem) and o.base == "rsp" and depth > 0 and 0 <= o.disp < 8 * depth:
                    continue
                if (isinstance(o, Mem) and o.base == "rsp") or (isinstance(o, Reg) and o.fam == "rsp"):
                    return None
    return None