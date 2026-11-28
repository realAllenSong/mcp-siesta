"""Reference emulation of the closest alternative's memory model, elis132/mcp-ondemand (MIT): ONE proxy process per
session (it merges every server into one client entry and renames tools to <server>__<tool>) in front of one shared
daemon. Its README gives 49 MB per open session for the Node proxy and 66 MB once for the daemon (Windows 11, Node
22). This is NOT mcp-ondemand: it is a Python stand-in that holds enough memory to weigh what the Node proxy weighs,
and it forwards to the mcp-siesta daemon (started with ballast to weigh what that daemon weighs), so the memory of
the architecture can be measured next to the others without running unreviewed third-party code. Its latency says
nothing about mcp-ondemand's.

    python3 ondemand_ref.py PROXY_MB SERVER... (env MCP_SIESTA_HOME points at the daemon's home)
"""
import json
import os
import socket
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcp_siesta.core import HOME, SOCK  # noqa: E402
from memory import footprint  # noqa: E402

target_mb, servers = int(sys.argv[1]), sys.argv[2:]
have = footprint(os.getpid()) / 2**20
ballast = bytearray(max(0, int((target_mb - have) * 2**20)))
for i in range(0, len(ballast), 4096):
    ballast[i] = 1
out_lock = threading.Lock()
conns, pending, next_id = {}, {}, [0]


def send(obj):
    with out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def connect(server):
    import subprocess
    import time
    s = None
    for i in range(150):  # start the daemon when none answers, as the real proxy (and the shim) do
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(SOCK)
            break
        except OSError:
            s.close()
            if i in (0, 50):
                subprocess.Popen([os.path.join(HOME, "bin", "mcp-siestad"), "daemon"], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.1)
    s.sendall(json.dumps({"hello": 1, "server": server, "cwd": os.getcwd(), "ppid": os.getpid()}).encode() + b"\n")
    f = s.makefile("rb")

    def pump():
        for line in f:
            m = json.loads(line)
            if "id" in m and m.get("method") is None and m["id"] in pending:
                orig, kind = pending.pop(m["id"])
                if kind:  # a list or initialize asked of every server: collect
                    kind(server, m)
                else:
                    send({**m, "id": orig})
    threading.Thread(target=pump, daemon=True).start()
    conns[server] = s
    return s


def ask(server, msg, orig, kind=None):
    next_id[0] += 1
    pending[next_id[0]] = (orig, kind)
    s = conns.get(server) or connect(server)
    s.sendall(json.dumps({**msg, "id": next_id[0]}).encode() + b"\n")


def gather(method, msg):
    """Ask every server, merge the answers (tools renamed server__tool), answer once."""
    got, lock, done = {}, threading.Lock(), threading.Event()

    def one(server, m):
        with lock:
            got[server] = m.get("result") or {}
            if len(got) == len(servers):
                done.set()
    for s in servers:
        ask(s, msg, msg["id"], one)
    done.wait(120)
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                           "serverInfo": {"name": "ondemand-ref", "version": "1"}}})
    else:
        tools = [{**t, "name": f"{s}__{t['name']}"} for s in servers for t in got.get(s, {}).get("tools", [])]
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": tools}})


for line in sys.stdin:
    try:
        m = json.loads(line)
    except ValueError:
        continue
    if "id" not in m:
        continue
    method = m.get("method")
    if method in ("initialize", "tools/list"):
        gather(method, m)
    elif method == "tools/call":
        server, tool = m["params"]["name"].split("__", 1)
        ask(server, {**m, "params": {**m["params"], "name": tool}}, m["id"])
    else:
        send({"jsonrpc": "2.0", "id": m["id"], "result": {}})
