"""Token kinds, the reserved word list, and the lexer's symbol table."""
from dataclasses import dataclass
from typing import Any, Optional

# Token kinds (Dragon Book: the "token name"). Operators and punctuation share
# the OP kind and are told apart by their lexeme.
KEYWORD = "KEYWORD"
IDENTIFIER = "IDENTIFIER"
INT_LITERAL = "INT_LITERAL"
FLOAT_LITERAL = "FLOAT_LITERAL"
CHAR_LITERAL = "CHAR_LITERAL"
OP = "OP"
EOF = "EOF"

TYPE_KEYWORDS = ("int16", "int32", "uint16", "uint32", "float", "char")

# Words citu refuses to support. They are still reserved so the parser can
# give a proper "not supported" message instead of a confusing syntax error.
FORBIDDEN_KEYWORDS = ("class", "do")

# One place to rename keywords. The parser only ever compares against these.
KEYWORDS = TYPE_KEYWORDS + (
    "void", "struct", "if", "else", "while", "break", "return", "likho",
) + FORBIDDEN_KEYWORDS


@dataclass
class Token:
    kind: str
    lexeme: str
    line: int
    col: int
    sym: Optional[int] = None   # symbol table id, for KEYWORD and IDENTIFIER
    value: Any = None           # decoded value, for literals


class LexSymbolTable:
    """Interns names. Keywords are pre-loaded, so a keyword is simply a name
    that was already in the table before the scan began."""

    def __init__(self):
        self._ids = {}
        self.entries = []        # list of {"id", "name", "kind"}
        for word in KEYWORDS:
            self.install(word, KEYWORD)

    def install(self, name: str, kind: str = IDENTIFIER) -> int:
        if name not in self._ids:
            self._ids[name] = len(self.entries)
            self.entries.append({"id": self._ids[name], "name": name, "kind": kind})
        return self._ids[name]

    def is_keyword(self, sym_id: int) -> bool:
        return self.entries[sym_id]["kind"] == KEYWORD