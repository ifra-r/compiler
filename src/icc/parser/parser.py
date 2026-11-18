"""Recursive descent parser for citu (Dragon Book 4.4, predictive parsing).

Grammar (EBNF). Left recursion is replaced by loops, so every choice is made
by looking at one token (two or three for the struct definition check).

  Program   -> { StructDef | FuncOrGlobal }
  StructDef -> 'struct' id '{' Decl { Decl } '}' ';'
  Global    -> Type id [ '[' num ']' ] ';'
  Func      -> RetType id '(' [ Param { ',' Param } ] ')' ( ';' | Block )
  Block     -> '{' { Decl } { Stmt } '}'          declarations first, always
  Decl      -> Type id [ '[' num ']' ] ';'
  Stmt      -> If | While | 'break' ';' | 'return' [Expr] ';'
             | 'likho' Expr ';' | Block | Assign | Call ';'
  If        -> 'if' '(' Expr ')' Block [ 'else' ( If | Block ) ]
  While     -> 'while' '(' Expr ')' Block
  Assign    -> LValue '=' Expr ';'
  Expr      -> or > and > equality > relational > additive > multiplicative
               > unary ( '-' '!' ) > postfix ( [e] .f ) > primary
"""
from ..errors import CompileErrors, Diagnostic
from ..lexer.tokens import (CHAR_LITERAL, EOF, FLOAT_LITERAL, IDENTIFIER,
                            INT_LITERAL, KEYWORD, OP, TYPE_KEYWORDS)
from .ast import Node

_LEVELS = (("||",), ("&&",), ("==", "!="), ("<", ">", "<=", ">="),
           ("+", "-"), ("*", "/", "%"))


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
            raise self._err("classes are not supported in citu, use struct")
        if t.kind == KEYWORD and t.lexeme == "do":
            raise self._err("do while is not supported in citu, use while")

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
        if self._is_kw("struct") and self._is(IDENTIFIER, k=1) and self._is_op("{", 2):
            return self._struct_def()
        first = self._peek()
        ctype = self._type(allow_void=True)
        name = self._expect_ident("a name after the type")
        if self._is_op("("):
            return self._function(first, ctype, name)
        if ctype == "void":
            raise self._err("a variable cannot have type void", first)
        return self._decl_tail(first, ctype, name)

    def _struct_def(self):
        start = self._advance()
        name = self._advance()
        self._expect_op("{")
        fields = []
        while not self._is_op("}"):
            if self._peek().kind == EOF:
                raise self._err("unterminated struct definition")
            fields.append(self._decl())
        self._advance()
        if not fields:
            raise self._err(f"struct {name.lexeme} has no fields", start)
        self._expect_op(";", "after a struct definition")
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
        if t.kind == KEYWORD and t.lexeme == "void" and allow_void:
            self._advance()
            return "void"
        if t.kind == KEYWORD and t.lexeme == "struct":
            self._advance()
            return "struct " + self._expect_ident("a struct name").lexeme
        raise self._err(f"expected a type, found {self._describe(t)}")

    def _starts_decl(self):
        t = self._peek()
        return t.kind == KEYWORD and (t.lexeme in TYPE_KEYWORDS or t.lexeme == "struct")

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
            if t.lexeme == "if":
                return self._if()
            if t.lexeme == "while":
                self._advance()
                cond = self._paren_cond("while")
                return Node("While", t.line, t.col, cond=cond, body=self._block("the loop body"))
            if t.lexeme == "break":
                self._advance()
                self._expect_op(";", "after 'break'")
                return Node("Break", t.line, t.col)
            if t.lexeme == "return":
                self._advance()
                value = None if self._is_op(";") else self._expr()
                self._expect_op(";", "after 'return'")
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
        cond = self._paren_cond("if")
        then = self._block("the 'if' body")
        orelse = None
        if self._is_kw("else"):
            self._advance()
            orelse = self._if() if self._is_kw("if") else self._block("the 'else' body")
        return Node("If", t.line, t.col, cond=cond, then=then, orelse=orelse)

    def _assign_or_call(self):
        t = self._peek()
        target = self._expr()
        if self._accept_op("="):
            if target.kind not in ("Name", "Index", "Member"):
                raise self._err("left side of '=' must be a variable, element or field", t)
            value = self._expr()
            self._expect_op(";", "at the end of an assignment")
            return Node("Assign", t.line, t.col, target=target, value=value)
        if target.kind != "Call":
            raise self._err("expected '=' or a function call; this statement does nothing", t)
        self._expect_op(";", "after a call")
        return Node("ExprStmt", t.line, t.col, expr=target)

    # ---- expressions ---------------------------------------------------
    def _expr(self):
        return self._binary(0)

    def _binary(self, level):
        if level == len(_LEVELS):
            return self._unary()
        left = self._binary(level + 1)
        while self._peek().kind == OP and self._peek().lexeme in _LEVELS[level]:
            op = self._advance()
            right = self._binary(level + 1)
            left = Node("BinOp", op.line, op.col, op=op.lexeme, left=left, right=right)
        return left

    def _unary(self):
        t = self._peek()
        if t.kind == OP and t.lexeme in ("-", "!"):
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