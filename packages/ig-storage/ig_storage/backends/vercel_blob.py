from collections.abc import Iterator
import re
from urllib.parse import quote
from uuid import uuid4

import requests
from vercel.blob import BlobNotFoundError, delete, get, head, put

from ..config import VercelBlobConfig
from ..contracts import ByteRange, PutResultMixin, StorageCapabilities, validate_chunk_size
from ..locator import parse_locator
from ..result import ObjectStat
from .http_range import iter_range_response

SCHEME = "vercel-blob"


class VercelBlobStore(PutResultMixin):
    # The pinned Python SDK buffers get() before returning content.
    capabilities = StorageCapabilities(streaming_read=False, resumable_write=False, provider_checksum=False)

    def __init__(self, config: VercelBlobConfig):
        self.config = config

    def _token(self) -> str:
        if not self.config.token:
            raise RuntimeError("Blob storage credentials are missing")
        return self.config.token

    def put_bytes(self, *, filename: str, data: bytes) -> str:
        key = f"{self.config.prefix.rstrip('/')}/{uuid4().hex}"
        result = put(key, data, access="private", add_random_suffix=True, token=self._token())
        return f"{SCHEME}:///{result.pathname}"

    def exists(self, storage_uri: str) -> bool:
        return self.stat(storage_uri) is not None

    def stat(self, storage_uri: str) -> ObjectStat | None:
        pathname = self._to_pathname(storage_uri)
        try:
            result = head(pathname, token=self._token())
        except BlobNotFoundError:
            return None
        return ObjectStat(size_bytes=result.size, content_type=result.content_type, etag=getattr(result, "etag", None))

    def iter_bytes(self, storage_uri: str, *, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        validate_chunk_size(chunk_size)
        pathname = self._to_pathname(storage_uri)
        options = {"timeout": self.config.read_timeout} if self.config.read_timeout is not None else {}
        result = get(pathname, access="private", use_cache=False, token=self._token(), **options)
        content = result.content
        for offset in range(0, len(content), chunk_size):
            yield content[offset:offset + chunk_size]

    def iter_range(self, storage_uri: str, byte_range: ByteRange, *, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        validate_chunk_size(chunk_size)
        pathname = self._to_pathname(storage_uri)
        token = self._token()
        # Match the SDK's private endpoint convention. Never forward the storage
        # token to a URL from a locator, on redirects, or outside this store.
        parts = token.split("_", 4)
        if len(parts) < 5 or not re.fullmatch(r"[a-zA-Z0-9-]+", parts[3]):
            raise RuntimeError("Invalid Blob storage credentials")
        url = f"https://{parts[3]}.private.blob.vercel-storage.com/{quote(pathname, safe='/')}"
        try:
            with requests.get(url, headers={"Authorization": f"Bearer {token}",
                    "Range": byte_range.request_header, "Accept-Encoding": "identity"},
                    stream=True, allow_redirects=False, timeout=self.config.read_timeout or 30) as response:
                if response.status_code == 404:
                    raise FileNotFoundError("Artifact storage object is missing")
                yield from iter_range_response(response, byte_range, chunk_size)
        except requests.RequestException:
            raise RuntimeError("Blob storage read failed") from None

    @staticmethod
    def _to_pathname(storage_uri: str) -> str:
        parsed = parse_locator(storage_uri)
        pathname = parsed.path.lstrip("/")
        if (parsed.scheme != SCHEME or not pathname or parsed.netloc or parsed.query or parsed.fragment
            or pathname.startswith(("http://", "https://")) or ".." in pathname.split("/")):
            raise ValueError("Invalid Blob artifact locator")
        return pathname

    def delete(self, storage_uri: str) -> None:
        pathname = self._to_pathname(storage_uri)
        try:
            delete(pathname, token=self._token())
        except BlobNotFoundError:
            pass
        except Exception:
            raise RuntimeError("Blob artifact deletion failed") from None
