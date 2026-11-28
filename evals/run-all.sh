#!/bin/sh
# The runs quoted in the README, as run on the author's Mac (M3 Max, 36 GB). Memory-heavy ones go through the
# machine's shared memory queue there (`rosetta guard run`); elsewhere, drop that prefix.
set -eu
cd "$(dirname "$0")/.."
d=$(date +%Y%m%d)
os=$(uname -s | tr 'A-Z' 'a-z')
guard=${GUARD:-}
PY=${PY:-python3}
$guard $PY evals/headtohead.py --profile realistic --sessions 1,2,4,8,16,32 --budget-gb 8 --json "evals/results/h2h-realistic-$os-$d.json"
$guard $PY evals/headtohead.py --profile synthetic --servers 8 --mb 30 --start-s 0.5 --sessions 1,4,8,16,32 --budget-gb 8 \
  --json "evals/results/h2h-synthetic-$os-$d.json"
$PY evals/stability.py --sessions 16 --servers 8 --calls 25 --json "evals/results/stability-$os-$d.json"
$PY evals/clients_e2e.py --json "evals/results/clients-e2e-$os-$d.json"
$PY evals/chart.py "evals/results/h2h-realistic-$os-$d.json" docs/assets/memory-realistic.svg
