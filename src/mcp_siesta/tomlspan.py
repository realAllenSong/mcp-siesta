"""Enough TOML for Codex's ~/.codex/config.toml, standard library only (tomllib arrived in Python 3.11 and cannot
write): a parser that also records where every table header sits, a writer for values, and the text span of one
`[mcp_servers.NAME]` block (with its sub-tables) so that block can be swapped without touching the rest of the file.
"""
from __future__ import annotations

import json
import re

BARE = re.compile(r"[A-Za-z0-9_-]+")
NUM = re.compile(r"[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|inf|nan|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?)")
DATE = re.compile(r"(?i)\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?|\d{2}:\d{2}:\d{2}(?:\.\d+)?")
ESC = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\", "e": "\x1b"}


class TOMLError(ValueError):
    pass


class Parser:
    def __init__(self, text: str):
        self.t, self.i = text, 1 if text.startswith("\ufeff") else 0
        self.data: dict = {}
        self.headers = []  # (line start, line end incl. newline, path, is_array)
        self.defined = set()  # tables given a [header], to refuse a second one (invalid TOML)

    def err(self, msg):
        line = self.t.count("\n", 0, self.i) + 1
        raise TOMLError(f"line {line}: {msg}")

    def ws(self):  # spaces and tabs
        while self.i < len(self.t) and self.t[self.i] in " \t":
            self.i += 1

    def ws_nl(self):  # spaces, newlines and comments (inside arrays)
        while self.i < len(self.t):
            c = self.t[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif c == "#":
                j = self.t.find("\n", self.i)
                self.i = len(self.t) if j < 0 else j + 1
            else:
                break

    def eol(self):
        self.ws()
        if self.i < len(self.t) and self.t[self.i] == "#":
            j = self.t.find("\n", self.i)
            self.i = len(self.t) if j < 0 else j
        if self.i < len(self.t) and self.t[self.i] == "\r":
            self.i += 1
        if self.i < len(self.t):
            if self.t[self.i] != "\n":
                self.err("expected the end of the line")
            self.i += 1

    def key_part(self) -> str:
        self.ws()
        t = self.t
        if t.startswith('"', self.i):
            return self.basic_string()
        if t.startswith("'", self.i):
            return self.literal_string()
        m = BARE.match(t, self.i)
        if not m:
            self.err("expected a key")
        self.i = m.end()
        return m.group(0)

    def key(self) -> list:
        parts = [self.key_part()]
        while True:
            self.ws()
            if self.i < len(self.t) and self.t[self.i] == ".":
                self.i += 1
                parts.append(self.key_part())
            else:
                return parts

    def basic_string(self) -> str:
        t, i, out = self.t, self.i + 1, []
        while True:
            if i >= len(t) or t[i] == "\n":
                self.err("unterminated string")
            c = t[i]
            if c == '"':
                self.i = i + 1
                return "".join(out)
            if c == "\\":
                e = t[i + 1:i + 2]
                if e in ESC:
                    out.append(ESC[e])
                    i += 2
                elif e in ("u", "U"):
                    n = 4 if e == "u" else 8
                    out.append(chr(int(t[i + 2:i + 2 + n], 16)))
                    i += 2 + n
                else:
                    self.err(f"bad escape \\{e}")
            else:
                out.append(c)
                i += 1

    def literal_string(self) -> str:
        j = self.t.find("'", self.i + 1)
        if j < 0 or "\n" in self.t[self.i:j]:
            self.err("unterminated string")
        s = self.t[self.i + 1:j]
        self.i = j + 1
        return s

    def ml_basic(self) -> str:
        t, i, out = self.t, self.i + 3, []
        if t.startswith("\r\n", i):
            i += 2
        elif t.startswith("\n", i):
            i += 1
        while True:
            if i >= len(t):
                self.err("unterminated multi-line string")
            if t.startswith('"""', i):
                extra = 0
                while t.startswith('"', i + 3 + extra) and extra < 2:
                    extra += 1
                out.append('"' * extra)
                self.i = i + 3 + extra
                return "".join(out)
            c = t[i]
            if c == "\\":
                e = t[i + 1:i + 2]
                if e in ESC:
                    out.append(ESC[e])
                    i += 2
                elif e in ("u", "U"):
                    n = 4 if e == "u" else 8
                    out.append(chr(int(t[i + 2:i + 2 + n], 16)))
                    i += 2 + n
                elif e in (" ", "\t", "\r", "\n"):  # line-ending backslash: trim up to the next non-space
                    i += 1
                    while i < len(t) and t[i] in " \t\r\n":
                        i += 1
                else:
                    self.err(f"bad escape \\{e}")
            else:
                out.append(c)
                i += 1

    def ml_literal(self) -> str:
        i = self.i + 3
        if self.t.startswith("\r\n", i):
            i += 2
        elif self.t.startswith("\n", i):
            i += 1
        j = self.t.find("'''", i)
        if j < 0:
            self.err("unterminated multi-line string")
        extra = 0
        while self.t.startswith("'", j + 3 + extra) and extra < 2:
            extra += 1
        s = self.t[i:j + extra]
        self.i = j + 3 + extra
        return s

    def value(self):
        self.ws()
        t, i = self.t, self.i
        if t.startswith('"""', i):
            return self.ml_basic()
        if t.startswith("'''", i):
            return self.ml_literal()
        if t.startswith('"', i):
            return self.basic_string()
        if t.startswith("'", i):
            return self.literal_string()
        if t.startswith("[", i):
            self.i += 1
            arr = []
            while True:
                self.ws_nl()
                if self.t.startswith("]", self.i):
                    self.i += 1
                    return arr
                arr.append(self.value())
                self.ws_nl()
                if self.t.startswith(",", self.i):
                    self.i += 1
                elif self.t.startswith("]", self.i):
                    self.i += 1
                    return arr
                else:
                    self.err("expected ',' or ']'")
        if t.startswith("{", i):
            self.i += 1
            tbl: dict = {}
            self.ws_nl()  # TOML 1.1: newlines, comments and a trailing comma inside inline tables
            if self.t.startswith("}", self.i):
                self.i += 1
                return tbl
            while True:
                k = self.key()
                self.ws()
                if not self.t.startswith("=", self.i):
                    self.err("expected '='")
                self.i += 1
                self.assign(tbl, k, self.value())
                self.ws_nl()
                if self.t.startswith(",", self.i):
                    self.i += 1
                    self.ws_nl()
                    if self.t.startswith("}", self.i):
                        self.i += 1
                        return tbl
                elif self.t.startswith("}", self.i):
                    self.i += 1
                    return tbl
                else:
                    self.err("expected ',' or '}'")
        if t.startswith("true", i):
            self.i += 4
            return True
        if t.startswith("false", i):
            self.i += 5
            return False
        m = DATE.match(t, i)
        if m:
            self.i = m.end()
            return m.group(0)
        m = NUM.match(t, i)
        if m:
            self.i = m.end()
            s = m.group(0).replace("_", "")
            if s.lstrip("+-") in ("inf", "nan"):
                return float(s)
            if s[:2] in ("0x", "0o", "0b"):
                return int(s, 0)
            return float(s) if any(c in s for c in ".eE") else int(s)
        self.err("expected a value")

    def assign(self, tbl: dict, path: list, v) -> None:
        for p in path[:-1]:
            tbl = tbl.setdefault(p, {})
            if not isinstance(tbl, dict):
                self.err(f"{p} is not a table")
        if path[-1] in tbl:
            self.err(f"duplicate key {'.'.join(path)}")
        tbl[path[-1]] = v

    def table(self, path: list, array: bool) -> dict:
        tbl = self.data
        for p in path[:-1]:
            tbl = tbl.setdefault(p, {})
            if isinstance(tbl, list):
                tbl = tbl[-1]
        last = path[-1]
        if array:
            lst = tbl.setdefault(last, [])
            lst.append({})
            return lst[-1]
        tbl = tbl.setdefault(last, {})
        return tbl[-1] if isinstance(tbl, list) else tbl

    def parse(self) -> dict:
        cur = self.data
        while True:
            self.ws_nl()
            if self.i >= len(self.t):
                return self.data
            start = self.t.rfind("\n", 0, self.i) + 1
            if self.t.startswith("[", self.i):
                array = self.t.startswith("[[", self.i)
                self.i += 2 if array else 1
                path = self.key()
                self.ws()
                close = "]]" if array else "]"
                if not self.t.startswith(close, self.i):
                    self.err(f"expected '{close}'")
                self.i += len(close)
                self.eol()
                if not array:
                    if tuple(path) in self.defined:
                        self.err(f"table [{'.'.join(path)}] defined twice")
                    self.defined.add(tuple(path))
                self.headers.append((start, self.i, path, array))
                cur = self.table(path, array)
            else:
                k = self.key()
                self.ws()
                if not self.t.startswith("=", self.i):
                    self.err("expected '='")
                self.i += 1
                self.assign(cur, k, self.value())
                self.eol()


def loads(text: str) -> dict:
    return Parser(text).parse()


def headers(text: str) -> list:
    p = Parser(text)
    p.parse()
    return p.headers


# ---------------------------------------------------------------- writing

def key(k: str) -> str:
    return k if BARE.fullmatch(k) else json.dumps(k, ensure_ascii=False)


def value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)  # JSON's escapes are all valid TOML basic-string escapes
    if isinstance(v, list):
        return "[" + ", ".join(value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{key(k)} = {value(x)}" for k, x in v.items()) + " }" if v else "{}"
    raise TypeError(f"cannot write {type(v).__name__} as TOML")


def table_text(header_line: str, path: list, body: dict) -> str:
    """header_line verbatim, then the scalar keys of body, then each sub-table as its own [path.sub] section."""
    lines = [header_line.rstrip("\r\n")]
    subs = []
    for k, v in body.items():
        if isinstance(v, dict) and v:
            subs.append((k, v))
        else:
            lines.append(f"{key(k)} = {value(v)}")
    out = "\n".join(lines) + "\n"
    for k, v in subs:
        sub_path = path + [k]
        out += "\n" + table_text("[" + ".".join(key(p) for p in sub_path) + "]", sub_path, v)
    return out


# ---------------------------------------------------------------- one server's block

def server_blocks(text: str, table: str = "mcp_servers") -> dict:
    """name -> (start, end) of each `[table.NAME]` block, sub-tables included, without the blank or comment lines
    that end it (they introduce whatever follows)."""
    hs = headers(text)
    blocks = {}
    for idx, (start, _end, path, array) in enumerate(hs):
        if array or len(path) != 2 or path[0] != table:
            continue
        name = path[1]
        stop = len(text)
        for start2, _e2, path2, _a2 in hs[idx + 1:]:
            if path2[:2] != [table, name]:
                stop = start2
                break
        # trim trailing blank and comment lines back to the end of the block's last content line
        body = text[start:stop]
        lines = body.splitlines(keepends=True)
        while len(lines) > 1 and (not lines[-1].strip() or lines[-1].lstrip().startswith("#")):
            lines.pop()
        blocks[name] = (start, start + sum(len(x) for x in lines))
    return blocks
