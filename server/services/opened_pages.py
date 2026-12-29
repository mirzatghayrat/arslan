"""The web pages Arslan opened for a reply (`opened_pages`): `[{"url", "title"}, …]`, for the window alone. `"partial":
true` on one says that the model was given only the beginning of its text.

`web_extract` and `browser_open` note the page they got text from (`run_trace.note_page`), beside the call's result and
never in it, so no model reads it. It is kept on the call's step (`RunStep.ref["page"]`) and nowhere else: compaction
doesn't touch it, "Erase details" takes it with the step's other texts, and deleting the conversation takes it off its
runs (`forget`). A reply has the pages of its own run, live (`live`) and on a reload (`of_runs`)."""
from __future__ import annotations

import html
import re

import httpx
from sqlalchemy import func, select, update

from arslan.companion.source_links import names_a_secret
from server.db.models import Run, RunStep

#: A reply's list holds the first so many. An address past the length is left out: cut, it would lead somewhere else.
MOST, LONGEST_URL, LONGEST_TITLE = 50, 2048, 200

_BODY = re.compile(r"<body[\s>]", re.I)
_TITLE = re.compile(r"<title(?:\s[^<>]*)?>", re.I)
_TITLE_END = re.compile(r"</title", re.I)
_BROWSER = re.compile(r"^- Page URL: (\S+)(?:\n- Page Title: (.*))?$", re.M)
_HAS_PAGE = func.json_type(RunStep.ref, "$.page") == "object"


def page(url: str, title: str | None) -> dict | None:
    """One entry: the address without its sign-in part and fragment, the title as one plain line. None: no web address,
    or one that names a secret: the list outlives the retention sweep."""
    from server.orchestrator import untrusted
    try:
        at = httpx.URL(url)
        if at.scheme not in ("http", "https") or not at.host:
            return None
        shown = str(at.copy_with(username="", password="", fragment=None, raw_path=at.raw_path))
        if len(shown) > LONGEST_URL or names_a_secret(at.query.decode()):
            return None
    except (httpx.InvalidURL, ValueError, TypeError):
        return None
    title = title if title and "\ufffd" not in title else ""        # read in the wrong character set: not known
    return {"url": shown, "title": untrusted.clean_name(title, LONGEST_TITLE) or None}


def html_title(text: str) -> str | None:
    """A page's own title: the first `<title>` before its body, where a picture's can't stand."""
    head = _BODY.split(text, maxsplit=1)[0]
    if (found := _TITLE.search(head)) is None:
        return None
    return html.unescape(_TITLE_END.split(head[found.end():found.end() + 2000], maxsplit=1)[0])


def in_browser(text: str, seen) -> tuple[str, str | None] | None:
    """The address and title of the page `browser_open` ended at. `seen` (`agent_browser.last_seen`) says which page it is,
    its address cut to 300 (`PAGE_CODE`): a longer one is read off the snapshot's head, if it begins the same. None: not
    known, no website, or the page didn't open."""
    head = _BROWSER.search(text)
    if seen is None or not seen.origin or "### Error" in (text[:head.start()] if head else text):
        return None
    said, title = head.groups() if head else ("", None)
    if len(seen.address) < 300:
        return seen.address, title
    return (said, title) if said.startswith(seen.address) else None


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


async def forget(db, conversation_ids) -> None:
    """These conversations are deleted: their runs stay, without the pages. The caller commits."""
    await db.execute(update(RunStep).where(_HAS_PAGE, RunStep.run_id.in_(
        select(Run.id).where(Run.conversation_id.in_(conversation_ids)))).values(
        ref=func.json_remove(RunStep.ref, "$.page")).execution_options(synchronize_session=False))
