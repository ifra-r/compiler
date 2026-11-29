"""Sizes, alignments and struct layouts. Same rules as C on x86-64:
every scalar is aligned to its own size, a struct to its widest member."""
from ..semantic.types import CType

SCALAR_SIZE = {"char": 1, "int16": 2, "uint16": 2, "int32": 4, "uint32": 4, "float": 4}


def align_up(n: int, a: int) -> int:
    return (n + a - 1) // a * a


class Layout:
    def __init__(self, structs):
        """`structs` is the list from the sema file: [{"name", "fields": [{"name","type"}]}]."""
        self._defs = {s["name"]: s["fields"] for s in structs}
        self._cache = {}

    def _struct(self, tag):
        if tag not in self._cache:
            offset, widest, fields = 0, 1, {}
            for f in self._defs[tag]:
                ft = CType.parse(f["type"])
                a = self.align(ft)
                offset = align_up(offset, a)
                fields[f["name"]] = (offset, ft)
                offset += self.size(ft)
                widest = max(widest, a)
            self._cache[tag] = (align_up(offset, widest), widest, fields)
        return self._cache[tag]

    def size(self, t: CType) -> int:
        if t.is_array:
            return self.size(CType(t.name)) * t.array
        if t.is_struct:
            return self._struct(t.tag)[0]
        return SCALAR_SIZE[t.name]

    def align(self, t: CType) -> int:
        if t.is_array:
            return self.align(CType(t.name))
        if t.is_struct:
            return self._struct(t.tag)[1]
        return SCALAR_SIZE[t.name]

    def field(self, tag: str, name: str):
        """(offset, CType) of a struct field."""
        return self._struct(tag)[2][name]