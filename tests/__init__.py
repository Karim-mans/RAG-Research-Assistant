"""Keep the whole suite offline, whatever .env contains.

Python imports this package before any test module when the suite runs with
`uv run python -m unittest discover -s tests -t .`. Values that already exist win over .env, both for
python-dotenv and DeepEval's loader, so empty keys here stop any trace or provider call leaving the
machine. Tests that need a key patch in a dummy one.
"""

import os

os.environ.update({
    "LANGSMITH_TRACING": "false", "LANGSMITH_TRACING_V2": "false",
    "LANGCHAIN_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
    "LANGSMITH_API_KEY": "", "LANGCHAIN_API_KEY": "",
    "OPENAI_API_KEY": "", "COHERE_API_KEY": "", "EIA_API_KEY": "", "BEA_API_KEY": "",
    # No model gateway: calls would otherwise go to the one .env names.
    "RAG_GATEWAY_URL": "", "RAG_GATEWAY_KEY": "",
    # DeepEval would otherwise read .env itself on import and send usage telemetry.
    "DEEPEVAL_DISABLE_DOTENV": "1", "DEEPEVAL_TELEMETRY_OPT_OUT": "1",
    # The scope check is a model call; tests of it pass a fake check to run_question instead.
    "RAG_SCOPE_CHECK": "off",
})
