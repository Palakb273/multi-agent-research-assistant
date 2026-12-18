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
