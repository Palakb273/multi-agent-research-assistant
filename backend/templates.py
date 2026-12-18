"""Research templates: preset research types that shape the plan and the report.

A template adds a planning focus (what the sub-tasks must cover) and a report
structure (its sections). "general" is the default structure.
"""

TEMPLATES = {
    "general": {
        "name": "General research",
        "focus": "",
        "sections": ["Executive Summary", "Introduction", "Detailed Findings (one section per theme)",
                     "Key Takeaways"],
    },
    "market": {
        "name": "Market analysis",
        "focus": "Cover market size and growth, the key players and competition, customers and "
                 "demand drivers, regulation, and risks and opportunities.",
        "sections": ["Executive Summary", "Market Overview", "Key Players and Competition",
                     "Demand Drivers", "Regulation", "Risks and Opportunities", "Key Takeaways"],
    },
    "literature": {
        "name": "Literature review",
        "focus": "Cover foundational work, the main methods, recent findings, open debates and "
                 "research gaps. Prefer arxiv for scientific sources.",
        "sections": ["Executive Summary", "Background", "Main Approaches", "Recent Findings",
                     "Open Questions and Research Gaps", "Key Takeaways"],
    },
    "comparison": {
        "name": "Comparison",
        "focus": "Identify the options being compared and research each one on the same criteria "
                 "(cost, performance, maturity, trade-offs).",
        "sections": ["Executive Summary", "Options Compared",
                     "Comparison by Criteria (include a Markdown table)", "When to Choose Each",
                     "Key Takeaways"],
    },
    "policy": {
        "name": "Policy brief",
        "focus": "Cover what the policy or law requires, who it affects, the timeline and "
                 "enforcement, its expected impact, and criticism.",
        "sections": ["Summary", "Background", "Key Provisions", "Who Is Affected",
                     "Impact and Criticism", "Recommendations"],
    },
}
DEFAULT = "general"


def get_template(template_id: str | None) -> dict:
    return TEMPLATES.get(template_id or DEFAULT, TEMPLATES[DEFAULT])


def public_list() -> list[dict]:
    return [{"id": k, "name": v["name"], "sections": v["sections"]} for k, v in TEMPLATES.items()]
