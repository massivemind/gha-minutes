#!/usr/bin/env bash
set -uo pipefail

if [[ $# -ne 1 || ! -f "$1" ]]; then
  echo "usage: $0 /path/to/denylist" >&2
  exit 2
fi

denylist=$1
work_dir=${TMPDIR:-/tmp}
hits_file=$(mktemp "$work_dir/gha-minutes-scrub-hits.XXXXXX") || exit 2
objects_file=$(mktemp "$work_dir/gha-minutes-scrub-objects.XXXXXX") || {
  rm -f "$hits_file"
  exit 2
}
trap 'rm -f "$hits_file" "$objects_file"' EXIT

invalid=0
rule_number=0

record_file_lines() {
  local label=$1 pattern=$2 path=$3 rule=$4 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    LC_ALL=C awk -v pattern="$pattern" '
      BEGIN { IGNORECASE = 1 }
      $0 ~ pattern { print FNR }
    ' < "$path" 2>/dev/null
  )
}

record_text_lines() {
  local label=$1 pattern=$2 text=$3 rule=$4 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    LC_ALL=C awk -v pattern="$pattern" '
      BEGIN { IGNORECASE = 1 }
      $0 ~ pattern { print FNR }
    ' <<< "$text" 2>/dev/null
  )
}

record_object_lines() {
  local label=$1 pattern=$2 object=$3 type=$4 rule=$5 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    git cat-file "$type" "$object" |
      LC_ALL=C awk -v pattern="$pattern" '
        BEGIN { IGNORECASE = 1 }
        $0 ~ pattern { print FNR }
      ' 2>/dev/null
  )
}

git rev-list --objects --all > "$objects_file" || exit 2

while IFS= read -r pattern || [[ -n "$pattern" ]]; do
  [[ -z "$pattern" ]] && continue
  rule_number=$((rule_number + 1))

  if ! LC_ALL=C awk -v pattern="$pattern" 'BEGIN { IGNORECASE = 1; "probe" ~ pattern }' \
      </dev/null >/dev/null 2>&1; then
    printf 'invalid expression (rule %s)\n' "$rule_number" >> "$hits_file"
    invalid=1
    continue
  fi

  while IFS= read -r -d '' tracked; do
    printf -v tracked_label 'tracked %q' "$tracked"
    if [[ -L "$tracked" ]]; then
      link_target=$(readlink -- "$tracked") || exit 2
      record_text_lines "$tracked_label" "$pattern" "$link_target" "$rule_number"
    elif [[ -f "$tracked" ]]; then
      record_file_lines "$tracked_label" "$pattern" "$tracked" "$rule_number"
    fi
  done < <(git ls-files -z)

  while IFS= read -r object_line; do
    object=${object_line%% *}
    path=''
    [[ "$object_line" == *' '* ]] && path=${object_line#* }
    type=$(git cat-file -t "$object" 2>/dev/null) || exit 2
    case "$type" in
      blob)
        printf -v path_label '%q' "${path:-unknown-path}"
        record_object_lines "history blob $object:$path_label" "$pattern" \
          "$object" "$type" "$rule_number"
        ;;
      commit|tag)
        record_object_lines "history $type $object" "$pattern" \
          "$object" "$type" "$rule_number"
        ;;
    esac
  done < "$objects_file"
done < "$denylist"

if [[ -s "$hits_file" ]]; then
  echo "scrub check failed (matched values suppressed):" >&2
  cat "$hits_file" >&2
  exit 1
fi

if [[ $invalid -ne 0 ]]; then
  exit 1
fi

echo "scrub check passed"
