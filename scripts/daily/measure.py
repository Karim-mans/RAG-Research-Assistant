"""What each step of the daily run took: its time, its peak memory and swap, and the least memory and disk space left.

The server is the limit that matters: when its memory and swap run out, the kernel kills the run. The process's own
figures show which step needs the memory, and the machine's shows how close that step came to the limit. The disk is the
other limit: a run builds the new index beside the served one.

A thread samples the figures while the step runs, so a peak shorter than SAMPLE_SECONDS can be missed; for memory the
kernel's own high-water mark also counts, which misses none that set a new record for the run. A figure this system
does not report stays None with the reason beside it, never zero, and nothing here can fail a step.
"""

from contextlib import contextmanager
from pathlib import Path
import resource
import shutil
import sys
from threading import Event, Thread
from time import perf_counter

import psutil

SAMPLE_SECONDS = 0.5
LINUX = sys.platform == "linux"
# What `measured` adds to a step's entry.
MEASUREMENTS = ("seconds", "peak_memory_bytes", "peak_swap_bytes", "least_free_bytes", "least_disk_bytes", "unread")


class NotReported(Exception):
    """This system has no such figure; the message says why."""


def process_memory():
    return psutil.Process().memory_info().rss


def process_swap():
    if not LINUX:
        raise NotReported("macOS does not report the swap of one process")
    # psutil would add it up over every mapping, which is slow for a process this size.
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmSwap:"):
            return int(line.split()[1]) * 1024
    raise NotReported("the kernel does not report the swap of a process")


def machine_free():
    """Memory the machine could still hand out, RAM and swap together."""
    if not LINUX:
        raise NotReported("macOS adds swap as it needs it, so there is no fixed limit to measure against")
    return psutil.virtual_memory().available + psutil.swap_memory().free


def high_water():
    """The most memory this process has held since it started."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak * 1024 if LINUX else peak


def machine():
    """The machine's memory and swap, which the steps' figures are read against."""
    try:
        return {"memory_bytes": psutil.virtual_memory().total,
                "swap_bytes": psutil.swap_memory().total if LINUX else None}
    except Exception:
        return {"memory_bytes": None, "swap_bytes": None}


class Sampler:
    """Keeps the worst value seen of each figure, and why one could not be read."""

    def __init__(self, folder):
        self.folder = folder
        self.worst = {}
        self.unread = {}
        self.stop = Event()

    def disk_free(self):
        return shutil.disk_usage(self.folder).free

    def sample(self):
        for name, read, pick in (("peak_memory_bytes", process_memory, max), ("peak_swap_bytes", process_swap, max),
                                 ("least_free_bytes", machine_free, min), ("least_disk_bytes", self.disk_free, min)):
            try:
                value = read()
            except NotReported as error:
                self.unread[name] = str(error)
            except Exception as error:
                self.unread[name] = f"{type(error).__name__}: {error}"
            else:
                self.worst[name] = pick(value, self.worst.get(name, value))

    def keep_sampling(self):
        while not self.stop.wait(SAMPLE_SECONDS):
            self.sample()

    def figures(self):
        missing = {name: reason for name, reason in self.unread.items() if name not in self.worst}
        return {**self.worst, **dict.fromkeys(missing), **({"unread": missing} if missing else {})}


@contextmanager
def measured(entry, folder):
    """Add to a step's entry how long the block took and its figures, also when the block raises. The disk is the one
    that holds the folder."""
    sampler, thread = Sampler(folder), None
    started, high_before = perf_counter(), high_water()
    sampler.sample()
    try:
        thread = Thread(target=sampler.keep_sampling, daemon=True)
        thread.start()
    except RuntimeError:  # no thread to be had: the samples before and after the step still count
        thread = None
    try:
        yield
    finally:
        sampler.stop.set()
        if thread:
            thread.join()
        sampler.sample()
        if high_water() > high_before:
            sampler.worst["peak_memory_bytes"] = max(high_water(), sampler.worst.get("peak_memory_bytes", 0))
        entry["seconds"] = round(perf_counter() - started, 2)
        entry.update(sampler.figures())
