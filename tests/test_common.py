from cfor.common import html_escape, normalize_name, normalize_search_text, parse_id_list


def test_normalize_search_text() -> None:
    assert normalize_search_text("  Smith & Jones, LLC  ") == "smith and jones llc"


def test_normalize_name_removes_middle_initial_and_suffix() -> None:
    assert normalize_name("Jane Q. Public, Jr.") == "jane public"


def test_parse_id_list_deduplicates_and_keeps_digits() -> None:
    assert parse_id_list("20410, 20-410; 999") == ["20410", "999"]


def test_html_escape() -> None:
    assert html_escape('<a href="x&y">') == "&lt;a href=&quot;x&amp;y&quot;&gt;"
