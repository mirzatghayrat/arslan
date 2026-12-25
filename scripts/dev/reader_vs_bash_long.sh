#!/bin/bash
# The reader against the real /bin/bash, the long run by hand before a release: every short string in every place (about
# 20 minutes), then random texts, whole control structures, letters and odd words, with a new seed each time (about 12).
#   scripts/dev/reader_vs_bash_long.sh SCRATCH SEED [more arguments for reader_vs_bash.py: --skip REGEX, --reader FILE]
# SCRATCH is an existing folder outside the work tree; nothing in it is ever deleted. One process at a time.
set -u
dev=$(cd "$(dirname "$0")" && pwd -P) scratch=$1 seed=$2 worst=0
shift 2
one() { PROBE_SCRATCH="$scratch" "$dev/probe.sh" tests/server/reader_vs_bash.py "$scratch" "$@" || { worst=1; echo "FAILED: $1 seed $2"; }; }
one short 1 3000 --texts 546336 --lang none "$@"
for lang in none en_US.UTF-8 zh_CN.UTF-8; do
  one random "$seed" 90 --lang "$lang" "$@"
  one shapes "$seed" 90 --lang "$lang" "$@"
done
one letters "$seed" 90 "$@"
one words "$seed" 60 --lang none "$@"
exit $worst
