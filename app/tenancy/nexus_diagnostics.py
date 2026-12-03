"""Credential-safe runtime events for a single Nexus browser authorization."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
from time import monotonic
from uuid import uuid4


logger = logging.getLogger(__name__)
_current_trace = ContextVar("nexus_authorization_trace", default=None)


@dataclass
class AuthorizationTrace:
    request_id: str
    route: str
    started: float = field(default_factory=monotonic)
    classification: str | None = None
    grant_ref: str | None = None
    rejection: tuple[str, str, dict] | None = None

    def emit(self, event, stage, reason_code, *, outcome, **fields):
        # Call sites supply constants and derived values only. Never put request
        # headers, payloads, URLs, identities or exception text in these events.
        payload = {
            "request_id": self.request_id,
            "route": self.route,
            "consumer_environment": self.classification,
            "grant_ref": self.grant_ref,
            "elapsed_ms": round((monotonic() - self.started) * 1000, 1),
            "stage": stage,
            "reason_code": reason_code,
            "outcome": outcome,
            **fields,
        }
        level = logging.WARNING if event == "nexus.authorization.result" and outcome != "allow" else logging.INFO
        logger.log(level, "%s %s", event, json.dumps(payload, separators=(",", ":")))

    def finish(self, outcome):
        default_reason = "authorized" if outcome == "allow" else "unexpected_error"
        stage, reason, fields = self.rejection or ("authorization", default_reason, {})
        self.emit("nexus.authorization.result", stage, reason, outcome=outcome, **fields)


@contextmanager
def authorization_trace(request):
    # FastAPI's registered route template excludes user-supplied URL segments.
    route = getattr(request.scope.get("route"), "path", None) if request is not None else None
    trace = AuthorizationTrace(uuid4().hex, route or "unknown")
    previous = _current_trace.set(trace)
    try:
        yield trace
    finally:
        _current_trace.reset(previous)


def event(stage, reason_code, *, outcome="pass", **fields):
    trace = _current_trace.get()
    if trace is None:
        return
    if outcome == "reject" and trace.rejection is None:
        trace.rejection = (stage, reason_code, fields)
    trace.emit("nexus.authorization.stage", stage, reason_code, outcome=outcome, **fields)


def correlate_grant(grant_id):
    trace = _current_trace.get()
    if trace is not None:
        trace.grant_ref = sha256(grant_id.encode("utf-8")).hexdigest()[:16]
