#!/bin/bash
# Start a metering proxy. Only this process ever holds the real key; caps are priced at peak rates.
#   start_proxy.sh              DeepSeek on :8900
#   start_proxy.sh anthropic    Claude models on :8901
#   start_proxy.sh --check-key [anthropic]   say where the key would come from (never prints it), then exit
# The key comes from the login Keychain (service arslan-bench-deepseek / arslan-bench-anthropic, account $USER),
# else from ARSLAN_SPIKE_DEEPSEEK_KEY / ARSLAN_SPIKE_ANTHROPIC_KEY as an interactive zsh sets it. Never echo it.
# Both log to the same usage.jsonl; each has its own caps (BENCH_CAP_USD, BENCH_RUN_CAP_USD).
# BENCH_PORT moves either one (the default port may be taken by another round's proxy).
set -euo pipefail
CHECK=0
if [ "${1:-}" = "--check-key" ]; then CHECK=1; shift; fi
ROOT=${BENCH_ROOT:-/tmp/arslan-kernel-bench}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$ROOT"
if [ "${1:-deepseek}" = "anthropic" ]; then
  KEYVAR=ARSLAN_SPIKE_ANTHROPIC_KEY SERVICE=arslan-bench-anthropic PORT=${BENCH_PORT:-8901} UPSTREAM=https://api.anthropic.com CAP=${BENCH_CAP_USD:-10} RUN_CAP=${BENCH_RUN_CAP_USD:-1}
else
  KEYVAR=ARSLAN_SPIKE_DEEPSEEK_KEY SERVICE=arslan-bench-deepseek PORT=${BENCH_PORT:-8900} UPSTREAM=https://api.deepseek.com CAP=${BENCH_CAP_USD:-5} RUN_CAP=${BENCH_RUN_CAP_USD:-0.45}
fi
# An interactive zsh may print things first (Terminal's "Restored session: …" line, a profile's own
# echo); 2026-10-11 that line became part of the key and every request failed with an illegal header.
# So the key is marked, only the marked line is taken, and a key with whitespace in it is refused.
FROM="Keychain service $SERVICE"
KEY=$(security find-generic-password -a "$USER" -s "$SERVICE" -w 2>/dev/null || true)
if [ -z "$KEY" ]; then
  FROM="\$$KEYVAR"
  KEY=$(KEYVAR="$KEYVAR" zsh -i -c 'printf "\n__ARSLAN_KEY__%s\n" "${(P)KEYVAR}"' 2>/dev/null </dev/null \
    | sed -n 's/^__ARSLAN_KEY__//p' | tail -n 1)
fi
[ -n "$KEY" ] || { echo "no bench key: Keychain service $SERVICE (account $USER) is missing and $KEYVAR is not set"; exit 1; }
case "$KEY" in
  *[[:space:]]*) echo "$KEYVAR has spaces or line breaks in it; fix it in your shell profile"; exit 1 ;;
esac
if [ "$CHECK" = 1 ]; then echo "key found: $FROM"; exit 0; fi
cd "$REPO"
exec env BENCH_REAL_KEY="$KEY" BENCH_UPSTREAM="$UPSTREAM" BENCH_CAP_USD="$CAP" BENCH_RUN_CAP_USD="$RUN_CAP" \
  BENCH_LOG="$ROOT/usage.jsonl" .venv/bin/uvicorn scripts.kernel_bench.meter:app --host 127.0.0.1 --port "$PORT" --log-level warning
