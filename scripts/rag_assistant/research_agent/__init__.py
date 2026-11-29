"""Answer research questions from the indexed archive with a cited LangGraph agent.

Call ask() for one question. The graph itself is built in agent.py. To ask with review and
investigation, use the rag_assistant graph in ../graph.py from the CLI or LangGraph Studio.
"""

from .runner import ask

__all__ = ["ask"]
