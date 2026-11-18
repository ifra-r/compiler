"""AST file writer and reader. Format: JSON, indented, one node per object.

{"format": "icc-ast", "version": 1, "source": "demo.citu", "tokens": "demo.tokens.json",
 "ast": {"kind": "Program", "line": 1, "col": 1, "items": [ ... ]}}
"""
import json

from .ast import Node

FORMAT = "icc-ast"
VERSION = 1


def write_ast(path, program: Node, source, tokens_file):
    doc = {"format": FORMAT, "version": VERSION, "source": source,
           "tokens": tokens_file, "ast": program.to_dict()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")


def read_ast(path):
    """Returns (program node, source)."""
    with open(path, "r", encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT or doc.get("version") != VERSION:
        raise ValueError(f"{path} is not an {FORMAT} v{VERSION} file")
    return Node.from_dict(doc["ast"]), doc["source"]