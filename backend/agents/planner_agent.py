from crewai import Agent, Task
from typing import Literal

from pydantic import BaseModel, Field

from backend.config import get_llm


class SubTask(BaseModel):
    title: str
    description: str
    search_queries: list[str] = Field(min_length=1, max_length=3)
    # Extra sources beyond the web for this sub-task: "wikipedia" for background
    # and definitions, "arxiv" for scientific or technical research.
    tools: list[Literal["wikipedia", "arxiv"]] = Field(default_factory=list, max_length=2)


class ResearchPlan(BaseModel):
    sub_tasks: list[SubTask] = Field(min_length=1, max_length=5)


def create_planner_agent():
    return Agent(
        role="Senior Research Planner",
        goal=(
            "Break down the user's research question into 3-5 focused, "
            "searchable sub-tasks that together would provide comprehensive "
            "coverage of the topic. Each sub-task should be specific enough "
            "to yield targeted search results."
        ),
        backstory=(
            "You are an expert research methodologist with 20 years of experience "
            "in academic research. You excel at taking broad, complex topics and "
            "decomposing them into well-structured research plans. You understand "
            "that good research starts with good questions — specific, focused, "
            "and collectively exhaustive."
        ),
        verbose=True,
        allow_delegation=False,
        llm=get_llm("planner"),
    )


def create_planner_task(agent, research_query, focus=""):
    return Task(
        description=(
            f"Analyze the following research question and break it down into "
            f"3-5 focused sub-tasks that a research team should investigate:\n\n"
            f"Research Question: {research_query}\n\n"
            f"For each sub-task, provide:\n"
            f"1. A clear, specific title\n"
            f"2. A brief description of what to investigate\n"
            f"3. Suggested search queries to find relevant information\n"
            f"4. Extra sources to search besides the web, if useful: 'wikipedia' for "
            f"background and definitions, 'arxiv' for scientific or technical research. "
            f"Leave it empty when the web is enough (news, products, policy).\n\n"
            f"Make sure the sub-tasks collectively cover the topic comprehensively "
            f"without significant overlap."
            + (f"\n\nThis is a specific type of research. {focus}" if focus else "")
        ),
        expected_output=(
            "3-5 research sub-tasks, each with a specific title, a one-sentence "
            "description of what to investigate, 2 concise web search queries, and any extra "
            "sources (wikipedia, arxiv)."
        ),
        # Structured output: the plan comes back as validated data, so code can
        # run the search queries directly instead of parsing free text.
        output_pydantic=ResearchPlan,
        agent=agent,
    )
