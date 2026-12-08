#!/bin/sh
# Scan text for sensitive data. Used by the pre-commit hook (staged changes) and CI (whole tree).
# Usage: scripts/check-sensitive.sh staged|all
# Extra patterns (company domains, internal names...) go in .sensitive-patterns (git-ignored, one
# extended regex per line) so they are never published.
mode=${1:-staged}
if [ "$mode" = "staged" ]; then
  files=$(git diff --cached --name-only --diff-filter=ACMR)
  show() { git show ":$1" 2>/dev/null; }
else
  files=$(git ls-files)
  show() { cat "$1"; }
fi
generic='-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}|(password|passwd|secret|api[_-]?key|token)[[:space:]]*[:=][[:space:]]*["'"'"']?[A-Za-z0-9/+_.-]{8,}|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
allowed='users\.noreply\.github\.com|noreply@(github|anthropic)\.com|@example\.(com|org)|@v[0-9]+$'
fail=0
while IFS= read -r f; do
  case "$f" in ''|scripts/check-sensitive.sh|.sensitive-patterns) continue;; esac
  hits=$(show "$f" | grep -anEio -e "$generic" | grep -Evi "$allowed" | cut -d: -f1 | uniq)
  extra=
  if [ -f .sensitive-patterns ]; then
    extra=$(show "$f" | grep -anEif .sensitive-patterns | cut -d: -f1)
  fi
  if [ -n "$hits$extra" ]; then
    printf 'Possible sensitive data at the following locations in %s:\n' "$f"
    [ -z "$hits" ] || printf '  generic pattern, line %s\n' $hits
    [ -z "$extra" ] || printf '  local pattern, line %s\n' $extra
    fail=1
  fi
done <<EOF
$files
EOF
[ $fail -eq 1 ] && echo "Remove it, or ask in the PR if it is a false positive. See CONTRIBUTING.md." 
exit $fail
