# Contributing to mcp-siesta

Bug reports, client support, docs and translations are all welcome.

## Getting started

```bash
git clone https://github.com/realAllenSong/mcp-siesta.git
cd mcp-siesta
python3 -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/python -m pytest -q          # isolated HOMEs; never touches your real client configs
scripts/ci-local.sh                    # what CI runs: tests, stability eval, a small head-to-head
```

The daemon is Python standard library only and must keep working on Python 3.9 (macOS's `/usr/bin/python3`). The
shim must build with `cc -O2 -Wall -Wextra -Werror` on macOS and Linux.

## Adding a client

A client is a small class in `src/mcp_siesta/clients.py`: where its config lives, how its entries are read
(`JSONClient` covers most), which keys launch the server, and how its variables translate. Add a fixture to
`tests/test_clients.py` (with the file as users really write it: comments, other servers, remote servers), and if
the client has a command that starts MCP servers without a model, add it to `evals/clients_e2e.py`.

## Pull requests

- Open an issue first for larger changes.
- Keep pull requests focused; include the test that shows the change works.
- Memory or latency claims need a run of `evals/headtohead.py` or `evals/stability.py` with the JSON attached.

## License

By contributing you agree that your changes are released under the [MIT License](LICENSE). You keep copyright to
your contribution.

## Questions

Open an issue, or write to song@entropinia.com.
