"""A run's progress as the page sees it: step names and safe labels, never evidence, prompts or model text.

`Progress` is a callback on the research graph. Each time one of its nodes starts, it adds a step to the run's
`Channel`: a search with the publisher and months of each part, reading a passage, or checking quotes. On the
assistant graph run for feedback, it adds the investigation and the retry. Labels
are taken only from fixed vocabularies (publisher IDs mapped to their names, months as YYYY-MM); the search
query, the passages and the draft answer are model or archive text and are left out.
"""

from collections import deque
import re
import threading

from langchain_core.callbacks import BaseCallbackHandler

from scripts.sources.publishers import PUBLISHERS

MONTH = re.compile(r"\d{4}-\d{2}")
# Waits are bounded so a stream can send a keep-alive while the run is still thinking.
KEEP_ALIVE_SECONDS = 15
# The streams that may follow one run at once. Each waits on one of the API's 40 worker threads, which every other
# request needs too, so the runs at work (RAG_API_MAX_RUNS) times this must stay well under 40.
MAX_STREAMS = 5


class Channel:
    """The progress events of one run, which up to MAX_STREAMS streams can follow until the run closes it."""

    def __init__(self):
        self.events = []
        self.streams = deque(maxlen=MAX_STREAMS)  # a new one pushes out the oldest
        self.closed = False
        self.changed = threading.Condition()

    def add(self, event):
        with self.changed:
            self.events.append(event)
            self.changed.notify_all()

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify_all()

    def follow(self, timeout=KEEP_ALIVE_SECONDS):
        """Yield every event from the first, then None after each quiet `timeout`, until the run is closed or
        MAX_STREAMS newer streams follow it. So a visitor who reloads the page is never refused for the streams the
        reloads left behind, and one who opens many holds no more threads."""
        seen, stream = 0, object()
        with self.changed:
            self.streams.append(stream)
            self.changed.notify_all()
        try:
            while True:
                with self.changed:
                    if stream not in self.streams:
                        return
                    if seen == len(self.events) and not self.closed:
                        self.changed.wait(timeout)
                    new, closed = self.events[seen:], self.closed
                seen += len(new)
                yield from new
                if closed and not new:
                    return
                if not new:
                    yield None
        finally:
            with self.changed:
                if stream in self.streams:
                    self.streams.remove(stream)


class StopWhenTakenOff(BaseCallbackHandler):
    """Ask a steady WithheldText (scripts.sources.permissions) before each model call, so feedback's investigation and
    retry stop, unsent, once text they may have read is taken off the site."""

    raise_error = True

    def __init__(self, withheld):
        self.withheld = withheld

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self.withheld()


class Progress(BaseCallbackHandler):
    """Turn the research graph's node starts into progress events on a channel."""

    def __init__(self, channel):
        self.channel = channel

    def on_chain_start(self, serialized, inputs, *, metadata=None, **kwargs):
        # Inner runnables inherit the node's metadata; only the node itself carries its own name.
        node = (metadata or {}).get("langgraph_node")
        if node is None or kwargs.get("name") != node:
            return
        event = step_event(node, inputs)
        if event:
            self.channel.add(event)


def step_event(node, state):
    if node == "search":
        return {"step": "search", "searches": [_search_label(part) for part in _search_parts(state)]}
    if node == "read":
        return {"step": "read"}
    if node == "finish":
        return {"step": "check"}
    # The assistant graph's steps after a visitor's feedback (api/app.py runs it with this callback too).
    if node == "investigate":
        return {"step": "investigate"}
    if node == "research":
        return {"step": "retry"}
    return None  # the model choosing its next step is not shown


def _search_parts(state):
    try:
        args = state["messages"][-1].tool_calls[0]["args"]
    except (KeyError, IndexError, AttributeError, TypeError):
        return []
    # The first search lists the question's parts; later searches are one part.
    parts = args.get("parts") if isinstance(args.get("parts"), list) else [args]
    return [part for part in parts if isinstance(part, dict)]


def _search_label(part):
    source_id = part.get("source_id")
    months = part.get("reference_months") or []
    return {"publisher": PUBLISHERS.get(source_id) if isinstance(source_id, str) else None,
            "months": [month for month in months if isinstance(month, str) and MONTH.fullmatch(month)]}
