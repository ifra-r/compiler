"""Recursive descent parser for citu (Dragon Book 4.4, predictive parsing).

Grammar (EBNF). Left recursion is replaced by loops, so every choice is made
by looking at one token (two or three for the struct definition check).

  Program   -> { StructDef | Extern | Global | Func }
  StructDef -> 'dhancha' id '{' Decl { Decl } '}' [ ';' ]
  Extern    -> 'bahar' Type id [ '[' num ']' ] ';'      a global from another file
  Global    -> Type id [ '[' num ']' ] ';'
  Func      -> 'kaam' RetType id '(' [ Param { ',' Param } ] ')' ( ';' | Block )
  Block     -> '{' { Decl } { Stmt } '}'               declarations first, always
  Decl      -> Type id [ '[' num ']' ] ';'
  Type      -> int16 | int32 | uint16 | uint32 | float | char | 'dhancha' id
  RetType   -> Type | 'khali'
  Stmt      -> If | While | 'nikal' ';' | 'wapis' [Expr] ';'
             | 'likho' Expr ';' | Block | Assign | Call ';'
  If        -> 'agar' '(' Expr ')' Block [ 'warna' ( If | Block ) ]
  While     -> 'jabtak' '(' Expr ')' Block
  Assign    -> LValue 'meindalo' Expr ';'
  Expr      -> AndExpr { 'ya' AndExpr }
  AndExpr   -> NotExpr { 'aur' NotExpr }
  NotExpr   -> 'nahi' NotExpr | Arith
  Arith     -> equality ( '=' '!=' ) > relational > additive > multiplicative
               > unary '-' > postfix ( [e] .f ) > primary

Precedence, lowest first: ya, aur, nahi, then the comparisons, + -, * / %,
unary minus. nahi sits below the comparisons, so `nahi i < 5` is `nahi (i < 5)`.
aur, ya and nahi may appear in any expression, not only in agar and jabtak.

In citu '=' means "is equal to"; assignment is the word 'meindalo'.

The tree uses fixed internal operator names, the same ones C uses ('==' for
equal, '&&' 'ya' -> '||', '!' for nahi). That way the semantic phase and the
code generators never see the surface words, so changing a keyword only ever
touches the lexer's keyword list and this file.
"""
from ..errors import CompileErrors, Diagnostic
from ..lexer.tokens import (CHAR_LITERAL, EOF, FLOAT_LITERAL, IDENTIFIER,
                            INT_LITERAL, KEYWORD, OP, TYPE_KEYWORDS)
from .ast import Node

_LEVELS = (("=", "!="), ("<", ">", "<=", ">="), ("+", "-"), ("*", "/", "%"))

# surface operator -> internal operator name stored in the tree
_INTERNAL = {"=": "==", "aur": "&&", "ya": "||", "nahi": "!"}

# C habits that are not citu, with the citu spelling to suggest
_NOT_CITU = {"==": "use '=' to compare, citu has no '=='",
             "&&": "use 'aur' for and", "||": "use 'ya' for or",
             "!": "use 'nahi' for not"}


class ParseError(Exception):
    def __init__(self, diagnostic):
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic


class Parser:
    def __init__(self, tokens):
        self.toks = tokens
        self.pos = 0
        self.errors = []

    # ---- token helpers -------------------------------------------------
    def _peek(self, k=0):
        return self.toks[min(self.pos + k, len(self.toks) - 1)]

    def _advance(self):
        tok = self.toks[self.pos]
        if tok.kind != EOF:
            self.pos += 1
        return tok

    def _is(self, kind, lexeme=None, k=0):
        t = self._peek(k)
        return t.kind == kind and (lexeme is None or t.lexeme == lexeme)

    def _is_op(self, lexeme, k=0):
        return self._is(OP, lexeme, k)

    def _is_kw(self, lexeme, k=0):
        return self._is(KEYWORD, lexeme, k)

    def _accept_op(self, lexeme):
        if self._is_op(lexeme):
            return self._advance()
        return None

    def _err(self, msg, tok=None):
        tok = tok or self._peek()
        return ParseError(Diagnostic(msg, tok.line, tok.col))

    def _describe(self, tok):
        return "end of file" if tok.kind == EOF else f"'{tok.lexeme}'"

    def _expect_op(self, lexeme, context=""):
        if self._is_op(lexeme):
            return self._advance()
        tail = f" {context}" if context else ""
        raise self._err(f"expected '{lexeme}'{tail}, found {self._describe(self._peek())}")

    def _expect_ident(self, what="a name"):
        if self._is(IDENTIFIER):
            return self._advance()
        raise self._err(f"expected {what}, found {self._describe(self._peek())}")

    def _sync(self):
        """Panic mode: skip to just after a ';', or stop before a '}'."""
        while self._peek().kind != EOF:
            if self._is_op(";"):
                self._advance()
                return
            if self._is_op("}"):
                return
            self._advance()

    def _check_forbidden(self):
        t = self._peek()
        if t.kind == KEYWORD and t.lexeme == "class":
            raise self._err("classes are not supported in citu, use dhancha")
        if t.kind == KEYWORD and t.lexeme == "do":
            raise self._err("do while is not supported in citu, use jabtak")

    # ---- top level -----------------------------------------------------
    def parse_program(self):
        items = []
        while self._peek().kind != EOF:
            start = self.pos
            try:
                items.append(self._top_item())
            except ParseError as e:
                self.errors.append(e.diagnostic)
                self._sync()
                if self._is_op("}"):
                    self._advance()
                if self.pos == start:
                    self._advance()
        if self.errors:
            raise CompileErrors(self.errors)
        return Node("Program", 1, 1, items=items)

    def _top_item(self):
        self._check_forbidden()
        if self._is_kw("dhancha") and self._is(IDENTIFIER, k=1) and self._is_op("{", 2):
            return self._struct_def()
        first = self._peek()
        if self._is_kw("kaam"):
            self._advance()
            ctype = self._type(allow_void=True)
            name = self._expect_ident("a function name")
            return self._function(first, ctype, name)
        if self._is_kw("bahar"):
            self._advance()
            decl = self._decl()
            decl.attrs["extern"] = True
            return decl
        ctype = self._type()
        name = self._expect_ident("a name after the type")
        if self._is_op("("):
            raise self._err("a function must start with 'kaam', for example: "
                            f"kaam {ctype} {name.lexeme}(...)", first)
        return self._decl_tail(first, ctype, name)

    def _struct_def(self):
        start = self._advance()
        name = self._advance()
        self._expect_op("{")
        fields = []
        while not self._is_op("}"):
            if self._peek().kind == EOF:
                raise self._err("unterminated dhancha definition")
            fields.append(self._decl())
        self._advance()
        if not fields:
            raise self._err(f"dhancha {name.lexeme} has no fields", start)
        self._accept_op(";")          # optional, so C habits do not hurt
        return Node("StructDef", start.line, start.col, name=name.lexeme, fields=fields)

    def _function(self, first, ret_type, name):
        self._expect_op("(")
        params = []
        if not self._is_op(")"):
            while True:
                ptok = self._peek()
                ptype = self._type()
                pname = self._expect_ident("a parameter name")
                params.append(Node("Param", ptok.line, ptok.col, ctype=ptype, name=pname.lexeme))
                if not self._accept_op(","):
                    break
        self._expect_op(")", "to close the parameter list")
        if self._accept_op(";"):
            return Node("FuncProto", first.line, first.col, ret_type=ret_type,
                        name=name.lexeme, params=params)
        body = self._block("the function body")
        return Node("FuncDef", first.line, first.col, ret_type=ret_type,
                    name=name.lexeme, params=params, body=body)

    # ---- declarations --------------------------------------------------
    def _type(self, allow_void=False):
        t = self._peek()
        if t.kind == KEYWORD and t.lexeme in TYPE_KEYWORDS:
            self._advance()
            return t.lexeme
        if t.kind == KEYWORD and t.lexeme == "khali" and allow_void:
            self._advance()
            return "void"             # internal name of khali
        if t.kind == KEYWORD and t.lexeme == "dhancha":
            self._advance()
            return "struct " + self._expect_ident("a dhancha name").lexeme
        raise self._err(f"expected a type, found {self._describe(t)}")

    def _starts_decl(self):
        t = self._peek()
        return t.kind == KEYWORD and (t.lexeme in TYPE_KEYWORDS or t.lexeme == "dhancha")

    def _decl(self):
        first = self._peek()
        ctype = self._type()
        name = self._expect_ident("a variable name")
        return self._decl_tail(first, ctype, name)

    def _decl_tail(self, first, ctype, name):
        size = None
        if self._accept_op("["):
            if not self._is(INT_LITERAL):
                raise self._err("array size must be an integer literal")
            size = self._advance().value
            self._expect_op("]")
        self._expect_op(";", "at the end of a declaration")
        return Node("VarDecl", first.line, first.col, ctype=ctype, name=name.lexeme, size=size)

    # ---- statements ----------------------------------------------------
    def _block(self, what):
        if not self._is_op("{"):
            raise self._err(f"expected '{{' to open {what}, braces are mandatory "
                            f"even for a single statement; found {self._describe(self._peek())}")
        lb = self._advance()
        decls, stmts = [], []
        while not self._is_op("}"):
            if self._peek().kind == EOF:
                raise self._err("missing '}' before end of file", lb)
            start = self.pos
            try:
                if self._starts_decl():
                    if stmts:
                        self.errors.append(Diagnostic(
                            "declarations must come at the top of a block, before any statement",
                            self._peek().line, self._peek().col))
                    decls.append(self._decl())
                else:
                    stmts.append(self._stmt())
            except ParseError as e:
                self.errors.append(e.diagnostic)
                self._sync()
                if self.pos == start:
                    self._advance()
        self._advance()
        return Node("Block", lb.line, lb.col, decls=decls, stmts=stmts)

    def _stmt(self):
        self._check_forbidden()
        t = self._peek()
        if t.kind == KEYWORD:
            if t.lexeme == "agar":
                return self._if()
            if t.lexeme == "jabtak":
                self._advance()
                cond = self._paren_cond("jabtak")
                return Node("While", t.line, t.col, cond=cond, body=self._block("the loop body"))
            if t.lexeme == "nikal":
                self._advance()
                self._expect_op(";", "after 'nikal'")
                return Node("Break", t.line, t.col)
            if t.lexeme == "wapis":
                self._advance()
                value = None if self._is_op(";") else self._expr()
                self._expect_op(";", "after 'wapis'")
                return Node("Return", t.line, t.col, value=value)
            if t.lexeme == "likho":
                self._advance()
                value = self._expr()
                self._expect_op(";", "after 'likho'")
                return Node("Print", t.line, t.col, value=value)
            raise self._err(f"unexpected keyword '{t.lexeme}' here")
        if self._is_op("{"):
            return self._block("a nested block")
        return self._assign_or_call()

    def _paren_cond(self, word):
        self._expect_op("(", f"after '{word}'")
        cond = self._expr()
        self._expect_op(")", "to close the condition")
        return cond

    def _if(self):
        t = self._advance()
        cond = self._paren_cond("agar")
        then = self._block("the 'agar' body")
        orelse = None
        if self._is_kw("warna"):
            self._advance()
            orelse = self._if() if self._is_kw("agar") else self._block("the 'warna' body")
        return Node("If", t.line, t.col, cond=cond, then=then, orelse=orelse)

    def _assign_or_call(self):
        t = self._peek()
        target = self._expr()
        if self._is_kw("meindalo"):
            self._advance()
            if target.kind not in ("Name", "Index", "Member"):
                raise self._err("left side of 'meindalo' must be a variable, element or field", t)
            value = self._expr()
            self._expect_op(";", "at the end of an assignment")
            return Node("Assign", t.line, t.col, target=target, value=value)
        if target.kind != "Call":
            if target.kind == "BinOp" and target.op == "==":
                raise self._err("'=' compares in citu, use 'meindalo' to assign", t)
            raise self._err("expected 'meindalo' or a function call; this statement does nothing", t)
        self._expect_op(";", "after a call")
        return Node("ExprStmt", t.line, t.col, expr=target)

    # ---- expressions ---------------------------------------------------
    # ya (lowest), then aur, then nahi, then the arithmetic levels in _LEVELS.
    def _expr(self):
        left = self._and_expr()
        while self._is_kw("ya"):
            op = self._advance()
            left = Node("BinOp", op.line, op.col, op=_INTERNAL["ya"], left=left,
                        right=self._and_expr())
        return left

    def _and_expr(self):
        left = self._not_expr()
        while self._is_kw("aur"):
            op = self._advance()
            left = Node("BinOp", op.line, op.col, op=_INTERNAL["aur"], left=left,
                        right=self._not_expr())
        return left

    def _not_expr(self):
        t = self._peek()
        if self._is_kw("nahi"):
            self._advance()
            return Node("UnOp", t.line, t.col, op=_INTERNAL["nahi"], operand=self._not_expr())
        return self._binary(0)

    def _binary(self, level):
        if level == len(_LEVELS):
            return self._unary()
        left = self._binary(level + 1)
        while True:
            t = self._peek()
            if t.kind == OP and t.lexeme in _NOT_CITU:
                raise self._err(f"'{t.lexeme}' is not a citu operator, {_NOT_CITU[t.lexeme]}")
            if not (t.kind == OP and t.lexeme in _LEVELS[level]):
                return left
            op = self._advance()
            right = self._binary(level + 1)
            left = Node("BinOp", op.line, op.col, op=_INTERNAL.get(op.lexeme, op.lexeme),
                        left=left, right=right)

    def _unary(self):
        t = self._peek()
        if t.kind == OP and t.lexeme == "!":
            raise self._err(f"'!' is not a citu operator, {_NOT_CITU['!']}")
        if t.kind == OP and t.lexeme == "-":
            self._advance()
            return Node("UnOp", t.line, t.col, op=t.lexeme, operand=self._unary())
        return self._postfix()

    def _postfix(self):
        node = self._primary()
        while True:
            t = self._peek()
            if self._accept_op("["):
                idx = self._expr()
                self._expect_op("]", "to close the index")
                node = Node("Index", t.line, t.col, base=node, index=idx)
            elif self._accept_op("."):
                node = Node("Member", t.line, t.col, base=node,
                            field=self._expect_ident("a field name").lexeme)
            else:
                return node

    def _primary(self):
        t = self._peek()
        if t.kind == INT_LITERAL:
            self._advance()
            return Node("IntLit", t.line, t.col, value=t.value)
        if t.kind == FLOAT_LITERAL:
            self._advance()
            return Node("FloatLit", t.line, t.col, value=t.value)
        if t.kind == CHAR_LITERAL:
            self._advance()
            return Node("CharLit", t.line, t.col, value=t.value)
        if t.kind == IDENTIFIER:
            self._advance()
            if self._accept_op("("):
                args = []
                if not self._is_op(")"):
                    while True:
                        args.append(self._expr())
                        if not self._accept_op(","):
                            break
                self._expect_op(")", "to close the call")
                return Node("Call", t.line, t.col, name=t.lexeme, args=args)
            return Node("Name", t.line, t.col, name=t.lexeme)
        if self._accept_op("("):
            inner = self._expr()
            self._expect_op(")", "to close the parenthesis")
            return inner
        raise self._err(f"expected an expression, found {self._describe(t)}")


def parse_tokens(tokens):
    return Parser(tokens).parse_program()