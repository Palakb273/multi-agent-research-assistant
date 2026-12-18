"""MCP server: tools are registered with schemas, and inputs are validated."""
import asyncio

import pytest

import backend.mcp_server as server


def test_tools_are_registered_with_a_question_argument():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == {"research", "search_sources"}
    for tool in tools.values():
        assert tool.inputSchema["required"] == ["question"]
        assert tool.description


def test_empty_question_is_rejected():
    with pytest.raises(ValueError):
        server._check("   ")


def test_question_is_normalised_and_capped():
    assert server._check("  what   is  RAG? ") == "what is RAG?"
    assert len(server._check("x" * 2000)) == server.MAX_QUESTION_CHARS


def test_research_tool_returns_report_with_citation_footer(fake_pipeline, monkeypatch):
    fake_pipeline(unsupported=())
    out = asyncio.run(server.research("What is RAG?"))
    assert "Citations checked:" in out and "## References" in out
