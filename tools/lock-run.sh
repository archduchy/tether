#!/bin/sh
# Everything that needs the shared window lock, one part per call, each part under the lock by itself:
#   sh staging/tools/lock-run.sh phone|touch|taste|early|page|self|window|checks|pics|compare
cd "$(dirname "$0")/.." || exit 1
PY="C:/Users/you/AppData/Local/Programs/Python/Python310/python.exe"
SHOTS="${SHOTS:-D:/claude/PhoneRemote/docs/shots-look-2026-12-24}"   # SHOTS=<folder> for other pictures
# waits up to an hour for the lock and always gives it back
# HAVE_LOCK=1: the caller holds it already, for several parts in one turn
hold() { who=$1; shift; if [ -n "$HAVE_LOCK" ]; then "$@"; return; fi; sh "D:/claude/claude app/work/shell/with-lock.sh" --free --beside --min 5 "Tether: $who [silent]" "$@"; }
# Parts may overlap (--free): each has temporary folders, a window name and ports of its own
case "$1" in window) export TETHER_TEST_PORT=8930 ;; checks) export TETHER_TEST_PORT=9300 ;; esac
case "$1" in
  phone)  hold tether-phone timeout 300 node tools/shoot-phone.mjs "$SHOTS" ;;
  touch)  hold tether-touch timeout 540 node tools/touch-check.mjs $2 ;;
  taste)  hold tether-taste timeout 200 node tools/taste-check.mjs "$SHOTS" ;;
  early)  hold tether-early timeout 300 "$PY" -B Tether.pyw --selftest-early ;;
  page)   hold tether-page timeout 400 node --test tests/tether-page.test.mjs ;;
  self)   hold tether-selftest timeout 300 "$PY" -B Tether.pyw --selftest ;;
  window) hold tether-window timeout 200 "$PY" -B tests/test_tether.py window ;;
  checks) hold tether-checks timeout 1500 "$PY" -B tests/window_check.py ;;
  pics)   mkdir -p "$SHOTS-pc"; rm -f "$SHOTS-pc"/*.png; TETHER_SHOTS="$SHOTS-pc" hold tether-pics timeout 400 node --test tests/tether-page.test.mjs ;;
  compare) hold tether-compare timeout 200 node "D:/claude/claude app/kit/check/compare.mjs" "$SHOTS-pc/page-dark.html" "$SHOTS-pc/page-light.html" ;; # after pics
  *) echo "phone|touch|taste|early|page|self|window|checks|pics|compare"; exit 2 ;;
esac
