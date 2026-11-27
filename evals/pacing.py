"""Space out research-agent runs so a Cohere trial key stays under its rate limit."""

from threading import Lock
from time import monotonic, sleep

from scripts.rag_assistant.research_agent.utils.nodes import MAX_RETRIEVALS

# A Cohere trial key allows 10 calls a minute, and an agent run reranks at most once per search, plus one
# open search when it is about to give up after filtered searches. Starting runs this many seconds apart
# keeps any minute under the limit. Use a pace of 0 with a production key.
TRIAL_PACE = 60 * (MAX_RETRIEVALS + 1) / 10 + 1


class Pacer:
    """Start runs at least `seconds` apart, also when several threads collect answers at once."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.last = None
        self.lock = Lock()

    def wait(self):
        # Holding the lock while sleeping is the point: the next run starts only after this slot.
        with self.lock:
            if self.last is not None:
                sleep(max(0.0, self.seconds - (monotonic() - self.last)))
            self.last = monotonic()
