# vhs promo/demo.tape   (writes promo/out/demo.gif; brew install vhs)
Output promo/out/demo.gif
Set FontSize 15
Set Width 1100
Set Height 640
Set Padding 18
Set Theme "Builtin Light"
Set TypingSpeed 35ms
Set Shell "bash"

Hide
Type ". promo/demo-setup.sh && clear" Enter
Sleep 1s
Show

Type "# Claude Code, Codex and Gemini CLI each start every MCP server in every session." Enter
Sleep 1s
Type "mcp-siesta clients" Enter
Sleep 3s
Type "mcp-siesta import --all" Enter
Sleep 7s
Type "clear; sessions 6 60 &" Enter
Sleep 6s
Type "mcp-siesta status" Enter
Sleep 6s
Type "# 18 connections from 6 sessions: one daemon, one copy of drawio and memory; browser sleeps until called." Enter
Sleep 3s
Type "mcp-siesta restore >/dev/null && grep -c fake_server ~/.claude.json  # back exactly as before" Enter
Sleep 4s
Hide
Type "pkill -f promo/bin/sessions; mcp-siesta stop >/dev/null; rm -rf $DEMO_HOME" Enter
Sleep 2s
