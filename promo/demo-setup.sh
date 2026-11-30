#!/bin/sh
# A throwaway HOME for the demo recording: Claude Code, Codex and Gemini CLI configs, each with the same three local
# MCP servers (stand-ins from evals/fake_server.py that weigh what the real ones do). Nothing outside it is touched.
# Usage: . promo/demo-setup.sh   (sets DEMO_HOME and HOME for the recording shell)
repo=$(cd "$(dirname "${0:-.}")/.." 2>/dev/null && pwd)
[ -f "$repo/evals/fake_server.py" ] || repo=$(pwd)
DEMO_HOME=$(mktemp -d /tmp/siesta-demo.XXXX)
py=$(command -v python3)
cp "$repo/evals/fake_server.py" "$DEMO_HOME/fake_server.py"   # own copy, so footprint counts only this demo's servers
srv() { printf '"command": "%s", "args": ["%s/fake_server.py", "%s", "%s", "%s"]' "$py" "$DEMO_HOME" "$1" "$2" "$3"; }
mkdir -p "$DEMO_HOME/.codex" "$DEMO_HOME/.gemini"
cat > "$DEMO_HOME/.claude.json" <<J
{
  "mcpServers": {
    "drawio": { "type": "stdio", $(srv drawio 135 1.4), "env": {} },
    "memory": { "type": "stdio", $(srv memory 55 0.5), "env": {} },
    "browser": { "type": "stdio", $(srv browser 200 2.0), "env": {} }
  }
}
J
for n in drawio:135:1.4 memory:55:0.5 browser:200:2.0; do
  IFS=: read name mb s <<X
$n
X
  printf '[mcp_servers.%s]\ncommand = "%s"\nargs = ["%s/fake_server.py", "%s", "%s", "%s"]\n\n' "$name" "$py" "$DEMO_HOME" "$name" "$mb" "$s" >> "$DEMO_HOME/.codex/config.toml"
done
cat > "$DEMO_HOME/.gemini/settings.json" <<J
{ "mcpServers": { "drawio": { $(srv drawio 135 1.4) }, "memory": { $(srv memory 55 0.5) } } }
J
export DEMO_HOME HOME="$DEMO_HOME" PATH="$repo/promo/bin:$PATH" PYTHONPATH="$repo/src"
