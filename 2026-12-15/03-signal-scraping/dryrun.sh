#!/bin/sh
# Offline dry run on fictional fixtures. No network, no keys, $0. Run from the skill folder.
set -e
# A throwaway hash key so the dry run never creates a real key file.
export SIGNAL_HASH_KEY="$(python3 -I -c 'import os; print(os.urandom(32).hex())')"  # a new throwaway key each dry run
cd "$(dirname "$0")"
rm -rf dryrun-state && mkdir -p dryrun-state
cp fixtures/ledger-sample.jsonl dryrun-state/ledger.jsonl
O="--overlay fixtures/sample-overlay.json"
[ -f config/mybusiness.json ] && O="--overlay config/mybusiness.json"
S="python3 -I scripts/signals.py $O --overlay fixtures/dryrun-overlay.json --competitors fixtures/competitors.json --run dry-1"
$S plan
$S collect --fixture fixtures/engagers-sample.json
$S prep
$S classify-rules
$S merge
echo "--- live collect must refuse without the gates:"
$S collect --approved-hash wrong 2>&1 || true
