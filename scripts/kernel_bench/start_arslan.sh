#!/bin/bash
# Start an Arslan test instance for the bench: throwaway HOME and data under
# $BENCH_ROOT, inside the bench sandbox, model only via the metering proxy.
#   start_arslan.sh <name> <port> [native|legacy]
# BENCH_SANDBOX overrides the profile (e.g. one that also allows Arslan's
# browser its short socket dirs under /private/tmp/arslan-ab-*). BENCH_SANDBOX=none
# runs without sandbox-exec — the only way Arslan's browser can start (Chromium's
# own seatbelt cannot nest inside ours); pair it with BENCH_DECLINE_CARDS=1 for the
# driver, so nothing that needs a confirmation runs.
# BENCH_REPO starts another checkout (e.g. a release tag's worktree) with this script.
# ARSLAN_HANDS_APP passes through for T12 (Hands on the synthetic fixture app): the backend finds
# the running Hands helper by its account-wide folder, not by $HOME.
# ARSLAN_RUN_MAX_TOKENS passes through for E3's small token budget (runner.task_env).
# ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS passes through so K1's server-side clearing runs behind the
# Claude metering proxy (start_proxy.sh anthropic, :8901), which forwards to api.anthropic.com as is.
set -euo pipefail
NAME=$1; PORT=$2; PROTOCOL=${3:-native}
ROOT=${BENCH_ROOT:-/tmp/arslan-kernel-bench}
REPO=${BENCH_REPO:-$(cd "$(dirname "$0")/../.." && pwd)}
mkdir -p "$ROOT/home/$NAME" "$ROOT/data/$NAME" "$ROOT/tmp"
cd "$REPO"
exec env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin HOME="$ROOT/home/$NAME" TMPDIR="$ROOT/tmp" \
  ARSLAN_DATA_DIR="$ROOT/data/$NAME" ARSLAN_SECRET_KEY=bench-only-not-a-real-secret ARSLAN_API_TOKEN= \
  ARSLAN_TOOL_PROTOCOL="$PROTOCOL" ${ARSLAN_HANDS_APP:+ARSLAN_HANDS_APP="$ARSLAN_HANDS_APP"} \
  ${ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS:+ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS="$ARSLAN_ANTHROPIC_FIRST_PARTY_HOSTS"} \
  ${ARSLAN_ENDPOINT_STANDS_FOR:+ARSLAN_ENDPOINT_STANDS_FOR="$ARSLAN_ENDPOINT_STANDS_FOR"} \
  ${ARSLAN_RUN_MAX_TOKENS:+ARSLAN_RUN_MAX_TOKENS="$ARSLAN_RUN_MAX_TOKENS"} \
  $( [ "${BENCH_SANDBOX:-}" = none ] || echo sandbox-exec -f "${BENCH_SANDBOX:-$ROOT/sandbox.sb}" ) \
  .venv/bin/uvicorn server.main:app --host 127.0.0.1 --port "$PORT"
