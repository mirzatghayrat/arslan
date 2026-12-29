"""Bounded navigation links; never proof that a claim is supported by a source."""
import re
from collections import Counter
from urllib.parse import parse_qsl, quote, urlsplit

import httpx

LABELS = {
    "en": ("Source links (not claim verification)", "Read this turn", "Supplied link; not independently read", "Partially read; content truncated"),
    "zh": ("来源链接（不等于结论已核实）", "本轮已读取", "提供的链接；本轮未独立读取", "仅部分读取；内容已截断"),
    "ja": ("参照リンク（主張の検証ではありません）", "今回取得済み", "提供されたリンク・未取得", "部分取得・内容は省略されています"),
    "de": ("Quellenlinks (keine Aussagenprüfung)", "In diesem Durchlauf gelesen", "Bereitgestellter Link; nicht gelesen", "Teilweise gelesen; Inhalt gekürzt"),
    "es": ("Enlaces de fuentes (no verifican las afirmaciones)", "Leído en este turno", "Enlace proporcionado; no leído", "Lectura parcial; contenido truncado"),
    "fr": ("Liens sources (ne valident pas les affirmations)", "Lu pendant ce tour", "Lien fourni ; non consulté", "Lecture partielle ; contenu tronqué"),
}
_URL = re.compile(r"https?://[^\s<>\"'`]+")
_SECRET = re.compile(r"token|secret|password|signature|api.?key|authorization|credential", re.I)


def _safe(url):
    if not isinstance(url, str) or len(url) > 4000 or any(ord(char) < 32 for char in url):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        if any(_SECRET.search(key) for key, _ in parse_qsl(parsed.query)):
            return None
        # Markdown delimiters must not become a second link/image or HTML tag.
        return quote(url, safe=":/?#=&%+~._-")
    except ValueError:
        return None


def _place(url: str) -> tuple | None:
    """What two spellings of one address share: a page is listed where it ended, not as the user wrote it."""
    try:
        at = httpx.URL(url)
        return at.host.removeprefix("www."), at.port, at.path.rstrip("/"), at.query
    except (httpx.InvalidURL, ValueError):      # ValueError: `host` reads an encoded name (`xn--…`), and it was none
        return None


def _supplied(provided: str) -> set[tuple]:
    """The places of the links the user gave (bounded)."""
    out = set()
    for match in _URL.finditer(provided[:200_000]):
        candidate = match.group().rstrip(".,;:!?，。；：！？")
        pairs = {")": "(", "]": "[", "}": "{"}
        left, end = Counter(candidate), len(candidate)
        while end and (last := candidate[end - 1]) in pairs and left[last] > left[pairs[last]]:
            left[last] -= 1
            end -= 1
        candidate = candidate[:end]
        if _safe(candidate):
            out.add(_place(candidate))
    return out


def source_link_footer(provided: str, pages: list[dict], *, language="en") -> str:
    """The links under a reply on the phone: the pages its turn opened (`opened_pages`), never a link the model wrote,
    and none that the user gave (`provided`): theirs is never repeated back to them. "" when there are none."""
    labels = LABELS.get((language or "en").split("-")[0], LABELS["en"])
    given = _supplied(provided)
    links = {}
    for page in pages:
        safe = _safe(page["url"])
        if safe and _place(page["url"]) not in given:
            links[safe] = labels[3] if page.get("partial") else labels[1]
        if len(links) >= 12:
            break
    if not links:
        return ""
    entries = [f"- [{index}]({url}) — {label}" for index, (url, label) in enumerate(links.items(), 1)]
    return _opening(labels) + "\n".join(entries)


def _opening(labels) -> str:
    return f"\n\n---\n\n{labels[0]}\n\n"


def has_footer(text: str) -> bool:
    """Whether a stored reply holds one in its own text, as replies once did."""
    return any(_opening(labels) in text for labels in LABELS.values())
