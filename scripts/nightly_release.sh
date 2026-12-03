#!/usr/bin/env bash
# Nightly release: move what's on the preview app (branch render-preview) to the live app
# (branch production), only if every test passes apart from the known, already-failing ones.
# Never force-pushes. Exit codes: 0 released or nothing new, 1 blocked (nothing changed live).
set -uo pipefail
cd "$(dirname "$0")/.."

git fetch -q origin render-preview production || { echo "BLOCKED: could not reach GitHub"; exit 1; }
PREVIEW=$(git rev-parse origin/render-preview)
LIVE=$(git rev-parse origin/production)

if [ "$PREVIEW" = "$LIVE" ]; then
  echo "NOTHING NEW: live already matches preview ($LIVE)"; exit 0
fi
if ! git merge-base --is-ancestor "$LIVE" "$PREVIEW"; then
  echo "BLOCKED: live has changes that preview doesn't. Someone needs to look before releasing."; exit 1
fi

git checkout -q --detach "$PREVIEW" || { echo "BLOCKED: could not check out preview"; exit 1; }
CHANGES=$(git log --oneline "$LIVE..$PREVIEW")

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt || { echo "BLOCKED: could not install"; exit 1; }
else
  .venv/bin/pip install -q -r requirements.txt || { echo "BLOCKED: could not install"; exit 1; }
fi

LOG=$(mktemp)
DJANGO_SETTINGS_MODULE=config.settings.test timeout 6000 .venv/bin/python manage.py test --parallel 1 >"$LOG" 2>&1
grep -E "^Ran " "$LOG" || { echo "BLOCKED: tests did not finish"; tail -20 "$LOG"; exit 1; }
# Failing tests as dotted names, e.g. apps.crm.test_x.Case.test_y
FAILED=$(grep -E "^(FAIL|ERROR): " "$LOG" | sed -nE 's/^(FAIL|ERROR): [^ ]+ \(([^) ]+)\).*/\2/p' | sort -u)

NEW=""
if [ -n "$FAILED" ]; then
  # Re-run just those tests on the version that is live now. Only a test that really
  # runs there and fails there too counts as an old failure. A test that passes on
  # live, or doesn't exist on live yet (brand new on preview), blocks the release.
  git checkout -q --detach "$LIVE"
  for t in $FAILED; do
    OUT=$(DJANGO_SETTINGS_MODULE=config.settings.test timeout 900 .venv/bin/python manage.py test "$t" --parallel 1 2>&1)
    MISSING=$(echo "$OUT" | grep -cE "Failed to import test module|No module named 'apps|has no attribute 'test")
    if ! echo "$OUT" | grep -qE "^Ran [1-9]" || ! echo "$OUT" | grep -qE "^FAILED" || [ "$MISSING" -gt 0 ]; then
      NEW="$NEW$t"$'\n'
    fi
  done
  git checkout -q --detach "$PREVIEW"
fi
if [ -n "$NEW" ]; then
  echo "BLOCKED: tests fail on preview that pass on the live version (or are new on preview). Live app left as it was:"; printf "%s" "$NEW"; exit 1
fi
echo "Tests OK (already-failing tests ignored: $(echo "$FAILED" | sed '/^$/d' | wc -l))"

git push -q origin "$PREVIEW:production" || { echo "BLOCKED: push to live failed"; exit 1; }
echo "RELEASED $PREVIEW to live. Changes:"; echo "$CHANGES"
