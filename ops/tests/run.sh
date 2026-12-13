#!/bin/bash
# Run every ops test (unprivileged, offline): bash ops/tests/run.sh
set -Eeuo pipefail

status=0
for test in "$(dirname -- "${BASH_SOURCE[0]}")"/test-*.sh; do
  printf '# %s\n' "${test##*/}"
  bash "$test" || status=1
done
exit "$status"
