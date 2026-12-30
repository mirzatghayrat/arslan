"""Kernel bench metering proxy: forwards /c/<candidate>/<path> to BENCH_UPSTREAM/<path>.

Two instances for a round with Claude models: the default one on :8900 forwards to
api.deepseek.com; a second on :8901 with BENCH_UPSTREAM=https://api.anthropic.com (and the
Anthropic key) serves Claude Code and Arslan-on-Claude. `start_proxy.sh anthropic` starts it.

- Holds the only real key (BENCH_REAL_KEY); candidates send a dummy key, which is replaced.
- Counts usage from OpenAI-style and Anthropic-style responses, streamed or not.
- Hard caps, the bench's only dollar limits (Arslan has none): refuses new requests once the conservative (peak-price)
  total reaches BENCH_CAP_USD, or one run's label reaches BENCH_RUN_CAP_USD. Spend is added after each response, so a
  run stops between two requests of a turn; it can go over by the responses then in flight.
- Logs one JSON line per request to usage.jsonl (no key, no prompt text), with the tool names the request offered
  and its sampling, output and thinking settings (`req`, H0: what the instance actually sent), the kind of note when
  the request is Arslan sending an answer back (`sent_back`), the name of a known system text (`known_prompt`) and how
  many pictures it carried (`pictures`).
- A 401 from the upstream prints one clear line to stderr: the bench key was rejected (expired or revoked?), so a
  calibration run doesn't fail silently. The key itself is never printed.
- Hands L3 (scripts/hands_l3): for a candidate whose name ends in "-nobatch", desktop_batch is taken
  out of the tools offered, so a run can be compared with and without batches.
"""

import hashlib
import json
import os
import re
import sys
import time
import asyncio
import httpx
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse, Response
from starlette.routing import Route

UPSTREAM = os.environ.get("BENCH_UPSTREAM", "https://api.deepseek.com")
ANTHROPIC = "api.anthropic.com" in UPSTREAM
KEY = os.environ.get("BENCH_REAL_KEY", "")
CAP = float(os.environ.get("BENCH_CAP_USD", "5"))
CAND_CAP = float(os.environ.get("BENCH_RUN_CAP_USD", "1"))
LOG = os.environ.get("BENCH_LOG", "usage.jsonl")
# $/1M tokens as (cache read, uncached input, output). DeepSeek: PEAK (conservative);
# off-peak is exactly half.
# Claude: first-party list prices from the claude-api skill's model table (cached 2026-10-06; cache
# reads as that table lists them: Fable 5.1 $0.25, Opus 5.5 and Sonnet 5.5 $0.20),
# entered 2026-10-18 — check the live pricing page before a paid round. Claude Haiku 5.5 is
# priced up to 100K-token prompts. Cache writes cost more than plain input: see WRITE_UPLIFT.
PRICE = {
    "deepseek-v4-pro": (0.044, 1.32, 3.96),
    "deepseek-flash": (0.006, 0.30, 1.20),
    "deepseek-v4-flash": (0.006, 0.30, 1.20),
    "claude-fable-5-1": (0.25, 10.00, 50.00),
    "claude-opus-5-5": (0.20, 4.00, 20.00),
    "claude-opus-5": (0.50, 5.00, 25.00),
    "claude-sonnet-5-6": (0.10, 2.00, 10.00),      # entered 2026-12-30 from the same table (cached 2026-12-10)
    "claude-sonnet-5-5": (0.20, 2.00, 10.00),
    "claude-sonnet-5": (0.20, 2.00, 10.00),
    "claude-haiku-5-5": (0.01, 0.10, 0.50),
}
# Anthropic bills a 5-minute cache write at ~1.25x input and a 1-hour write at ~2x. Writes are
# already counted as uncached input ("miss"); this adds the difference, at the 1-hour rate
# (conservative, like the rest of the caps).
WRITE_UPLIFT = 1.0
DEFAULT_PRICE = PRICE["deepseek-v4-pro"]
# A Claude model missing from the table is priced as the dearest one, so caps stay conservative.
CLAUDE_DEFAULT_PRICE = PRICE["claude-fable-5-1"]
spent = {"total": 0.0}
per_cand = {}
lock = asyncio.Lock()


WITHHELD = {"-nobatch": "desktop_batch"}


def withhold_tools(cand, j):
    """The request body with the tools this candidate must not be offered taken out; True if any were."""
    names = {tool for suffix, tool in WITHHELD.items() if cand.endswith(suffix)}
    tools = j.get("tools")
    if not names or not isinstance(tools, list):
        return False
    kept = [t for t in tools if not (isinstance(t, dict)
                                     and ((t.get("function") or {}).get("name") in names or t.get("name") in names))]
    if len(kept) == len(tools):
        return False
    j["tools"] = kept
    return True


#: H0 (harness plan §4.2): the request settings the meter records as sent, when the request carries them.
SENT_SETTINGS = ("temperature", "top_p", "max_tokens", "max_completion_tokens", "thinking", "reasoning_effort")


def request_settings(j):
    """What one request offered the model and how it asked: the tool names (after withhold_tools) and the sampling,
    output and thinking settings it carried (Anthropic's effort sits in output_config). No prompt text."""
    out = {"tools": [str((t.get("function") or {}).get("name") or t.get("name")) for t in j.get("tools") or []
                     if isinstance(t, dict)]}
    out.update({k: j[k] for k in SENT_SETTINGS if k in j})
    effort = (j.get("output_config") or {}).get("effort") if isinstance(j.get("output_config"), dict) else None
    if effort is not None:
        out["effort"] = effort
    if note := sent_back(j):
        out["sent_back"] = note
    if name := known_prompt(j):
        out["prompt"] = name
    if count := pictures(j.get("messages")):
        out["images"] = count
    return out


def pictures(part):
    """How many pictures a request's messages carry as pictures, in either protocol, in a tool's result too."""
    if isinstance(part, list):
        return sum(map(pictures, part))
    if not isinstance(part, dict):
        return 0
    return 1 if part.get("type") in ("image", "image_url") else pictures(part.get("content"))


#: How the host's own message begins when it sends an answer back to the model (server/orchestrator/turn_answer.py and
#: capability_truth.py; tests/test_kernel_bench_prompt.py reads them there), by what was wrong with the answer.
SENT_BACK = {"claim": "The proposed answer lacks a successful ", "call_as_text": "The proposed answer was tool-call text",
             "promise": "The proposed answer only promises future action.",
             "denied": "Your answer says you cannot ",
             "cut": "Host note: your last reply was cut off by the output limit",
             "empty": "Host note: your last reply came back empty."}


def _text(content):
    """A message's text: itself, or its text parts joined."""
    if isinstance(content, list):
        return "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return content if isinstance(content, str) else ""


def sent_back(j):
    """Which kind of note this request ends with, when it is the host sending an answer back; else None."""
    last = (j.get("messages") or [None])[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return None
    text = _text(last.get("content")).lstrip()
    return next((kind for kind, begins in SENT_BACK.items() if text.startswith(begins)), None)


def known_prompt(j):
    """The name of the system text this request begins with, of those in known-prompts.json beside the log ({name:
    {"chars", "sha256"}}, written by prompt_compare), so a run shows which text it was sent. No text is kept."""
    try:
        with open(os.path.join(os.path.dirname(LOG), "known-prompts.json")) as f:
            known = json.load(f)
    except (OSError, ValueError):
        return None
    first = (j.get("messages") or [None])[0]
    text = _text(j.get("system")) or (_text(first.get("content")) if isinstance(first, dict)
                                      and first.get("role") == "system" else "")
    return next((name for name, k in known.items() if len(text) >= k["chars"]
                 and hashlib.sha256(text[:k["chars"]].encode()).hexdigest() == k["sha256"]), None)


def cost(model, hit, miss, out, write=0):
    h, m, o = PRICE.get(model, CLAUDE_DEFAULT_PRICE if str(model).startswith("claude-") else DEFAULT_PRICE)
    return (hit * h + miss * m + write * m * WRITE_UPLIFT + out * o) / 1e6


def auth_headers(incoming: dict, key: str, anthropic: bool) -> dict:
    """The upstream's credentials in place of the candidate's dummy key. Anthropic takes only
    x-api-key: a Bearer header there means an OAuth token, not an API key."""
    headers = dict(incoming)
    # Uncompressed answers: a streamed body is passed through as raw bytes with its
    # content-encoding header dropped, so a gzip stream reached the candidate undecodable
    # (Hermes: "'utf-8' codec can't decode byte 0x8b").
    headers["accept-encoding"] = "identity"
    if not anthropic:
        headers["authorization"] = f"Bearer {key}"
    headers["x-api-key"] = key
    return headers


def wants_usage_option(stream: bool, j: dict, path: str, anthropic: bool) -> bool:
    """OpenAI-style streams report usage only when asked (stream_options); the Anthropic API
    always reports it and rejects the unknown field."""
    return stream and "messages" in j and "/anthropic" not in path and not anthropic


def merge_usage(acc, u):
    if not isinstance(u, dict):
        return
    # OpenAI / DeepSeek
    if "prompt_tokens" in u:
        hit = u.get("prompt_cache_hit_tokens", 0) or 0
        acc["hit"] = max(acc["hit"], hit)
        acc["miss"] = max(
            acc["miss"], u.get("prompt_cache_miss_tokens", (u.get("prompt_tokens") or 0) - hit) or 0
        )
        acc["out"] = max(acc["out"], u.get("completion_tokens", 0) or 0)
    # Anthropic
    if "input_tokens" in u or "output_tokens" in u or "cache_read_input_tokens" in u:
        acc["hit"] = max(acc["hit"], u.get("cache_read_input_tokens", 0) or 0)
        acc["miss"] = max(
            acc["miss"],
            (u.get("input_tokens", 0) or 0) + (u.get("cache_creation_input_tokens", 0) or 0),
        )
        if u.get("cache_creation_input_tokens"):
            acc["write"] = max(acc.get("write", 0), u["cache_creation_input_tokens"])
        acc["out"] = max(acc["out"], u.get("output_tokens", 0) or 0)
        stu = u.get("server_tool_use") or {}
        if stu:
            acc["server_tools"] = stu


def scan(obj, acc):
    if isinstance(obj, dict):
        if "usage" in obj:
            merge_usage(acc, obj["usage"])
        for k in ("message",):
            if isinstance(obj.get(k), dict) and "usage" in obj[k]:
                merge_usage(acc, obj[k]["usage"])


_KEY_WARNED = {"done": False}


def warn_key_rejected(status: int) -> None:
    """Once per proxy: the upstream refused the key. The message names where the key lives, never the key."""
    if status != 401 or _KEY_WARNED["done"]:
        return
    _KEY_WARNED["done"] = True
    where = "arslan-bench-anthropic" if ANTHROPIC else "arslan-bench-deepseek"
    print(f"meter: {UPSTREAM} rejected the bench key (401: expired or revoked?). Replace it in the login Keychain "
          f"(service {where}) and restart the proxy; every request is failing until then.", file=sys.stderr,
          flush=True)


#: Parts of a key or account id some upstreams echo in an error message (DeepSeek's 401: "Your api key: ****WXYZ is
#: invalid"; OpenAI-style: "sk-...WXYZ"; a 429 naming the org). Behind the proxy that would be the bench key's tail.
_SECRET_BITS = ((re.compile(r"sk-\S+"), "sk-[redacted]"), (re.compile(r"\*{3,}\S*"), "[redacted]"),
                (re.compile(r"org[-_]\S+"), "org-[redacted]"))


def redact(text: str) -> str:
    for pattern, replacement in _SECRET_BITS:
        text = pattern.sub(replacement, text)
    return text


def upstream_error(status: int, data: bytes) -> dict | None:
    """An upstream refusal's error type and message (redacted, then the first 200 characters), so the runner can tell
    a low credit balance from an invalid request: Anthropic answers both with a 400 `invalid_request_error`. Never
    headers or the request. A 401/403 keeps only the type: its message is about the key."""
    if status < 400:
        return None
    try:
        err = json.loads(data).get("error")
    except Exception:
        return None
    if not isinstance(err, dict):
        return None
    kind = str(err.get("type") or "")[:60]
    if status in (401, 403):
        return {"type": kind}
    return {"type": kind, "message": redact(str(err.get("message") or ""))[:200]}


async def record(cand, path, model, acc, status, t0, sent=None):
    warn_key_rejected(status)
    c = cost(model, acc["hit"], acc["miss"], acc["out"], acc.get("write", 0))
    async with lock:
        spent["total"] += c
        per_cand[cand] = per_cand.get(cand, 0.0) + c
        line = {
            "t": round(time.time(), 1),
            "cand": cand,
            "path": path,
            "model": model,
            "status": status,
            "hit": acc["hit"],
            "miss": acc["miss"],
            "out": acc["out"],
            "write": acc.get("write", 0),
            "usd_peak": round(c, 6),
            "total_peak": round(spent["total"], 6),
            "secs": round(time.time() - t0, 1),
        }
        if acc.get("server_tools"):
            line["server_tools"] = acc["server_tools"]
        if sent is not None:
            line["req"] = sent
        if acc.get("error"):
            line["error"] = acc["error"]
        with open(LOG, "a") as f:
            f.write(json.dumps(line) + "\n")


async def handle(request):
    cand = request.path_params["cand"]
    path = "/" + request.path_params["rest"]
    if not KEY:
        return JSONResponse(
            {"error": {"message": "BENCH_REAL_KEY is not set", "type": "config"}}, status_code=500
        )
    if spent["total"] >= CAP:
        return JSONResponse(
            {"error": {"message": f"bench budget cap ${CAP} reached", "type": "budget"}},
            status_code=402,
        )
    if per_cand.get(cand, 0.0) >= CAND_CAP:
        return JSONResponse(
            {"error": {"message": f"per-run cap ${CAND_CAP} reached", "type": "budget"}},
            status_code=402,
        )
    body = await request.body()
    model = "?"
    stream = False
    sent = None
    if body:
        try:
            j = json.loads(body)
            model = j.get("model", "?")
            stream = bool(j.get("stream"))
            changed = withhold_tools(cand, j)
            sent = request_settings(j)
            if wants_usage_option(stream, j, path, ANTHROPIC):
                j.setdefault("stream_options", {})["include_usage"] = True
                changed = True
            if changed:
                body = json.dumps(j).encode()
        except Exception:
            pass
    headers = auth_headers({
        k: v
        for k, v in request.headers.items()
        if k.lower()
        not in ("host", "content-length", "authorization", "x-api-key", "accept-encoding")
    }, KEY, ANTHROPIC)
    client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30))
    req = client.build_request(
        request.method, UPSTREAM + path, params=request.query_params, headers=headers, content=body
    )
    t0 = time.time()
    acc = {"hit": 0, "miss": 0, "out": 0}
    try:
        resp = await client.send(req, stream=True)
    except httpx.HTTPError as error:      # no connection, no answer in time: a line, so the run shows it wasn't the model
        await client.aclose()
        acc["error"] = {"type": type(error).__name__}
        await record(cand, path, model, acc, 502, t0, sent)
        return JSONResponse({"error": {"message": "the upstream did not answer", "type": "upstream"}}, status_code=502)
    passthrough = {
        k: v
        for k, v in resp.headers.items()
        if k.lower()
        not in ("content-length", "content-encoding", "transfer-encoding", "connection")
    }
    if "text/event-stream" in resp.headers.get("content-type", ""):

        async def gen():
            buf = b""
            try:
                async for chunk in resp.aiter_raw():
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        if line.startswith(b"data:"):
                            try:
                                scan(json.loads(line[5:].strip()), acc)
                            except Exception:
                                pass
                    yield chunk
            finally:
                await resp.aclose()
                await client.aclose()
                await record(cand, path, model, acc, resp.status_code, t0, sent)

        return StreamingResponse(gen(), status_code=resp.status_code, headers=passthrough)
    data = await resp.aread()
    await resp.aclose()
    await client.aclose()
    try:
        scan(json.loads(data), acc)
    except Exception:
        pass
    if error := upstream_error(resp.status_code, data):
        acc["error"] = error
    await record(cand, path, model, acc, resp.status_code, t0, sent)
    return Response(data, status_code=resp.status_code, headers=passthrough)


async def status(request):
    return JSONResponse(
        {
            "total_peak_usd": round(spent["total"], 4),
            "upstream": UPSTREAM,                 # prompt_compare: the endpoint a result is about
            "log": os.path.abspath(LOG),          # ... and that this proxy writes where the comparison adds up
            "cap": CAP,
            "per_cand_peak": {k: round(v, 4) for k, v in per_cand.items()},
            "cand_cap": CAND_CAP,
        }
    )


app = Starlette(
    routes=[
        Route("/_status", status),
        Route("/c/{cand}/{rest:path}", handle, methods=["GET", "POST"]),
    ]
)
