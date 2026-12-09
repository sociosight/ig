from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import anyio
import av
from pydantic import ValidationError
from sqlalchemy import select

from tests.soundtrack_support import amplitude, pcm, picture_mp4, tone_mp3, tone_wav
from tests.test_artifact_storage import install_storage
from tests.test_media_job_contracts import MediaJobTestCase
from app.artifacts.service import create_artifact
from app.core.time import utc_now
from app.db.models import Artifact, ArtifactGeneration, ArtifactInput, Execution, TenantMembership
from app.jobs.service import cancel_job, get_job
from app.jobs.vercel_subscriber import process_job
from app.jobs.worker import execute_job
from ig_core.media.soundtrack import MAX_VIDEO_BYTES, SoundtrackError, SoundtrackPlan, compose_soundtrack


class SoundtrackRenderTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.video, self.music, self.output = (directory / name for name in ("video.mp4", "music.wav", "result.mp4"))

    def test_longer_music_sample_controls_and_h264_picture(self):
        picture_mp4(self.video, 3, rotated=True)
        tone_wav(self.music, 5)
        plan = SoundtrackPlan(music_source_offset_ms=500, music_placement_ms=300, music_gain_db=-6,
                              fade_in_ms=400, fade_out_ms=400,
                              ducking=({"start_ms": 1300, "end_ms": 1900, "gain_db": -18},))
        original = [sha256(path.read_bytes()).hexdigest() for path in (self.video, self.music)]
        metadata = compose_soundtrack(self.video, self.music, self.output, plan)
        self.assertEqual((metadata["codec"], metadata["width"], metadata["height"]), ("h264", 320, 180))
        self.assertEqual((metadata["duration_seconds"], metadata["audio_duration_seconds"]), (3, 3))
        self.assertEqual(metadata["sample_aspect_ratio"], "4/3")
        self.assertEqual(metadata["color_primaries"], 1)
        self.assertEqual(metadata["display_matrix"][:4], [0, -65536, 0, 65536])
        self.assertEqual(original, [sha256(path.read_bytes()).hexdigest() for path in (self.video, self.music)])
        with av.open(str(self.video)) as before, av.open(str(self.output)) as after:
            frames_before = list(before.decode(video=0))
            frames_after = list(after.decode(video=0))
            self.assertEqual(len(frames_before), len(frames_after))
            for source, result in zip(frames_before, frames_after, strict=True):
                self.assertEqual(source.pts * source.time_base, result.pts * result.time_base)
                self.assertEqual([bytes(plane) for plane in source.planes], [bytes(plane) for plane in result.planes])
        signal = pcm(self.output)
        music = amplitude(signal, 0.9, 0.1, 440)
        self.assertGreater(music, 0.2)
        self.assertLess(amplitude(signal, 0.1, 0.1, 440), 0.005)
        self.assertLess(amplitude(signal, 0.32, 0.05, 440), music / 3)
        self.assertLess(amplitude(signal, 1.5, 0.1, 440), music / 5)
        self.assertLess(amplitude(signal, 2.9, 0.05, 440), music / 3)
        for t in (0.1, 0.9, 1.5, 2.9):
            self.assertAlmostEqual(amplitude(signal, t, 0.1, 220), 0.14, delta=0.018)
            self.assertAlmostEqual(amplitude(signal, t, 0.1, 110), 0.057, delta=0.012)

    def test_trim_loop_no_original_and_hevc_native_picture(self):
        picture_mp4(self.video, 2, codec="libx265", with_audio=False)
        tone_wav(self.music, 0.57, rate=44100, channels=2, amplitude=0.95)
        for fit in ("trim", "loop", "trim_or_loop"):
            with self.subTest(fit=fit):
                metadata = compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan(fit=fit, music_gain_db=8))
                self.assertFalse(metadata["original_audio_mixed"])
                self.assertEqual(metadata["codec"], "hevc")
                self.assertEqual((metadata["width"], metadata["height"]), (320, 180))
                self.assertLess(metadata["peak_attenuation"], 1)
                signal = pcm(self.output)
                self.assertLess(max(map(abs, signal)), 1)
                self.assertGreater(amplitude(signal, 0.3, 0.1, 440), 0.5)
                if fit == "trim":
                    self.assertLess(amplitude(signal, 1.3, 0.1, 440), 0.005)
                else:
                    self.assertGreater(amplitude(signal, 1.3, 0.1, 440), 0.5)
                    seam = signal[round(0.54*48000):round(0.58*48000)]
                    self.assertLess(max(abs(a-b) for a,b in zip(seam, seam[1:])), 0.15)
                if fit == "trim":
                    with av.open(str(self.video)) as source, av.open(str(self.output)) as result:
                        self.assertEqual([bytes(p) for p in source.demux(video=0)],
                                         [bytes(p) for p in result.demux(video=0)])
                self.output.unlink()

    def test_mp3_source_offset_and_delayed_original_audio(self):
        picture_mp4(self.video, 2, audio_offset=22050)
        tone_mp3(self.music, 1.1)
        compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan(
            music_source_offset_ms=600, music_placement_ms=200, fit="trim", music_gain_db=0,
        ))
        signal = pcm(self.output)
        self.assertLess(amplitude(signal, 0.05, 0.1, 440), 0.005)
        self.assertGreater(amplitude(signal, 0.3, 0.1, 440), 0.28)
        self.assertLess(amplitude(signal, 0.3, 0.1, 330), 0.005)
        self.assertLess(amplitude(signal, 0.25, 0.1, 220), 0.005)
        self.assertGreater(amplitude(signal, 0.85, 0.1, 220), 0.11)

    def test_rejects_invalid_timing_and_oversized_input_and_cleans_on_cancel(self):
        with self.assertRaises(ValidationError):
            SoundtrackPlan(version=True)
        with self.assertRaises(ValidationError):
            SoundtrackPlan(original_gain_db=1, preserve_original_audio=False)
        with self.assertRaises(ValidationError):
            SoundtrackPlan(ducking=({"start_ms": 10, "end_ms": 30},))
        picture_mp4(self.video, 1, with_audio=False)
        tone_wav(self.music, 0.5)
        with self.assertRaisesRegex(SoundtrackError, "outside"):
            compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan(music_source_offset_ms=501))
        with self.assertRaisesRegex(SoundtrackError, "outside"):
            compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan(fit="trim", fade_out_ms=600))
        self.assertFalse(self.output.exists())

        def cancel():
            raise RuntimeError("test cancellation")

        with self.assertRaisesRegex(RuntimeError, "test cancellation"):
            compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan(), check=cancel)
        self.assertFalse(self.output.exists())
        with self.video.open("r+b") as file:
            file.truncate(MAX_VIDEO_BYTES + 1)
        with self.assertRaisesRegex(SoundtrackError, "bounds"):
            compose_soundtrack(self.video, self.music, self.output, SoundtrackPlan())


class SoundtrackJobTests(MediaJobTestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "original.mp4"
            music = Path(directory) / "original.wav"
            picture_mp4(source, 2)
            tone_wav(music, 3)
            cls.video_bytes, cls.music_bytes = source.read_bytes(), music.read_bytes()

    def setUp(self):
        super().setUp()
        self.store = install_storage(self)
        self.enterContext(patch("app.media.soundtrack.artifact_store", self.store))
        self.enterContext(patch("app.media.soundtrack.SessionLocal", self.sessions))
        self.enterContext(patch("app.media.soundtrack.get_job_queue", return_value=self.queue))
        self.enterContext(patch("app.jobs.worker.SessionLocal", self.sessions))
        self.enterContext(patch("app.jobs.worker.artifact_store", self.store))
        self.video_id = self.original("video", "mp4", self.video_bytes)
        self.music_id = self.original("audio", "wav", self.music_bytes)

    def original(self, kind, format_, data):
        name = f"{kind}.{format_}"
        with self.sessions() as db:
            artifact = create_artifact(db, tenant_id="tenant-one", user_id="user-one",
                media_type=kind, mime_type=f"{kind}/{format_}", filename=name,
                storage_uri=self.store.put_bytes(filename=name, data=data), size_bytes=len(data),
                media_properties={"sha256": sha256(data).hexdigest(), "duration_seconds": 99})
            identity = artifact.artifact_id
            db.commit()
            return identity

    def submit(self, key="soundtrack-test", *, host="testserver", **fields):
        return self.client.post("/v2/media/compositions/soundtrack", headers={"Idempotency-Key": key, "Host": host}, json={
            "video_artifact_id": self.video_id, "music_artifact_id": self.music_id, "plan": {}, **fields,
        })

    def test_subscriber_once_metadata_lineage_and_private_range(self):
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job_id = accepted.json()["job_id"]
        self.assertEqual(self.submit().json()["job_id"], job_id)
        self.assertEqual(self.submit(plan={"music_gain_db": -14}).status_code, 409)
        anyio.run(process_job, {"job_id": job_id})
        execute_job(job_id)
        self.assertEqual(self.submit().json()["status"], "completed")
        with self.sessions() as db:
            artifact = db.scalar(select(Artifact).where(Artifact.artifact_id.not_in((self.video_id, self.music_id))))
            artifact_id, checksum = artifact.artifact_id, artifact.sha256
            producer = db.get(ArtifactGeneration, artifact_id)
            self.assertEqual(producer.job_id, job_id)
            execution = db.get(Execution, producer.execution_id)
            self.assertIsNone(execution.provider)
            self.assertEqual(execution.metadata_json["artifact_id"], artifact_id)
            self.assertEqual(len(db.scalars(select(Execution).where(Execution.job_id == job_id)).all()), 1)
            self.assertEqual(artifact.duration_seconds, 2)
            lineage = db.scalars(select(ArtifactInput).where(ArtifactInput.output_artifact_id == artifact_id)).all()
            self.assertEqual({item.input_artifact_id for item in lineage}, {self.video_id, self.music_id})
            evidence = artifact.metadata_json["composition"]
            self.assertEqual(evidence["plan"]["version"], 1)
            for source, original in zip(evidence["sources"], (self.video_bytes, self.music_bytes), strict=True):
                self.assertEqual(source["sha256"], sha256(original).hexdigest())
                self.assertEqual(db.get(Artifact, source["artifact_id"]).sha256, source["sha256"])
        self.assertEqual(self.client.get(f"/v2/artifacts/{self.video_id}/content").content, self.video_bytes)
        self.assertEqual(self.client.get(f"/v2/artifacts/{self.music_id}/content").content, self.music_bytes)
        url = f"/v2/artifacts/{artifact_id}/content"
        response = self.client.get(url)
        self.assertEqual(sha256(response.content).hexdigest(), checksum)
        selected = self.client.get(url, headers={"Range": "bytes=128-255"})
        self.assertEqual((selected.status_code, selected.content), (206, response.content[128:256]))
        with av.open(BytesIO(response.content)) as media:
            stream = media.streams.video[0]
            media.seek(int(1 / stream.time_base), stream=stream)
            self.assertGreaterEqual(next(media.decode(video=0)).pts, 0)
        self.user_id = "user-two"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.user_id = "user-one"
        self.assertEqual(self.client.get(url, headers={"Host": "other.test"}).status_code, 404)

    def test_denials_and_removed_at_submission(self):
        self.assertEqual(self.client.post("/v2/jobs", json={"capability": "soundtrack.compose"}).status_code, 403)
        self.user_id = "user-two"
        self.assertEqual(self.submit().status_code, 404)
        self.user_id = "user-one"
        self.assertEqual(self.submit(host="other.test").status_code, 404)
        with self.sessions() as db:
            db.get(Artifact, self.music_id).content_removed_at = utc_now()
            db.commit()
        self.assertEqual(self.submit().status_code, 404)
        self.queue.enqueue.assert_not_called()

    def test_source_rechecked_at_publication_and_revoked_membership(self):
        job_id = self.submit().json()["job_id"]
        from app.jobs import worker

        def remove_input(payload, *, writer):
            result = stage(payload, writer=writer)
            with self.sessions() as db:
                db.get(Artifact, self.music_id).content_removed_at = utc_now()
                db.commit()
            return result

        stage = worker.stage_media_result
        with patch.object(worker, "stage_media_result", side_effect=remove_input):
            execute_job(job_id)
        with self.sessions() as db:
            self.assertEqual(get_job(db, job_id=job_id).status, "failed")
            self.assertEqual(len(db.scalars(select(Artifact)).all()), 2)
            db.get(Artifact, self.music_id).content_removed_at = None
            db.commit()
        second = self.submit(key="after-source-restored").json()["job_id"]
        with self.sessions() as db:
            db.get(TenantMembership, ("tenant-one", "user-one")).status = "inactive"
            db.commit()
        with patch("app.media.soundtrack._materialize") as read:
            execute_job(second)
            read.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(get_job(db, job_id=second).status, "failed")

    def test_cancellation_and_stale_claim_never_publish(self):
        job_id = self.submit().json()["job_id"]

        def cancel(*args, **kwargs):
            with self.sessions() as db:
                cancel_job(db, job_id=job_id, tenant_id="tenant-one", user_id="user-one")
            kwargs["check"]()

        with patch("app.media.soundtrack.compose_soundtrack", side_effect=cancel):
            execute_job(job_id)
        execute_job(job_id)
        stale_id = self.submit(key="stale").json()["job_id"]
        with self.sessions() as db:
            job = get_job(db, job_id=stale_id)
            job.status, job.started_at = "running", utc_now() - timedelta(minutes=12)
            db.commit()
        execute_job(stale_id)
        with self.sessions() as db:
            self.assertEqual(get_job(db, job_id=job_id).status, "canceled")
            self.assertEqual(get_job(db, job_id=stale_id).status, "failed")
            self.assertEqual(len(db.scalars(select(Artifact)).all()), 2)
