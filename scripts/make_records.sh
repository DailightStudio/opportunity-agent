#!/usr/bin/env bash
# Regenerates the committed execution records with the live model (needs OPENROUTER_API_KEY in env or .env).
# Interactive answers are piped into the runner's stdin, so the run is reproducible without a terminal.
# Everything is built in a temp dir; records/ is only touched at the very end, and only the files this script creates.
# Steps 03/05/06 assert the outcome they exist to show (the model sometimes ends an act without submitting) and retry TRIES times.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONUTF8=1
PY="${PY:-python}"; TRIES="${TRIES:-3}"
R=records; W=.scratch/rec; T=$W/out
rm -rf "$W"; mkdir -p "$W" "$T"
run() { "$PY" -m oppagent.runner "$@"; }
# "evt-02:act_rejected evt-03:act_submitted" for the records file, in file order; a record with an `error` key prints as evt-NN:error
finals() { "$PY" -c "import json,sys; print(' '.join(r['event_id']+':'+('error' if 'error' in r else r['final_action']+(':cite' if 'cite_problems' in r else '')) for r in map(json.loads, open(sys.argv[1], encoding='utf-8'))))" "$1"; }
# step <run-id> <expected finals> <stdin text> <runner args...>: runs until the expectation holds, else fails the whole script
step() {
  local id=$1 want=$2 input=$3 got i; shift 3
  for i in $(seq 1 "$TRIES"); do
    rm -f "$T/$id.jsonl"
    printf '%s' "$input" | run "$@" --records-dir "$T" --run-id "$id" > "$W/$id.txt" 2>&1 || true
    got=$(finals "$T/$id.jsonl" 2>/dev/null || true)
    [ "$got" = "$want" ] && return 0
    echo "step $id attempt $i/$TRIES: got [$got], want [$want]" >&2
  done
  echo "step $id failed; records/ left untouched" >&2; return 1
}

# 01/02 full replay of both profiles (auto-approve y), run in parallel; wait per PID so a failure is not swallowed.
# The runner exits non-zero when an event errors (e.g. the model loops on a tool), and an act that ends without submit_registration
# (act_no_submit) or ends with a surviving citation violation (cite_problems) is not accepted either; that attempt is discarded and the run repeated.
full() {
  local id=$1 prof=$2 dir=$3 i
  for i in $(seq 1 "$TRIES"); do
    rm -f "$T/$id.jsonl"
    if run --profile "$prof" --auto-approve y --workdir "$dir" --records-dir "$T" --run-id "$id" > "$W/$id.txt" 2>&1        && ! grep -qE '"final_action": "act_no_submit"|"cite_problems"' "$T/$id.jsonl"; then return 0; fi
    echo "full $id attempt $i/$TRIES failed (runner error, an act ended without submitting, or a citation violation survived)" >&2
  done
  return 1
}
full 01-owner-full data/profile.json $W/owner & p1=$!
full 02-profile_b-full data/profile_b.json $W/b & p2=$!
rc=0; wait $p1 || rc=1; wait $p2 || rc=1
[ $rc = 0 ] || { echo "01/02 failed (see $W/01-owner-full.txt, $W/02-profile_b-full.txt); records/ left untouched" >&2; exit 1; }

# 03 interactive reject of one act event (evt-02), then 04 the same notice replayed with the remembered history
step 03-reject "evt-02:act_rejected" $'n\n이번 달은 박람회 출품 안 함\n' --only evt-02 --workdir $W/reject
step 04-reject-replay "evt-02:silent" "" --only evt-02 --keep-history --workdir $W/reject

# 05 interactive approve (outbox written), keep the generated files next to the record
step 05-approve "evt-03:act_submitted" $'y\n' --only evt-03 --workdir $W/approve
mkdir -p $T/05-approve-files
cp -r $W/approve/outbox $T/05-approve-files/outbox_submissions
cp -r $W/approve/agent/out/evt-03 $T/05-approve-files/evt-03

# 06 correction event (evt-15) right after its original (evt-03) was approved
step 06-correction "evt-03:act_submitted evt-15:act_submitted" "" --only evt-03 evt-15 --auto-approve y --workdir $W/corr

# SHA256SUMS is built here, inside the temp dir, from an explicit list (never a glob: records/ may hold *.local.jsonl) and a null-safe find
IDS=(01-owner-full 02-profile_b-full 03-reject 04-reject-replay 05-approve 06-correction)
(cd "$T" && { printf '%s\0' "${IDS[@]/%/.jsonl}"; find 05-approve-files -type f -print0; } | LC_ALL=C sort -z | LC_ALL=C xargs -0 sha256sum -b > SHA256SUMS && sha256sum -c --quiet SHA256SUMS)

# the committed draft/checklist must pass the same citation check the runner applies at submit time (python -m oppagent.cite)
"$PY" -m oppagent.cite "$T" || { echo "citation violations in 05 files; records/ left untouched" >&2; exit 1; }

# swap into place only now that everything verified: touch only what this script creates, keep anything else in records/ (e.g. *.local.jsonl)
mkdir -p "$R"
if [ -d "$R/05-approve-files" ]; then rm -rf "$W/old-files"; mv "$R/05-approve-files" "$W/old-files"; fi
mv "$T/05-approve-files" "$R/"
for id in "${IDS[@]}"; do mv -f "$T/$id.jsonl" "$R/"; done
mv -f "$T/SHA256SUMS" "$R/"
echo "records written; verify with: cd $R && sha256sum -c SHA256SUMS"
