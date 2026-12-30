"""Write arslan/llm/published_windows.py: each cloud model's published context window, from models.dev.

Run it for every release, then read the diff before you commit it:

    curl -sS -o /tmp/models-dev.json https://models.dev/api.json
    python3 scripts/refresh_published_windows.py /tmp/models-dev.json

models.dev (https://github.com/anomalyco/models.dev, MIT License) keeps one entry per provider and model id. The app never
fetches it: it reads the file this writes. Taken: the providers a user can pick in Settings (arslan/llm/presets.py), and
of theirs the models that take tools, since every turn sends its tools. An entry whose window is missing or makes no sense
is left out and printed.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "arslan" / "llm" / "published_windows.py"

#: A provider in Settings -> its lists at models.dev. Where a vendor has one for China and one for elsewhere, both: the
#: same models under the same ids, but one list often lags. Where they differ, the smaller window is taken.
SOURCES = {
    "anthropic": ("anthropic",),
    "deepseek": ("deepseek",),
    "gemini": ("google",),
    "groq": ("groq",),
    "kimi": ("moonshotai-cn", "moonshotai"),
    "minimax": ("minimax-cn", "minimax"),
    "mistral": ("mistral",),
    "openai": ("openai",),
    "openrouter": ("openrouter",),
    "qwen": ("alibaba-cn", "alibaba"),
    "together": ("togetherai",),
    "zhipu": ("zhipuai", "zai"),
}
#: No chat model that takes tools is published below the first or above the second (Qwen-Long's 10M is the largest any
#: vendor states). Anything outside is a mistake or a placeholder.
SMALLEST, LARGEST = 8_192, 10_000_000


def windows(published: dict) -> tuple[dict[str, dict[str, int]], list[str]]:
    """({provider: {lower-cased model id: window}}, what was left out). A provider or an entry of another shape raises:
    better no new file than half of one."""
    taken, left_out = {}, []
    for provider, names in SOURCES.items():
        own: dict[str, int] = {}
        for name in names:
            for model, entry in published[name]["models"].items():
                if not entry.get("tool_call"):
                    continue
                window = (entry.get("limit") or {}).get("context")
                if type(window) is not int or not SMALLEST <= window <= LARGEST:
                    left_out.append(f"{name}/{model}: {window!r}")
                    continue
                key = model.lower()
                own[key] = min(window, own.get(key, window))
        if not own:
            raise SystemExit(f"{provider}: no model with a window; nothing was written")
        taken[provider] = dict(sorted(own.items()))
    return taken, left_out


def render(taken: dict[str, dict[str, int]], *, sha256: str, day: str) -> str:
    lines = [
        '"""Published context windows, by provider (arslan/llm/presets.py) and lower-cased model id. Written by',
        "scripts/refresh_published_windows.py, never by hand; read by arslan/llm/model_windows.py.", "",
        f"Source: https://models.dev/api.json, read {day}, sha256 {sha256}.",
        'models.dev is under the MIT License (THIRD_PARTY_NOTICES.md, "The published context windows").', '"""', "",
        "PUBLISHED: dict[str, dict[str, int]] = {"]
    for provider, own in taken.items():
        lines += [f'    "{provider}": {{', *(f"        {json.dumps(model)}: {window:_}," for model, window in own.items()),
                  "    },"]
    return "\n".join([*lines, "}", ""])


def main(path: str) -> None:
    raw = Path(path).read_bytes()
    taken, left_out = windows(json.loads(raw))
    OUT.write_text(render(taken, sha256=hashlib.sha256(raw).hexdigest(), day=datetime.date.today().isoformat()),
                   encoding="utf-8")
    print(f"{sum(map(len, taken.values()))} windows of {len(taken)} providers written to {OUT}")
    for line in left_out:
        print("left out:", line)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
