"""The small TOML and span-keeping JSON parsers against the standard library's."""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcp_siesta import jsonspan, tomlspan  # noqa: E402

TOML = r'''
# comment
title = "TOML \"test\" \u00e9"
lit = 'C:\path\no-escape'
multi = """
line one \
  continued"""
mlit = """two
lines"""
int = 1_000
hex = 0xff
flt = -3.5e2
yes = true
date = 2026-11-28T10:00:00Z
arr = [1, 2,
  3, # inside
]
nested = [["a", 'b'], []]
inline = { a = 1, "b c" = "d", e.f = true }
dotted.key = "x"

[mcp_servers.my-server]
command = "npx"
args = ["-y", "@scope/pkg@1.0"]

[mcp_servers.my-server.env]
TOKEN = "${TOKEN}"

[mcp_servers."quoted name"]
command = "/bin/echo"

[[arr_of_tables]]
x = 1
[[arr_of_tables]]
x = 2
'''


def test_toml_matches_tomllib():
    tomllib = pytest.importorskip("tomllib")
    mine = tomlspan.loads(TOML)
    ref = tomllib.loads(TOML)
    ref["date"] = "2026-11-28T10:00:00Z"  # tomllib returns a datetime; ours keeps the text
    assert mine == ref


def test_toml_values_without_tomllib():
    d = tomlspan.loads(TOML)
    assert d["title"] == 'TOML "test" é' and d["lit"] == r"C:\path\no-escape"
    assert d["multi"] == "line one continued" and d["mlit"] == "two\nlines"
    assert d["int"] == 1000 and d["hex"] == 255 and d["flt"] == -350.0
    assert d["arr"] == [1, 2, 3] and d["inline"] == {"a": 1, "b c": "d", "e": {"f": True}}
    assert d["mcp_servers"]["my-server"]["env"] == {"TOKEN": "${TOKEN}"}
    assert d["arr_of_tables"] == [{"x": 1}, {"x": 2}]


def test_toml_blocks_and_writer_roundtrip():
    blocks = tomlspan.server_blocks(TOML)
    assert set(blocks) == {"my-server", "quoted name"}
    s, e = blocks["my-server"]
    block = TOML[s:e]
    assert block.startswith("[mcp_servers.my-server]") and "[mcp_servers.my-server.env]" in block
    assert "quoted name" not in block
    body = {"command": "/x/shim", "args": ["k"], "tool_timeout_sec": 2.5, "enabled_tools": ["a"], "env": {"A": "é\"\n"}}
    text = tomlspan.table_text('[mcp_servers."quoted name"]', ["mcp_servers", "quoted name"], body)
    assert tomlspan.loads(text) == {"mcp_servers": {"quoted name": body}}


def test_toml_errors():
    for bad in ('a = "unterminated', "a = 1\na = 2", "[t\nx=1", "a = [1, 2"):
        with pytest.raises(tomlspan.TOMLError):
            tomlspan.loads(bad)


JSONC = '''{
  // comment
  "a": [1, 2.5e3, -0, true, null, "\\u00e9 \\"q\\""],
  /* block */ "b": {"c": {}, "d": []},
  "a": "dup wins"
}'''


def test_json_spans():
    root = jsonspan.parse(JSONC)
    assert root.value == {"a": "dup wins", "b": {"c": {}, "d": []}}
    b = root.get("b")
    assert JSONC[b.start:b.end] == '{"c": {}, "d": []}'
    plain = json.dumps({"x": [1, {"y": "z"}], "w": "é"}, indent=4, ensure_ascii=False)
    assert jsonspan.parse(plain).value == json.loads(plain)


def test_json_insert_member_keeps_style():
    t = '{\n    "mcpServers": {\n        "a": {"command": "x"}\n    }\n}\n'
    root = jsonspan.parse(t)
    out = jsonspan.insert_member(t, root.get("mcpServers"), "b", value={"command": "y", "args": []})
    assert json.loads(out)["mcpServers"]["b"] == {"command": "y", "args": []}
    assert '\n        "b": {\n            "command": "y",' in out
    empty = '{\n  "mcpServers": {}\n}'
    out = jsonspan.insert_member(empty, jsonspan.parse(empty).get("mcpServers"), "n", value_text='{"command": "z"}')
    assert json.loads(out) == {"mcpServers": {"n": {"command": "z"}}}
    assert jsonspan.insert_member("", jsonspan.parse(""), "mcpServers", value={}) == '{\n  "mcpServers": {}\n}\n'


def test_toml_edge_cases():
    assert tomlspan.loads('﻿a = 1\n') == {"a": 1}
    assert tomlspan.loads("d = 1979-05-27t07:32:00z\n") == {"d": "1979-05-27t07:32:00z"}
    assert tomlspan.loads('t = {\n  a = 1, # c\n  b = 2,\n}\n') == {"t": {"a": 1, "b": 2}}
    with pytest.raises(tomlspan.TOMLError):
        tomlspan.loads("[a]\nx = 1\n[b]\n[a]\ny = 2\n")
    crlf = '[mcp_servers.s]\r\ncommand = "x"\r\n\r\n[other]\r\nk = 1\r\n'
    s, e = tomlspan.server_blocks(crlf)["s"]
    assert crlf[s:e] == '[mcp_servers.s]\r\ncommand = "x"\r\n'


def test_linux_proc_stat_parsing():
    from mcp_siesta.core import parse_proc_stat
    # a real /proc/PID/stat line, with a command name holding a space and a parenthesis
    raw = ("4242 (node (worker) x) S 4100 4242 4242 0 -1 4194560 1234 0 0 0 12 3 0 0 20 0 11 0 987654 "
           "1234567890 25000 18446744073709551615 1 1 0 0 0 0 0 16781312 134235650 0 0 0 17 3 0 0 0 0 0\n")
    assert parse_proc_stat(raw) == (4100, "987654")
    import sys as _s
    if _s.platform.startswith("linux"):
        import os as _o
        from mcp_siesta.core import ps_table
        t = ps_table()
        assert t[_o.getpid()][0] == _o.getppid()
