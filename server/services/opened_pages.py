"""The web pages Arslan opened for a reply (`opened_pages`): `[{"url", "title"}, …]`, for the window; the phone is given
the links as text (`links`). `"partial": true` on one says that the model was given only the beginning of its text.

`web_extract` and `browser_open` note the page they got text from (`run_trace.note_page`), beside the call's result and
never in it, so no model reads it. It is kept on the call's step (`RunStep.ref["page"]`) and nowhere else: compaction
doesn't touch it and "Erase details" takes it with the step's other texts. It goes with the reply that shows it (`forget`):
when its conversation is deleted or its turn undone, and at the retention sweep if there is none. A reply has the pages of
its own run, live (`live`) and on a reload (`of_runs`)."""
from __future__ import annotations

import html
import re
from urllib.parse import unquote

import httpx
from sqlalchemy import func, select, update

from arslan.companion.source_links import _SECRET, source_link_footer
from server.db.models import Run, RunStep

#: A reply's list holds the first so many. An address past the length is left out: cut, it would lead somewhere else.
MOST, LONGEST_URL, LONGEST_TITLE = 50, 2048, 200

#: A field of a query, also of an address inside it, and the names that keep an address off the list: `source_links`' own,
#: these as a whole name or a word of one (`user_pass`, `sessionId`), and some written as one word. Stricter than those
#: alone, since the list is kept longer than a run's details.
_FIELD = re.compile(r"(?:^|[?&;#])([^?&;#=]*)=")
_NAMES = re.compile(rf"{_SECRET.pattern}|(?<![a-z0-9])(?:pass|passwd|pwd|passcode|pin|otp|sig|sign|auth|key|code|session|sid|jwt"
                    r"|ticket|nonce|state)(?![a-z0-9])|sess(?:ion)?id|passphrase|(?:auth|access|private)(?:key|code)", re.I)
_CAPITAL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
#: What a page's head is read for: past a comment and what else can hold a title that isn't the page's, up to its body.
_HEAD = re.compile(r"<!--.*?(?:-->|\Z)|<(script|style|svg|template|noscript)(?=[\s/>]).*?(?:</\1|\Z)"
                   r"|(?P<title><title(?:\s[^<>]*)?>)|(?P<body><body[\s>])", re.I | re.S)
_TITLE_END = re.compile(r"</title", re.I)
_BROWSER = re.compile(r"^- Page URL: (\S+)(?:\n- Page Title: (.*))?$", re.M)
_HAS_PAGE = func.json_type(RunStep.ref, "$.page") == "object"


def page(url: str, title: str | None) -> dict | None:
    """One entry: the address without its sign-in part and fragment, the title as one plain line. None: no web address,
    or one with a field named like a secret."""
    from server.orchestrator import untrusted
    try:
        at = httpx.URL(url)
        if at.scheme not in ("http", "https") or not at.host:
            return None
        shown = str(at.copy_with(username="", password="", fragment=None, raw_path=at.raw_path))
        if len(shown) > LONGEST_URL:
            return None
        query = at.query.decode()
        while (plain := unquote(query)) != query:       # an address in a value is encoded, one in that twice
            query = plain
        if any(_NAMES.search(_CAPITAL.sub("_", name)) for name in _FIELD.findall(query)):
            return None
    except (httpx.InvalidURL, ValueError, TypeError):
        return None
    title = title if title and "\ufffd" not in title else ""        # read in the wrong character set: not known
    return {"url": shown, "title": untrusted.clean_name(title, LONGEST_TITLE) or None}


def html_title(text: str) -> str | None:
    """A page's own title: the first `<title>` before its body, not one in a comment, a script or a picture."""
    found = next((one for one in _HEAD.finditer(text) if one["title"] or one["body"]), None)
    if found is None or found["body"]:
        return None
    return html.unescape(_TITLE_END.split(text[found.end():found.end() + 2000], maxsplit=1)[0])


def in_browser(text: str, seen) -> tuple[str, str | None] | None:
    """The address and title of the page `browser_open` ended at, off the snapshot's head. `seen` (`agent_browser.last_seen`)
    is the page Arslan's own question found just before, its address cut to 300 (`PAGE_CODE`): the head must name the same.
    None: it doesn't (the page moved in between), it's no website, or its address has a sign-in part, which `seen` never has."""
    head = _BROWSER.search(text)
    if head is None or seen is None:
        return None
    address = head[1].split("#", 1)[0]
    return (address, head[2]) if address[:300] == seen.address else None


def once(pages) -> list[dict]:
    """In the order opened, each address once, at most `MOST`. One read whole at any time isn't `partial`."""
    found: dict[str, dict] = {}
    for one in pages:
        before = found.get(one["url"], one)
        partial = before.get("partial") and one.get("partial")
        found[one["url"]] = {"url": one["url"], "title": before["title"] or one["title"],
                             **({"partial": True} if partial else {})}
    return list(found.values())[:MOST]


def live() -> list[dict]:
    """The running turn's, as its reply ends."""
    from server.orchestrator import run_trace
    return once(entry["page"] for entry in run_trace.snapshot() if entry.get("page"))


async def of_runs(db, run_ids: list[int]) -> dict[int, list[dict]]:
    found: dict[int, list[dict]] = {}
    for run_id, one in await db.execute(select(RunStep.run_id, RunStep.ref["page"]).where(
            RunStep.run_id.in_(run_ids), _HAS_PAGE).order_by(RunStep.run_id, RunStep.seq)):
        found.setdefault(run_id, []).append(one)
    return {run_id: once(pages) for run_id, pages in found.items()}


async def links(db, pages: dict[int, list[dict]]) -> dict[int, str]:
    """What stands under the replies of these runs on the phone, given each run's pages: the same text as a turn ends and
    from then on. What the user gave is the run's `user_message`: their message whole, or a schedule's prompt."""
    if not pages:
        return {}
    from server.orchestrator.arslan import typed_text
    from server.services.ocr_fallback import current_ui_language
    from server.services.task_context import precise_text_request
    language = await current_ui_language()
    return {run_id: source_link_footer(asked, pages[run_id], language=language) for run_id, asked in await db.execute(
        select(Run.id, Run.user_message).where(Run.id.in_(list(pages)))) if not precise_text_request(typed_text(asked))}


async def forget(db, run_ids) -> None:
    """These runs (a list, or a select of ids) stay, without the pages. The caller commits."""
    await db.execute(update(RunStep).where(_HAS_PAGE, RunStep.run_id.in_(run_ids)).values(
        ref=func.json_remove(RunStep.ref, "$.page")).execution_options(synchronize_session=False))
