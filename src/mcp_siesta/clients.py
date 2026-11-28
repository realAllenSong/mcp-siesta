"""Where each coding harness keeps its MCP servers, and how to swap one entry for the shim and back exactly.

Every edit is a text splice of one entry: the rest of the file (other servers, comments, key order, formatting) is
never rewritten, and restore puts the original entry text back byte for byte.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import time

from . import NAME, SHIM
from . import jsonspan, tomlspan

LAUNCH = ("command", "args", "env", "cwd", "envFile")


def newline_of(text: str) -> str:
    return "\r\n" if text and "\r\n" in text else "\n"


def with_newlines(raw: str, nl: str) -> str:
    return raw.replace("\r\n", "\n").replace("\n", nl) if nl != "\n" else raw


class Entry:
    def __init__(self, name, value, start, end, raw):
        self.name, self.value, self.start, self.end, self.raw = name, value, start, end, raw


class Unsupported(Exception):
    pass


def is_shim(value: dict, key: str | None = None) -> bool:
    cmd = value.get("command") or ""
    if os.path.basename(str(cmd)) != SHIM:
        return False
    return key is None or list(value.get("args") or []) == [key]


def map_strings(v, fn):
    if isinstance(v, str):
        return fn(v)
    if isinstance(v, list):
        return [map_strings(x, fn) for x in v]
    if isinstance(v, dict):
        return {k: map_strings(x, fn) for k, x in v.items()}
    return v


@contextlib.contextmanager
def mkdir_lock(path: str, stale_s: float = 10.0):
    """The lock Claude Code takes on ~/.claude.json (a `<file>.lock` directory, the proper-lockfile convention), so
    an edit never interleaves with a live session saving the same file."""
    lock = path + ".lock"
    for _ in range(200):
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            try:
                if time.time() - os.stat(lock).st_mtime > stale_s:
                    os.rmdir(lock)
                    continue
            except OSError:
                pass
            time.sleep(0.05)
    else:
        raise SystemExit(f"{lock} is held by another process; try again")
    try:
        yield
    finally:
        try:
            os.rmdir(lock)
        except OSError:
            pass


class Client:
    id = ""
    label = ""
    fmt = "json"
    binaries: tuple = ()
    app_paths: tuple = ()
    vars = "none"  # how the client itself expands variables in an entry (see core.expand)
    locks = False

    def path(self) -> str:
        raise NotImplementedError

    def detected(self) -> bool:
        return (os.path.exists(self.path()) or any(shutil.which(b) for b in self.binaries)
                or any(os.path.exists(os.path.expanduser(p)) for p in self.app_paths))

    def read(self):
        try:
            with open(self.path(), encoding="utf-8", newline="") as f:  # keep CRLF as it is
                return f.read()
        except FileNotFoundError:
            return None

    def write(self, text: str, expect: str | None) -> None:
        """Atomic replace of the real file (symlinks are followed, its mode kept), refusing if it changed since read."""
        path = os.path.realpath(self.path())
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lock = mkdir_lock(path) if self.locks else contextlib.nullcontext()
        with lock:
            cur = self.read()
            if cur != expect:
                raise RuntimeError(f"{self.path()} changed while {NAME} was editing it; run the command again")
            mode = os.stat(path).st_mode & 0o7777 if os.path.exists(path) else 0o600
            tmp = f"{path}.{NAME}-{os.getpid()}-{os.urandom(4).hex()}.tmp"
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)  # never readable by others, not even briefly
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                    f.write(text)
                os.chmod(tmp, mode)
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise

    # ---- format-specific
    def entries(self, text: str) -> dict:
        raise NotImplementedError

    def replace(self, text: str, e: Entry, new_raw: str) -> str:
        return text[:e.start] + new_raw + text[e.end:]

    def insert(self, text: str, name: str, raw: str) -> str:
        raise NotImplementedError

    def render(self, text: str, e: Entry, value: dict) -> str:
        raise NotImplementedError

    # ---- meaning
    def remote(self, v: dict) -> bool:
        return bool(v.get("url") or v.get("httpUrl") or v.get("serverUrl")
                    or (v.get("type") or "stdio") not in ("stdio",) or not v.get("command"))

    def to_spec(self, v: dict, name: str = ""):
        """(launch spec, None) or (None, why it stays as it is). The entry's text is kept as written; the daemon
        expands its variables by this client's rules (core.expand), so it means what it meant here."""
        if not isinstance(v, dict):
            return None, "not an object"
        if is_shim(v):
            return None, f"already behind {NAME}"
        if self.remote(v):
            return None, "remote server (nothing runs locally)"
        if v.get("disabled") is True or v.get("enabled") is False:
            return None, "disabled in this client"
        spec = {k: v[k] for k in LAUNCH if v.get(k) not in (None, "", [], {})}
        cmd = spec.get("command")
        if isinstance(cmd, str) and not spec.get("args") and " " in cmd.strip() and not os.path.exists(cmd):
            # Cursor (and some hand-written configs) put the whole command line in "command": "npx -y pkg@latest".
            # The client splits it like a shell would; so must the daemon (2026-11-28: two Cursor servers failed).
            import shlex
            try:
                parts = shlex.split(cmd)
            except ValueError:
                parts = []
            if parts:
                spec["command"], spec["args"] = parts[0], parts[1:]
        found = []
        map_strings(spec, lambda x: found.append("$" in x) or x)
        if any(found) and self.vars != "claude":
            spec["vars"] = self.vars
        return spec, None

    def client_only(self, v: dict) -> dict:
        return {k: x for k, x in v.items() if k not in LAUNCH and k != "type"}

    def shim_value(self, v: dict, shim: str, key: str) -> dict:
        out = {"command": shim, "args": [key]}
        if "type" in v:
            out = {"type": v["type"], **out}
        return {**out, **self.client_only(v)}


class JSONClient(Client):
    container = ("mcpServers",)

    def _obj(self, text):
        root = jsonspan.parse(text or "")
        node = root
        for k in self.container:
            node = node.get(k) if node.members is not None else None
            if node is None:
                return root, None
        return root, node

    def entries(self, text):
        _root, obj = self._obj(text)
        out = {}
        if obj is None or obj.members is None:
            return out
        for k, _ks, n in obj.members:
            out[k] = Entry(k, n.value, n.start, n.end, text[n.start:n.end])
        return out

    def render(self, text, e, value):
        ind = jsonspan.line_indent(text, e.start)
        return with_newlines(jsonspan.render(value, ind, jsonspan.indent_unit(text)), newline_of(text))

    def insert(self, text, name, raw):
        text = text or ""
        if newline_of(text) == "\r\n":  # work in LF, give the file back its CRLF
            return self.insert(text.replace("\r\n", "\n"), name, raw.replace("\r\n", "\n")).replace("\n", "\r\n")
        root, obj = self._obj(text)
        if obj is None:
            node, path = root, []
            for k in self.container:  # create the missing containers one level at a time
                child = node.get(k) if node.members is not None else None
                if child is None:
                    text = jsonspan.insert_member(text, node, k, value={})
                    root = jsonspan.parse(text)
                    node = root
                    for p in path + [k]:
                        node = node.get(p)
                else:
                    node = child
                path.append(k)
            obj = node
        return jsonspan.insert_member(text, obj, name, value_text=raw)


class ClaudeCode(JSONClient):
    id, label = "claude-code", "Claude Code"
    binaries = ("claude",)
    vars = "claude"  # ${VAR} and ${VAR:-default}, as in mcp-siesta's own servers.json
    locks = True

    def path(self):
        return os.path.expanduser("~/.claude.json")

    def shim_value(self, v, shim, key):
        return {"type": "stdio", "command": shim, "args": [key], "env": {}, **self.client_only(v)}


class ClaudeDesktop(JSONClient):
    id, label = "claude-desktop", "Claude Desktop"
    app_paths = ("/Applications/Claude.app", "~/Applications/Claude.app")

    def path(self):
        if sys.platform == "darwin":
            return os.path.expanduser("~/Library/Application Support/Claude/claude_desktop_config.json")
        return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                            "Claude", "claude_desktop_config.json")


class Cursor(JSONClient):
    id, label = "cursor", "Cursor"
    binaries = ("cursor-agent", "cursor")
    app_paths = ("/Applications/Cursor.app",)

    def path(self):
        return os.path.expanduser("~/.cursor/mcp.json")

    vars = "cursor"


class Gemini(JSONClient):
    id, label = "gemini", "Gemini CLI"
    binaries = ("gemini",)

    def path(self):
        return os.path.expanduser("~/.gemini/settings.json")

    vars = "gemini"

    def remote(self, v):
        return bool(v.get("url") or v.get("httpUrl") or not v.get("command"))


class Codex(Client):
    id, label, fmt = "codex", "Codex CLI", "toml"
    binaries = ("codex",)
    TABLE = "mcp_servers"

    def path(self):
        return os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "config.toml")

    def entries(self, text):
        if not text:
            return {}
        data = tomlspan.loads(text)
        blocks = tomlspan.server_blocks(text, self.TABLE)
        hs = tomlspan.headers(text)
        out = {}
        for name, v in (data.get(self.TABLE) or {}).items():
            s, e = blocks.get(name, (None, None))
            outside = s is None or any(p[:2] == [self.TABLE, name] and not (s <= hs_start < e)
                                       for hs_start, _e, p, _a in hs)
            if outside:  # defined inline, or its sub-tables are elsewhere in the file: left alone
                out[name] = Entry(name, v, None, None, None)
            else:
                out[name] = Entry(name, v, s, e, text[s:e])
        return out

    def remote(self, v):
        return bool(v.get("url") or not v.get("command"))

    # Servers the Codex app installs and wires per session (node_repl, computer use): their command lives in the
    # app bundle or is relative to it, and env_vars carry per-session pipe paths. One shared copy would hand one
    # session's pipes to another, so they stay where they are.
    NATIVE_NAMES = {"node_repl", "cua_repl", "computer-use", "computer_use"}
    NATIVE_PATHS = ("/ChatGPT.app/", "/Codex.app/", "Codex Computer Use.app/")

    def native(self, name: str, v: dict) -> bool:
        cmd = str(v.get("command") or "")
        return (name in self.NATIVE_NAMES or any(x in cmd for x in self.NATIVE_PATHS)
                or (cmd.startswith("./") and str(v.get("cwd") or "") in ("", ".")))

    def to_spec(self, v, name: str = ""):
        if isinstance(v, dict) and self.native(name, v):
            return None, "managed by the Codex app (per-session native server)"
        spec, why = super().to_spec(v)
        if spec is not None and v.get("env_vars"):
            spec["passEnv"] = list(v["env_vars"])  # copied from the environment, as Codex does
        return spec, why

    def client_only(self, v):
        return {k: x for k, x in v.items() if k not in LAUNCH and k not in ("env_vars", "type")}

    def render(self, text, e, value):
        header = e.raw.splitlines()[0] if e.raw else f"[{self.TABLE}.{tomlspan.key(e.name)}]"
        out = tomlspan.table_text(header, [self.TABLE, e.name], value).rstrip("\n") + (
            "\n" if e.raw and e.raw.endswith("\n") else "")
        return with_newlines(out, newline_of(text))

    def insert(self, text, name, raw):
        text = text or ""
        nl = newline_of(text)
        if text and not text.endswith("\n"):
            text += nl
        return text + (nl if text.strip() else "") + raw + ("" if raw.endswith("\n") else nl)


CLIENTS = [ClaudeCode(), ClaudeDesktop(), Codex(), Cursor(), Gemini()]
BY_ID = {c.id: c for c in CLIENTS}
ALIASES = {"claude": "claude-code", "desktop": "claude-desktop", "cursor-agent": "cursor", "gemini-cli": "gemini",
           "codex-cli": "codex"}


def get(cid: str) -> Client:
    cid = ALIASES.get(cid, cid)
    if cid not in BY_ID:
        raise SystemExit(f"unknown client {cid!r}; known: {', '.join(BY_ID)} (Pi: see integrations/pi)")
    return BY_ID[cid]


def check_edit(client: Client, before: str, after: str, changed: dict) -> None:
    """Refuse an edit unless the new file parses, the entries in `changed` (name -> expected value, None for "any")
    say what they should, and every other entry is exactly as it was."""
    try:
        old, new = client.entries(before or ""), client.entries(after)
    except ValueError as e:
        raise RuntimeError(f"refusing to write {client.path()}: the edited file would not parse ({e})") from None
    for n in set(old) | set(new):
        if n in changed:
            if n not in new or (changed[n] is not None and new[n].value != changed[n]):
                raise RuntimeError(f"refusing to write {client.path()}: {n} did not come out as intended")
        elif n not in old or n not in new or old[n].value != new[n].value:
            raise RuntimeError(f"refusing to write {client.path()}: {n} would have changed")


def uses_cwd(spec: dict) -> bool:
    """Does the server need the session's folder (then it gets one copy per session)?"""
    token = {"cursor": "${workspaceFolder", "gemini": None, "none": None}.get(spec.get("vars") or "claude", "${cwd}")
    found = []
    map_strings({k: spec.get(k) for k in LAUNCH}, lambda x: found.append(bool(token) and token in x) or x)
    return any(found)
