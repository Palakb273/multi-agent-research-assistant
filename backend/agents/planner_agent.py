from crewai import Agent, Task
from backend.config import get_llm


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


def create_planner_task(agent, research_query):
    return Task(
        description=(
            f"Analyze the following research question and break it down into "
            f"3-5 focused sub-tasks that a research team should investigate:\n\n"
            f"Research Question: {research_query}\n\n"
            f"For each sub-task, provide:\n"
            f"1. A clear, specific title\n"
            f"2. A brief description of what to investigate\n"
            f"3. Suggested search queries to find relevant information\n\n"
            f"Make sure the sub-tasks collectively cover the topic comprehensively "
            f"without significant overlap."
        ),
        expected_output=(
            "A numbered list of 3-5 research sub-tasks, each with:\n"
            "- Title: [specific sub-task title]\n"
            "- Description: [what to investigate]\n"
            "- Search Queries: [2-3 suggested search queries]\n"
        ),
        agent=agent,
    )
