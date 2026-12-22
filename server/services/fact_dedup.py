"""When a noticed fact is the same text as one Arslan has (turn_facts.save_facts): equal, nothing looser. A text ratio
of 0.85, or one text containing the other, used to count too, and that dropped corrections unseen: a changed weekday,
number or version, a "not" put in front. Whether two different texts say the same is the judge's (memory_merge)."""
from __future__ import annotations


def norm(content: str) -> str:
    """Normalization key: trim + collapse inner whitespace + ASCII-lowercase
    (CJK unaffected by lower()), without the punctuation at its end."""
    return " ".join((content or "").split()).lower().rstrip(" .!。！")
