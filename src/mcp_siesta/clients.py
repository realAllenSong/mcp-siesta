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


def escape_literal(v):
    """For clients that do not expand variables: keep a literal ${ literal in mcp-siesta's own syntax."""
    if isinstance(v, str):
        return v.replace("${", "$${")
    if isinstance(v, list):
        return [escape_literal(x) for x in v]
    if isinstance(v, dict):
        return {k: escape_literal(x) for k, x in v.items()}
    return v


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
    expands = "none"  # how the client itself expands variables in an entry
    locks = False

    def path(self) -> str:
        raise NotImplementedError

    def detected(self) -> bool:
        return (os.path.exists(self.path()) or any(shutil.which(b) for b in self.binaries)
                or any(os.path.exists(os.path.expanduser(p)) for p in self.app_paths))

    def read(self):
        try:
            with open(self.path(), encoding="utf-8") as f:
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
            tmp = f"{path}.{NAME}-tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.chmod(tmp, mode)
            os.replace(tmp, path)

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

    def normalize(self, v):
        """The client's variable syntax in mcp-siesta's: ${VAR}, ${VAR:-fallback}, ${cwd}, $${ for a literal."""
        return escape_literal(v)

    def to_spec(self, v: dict):
        """(launch spec, None) or (None, why it stays as it is)."""
        if not isinstance(v, dict):
            return None, "not an object"
        if is_shim(v):
            return None, f"already behind {NAME}"
        if self.remote(v):
            return None, "remote server (nothing runs locally)"
        if v.get("disabled") is True or v.get("enabled") is False:
            return None, "disabled in this client"
        spec = {}
        for k in LAUNCH:
            if v.get(k) not in (None, "", [], {}):
                spec[k] = self.normalize(v[k])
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
        return jsonspan.render(value, ind, jsonspan.indent_unit(text))

    def insert(self, text, name, raw):
        text = text or ""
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
    expands = "claude"
    locks = True

    def path(self):
        return os.path.expanduser("~/.claude.json")

    def normalize(self, v):
        return v  # Claude Code expands ${VAR} and ${VAR:-default}, as mcp-siesta does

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

    def normalize(self, v):
        def fix(s: str) -> str:
            if "${workspaceFolderBasename}" in s:
                raise Unsupported("uses ${workspaceFolderBasename}")
            s = s.replace("${", "\0")  # protect, then translate the variables Cursor knows
            s = re.sub(r"\0env:([A-Za-z_][A-Za-z0-9_]*)\}", r"${\1:-}", s)  # unset: empty, as in Cursor
            s = s.replace("\0userHome}", "${HOME}").replace("\0workspaceFolder}", "${cwd}")
            s = s.replace("\0pathSeparator}", "/").replace("\0/}", "/")
            return s.replace("\0", "$${")
        return map_strings(v, fix)


class Gemini(JSONClient):
    id, label = "gemini", "Gemini CLI"
    binaries = ("gemini",)

    def path(self):
        return os.path.expanduser("~/.gemini/settings.json")

    def normalize(self, v):
        def fix(s: str) -> str:
            # Gemini expands $VAR and ${VAR}; an unset one becomes empty
            s = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", r"${\1:-}", s)
            return re.sub(r"\$([A-Za-z_][A-Za-z0-9_]*)", r"${\1:-}", s)
        return map_strings(v, fix)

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
        out = {}
        for name, v in (data.get(self.TABLE) or {}).items():
            if name in blocks:
                s, e = blocks[name]
                out[name] = Entry(name, v, s, e, text[s:e])
            else:
                out[name] = Entry(name, v, None, None, None)  # defined inline: left alone
        return out

    def remote(self, v):
        return bool(v.get("url") or not v.get("command"))

    def to_spec(self, v):
        spec, why = super().to_spec(v)
        if spec is not None and v.get("env_vars"):
            spec.setdefault("env", {})
            for var in v["env_vars"]:  # passed through from the environment, as Codex does
                spec["env"].setdefault(var, "${%s:-}" % var)
        return spec, why

    def client_only(self, v):
        return {k: x for k, x in v.items() if k not in LAUNCH and k not in ("env_vars", "type")}

    def render(self, text, e, value):
        header = e.raw.splitlines()[0] if e.raw else f"[{self.TABLE}.{tomlspan.key(e.name)}]"
        return tomlspan.table_text(header, [self.TABLE, e.name], value).rstrip("\n") + (
            "\n" if e.raw and e.raw.endswith("\n") else "")

    def insert(self, text, name, raw):
        text = text or ""
        if text and not text.endswith("\n"):
            text += "\n"
        return text + ("\n" if text.strip() else "") + raw + ("" if raw.endswith("\n") else "\n")


CLIENTS = [ClaudeCode(), ClaudeDesktop(), Codex(), Cursor(), Gemini()]
BY_ID = {c.id: c for c in CLIENTS}
ALIASES = {"claude": "claude-code", "desktop": "claude-desktop", "cursor-agent": "cursor", "gemini-cli": "gemini",
           "codex-cli": "codex"}


def get(cid: str) -> Client:
    cid = ALIASES.get(cid, cid)
    if cid not in BY_ID:
        raise SystemExit(f"unknown client {cid!r}; known: {', '.join(BY_ID)} (Pi: see integrations/pi)")
    return BY_ID[cid]


def uses_cwd(spec: dict) -> bool:
    found = []
    map_strings(spec, lambda s: found.append("${cwd}" in s) or s)
    return any(found)
