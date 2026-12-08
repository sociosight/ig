"""Exact backend byte ranges against mocked private storage transports."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from ig_storage import ByteRange, DriveClient, GoogleDriveConfig, GoogleDriveStore, LocalConfig, LocalStore
from ig_storage import StorageRouter, VercelBlobConfig, VercelBlobStore


def partial(chunks, *, status=206, content_range="bytes 3-7/12"):
    response = MagicMock()
    response.status_code = status
    response.headers = {"Content-Range": content_range}
    response.iter_content.return_value = iter(chunks)
    response.__enter__.return_value = response
    return response


class StorageRanges(unittest.TestCase):
    def test_local_range_seeks_and_limits_reads(self):
        with TemporaryDirectory() as directory:
            store = LocalStore(LocalConfig(Path(directory)))
            uri = store.put_bytes(filename="original", data=b"abcdefghijkl")
            router = StorageRouter({"file": store}, write_store=store)
            self.assertEqual(list(router.iter_range(uri, ByteRange(3, 8, 12), chunk_size=2)), [b"de", b"fg", b"h"])
            with self.assertRaisesRegex(RuntimeError, "size changed"):
                list(router.iter_range(uri, ByteRange(3, 8, 13)))

    def test_blob_range_targets_only_bound_private_store_and_streams(self):
        store = VercelBlobStore(VercelBlobConfig(token="vercel_blob_rw_StoreABC_fixture"))
        response = partial([b"de", b"fg", b"h"])
        with patch("ig_storage.backends.vercel_blob.requests.get", return_value=response) as get, patch(
            "ig_storage.backends.vercel_blob.get", side_effect=AssertionError("Full read"),
        ):
            stream = store.iter_range("vercel-blob:///preview/original", ByteRange(3, 8, 12), chunk_size=2)
            self.assertEqual(next(stream), b"de")
            stream.close()
        get.assert_called_once_with("https://StoreABC.private.blob.vercel-storage.com/preview/original",
            headers={"Authorization": "Bearer vercel_blob_rw_StoreABC_fixture", "Range": "bytes=3-7",
                     "Accept-Encoding": "identity"}, stream=True, allow_redirects=False, timeout=30)
        response.iter_content.assert_called_once_with(chunk_size=2)
        response.__exit__.assert_called_once()

    def test_blob_rejects_upstream_full_response_wrong_range_and_truncation(self):
        store = VercelBlobStore(VercelBlobConfig(token="vercel_blob_rw_StoreABC_fixture"))
        for response in (partial([b"abcdefghijkl"], status=200),
                         partial([b"defgh"], content_range="bytes 4-8/12"),
                         partial([b"de"])):
            with self.subTest(response=response.headers), patch(
                "ig_storage.backends.vercel_blob.requests.get", return_value=response,
            ), self.assertRaises(RuntimeError):
                list(store.iter_range("vercel-blob:///preview/original", ByteRange(3, 8, 12)))
            response.__exit__.assert_called_once()

    def test_drive_fetches_the_same_partial_representation_with_authorized_media_call(self):
        client = DriveClient("fixture-token")
        store = GoogleDriveStore(GoogleDriveConfig("archive", None), client=client)
        response = partial([b"def", b"gh"])
        with patch("ig_storage.backends.drive_client.requests.request", return_value=response) as request:
            self.assertEqual(b"".join(store.iter_range("gdrive://archive/file", ByteRange(3, 8, 12))), b"defgh")
        request.assert_called_once_with("GET", "https://www.googleapis.com/drive/v3/files/file",
            headers={"Authorization": "Bearer fixture-token", "Range": "bytes=3-7", "Accept-Encoding": "identity"},
            timeout=60, allow_redirects=False, params={"alt": "media"}, stream=True)
        response.close.assert_called_once()
