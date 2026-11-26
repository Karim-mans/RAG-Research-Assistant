"""The RAG research assistant: a cited research agent, an investigator agent, and the graph joining them.

graph.py builds research → review → investigate for LangGraph Studio and the CLI
(uv run python -m scripts.rag_assistant "question"); steps.py holds those steps. Each agent keeps its
own graph in research_agent/ and investigator_agent/.
"""
