from backend.agents.critic_agent import parse_queries
from backend.agents.writer_agent import apply_revisions
from backend.crew import _rate_limit_wait


def test_parse_queries_strips_bullets_and_quotes():
    assert parse_queries('Here:\n- UPI volume 2024\n2. "RBI rules"\n- ok') == ["UPI volume 2024", "RBI rules"]


def test_apply_revisions_changes_only_flagged_sentences():
    draft = "# R\n\nA is 40% better [1]. B is fine [2]. C is wrong [3]."
    flagged = [{"raw": "A is 40% better [1]."}, {"raw": "C is wrong [3]."}]
    out, changed = apply_revisions(draft, flagged, "1: A is better [4].\n2: DELETE")
    assert changed == 2
    assert "B is fine [2]." in out             # untouched
    assert "A is better [4]." in out and "C is wrong" not in out


def test_rate_limit_wait_parsing():
    # Shapes of real Groq 429 errors: per-minute (seconds) and daily (minutes).
    tpm = "Error code: 429 - {'error': {'message': 'Rate limit reached ... Please try again in 7.68s.', 'code': 'rate_limit_exceeded'}}"
    tpd = "Error code: 429 - {'error': {'message': 'Rate limit reached ... Please try again in 10m52.32s.', 'code': 'rate_limit_exceeded'}}"
    assert _rate_limit_wait(Exception(tpm)) == 7.68
    assert _rate_limit_wait(Exception(tpd)) == 652.32
    assert _rate_limit_wait(Exception("Error code: 400 - bad request")) is None
