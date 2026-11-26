"""Answer research questions from the indexed archive with a cited LangGraph agent.

Call ask() for one question, run uv run python -m scripts.research_agent in a terminal, or open the
graphs in studio.py with LangGraph Studio. The graph itself is built in agent.py.
"""

from .runner import ask

__all__ = ["ask"]
