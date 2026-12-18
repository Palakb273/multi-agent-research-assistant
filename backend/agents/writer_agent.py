import re
from crewai import Agent, Task
from backend.config import get_llm
from backend.tools.safety import UNTRUSTED_NOTE


def create_writer_agent():
    """
    Creates and returns the Writer Agent.

    WHY these specific parameters:
    - The writer's backstory emphasizes communication skills (not research skills)
    - This helps the LLM focus on clarity, structure, and readability
    - No tools needed — the writer works with the Analyzer's output
    """
    return Agent(
        role="Research Report Writer",
        goal=(
            "Transform the research analysis into a polished, well-structured "
            "Markdown research report that is clear, comprehensive, and engaging. "
            "The report should be suitable for both technical and non-technical "
            "audiences."
        ),
        backstory=(
            "You are an award-winning research writer and science communicator. "
            "You specialize in making complex topics accessible without losing "
            "depth or accuracy. Your reports are known for their clear structure, "
            "engaging prose, and thorough citations. You follow best practices "
            "in technical writing and always include proper source attribution."
        ),
        verbose=True,
        allow_delegation=False,
        llm=get_llm("writer"),
    )


def create_writer_task(agent, research_query, analysis_output, source_index, sections=None):
    """
    Creates the writing task based on the analysis.

    WHY this report structure:
    Professional research reports follow a standard pattern:
    1. Title & metadata (context)
    2. Executive Summary (for busy readers who want the TL;DR)
    3. Introduction (why this topic matters)
    4. Detailed sections (the actual research findings)
    5. Key Takeaways (actionable conclusions)
    6. Sources (credibility and further reading)

    This structure is universally understood and maximizes readability.
    """
    return Task(
        description=(
            f"Write a comprehensive research report based on the following analysis:\n\n"
            f"Original Research Question: {research_query}\n\n"
            f"Analysis:\n{analysis_output}\n\n"
            f"{UNTRUSTED_NOTE}\n\nSources you may cite (use ONLY these ids):\n{source_index}\n\n"
            + (
                "Your report should start with a descriptive # title, then use exactly these "
                "## sections in this order:\n" + "\n".join(f"- {s}" for s in sections) + "\n\n"
                if sections else
                f"Your report should follow this structure:\n"
                f"1. **Title**: A compelling, descriptive title\n"
                f"2. **Executive Summary**: A 2-3 paragraph overview of the key findings\n"
                f"3. **Introduction**: Context and importance of the research topic\n"
                f"4. **Detailed Findings**: Separate sections for each major finding/theme, "
                f"   with supporting evidence and analysis.\n"
                f"5. **Key Takeaways**: Bullet points of the most important conclusions\n\n"
            ) +
            f"Citations: put the source number in brackets, e.g. [3], at the end of every "
            f"sentence that states a fact, statistic or finding. Cite only numbers from the "
            f"source list above, and only when that source says it. Do NOT write a References "
            f"section; it is added automatically from the real sources.\n\n"
            f"Numbers: never state a statistic, percentage or figure unless it appears in a "
            f"source excerpt above. If the sources give no number, describe the effect in "
            f"words instead (e.g. 'substantially reduces' rather than 'reduces by 40%').\n\n"
            f"Use proper Markdown formatting: headers (##), bullet points, bold text, "
            f"and blockquotes for important quotes. Make the report engaging and "
            f"accessible to a general audience while maintaining academic rigor."
        ),
        expected_output=(
            "A complete Markdown research report with:\n"
            "- A compelling title (# heading)\n"
            "- Executive Summary\n"
            "- Introduction with context\n"
            "- 3-5 detailed finding sections (## headings) WITH inline citations e.g. [1], [2]\n"
            "- Key Takeaways as bullet points\n"
            "- No References section\n"
            "- Proper Markdown formatting throughout\n"
            "- Approximately 1500-2500 words"
        ),
        agent=agent,
    )


def create_revision_task(agent, unsupported, source_index):
    """Fix only the flagged sentences. The model returns one replacement line per
    sentence and code swaps them in (see apply_revisions), so the rest of the
    report cannot change. An earlier version asked for the whole report back and
    the model cut it from ~2,000 to ~700 words."""
    listed = "\n".join(f"{i}. {c['raw'].strip()}" for i, c in enumerate(unsupported, 1))
    return Task(
        description=(
            f"A fact-checker found that these report sentences are NOT supported by the "
            f"sources they cite:\n{listed}\n\n"
            f"{UNTRUSTED_NOTE}\n\nSources you may cite (use ONLY these ids):\n{source_index}\n\n"
            f"Rewrite each sentence so it says only what a source supports, and cite that "
            f"source as [n]. Drop any number that no source excerpt states. If no source "
            f"supports the sentence at all, answer DELETE for it.\n"
            f"Answer with one line per sentence and nothing else, in the form:\n"
            f"1: <rewritten sentence with [n]>\n2: DELETE"
        ),
        expected_output="One line per sentence number: '<number>: <rewritten sentence>' or '<number>: DELETE'.",
        agent=agent,
    )


REVISION_LINE = re.compile(r"^\s*(\d+)\s*[:.)]\s*(.+?)\s*$", re.M)


def apply_revisions(draft: str, unsupported: list[dict], answer: str) -> tuple[str, int]:
    """Swap each flagged sentence for its replacement. Returns (draft, changed)."""
    replacements = {int(n): text for n, text in REVISION_LINE.findall(answer)}
    changed = 0
    for i, claim in enumerate(unsupported, 1):
        new = replacements.get(i)
        if not new or claim["raw"] not in draft:
            continue
        new = "" if new.strip().upper().startswith("DELETE") else new.strip()
        draft = draft.replace(claim["raw"], new, 1)
        changed += 1
    return re.sub(r"[ \t]{2,}", " ", draft), changed
