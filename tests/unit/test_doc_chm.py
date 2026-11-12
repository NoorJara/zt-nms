"""Compiled HTML help (.chm): topics in table-of-contents order with their title path, repeated
navigation removed, nothing read outside the unpacked folder. (The real Huawei manuals used to
evaluate this stay in lab/samples-docs, outside git: ADR-028.)"""

from pathlib import Path

import pytest

from ztnms.core.doc_extract import ExtractionError, _drop_boilerplate, chm_topics, extract

SEP = chr(0x203A)  # the title path separator used by chm_topics


def _entry(name: str, local: str) -> str:
    return (
        f'<LI><OBJECT type="text/sitemap"><param name="Name" value="{name}">'
        f'<param name="Local" value="{local}"></OBJECT>'
    )


HHC = (
    '<!DOCTYPE HTML><html><head><meta charset="gb2312"></head><body><UL>'
    + _entry("About", "a/about.html")
    + _entry("Troubleshooting LDP", "b/ldp.html")
    + "<UL>"
    + _entry("Session Down", "b/ldp-down.html#step2")
    + "</UL>"
    + _entry("Evil", "../../etc/passwd")
    + "</UL></body></html>"
)


def _topic(title: str, body: str) -> str:
    return (
        f"<html><head><title>{title}</title><script>x()</script></head><body><h1>{title}</h1>"
        f"<p>{body}</p><p>Copyright © Vendor</p><p>&lt; Previous topic</p></body></html>"
    )


def test_topics_follow_the_table_of_contents(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "toc.hhc").write_text(HHC)
    (tmp_path / "a" / "about.html").write_text(_topic("About", "intro"))
    (tmp_path / "b" / "ldp.html").write_text(_topic("LDP", "overview"))
    (tmp_path / "b" / "ldp-down.html").write_text(_topic("Down", "check the session"))
    topics = chm_topics(tmp_path)
    assert [t for t, _ in topics] == [
        "About",
        "Troubleshooting LDP",
        "Troubleshooting LDP " + SEP + " Session Down",
    ]  # the entry pointing outside the folder is ignored


def test_repeated_navigation_lines_are_dropped() -> None:
    texts = [
        f"Topic {i}\nreal content {i}\nCopyright © Vendor\n< Previous topic" for i in range(30)
    ]
    cleaned = _drop_boilerplate(texts)
    assert cleaned[3] == "Topic 3\nreal content 3"


def test_not_a_chm_is_rejected() -> None:
    with pytest.raises(ExtractionError, match="chm"):
        extract("x.chm", b"MZ not a help file")
