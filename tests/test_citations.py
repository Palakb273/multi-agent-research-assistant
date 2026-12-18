from backend.tools.citations import (
    apply_verdicts, cited_ids, extract_claims, parse_verdicts, strip_own_references,
)

SOURCES = [{"id": 1, "title": "NPCI", "url": "https://npci.example", "content": ""},
           {"id": 2, "title": "RBI", "url": "https://rbi.example", "content": ""}]


def test_cited_ids_handles_lists():
    assert cited_ids("A [1] and B [2, 5].") == [1, 2, 5]


def test_extract_claims_skips_headings_and_uncited_sentences():
    report = "# Title [1]\n\nCited fact [1]. Plain sentence. Another [2].\n"
    claims = extract_claims(report)
    assert [c["sources"] for c in claims] == [[1], [2]]
    assert claims[0]["text"] == "Cited fact."


def test_model_written_references_are_removed():
    report = "Body [1].\n\n## References\n1. Invented source"
    assert strip_own_references(report) == "Body [1]."


def test_parse_verdicts_reads_loose_formats():
    assert parse_verdicts("1: yes\n2: No\n 3) yes - fine\nnoise") == {1: True, 2: False, 3: True}


def test_apply_verdicts_links_flags_and_drops_unknown_sources():
    report = "A is true [1]. B is true [2, 9]."
    claims = extract_claims(report)
    out, stats = apply_verdicts(report, claims, {1: True, 2: False}, SOURCES)
    assert '[[1]](https://npci.example "Checked against source")' in out
    assert '[[2]](https://rbi.example "Not supported by this source")' in out
    assert "[9]" not in out                      # source 9 does not exist
    assert stats == {"claims": 2, "supported": 1, "unsupported": 1, "invalid": 1, "unchecked": 0}
    assert out.endswith("- [2] [RBI](https://rbi.example)")   # References built from real sources


def test_unverified_citations_are_counted_as_unchecked():
    report = "A is true [1]."
    _, stats = apply_verdicts(report, extract_claims(report), None, SOURCES)
    assert stats["unchecked"] == 1
