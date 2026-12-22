"""When a noticed fact is the same text as one Arslan has (turn_facts.save_facts): equal (`norm`). `similar` used to
count too, and that dropped corrections unseen: a changed weekday, number or version, a "not" put in front. Whether two
different texts say the same is the judge's (memory_merge); `similar` stands in for it only against a waiting or
turned-off note the judge may not be asked about."""
from __future__ import annotations

import difflib

_SIM_THRESHOLD = 0.85          # 0.6 → 0.85:短 CJK 事实(喜欢猫/喜欢狗=0.667)不再误撞
_MIN_CONTAINMENT_LEN = 8       # containment 仅当两串均 >= 8 字符(短串禁用)


def norm(content: str) -> str:
    """Normalization key: trim + collapse inner whitespace + ASCII-lowercase
    (CJK unaffected by lower()), without the punctuation at its end."""
    return " ".join((content or "").split()).lower().rstrip(" .!。！")


def similar(a: str, b: str) -> bool:
    """Deterministic near-dup: exact-norm equal; containment only when BOTH sides
    >= _MIN_CONTAINMENT_LEN chars; or difflib ratio >= _SIM_THRESHOLD. difflib is
    used (not token overlap) because it works across CJK. It misses what changed: a weekday, a number, a "not"."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if min(len(na), len(nb)) >= _MIN_CONTAINMENT_LEN and (na in nb or nb in na):
        return True
    return difflib.SequenceMatcher(None, na, nb).ratio() >= _SIM_THRESHOLD
