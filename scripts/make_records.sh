#!/usr/bin/env bash
# Regenerates the committed execution records with the live model (needs OPENROUTER_API_KEY in env or .env).
# Interactive answers are piped into the runner's stdin, so the run is reproducible without a terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONUTF8=1
PY="${PY:-python}"
R=records; W=.scratch/rec
rm -rf "$W" "$R"; mkdir -p "$R"
run() { "$PY" -m oppagent.runner "$@"; }

# 01/02 full replay of both profiles (auto-approve y), run in parallel
run --profile data/profile.json   --auto-approve y --workdir $W/owner --records-dir $R --run-id 01-owner-full > $W-01.txt 2>&1 &
run --profile data/profile_b.json --auto-approve y --workdir $W/b     --records-dir $R --run-id 02-profile_b-full > $W-02.txt 2>&1 &
wait

# 03 interactive reject of one act event (evt-02), then 04 the same notice replayed with the remembered history
printf 'n\n이번 달은 박람회 출품 안 함\n' | run --only evt-02 --workdir $W/reject --records-dir $R --run-id 03-reject
run --only evt-02 --keep-history --workdir $W/reject --records-dir $R --run-id 04-reject-replay

# 05 interactive approve (outbox written), keep the generated files next to the record
printf 'y\n' | run --only evt-03 --workdir $W/approve --records-dir $R --run-id 05-approve
mkdir -p $R/05-approve-files
cp -r $W/approve/outbox $R/05-approve-files/outbox_submissions
cp -r $W/approve/agent/out/evt-03 $R/05-approve-files/evt-03

# 06 correction event (evt-15) right after its original (evt-03) was approved
run --only evt-03 evt-15 --auto-approve y --workdir $W/corr --records-dir $R --run-id 06-correction
