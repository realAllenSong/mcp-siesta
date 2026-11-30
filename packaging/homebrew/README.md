# Homebrew

`mcp-siesta.rb` is the formula published as `Formula/mcp-siesta.rb` in
[realAllenSong/homebrew-tap](https://github.com/realAllenSong/homebrew-tap) (v0.1.0 since 2026-11-29).

Release steps (maintainer):

1. Tag the release: `git tag vX.Y.Z && git push origin vX.Y.Z`.
2. `curl -sL https://github.com/realAllenSong/mcp-siesta/archive/refs/tags/vX.Y.Z.tar.gz | shasum -a 256`
3. Put the new url and sha256 in the formula, copy it to `Formula/mcp-siesta.rb` in `realAllenSong/homebrew-tap`, push.
4. Users: `brew install realallensong/tap/mcp-siesta`

Test locally without publishing anything (what was done for v0.1.0, see `test-local.sh`): build a tarball with
`git archive`, point a copy of the formula at it with a `file://` URL, install it from a throwaway local tap,
run `brew test`, then uninstall and remove the tap.
