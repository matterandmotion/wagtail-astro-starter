# shellcheck shell=bash disable=SC2034  # OPS is used by the sourcing tests
# Tiny assertion helpers for the ops tests. Sourced by test-*.sh.
set -Eeuo pipefail

OPS=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
readonly OPS
failures=0

pass() {
  printf 'ok    %s\n' "$1"
}

fail() {
  printf 'FAIL  %s\n' "$1"
  failures=$((failures + 1))
}

indent() {
  sed 's/^/        /'
}

# expect_ok NAME COMMAND...
expect_ok() {
  local name=$1 out
  shift
  if out=$("$@" 2>&1); then
    pass "$name"
  else
    fail "$name"
    printf '%s\n' "$out" | indent
  fi
}

# expect_fail NAME TEXT COMMAND...: COMMAND fails and its output contains TEXT.
expect_fail() {
  local name=$1 text=$2 out
  shift 2
  if out=$("$@" 2>&1); then
    fail "$name (unexpectedly succeeded)"
  elif [[ $out == *"$text"* ]]; then
    pass "$name"
  else
    fail "$name (expected \"$text\")"
    printf '%s\n' "$out" | indent
  fi
}

# expect_output NAME TEXT COMMAND...: COMMAND succeeds and prints TEXT.
expect_output() {
  local name=$1 text=$2 out
  shift 2
  if ! out=$("$@" 2>&1); then
    fail "$name (failed)"
    printf '%s\n' "$out" | indent
  elif [[ $out == *"$text"* ]]; then
    pass "$name"
  else
    fail "$name (expected \"$text\")"
    printf '%s\n' "$out" | indent
  fi
}

# expect_eq NAME EXPECTED ACTUAL
expect_eq() {
  if [[ $2 == "$3" ]]; then
    pass "$1"
  else
    fail "$1 (expected \"$2\", got \"$3\")"
  fi
}

finish() {
  if ((failures)); then
    printf '%d failure(s)\n' "$failures"
    exit 1
  fi
}
