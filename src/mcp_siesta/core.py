"""The daemon: local stdio MCP servers that run only while they are used, one shared copy for all sessions.

Every client config entry keeps its name and points at `mcp-siesta-shim <key>`, a ~1 MB pipe to this one shared
daemon. The daemon answers initialize and the tool/prompt/resource lists from a cache on disk, starts the real
server on the first real request, forwards requests with remapped ids, and stops it (whole process tree) after it
has been idle. Tool names, schemas, server instructions and permission rules stay exactly as before.

Design follows elis132/mcp-ondemand (MIT), changed to keep one config entry per server (original tool names) and to
cost ~1 MB per server per session instead of a Node process. Standard library only, Python 3.9+, macOS and Linux. No
network access of its own: the daemon listens on a unix socket inside its home (mode 0700) and talks to servers over
stdio.
"""
from __future__ import annotations

import asyncio
import collections
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

from . import ENV_PREFIX, NAME, VERSION

HOME = os.environ.get(ENV_PREFIX + "_HOME") or os.path.expanduser("~/." + NAME)
SERVERS = os.path.join(HOME, "servers.json")
IMPORTS = os.path.join(HOME, "imports.json")
STATE = os.path.join(HOME, "state.json")
CACHE = os.path.join(HOME, "cache")
BACKUPS = os.path.join(HOME, "backups")
BIN = os.path.join(HOME, "bin")
LIB = os.path.join(HOME, "lib")
LOG = os.path.join(HOME, "daemon.log")
LOCK = os.path.join(HOME, "daemon.lock")

DEFAULT_IDLE = 600  # seconds without requests before a server is stopped
START_TIMEOUT = 120
LIST_TIMEOUT = 60
LINGER = int(os.environ.get(ENV_PREFIX + "_LINGER", "900"))  # the daemon leaves this long after the last session
LIMIT = 256 * 1024 * 1024  # longest JSON-RPC line accepted
BACKEND_PROTOCOL = "2025-06-18"
OWN_FIELDS = ("idle", "perSession", "disabled", "startupTimeout")
LAUNCH_FIELDS = ("command", "args", "env", "cwd", "envFile", "passEnv", "vars")
CACHED = ("server/discover",)  # answered from the cache like the lists
LISTS = {"tools/list": "tools", "prompts/list": "prompts", "resources/list": "resources",
         "resources/templates/list": "resourceTemplates"}
CHANGED = {"tools": "notifications/tools/list_changed", "prompts": "notifications/prompts/list_changed",
           "resources": "notifications/resources/list_changed"}
LINUX = sys.platform.startswith("linux")


def fnv1a64(s: str) -> int:
    h = 0xCBF29CE484222325
    for b in s.encode():
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def sock_path(home: str = HOME) -> str:
    """HOME/daemon.sock, or (when that is longer than a unix socket path may be: 104 bytes on macOS, 108 on Linux)
    /tmp/NAME-UID/<hash of HOME>.sock in a directory only this user can enter. shim.c computes the same path."""
    p = os.path.join(home, "daemon.sock")
    if len(p.encode()) < 100:
        return p
    return f"/tmp/{NAME}-{os.getuid()}/{fnv1a64(home):016x}.sock"


SOCK = sock_path()


# ---------------------------------------------------------------- files

def ensure_home() -> None:
    for d in (HOME, CACHE, BACKUPS, BIN, LIB):
        os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(HOME, 0o700)
    sd = os.path.dirname(SOCK)
    if sd != HOME:
        os.makedirs(sd, mode=0o700, exist_ok=True)
        st = os.lstat(sd)
        if st.st_uid != os.getuid() or (st.st_mode & 0o077) or not os.path.isdir(sd) or os.path.islink(sd):
            raise SystemExit(f"{sd} is not a private directory owned by you; refusing to put the socket there")


def log(*parts) -> None:
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 2_000_000:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a") as f:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {' '.join(str(p) for p in parts)}\n")
    except OSError:
        pass


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, mode=0o600) -> None:
    tmp = f"{path}.{NAME}-tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load_servers(include_disabled=False) -> dict:
    data = read_json(SERVERS, {}) or {}
    return {k: v for k, v in data.items() if include_disabled or not v.get("disabled")}


def read_env_file(path: str) -> dict:
    env = {}
    try:
        with open(os.path.expanduser(path)) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k.startswith("export "):
                    k = k[7:].strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                env[k] = v
    except OSError as e:
        raise RuntimeError(f"envFile {path}: {e}") from None
    return env


VAR = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
GEMINI_VAR = re.compile(r"\$(?:(\w+)|\{([^}]+?)(?::-([^}]*))?\})")  # Gemini CLI's resolveEnvVarsInString
CURSOR_VAR = re.compile(r"\$\{(env:([^}]+)|userHome|workspaceFolder|workspaceFolderBasename|pathSeparator|/)\}")


def expand(spec: dict, cwd: str | None = None) -> dict:
    """A server's command line and environment with its variables filled in, by the rules of the client the entry
    came from (spec["vars"]), so an entry means exactly what it meant in that client:

      claude (default; also mcp-siesta's own)  ${VAR}, ${VAR:-fallback}; ${cwd} = the session's folder; $${ = ${;
                                               an unset VAR without a fallback is an error
      none   (Codex, Claude Desktop)           nothing is expanded
      gemini                                   $VAR, ${VAR}, ${VAR:-fallback}; an unset one stays as written
      cursor                                   ${env:VAR} (empty if unset), ${userHome}, ${workspaceFolder},
                                               ${workspaceFolderBasename}, ${pathSeparator}, ${/}
    `passEnv` names variables copied from the daemon's environment (Codex's env_vars). ~ in the command is expanded.
    """
    mode = spec.get("vars") or "claude"
    here = cwd or os.path.expanduser("~")

    def claude(m):
        if m.group(0) == "$${":
            return "${"
        name, fb = m.group(1), m.group(2)
        if name == "cwd":
            return here
        if name in os.environ:
            return os.environ[name]
        if fb is not None:
            return fb
        raise RuntimeError(f"environment variable {name} is not set")

    def gemini(m):
        name = m.group(1) or m.group(2) or ""
        if name and name in os.environ:
            return os.environ[name]
        return m.group(3) if m.group(3) is not None else m.group(0)

    def cursor(m):
        if m.group(2) is not None:
            return os.environ.get(m.group(2), "")
        return {"userHome": os.path.expanduser("~"), "workspaceFolder": here,
                "workspaceFolderBasename": os.path.basename(here.rstrip("/")), "pathSeparator": "/",
                "/": "/"}[m.group(1)]

    def one(v):
        if not isinstance(v, str) or mode == "none":
            return v
        if mode == "gemini":
            return GEMINI_VAR.sub(gemini, v)
        if mode == "cursor":
            return CURSOR_VAR.sub(cursor, v)
        return VAR.sub(claude, v)
    env = read_env_file(one(spec["envFile"])) if spec.get("envFile") else {}
    env.update({k: os.environ[k] for k in spec.get("passEnv") or [] if k in os.environ})
    env.update({k: one(v) for k, v in (spec.get("env") or {}).items()})
    return {**spec, "command": os.path.expanduser(one(spec["command"])),
            "args": [one(a) for a in spec.get("args") or []], "env": env,
            "cwd": os.path.expanduser(one(spec.get("cwd"))) if spec.get("cwd") else None}


# Session-specific values the first session's environment would otherwise hand to every shared server.
SESSION_ENV = re.compile(r"^(CLAUDE_CODE_(MESSAGING_TOKEN|SSE_PORT|SESSION_ID|ENTRYPOINT|OAUTH_TOKEN|REMOTE.*)|CLAUDECODE"
                         r"|CLAUDE_SESSION_ID|CODEX_.*|GEMINI_CLI|CURSOR_TRACE_ID|AI_AGENT|.*_SESSION_TOKEN)$")


def server_env(extra: dict) -> dict:
    return {**{k: v for k, v in os.environ.items() if not SESSION_ENV.match(k)}, **extra}


def launch_spec(spec: dict) -> dict:
    return {k: spec[k] for k in LAUNCH_FIELDS if spec.get(k)}


def cache_key(spec: dict) -> str:
    # Env values are hashed, never written to the cache.
    raw = json.dumps([spec.get("command"), spec.get("args") or [], spec.get("env") or {}, spec.get("cwd") or "",
                      spec.get("envFile") or "", spec.get("passEnv") or [], spec.get("vars") or "claude"])
    return hashlib.sha256(raw.encode()).hexdigest()


def cache_file(name: str) -> str:
    return os.path.join(CACHE, re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".json")


def read_cache(name: str, spec: dict):
    c = read_json(cache_file(name))
    return c if c and c.get("key") == cache_key(spec) else None


def write_cache(name: str, spec: dict, data: dict) -> None:
    write_json(cache_file(name), {"key": cache_key(spec), "at": dt.datetime.now().isoformat(timespec="seconds"), **data})


# ---------------------------------------------------------------- process trees (ps on macOS, /proc on Linux)

def parse_proc_stat(raw: str):
    """(ppid, start time) from /proc/PID/stat; the command name in parentheses may hold spaces and parentheses."""
    rest = raw[raw.rindex(")") + 2:].split()
    return int(rest[1]), rest[19]  # fields 4 and 22: ppid, starttime in clock ticks


def _proc_stat(pid: str):
    with open(f"/proc/{pid}/stat") as f:
        return parse_proc_stat(f.read())


def ps_table() -> dict:
    """pid -> (ppid, start time). The start time guards against signalling a reused pid."""
    table = {}
    if LINUX and os.path.isdir("/proc/self"):
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    table[int(pid)] = _proc_stat(pid)
                except (OSError, ValueError, IndexError):
                    pass
        return table
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,lstart="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            table[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return table


def rss_table() -> dict:
    """pid -> (ppid, resident KB)."""
    t = {}
    if LINUX and os.path.isdir("/proc/self"):
        page_kb = os.sysconf("SC_PAGE_SIZE") // 1024
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                try:
                    ppid, _ = _proc_stat(pid)
                    with open(f"/proc/{pid}/statm") as f:
                        t[int(pid)] = (ppid, int(f.read().split()[1]) * page_kb)
                except (OSError, ValueError, IndexError):
                    pass
        return t
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3:
            t[int(p[0])] = (int(p[1]), int(p[2]))
    return t


def proc_names(pids) -> dict:
    """pid -> short command name, for showing which client a session belongs to."""
    names = {}
    pids = [p for p in pids if p]
    if not pids:
        return names
    if LINUX and os.path.isdir("/proc/self"):
        for p in pids:
            try:
                with open(f"/proc/{p}/cmdline", "rb") as f:
                    argv = [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
                names[p] = _client_name(argv)
            except OSError:
                pass
        return names
    out = subprocess.run(["ps", "-o", "pid=,command=", "-p", ",".join(str(p) for p in pids)],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit():
            names[int(parts[0])] = _client_name(parts[1:])
    return names


def _client_name(argv: list) -> str:
    """`node /…/bin/codex …` -> codex; `/…/claude --resume` -> claude."""
    words = [os.path.basename(a) for a in argv[:3]]
    for w in words:
        if w and not re.fullmatch(r"(node|bun|deno|python[0-9.]*|sh|bash|zsh|env|uv|npx)", w.lower()) and not w.startswith("-"):
            return w[:32]
    return (words[0] if words else "?")[:32]


def descendants(root: int, table: dict) -> dict:
    kids = collections.defaultdict(list)
    for pid, (ppid, _) in table.items():
        kids[ppid].append(pid)
    found, stack = {}, [root]
    while stack:
        p = stack.pop()
        if p in table and p not in found:
            found[p] = table[p][1]
            stack.extend(kids[p])
    return found


def signal_tree(tree: dict, pgid: int | None, sig: int) -> int:
    """Signal every process of a snapshot that is still the same process. Returns how many were alive."""
    now = ps_table() if tree else {}
    alive = 0
    for pid, start in tree.items():
        if pid in now and now[pid][1] == start:
            alive += 1
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    if pgid:
        try:
            os.killpg(pgid, sig)
        except OSError:
            pass
    return alive


def tree_rss_mb(root: int, table_rss: dict) -> int:
    kids = collections.defaultdict(list)
    for pid, (ppid, _) in table_rss.items():
        kids[ppid].append(pid)
    total, stack, seen = 0, [root], set()
    while stack:
        p = stack.pop()
        if p in table_rss and p not in seen:
            seen.add(p)
            total += table_rss[p][1]
            stack.extend(kids[p])
    return round(total / 1024)


# ---------------------------------------------------------------- a real server

class RpcError(Exception):
    pass


class Backend:
    """One running copy of a server: shared by all sessions, or owned by one session (perSession)."""

    def __init__(self, daemon, name: str, spec: dict, cwd: str | None, owner=None):
        self.d, self.name, self.spec, self.cwd, self.owner = daemon, name, spec, cwd, owner
        self.proc = None
        self.ready = False
        self.starting = None
        self.pending = {}   # upstream id -> (session, original id, upstream progress token)
        self.internal = {}  # upstream id -> future, for the daemon's own requests
        self.tokens = {}    # upstream progress token -> (session, original token)
        self.next_id = 0
        self.in_flight = 0
        self.idle_handle = None
        self.stderr_tail = collections.deque(maxlen=30)
        self.tree = {}
        self.tree_at = 0.0
        self.started_at = None
        self.calls = self.starts = self.failures = 0
        self.retry_at = 0.0
        self.last_error = None

    @property
    def idle(self) -> int:
        return int(self.spec.get("idle", DEFAULT_IDLE))

    async def ensure(self) -> None:
        if self.proc and self.ready and self.proc.returncode is None:
            return
        if self.starting is None:
            if time.time() < self.retry_at:
                raise RuntimeError(f"failed to start {self.failures}x, next try in {int(self.retry_at - time.time())}s; "
                                   f"last error: {self.last_error}")
            self.starting = asyncio.ensure_future(self._start())
        await asyncio.shield(self.starting)

    async def _start(self) -> None:
        try:
            spec = expand(self.spec, self.cwd)
            env = server_env(spec["env"])
            cwd = spec["cwd"] or self.cwd
            if not cwd or not os.path.isdir(cwd):
                cwd = os.path.expanduser("~")
            self.proc = await asyncio.create_subprocess_exec(
                spec["command"], *spec["args"], stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, cwd=cwd, env=env, start_new_session=True, limit=LIMIT)
            proc = self.proc
            asyncio.ensure_future(self._read_stdout(proc))
            asyncio.ensure_future(self._read_stderr(proc))
            timeout = float(self.spec.get("startupTimeout", START_TIMEOUT))
            init = await asyncio.wait_for(self._call("initialize", {
                "protocolVersion": BACKEND_PROTOCOL, "capabilities": {},
                "clientInfo": {"name": NAME, "version": VERSION}}), timeout)
            self._write({"jsonrpc": "2.0", "method": "notifications/initialized"})
            if read_cache(self.name, self.spec) is None:
                await self._sync(init)  # first start ever: the lists are needed before anything can be answered
            else:  # known server: answer the waiting call first, check the lists for changes meanwhile
                asyncio.ensure_future(self._sync_quietly(init))
            self.ready = True
            self.starts += 1
            self.failures, self.retry_at, self.last_error = 0, 0.0, None
            self.started_at = time.time()
            log("start", self.label, "pid", proc.pid)
            self._snapshot(force=True)
            self._arm()
        except BaseException as e:
            self.failures += 1
            self.retry_at = time.time() + min(5 * 2 ** (self.failures - 1), 300)
            tail = " | ".join(list(self.stderr_tail)[-5:])
            self.last_error = f"{type(e).__name__}: {e}" + (f"; stderr: {tail}" if tail else "")
            log("start failed", self.label, self.last_error)
            await self.stop("start failed")
            raise RuntimeError(self.last_error) from None
        finally:
            self.starting = None

    @property
    def label(self) -> str:
        return f"{self.name}" + (f"[session {self.owner.id}]" if self.owner else "")

    async def _call(self, method: str, params: dict):
        self.next_id += 1
        rid = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.internal[rid] = fut
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return await fut

    async def _collect(self, method: str, key: str) -> list:
        items, cursor = [], None
        while True:
            page = await asyncio.wait_for(self._call(method, {"cursor": cursor} if cursor else {}), LIST_TIMEOUT)
            items += page.get(key) or []
            cursor = page.get("nextCursor")
            if not cursor:
                return items

    async def _sync(self, init=None) -> None:
        """Store what the server offers; tell open sessions if it changed."""
        if init is None:
            old = read_cache(self.name, self.spec) or {}
            init = old.get("init") or {}
        caps = init.get("capabilities") or {}
        data = {"init": {k: init[k] for k in ("protocolVersion", "capabilities", "serverInfo", "instructions") if k in init}}
        data["tools"] = await self._collect("tools/list", "tools") if "tools" in caps else []
        data["prompts"] = await self._collect("prompts/list", "prompts") if "prompts" in caps else []
        try:
            data["resources"] = await self._collect("resources/list", "resources") if "resources" in caps else []
            data["resourceTemplates"] = (await self._collect("resources/templates/list", "resourceTemplates")
                                         if "resources" in caps else [])
        except (RpcError, asyncio.TimeoutError):
            data["resources"], data["resourceTemplates"] = [], []
        # Claude Code asks every server `server/discover` when a session opens. Asked once here and answered from
        # the cache afterwards, it no longer wakes every server in every new session.
        try:
            data["discover"] = {"result": await asyncio.wait_for(self._call("server/discover", {}), 10)}
        except RpcError as e:
            data["discover"] = {"error": json.loads(str(e))}
        except asyncio.TimeoutError:
            data["discover"] = {"error": {"code": -32601, "message": "Method not found"}}
        old = read_cache(self.name, self.spec)
        changed = [k for k in ("tools", "prompts", "resources") if not old or old.get(k) != data[k]
                   or (k == "resources" and old.get("resourceTemplates") != data["resourceTemplates"])]
        if old and old.get("init") == data["init"] and old.get("discover") == data["discover"] and not changed:
            return
        write_cache(self.name, self.spec, data)
        log("cache updated", self.name, f"{len(data['tools'])} tools")
        if old:
            self.d.broadcast_changed(self.name, changed)

    def _write(self, msg: dict) -> None:
        proc = self.proc
        if proc and proc.stdin and not proc.stdin.is_closing():
            try:
                proc.stdin.write(json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
            except (OSError, RuntimeError):
                pass

    async def _read_stderr(self, proc) -> None:
        while True:
            try:
                line = await proc.stderr.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue
            if not line:
                return
            text = line.decode(errors="replace").strip()
            if text:
                self.stderr_tail.append(text[:300])

    async def _read_stdout(self, proc) -> None:
        while True:
            try:
                line = await proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                log("over-long line from", self.label)
                continue
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                log("not JSON from", self.label, line[:200])
                continue
            for m in msg if isinstance(msg, list) else [msg]:
                if isinstance(m, dict):
                    self._on_message(m)
        if self.proc is proc:  # exited on its own
            log("exited", self.label, "code", proc.returncode)
            await self.stop("exited")

    def _on_message(self, msg: dict) -> None:
        method = msg.get("method")
        if method is None:  # a response
            rid = msg.get("id")
            fut = self.internal.pop(rid, None)
            if fut:
                if not fut.done():
                    if "error" in msg:
                        fut.set_exception(RpcError(json.dumps(msg["error"])))
                    else:
                        fut.set_result(msg.get("result") or {})
                return
            p = self.pending.pop(rid, None)
            if p:
                sess, orig, tok = p
                self.tokens.pop(tok, None)
                self.in_flight -= 1
                sess.send({**msg, "id": orig})
                self._snapshot()
                self._arm()
            return
        if "id" in msg:  # the server asks the client something; it was told the client offers nothing
            if method == "ping":
                self._write({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
            elif method == "roots/list":
                cwd = self.owner.cwd if self.owner else None
                self._write({"jsonrpc": "2.0", "id": msg["id"],
                             "result": {"roots": [{"uri": "file://" + cwd, "name": os.path.basename(cwd)}] if cwd else []}})
            else:
                self._write({"jsonrpc": "2.0", "id": msg["id"],
                             "error": {"code": -32601, "message": f"{method} not supported by {NAME}"}})
            return
        params = msg.get("params") or {}
        if method == "notifications/progress":
            m = self.tokens.get(params.get("progressToken"))
            if m:
                m[0].send({**msg, "params": {**params, "progressToken": m[1]}})
        elif method in ("notifications/tools/list_changed", "notifications/prompts/list_changed",
                        "notifications/resources/list_changed"):
            asyncio.ensure_future(self._resync())
        elif method in ("notifications/resources/updated", "notifications/message"):
            for s in self.d.sessions_of(self):
                s.send(msg)

    async def _sync_quietly(self, init) -> None:
        try:
            await self._sync(init)
        except Exception as e:  # noqa: BLE001
            log("list sync failed", self.label, e)

    async def _resync(self) -> None:
        try:
            if self.ready:
                await self._sync()
        except Exception as e:  # noqa: BLE001
            log("resync failed", self.label, e)

    def forward(self, sess, msg: dict) -> None:
        if not (self.proc and self.ready):
            sess.send_error(msg["id"], -32000, f"{self.name} is not running")
            return
        self.next_id += 1
        up = self.next_id
        out = {**msg, "id": up}
        tok = None
        params = msg.get("params")
        if isinstance(params, dict) and isinstance(params.get("_meta"), dict) and "progressToken" in params["_meta"]:
            tok = f"sz{up}"
            self.tokens[tok] = (sess, params["_meta"]["progressToken"])
            out["params"] = {**params, "_meta": {**params["_meta"], "progressToken": tok}}
        self.pending[up] = (sess, msg["id"], tok)
        self.in_flight += 1
        self.calls += 1
        self._cancel_idle()
        self._write(out)

    def cancel(self, sess, orig_id, reason="cancelled by the client") -> None:
        for up, (s, orig, tok) in list(self.pending.items()):
            if s is sess and orig == orig_id:
                self.pending.pop(up)
                self.tokens.pop(tok, None)
                self.in_flight -= 1
                self._write({"jsonrpc": "2.0", "method": "notifications/cancelled",
                             "params": {"requestId": up, "reason": reason}})
        self._arm()

    def session_closed(self, sess) -> None:
        for up, (s, orig, _tok) in list(self.pending.items()):
            if s is sess:
                self.cancel(sess, orig, "session ended")

    def _cancel_idle(self) -> None:
        if self.idle_handle:
            self.idle_handle.cancel()
            self.idle_handle = None

    def _arm(self) -> None:
        self._cancel_idle()
        if self.proc and self.ready and self.in_flight == 0 and self.idle > 0:
            def fire():
                if self.in_flight == 0:
                    asyncio.ensure_future(self.stop(f"idle {self.idle}s"))
            self.idle_handle = asyncio.get_running_loop().call_later(self.idle, fire)

    def _snapshot(self, force=False) -> None:
        """Remember the process tree, so children that outlive the server (a browser) can still be found. `ps` runs
        in a worker thread: it takes tens of milliseconds and must not hold up the calls in flight."""
        if self.proc and (force or time.time() - self.tree_at > 30):
            self.tree_at = time.time()
            proc = self.proc

            def take():
                tree = descendants(proc.pid, ps_table())
                if self.proc is proc:
                    self.tree = tree
            asyncio.get_running_loop().run_in_executor(None, take)

    async def stop(self, why: str) -> None:
        proc = self.proc
        if proc is None:
            return
        self.proc, self.ready = None, False
        self._cancel_idle()
        tree = {**self.tree, **descendants(proc.pid, ps_table())}
        self.tree = {}
        for up, (sess, orig, _tok) in list(self.pending.items()):
            sess.send_error(orig, -32000, f"MCP server {self.name} stopped ({why})")
        self.pending.clear()
        self.tokens.clear()
        self.in_flight = 0
        for fut in self.internal.values():
            if not fut.done():
                fut.set_exception(RpcError(f"stopped: {why}"))
        self.internal.clear()
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        # The group id is only certainly ours while its leader lives (POSIX never reuses a live group's id).
        signal_tree(tree, proc.pid if proc.returncode is None else None, signal.SIGTERM)
        for _ in range(30):  # up to 3 s to exit cleanly
            await asyncio.sleep(0.1)
            if proc.returncode is not None and signal_tree(tree, None, 0) == 0:
                break
        if signal_tree(tree, None, 0):
            signal_tree(tree, proc.pid if proc.returncode is None else None, signal.SIGKILL)
        log("stop", self.label, why)

    def kill_now(self) -> None:
        """Synchronous, for daemon exit."""
        if self.proc:
            tree = {**self.tree, **descendants(self.proc.pid, ps_table())}
            signal_tree(tree, self.proc.pid if self.proc.returncode is None else None, signal.SIGKILL)

    def status(self, table) -> dict:
        running = bool(self.proc and self.ready)
        return {"server": self.name, "session": self.owner.id if self.owner else None,
                "state": "running" if running else ("starting" if self.starting else "stopped"),
                "pid": self.proc.pid if self.proc else None,
                "mb": tree_rss_mb(self.proc.pid, table) if self.proc and table else 0,
                "up_s": int(time.time() - self.started_at) if running and self.started_at else 0,
                "in_flight": self.in_flight, "calls": self.calls, "starts": self.starts, "idle_s": self.idle,
                "perSession": bool(self.spec.get("perSession")), "last_error": self.last_error}


# ---------------------------------------------------------------- a client session

class Session:
    counter = 0

    def __init__(self, daemon, reader, writer, hello: dict):
        Session.counter += 1
        self.id = Session.counter
        self.d, self.reader, self.writer = daemon, reader, writer
        self.server = hello["server"]
        self.cwd = hello.get("cwd") or None
        self.ppid = hello.get("ppid")
        self.backend = None  # perSession servers only
        self.closed = False

    def send(self, msg: dict) -> None:
        if not self.closed:
            try:
                self.writer.write(json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode() + b"\n")
            except (OSError, RuntimeError):
                pass

    def send_error(self, rid, code: int, message: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}})

    def spec(self):
        return self.d.specs().get(self.server)

    def backend_for(self):
        spec = self.spec()
        if spec is None:
            return None
        if spec.get("perSession"):
            if self.backend is None or self.backend.spec != spec:
                self.backend = Backend(self.d, self.server, spec, self.cwd, owner=self)
            return self.backend
        return self.d.shared_backend(self.server, spec)

    async def run(self) -> None:
        while True:
            try:
                line = await self.reader.readline()
            except (ValueError, asyncio.LimitOverrunError):
                log("over-long line from session", self.id)
                continue
            except (ConnectionError, OSError):
                break
            if not line:
                break
            if not line.endswith(b"\n"):
                break  # half a line at disconnect: the shim sends it again after reconnecting
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            for m in msg if isinstance(msg, list) else [msg]:
                if isinstance(m, dict):
                    self.handle(m)
            if self.writer.transport.get_write_buffer_size() > 8 * 1024 * 1024:
                await self.writer.drain()

    def handle(self, msg: dict) -> None:
        method = msg.get("method")
        if method is None:
            return  # a response to a server request; none are passed through
        if "id" not in msg:
            if method == "notifications/cancelled":
                b = self.backend if self.backend else self.d.shared.get(self.server)
                if b:
                    b.cancel(self, (msg.get("params") or {}).get("requestId"))
            return
        rid = msg["id"]
        if method == "ping" or method == "logging/setLevel":
            self.send({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "initialize":
            asyncio.ensure_future(self.from_cache(msg, None))
        elif method in LISTS:
            asyncio.ensure_future(self.from_cache(msg, LISTS[method]))
        elif method in CACHED:
            asyncio.ensure_future(self.from_cache(msg, method))
        else:
            asyncio.ensure_future(self.forward(msg))

    async def cached(self):
        spec = self.spec()
        if spec is None:
            raise RuntimeError(f"no server named {self.server} in {SERVERS}")
        c = read_cache(self.server, spec)
        if c is None:  # first use ever: start it to learn what it offers
            await self.backend_for().ensure()
            c = read_cache(self.server, spec)
        if c is None:
            raise RuntimeError("no cached tool list")
        return c

    async def from_cache(self, msg: dict, key) -> None:
        try:
            c = await self.cached()
        except Exception as e:  # noqa: BLE001
            self.send_error(msg["id"], -32603, f"{NAME}: {self.server}: {e}")
            return
        if key is None:
            init = dict(c["init"])
            caps = {k: (dict(v) if isinstance(v, dict) else v) for k, v in (init.get("capabilities") or {}).items()}
            for k in ("tools", "prompts", "resources"):
                if isinstance(caps.get(k), dict):
                    caps[k]["listChanged"] = True
            init["capabilities"] = caps
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": init})
        elif key == "server/discover":
            d = c.get("discover") or {"error": {"code": -32601, "message": "Method not found"}}
            self.send({"jsonrpc": "2.0", "id": msg["id"], **d})
        else:
            items = c.get(key) or []
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": {key: items}})

    async def forward(self, msg: dict) -> None:
        if msg.get("method") != "tools/call":
            log("session", self.id, self.server, "request", msg.get("method"))
        b = self.backend_for()
        if b is None:
            self.send_error(msg["id"], -32603, f"{NAME}: no server named {self.server}")
            return
        try:
            await b.ensure()
        except Exception as e:  # noqa: BLE001
            self.send_error(msg["id"], -32000, f"{NAME} could not start {self.server}: {e}")
            return
        if not self.closed:
            b.forward(self, msg)

    async def close(self) -> None:
        self.closed = True
        shared = self.d.shared.get(self.server)
        if shared:
            shared.session_closed(self)
        if self.backend:
            await self.backend.stop("session ended")


# ---------------------------------------------------------------- the daemon

class Daemon:
    def __init__(self):
        self.shared = {}
        self.sessions = set()
        self._specs, self._mtime = {}, None
        self.quiet_since = time.time()
        self.exiting = False

    def specs(self) -> dict:
        try:
            m = os.stat(SERVERS).st_mtime_ns
        except OSError:
            m = None
        if m != self._mtime:
            self._mtime, new = m, load_servers()
            for name, b in list(self.shared.items()):
                if new.get(name) != b.spec:
                    asyncio.ensure_future(b.stop("config changed"))
                    del self.shared[name]
            self._specs = new
        return self._specs

    def shared_backend(self, name, spec):
        b = self.shared.get(name)
        if b is None or b.spec != spec:
            b = self.shared[name] = Backend(self, name, spec, spec.get("cwd"))
        return b

    def backends(self):
        return list(self.shared.values()) + [s.backend for s in self.sessions if s.backend]

    def sessions_of(self, backend):
        if backend.owner:
            return [backend.owner]
        return [s for s in self.sessions if s.server == backend.name]

    def broadcast_changed(self, name, kinds) -> None:
        for s in self.sessions:
            if s.server == name:
                for k in kinds:
                    s.send({"jsonrpc": "2.0", "method": CHANGED[k]})

    async def status(self) -> dict:
        loop = asyncio.get_running_loop()
        table = await loop.run_in_executor(None, rss_table)
        names = await loop.run_in_executor(None, proc_names, {s.ppid for s in self.sessions})
        rows = [b.status(table) for b in self.backends()]
        running = {r["server"] for r in rows}
        for name, spec in self.specs().items():
            if name not in running:
                rows.append({"server": name, "session": None, "state": "stopped", "pid": None, "mb": 0, "calls": 0,
                             "idle_s": int(spec.get("idle", DEFAULT_IDLE)), "perSession": bool(spec.get("perSession"))})
        counts = collections.Counter(s.server for s in self.sessions)
        clients = collections.Counter(names.get(s.ppid, "?") for s in self.sessions)
        return {"daemon_pid": os.getpid(), "version": VERSION,
                "daemon_mb": round(table.get(os.getpid(), (0, 0))[1] / 1024),
                "sessions": dict(counts), "clients": dict(clients),
                "session_list": [{"id": s.id, "server": s.server, "ppid": s.ppid, "client": names.get(s.ppid, "?"),
                                  "cwd": s.cwd} for s in sorted(self.sessions, key=lambda s: s.id)],
                "servers": rows}

    async def accept(self, reader, writer) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            hello = json.loads(line)
        except Exception:  # noqa: BLE001
            writer.close()
            return
        ctl = hello.get("control")
        if ctl:
            if ctl == "status":
                writer.write(json.dumps(await self.status()).encode() + b"\n")
            elif ctl == "stop":
                writer.write(b'{"ok":true}\n')
                asyncio.ensure_future(self.shutdown("stop requested"))
            await writer.drain()
            writer.close()
            return
        if not hello.get("server"):
            writer.close()
            return
        sess = Session(self, reader, writer, hello)
        self.sessions.add(sess)
        log("session", sess.id, "open:", sess.server, "cwd", sess.cwd, "ppid", sess.ppid,
            "resume" if hello.get("resume") else "")
        try:
            await sess.run()
        finally:
            self.sessions.discard(sess)
            await sess.close()
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
            log("session", sess.id, "closed:", sess.server, len(self.sessions), "left")

    async def shutdown(self, why: str) -> None:
        if self.exiting:
            return
        self.exiting = True
        log("daemon exiting:", why)
        await asyncio.gather(*(b.stop(why) for b in self.backends()), return_exceptions=True)
        try:
            os.unlink(SOCK)
        except OSError:
            pass
        os._exit(0)

    async def linger(self) -> None:
        while True:
            await asyncio.sleep(min(30, max(1, LINGER // 4)))
            if self.sessions or any(b.proc for b in self.backends()):
                self.quiet_since = time.time()
            elif time.time() - self.quiet_since > LINGER:
                await self.shutdown("no sessions")

    async def main(self) -> None:
        ensure_home()
        lock = open(LOCK, "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return  # another daemon owns the socket
        try:
            os.unlink(SOCK)
        except OSError:
            pass
        old = os.umask(0o077)
        server = await asyncio.start_unix_server(self.accept, path=SOCK, limit=LIMIT)
        os.umask(old)
        lock.write(str(os.getpid()))
        lock.flush()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            loop.add_signal_handler(sig, lambda s=sig: asyncio.ensure_future(self.shutdown(signal.Signals(s).name)))
        log("daemon ready, pid", os.getpid(), "version", VERSION, "socket", SOCK)
        self.specs()
        asyncio.ensure_future(self.linger())
        async with server:
            await server.serve_forever()


def run_daemon() -> None:
    d = Daemon()
    try:
        asyncio.run(d.main())
    except Exception as e:  # noqa: BLE001
        log("daemon crashed:", repr(e))
        for b in d.backends():
            b.kill_now()
        raise


def control(cmd: str, timeout=10):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(SOCK)
    except OSError:
        return None
    try:
        s.sendall(json.dumps({"control": cmd}).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    except OSError:
        return None
    finally:
        s.close()
    return json.loads(data) if data.strip() else None


def refresh(names) -> list:
    """Start each server once (outside the daemon) to rebuild its cache. Returns the names that failed."""
    specs = load_servers()
    failed = []

    async def one(n):
        b = Backend(Daemon(), n, specs[n], specs[n].get("cwd"))
        t = time.time()
        try:
            await b.ensure()
            c = read_cache(n, specs[n]) or {}
            print(f"{n}: {len(c.get('tools') or [])} tools, started in {time.time() - t:.1f}s")
        except Exception as e:  # noqa: BLE001
            print(f"{n}: FAILED {e}")
            failed.append(n)
        await b.stop("cache built")

    async def all_():
        for n in names:
            if n in specs:
                await one(n)
            else:
                print(f"{n}: not configured")
                failed.append(n)
    ensure_home()
    asyncio.run(all_())
    return failed
