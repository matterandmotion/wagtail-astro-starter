#!/bin/bash
# Repository hygiene, run by CI on pushes to main and dev and on pull requests
# (and runnable locally):
#   - no tracked symlinks (they have coupled checkouts to local volumes);
#   - no tracked env files: .env, .env.*, .dev.vars* (only *.example);
#   - no tracked file larger than 5 MB.
# .gitignore only stops untracked files; an explicit `git add` gets past it.
set -Eeuo pipefail

readonly MAX_BYTES=$((5 * 1024 * 1024))
problems=0

git rev-parse --verify --quiet HEAD >/dev/null || {
  printf 'no commit to check\n' >&2
  exit 1
}

report() {
  printf '::error file=%s::%s\n' "$1" "$2"
  problems=$((problems + 1))
}

while IFS= read -r -d '' entry; do
  meta=${entry%%$'\t'*}
  path=${entry#*$'\t'}
  read -r mode type _ size <<<"$meta"
  name=${path##*/}

  if [[ $mode == 120000 ]]; then
    report "$path" "tracked symlink; commit the real file or drop it"
  fi
  if [[ $name == .env || $name == .env.* || $name == .dev.vars* ]] && [[ $name != *.example ]]; then
    report "$path" "tracked env file; remove it with 'git rm --cached' and rotate any secrets it held"
  fi
  if [[ $type == blob && $size =~ ^[0-9]+$ ]] && ((size > MAX_BYTES)); then
    report "$path" "tracked file is $size bytes (limit 5 MB, $MAX_BYTES bytes)"
  fi
done < <(git ls-tree -r -z --long --full-tree HEAD)

if ((problems)); then
  printf '%d hygiene problem(s)\n' "$problems" >&2
  exit 1
fi
printf 'repository hygiene: ok\n'
