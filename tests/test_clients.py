"""import / restore for every harness, in an isolated HOME: the entry becomes the shim (same name), the rest of the
file is untouched, the server works through the shim, and restore gives back the original file byte for byte."""
from __future__ import annotations

import json
import os
import sys

import pytest

from conftest import FAKE, PY, SHIM

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcp_siesta import jsonspan, tomlspan  # noqa: E402

J = json.dumps  # paths inside JSON fixtures

CLAUDE_CODE = """{
  "numStartups": 412,
  "theme": "dark",
  "mcpServers": {
    "remote-docs": {
      "type": "http",
      "url": "https://example.com/mcp"
    },
    "fake": {
      "type": "stdio",
      "command": %(py)s,
      "args": [
        %(fake)s,
        "fake",
        "5",
        "0.1"
      ],
      "env": {
        "GREETING": "${GREETING_SRC:-héllo}"
      }
    },
    "other": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "some-server"],
      "env": {}
    }
  },
  "projects": {
    "/tmp/p": {
      "mcpServers": {},
      "allowedTools": ["mcp__fake__echo"]
    }
  }
}
"""

CLAUDE_DESKTOP = """{
  "mcpServers": {
    "fake": {
      "command": %(py)s,
      "args": [%(fake)s, "fake", "5", "0.1"],
      "env": {"GREETING": "literal ${not a var}"}
    }
  },
  "preferences": {"menuBarEnabled": false}
}"""

CODEX = """# Codex settings
model = "gpt-5"
approval_policy = "on-request"

[mcp_servers.docs]
url = "https://example.com/mcp"

# the test server
[mcp_servers.fake]
command = %(py)s
args = [%(fake)s, "fake", "5", "0.1"]  # trailing comment
startup_timeout_sec = 20
tool_timeout_sec = 60.5
env_vars = ["PASS_ME"]

[mcp_servers.fake.env]
GREETING = 'héllo'

# profiles follow
[profiles.fast]
model = "gpt-5-mini"
"""

CURSOR = """{
  "mcpServers": {
    "fake": {
      "command": %(py)s,
      "args": [%(fake)s, "fake", "5", "0.1"],
      "env": {"GREETING": "${env:GREETING_SRC}", "WHERE": "${userHome}/x"}
    },
    "web": {"url": "https://example.com/sse"}
  }
}
"""

GEMINI = """{
  // Gemini CLI allows comments
  "theme": "Default",
  "mcpServers": {
    "fake": {
      "command": %(py)s,
      "args": [%(fake)s, "fake", "5", "0.1"],
      "env": {"GREETING": "$GREETING_SRC", "PW": "abc$def", "UNSET": "${NOT_SET_ANYWHERE}"},
      "timeout": 30000,
      "trust": false
    }
  },
  /* trailing block comment */
  "selectedAuthType": "oauth-personal"
}
"""

CASES = {  # config file, fixture, env and vars mode kept in servers.json, what the server then sees as GREETING
    "claude-code": (".claude.json", CLAUDE_CODE, {"GREETING": "${GREETING_SRC:-héllo}"}, None, "from-env"),
    "claude-desktop": ("Library/Application Support/Claude/claude_desktop_config.json" if sys.platform == "darwin"
                       else ".config/Claude/claude_desktop_config.json", CLAUDE_DESKTOP,
                       {"GREETING": "literal ${not a var}"}, "none", "literal ${not a var}"),
    "codex": (".codex/config.toml", CODEX, {"GREETING": "héllo"}, None, "héllo"),
    "cursor": (".cursor/mcp.json", CURSOR, {"GREETING": "${env:GREETING_SRC}", "WHERE": "${userHome}/x"}, "cursor",
               "from-env"),
    "gemini": (".gemini/settings.json", GEMINI, {"GREETING": "$GREETING_SRC", "PW": "abc$def",
                                                 "UNSET": "${NOT_SET_ANYWHERE}"}, "gemini", "from-env"),
}


def write_fixture(env, cid):
    rel, tmpl, *_ = CASES[cid]
    path = os.path.join(env.home, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = tmpl % {"py": J(PY), "fake": J(str(FAKE))}
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path, text


def entries(cid, text):
    if cid == "codex":
        return tomlspan.loads(text)["mcp_servers"]
    return jsonspan.parse(text).value["mcpServers"]


@pytest.mark.parametrize("cid", list(CASES))
def test_import_restore_roundtrip(env, cid):
    path, before = write_fixture(env, cid)
    r = env.cli("import", "fake", "--client", cid)
    assert "now go through" in r.stdout, r.stdout + r.stderr
    after = open(path, encoding="utf-8").read()
    old, new = entries(cid, before), entries(cid, after)
    assert set(old) == set(new)
    for name in old:
        if name != "fake":
            assert old[name] == new[name]  # other servers untouched
    shim = new["fake"]
    assert shim["command"] == env.shim and shim["args"] == ["fake"]
    if cid == "codex":  # client-side settings stay with the client
        assert shim["startup_timeout_sec"] == 20 and shim["tool_timeout_sec"] == 60.5
        assert "env" not in shim and "env_vars" not in shim
        rest_b, rest_a = tomlspan.loads(before), tomlspan.loads(after)
        rest_b.pop("mcp_servers"), rest_a.pop("mcp_servers")
        assert rest_a == rest_b
    elif cid == "gemini":
        assert shim["timeout"] == 30000 and shim["trust"] is False
        assert "// Gemini CLI allows comments" in after and "/* trailing block comment */" in after
    elif cid == "claude-code":
        assert shim["type"] == "stdio"
        assert jsonspan.parse(after).value["projects"] == jsonspan.parse(before).value["projects"]
    spec = json.load(open(os.path.join(env.rt, "servers.json")))["fake"]
    assert spec["command"] == PY and spec["args"] == [str(FAKE), "fake", "5", "0.1"]
    assert spec["env"] == CASES[cid][2] and spec.get("vars") == CASES[cid][3]
    if cid == "codex":
        assert spec["passEnv"] == ["PASS_ME"]
    # the server works through the shim, with its environment
    env.env["GREETING_SRC"], env.env["PASS_ME"] = "from-env", "passed"
    c = env.session("fake")
    assert c.handshake()["result"]["serverInfo"]["name"] == "fake"
    assert c.tool("echo", text="hi") == "hi"
    assert c.tool("getenv", var="GREETING") == CASES[cid][4]
    if cid == "codex":
        assert c.tool("getenv", var="PASS_ME") == "passed"  # env_vars come from the environment
    if cid == "cursor":
        assert c.tool("getenv", var="WHERE") == env.home + "/x"
    if cid == "gemini":  # as Gemini CLI does: an unset variable stays as written
        assert c.tool("getenv", var="PW") == "abc$def"
        assert c.tool("getenv", var="UNSET") == "${NOT_SET_ANYWHERE}"
    c.close()
    # restore: exactly the original bytes
    r = env.cli("restore", "--client", cid)
    assert "restored fake" in r.stdout, r.stdout + r.stderr
    assert open(path, encoding="utf-8").read() == before
    assert os.listdir(os.path.join(env.rt, "backups"))


def test_dry_run_changes_nothing(env):
    path, before = write_fixture(env, "claude-code")
    r = env.cli("import", "--all", "--dry-run")
    assert "Would move 2 entries (2 servers)" in r.stdout and "from Claude Code" in r.stdout
    assert "skip remote-docs: remote server" in r.stdout
    assert open(path).read() == before
    assert not os.path.exists(os.path.join(env.rt, "servers.json"))


@pytest.mark.parametrize("cmd", ["install", "import", "restore", "stop", "restart", "refresh", "migrate-mcp-lazy"])
def test_help_or_a_mistyped_option_never_runs_the_command(env, cmd):
    path, _ = write_fixture(env, "claude-code")
    env.cli("import", "--all")
    before = open(path).read()
    for flag in ("--help", "-h"):
        assert "mcp-siesta restore" in env.cli(cmd, flag).stdout
    r = env.cli(cmd, "--dryrun", check=False)
    assert r.returncode and "nothing was changed" in r.stderr
    assert open(path).read() == before


def test_one_server_shared_across_clients(env):
    """The same server in Claude Code and Codex becomes one daemon entry: one copy serves both."""
    p1, b1 = write_fixture(env, "claude-desktop")
    p2, b2 = write_fixture(env, "cursor")
    # make the two specs identical (no env) so they share one key
    for p in (p1, p2):
        d = json.load(open(p))
        d["mcpServers"]["fake"].pop("env")
        json.dump(d, open(p, "w"), indent=2)
    b1, b2 = open(p1).read(), open(p2).read()
    env.cli("import", "fake", "--client", "claude-desktop", "--client", "cursor")
    servers = json.load(open(os.path.join(env.rt, "servers.json")))
    assert list(servers) == ["fake"]
    assert entries("cursor", open(p2).read())["fake"]["args"] == ["fake"]
    a, b = env.session("fake"), env.session("fake")
    a.handshake(), b.handshake()
    assert a.tool("bump") == "1" and b.tool("bump") == "2"
    a.close(), b.close()
    env.cli("restore")
    assert open(p1).read() == b1 and open(p2).read() == b2


def test_same_name_different_server_gets_its_own_key(env):
    write_fixture(env, "claude-code")
    p, _ = write_fixture(env, "codex")
    env.cli("import", "fake", "--client", "claude-code", "--client", "codex")
    servers = json.load(open(os.path.join(env.rt, "servers.json")))
    assert set(servers) == {"fake", "fake@codex"}  # different env, so a different server
    assert tomlspan.loads(open(p).read())["mcp_servers"]["fake"]["args"] == ["fake@codex"]


def test_restore_leaves_a_hand_edited_entry(env):
    path, before = write_fixture(env, "cursor")
    env.cli("import", "fake", "--client", "cursor")
    d = json.load(open(path))
    d["mcpServers"]["fake"] = {"command": "something-else"}
    json.dump(d, open(path, "w"))
    r = env.cli("restore", "--client", "cursor")
    assert "changed since the import" in r.stdout
    assert json.load(open(path))["mcpServers"]["fake"] == {"command": "something-else"}
    r = env.cli("restore", "--client", "cursor", "--force")
    assert json.load(open(path))["mcpServers"]["fake"]["command"] == PY


def test_restore_puts_back_a_deleted_entry(env):
    path, before = write_fixture(env, "claude-desktop")
    env.cli("import", "fake", "--client", "claude-desktop")
    d = jsonspan.parse(open(path).read())
    d.value["mcpServers"].pop("fake")
    open(path, "w").write(json.dumps(d.value, indent=2))
    env.cli("restore", "--client", "claude-desktop")
    assert jsonspan.parse(open(path).read()).value["mcpServers"]["fake"]["command"] == PY


def test_add_and_snippet(env):
    r = env.cli("add", "hand", "--per-session", "--", PY, str(FAKE), "hand", "5", "0.1")
    assert "[mcp_servers.hand]" in r.stdout and '"mcpServers"' in r.stdout
    c = env.session("hand")
    c.handshake()
    assert c.tool("echo", text="x") == "x"
    assert json.load(open(os.path.join(env.rt, "servers.json")))["hand"]["perSession"] is True
    r = env.cli("clients")
    assert "Claude Code" in r.stdout and "no MCP of its own" in r.stdout


def test_symlinked_config_is_followed(env):
    path, before = write_fixture(env, "gemini")
    real = os.path.join(env.home, "dotfiles-settings.json")
    os.rename(path, real)
    os.symlink(real, path)
    env.cli("import", "fake", "--client", "gemini")
    assert os.path.islink(path)
    env.cli("restore", "--client", "gemini")
    assert os.path.islink(path) and open(real).read() == before


def test_migrate_from_mcp_lazy(env):
    """Entries that point at the old mcp-lazy shim move to mcp-siesta; restore gives back the pre-mcp-lazy entry."""
    legacy = os.path.join(env.home, ".mcp-lazy")
    os.makedirs(os.path.join(legacy, "bin"))
    orig = {"type": "stdio", "command": PY, "args": [str(FAKE), "fake", "5", "0.1"], "env": {}}
    json.dump({"fake": {"command": PY, "args": orig["args"], "idle": 120, "perSession": True, "orig": orig}},
              open(os.path.join(legacy, "servers.json"), "w"))
    lazy_entry = {"type": "stdio", "command": os.path.join(legacy, "bin", "mcp-lazy-shim"), "args": ["fake"], "env": {}}
    path = os.path.join(env.home, ".claude.json")
    json.dump({"numStartups": 3, "mcpServers": {"fake": lazy_entry, "remote": {"type": "http", "url": "https://x"}}},
              open(path, "w"), indent=2)
    r = env.cli("migrate-mcp-lazy", "--dry-run")
    assert "mcp-lazy-shim" in r.stdout and SHIM in r.stdout
    assert json.load(open(path))["mcpServers"]["fake"] == lazy_entry  # dry run wrote nothing
    env.cli("migrate-mcp-lazy")
    after = json.load(open(path))
    assert after["mcpServers"]["fake"]["command"] == env.shim and after["mcpServers"]["remote"]["url"] == "https://x"
    spec = json.load(open(os.path.join(env.rt, "servers.json")))["fake"]
    assert spec["idle"] == 120 and spec["perSession"] is True
    c = env.session("fake")
    c.handshake()
    assert c.tool("echo", text="moved") == "moved"
    c.close()
    env.cli("restore")
    assert json.load(open(path))["mcpServers"]["fake"] == orig


def test_crlf_file_roundtrip(env):
    path, before = write_fixture(env, "claude-desktop")
    crlf = before.replace("\n", "\r\n")
    open(path, "w", newline="").write(crlf)
    env.cli("import", "fake", "--client", "claude-desktop")
    after = open(path, newline="").read()
    assert "\r\n" in after and "\n" not in after.replace("\r\n", "")  # still CRLF everywhere
    env.cli("restore", "--client", "claude-desktop")
    assert open(path, newline="").read() == crlf


def test_codex_subtable_elsewhere_is_left_alone(env):
    p = os.path.join(env.home, ".codex", "config.toml")
    os.makedirs(os.path.dirname(p))
    text = (f'[mcp_servers.a]\ncommand = {J(PY)}\nargs = [{J(str(FAKE))}, "a", "5", "0.1"]\n\n'
            '[profiles.p]\nmodel = "x"\n\n[mcp_servers.a.tools.search]\napproval_mode = "approve"\n')
    open(p, "w").write(text)
    r = env.cli("import", "a", "--client", "codex")
    assert "skip a" in r.stdout and open(p).read() == text


def test_codex_app_native_servers_stay(env):
    """node_repl and computer use are wired per session by the Codex app (per-session pipes in env_vars, commands in
    or relative to its bundle): sharing one copy would cross sessions, so import leaves them alone."""
    p = os.path.join(env.home, ".codex", "config.toml")
    os.makedirs(os.path.dirname(p))
    text = ('[mcp_servers.node_repl]\ncommand = "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl"\n'
            'env_vars = ["BROWSER_USE_ACCESS_PIPE_PATH"]\n\n'
            '[mcp_servers.computer-use]\ncommand = "./Codex Computer Use.app/Contents/MacOS/Client"\nargs = ["mcp"]\ncwd = "."\n\n'
            f'[mcp_servers.a]\ncommand = {J(PY)}\nargs = [{J(str(FAKE))}, "a", "5", "0.1"]\n')
    open(p, "w").write(text)
    r = env.cli("import", "--all", "--client", "codex", "--dry-run")
    assert "Would move 1 entry (1 server)" in r.stdout, r.stdout + r.stderr
    assert "node_repl: managed by the Codex app" in r.stdout and "computer-use: managed by the Codex app" in r.stdout


def test_dry_run_creates_no_home(env):
    import shutil
    shutil.rmtree(env.rt, ignore_errors=True)
    path, before = write_fixture(env, "claude-code")
    env.cli("import", "--all", "--dry-run")
    assert not os.path.exists(env.rt), "a dry run must not create the runtime folder"


def test_a_whole_command_line_in_command_is_split(env):
    """Cursor accepts "command": "npx -y pkg@latest" with no args; the daemon must run it the same way."""
    from mcp_siesta import clients as C
    spec, why = C.get("cursor").to_spec({"command": f"{PY} {FAKE} a 5 0.1"}, "a")
    assert why is None and spec["command"] == PY and spec["args"] == [str(FAKE), "a", "5", "0.1"]
    spec, _ = C.get("cursor").to_spec({"command": PY}, "b")
    assert spec["command"] == PY and "args" not in spec


def test_a_server_that_fails_to_start_leaves_no_entry(env):
    p = os.path.join(env.home, ".cursor", "mcp.json")
    os.makedirs(os.path.dirname(p))
    before = json.dumps({"mcpServers": {"broken": {"command": "/no/such/binary"}}}, indent=2)
    open(p, "w").write(before)
    r = env.cli("import", "broken", "--client", "cursor")
    assert "unchanged" in r.stdout and open(p).read() == before
    servers = json.load(open(os.path.join(env.rt, "servers.json")))
    assert not any("broken" in k for k in servers.get("servers", servers)), servers
