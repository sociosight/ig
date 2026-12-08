"""Validate an upstream partial response before exposing object bytes."""
from ..contracts import ByteRange


def iter_range_response(response, byte_range: ByteRange, chunk_size: int):
    headers = response.headers
    if (response.status_code != 206 or headers.get("Content-Range") != byte_range.content_range
        or headers.get("Content-Encoding", "identity").lower() != "identity"
        or headers.get("Content-Length", str(byte_range.length)) != str(byte_range.length)):
        raise RuntimeError("Invalid Artifact storage range response")
    remaining = byte_range.length
    for chunk in response.iter_content(chunk_size=chunk_size):
        remaining -= len(chunk)
        if remaining < 0:
            raise RuntimeError("Invalid Artifact storage range length")
        if chunk:
            yield chunk
    if remaining:
        raise RuntimeError("Incomplete Artifact storage range")
