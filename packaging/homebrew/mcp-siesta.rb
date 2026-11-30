# Homebrew formula for the realallensong/tap tap (copy to Formula/mcp-siesta.rb in realAllenSong/homebrew-tap).
# At release: set url to the tag's tarball and sha256 to `shasum -a 256` of it (see packaging/homebrew/README.md).
class McpSiesta < Formula
  desc "One shared, sleeping copy of each local MCP server for every agent session"
  homepage "https://github.com/realAllenSong/mcp-siesta"
  url "https://github.com/realAllenSong/mcp-siesta/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "REPLACE_WITH_SHA256_OF_THE_RELEASE_TARBALL"
  license "AGPL-3.0-only"
  head "https://github.com/realAllenSong/mcp-siesta.git", branch: "main"

  depends_on "python@3.13"

  def python3
    Formula["python@3.13"].opt_bin/"python3.13"
  end

  def install
    libexec.install "src/mcp_siesta"
    system ENV.cc, "-O2", "-Wall", "-DAPP_NAME=\"mcp-siesta\"", "-DAPP_ENV_HOME=\"MCP_SIESTA_HOME\"",
           "-o", libexec/"mcp-siesta-shim", libexec/"mcp_siesta/shim.c"
    (bin/"mcp-siesta").write <<~SH
      #!/bin/sh
      # The shim is built here, so `mcp-siesta install` needs no compiler; the daemon runs on Homebrew's Python.
      export MCP_SIESTA_PYTHON="#{python3}"
      export MCP_SIESTA_PREBUILT_SHIM="#{opt_libexec}/mcp-siesta-shim"
      PYTHONPATH="#{opt_libexec}" exec "#{python3}" -s -m mcp_siesta "$@"
    SH
    pkgshare.install "integrations/pi/mcp-siesta.ts"
  end

  def caveats
    <<~EOS
      See which servers each harness (Claude Code, Codex, Cursor, Gemini CLI, Claude Desktop) has, then move them:
        mcp-siesta clients
        mcp-siesta import --all --dry-run
        mcp-siesta import --all
      Open sessions keep their servers until restarted. `mcp-siesta restore` puts every entry back exactly;
      run it before `brew uninstall mcp-siesta`.
      Pi has no MCP of its own; to give it these servers:
        mkdir -p ~/.pi/agent/extensions && cp #{opt_pkgshare}/mcp-siesta.ts ~/.pi/agent/extensions/
    EOS
  end

  test do
    ENV["HOME"] = testpath
    system bin/"mcp-siesta", "install"
    shim = testpath/".mcp-siesta/bin/mcp-siesta-shim"
    assert_predicate shim, :executable?
    (testpath/"srv.py").write <<~PY
      import json, sys
      for line in sys.stdin:
          m = json.loads(line)
          if "id" not in m: continue
          r = {"initialize": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                              "serverInfo": {"name": "t", "version": "1"}},
               "tools/list": {"tools": [{"name": "hi", "inputSchema": {"type": "object"}}]},
               "tools/call": {"content": [{"type": "text", "text": "hello"}]}}.get(m["method"], {})
          print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
    PY
    system bin/"mcp-siesta", "add", "t", "--", python3, testpath/"srv.py"
    reqs = [
      { jsonrpc: "2.0", id: 1, method: "initialize", params: {} },
      { jsonrpc: "2.0", id: 2, method: "tools/call", params: { name: "hi", arguments: {} } },
    ].map(&:to_json).join("\n") + "\n"
    out = pipe_output("#{shim} t", reqs)
    assert_match '"text":"hello"', out
    system bin/"mcp-siesta", "stop"
  end
end
