"""Authenticated delivery and recovery using real H.264/AAC MP4 fixtures."""
from fractions import Fraction
from hashlib import sha256
from io import BytesIO, RawIOBase
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import av
from PIL import Image
from sqlalchemy import func, select

from app.artifacts import previews, service, video_recovery
from app.core.time import utc_now
from app.db.models import Artifact, ArtifactPreview, Job
from ig_core.artifacts.media_metadata import inspect_media
from tests.test_artifact_storage import install_storage
from tests.test_media_job_contracts import MediaJobTestCase


def h264_aac_mp4(path: Path, *, fast_start: bool) -> bytes:
    options = {"movflags": "faststart"} if fast_start else {}
    with av.open(str(path), "w", format="mp4", options=options) as output:
        video = output.add_stream("libx264", rate=30)
        video.width, video.height, video.pix_fmt = 480, 854, "yuv420p"
        video.options = {"preset": "veryfast", "threads": "1", "profile": "high", "g": "30"}
        audio = output.add_stream("aac", rate=44100)
        audio.layout = "stereo"
        samples = 0
        for index in range(150):
            frame = av.VideoFrame.from_image(Image.new("RGB", (480, 854), (index * 17 % 256, 40, 120)))
            frame.pts = index
            for packet in video.encode(frame):
                output.mux(packet)
            while samples < (index + 1) * 1470:
                block = av.AudioFrame(format="fltp", layout="stereo", samples=1024)
                block.sample_rate = 44100
                block.time_base = Fraction(1, 44100)
                block.pts = samples
                for plane in block.planes:
                    plane.update(bytes(plane.buffer_size))
                for packet in audio.encode(block):
                    output.mux(packet)
                samples += 1024
        for stream in (video, audio):
            for packet in stream.encode():
                output.mux(packet)
    return path.read_bytes()


class VideoArtifactDeliveryTests(MediaJobTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with TemporaryDirectory() as directory:
            cls.trailing = h264_aac_mp4(Path(directory) / "trailing.mp4", fast_start=False)
            cls.leading = h264_aac_mp4(Path(directory) / "leading.mp4", fast_start=True)

    def setUp(self):
        super().setUp()
        self.store = install_storage(self)
        self.enterContext(patch.object(video_recovery, "artifact_store", self.store))

    def original(self, data):
        with self.sessions() as db:
            row = service.create_artifact(db, tenant_id="tenant-one", user_id="user-one", media_type="video",
                mime_type="video/mp4", storage_uri=self.store.put_bytes(filename="video.mp4", data=data),
                filename="video.mp4", size_bytes=len(data), media_properties={"sha256": sha256(data).hexdigest()})
            db.commit()
            return row.artifact_id

    def fetch(self, artifact_id, **headers):
        return self.client.get(f"/v2/artifacts/{artifact_id}/content", headers=headers)

    def test_complete_and_exact_single_ranges_for_both_atom_orders(self):
        self.assertLess(self.leading.index(b"moov"), self.leading.index(b"mdat"))
        self.assertGreater(self.trailing.index(b"moov"), self.trailing.index(b"mdat"))
        for original in (self.leading, self.trailing):
            with self.subTest(fast_start=original is self.leading):
                artifact_id = self.original(original)
                size = len(original)
                full = self.fetch(artifact_id)
                self.assertEqual(full.status_code, 200)
                self.assertEqual(full.headers["accept-ranges"], "bytes")
                self.assertEqual(full.headers["content-length"], str(size))
                self.assertEqual(full.headers["content-type"], "video/mp4")
                self.assertEqual(full.headers["cache-control"], "private, no-store")
                self.assertEqual(full.headers["vary"], "Cookie, Authorization")
                self.assertEqual(full.content, original)
                for header, start, stop in [
                    ("bytes=0-1", 0, 2), ("bytes=0-", 0, size), ("bytes=-1024", size - 1024, size),
                    (f"bytes={size - 6}-999999999999999999999999", size - 6, size),
                    ("BYTES=0001-0002", 1, 3), ("bytes=-999999999999999999999999", 0, size),
                ]:
                    with self.subTest(range=header):
                        part = self.fetch(artifact_id, Range=header)
                        self.assertEqual(part.status_code, 206)
                        self.assertEqual(part.headers["content-length"], str(stop - start))
                        self.assertEqual(part.headers["content-range"], f"bytes {start}-{stop - 1}/{size}")
                        self.assertEqual(part.headers["cache-control"], "private, no-store")
                        self.assertEqual(part.content, original[start:stop])
                for header in (f"bytes={size}-", "bytes=-0", "bytes=" + "9" * 5000 + "-"):
                    part = self.fetch(artifact_id, Range=header)
                    self.assertEqual(part.status_code, 416)
                    self.assertEqual(part.headers["content-range"], f"bytes */{size}")
                    self.assertEqual(part.content, b"")
                for header in ("bytes=2-1", "bytes=-", "items=0-1", "bytes=0-1,10-20"):
                    response = self.fetch(artifact_id, Range=header)
                    self.assertEqual((response.status_code, response.content), (200, original))
                conditional = self.fetch(artifact_id, Range="bytes=0-1", **{"If-Range": '"other-version"'})
                self.assertEqual((conditional.status_code, conditional.content), (200, original))

    def test_native_decoder_can_seek_via_authenticated_ranges(self):
        artifact_id = self.original(self.trailing)
        size = len(self.trailing)
        reads = []

        class RangeReader(RawIOBase):
            offset = 0

            def readable(self):
                return True

            def seekable(self):
                return True

            def tell(self):
                return self.offset

            def seek(self, offset, whence=0):
                self.offset = (0, self.offset, size)[whence] + offset
                return self.offset

            def read(self, length=-1):
                stop = min(size, self.offset + length) if length >= 0 else size
                if stop <= self.offset:
                    return b""
                part = request(artifact_id, Range=f"bytes={self.offset}-{stop - 1}")
                check.assertEqual(part.status_code, 206)
                reads.append(self.offset)
                self.offset = stop
                return part.content

        request, check = self.fetch, self
        with av.open(RangeReader(), format="mov", buffer_size=4096) as container:
            stream = container.streams.video[0]
            self.assertEqual(next(container.decode(stream)).pts, 0)
            for second in (4, 1):
                target = int(second / stream.time_base)
                container.seek(target, stream=stream)
                frame = next(frame for frame in container.decode(stream) if frame.pts >= target)
                self.assertEqual(frame.pts, target)
        self.assertIn(0, reads)
        self.assertTrue(any(offset >= size // 2 for offset in reads))

    def test_range_checks_owner_and_retention_before_storage(self):
        artifact_id = self.original(self.trailing)
        with patch.object(self.store, "stat", side_effect=AssertionError("Denied before I/O")):
            self.user_id = "user-two"
            self.assertEqual(self.fetch(artifact_id, Range="bytes=0-1").status_code, 404)
            self.user_id = "user-one"
            self.assertEqual(self.fetch(artifact_id, Range="bytes=0-1", Host="other.test").status_code, 404)
            with self.sessions() as db:
                db.get(Artifact, artifact_id).cleanup_started_at = utc_now()
                db.commit()
            self.assertEqual(self.fetch(artifact_id, Range="bytes=0-1").status_code, 410)
            with self.sessions() as db:
                db.get(Artifact, artifact_id).content_removed_at = utc_now()
                db.commit()
            self.assertEqual(self.fetch(artifact_id, Range="bytes=0-1").status_code, 410)

    def test_inspection_and_contact_sheet_are_deterministic_across_atom_orders(self):
        results = []
        for original in (self.trailing, self.leading):
            values = inspect_media(original, "video")
            self.assertEqual(values, {"width": 480, "height": 854, "duration_seconds": 5.0,
                                      "fps": 30.0, "sha256": sha256(original).hexdigest(), "codec": "h264", "pixel_format": "yuv420p"})
            with av.open(BytesIO(original)) as container:
                self.assertEqual(container.streams.video[0].codec_context.name, "h264")
                self.assertEqual(container.streams.audio[0].codec_context.name, "aac")
                frames = list(container.decode(audio=0))
                self.assertTrue(frames)
                self.assertEqual(frames[0].sample_rate, 44100)
            artifact_id = self.original(original)
            response = self.client.get(f"/v2/artifacts/{artifact_id}/preview")
            self.assertEqual(response.status_code, 200)
            results.append(response.content)
            with Image.open(BytesIO(response.content)) as sheet:
                self.assertEqual(sheet.size, (768, 144))
        self.assertEqual(*results)

    def test_recovery_preserves_original_and_reuses_ready_derivative(self):
        artifact_id = self.original(self.trailing)
        identity = artifact_id, "contact_sheet", previews.VERSION
        digest = sha256(self.trailing).hexdigest()
        arguments = dict(artifact_id=artifact_id, tenant_id="tenant-one", user_id="user-one", expected_sha256=digest)
        with self.sessions() as db:
            original = db.get(Artifact, artifact_id)
            unchanged = original.created_at, original.storage_uri, original.sha256
            db.add(ArtifactPreview(artifact_id=artifact_id, kind=identity[1], version=identity[2],
                status="failed", claim_id="previous", attempts=1, lease_expires_at=utc_now(), error_code="PROCESSING_FAILED"))
            db.commit()
            for invalid in ({"tenant_id": "tenant-two"}, {"user_id": "user-two"}, {"expected_sha256": "b" * 64}):
                with self.assertRaises(ValueError):
                    video_recovery.recover_video_artifact(db, **(arguments | invalid))
            with patch.object(self.store, "iter_bytes", return_value=iter([b"X" * len(self.trailing)])):
                with self.assertRaisesRegex(ValueError, "integrity"):
                    video_recovery.recover_video_artifact(db, **arguments)
            self.assertEqual(db.get(ArtifactPreview, identity).status, "failed")
            measured, status = video_recovery.recover_video_artifact(db, **arguments)
            self.assertEqual(status, "ready")
            self.assertEqual(measured, {"width": 480, "height": 854, "duration_seconds": 5.0, "fps": 30.0})
            derivative = db.get(ArtifactPreview, identity).storage_uri
            with patch.object(previews, "process_source", side_effect=AssertionError("Ready preview reused")):
                self.assertEqual(video_recovery.recover_video_artifact(db, **arguments), (measured, "ready"))
            self.assertEqual(db.get(ArtifactPreview, identity).storage_uri, derivative)
            repaired = db.get(Artifact, artifact_id)
            self.assertEqual((repaired.created_at, repaired.storage_uri, repaired.sha256), unchanged)
            self.assertEqual({key: getattr(repaired, key) for key in measured}, measured)
            self.assertEqual(db.scalar(select(func.count()).select_from(Job)), 0)
            self.assertEqual(self.fetch(artifact_id).content, self.trailing)
            repaired.content_removed_at = utc_now()
            db.commit()
            with self.assertRaises(ValueError):
                video_recovery.recover_video_artifact(db, **arguments)
