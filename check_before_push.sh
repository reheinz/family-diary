#!/bin/sh
# Run before every `git commit` / `git push`, from the repository root:
#   git add -A && sh check_before_push.sh
# It inspects what is staged for commit and stops if anything private would be published.
# Put your own words to block (family names, domain, NAS paths, ...) one per line in .publish-blocklist
# (that file is git-ignored, so the words themselves are never published).

fail=0
staged=$(git diff --cached --name-only --diff-filter=ACMR)
[ -z "$staged" ] && { echo "Nothing staged. Run: git add -A"; exit 1; }

echo "== Files to be committed =="
echo "$staged"
echo

# 1) Files that must never be committed
bad_files=$(echo "$staged" | grep -E '(^|/)data/|\.db($|-)|\.sqlite|\.bak|(^|/)\.session_secret$|google_sa.*\.json$|(^|/)\.env$|\.env$|__pycache__|\.pyc$|@eaDir|_report.*\.txt$' | grep -v '\.env\.example$')
if [ -n "$bad_files" ]; then
  echo "!! Private/runtime files are staged:"
  echo "$bad_files"
  fail=1
fi

# 2) Secret-looking content
for f in $staged; do
  [ -f "$f" ] || continue
  [ "$f" = "check_before_push.sh" ] && continue
  if grep -nIE 'BEGIN [A-Z ]*PRIVATE KEY|enc:v1:[A-Za-z0-9_-]{20,}|FD_DATA_KEY=[A-Za-z0-9+/=]{16,}|SESSION_SECRET=[^ "]{16,}|"private_key_id"' "$f" >/dev/null 2>&1; then
    echo "!! Secret-looking content in $f:"
    grep -nIE 'BEGIN [A-Z ]*PRIVATE KEY|enc:v1:[A-Za-z0-9_-]{20,}|FD_DATA_KEY=[A-Za-z0-9+/=]{16,}|SESSION_SECRET=[^ "]{16,}|"private_key_id"' "$f" | cut -c1-120
    fail=1
  fi
done

# 3) Your own blocklist (names, domain, paths, ...)
if [ -f .publish-blocklist ]; then
  while IFS= read -r word; do
    [ -z "$word" ] && continue
    case "$word" in \#*) continue ;; esac
    hits=$(echo "$staged" | while read -r f; do [ -f "$f" ] && [ "$f" != "check_before_push.sh" ] && grep -nIF -- "$word" "$f" /dev/null; done)
    if [ -n "$hits" ]; then
      echo "!! Blocked word found: $word"
      echo "$hits" | cut -c1-120
      fail=1
    fi
  done < .publish-blocklist
else
  echo "(tip) Create .publish-blocklist with your family names, domain and NAS paths, one per line."
fi

echo
if [ "$fail" -ne 0 ]; then
  echo "STOP: fix the items above (git reset <file> to unstage), then run this again."
  exit 1
fi
echo "OK: nothing private found in the staged files."
