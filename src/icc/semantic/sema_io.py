"""Sema file writer and reader. Format: JSON.

{"format": "icc-sema", "version": 1, "source": "demo.citu", "ast_file": "demo.ast.json",
 "scopes":  [ {"id": 0, "parent": null, "kind": "global", "owner": null}, ... ],
 "symbols": [ {"id": 0, "name": "total", "kind": "var", "type": "int32", "scope": 0, ...},
              {"id": 1, "name": "square", "kind": "func", "ret_type": "int32",
               "params": ["int32"], "defined": true, ...}, ... ],
 "structs": [ {"name": "Point", "fields": [{"name": "x", "type": "int32"}, ...]} ],
 "ast": { ... the parse tree, now with etype / sym fields and Cast nodes ... }}
"""
import json

from ..parser.ast import Node

FORMAT = "icc-sema"
VERSION = 1


def write_sema(path, program: Node, tables: dict, source, ast_file):
    doc = {"format": FORMAT, "version": VERSION, "source": source, "ast_file": ast_file,
           "scopes": tables["scopes"], "symbols": tables["symbols"],
           "structs": tables["structs"], "ast": program.to_dict()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")


def read_sema(path):
    """Returns (program node, tables dict, source)."""
    with open(path, "r", encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("format") != FORMAT or doc.get("version") != VERSION:
        raise ValueError(f"{path} is not an {FORMAT} v{VERSION} file")
    tables = {k: doc[k] for k in ("scopes", "symbols", "structs")}
    return Node.from_dict(doc["ast"]), tables, doc["source"]