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
commits_file=$(mktemp "$work_dir/gha-minutes-scrub-commits.XXXXXX") || {
  rm -f "$hits_file" "$objects_file"
  exit 2
}
tree_file=$(mktemp "$work_dir/gha-minutes-scrub-tree.XXXXXX") || {
  rm -f "$hits_file" "$objects_file" "$commits_file"
  exit 2
}
trap 'rm -f "$hits_file" "$objects_file" "$commits_file" "$tree_file"' EXIT

invalid=0
rule_number=0
match_locale=C

while IFS= read -r candidate_locale; do
  case "$candidate_locale" in
    *[Uu][Tt][Ff]8*|*[Uu][Tt][Ff]-8*)
      if LC_ALL="$candidate_locale" grep -Eqi -- 'ä' <<< 'Ä' 2>/dev/null; then
        match_locale=$candidate_locale
        break
      fi
      ;;
  esac
done < <(locale -a 2>/dev/null)

record_file_lines() {
  local label=$1 pattern=$2 path=$3 rule=$4 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    LC_ALL="$match_locale" grep -nEai -- "$pattern" "$path" 2>/dev/null | cut -d: -f1
  )
}

record_text_lines() {
  local label=$1 pattern=$2 text=$3 rule=$4 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    LC_ALL="$match_locale" grep -nEai -- "$pattern" <<< "$text" 2>/dev/null | cut -d: -f1
  )
}

record_object_lines() {
  local label=$1 pattern=$2 object=$3 type=$4 rule=$5 line
  while IFS= read -r line; do
    printf '%s:%s (rule %s)\n' "$label" "$line" "$rule" >> "$hits_file"
  done < <(
    git cat-file "$type" "$object" |
      LC_ALL="$match_locale" grep -nEai -- "$pattern" 2>/dev/null |
      cut -d: -f1
  )
}

record_tree_lines() {
  local label=$1 pattern=$2 commit=$3 rule=$4 entry entry_number=0
  git ls-tree -rz --name-only "$commit" > "$tree_file" || exit 2
  while IFS= read -r -d '' entry; do
    entry_number=$((entry_number + 1))
    if LC_ALL="$match_locale" grep -aEiq -- "$pattern" <<< "$entry" 2>/dev/null; then
      printf '%s:%s (rule %s)\n' \
        "$label" "$entry_number" "$rule" >> "$hits_file"
    fi
  done < "$tree_file"
}

git rev-list --objects --all > "$objects_file" || exit 2
git rev-list --all > "$commits_file" || exit 2

while IFS= read -r pattern || [[ -n "$pattern" ]]; do
  [[ -z "$pattern" ]] && continue
  rule_number=$((rule_number + 1))

  LC_ALL="$match_locale" grep -Ei -- "$pattern" </dev/null >/dev/null 2>&1
  pattern_status=$?
  if [[ $pattern_status -gt 1 ]]; then
    printf 'invalid expression (rule %s)\n' "$rule_number" >> "$hits_file"
    invalid=1
    continue
  fi

  while IFS= read -r -d '' tracked; do
    if LC_ALL="$match_locale" grep -aEiq -- "$pattern" <<< "$tracked" 2>/dev/null; then
      tracked_label='tracked <name suppressed>'
    else
      printf -v tracked_label 'tracked %q' "$tracked"
    fi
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
        if [[ -n "$path" ]] &&
            LC_ALL="$match_locale" grep -aEiq -- "$pattern" <<< "$path" 2>/dev/null; then
          path_label='<name suppressed>'
        else
          printf -v path_label '%q' "${path:-unknown-path}"
        fi
        record_object_lines "history blob $object:$path_label" "$pattern" \
          "$object" "$type" "$rule_number"
        ;;
      commit|tag)
        record_object_lines "history $type $object" "$pattern" \
          "$object" "$type" "$rule_number"
        ;;
    esac
  done < "$objects_file"

  while IFS= read -r commit; do
    tree=$(git rev-parse "$commit^{tree}" 2>/dev/null) || exit 2
    record_tree_lines "history tree $tree" "$pattern" "$commit" "$rule_number"
  done < "$commits_file"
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
