"""Minimal, exact KiCad S-expression parser and serializer.

KiCad symbol libraries, footprints, schematics, PCBs and library tables all
use this S-expression syntax: whitespace-separated parenthesized lists of
atoms and double-quoted strings with backslash escapes.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.exceptions import ParseError


@dataclass(frozen=True)
class Quoted:
    """A string that appeared in double quotes in the source."""

    value: str


Node = str | Quoted | list["Node"]


def parse_sexpr(text: str) -> Node:
    roots = parse_all(text)
    if len(roots) != 1:
        raise ParseError(f"Expected 1 root S-expression, got {len(roots)}")
    return roots[0]


def parse_all(text: str) -> list[Node]:
    stack: list[list[Node]] = [[]]
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch == ";":  # line comment
            nl = text.find("\n", i)
            i = n if nl == -1 else nl + 1
        elif ch == "(":
            new_list: list[Node] = []
            stack[-1].append(new_list)
            stack.append(new_list)
            i += 1
        elif ch == ")":
            if len(stack) == 1:
                raise ParseError(f"Unexpected ')' at offset {i}")
            stack.pop()
            i += 1
        elif ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\":
                    if i + 1 >= n:
                        raise ParseError("Trailing backslash in string")
                    nxt = text[i + 1]
                    buf.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            else:
                raise ParseError("Unterminated string literal")
            stack[-1].append(Quoted("".join(buf)))
        else:
            start = i
            while i < n and text[i] not in ' \t\r\n();"':
                i += 1
            stack[-1].append(text[start:i])
    if len(stack) != 1:
        raise ParseError("Unclosed '(' in S-expression")
    return stack[0]


def text_of(node: Node) -> str:
    if isinstance(node, Quoted):
        return node.value
    if isinstance(node, str):
        return node
    raise TypeError(f"Expected scalar S-expression node, got list")


def head(node: Node) -> str | None:
    if isinstance(node, list) and node and isinstance(node[0], str):
        return node[0]
    return None


def find_children(node: Node, tag: str) -> list[list[Node]]:
    if not isinstance(node, list):
        return []
    return [c for c in node[1:] if isinstance(c, list) and head(c) == tag]


def find_child(node: Node, tag: str) -> list[Node] | None:
    matches = find_children(node, tag)
    return matches[0] if matches else None


def scalar_attr(node: Node, tag: str, default: str = "") -> str:
    child = find_child(node, tag)
    if child and len(child) >= 2 and not isinstance(child[1], list):
        return text_of(child[1])
    return default


def serialize_sexpr(node: Node, indent: int = 0) -> str:
    if isinstance(node, Quoted):
        escaped = node.value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    if isinstance(node, str):
        return node
    if not node:
        return "()"
    # Keep short flat lists on one line, e.g. (name "foo")
    if all(not isinstance(c, list) for c in node):
        return "(" + " ".join(serialize_sexpr(c) for c in node) + ")"
    pad = "\t" * indent
    inner_pad = "\t" * (indent + 1)
    first = serialize_sexpr(node[0])
    parts = [f"({first}"]
    idx = 1
    while idx < len(node) and not isinstance(node[idx], list):
        parts[0] += " " + serialize_sexpr(node[idx])
        idx += 1
    for child in node[idx:]:
        parts.append(inner_pad + serialize_sexpr(child, indent + 1))
    return "\n".join(parts) + f"\n{pad})"
