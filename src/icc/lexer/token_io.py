"""Token file writer and reader. Format: JSON, one token per line.

{
  "format": "icc-tokens", "version": 1, "source": "demo.citu",
  "symbols": [ {"id":0,"name":"int16","kind":"KEYWORD"}, ... ],
  "tokens": [
    {"kind":"KEYWORD","lexeme":"jabtak","line":3,"col":5,"sym":12},
    ...
  ]
}
"""
import json

from .tokens import Token

FORMAT = "icc-tokens"
VERSION = 1


def _token_dict(t: Token) -> dict:
    d = {"kind": t.kind, "lexeme": t.lexeme, "line": t.line, "col": t.col}
    if t.sym is not None:
        d["sym"] = t.sym
    if t.value is not None:
        d["value"] = t.value
    return d


def write_tokens(path, tokens, symtab, source):
    lines = ["{",
             f'  "format": "{FORMAT}", "version": {VERSION}, "source": {json.dumps(source)},',
             '  "symbols": [',
             ",\n".join("    " + json.dumps(e) for e in symtab.entries),
             "  ],",
             '  "tokens": [',
             ",\n".join("    " + json.dumps(_token_dict(t)) for t in tokens),
             "  ]",
             "}"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def read_tokens(path):
    """Returns (tokens, symbols, source)."""
    with open(path, "r", encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT or doc.get("version") != VERSION:
        raise ValueError(f"{path} is not an {FORMAT} v{VERSION} file")
    tokens = [Token(d["kind"], d["lexeme"], d["line"], d["col"],
                    d.get("sym"), d.get("value")) for d in doc["tokens"]]
    return tokens, doc["symbols"], doc["source"]