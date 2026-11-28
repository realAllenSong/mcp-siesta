"""The daemon and shim: pass-through, cache, idle stop, perSession, crashes, socket path."""
from __future__ import annotations

import json
import os
import signal
import time

from conftest import INIT, NAME, alive, until


def test_passthrough(env):
    env.servers(fake={})
    c = env.session("fake")
    init = c.handshake()["result"]
    assert init["serverInfo"]["name"] == "fake"
    assert init["instructions"] == "fake is a test server."
    assert init["capabilities"]["tools"]["listChanged"] is True  # the gateway can tell sessions about changes
    tools = c.call("tools/list", {})[0]["result"]["tools"]
    assert [t["name"] for t in tools] == ["echo", "bump", "sleep", "progress", "whoami", "getenv"]
    assert c.call("prompts/list", {})[0]["result"]["prompts"][0]["name"] == "hello"
    assert c.tool("echo", text="héllo ✓") == "héllo ✓"
    r, _ = c.call("tools/call", {"name": "nope", "arguments": {}})
    assert r["error"]["code"] == -32602 and "unknown tool" in r["error"]["message"]  # server errors pass through
    assert c.call("ping")[0]["result"] == {}
    # progress notifications reach the session with the session's own token
    rid = c.request("tools/call", {"name": "progress", "arguments": {"steps": 3}, "_meta": {"progressToken": "tok-1"}})
    r = c.wait(rid)
    assert r["result"]["content"][0]["text"] == "done"
    prog = [n for n in c.notes if n.get("method") == "notifications/progress"]
    assert [n["params"]["progress"] for n in prog] == [1, 2, 3]
    assert {n["params"]["progressToken"] for n in prog} == {"tok-1"}
    # ids are remapped per session: two sessions using the same ids get their own answers
    d = env.session("fake")
    d.handshake()
    for i in range(20):
        assert c.tool("echo", text=f"c{i}") == f"c{i}"
        assert d.tool("echo", text=f"d{i}") == f"d{i}"


def test_cache_answers_without_starting(env):
    env.servers(fake={"start": 1.0})
    c = env.session("fake")
    c.handshake()                       # first use ever: starts the server to learn its lists
    assert len(env.running("fake")) == 1
    c.close()
    env.stop()
    until(lambda: not env.status().get("daemon_pid"))
    t = time.perf_counter()
    d = env.session("fake")
    r = d.handshake()
    tools = d.call("tools/list", {})[0]["result"]["tools"]
    took = time.perf_counter() - t
    assert r["result"]["serverInfo"]["name"] == "fake" and len(tools) == 6
    assert took < 0.9, took             # no 1 s server start: it came from the cache
    assert env.running("fake") == []    # still nothing running
    assert d.tool("echo", text="x") == "x"  # the first real call starts it
    assert len(env.running("fake")) == 1


def test_cache_follows_config_change(env):
    data = env.servers(fake={})
    c = env.session("fake")
    c.handshake()
    c.close()
    cache = os.path.join(env.rt, "cache", "fake.json")
    key1 = json.load(open(cache))["key"]
    data["fake"]["args"][2] = "6"       # a different command line is a different server
    json.dump(data, open(os.path.join(env.rt, "servers.json"), "w"))
    d = env.session("fake")
    d.handshake()
    assert json.load(open(cache))["key"] != key1
    assert "secret" not in open(cache).read()


def test_idle_stop_and_restart(env):
    env.servers(fake={"idle": 1})
    c = env.session("fake")
    c.handshake()
    assert c.tool("echo", text="a") == "a"
    pid = json.loads(c.tool("whoami"))["pid"]
    assert until(lambda: not alive(pid), 6)
    assert env.running("fake") == []
    assert c.tool("echo", text="b") == "b"  # the same open session starts it again
    assert json.loads(c.tool("whoami"))["pid"] != pid


def test_shared_vs_per_session(env):
    env.servers(shared={}, own={"perSession": True})
    a, b = env.session("shared"), env.session("shared")
    for s in (a, b):
        s.handshake()
    assert a.tool("bump") == "1" and b.tool("bump") == "2"  # one copy for both sessions
    x, y = env.session("own", cwd="/tmp"), env.session("own", cwd=env.home)
    for s in (x, y):
        s.handshake()
    assert x.tool("bump") == "1" and y.tool("bump") == "1"  # one copy each
    wx, wy = json.loads(x.tool("whoami")), json.loads(y.tool("whoami"))
    assert wx["pid"] != wy["pid"]
    assert os.path.realpath(wx["cwd"]) == os.path.realpath("/tmp")  # started in its session's folder
    assert os.path.realpath(wy["cwd"]) == os.path.realpath(env.home)
    assert len(env.running("own")) == 2
    x.close()                                                  # a per-session copy goes with its session
    assert until(lambda: not alive(wx["pid"]), 6)
    assert alive(wy["pid"]) and len(env.running("own")) == 1
    a.close()                                                  # a shared one stays for the others
    time.sleep(0.5)
    assert b.tool("bump") == "3"


def test_server_crash(env):
    env.servers(fake={})
    c = env.session("fake")
    c.handshake()
    c.tool("echo", text="warm")
    pid = env.running("fake")[0]["pid"]
    os.kill(pid, signal.SIGKILL)
    time.sleep(0.5)
    assert c.tool("echo", text="again") == "again"
    assert env.running("fake")[0]["pid"] != pid


def test_daemon_crash_recovery(env):
    """In flight when the daemon dies: a tool call is answered at once with a retry error (it may have run), a
    read-only request is sent again to the new daemon and answered. The session itself never notices otherwise."""
    env.servers(fake={})
    c = env.session("fake")
    c.handshake()
    assert c.tool("echo", text="warm") == "warm"
    old = env.daemon_pid()
    server = env.running("fake")[0]["pid"]
    os.kill(old, signal.SIGSTOP)                 # freeze it, so both requests are certainly in flight
    call = c.request("tools/call", {"name": "echo", "arguments": {"text": "lost?"}})
    lst = c.request("tools/list", {})
    time.sleep(0.3)
    os.kill(old, signal.SIGKILL)
    r1, r2 = c.wait(call, 20), c.wait(lst, 20)
    assert "gateway restarted" in r1["error"]["message"], r1
    assert len(r2["result"]["tools"]) == 6, r2
    assert c.tool("echo", text="after") == "after"  # same session, new daemon
    new = env.daemon_pid()
    assert new and new != old
    assert until(lambda: not alive(server), 10)  # the old daemon's server did not linger


def test_many_sessions_concurrent(env):
    import threading
    env.servers(a={}, b={})
    sessions = [env.session(k) for _ in range(6) for k in ("a", "b")]
    for s in sessions:
        s.handshake()
    bad = []

    def work(i, s):
        for m in range(15):
            if s.tool("echo", text=f"{i}-{m}") != f"{i}-{m}":
                bad.append((i, m))
    ts = [threading.Thread(target=work, args=(i, s)) for i, s in enumerate(sessions)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not bad
    st = env.status()
    assert len([r for r in st["servers"] if r["state"] == "running"]) == 2
    assert sum(st["sessions"].values()) == 12


def test_long_home_socket_fallback(tmp_path):
    """A HOME too long for a unix socket path (104 bytes on macOS) moves the socket to /tmp/NAME-UID/."""
    import shutil
    import tempfile
    from conftest import Env
    base = tempfile.mkdtemp(prefix="ms", dir="/tmp")
    home = os.path.join(base, "x" * 60, "y" * 40)
    os.makedirs(home)
    e = Env(home)
    try:
        e.cli("install")
        e.servers(fake={})
        c = e.session("fake")
        assert c.handshake()["result"]["serverInfo"]["name"] == "fake"
        assert c.tool("echo", text="ok") == "ok"
        assert e.status()["daemon_pid"]
        assert os.listdir(f"/tmp/{NAME}-{os.getuid()}")
    finally:
        for c in e.clients:
            c.close()
        e.stop()
        shutil.rmtree(base, ignore_errors=True)


def test_unknown_server_and_bad_command(env):
    env.servers(broken={"start": 0})
    data = json.load(open(os.path.join(env.rt, "servers.json")))
    data["broken"]["command"] = "/nonexistent/server"
    json.dump(data, open(os.path.join(env.rt, "servers.json"), "w"))
    c = env.session("broken")
    r = c.handshake()
    assert "error" in r and "broken" in r["error"]["message"]
    d = env.session("nosuch")
    r = d.handshake()
    assert "no server named nosuch" in r["error"]["message"]


def test_piped_stdin_gets_its_answers(env):
    """`printf requests | mcp-siesta-shim NAME`: stdin ends at once, the answers still come back."""
    import subprocess
    env.servers(fake={})
    reqs = "".join(json.dumps(m) + "\n" for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "piped"}}}])
    out = subprocess.run([env.shim, "fake"], input=reqs, capture_output=True, text=True, env=env.env, timeout=30).stdout
    got = {m["id"]: m for m in map(json.loads, out.splitlines())}
    assert got[1]["result"]["serverInfo"]["name"] == "fake"
    assert got[2]["result"]["content"][0]["text"] == "piped"


def test_ids_written_differently_still_match(env):
    """The daemon re-encodes ids ("\\u00e9" comes back as "é", 1e2 as 100.0); the shim still pairs each answer with
    its request, so it does not wait for answers it already passed on when its input ends."""
    import subprocess
    env.servers(fake={})
    c = env.session("fake")
    c.handshake()  # build the cache first
    c.close()
    raw = ('{"jsonrpc":"2.0","id":"\\u00e9x","method":"ping"}\n'
           '{"jsonrpc":"2.0","id":1e2,"method":"tools/list","params":{}}\n')
    t = time.time()
    out = subprocess.run([env.shim, "fake"], input=raw, capture_output=True, text=True, env=env.env, timeout=30).stdout
    took = time.time() - t
    ids = [json.loads(line)["id"] for line in out.splitlines()]
    assert "éx" in ids and 100 in ids
    assert took < 3, took  # would be 5 s if the answers were not matched
