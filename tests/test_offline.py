import os
import unittest
from unittest.mock import patch

from langsmith import tracing_context


class OfflineSuiteTest(unittest.TestCase):
    def test_suite_cannot_trace_or_reach_providers(self):
        # Both of these read .env on import; neither may switch tracing on or supply a key.
        import deepeval  # noqa: F401
        import scripts.rag_assistant.research_agent.utils.models  # noqa: F401
        from langsmith.utils import tracing_is_enabled

        self.assertIn("tests", __name__.split("."),
                      "Run the suite with `uv run python -m unittest discover -s tests -t .` so tests/__init__.py applies.")
        self.assertFalse(tracing_is_enabled())
        for key in ("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY", "OPENAI_API_KEY", "COHERE_API_KEY", "EIA_API_KEY", "BEA_API_KEY"):
            self.assertFalse(os.environ.get(key), key)
        self.assertEqual(os.environ.get("RAG_SCOPE_CHECK"), "off")  # the scope check's model call

    def test_summary_export_follows_the_setting_inside_a_content_boundary(self):
        from scripts import monitoring

        # Studio and the CLI wrap the whole graph in a disabled context to keep content out of traces.
        configured = lambda ctx=None: ctx is not None  # noqa: E731 - tracing on in settings, off in context
        for setting, exported in ((configured, True), (lambda ctx=None: False, False)):
            with self.subTest(exported=exported), tracing_context(enabled=False, parent=False), \
                 patch.object(monitoring, "tracing_is_enabled", side_effect=setting), \
                 patch.object(monitoring, "trace") as hosted, self.assertLogs(monitoring.logger):
                with monitoring.agent_run("test") as run:
                    pass
            if exported:
                hosted.assert_called_once_with("research_agent.summary", inputs={}, run_id=run.run_id)
            else:
                hosted.assert_not_called()
