"""Source links shown in the app are plain web addresses only (security review, client
finding 9): a `javascript:` or `data:` link rendered as `<a href>` would run in the app's
page when tapped."""

import pytest
from pydantic import ValidationError

from app import rulebook
from app.knowledge.chat_context import ChatCitation
from app.models.knowledge import KnowledgeSource as Source
from app.web_links import is_web_url


@pytest.mark.parametrize("url", [
    "https://doi.org/10.1519/JSC.0000000000001234",
    "http://example.org/paper?id=1#top",
    "HTTPS://Example.org/x",
])
def test_web_addresses_pass(url: str) -> None:
    assert is_web_url(url)


@pytest.mark.parametrize("url", [
    "javascript:alert(document.cookie)",
    "JavaScript:alert(1)",
    " javascript:alert(1)",
    "java\tscript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "file:///etc/passwd",
    "vbscript:msgbox(1)",
    "//evil.example/x",
    "/relative/path",
    "https://",
    "",
])
def test_anything_else_is_refused(url: str) -> None:
    assert not is_web_url(url)


def test_knowledge_source_drops_an_unsafe_link_and_keeps_the_source() -> None:
    src = Source(id="s1", title="A review", url="javascript:alert(1)")
    assert src.url is None
    assert src.title == "A review"
    assert Source(id="s2", title="B", url="https://example.org/b").url == "https://example.org/b"


def test_chat_citation_drops_an_unsafe_link() -> None:
    c = ChatCitation(n=1, pack_id="p", entry_id="e", title="t", url="data:text/html,x", doi="10.1/x")
    assert c.url is None
    assert c.doi == "10.1/x"


def test_rule_book_sources_must_be_web_addresses() -> None:
    book = rulebook.get()
    assert all(is_web_url(s.url) for s in book.sources)
    raw = book.sources[0].model_dump()
    with pytest.raises(ValidationError, match="http"):
        rulebook.Source.model_validate({**raw, "url": "javascript:alert(1)"})
