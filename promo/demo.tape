# vhs promo/demo.tape   (writes promo/out/terminal-demo.gif, a recording of the real commands; brew install vhs)
# The README hero is promo/hero/hero.html, rendered by promo/hero/render.mjs.
# Everything runs in a throwaway HOME (promo/demo-setup.sh) with stand-in servers that weigh what real ones do.
Output promo/out/terminal-demo.gif
Set FontSize 15
Set Width 1100
Set Height 600
Set Padding 18
Set Theme "Builtin Light"
Set TypingSpeed 30ms
Set Shell "bash"

Hide
Type ". promo/demo-setup.sh && clear" Enter
Sleep 1s
Show

Type "# Without mcp-siesta: 6 agent sessions, each starts its own drawio, memory and browser server." Enter
Type "sessions 6 300 --direct &" Enter
Sleep 4s
Type "footprint" Enter
Sleep 4s
Hide
Type "kill %1; pkill -f $HOME/fake_server.py; sleep 1; clear" Enter
Sleep 2s
Show

Type "# With mcp-siesta: same servers, same names, same tools. One command, backups first." Enter
Type "mcp-siesta import --all" Enter
Sleep 7s
Type "clear; sessions 6 300 &" Enter
Sleep 5s
Type "mcp-siesta status" Enter
Sleep 3s
Type "footprint" Enter
Sleep 5s
Type "# One shared copy of each server that was called; browser was not, so it sleeps. Undo:" Enter
Type "mcp-siesta restore | grep restored" Enter
Sleep 5s
Hide
Type "kill %1; pkill -f $HOME/fake_server.py; mcp-siesta stop >/dev/null; rm -rf $DEMO_HOME" Enter
Sleep 2s
