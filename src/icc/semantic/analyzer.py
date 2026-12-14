"""Semantic analysis for citu: scopes, names, types, and the small set of
flow rules (break inside loops, return matches the function).

The pass walks the AST once, top to bottom, and does three jobs at the same
time:
  * checks the rules and collects errors and warnings (it never stops at the
    first one; a bad expression gets the type <error> so it does not cascade),
  * annotates every expression with `etype` and every name, call and
    declaration with `sym` (an index into the symbol table),
  * inserts explicit `Cast` nodes wherever a value changes type, so code
    generation never has to guess about implicit conversions.
"""
from dataclasses import dataclass

from ..errors import CompileErrors, Diagnostic
from ..parser.ast import Node
from .symtab import SymbolTable
from .types import (ERROR, FLOAT, INT32, UINT32, VOID, CType, arithmetic_result,
                    fits, int_range, safe_conversion)

_COMPARE = ("<", ">", "<=", ">=", "==", "!=")
_LOGICAL = ("&&", "||")
MAX_INT32 = (1 << 31) - 1
MAX_UINT32 = (1 << 32) - 1


@dataclass
class SemanticResult:
    program: Node
    tables: dict          # {"scopes", "symbols", "structs"}, ready for JSON
    warnings: list


def const_int(node):
    """Value of an integer or char literal (optionally negated), else None."""
    if node.kind == "IntLit":
        return node.value
    if node.kind == "CharLit":
        return ord(node.value)
    if node.kind == "UnOp" and node.op == "-":
        inner = const_int(node.operand)
        return None if inner is None else -inner
    return None


def _is_zero(node):
    c = const_int(node)
    if c is not None:
        return c == 0
    return node.kind == "FloatLit" and node.value == 0.0


class Analyzer:
    def __init__(self):
        self.symtab = SymbolTable()
        self.structs = {}        # tag -> {"fields": {name: CType}, "line", "col"}
        self.errors = []
        self.warnings = []
        self._func = None        # symbol of the function being checked
        self._loops = 0          # how many while loops we are inside
        self._defining = None    # struct tag currently being defined

    # ---- small helpers -------------------------------------------------
    def _error(self, msg, node):
        self.errors.append(Diagnostic(msg, node.line, node.col))

    def _warn(self, msg, node):
        self.warnings.append(Diagnostic(msg, node.line, node.col, "warning"))

    @staticmethod
    def _ty(node) -> CType:
        return CType.parse(node.attrs["etype"])

    @staticmethod
    def _typed(node, t):
        node.attrs["etype"] = str(t)
        return node

    def _cast(self, node, target):
        return Node("Cast", node.line, node.col, to=str(target), operand=node,
                    etype=str(target))

    def _retype_const(self, node, t):
        node.attrs["etype"] = str(t)
        if node.kind == "UnOp":
            self._retype_const(node.operand, t)

    def _resolve(self, type_str, node, size=None):
        t = CType(type_str)
        if t.is_struct:
            if t.tag == self._defining:
                self._error(f"dhancha '{t.tag}' cannot contain itself", node)
                return ERROR
            if t.tag not in self.structs:
                self._error(f"unknown dhancha '{t.tag}', define it before use", node)
                return ERROR
        if size is not None:
            if size <= 0:
                self._error("array size must be greater than zero", node)
                return ERROR
            t = CType(type_str, size)
        return t

    # ---- driver --------------------------------------------------------
    def run(self, program):
        self.symtab.push("global")
        for item in program.items:
            if item.kind == "StructDef":
                self._struct_def(item)
            elif item.kind == "VarDecl":
                self._var_decl(item, "extern" if item.attrs.get("extern") else "var")
            else:
                self._function(item)
        self.symtab.pop()

    def tables(self):
        d = self.symtab.to_dict()
        d["structs"] = [
            {"name": tag, "line": s["line"], "col": s["col"],
             "fields": [{"name": n, "type": str(t)} for n, t in s["fields"].items()]}
            for tag, s in self.structs.items()]
        return d

    # ---- top level -----------------------------------------------------
    def _struct_def(self, node):
        tag = node.name
        if tag in self.structs:
            self._error(f"redefinition of dhancha '{tag}'", node)
            return
        self._defining = tag
        fields = {}
        for f in node.fields:
            ft = self._resolve(f.ctype, f, f.size)
            if f.name in fields:
                self._error(f"duplicate field '{f.name}' in dhancha '{tag}'", f)
            fields[f.name] = ft
            self._typed(f, ft)
        self._defining = None
        self.structs[tag] = {"fields": fields, "line": node.line, "col": node.col}

    def _var_decl(self, node, kind):
        t = self._resolve(node.ctype, node, node.size)
        if kind == "extern" and t.is_struct:
            self._error("bahar works for numbers and arrays only, not a dhancha", node)
            t = ERROR
        sym = self._declare(node, node.name, kind, t)
        node.attrs["sym"] = sym.id if sym else None
        self._typed(node, t)

    def _declare(self, node, name, kind, ctype):
        prior = self.symtab.lookup_local(name)
        if prior is not None:
            self._error(f"redeclaration of '{name}', first declared at line {prior.line}", node)
            return None
        return self.symtab.declare(name, kind, ctype, node.line, node.col)

    def _function(self, node):
        ret = self._resolve(node.ret_type, node)
        if ret.is_struct:
            self._error("functions cannot return a dhancha, citu functions return numbers or khali", node)
            ret = ERROR
        ptypes, seen = [], set()
        for p in node.params:
            pt = self._resolve(p.ctype, p)
            if pt.is_struct:
                self._error("a dhancha cannot be passed by value, parameters must be numbers", p)
                pt = ERROR
            if p.name in seen:
                self._error(f"duplicate parameter '{p.name}'", p)
            seen.add(p.name)
            ptypes.append(pt)
            self._typed(p, pt)
        defined = node.kind == "FuncDef"
        sym = self._declare_function(node, ret, ptypes, defined)
        node.attrs["sym"] = sym.id if sym else None
        if sym is None or not defined:
            return
        if node.name == "main" and (ret != INT32 or ptypes):
            self._error("main must be declared as int32 main() with no parameters", node)
        self._func = sym
        self.symtab.push("function", owner=node.name)
        for p, pt in zip(node.params, ptypes):
            ps = self._declare(p, p.name, "param", pt)
            p.attrs["sym"] = ps.id if ps else None
        self._block(node.body, new_scope=False)
        self.symtab.pop()
        self._func = None
        if not ret.is_void and not ret.is_error and not self._always_returns(node.body.stmts):
            self._warn(f"control may reach the end of non-khali function '{node.name}' without wapis", node)

    def _declare_function(self, node, ret, ptypes, defined):
        existing = self.symtab.lookup_local(node.name)
        if existing is None:
            return self.symtab.declare(node.name, "func", ret, node.line, node.col,
                                       params=ptypes, defined=defined)
        if existing.kind != "func":
            self._error(f"'{node.name}' redeclared as a function, first declared at line {existing.line}", node)
            return None
        if existing.ctype != ret or existing.params != ptypes:
            self._error(f"conflicting types for function '{node.name}' (first declared at line {existing.line})", node)
            return None
        if existing.defined and defined:
            self._error(f"redefinition of function '{node.name}'", node)
            return None
        existing.defined = existing.defined or defined
        return existing

    # ---- statements ----------------------------------------------------
    def _block(self, node, new_scope=True):
        if new_scope:
            self.symtab.push("block", owner=self._func.name if self._func else None)
        for d in node.decls:
            self._var_decl(d, "var")
        for s in node.stmts:
            self._stmt(s)
        if new_scope:
            self.symtab.pop()

    def _stmt(self, node):
        getattr(self, "_s_" + node.kind)(node)

    def _s_Block(self, node):
        self._block(node)

    def _s_Assign(self, node):
        target = self._expr(node.target)
        value = self._expr(node.value)
        node.attrs["target"] = target
        node.attrs["value"] = self._coerce(value, self._ty(target), "assignment")

    def _s_If(self, node):
        node.attrs["cond"] = self._cond(node.cond, "if")
        self._block(node.then)
        if node.orelse is not None:
            if node.orelse.kind == "If":
                self._s_If(node.orelse)
            else:
                self._block(node.orelse)

    def _s_While(self, node):
        node.attrs["cond"] = self._cond(node.cond, "while")
        self._loops += 1
        self._block(node.body)
        self._loops -= 1

    def _s_Break(self, node):
        if self._loops == 0:
            self._error("'nikal' outside of a jabtak loop", node)

    def _s_Return(self, node):
        rt, name = self._func.ctype, self._func.name
        if node.value is None:
            if not rt.is_void and not rt.is_error:
                self._error(f"function '{name}' must return a value", node)
            return
        value = self._expr(node.value)
        if rt.is_void:
            self._error(f"khali function '{name}' cannot return a value", node)
        else:
            value = self._coerce(value, rt, f"return from '{name}'")
        node.attrs["value"] = value

    def _s_Print(self, node):
        value = self._expr(node.value)
        node.attrs["value"] = value
        t = self._ty(value)
        if not t.is_error and not t.is_numeric:
            self._error(f"likho needs a number or char, found '{t}'", node)

    def _s_ExprStmt(self, node):
        node.attrs["expr"] = self._expr(node.expr)

    def _cond(self, node, word):
        e = self._expr(node)
        t = self._ty(e)
        if not t.is_error and not t.is_numeric:
            self._error(f"condition of '{word}' must be a number, found '{t}'", node)
        return e

    def _always_returns(self, stmts):
        for s in stmts:
            if s.kind == "Return":
                return True
            if s.kind == "Block" and self._always_returns(s.stmts):
                return True
            if s.kind == "If" and self._if_always_returns(s):
                return True
        return False

    def _if_always_returns(self, node):
        if node.orelse is None or not self._always_returns(node.then.stmts):
            return False
        o = node.orelse
        return self._if_always_returns(o) if o.kind == "If" else self._always_returns(o.stmts)

    # ---- conversions ---------------------------------------------------
    def _coerce(self, node, target, ctx, warn=True):
        """Make `node` usable where a `target` is expected. Returns the node,
        wrapped in a Cast if its type changes."""
        src = self._ty(node)
        if src.is_error or target.is_error or src == target:
            return node
        if src.is_void:
            self._error(f"a call to a khali function produces no value ({ctx})", node)
            return node
        if src.is_numeric and target.is_numeric:
            c = const_int(node)
            if c is not None and target.is_integral:
                if fits(c, target.name):
                    self._retype_const(node, target)
                    return node
                if warn:
                    self._warn(f"constant {c} does not fit in '{target}' ({ctx}), it will be truncated", node)
            elif warn and not safe_conversion(src, target):
                self._warn(f"implicit conversion from '{src}' to '{target}' may lose information ({ctx})", node)
            return self._cast(node, target)
        self._error(f"cannot convert '{src}' to '{target}' ({ctx})", node)
        return node

    # ---- expressions ---------------------------------------------------
    def _expr(self, node, array_ok=False):
        return getattr(self, "_e_" + node.kind)(node, array_ok)

    def _e_IntLit(self, node, _):
        if node.value <= MAX_INT32:
            return self._typed(node, INT32)
        if node.value <= MAX_UINT32:
            return self._typed(node, UINT32)
        self._error(f"integer literal {node.value} is too large", node)
        return self._typed(node, ERROR)

    def _e_FloatLit(self, node, _):
        return self._typed(node, FLOAT)

    def _e_CharLit(self, node, _):
        return self._typed(node, CType("char"))

    def _e_Name(self, node, array_ok):
        sym = self.symtab.lookup(node.name)
        if sym is None:
            self._error(f"undeclared variable '{node.name}'", node)
            return self._typed(node, ERROR)
        if sym.kind == "func":
            self._error(f"function '{node.name}' used as a value, did you forget the parentheses?", node)
            return self._typed(node, ERROR)
        node.attrs["sym"] = sym.id
        if sym.ctype.is_array and not array_ok:
            self._error(f"array '{node.name}' must be used with an index", node)
            return self._typed(node, ERROR)
        return self._typed(node, sym.ctype)

    def _e_Index(self, node, _):
        base = self._expr(node.base, array_ok=True)
        index = self._expr(node.index)
        node.attrs["base"], node.attrs["index"] = base, index
        tb, ti = self._ty(base), self._ty(index)
        if tb.is_error or ti.is_error:
            return self._typed(node, ERROR)
        if not tb.is_array:
            self._error(f"cannot index a value of type '{tb}'", node)
            return self._typed(node, ERROR)
        if not ti.is_integral:
            self._error(f"array index must be an integer, found '{ti}'", index)
            return self._typed(node, ERROR)
        c = const_int(index)
        if c is not None and not 0 <= c < tb.array:
            self._error(f"index {c} is out of bounds for an array of size {tb.array}", index)
        return self._typed(node, CType(tb.name))

    def _e_Member(self, node, array_ok):
        base = self._expr(node.base)
        node.attrs["base"] = base
        tb = self._ty(base)
        if tb.is_error:
            return self._typed(node, ERROR)
        if not tb.is_struct:
            self._error(f"cannot access field '{node.field}' of non-dhancha type '{tb}'", node)
            return self._typed(node, ERROR)
        ft = self.structs[tb.tag]["fields"].get(node.field)
        if ft is None:
            self._error(f"dhancha '{tb.tag}' has no field '{node.field}'", node)
            return self._typed(node, ERROR)
        if ft.is_array and not array_ok:
            self._error(f"array field '{node.field}' must be used with an index", node)
            return self._typed(node, ERROR)
        return self._typed(node, ft)

    def _e_Call(self, node, _):
        args = [self._expr(a) for a in node.args]
        sym = self.symtab.lookup(node.name)
        if sym is None:
            self._error(f"call to undeclared function '{node.name}', declare it with a prototype first", node)
            node.attrs["args"] = args
            return self._typed(node, ERROR)
        if sym.kind != "func":
            self._error(f"'{node.name}' is not a function", node)
            node.attrs["args"] = args
            return self._typed(node, ERROR)
        node.attrs["sym"] = sym.id
        if len(args) != len(sym.params):
            self._error(f"function '{node.name}' takes {len(sym.params)} argument(s), got {len(args)}", node)
        else:
            args = [self._coerce(a, pt, f"argument {i} of '{node.name}'")
                    for i, (a, pt) in enumerate(zip(args, sym.params), 1)]
        node.attrs["args"] = args
        return self._typed(node, sym.ctype)

    def _e_UnOp(self, node, _):
        operand = self._expr(node.operand)
        node.attrs["operand"] = operand
        t = self._ty(operand)
        if t.is_error:
            return self._typed(node, ERROR)
        if not t.is_numeric:
            self._error(f"operator '{node.op}' needs a number, found '{t}'", node)
            return self._typed(node, ERROR)
        return self._typed(node, INT32 if node.op == "!" else t)

    def _e_BinOp(self, node, _):
        left, right = self._expr(node.left), self._expr(node.right)
        op = node.op
        tl, tr = self._ty(left), self._ty(right)
        node.attrs["left"], node.attrs["right"] = left, right
        if tl.is_error or tr.is_error:
            return self._typed(node, ERROR)
        for t in (tl, tr):
            if not t.is_numeric:
                self._error(f"operator '{op}' needs numbers, found '{t}'", node)
                return self._typed(node, ERROR)
        if op in _LOGICAL:
            return self._typed(node, INT32)
        if op in ("/", "%") and _is_zero(right):
            self._error("division by zero", right)
        if op == "%" and (tl.is_float or tr.is_float):
            self._error("operator '%' needs integer operands", node)
            return self._typed(node, ERROR)
        self._adopt_literal(left, right)
        common = arithmetic_result(self._ty(left), self._ty(right))
        node.attrs["left"] = self._coerce(left, common, "operator", warn=False)
        node.attrs["right"] = self._coerce(right, common, "operator", warn=False)
        return self._typed(node, INT32 if op in _COMPARE else common)

    def _adopt_literal(self, left, right):
        """`c + 1` stays a char op: a literal that fits takes the other side's type."""
        tl, tr = self._ty(left), self._ty(right)
        if not (tl.is_integral and tr.is_integral):
            return
        cl, cr = const_int(left), const_int(right)
        if cl is not None and cr is None and fits(cl, tr.name):
            self._retype_const(left, tr)
        elif cr is not None and cl is None and fits(cr, tl.name):
            self._retype_const(right, tl)


def analyze(program: Node) -> SemanticResult:
    a = Analyzer()
    a.run(program)
    if a.errors:
        raise CompileErrors(sorted(a.errors + a.warnings, key=lambda d: (d.line, d.col)))
    return SemanticResult(program, a.tables(), a.warnings)