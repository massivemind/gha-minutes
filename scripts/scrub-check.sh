#!/usr/bin/env bash
set -uo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
  echo "usage: $0 /path/to/denylist" >&2
  exit 2
fi

denylist=$1
work_dir=${TMPDIR:-/tmp}
hits_file=$(mktemp "$work_dir/gha-minutes-scrub-hits.XXXXXX") || exit 2
log_file=$(mktemp "$work_dir/gha-minutes-scrub-log.XXXXXX") || {
  rm -f "$hits_file"
  exit 2
}
trap 'rm -f "$hits_file" "$log_file"' EXIT

git log --format='%H %s%n%b' > "$log_file"
invalid=0

while IFS= read -r pattern || [[ -n "$pattern" ]]; do
  [[ -z "$pattern" ]] && continue

  while IFS= read -r -d '' tracked; do
    output=$(/usr/bin/grep -HnEi -- "$pattern" "$tracked" 2>&1)
    status=$?
    if [[ $status -eq 0 ]]; then
      printf 'tracked file: %s\n' "$output" >> "$hits_file"
    elif [[ $status -gt 1 ]]; then
      printf 'invalid denylist expression for tracked-file scan\n' >> "$hits_file"
      invalid=1
    fi
  done < <(git ls-files -z)

  output=$(/usr/bin/grep -nEi -- "$pattern" "$log_file" 2>&1)
  status=$?
  if [[ $status -eq 0 ]]; then
    printf 'commit message: %s\n' "$output" >> "$hits_file"
  elif [[ $status -gt 1 ]]; then
    printf 'invalid denylist expression for commit-message scan\n' >> "$hits_file"
    invalid=1
  fi
done < "$denylist"

if [[ -s "$hits_file" ]]; then
  echo "scrub check failed:" >&2
  cat "$hits_file" >&2
  exit 1
fi

if [[ $invalid -ne 0 ]]; then
  exit 1
fi

echo "scrub check passed"
