
from server.services.fact_dedup import similar


def test_different_short_cjk_facts_not_similar():
    assert similar("喜欢猫", "喜欢狗") is False        # 旧 0.6 这里是 True——核心回归


def test_exact_still_similar():
    assert similar("abc", "abc") is True


def test_real_containment_still_similar():
    # 两串均 >= 8:真前缀扩展仍判重(containment 分支)
    assert similar("我住在北京市朝阳区", "我住在北京市朝阳区望京") is True


def test_short_containment_disabled():
    assert similar("猫", "猫粮") is False              # 短串禁 containment
