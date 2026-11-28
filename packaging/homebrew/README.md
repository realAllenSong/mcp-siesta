# Homebrew

`mcp-siesta.rb` is the formula for the `realallensong/tap` tap. It is not published from this repository.

Release steps (maintainer):

1. Tag the release: `git tag v0.1.0 && git push origin v0.1.0` (the repository must be public for Homebrew to
   download the tarball).
2. `curl -sL https://github.com/realAllenSong/mcp-siesta/archive/refs/tags/v0.1.0.tar.gz | shasum -a 256`
3. Put that sha256 in the formula, copy it to `Formula/mcp-siesta.rb` in `realAllenSong/homebrew-tap`, push.
4. Users: `brew install realallensong/tap/mcp-siesta`

Test locally without publishing anything (what was done for v0.1.0, see `test-local.sh`): build a tarball with
`git archive`, point a copy of the formula at it with a `file://` URL, install it from a throwaway local tap,
run `brew test`, then uninstall and remove the tap.
