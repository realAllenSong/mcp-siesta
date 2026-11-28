# Changelog

## 0.1.0 (unreleased)

- First standalone release, grown out of the `mcp-lazy` skill in the author's Rosetta toolkit.
- Clients: Claude Code, Claude Desktop, Codex CLI, Cursor and Gemini CLI (`import` / `restore`), Pi (extension),
  anything else by hand (`add` / `snippet`). One daemon serves all of them.
- Linux support (`/proc`), and a socket fallback for long home paths.
- `clients`, `add`, `snippet` and `set` commands; plainer `status`.
- The shim waits for answers still due when its input ends (`printf ... | mcp-siesta-shim NAME` works).
- Evals: realistic server sizes, up to 32 sessions, an mcp-ondemand-style reference arm, real clients end to end.
