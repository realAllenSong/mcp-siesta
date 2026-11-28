#!/bin/sh
# Install the formula from a throwaway local tap against a tarball of HEAD, run its test, remove everything.
# Publishes nothing. Usage: packaging/homebrew/test-local.sh
set -eu
repo=$(cd "$(dirname "$0")/../.." && pwd)
work=$(mktemp -d /tmp/msbrew.XXXX)
tap=mcpsiesta-local/test
trap 'brew uninstall --force mcp-siesta >/dev/null 2>&1 || true; brew untap "$tap" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
git -C "$repo" archive --format=tar.gz --prefix=mcp-siesta-0.1.0/ -o "$work/mcp-siesta-0.1.0.tar.gz" HEAD
sha=$(shasum -a 256 "$work/mcp-siesta-0.1.0.tar.gz" | cut -d' ' -f1)
brew tap-new --no-git "$tap" >/dev/null
dir="$(brew --repository)/Library/Taps/mcpsiesta-local/homebrew-test/Formula"
sed -e "s|^  url .*|  url \"file://$work/mcp-siesta-0.1.0.tar.gz\"|" -e "s|REPLACE_WITH_SHA256_OF_THE_RELEASE_TARBALL|$sha|" \
  "$repo/packaging/homebrew/mcp-siesta.rb" > "$dir/mcp-siesta.rb"
HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_FROM_API=1 brew install --build-from-source "$tap/mcp-siesta"
HOMEBREW_NO_AUTO_UPDATE=1 brew test "$tap/mcp-siesta"
"$(brew --prefix)/bin/mcp-siesta" version
echo "local Homebrew install and test: OK"
