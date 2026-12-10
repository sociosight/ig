"""Bounded process-local admission for interactive synchronous requests."""
from contextlib import contextmanager
from hashlib import sha256
from threading import Lock
from time import monotonic

MAX_ACTIVE = 8
MAX_RECENT = 2048
KEY_TTL_SECONDS = 300


class TextAdmissionError(Exception):
    pass


class TextAdmission:
    def __init__(self):
        self._lock = Lock()
        self._active: set[tuple[str, str]] = set()
        self._recent: dict[tuple[str, str, bytes], float] = {}

    @contextmanager
    def reserve(self, owner: tuple[str, str], key: str):
        identity = (*owner, sha256(key.encode("ascii")).digest())
        with self._lock:
            now = monotonic()
            # Expirations are inserted in completion order.
            while self._recent:
                oldest = next(iter(self._recent))
                if self._recent[oldest] > now:
                    break
                del self._recent[oldest]
            if identity in self._recent:
                raise TextAdmissionError("duplicate_submission")
            if owner in self._active:
                raise TextAdmissionError("generation_in_progress")
            if len(self._active) >= MAX_ACTIVE or len(self._recent) + len(self._active) >= MAX_RECENT:
                raise TextAdmissionError("admission_busy")
            self._active.add(owner)
        try:
            yield
        finally:
            with self._lock:
                self._active.remove(owner)
                self._recent[identity] = monotonic() + KEY_TTL_SECONDS
