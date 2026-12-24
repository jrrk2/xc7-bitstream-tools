#!/bin/bash
# run_all.sh [design ...]: run.sh and check.py for each design in designs.json (all of them by default), one at a
# time, into $WORK/<design> (default: build/vivado-import-ci).  A design whose capture is under $CAPTURES is skipped,
# not failed, when $CAPTURES is unset or lacks it.  Exits 1 if any design failed.
set -u
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); ROOT=$(dirname "$HERE")
: "${WORK:=$ROOT/build/vivado-import-ci}"
names=("$@")
[ ${#names[@]} -gt 0 ] || mapfile -t names < <(python3 -c "
import json; print('\n'.join(k for k in json.load(open('$HERE/designs.json')) if not k.startswith('_')))")
failed=(); passed=(); skipped=()
for n in "${names[@]}"; do
  cap=$(python3 -c "import json; print(json.load(open('$HERE/designs.json'))['$n']['capture'])")
  case $cap in
    '$CAPTURES/'*) if [ -z "${CAPTURES:-}" ] || [ ! -d "$CAPTURES/${cap#\$CAPTURES/}" ]; then
                     echo "-- $n: skipped (capture not under \$CAPTURES)"; skipped+=("$n"); continue; fi
                   cap=$CAPTURES/${cap#\$CAPTURES/} ;;
    *) cap=$HERE/$cap ;;
  esac
  echo "==== $n"
  mkdir -p "$WORK/$n"; rm -f "$WORK/$n/result.json"
  "$HERE/run.sh" "$cap" "$WORK/$n" > "$WORK/$n/run.log" 2>&1 || true
  grep '^== \|^FAILED\|^ERROR' "$WORK/$n/run.log" | tail -4
  if [ -f "$WORK/$n/result.json" ] && python3 "$HERE/check.py" "$n" "$WORK/$n/result.json"; then passed+=("$n")
  else [ -f "$WORK/$n/result.json" ] || echo "FAIL $n: no result.json (see $WORK/$n/run.log)"; failed+=("$n"); fi
done
echo "passed: ${passed[*]:-none}"; echo "skipped: ${skipped[*]:-none}"; echo "failed: ${failed[*]:-none}"
[ ${#failed[@]} -eq 0 ]
