#!/bin/sh
# The steps of .github/workflows/ci.yml, runnable on this machine or in a Linux container:
#   docker run --rm -v "$PWD":/src:ro python:3.12-slim sh -c \
#     'apt-get update -qq && apt-get install -y -qq gcc >/dev/null && cp -r /src /w && cd /w && scripts/ci-local.sh'
set -eu
PY=${PYTHON:-python3}
out=${CI_OUT:-/tmp/mcp-siesta-ci}
mkdir -p "$out"
echo "== shim compiles without warnings"
cc -O2 -Wall -Wextra -Werror -o "$out/shim" src/mcp_siesta/shim.c
echo "== install from this checkout"
venv="$out/venv"
$PY -m venv "$venv"
"$venv/bin/python" -m pip install -q --upgrade pip pytest
"$venv/bin/python" -m pip install -q .
"$venv/bin/mcp-siesta" version
HOME=$(mktemp -d) "$venv/bin/mcp-siesta" install
echo "== tests"
"$venv/bin/python" -m pytest -q
echo "== stability eval"
"$venv/bin/python" evals/stability.py --sessions 8 --servers 4 --calls 20 --json "$out/stability.json"
echo "== small head-to-head"
"$venv/bin/python" evals/headtohead.py --profile synthetic --servers 4 --mb 20 --start-s 0.3 --sessions 1,4 \
  --budget-gb 1 --json "$out/h2h.json"
echo "CI steps passed ($("$venv/bin/python" -c 'import sys, platform; print(sys.platform, platform.machine(), platform.python_version())'))"
