"""mcp-siesta: one shared, sleeping copy of each local MCP server for every agent session.

  mcp-siesta install                       build the shim and copy the daemon into ~/.mcp-siesta
  mcp-siesta clients                       which harnesses are here and which of their servers can move
  mcp-siesta import NAME... | --all [--client ID]... [--per-session NAME]... [--dry-run]
                                           put servers behind mcp-siesta (backups first; same names, same tools)
  mcp-siesta restore [NAME...] [--client ID]...   put the original entries back exactly
  mcp-siesta add NAME [--per-session] [--idle S] -- COMMAND [ARGS...]   register a server by hand
  mcp-siesta snippet NAME [--client ID]    the config entry to paste into a client
  mcp-siesta set NAME idle=S perSession=true|false startupTimeout=S
  mcp-siesta status [--json]               daemon, sessions by client, running servers, memory, last error
  mcp-siesta refresh [NAME...]             start servers once to rebuild their cached lists
  mcp-siesta stop | restart                stop the daemon and every server (sessions reconnect by themselves)
  mcp-siesta channels --project DIR PLUGIN...   Claude Code channel plugins off globally, on only in DIR
  mcp-siesta migrate-mcp-lazy [--dry-run]  move Claude Code entries from mcp-lazy (this tool's earlier form)
  mcp-siesta version

Clients: claude-code, claude-desktop, codex, cursor, gemini. Pi has no MCP of its own: see integrations/pi.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys

from . import ENV_PREFIX, HOMEPAGE, LAUNCHER, NAME, SHIM, VERSION
from . import clients as C
from . import core
from .core import (BACKUPS, BIN, DEFAULT_IDLE, HOME, IMPORTS, LIB, SERVERS, STATE, control, ensure_home,
                   launch_spec, load_servers, read_cache, read_json, refresh, write_json)

PKG = os.path.dirname(os.path.abspath(__file__))
SHIM_PATH = os.path.join(BIN, SHIM)
STATEFUL_HINT = ("chrome", "browser", "playwright", "puppeteer", "xcode", "build", "simulator", "selenium")


# ---------------------------------------------------------------- install

def sources_stamp() -> str:
    h = hashlib.sha256()
    for f in sorted(os.listdir(PKG)):
        if f.endswith((".py", ".c")):
            with open(os.path.join(PKG, f), "rb") as fh:
                h.update(f.encode() + b"\0" + fh.read())
    return h.hexdigest()[:16]


def python_for_daemon() -> str:
    """Any Python 3.9+ will do (the daemon is standard library only); prefer a path that survives upgrades."""
    env = os.environ.get(ENV_PREFIX + "_PYTHON")
    if env:
        return env
    exe = sys.executable
    if exe.startswith(("/Applications/Xcode", "/Library/Developer/CommandLineTools")) and os.path.exists("/usr/bin/python3"):
        return "/usr/bin/python3"  # the Command Line Tools' own copy moves with every Xcode update
    return exe


def build_shim(out: str) -> None:
    pre = os.environ.get(ENV_PREFIX + "_PREBUILT_SHIM")
    if pre and os.path.exists(pre):
        shutil.copy2(pre, out + ".new")
    else:
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            sys.exit("no C compiler found (cc/clang/gcc): install Xcode Command Line Tools or build-essential")
        r = subprocess.run([cc, "-O2", "-Wall", f'-DAPP_NAME="{NAME}"', f'-DAPP_ENV_HOME="{ENV_PREFIX}_HOME"',
                            "-o", out + ".new", os.path.join(PKG, "shim.c")], capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"building the shim failed:\n{r.stderr}")
    os.chmod(out + ".new", 0o755)
    os.replace(out + ".new", out)


def cmd_install(_rest=(), quiet=False) -> None:
    ensure_home()
    if os.path.realpath(PKG) != os.path.realpath(os.path.join(LIB, "mcp_siesta")):
        dst = os.path.join(LIB, "mcp_siesta")
        tmp = dst + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        for f in os.listdir(PKG):
            if f.endswith((".py", ".c")):
                shutil.copy2(os.path.join(PKG, f), tmp)
        with open(os.path.join(tmp, ".stamp"), "w") as fh:
            fh.write(sources_stamp())
        shutil.rmtree(dst, ignore_errors=True)
        os.replace(tmp, dst)
    build_shim(SHIM_PATH)
    launcher = os.path.join(BIN, LAUNCHER)
    py = python_for_daemon()
    with open(launcher + ".new", "w") as f:
        f.write(f"#!/bin/sh\n# Starts the {NAME} daemon (run by {SHIM}). Written by `{NAME} install`.\n"
                f"exec \"{py}\" -s -c 'import sys; sys.path.insert(0, sys.argv.pop(1)); "
                f"from mcp_siesta.cli import main; main()' \"{LIB}\" \"$@\"\n")
    os.chmod(launcher + ".new", 0o755)
    os.replace(launcher + ".new", launcher)
    if not quiet:
        print(f"installed {SHIM_PATH}\n          {launcher} -> {py}")


def ensure_installed() -> None:
    """Install on first use; refresh ~/.mcp-siesta when this copy of the code is newer than the one there."""
    stamp = read_text(os.path.join(LIB, "mcp_siesta", ".stamp"))
    in_lib = os.path.realpath(PKG) == os.path.realpath(os.path.join(LIB, "mcp_siesta"))
    if not os.path.exists(SHIM_PATH) or (not in_lib and stamp != sources_stamp()):
        fresh = not os.path.exists(SHIM_PATH)
        cmd_install(quiet=True)
        if not fresh and control("status"):
            print(f"updated the runtime in {HOME}; run `{NAME} restart` (when status shows in-flight 0) to use it")


def tilde(path: str) -> str:
    h = os.path.expanduser("~")
    return "~" + path[len(h):] if path.startswith(h + os.sep) else path


def short_cmd(spec: dict, width: int = 56) -> str:
    """`python3 fake_server.py drawio 135`: paths shortened to their last part, the whole cut to width."""
    parts = [os.path.basename(str(spec["command"]))] + [
        os.path.basename(a) if isinstance(a, str) and a.startswith(("/", "~")) and len(a) > 20 else str(a)
        for a in spec.get("args") or []]
    out = " ".join(parts)
    return out if len(out) <= width else out[:width - 1] + "…"


def read_text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


# ---------------------------------------------------------------- arguments

def parse(rest, flags=(), multi=()):
    """Positional names, single-value flags, repeatable flags, and switches."""
    names, opts, sw = [], {m: [] for m in multi}, set()
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--":
            names.append(rest[i:])
            break
        if a in flags or a in multi:
            if i + 1 >= len(rest):
                sys.exit(f"{a} needs a value")
            if a in multi:
                opts[a].append(rest[i + 1])
            else:
                opts[a] = rest[i + 1]
            i += 2
            continue
        if a.startswith("--"):
            sw.add(a)
        else:
            names.append(a)
        i += 1
    return names, opts, sw


def stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def backup_file(client: C.Client, st: str) -> str | None:
    p = client.path()
    if not os.path.exists(p):
        return None
    d = os.path.join(BACKUPS, st, client.id)
    os.makedirs(d, mode=0o700, exist_ok=True)
    dst = os.path.join(d, os.path.basename(p))
    shutil.copy2(p, dst)
    return dst


def load_imports() -> list:
    return (read_json(IMPORTS, {}) or {}).get("records", [])


def save_imports(records: list) -> None:
    write_json(IMPORTS, {"version": 1, "records": records})


# ---------------------------------------------------------------- clients

def cmd_clients(rest) -> None:
    out = []
    keys = {(r["client"], r["name"]): r["key"] for r in load_imports()}
    for c in C.CLIENTS:
        row = {"client": c.id, "label": c.label, "config": c.path(), "exists": os.path.exists(c.path()),
               "detected": c.detected(), "servers": []}
        try:
            for n, e in c.entries(c.read() or "").items():
                spec, why = (None, "inline, or its tables are spread over the file: keep them together under [mcp_servers.NAME]") if (
                    c.fmt == "toml" and e.start is None) else c.to_spec(e.value, e.name)
                st = "siesta" if C.is_shim(e.value) else ("ready" if spec else "stays")
                row["servers"].append({"name": n, "state": st, "key": keys.get((c.id, n)), "why": why})
        except (ValueError, C.Unsupported) as e:
            row["error"] = str(e)
        out.append(row)
    if "--json" in rest:
        print(json.dumps(out, indent=1))
        return
    found = [r for r in out if r["detected"] or r["exists"]]
    movable = sum(1 for r in found for x in r["servers"] if x["state"] == "ready")
    print(f"{len(found)} of {len(out)} clients found here; {movable} local server entr{'y' if movable == 1 else 'ies'} "
          f"can move behind {NAME}.")
    for r in out:
        if not (r["detected"] or r["exists"]):
            print(f"  {r['label']:15} not installed")
            continue
        n = len(r["servers"])
        print(f"  {r['label']:15} {tilde(r['config'])}" + ("" if r["exists"] else "  (no config file)")
              + (f"  ({n} server{'s' if n != 1 else ''})" if n else "" if not r["exists"] else "  (no MCP servers)"))
        if r.get("error"):
            print(f"      could not read it: {r['error']}")
        for x in r["servers"]:
            st = {"siesta": f"behind {NAME}" + (f" as {x['key']}" if x["key"] and x["key"] != x["name"] else ""),
                  "ready": "ready to move", "stays": f"stays ({x['why']})"}[x["state"]]
            print(f"      {x['name']:22} {st}")
    print(f"  {'Pi':15} no MCP of its own; integrations/pi/{NAME}.ts gives it these servers")


def assign_key(name: str, spec: dict, servers: dict, cid: str) -> str:
    for cand in [name, f"{name}@{cid}"] + [f"{name}@{cid}{i}" for i in range(2, 50)]:
        s = servers.get(cand)
        if s is None or launch_spec(s) == spec or (s.get("disabled") and not s.get("command")):
            return cand
    raise SystemExit(f"too many different servers named {name}")


def cmd_import(rest) -> None:
    names, opts, sw = parse(rest, multi=("--client", "--per-session"))
    dry, everything = "--dry-run" in sw, "--all" in sw
    if not names and not everything:
        sys.exit(f"name the servers to move (`{NAME} clients` lists them), or pass --all")
    chosen = [C.get(x) for x in opts["--client"]] or [c for c in C.CLIENTS if os.path.exists(c.path())]
    if not dry:
        ensure_home()  # a dry run writes nothing, not even an empty home
    servers = load_servers(include_disabled=True)
    before_keys = set(servers)
    plan = []  # (client, entry, spec)
    for c in chosen:
        text = c.read()
        if text is None:
            if opts["--client"]:
                print(f"{c.label}: no config at {c.path()}")
            continue
        try:
            ents = c.entries(text)
        except ValueError as e:
            print(f"{c.label}: cannot read {c.path()}: {e}")
            continue
        for n in (names or list(ents)):
            e = ents.get(n)
            if e is None:
                if names and opts["--client"]:
                    print(f"{c.label}: no server named {n}")
                continue
            if c.fmt == "toml" and e.start is None:
                print(f"{c.label}: skip {n}: written inline, or its tables are spread over the file; keep [mcp_servers.{n}] and its sub-tables together first")
                continue
            try:
                spec, why = c.to_spec(e.value, e.name)
            except C.Unsupported as x:
                spec, why = None, str(x)
            if spec is None:
                if names or why not in (f"already behind {NAME}",):
                    print(f"{c.label}: skip {n}: {why}")
                continue
            plan.append((c, e, spec))
    if not plan:
        print("nothing to move")
        return
    keyed = []
    for c, e, spec in plan:
        k = assign_key(e.name, spec, servers, c.id)
        prev = servers.get(k) or {}
        own = {f: prev[f] for f in C_OWN if f in prev}
        if e.name in opts["--per-session"] or k in opts["--per-session"] or C.uses_cwd(spec):
            own["perSession"] = True
        servers[k] = {**spec, **own}
        keyed.append((c, e, spec, k))
    by_key = {}
    for c, e, spec, k in keyed:
        by_key.setdefault(k, {"spec": spec, "name": e.name, "clients": []})["clients"].append(c.label)
    n_e, n_s = len(keyed), len(by_key)
    print(f"{'Would move' if dry else 'Moving'} {n_e} entr{'y' if n_e == 1 else 'ies'} ({n_s} server{'s' if n_s != 1 else ''}) "
          f"behind {NAME}:")
    w = max(len(k) for k in by_key)
    for k, v in by_key.items():
        ps = servers[k].get("perSession")
        hint = "" if ps or not any(h in v["name"].lower() for h in STATEFUL_HINT) else \
            f"  keeps state? add --per-session {v['name']}"
        print(f"  {k:<{w}}  {short_cmd(v['spec'])}{'  [one per session]' if ps else ''}{hint}")
        print(f"  {'':<{w}}  from {', '.join(v['clients'])}")
    if dry:
        return
    ensure_installed()
    st = stamp()
    for c in {id(c): c for c, *_ in keyed}.values():
        backup_file(c, st)
    print(f"Backups of every file changed: {tilde(os.path.join(BACKUPS, st))}/")
    write_json(SERVERS, servers)
    need = sorted({k for *_x, k in keyed if not read_cache(k, servers[k])})
    failed = set(refresh(need)) if need else set()
    if failed - before_keys:  # a server that never started is not kept: no entry is left pointing at it
        for k in failed - before_keys:
            servers.pop(k, None)
        write_json(SERVERS, servers)
    records = load_imports()
    by_client = {}
    for c, e, spec, k in keyed:
        if k in failed:
            print(f"left {c.label}: {e.name} unchanged: its cache could not be built (see above)")
            continue
        by_client.setdefault(c.id, (c, []))[1].append((e.name, k))
    for cid, (c, items) in by_client.items():
        text = c.read()
        orig_text = text
        done = []
        for n, k in sorted(items, key=lambda x: -c.entries(text)[x[0]].start):  # from the end: spans stay valid
            e = c.entries(text)[n]
            new = c.shim_value(e.value, SHIM_PATH, k)
            raw = c.render(text, e, new)
            text = c.replace(text, e, raw)
            done.append({"client": cid, "path": c.path(), "name": n, "key": k, "orig_text": e.raw,
                         "shim_text": raw, "at": st})
        C.check_edit(c, orig_text, text, {d["name"]: c.shim_value(c.entries(orig_text)[d["name"]].value, SHIM_PATH, d["key"])
                                          for d in done})
        c.write(text, orig_text)
        records = [r for r in records if not (r["client"] == cid and r["name"] in {d["name"] for d in done})] + done
        save_imports(records)
        order = list(c.entries(orig_text or ""))
        names = sorted((d["name"] for d in done), key=lambda n: order.index(n) if n in order else 0)
        print(f"{c.label}: {len(done)} server{'s' if len(done) != 1 else ''} now go through {NAME}"
              f" ({', '.join(names)})")
    print(f"Done. New sessions use {NAME}; open sessions keep their own servers until restarted. "
          f"`{NAME} restore` undoes it.")


C_OWN = ("idle", "perSession", "startupTimeout")


def cmd_restore(rest) -> None:
    names, opts, sw = parse(rest, multi=("--client",))
    records = load_imports()
    sel = [r for r in records if (not names or r["name"] in names or r["key"] in names)
           and (not opts["--client"] or r["client"] in {C.get(x).id for x in opts["--client"]})]
    if not sel:
        print("nothing recorded to restore")
    st = stamp()
    keep = [r for r in records if r not in sel]
    groups = {}
    for r in sel:
        groups.setdefault(r["client"], []).append(r)
    done_clients = set()
    for cid, rs in groups.items():
        c = C.get(cid)
        b = backup_file(c, st)
        if b:
            print("backup:", b)
        text = c.read()
        orig = text
        text = text or ""
        try:
            c.entries(text)
        except ValueError as e:
            print(f"{c.label}: cannot read {tilde(c.path())} ({e}); fix it, then run restore again")
            keep.extend(rs)
            done_clients.add(cid)
            continue
        for r in rs:
            ents = c.entries(text)
            e = ents.get(r["name"])
            if e is None:
                text = c.insert(text, r["name"], r["orig_text"])
                print(f"{c.label}: {r['name']} was gone; put back")
            elif C.is_shim(e.value, r["key"]) or "--force" in sw:
                text = c.replace(text, e, r["orig_text"])
                print(f"{c.label}: restored {r['name']}")
            else:
                print(f"{c.label}: {r['name']} changed since the import; left as it is (--force puts the original back)")
                keep.append(r)
        if text != (orig or ""):
            C.check_edit(c, orig, text, {r["name"]: None for r in rs})
            c.write(text, orig)
        save_imports(keep + [r for g, rs2 in groups.items() if g not in done_clients and g != cid for r in rs2])
        done_clients.add(cid)
    save_imports(keep)
    servers = load_servers(include_disabled=True)
    used = {r["key"] for r in keep}
    for r in sel:
        k = r["key"]
        if k not in used and k in servers and not servers[k].get("manual"):
            # Park its own settings (idle, perSession) so a later import picks them up again.
            servers[k] = {**{f: servers[k][f] for f in C_OWN if f in servers[k]}, "disabled": True}
    write_json(SERVERS, servers) if os.path.isdir(HOME) else None
    if not names and not opts["--client"]:
        state = read_json(STATE, {}) or {}
        if state.get("channels"):
            undo_channels(state)
            state.pop("channels", None)
            write_json(STATE, state)
    if not any(not v.get("disabled") for v in servers.values()):
        control("stop")
    print("restart sessions to use the restored servers.")


# ---------------------------------------------------------------- from mcp-lazy (this project's earlier form)

def cmd_migrate_mcp_lazy(rest) -> None:
    """Claude Code entries that point at ~/.mcp-lazy/bin/mcp-lazy-shim move to mcp-siesta, keeping their settings.
    The original entries mcp-lazy recorded become what `restore` puts back."""
    import difflib
    dry = "--dry-run" in rest
    legacy_home = os.environ.get("MCP_LAZY_HOME") or os.path.expanduser("~/.mcp-lazy")
    legacy = read_json(os.path.join(legacy_home, "servers.json"), {}) or {}
    c = C.get("claude-code")
    text = c.read()
    if text is None:
        sys.exit(f"no {tilde(c.path())}")
    ents = c.entries(text)
    todo = [(n, e) for n, e in ents.items() if os.path.basename(str(e.value.get("command") or "")) == "mcp-lazy-shim"]
    if not todo:
        print(f"nothing points at mcp-lazy in {tilde(c.path())}")
        return
    servers = load_servers(include_disabled=True)
    new_text, records, st = text, [], stamp()
    for n, e in sorted(todo, key=lambda x: -x[1].start):
        key = (e.value.get("args") or [n])[0]
        old = legacy.get(key) or {}
        orig = old.get("orig")
        if not orig or not old.get("command"):
            print(f"skip {n}: {legacy_home}/servers.json has no record of its original entry")
            continue
        spec = {k: old[k] for k in ("command", "args", "env", "cwd") if old.get(k)}
        servers[key] = {**spec, **{f: old[f] for f in C_OWN if f in old}}
        cur = C.Entry(n, e.value, e.start, e.end, e.raw)
        shim_raw = c.render(new_text, cur, c.shim_value(e.value, SHIM_PATH, key))
        orig_raw = c.render(new_text, cur, orig)
        new_text = c.replace(new_text, cur, shim_raw)
        records.append({"client": c.id, "path": c.path(), "name": n, "key": key, "orig_text": orig_raw,
                        "shim_text": shim_raw, "at": st, "from": "mcp-lazy"})
    diff = "".join(difflib.unified_diff(text.splitlines(True), new_text.splitlines(True),
                                        tilde(c.path()), tilde(c.path()) + " (after)", n=1))
    print(diff or "no change")
    if dry or not records:
        return
    ensure_installed()
    backup_file(c, st)
    write_json(SERVERS, servers)
    need = sorted({r["key"] for r in records if not read_cache(r["key"], servers[r["key"]])})
    failed = set(refresh(need)) if need else set()
    if failed:
        sys.exit(f"left everything unchanged: could not build the cache of {', '.join(sorted(failed))}")
    C.check_edit(c, text, new_text, {r["name"]: None for r in records})
    c.write(new_text, text)
    save_imports([r for r in load_imports() if not (r["client"] == c.id and r["name"] in {x["name"] for x in records})]
                 + records)
    print(f"{len(records)} servers moved from mcp-lazy to {NAME}. Backup: {tilde(os.path.join(BACKUPS, st))}/. "
          f"Stop the old daemon with `python3 {legacy_home}/bin/mcp_lazy.py stop` once open sessions are restarted.")


# ---------------------------------------------------------------- by hand

def cmd_add(rest) -> None:
    names, opts, sw = parse(rest, flags=("--idle", "--cwd"))
    cmdline = names[-1][1:] if names and isinstance(names[-1], list) else None
    names = [n for n in names if not isinstance(n, list)]
    if len(names) != 1 or not cmdline:
        sys.exit(f"usage: {NAME} add NAME [--per-session] [--idle S] [--cwd DIR] -- COMMAND [ARGS...]")
    ensure_installed()
    servers = load_servers(include_disabled=True)
    spec = {"command": cmdline[0], "args": cmdline[1:], "manual": True}
    if "--cwd" in opts:
        spec["cwd"] = opts["--cwd"]
    if "--per-session" in sw:
        spec["perSession"] = True
    if "--idle" in opts:
        spec["idle"] = int(opts["--idle"])
    servers[names[0]] = spec
    write_json(SERVERS, servers)
    refresh([names[0]])
    print_snippet(names[0], None)


def print_snippet(key: str, cid) -> None:
    for c in ([C.get(cid)] if cid else C.CLIENTS):
        v = c.shim_value({}, SHIM_PATH, key)
        if c.fmt == "toml":
            from . import tomlspan
            print(f"# {c.label}: {c.path()}\n" + tomlspan.table_text(f"[mcp_servers.{tomlspan.key(key)}]",
                                                                        ["mcp_servers", key], v))
        else:
            print(f"// {c.label}: {c.path()}  (inside \"mcpServers\")\n"
                  + json.dumps({key: v}, indent=2)[2:-2] + "\n")


def cmd_snippet(rest) -> None:
    names, opts, _ = parse(rest, flags=("--client",))
    if len(names) != 1:
        sys.exit(f"usage: {NAME} snippet NAME [--client ID]")
    print_snippet(names[0], opts.get("--client"))


def cmd_set(rest) -> None:
    names = [a for a in rest if "=" not in a]
    pairs = [a.split("=", 1) for a in rest if "=" in a]
    if len(names) != 1 or not pairs:
        sys.exit(f"usage: {NAME} set NAME idle=600 perSession=true startupTimeout=120")
    servers = load_servers(include_disabled=True)
    if names[0] not in servers:
        sys.exit(f"no server {names[0]} in {SERVERS}")
    for k, v in pairs:
        if k not in C_OWN:
            sys.exit(f"unknown setting {k}; settable: {', '.join(C_OWN)}")
        servers[names[0]][k] = (v.lower() in ("1", "true", "yes")) if k == "perSession" else int(v)
    write_json(SERVERS, servers)
    print(f"{names[0]}: " + ", ".join(f"{k}={servers[names[0]][k]}" for k, _ in pairs) + " (applies to the next request)")


# ---------------------------------------------------------------- status

def cmd_status(rest) -> None:
    st = control("status")
    if not st:
        if "--json" in rest:
            print(json.dumps({"daemon_pid": None}))
            return
        print("daemon not running (it starts with the first session that needs it)")
        for n, s in load_servers().items():
            c = read_cache(n, s)
            print(f"  {n:24} {'cached ' + str(len(c.get('tools') or [])) + ' tools' if c else 'NO CACHE'}"
                  f"  idle {s.get('idle', DEFAULT_IDLE)}s{'  per-session' if s.get('perSession') else ''}")
        return
    if "--json" in rest:
        print(json.dumps(st, indent=1))
        return
    clients = ", ".join(f"{k} {v}" for k, v in sorted(st.get("clients", {}).items(), key=lambda x: -x[1]))
    rows = sorted(st["servers"], key=lambda r: (r["server"], r.get("session") or 0))
    running = [r for r in rows if r["state"] == "running"]
    total = sum(r.get("mb") or 0 for r in running)
    n = sum(st["sessions"].values())
    print(f"{len(running)} of {len({r['server'] for r in rows})} servers running ({total} MB) for {n} session "
          f"connection{'s' if n != 1 else ''}{' (' + clients + ')' if clients else ''}; daemon pid {st['daemon_pid']}, "
          f"{st['daemon_mb']} MB.")
    w = max([len(r["server"]) + (6 if r.get("session") else 0) for r in rows] + [6])
    print(f"  {'SERVER':<{w}}  {'STATE':8} {'MEMORY':>7} {'SESSIONS':>8} {'CALLS':>6} {'IDLE':>6}")
    for r in rows:
        name = r["server"] + (f" [s{r['session']}]" if r.get("session") else "")
        state = {"running": "running", "starting": "starting"}.get(r["state"], "asleep")
        mem = f"{r['mb']} MB" if r["state"] == "running" else "-"
        print(f"  {name:<{w}}  {state:8} {mem:>7} {st['sessions'].get(r['server'], 0):>8} {r.get('calls', 0):>6} "
              f"{str(r.get('idle_s')) + 's':>6}")
        if r.get("last_error"):
            print(f"  {'':<{w}}  last error: {r['last_error'][:150]}")


def cmd_stop(_rest) -> None:
    print("stopped" if control("stop") else "daemon not running")


# ---------------------------------------------------------------- Claude Code channel plugins

CLAUDE_SETTINGS = os.path.expanduser("~/.claude/settings.json")


def cmd_channels(rest) -> None:
    if "--project" not in rest:
        sys.exit(f"usage: {NAME} channels --project DIR PLUGIN...")
    i = rest.index("--project")
    project = os.path.abspath(os.path.expanduser(rest[i + 1]))
    plugins = [a for a in rest[:i] + rest[i + 2:] if not a.startswith("--")]
    ensure_home()
    d = os.path.join(BACKUPS, stamp(), "claude-code")
    os.makedirs(d, exist_ok=True)
    if os.path.exists(CLAUDE_SETTINGS):
        shutil.copy2(CLAUDE_SETTINGS, d)
    settings = read_json(CLAUDE_SETTINGS, {}) or {}
    local = os.path.join(project, ".claude", "settings.local.json")
    proj = read_json(local, {}) or {}
    state = read_json(STATE, {}) or {}
    rec = state.setdefault("channels", {"user": {}, "project": {}})
    for p in plugins:
        rec["user"].setdefault(p, settings.get("enabledPlugins", {}).get(p))
        rec["project"].setdefault(local, {}).setdefault(p, proj.get("enabledPlugins", {}).get(p))
        settings.setdefault("enabledPlugins", {})[p] = False
        proj.setdefault("enabledPlugins", {})[p] = True
    write_json(STATE, state)
    os.makedirs(os.path.dirname(CLAUDE_SETTINGS), exist_ok=True)
    write_json(CLAUDE_SETTINGS, settings, mode=0o644)
    os.makedirs(os.path.dirname(local), exist_ok=True)
    write_json(local, proj, mode=0o644)
    print(f"off in {CLAUDE_SETTINGS}, on in {local}: {', '.join(plugins)}")


def undo_channels(state) -> None:
    rec = state.get("channels") or {}
    settings = read_json(CLAUDE_SETTINGS, {}) or {}
    for p, v in (rec.get("user") or {}).items():
        if v is None:
            settings.get("enabledPlugins", {}).pop(p, None)
        else:
            settings.setdefault("enabledPlugins", {})[p] = v
    write_json(CLAUDE_SETTINGS, settings, mode=0o644)
    for path, vals in (rec.get("project") or {}).items():
        proj = read_json(path, {}) or {}
        for p, v in vals.items():
            if v is None:
                proj.get("enabledPlugins", {}).pop(p, None)
            else:
                proj.setdefault("enabledPlugins", {})[p] = v
        if not proj.get("enabledPlugins"):
            proj.pop("enabledPlugins", None)
        write_json(path, proj, mode=0o644)
    print("channel plugins restored")


# ---------------------------------------------------------------- main

OPTIONS = {"install": (), "clients": ("--json",), "import": ("--client", "--per-session", "--all", "--dry-run"),
           "restore": ("--client", "--all", "--force"), "add": ("--idle", "--cwd", "--per-session"), "snippet": ("--client",),
           "set": (), "status": ("--json",), "refresh": (), "stop": (), "restart": (),
           "channels": ("--project",), "migrate-mcp-lazy": ("--dry-run",)}


def main() -> None:
    cmd, rest = (sys.argv[1] if len(sys.argv) > 1 else "help"), sys.argv[2:]
    if cmd == "daemon":
        return core.run_daemon()
    table = {"install": cmd_install, "clients": cmd_clients, "import": cmd_import, "restore": cmd_restore,
             "add": cmd_add, "snippet": cmd_snippet, "set": cmd_set, "status": cmd_status, "stop": cmd_stop,
             "channels": cmd_channels, "migrate-mcp-lazy": cmd_migrate_mcp_lazy}
    if cmd in OPTIONS:  # before anything runs: `restore --help` must show help, not restore every client
        given = rest[:rest.index("--")] if "--" in rest else rest
        if "--help" in given or "-h" in given:
            print(__doc__.strip() + f"\n\n{HOMEPAGE}")
            return
        unknown = [a for a in given if a.startswith("-") and a not in OPTIONS[cmd]]
        if unknown:
            sys.exit(f"{NAME} {cmd}: unknown option {unknown[0]}; nothing was changed. See `{NAME} --help`.")
    if cmd in table:
        return table[cmd](rest)
    if cmd == "refresh":
        names = [a for a in rest if not a.startswith("--")] or list(load_servers())
        sys.exit(1 if refresh(names) else 0)
    if cmd == "restart":
        cmd_stop(rest)
        print("the daemon starts again on the next request; open sessions reconnect by themselves")
        return
    if cmd in ("version", "--version", "-V"):
        print(f"{NAME} {VERSION}")
        print("Based on mcp-siesta by Zhiyuan Song (https://github.com/realAllenSong/mcp-siesta).")
        print("Licensed under the GNU AGPL v3 with attribution terms (see NOTICE); commercial licences: song@entropinia.com")
        return
    print(__doc__.strip() + f"\n\n{HOMEPAGE}")
