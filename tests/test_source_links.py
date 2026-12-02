import pytest

from arslan.companion.research import receipt
from arslan.companion.source_links import LABELS, source_link_footer


def _read(url, text="Public source text", truncated=False):
    value = receipt(url, text, truncated=truncated)
    return {"tool": "web_extract", "args": {"url": url}, "result": {
        "ok": True, "url": url, "text": text, "source": value.model_dump(mode="json")}}


@pytest.mark.parametrize("language", LABELS)
def test_a_link_the_user_gave_is_never_repeated_back(language):
    """v0.1.66 (restriction inventory item 6): the footer came whenever the user's message held any URL."""
    assert source_link_footer('{"url":"https://example.com/a"}', [], language=language) == ""
    assert source_link_footer("read https://example.com/a for me", [_read("https://example.com/a")], language=language) == ""


@pytest.mark.parametrize("language", LABELS)
def test_web_content_the_user_didnt_give_is_listed_and_localized(language):
    result = source_link_footer("what's new in tide tables?", [_read("https://example.com/b")], language=language)
    assert "https://example.com/b" in result and LABELS[language][1] in result


def test_only_admitted_receipts_count_and_a_partial_read_says_so():
    url = "https://example.com/a"
    trace = [_read(url)]
    assert source_link_footer("", trace).count(url) == 1
    trace[0]["result"]["source"]["truncated"] = True
    assert "Partially read" in source_link_footer("", trace)
    trace[0]["result"]["text"] = "tampered"                         # a receipt that doesn't match: not admitted
    assert source_link_footer("", trace) == ""


@pytest.mark.parametrize("url", ["https://user:pass@example.com", "https://example.com?api_key=private", "https://example.com?xsec_token=private"])
def test_credential_bearing_links_are_not_repeated(url):
    assert source_link_footer(url, []) == ""


def test_no_model_url_invention_and_bounded_markdown():
    assert source_link_footer("No sources supplied", []) == ""
    result = source_link_footer("", [_read(f"https://example.com/{n}") for n in range(30)])
    assert result.count("https://") == 12
    assert "javascript:" not in source_link_footer("[x](javascript:alert(1))", [])
    assert "%28" in source_link_footer("", [_read("https://example.com/a(b)c")])
    assert source_link_footer("[source](https://example.com/a(b))", [_read("https://example.com/a(b)")]) == ""
