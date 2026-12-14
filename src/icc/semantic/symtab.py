"""Scoped symbol table (Dragon Book 2.7: a stack of per-scope tables).

Every scope ever created is kept, so the finished table can be written to the
sema file and read back by code generation and the linker.
"""
from dataclasses import dataclass
from typing import Optional

from .types import CType


@dataclass
class Symbol:
    id: int
    name: str
    kind: str                     # "var", "extern", "param" or "func"
    ctype: CType                  # for a func: the return type
    scope: int
    line: int
    col: int
    params: Optional[list] = None  # func only: list of CType
    defined: bool = False          # func only: has a body in this file

    def to_dict(self):
        d = {"id": self.id, "name": self.name, "kind": self.kind,
             "scope": self.scope, "line": self.line, "col": self.col}
        if self.kind == "func":
            d.update(ret_type=str(self.ctype), params=[str(p) for p in self.params],
                     defined=self.defined)
        else:
            d["type"] = str(self.ctype)
        return d


class Scope:
    def __init__(self, sid, parent, kind, owner):
        self.id, self.parent, self.kind, self.owner = sid, parent, kind, owner
        self.names = {}

    def to_dict(self):
        return {"id": self.id, "parent": self.parent, "kind": self.kind, "owner": self.owner}


class SymbolTable:
    def __init__(self):
        self.scopes = []
        self.symbols = []
        self._stack = []

    def push(self, kind, owner=None):
        parent = self._stack[-1].id if self._stack else None
        scope = Scope(len(self.scopes), parent, kind, owner)
        self.scopes.append(scope)
        self._stack.append(scope)
        return scope

    def pop(self):
        self._stack.pop()

    def lookup_local(self, name) -> Optional[Symbol]:
        return self._stack[-1].names.get(name)

    def lookup(self, name) -> Optional[Symbol]:
        for scope in reversed(self._stack):
            if name in scope.names:
                return scope.names[name]
        return None

    def declare(self, name, kind, ctype, line, col, params=None, defined=False) -> Symbol:
        scope = self._stack[-1]
        sym = Symbol(len(self.symbols), name, kind, ctype, scope.id, line, col, params, defined)
        self.symbols.append(sym)
        scope.names[name] = sym
        return sym

    def to_dict(self):
        return {"scopes": [s.to_dict() for s in self.scopes],
                "symbols": [s.to_dict() for s in self.symbols]}