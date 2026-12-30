import time

import pytest

from arslan.companion.source_links import LABELS, has_footer, source_link_footer


def _read(url, **more):
    """A page of a reply's, as `opened_pages` has it."""
    return {"url": url, "title": None, **more}


@pytest.mark.parametrize("language", LABELS)
def test_a_link_the_user_gave_is_never_repeated_back(language):
    """v0.1.66 (restriction inventory item 6): the footer came whenever the user's message held any URL."""
    assert source_link_footer('{"url":"https://example.com/a"}', [], language=language) == ""
    assert source_link_footer("read https://example.com/a for me", [_read("https://example.com/a")], language=language) == ""


@pytest.mark.parametrize("language", LABELS)
def test_web_content_the_user_didnt_give_is_listed_and_localized(language):
    result = source_link_footer("what's new in tide tables?", [_read("https://example.com/b")], language=language)
    assert "https://example.com/b" in result and LABELS[language][1] in result


def test_a_partial_read_says_so():
    url = "https://example.com/a"
    assert source_link_footer("", [_read(url)]).count(url) == 1
    assert "Partially read" not in source_link_footer("", [_read(url)])
    assert "Partially read" in source_link_footer("", [_read(url, partial=True)])


@pytest.mark.parametrize("given, ended", [
    ("https://example.com", "https://example.com/"), ("http://www.example.com/a/", "https://example.com/a"),
    ("https://example.com/a#b", "https://example.com/a"), ("https://example.com/\u00e4?q=\u00fc", "https://example.com/%C3%A4?q=%C3%BC"),
    ("https://b\u00fccher.example/a", "https://xn--bcher-kva.example/a"), ("https://[2606:4700::1111]/a", "https://[2606:4700::1111]/a")])
def test_a_link_the_user_gave_is_known_where_its_page_ended(given, ended):
    assert source_link_footer(f"read {given} for me", [_read(ended)]) == ""


def test_what_the_user_wrote_may_be_no_address_at_all():
    page = _read("https://example.com/a")
    assert source_link_footer("https://a.example:99999/ https://[bad/ https://a:b/ http://x..y/ https:///a", [page]) != ""
    assert source_link_footer("https://xn--n3h.net/x https://xn--your-domain.com https://xn--...", [page]) != ""


def test_closing_brackets_without_end_take_no_time():
    page, clock = _read("https://example.com/a"), time.thread_time()
    assert source_link_footer("https://example.com/a" + ")" * 190_000, [page]) == ""
    assert source_link_footer("https://example.com/a(b" + ")]}" * 60_000, [page]) != ""
    assert time.thread_time() - clock < 2                   # the thread's own time; it was more than ten seconds


@pytest.mark.parametrize("language", LABELS)
def test_a_text_that_holds_one_is_known(language):
    footer = source_link_footer("", [_read("https://example.com/a")], language=language)
    assert has_footer("The reply." + footer) and not has_footer(f"The reply.\n\n---\n\n{LABELS[language][1]}")


@pytest.mark.parametrize("url", ["https://user:pass@example.com", "https://example.com?api_key=private", "https://example.com?xsec_token=private"])
def test_credential_bearing_links_are_not_repeated(url):
    assert source_link_footer(url, []) == "" == source_link_footer("", [_read(url)])


def test_no_model_url_invention_and_bounded_markdown():
    assert source_link_footer("No sources supplied", []) == ""
    result = source_link_footer("", [_read(f"https://example.com/{n}") for n in range(30)])
    assert result.count("https://") == 12
    assert "javascript:" not in source_link_footer("[x](javascript:alert(1))", [])
    assert "%28" in source_link_footer("", [_read("https://example.com/a(b)c")])
    assert source_link_footer("[source](https://example.com/a(b))", [_read("https://example.com/a(b)")]) == ""
