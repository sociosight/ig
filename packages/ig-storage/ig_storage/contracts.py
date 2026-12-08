from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from .result import ObjectStat, StoredObject


@dataclass(frozen=True)
class StorageCapabilities:
    streaming_read: bool
    resumable_write: bool
    provider_checksum: bool


@dataclass(frozen=True)
class ByteRange:
    """A nonempty half-open slice of a known-size object."""
    start: int
    stop: int
    total: int

    def __post_init__(self):
        if not 0 <= self.start < self.stop <= self.total:
            raise ValueError("Invalid storage byte range")

    @property
    def length(self) -> int:
        return self.stop - self.start

    @property
    def request_header(self) -> str:
        return f"bytes={self.start}-{self.stop - 1}"

    @property
    def content_range(self) -> str:
        return f"bytes {self.start}-{self.stop - 1}/{self.total}"


class ByteStore(Protocol):
    def put_bytes(self, *, filename: str, data: bytes) -> str: ...
    def exists(self, storage_uri: str) -> bool: ...
    def iter_bytes(self, storage_uri: str, *, chunk_size: int = 64 * 1024) -> Iterator[bytes]: ...
    def delete(self, storage_uri: str) -> None: ...


class ObjectStore(ByteStore, Protocol):
    @property
    def capabilities(self) -> StorageCapabilities: ...

    def put(self, *, filename: str, data: bytes) -> StoredObject: ...

    def stat(self, storage_uri: str) -> ObjectStat | None: ...

    def iter_range(self, storage_uri: str, byte_range: ByteRange, *, chunk_size: int = 64 * 1024) -> Iterator[bytes]: ...


class PutResultMixin:
    def put_bytes(self, *, filename: str, data: bytes) -> str:
        raise NotImplementedError

    def put(self, *, filename: str, data: bytes) -> StoredObject:
        return StoredObject(self.put_bytes(filename=filename, data=data), len(data))


def validate_chunk_size(chunk_size: int) -> None:
    if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size <= 0:
        raise ValueError("Storage chunk size must be a positive integer")
