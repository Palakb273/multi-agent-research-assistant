from crewai import Agent, Task
from backend.config import get_llm
from backend.tools.web_search import WebSearchTool


def create_search_agent():
    # The search tool is always attached. If no provider works, the tool raises
    # instead of letting the agent quietly answer from model memory.
    return Agent(
        role="Research Search Specialist",
        goal=(
            "Execute web searches for each research sub-task provided by the "
            "Planner. Find the most relevant, credible, and recent sources for "
            "each sub-task. Prioritize academic papers, reputable news outlets, "
            "and official reports."
        ),
        backstory=(
            "You are a skilled research librarian and information specialist. "
            "You know how to craft precise search queries that surface the most "
            "relevant and authoritative sources. You can quickly evaluate source "
            "credibility and relevance."
        ),
        verbose=True,
        allow_delegation=False,
        llm=get_llm("search"),
        tools=[WebSearchTool()],
        max_iter=6,  # one search per sub-task plus a final answer; keeps the prompt under free-tier token limits
    )


def create_search_task(agent, planner_output):
    """
    Creates the search task based on the Planner's output.

    WHY we pass planner_output as context:
    The Search Agent needs to know what sub-tasks to search for. By including
    the Planner's output directly in the task description, the Search Agent
    can parse the sub-tasks and craft appropriate queries.
    """
    return Task(
        description=(
            f"Based on the research plan below, conduct web searches to find "
            f"relevant, high-quality sources for each sub-task.\n\n"
            f"Research Plan:\n{planner_output}\n\n"
            f"For each sub-task:\n"
            f"1. Use the search tool to find relevant articles and sources\n"
            f"2. Collect at least 2-3 sources per sub-task\n"
            f"3. Include the source title, URL, and a content summary\n\n"
            f"Focus on finding diverse, credible sources. Prefer recent "
            f"publications (last 2-3 years) when available."
        ),
        expected_output=(
            "A structured list of sources organized by sub-task:\n\n"
            "## Sub-task 1: [title]\n"
            "- Source 1: [title] | [url] | [key content summary]\n"
            "- Source 2: [title] | [url] | [key content summary]\n\n"
            "## Sub-task 2: [title]\n"
            "- Source 1: ...\n"
            "(continue for all sub-tasks)"
        ),
        agent=agent,
    )
