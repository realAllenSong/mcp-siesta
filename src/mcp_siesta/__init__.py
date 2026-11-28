"""mcp-siesta: one shared, sleeping copy of each local MCP server for every agent session.

The product name lives here and nowhere else in the Python code: rename the project by changing NAME
(and the matching defaults at the top of shim.c, which the installer overrides with -D flags anyway).
"""
NAME = "mcp-siesta"
VERSION = "0.1.0"
ENV_PREFIX = NAME.upper().replace("-", "_")  # MCP_SIESTA
SHIM = NAME + "-shim"                          # the per-session pipe the client configs point at
LAUNCHER = NAME + "d"                          # the script the shim runs to start the daemon
HOMEPAGE = "https://github.com/realAllenSong/" + NAME
