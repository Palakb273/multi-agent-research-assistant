
from crewai import Agent, Task
from pydantic import BaseModel, Field
from backend.config import get_llm
from backend.tools.safety import UNTRUSTED_NOTE


def create_analyzer_agent():
    return Agent(
        role="Senior Research Analyst",
        goal=(
            "Analyze the collected research sources to extract key insights, "
            "identify patterns and themes, note contradictions, and create a "
            "comprehensive analysis that synthesizes information across all sources."
        ),
        backstory=(
            "You are a PhD-level research analyst with expertise in synthesizing "
            "information from multiple sources. You excel at identifying patterns, "
            "drawing connections between disparate pieces of information, and "
            "separating well-supported claims from speculation. Your analyses "
            "are thorough, balanced, and insightful."
        ),
        verbose=True,
        allow_delegation=False,
        llm=get_llm("analyzer"),
    )


class ChartPoint(BaseModel):
    label: str
    value: float


class ChartData(BaseModel):
    chart_title: str = Field(description="Short chart title with the unit, e.g. 'UPI monthly transactions (billions)'")
    chart_data: list[ChartPoint] = Field(
        default_factory=list, max_length=8,
        description="3-8 comparable numbers in the same unit. Empty list if the analysis has none.",
    )


def create_analyzer_task(agent, search_output):
    return Task(
        description=(
            f"Analyze the following research sources and extract meaningful insights:\n\n"
            f"{UNTRUSTED_NOTE}\n\nSources (cite them as [n] using the source id):\n{search_output}\n\n"
            f"Your analysis should:\n"
            f"1. Identify the 3-5 most important findings across all sources\n"
            f"2. Find common themes and patterns\n"
            f"3. Note any contradictions or debates between sources\n"
            f"4. Extract specific data points, statistics, or metrics\n"
            f"5. Assess the overall quality and credibility of the information\n"
            f"6. Identify any gaps in the research that need further investigation\n\n"
            f"Be thorough but concise. Cite sources as [n]."
        ),
        expected_output=(
            "Markdown with sections: ## Key Findings, ## Common Themes, "
            "## Contradictions & Debates, ## Key Data Points, ## Research Gaps, "
            "## Source Quality Assessment."
        ),
        agent=agent,
    )


def create_chart_task(agent, analysis_text):
    # A separate small structured call. Asking for one long markdown answer and a
    # ```json block (found by regex) silently lost the chart when the model forgot;
    # packing the whole analysis into JSON made the small model fail to produce
    # valid JSON. Extracting only the numbers keeps the JSON small and reliable.
    return Task(
        description=(
            f"From this analysis, pick 3-8 comparable numeric data points in the same unit "
            f"that would make a useful chart. Use only numbers stated in the text; never "
            f"invent them. Return an empty list if there are none.\n\n{analysis_text}"
        ),
        expected_output="A chart title and the data points.",
        output_pydantic=ChartData,
        agent=agent,
    )
