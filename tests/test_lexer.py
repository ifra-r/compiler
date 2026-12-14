import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from icc.errors import CompileErrors
from icc.lexer.buffer import TwoBufferReader
from icc.lexer.lexer import tokenize_string
from icc.lexer.token_io import read_tokens, write_tokens


def kinds(text, **kw):
    toks, _ = tokenize_string(text, **kw)
    return [(t.kind, t.lexeme) for t in toks if t.kind != "EOF"]


class BufferTests(unittest.TestCase):
    def drain(self, text, n):
        r = TwoBufferReader(io.StringIO(text), n)
        out = []
        while True:
            c = r.getc()
            if c == "":
                return "".join(out)
            out.append(c)

    def test_roundtrip_at_every_block_size(self):
        text = "abc\ndef gh\n" * 7
        for n in (1, 2, 3, 5, len(text), len(text) + 1, 4096):
            self.assertEqual(self.drain(text, n), text, n)

    def test_exact_multiple_of_block_size(self):
        self.assertEqual(self.drain("abcdef", 3), "abcdef")

    def test_empty_file(self):
        self.assertEqual(self.drain("", 4), "")

    def test_real_nul_in_source_is_not_eof(self):
        self.assertEqual(self.drain("a\0b", 2), "a\0b")

    def test_retract_and_positions(self):
        r = TwoBufferReader(io.StringIO("a\nb"), 2)
        r.getc(); r.getc()
        self.assertEqual((r.line, r.col), (2, 1))
        r.retract()
        self.assertEqual((r.line, r.col), (1, 2))
        self.assertEqual(r.getc(), "\n")


class LexerTests(unittest.TestCase):
    def test_keyword_vs_identifier(self):
        self.assertEqual(kinds("jabtak whiles"), [("KEYWORD", "jabtak"), ("IDENTIFIER", "whiles")])

    def test_forbidden_words_are_keywords(self):
        self.assertEqual(kinds("class do"), [("KEYWORD", "class"), ("KEYWORD", "do")])

    def test_longest_match(self):
        self.assertEqual([l for _, l in kinds("<= < == = != ! && ||")],
                         ["<=", "<", "==", "=", "!=", "!", "&&", "||"])

    def test_urdu_operator_words_are_keywords(self):
        self.assertEqual(kinds("meindalo aur ya nahi bahar kaam dhancha khali"),
                         [("KEYWORD", w) for w in ("meindalo", "aur", "ya", "nahi", "bahar",
                                                   "kaam", "dhancha", "khali")])

    def test_numbers_and_chars(self):
        toks, _ = tokenize_string("12 3.5 'a' '\\n'")
        self.assertEqual([t.value for t in toks[:-1]], [12, 3.5, "a", "\n"])

    def test_comments_skipped_and_divide_kept(self):
        self.assertEqual([l for _, l in kinds("a / b // x\n/* y */ c")], ["a", "/", "b", "c"])

    def test_same_tokens_for_any_block_size(self):
        demo = os.path.join(os.path.dirname(__file__), "..", "examples", "demo.citu")
        with open(demo) as f:
            src = f.read()
        expect = kinds(src)
        for n in (1, 2, 3, 7, 64):
            self.assertEqual(kinds(src, block_size=n), expect, n)

    def test_symbol_table_interns(self):
        toks, st = tokenize_string("a b a")
        self.assertEqual(toks[0].sym, toks[2].sym)
        self.assertNotEqual(toks[0].sym, toks[1].sym)

    def test_positions(self):
        toks, _ = tokenize_string("a\n  b")
        self.assertEqual((toks[1].line, toks[1].col), (2, 3))

    def test_errors_are_collected(self):
        with self.assertRaises(CompileErrors) as cm:
            tokenize_string("a @ b & c 12ab 1. /* open")
        self.assertEqual(len(cm.exception.diagnostics), 5)

    def test_token_file_roundtrip(self):
        toks, st = tokenize_string("int32 x;")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            write_tokens(p, toks, st, "t.citu")
            back, symbols, src = read_tokens(p)
        self.assertEqual(back, toks)
        self.assertEqual(symbols, st.entries)
        self.assertEqual(src, "t.citu")


if __name__ == "__main__":
    unittest.main()