"""Assembly lines as data, plus the writer and reader for `.s` files.

The assembly text IS the file format between code generation 1 and 2, so it
stays in a small, strict subset that is trivial to parse back:

    label:                      a label on its own line
        .directive a, b         a directive, indented
        mnemonic a, b  # note   an instruction, indented, optional trailing note
        # text                  a comment line
    (empty line)
"""
from dataclasses import dataclass
from typing import List


@dataclass
class AsmLine:
    kind: str                # "blank", "comment", "label", "directive", "instr"
    text: str = ""           # comment text, label name, directive name or mnemonic
    args: tuple = ()         # operands, as strings
    note: str = ""           # trailing comment on an instruction or directive


def format_line(line: AsmLine) -> str:
    if line.kind == "blank":
        return ""
    if line.kind == "comment":
        return f"    # {line.text}"
    if line.kind == "label":
        return f"{line.text}:"
    head = "." + line.text if line.kind == "directive" else line.text
    body = f"    {head} {', '.join(line.args)}".rstrip()
    return f"{body}  # {line.note}" if line.note else body


def parse_line(raw: str) -> AsmLine:
    text = raw.strip()
    if not text:
        return AsmLine("blank")
    code, hash_, note = text.partition("#")
    code, note = code.strip(), note.strip()
    if not code:
        return AsmLine("comment", note)
    if code.endswith(":") and " " not in code:
        return AsmLine("label", code[:-1], note=note)
    head, _, rest = code.partition(" ")
    args = tuple(a.strip() for a in rest.split(",")) if rest.strip() else ()
    if head.startswith("."):
        return AsmLine("directive", head[1:], args, note)
    return AsmLine("instr", head, args, note)


class Asm:
    """Tiny builder used by the code generators."""

    def __init__(self):
        self.lines: List[AsmLine] = []

    def blank(self):
        self.lines.append(AsmLine("blank"))

    def comment(self, text):
        self.lines.append(AsmLine("comment", text))

    def label(self, name):
        self.lines.append(AsmLine("label", name))

    def directive(self, name, *args):
        self.lines.append(AsmLine("directive", name, tuple(str(a) for a in args)))

    def ins(self, op, *args, note=""):
        self.lines.append(AsmLine("instr", op, tuple(str(a) for a in args), note))


def write_asm(path, lines):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(format_line(l) for l in lines) + "\n")


def read_asm(path) -> List[AsmLine]:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    return [parse_line(raw) for raw in text.splitlines()]