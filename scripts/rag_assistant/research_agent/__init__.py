"""Answer research questions from the indexed archive with a cited LangGraph agent.

Call run_question() for one question; it returns the run's saved run. The graph itself is built in agent.py.
To ask with review and investigation, use the rag_assistant graph in ../graph.py from the CLI or LangGraph Studio.
"""

from .runner import run_question

__all__ = ["run_question"]
