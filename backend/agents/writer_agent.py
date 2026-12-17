from crewai import Agent, Task
from backend.config import get_llm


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


def create_writer_task(agent, research_query, analysis_output, source_index):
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
            f"Sources you may cite (use ONLY these numbers):\n{source_index}\n\n"
            f"Your report should follow this structure:\n"
            f"1. **Title**: A compelling, descriptive title\n"
            f"2. **Executive Summary**: A 2-3 paragraph overview of the key findings\n"
            f"3. **Introduction**: Context and importance of the research topic\n"
            f"4. **Detailed Findings**: Separate sections for each major finding/theme, "
            f"   with supporting evidence and analysis.\n"
            f"5. **Key Takeaways**: Bullet points of the most important conclusions\n\n"
            f"Citations: put the source number in brackets, e.g. [3], at the end of every "
            f"sentence that states a fact, statistic or finding. Cite only numbers from the "
            f"source list above, and only when that source says it. Do NOT write a References "
            f"section; it is added automatically from the real sources.\n\n"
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


def create_revision_task(agent, draft, unsupported, source_index):
    """Fix only the sentences the verifier flagged, using any sources (including
    the critic's follow-up results). Everything else stays as written."""
    listed = "\n".join(f"- {c['raw']}" for c in unsupported)
    return Task(
        description=(
            f"Here is a research report draft:\n\n{draft}\n\n"
            f"A fact-checker found that these sentences are NOT supported by the sources "
            f"they cite:\n{listed}\n\n"
            f"Sources you may cite (use ONLY these numbers):\n{source_index}\n\n"
            f"Return the full report with only those sentences fixed. For each one: if a "
            f"source above supports it, cite that source number instead; otherwise rewrite "
            f"it so it says only what a source supports, or remove it. Keep every other "
            f"sentence, heading and citation exactly as it is. Do NOT add a References section."
        ),
        expected_output="The full revised Markdown report, without a References section.",
        agent=agent,
    )
