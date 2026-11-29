"""citu types and the conversion rules between them (Dragon Book 6.5)."""
import re
from dataclasses import dataclass
from typing import Optional

# name -> (bits, signed). char is a signed 8 bit integer.
INT_TYPES = {
    "char": (8, True),
    "int16": (16, True),
    "uint16": (16, False),
    "int32": (32, True),
    "uint32": (32, False),
}


def int_range(name: str):
    bits, signed = INT_TYPES[name]
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def fits(value: int, name: str) -> bool:
    lo, hi = int_range(name)
    return lo <= value <= hi


@dataclass(frozen=True)
class CType:
    """A base type name ("int32", "struct Point", "void") plus an optional
    array length. Arrays only exist as variables and struct fields."""
    name: str
    array: Optional[int] = None

    def __str__(self):
        return self.name if self.array is None else f"{self.name}[{self.array}]"

    @staticmethod
    def parse(text: str) -> "CType":
        m = re.fullmatch(r"(.+)\[(\d+)\]", text)
        return CType(m.group(1), int(m.group(2))) if m else CType(text)

    @property
    def is_array(self):
        return self.array is not None

    @property
    def is_error(self):
        return self.name == "<error>"

    @property
    def is_void(self):
        return self.array is None and self.name == "void"

    @property
    def is_struct(self):
        return self.array is None and self.name.startswith("struct ")

    @property
    def tag(self):
        return self.name.split(" ", 1)[1]

    @property
    def is_integral(self):
        return self.array is None and self.name in INT_TYPES

    @property
    def is_float(self):
        return self.array is None and self.name == "float"

    @property
    def is_numeric(self):
        return self.is_integral or self.is_float


ERROR = CType("<error>")
VOID = CType("void")
CHAR = CType("char")
INT32 = CType("int32")
UINT32 = CType("uint32")
FLOAT = CType("float")


def arithmetic_result(a: CType, b: CType) -> CType:
    """Type of `a op b` for numeric a and b. float wins; otherwise the wider
    integer wins; at equal width the unsigned one wins (same as C)."""
    if a.is_float or b.is_float:
        return FLOAT
    (wa, sa), (wb, sb) = INT_TYPES[a.name], INT_TYPES[b.name]
    if wa != wb:
        return a if wa > wb else b
    return a if sa == sb or not sa else b


def safe_conversion(src: CType, dst: CType) -> bool:
    """True when every value of src survives the trip to dst."""
    if dst.is_float:
        return True
    if src.is_float:
        return False
    lo, hi = int_range(src.name)
    return fits(lo, dst.name) and fits(hi, dst.name)