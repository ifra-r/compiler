"""The citu lexer. Longest match wins, keywords come from the symbol table."""
import io
import string

from ..errors import CompileErrors, Diagnostic
from .buffer import DEFAULT_BLOCK_SIZE, TwoBufferReader
from .tokens import (CHAR_LITERAL, EOF, FLOAT_LITERAL, IDENTIFIER, INT_LITERAL,
                     KEYWORD, OP, LexSymbolTable, Token)

_LETTERS = set(string.ascii_letters + "_")
_DIGITS = set(string.digits)
_ALNUM = _LETTERS | _DIGITS
_WHITESPACE = set(" \t\r\n\f\v")
_SINGLE = set("+-*%(){}[];,.")
_ESCAPES = {"n": "\n", "t": "\t", "0": "\0", "\\": "\\", "'": "'"}


def _in(c, charset):
    return c != "" and c in charset


class Lexer:
    def __init__(self, reader: TwoBufferReader, symtab: LexSymbolTable = None):
        self._r = reader
        self.symtab = symtab or LexSymbolTable()
        self.errors = []

    def _error(self, msg, line, col):
        self.errors.append(Diagnostic(msg, line, col))

    def tokenize(self):
        tokens = []
        while True:
            tok = self._next()
            if tok is None:          # a comment, or an error we recovered from
                continue
            tokens.append(tok)
            if tok.kind == EOF:
                break
        if self.errors:
            raise CompileErrors(self.errors)
        return tokens

    def _next(self):
        r = self._r
        line, col = r.line, r.col
        ch = r.getc()
        while _in(ch, _WHITESPACE):
            line, col = r.line, r.col
            ch = r.getc()
        if ch == "":
            return Token(EOF, "", line, col)
        if ch in _LETTERS:
            return self._word(ch, line, col)
        if ch in _DIGITS:
            return self._number(ch, line, col)
        if ch == "'":
            return self._char(line, col)
        if ch == "/":
            nxt = r.getc()
            if nxt == "/":
                self._skip_line_comment()
                return None
            if nxt == "*":
                self._skip_block_comment(line, col)
                return None
            r.retract()
            return Token(OP, "/", line, col)
        if ch in "<>=!":
            nxt = r.getc()
            if nxt == "=":
                return Token(OP, ch + "=", line, col)
            r.retract()
            return Token(OP, ch, line, col)
        if ch in "&|":
            nxt = r.getc()
            if nxt == ch:
                return Token(OP, ch * 2, line, col)
            r.retract()
            self._error(f"'{ch}' alone is not an operator, did you mean '{ch * 2}'?", line, col)
            return None
        if ch in _SINGLE:
            return Token(OP, ch, line, col)
        self._error(f"unexpected character {ch!r}", line, col)
        return None

    def _word(self, first, line, col):
        r = self._r
        chars = [first]
        while True:
            c = r.getc()
            if _in(c, _ALNUM):
                chars.append(c)
            else:
                r.retract()
                break
        lexeme = "".join(chars)
        sym = self.symtab.install(lexeme)
        kind = KEYWORD if self.symtab.is_keyword(sym) else IDENTIFIER
        return Token(kind, lexeme, line, col, sym=sym)

    def _number(self, first, line, col):
        r = self._r
        chars = [first]
        is_float = False
        c = r.getc()
        while _in(c, _DIGITS):
            chars.append(c)
            c = r.getc()
        if c == ".":
            is_float = True
            chars.append(c)
            c = r.getc()
            if not _in(c, _DIGITS):
                r.retract()
                self._error("malformed number, digits expected after '.'", line, col)
                return None
            while _in(c, _DIGITS):
                chars.append(c)
                c = r.getc()
        if _in(c, _LETTERS):             # things like 12abc
            while _in(c, _ALNUM):
                c = r.getc()
            r.retract()
            self._error("malformed number, letters glued to digits", line, col)
            return None
        r.retract()
        lexeme = "".join(chars)
        if is_float:
            return Token(FLOAT_LITERAL, lexeme, line, col, value=float(lexeme))
        return Token(INT_LITERAL, lexeme, line, col, value=int(lexeme))

    def _char(self, line, col):
        r = self._r
        c = r.getc()
        raw = "'" + c
        if c == "\\":
            e = r.getc()
            raw += e
            if e not in _ESCAPES or e == "":
                self._error(f"unknown escape sequence '\\{e}'", line, col)
                return None
            c = _ESCAPES[e]
        elif c in ("", "\n", "'"):
            if c == "\n":
                r.retract()
            self._error("bad character literal", line, col)
            return None
        close = r.getc()
        if close != "'":
            if close != "":
                r.retract()
            self._error("unterminated character literal", line, col)
            return None
        return Token(CHAR_LITERAL, raw + "'", line, col, value=c)

    def _skip_line_comment(self):
        while self._r.getc() not in ("\n", ""):
            pass

    def _skip_block_comment(self, line, col):
        prev = ""
        while True:
            c = self._r.getc()
            if c == "":
                self._error("unterminated block comment", line, col)
                return
            if prev == "*" and c == "/":
                return
            prev = c


def tokenize_file(path, block_size=DEFAULT_BLOCK_SIZE):
    """Lex a source file. Returns (tokens, symbol table)."""
    with open(path, "r", encoding="utf-8") as f:
        lexer = Lexer(TwoBufferReader(f, block_size))
        tokens = lexer.tokenize()
    return tokens, lexer.symtab


def tokenize_string(text, block_size=DEFAULT_BLOCK_SIZE):
    lexer = Lexer(TwoBufferReader(io.StringIO(text), block_size))
    return lexer.tokenize(), lexer.symtab