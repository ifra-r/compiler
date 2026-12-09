"""Code generation 2: revise the assembly from code generation 1.

Reads the `.gen1.s` text (through the asm reader) and writes a shorter,
faster `.gen2.s`. It never goes back to the AST. Only template waste is
removed here (push and pop around simple operands, setcc plus test plus jump
chains, double loads, jumps to the next line, memory round trips for
constants). Hardware specific tuning is left to the second optimizer.
"""
from collections import Counter

from .asm import AsmLine
from .peephole import RULES


def count_instructions(lines):
    return sum(1 for l in lines if l.kind == "instr")


def revise(lines):
    """Returns (new lines, Counter of how often each rule fired)."""
    lines = list(lines)
    stats = Counter()
    changed = True
    while changed:                       # a rewrite can enable a rule that starts earlier
        changed = False
        i = 0
        while i < len(lines):
            for name, rule in RULES:
                if rule(lines, i):
                    stats[name] += 1
                    changed = True
                    break
            else:
                i += 1
    for k, l in enumerate(lines):        # mark the file as revised, after the gen1 banner
        if l.kind == "comment":
            lines.insert(k + 1, AsmLine("comment", "revised by icc code generation 2 (peephole)"))
            break
    return lines, stats