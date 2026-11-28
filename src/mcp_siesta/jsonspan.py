"""JSON (and JSONC: // and /* */ comments, as Gemini CLI's settings.json allows) parsed with the text span of every
value, so one entry can be replaced without reformatting the rest of the file. Replacing an entry and later putting
its original text back gives the original file byte for byte.
"""
from __future__ import annotations

import json
import re
from json.decoder import scanstring

NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")


class Node:
    __slots__ = ("value", "start", "end", "members")

    def __init__(self, value, start, end, members=None):
        self.value, self.start, self.end, self.members = value, start, end, members

    def get(self, key):
        """The member node for key (the last one if a key repeats, as JSON.parse does), or None."""
        if self.members is None:
            return None
        found = None
        for k, _ks, n in self.members:
            if k == key:
                found = n
        return found

    def key_start(self, key):
        found = None
        for k, ks, _n in self.members or []:
            if k == key:
                found = ks
        return found


class JSONSpanError(ValueError):
    pass


def _ws(t: str, i: int) -> int:
    n = len(t)
    while i < n:
        c = t[i]
        if c in " \t\r\n﻿":
            i += 1
        elif t.startswith("//", i):
            j = t.find("\n", i)
            i = n if j < 0 else j + 1
        elif t.startswith("/*", i):
            j = t.find("*/", i + 2)
            if j < 0:
                raise JSONSpanError(f"unterminated comment at {i}")
            i = j + 2
        else:
            break
    return i


def _value(t: str, i: int):
    i = _ws(t, i)
    if i >= len(t):
        raise JSONSpanError("unexpected end of input")
    c = t[i]
    if c == "{":
        start, members, obj = i, [], {}
        i = _ws(t, i + 1)
        if i < len(t) and t[i] == "}":
            return Node(obj, start, i + 1, members), i + 1
        while True:
            i = _ws(t, i)
            if i >= len(t) or t[i] != '"':
                if i < len(t) and t[i] == "}" and members:  # trailing comma
                    return Node(obj, start, i + 1, members), i + 1
                raise JSONSpanError(f"expected a key at {i}")
            ks = i
            key, i = scanstring(t, i + 1)
            i = _ws(t, i)
            if i >= len(t) or t[i] != ":":
                raise JSONSpanError(f"expected ':' at {i}")
            node, i = _value(t, i + 1)
            members.append((key, ks, node))
            obj[key] = node.value
            i = _ws(t, i)
            if i < len(t) and t[i] == ",":
                i += 1
                continue
            if i < len(t) and t[i] == "}":
                return Node(obj, start, i + 1, members), i + 1
            raise JSONSpanError(f"expected ',' or '}}' at {i}")
    if c == "[":
        start, arr = i, []
        i = _ws(t, i + 1)
        if i < len(t) and t[i] == "]":
            return Node(arr, start, i + 1), i + 1
        while True:
            i = _ws(t, i)
            if i < len(t) and t[i] == "]" and arr:
                return Node(arr, start, i + 1), i + 1
            node, i = _value(t, i)
            arr.append(node.value)
            i = _ws(t, i)
            if i < len(t) and t[i] == ",":
                i += 1
                continue
            if i < len(t) and t[i] == "]":
                return Node(arr, start, i + 1), i + 1
            raise JSONSpanError(f"expected ',' or ']' at {i}")
    if c == '"':
        s, j = scanstring(t, i + 1)
        return Node(s, i, j), j
    for lit, val in (("true", True), ("false", False), ("null", None)):
        if t.startswith(lit, i):
            return Node(val, i, i + len(lit)), i + len(lit)
    m = NUMBER.match(t, i)
    if m:
        txt = m.group(0)
        return Node(json.loads(txt), i, m.end()), m.end()
    raise JSONSpanError(f"unexpected {c!r} at {i}")


def parse(text: str) -> Node:
    if not text.strip():
        return Node({}, 0, 0, [])
    node, i = _value(text, 0)
    if _ws(text, i) != len(text):
        raise JSONSpanError(f"trailing data at {i}")
    return node


def line_indent(text: str, pos: int) -> str:
    """The whitespace that starts the line holding pos."""
    ls = text.rfind("\n", 0, pos) + 1
    m = re.match(r"[ \t]*", text[ls:pos])
    return m.group(0) if m else ""


def indent_unit(text: str):
    m = re.search(r"\n([ \t]+)\S", text)
    if not m:
        return 2
    w = m.group(1)
    return "\t" if w.startswith("\t") else len(w)


def render(value, base: str, unit) -> str:
    """value as JSON text whose first line continues an existing line and whose other lines start with base."""
    s = json.dumps(value, indent=unit, ensure_ascii=False)
    return s.replace("\n", "\n" + base)


def splice(text: str, start: int, end: int, new: str) -> str:
    return text[:start] + new + text[end:]


def insert_member(text: str, obj: Node, key: str, value_text: str | None = None, value=None) -> str:
    """Add "key": value at the end of object obj. value_text is used verbatim if given, else value is rendered."""
    unit = indent_unit(text)
    unit_s = "\t" if unit == "\t" else " " * unit
    if obj.members:
        last_key, last_ks, last = obj.members[-1]
        ind = line_indent(text, last_ks)
        vt = value_text if value_text is not None else render(value, ind, unit)
        return splice(text, last.end, last.end, f",\n{ind}{json.dumps(key, ensure_ascii=False)}: {vt}")
    if obj.end == 0:  # empty file
        vt = value_text if value_text is not None else render(value, unit_s, unit)
        return "{\n" + f"{unit_s}{json.dumps(key, ensure_ascii=False)}: {vt}" + "\n}\n"
    parent = line_indent(text, obj.start)
    ind = parent + unit_s
    vt = value_text if value_text is not None else render(value, ind, unit)
    return splice(text, obj.start, obj.end, "{\n" + f"{ind}{json.dumps(key, ensure_ascii=False)}: {vt}\n{parent}" + "}")
