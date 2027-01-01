#!/bin/sh
# Runs every test file, a few side by side, and prints one line for each; the output of a failed one follows its line.
#   docker run --rm -v "$PWD/tests:/tests:ro" <image> sh /tests/run_all.sh     the server's tests (test_*.py), in the image
#   sh tests/run_all.sh pages                                                  the pages' scripts (*.test.mjs), needs node 22.15+ and requirements.txt
# New files are picked up by their name.
cd "$(dirname "$0")" || exit 2
unset PRINTS_ROOT PRINTS_DATA PRINTS_CACHE PRINTS_PORT      # the image's own folders; each test makes its own
if [ "${1:-}" = pages ]; then run=node; set -- *.test.mjs
else run=python3; set -- test_*.py; export PYTHONPATH=../app; fi
[ -e "$1" ] || { echo "no tests found"; exit 2; }
LOGS=$(mktemp -d); export LOGS run
printf '%s\n' "$@" | xargs -P 4 -I{} sh -c '
  if $run "$1" > "$LOGS/$1" 2>&1; then echo "ok      $1"
  else touch "$LOGS/failed"; printf "FAILED  %s\n%s\n" "$1" "$(tail -n 60 "$LOGS/$1")"; fi' _ {}
code=0; [ -e "$LOGS/failed" ] && code=1
rm -rf "$LOGS"
echo "$# test files, exit $code"
exit $code
