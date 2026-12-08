"""HTTP delivery policy for immutable private Artifacts."""
from itertools import chain
import re

from anyio import CancelScope
from fastapi.responses import StreamingResponse
from ig_storage import ByteRange
from starlette.concurrency import run_in_threadpool


class UnsatisfiableRange(ValueError):
    pass


def resolve_range(header: str | None, size: int) -> ByteRange | None:
    # Ignore invalid syntax, unsupported units and multipart requests. A valid
    # single range with no overlapping bytes gets a 416 instead.
    if header is None:
        return None
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.IGNORECASE)
    if match is None or not any(match.groups()):
        return None
    first, last = match.groups()
    if first:
        first = first.lstrip("0") or "0"
    if last:
        last = last.lstrip("0") or "0"
    if first and last and (len(first), first) > (len(last), last):
        return None

    def capped(digits):
        # Offset numerals can exceed machine and Python conversion limits.
        return min(int(digits), size) if len(digits) <= len(str(size)) else size

    if first:
        start, stop = capped(first), min(size, capped(last) + 1) if last else size
    else:
        start, stop = size - capped(last), size
    if start >= stop:
        raise UnsatisfiableRange
    return ByteRange(start, stop, size)


class ArtifactContentResponse(StreamingResponse):
    def __init__(self, stream, first, **kwargs):
        self.stream = stream
        super().__init__(chain((first,), stream), **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A browser can abandon a range as soon as the user seeks again.
            # Close the owned upstream stream even when Starlette cancels a send.
            close = getattr(self.stream, "close", None)
            if close is not None:
                with CancelScope(shield=True):
                    await run_in_threadpool(close)
