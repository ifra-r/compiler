"""Generic AST node plus (de)serialisation to plain dicts.

Every node is: kind, line, col, and a bag of named attributes. They hold
strings, numbers, None, nodes, or lists of nodes. Later phases can read
`node.name`, `node.body` and so on directly.
"""


class Node:
    __slots__ = ("kind", "line", "col", "attrs")

    def __init__(self, kind, line, col, **attrs):
        self.kind = kind
        self.line = line
        self.col = col
        self.attrs = attrs

    def __getattr__(self, name):
        try:
            return self.attrs[name]
        except KeyError:
            raise AttributeError(name) from None

    def __repr__(self):
        return f"Node({self.kind}@{self.line}:{self.col})"

    def to_dict(self):
        d = {"kind": self.kind, "line": self.line, "col": self.col}
        for key, val in self.attrs.items():
            d[key] = _encode(val)
        return d

    @staticmethod
    def from_dict(d):
        attrs = {k: _decode(v) for k, v in d.items() if k not in ("kind", "line", "col")}
        return Node(d["kind"], d["line"], d["col"], **attrs)


def _encode(v):
    if isinstance(v, Node):
        return v.to_dict()
    if isinstance(v, list):
        return [_encode(x) for x in v]
    return v


def _decode(v):
    if isinstance(v, dict):
        return Node.from_dict(v)
    if isinstance(v, list):
        return [_decode(x) for x in v]
    return v


def format_tree(node, indent=0, label=""):
    """Indented, human friendly dump. For eyeballs, not for other modules."""
    pad = "  " * indent
    scalars = {k: v for k, v in node.attrs.items()
               if not isinstance(v, (Node, list))}
    extra = " ".join(f"{k}={v!r}" for k, v in scalars.items())
    out = [f"{pad}{label}{node.kind} {extra}".rstrip()]
    for key, val in node.attrs.items():
        if isinstance(val, Node):
            out.append(format_tree(val, indent + 1, f"{key}: "))
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, Node):
                    out.append(format_tree(item, indent + 1, f"{key}: "))
    return "\n".join(out)