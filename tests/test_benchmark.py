"""The benchmark's summary must work on realistic rows (a bug here once lost a run)."""
from evals.run_baseline import summarise


def row(ok=True, supported=3, unsupported=1):
    return {"ok": ok, "total_seconds": 30.0, "stage_seconds": {}, "error": None if ok else "boom",
            "token_usage": {"total_tokens": 1000}, "source_urls": 10, "report_words": 900,
            "has_chart_data": True,
            "citation_check": {"claims": supported + unsupported, "supported": supported,
                               "unsupported": unsupported, "invalid": 0, "unchecked": 0},
            "critic": {"revisions": 0}, "usage_by_node": {"plan": {"total_tokens": 200}}}


def test_summary_of_successful_runs():
    s = summarise([row(), row(supported=1, unsupported=1)])
    assert s["succeeded"] == 2
    assert s["citation_precision"] == round(4 / 6, 2)
    assert s["avg_tokens_by_node"] == {"plan": 200}


def test_summary_when_every_run_failed():
    assert summarise([row(ok=False)])["succeeded"] == 0


def test_coverage_and_gate():
    from evals.run_baseline import check_gate
    from evals.judge import parse_coverage

    assert parse_coverage("1: yes\n2: no\n3: YES\n9: yes", 3) == {1: True, 2: False, 3: True}
    good = row(); good["key_fact_coverage"] = {"covered": 3, "judged": 3, "facts": 3}
    weak = row(supported=1, unsupported=3); weak["key_fact_coverage"] = {"covered": 0, "judged": 3, "facts": 3}
    assert summarise([good])["key_fact_coverage"] == 1.0
    assert check_gate(summarise([good])) == []
    failures = check_gate(summarise([weak]))
    assert any("citation_precision" in f for f in failures)
    assert any("key_fact_coverage" in f for f in failures)
    assert check_gate(summarise([row(ok=False)]))          # nothing succeeded: gate fails


def test_every_question_has_three_key_facts():
    import json
    from pathlib import Path
    questions = json.loads(Path("evals/questions.json").read_text(encoding="utf-8"))
    assert len(questions) == 20 and all(len(q["key_facts"]) == 3 for q in questions)
