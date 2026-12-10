from base64 import b64decode
from hashlib import sha256
from io import BytesIO, RawIOBase
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import anyio
import av
import requests
from PIL import Image
from sqlalchemy import select

from tests.test_video_generation import VideoTestCase
from app.artifacts.service import create_artifact
from app.media.video_service import resolve_video_references
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import MediaRequestValidationError
from app.db.models import Artifact, Execution, Job
from app.jobs.continuation import continue_job
from app.jobs.vercel_subscriber import process_job
from app.jobs.worker import execute_job
from ig_core.artifacts.media_metadata import inspect_media
from ig_core.providers.video import VideoProviderError
from ig_core.media.soundtrack import SoundtrackPlan, compose_soundtrack
from tests.soundtrack_support import picture_mp4, tone_wav
from tests.test_artifact_storage import install_storage
from tests.video_support import BASE_URL, HTTPResponse, TASK_ID, TEMP_VIDEO_URL, operation_response


class HappyWanJobTests(VideoTestCase):
    def setUp(self):
        super().setUp()
        self.configure({"base_url": BASE_URL,
                        "enabled_models": {"video": ["wan3.0-video", "happywan", "happywan-prime"]}})
        self.store = install_storage(self)
        self.enterContext(patch("app.media.video_service.artifact_store", self.store))
        self.enterContext(patch("app.jobs.continuation.SessionLocal", self.sessions))

    def submit_happywan(self, *, duration=45, model="happywan", references=None, resolution="480p",
                        prompt="A slow sunrise"):
        return self.submit_video(
            interface_level="hard", selection_policy={"mode": "LOCKED", "candidates": [{"provider": "alibaba", "model": model}]},
            output={"duration_seconds": duration, "resolution": resolution, "audio": True},
            intent={"description": prompt}, references=references or [],
        )

    def private_png(self, db, role, color):
        image = BytesIO()
        Image.new("RGB", (320, 320), color).save(image, "PNG")
        data = image.getvalue()
        uri = self.store.put_bytes(filename=f"{role}.png", data=data)
        row = create_artifact(db, tenant_id="tenant-one", user_id="user-one", media_type="image",
                              storage_uri=uri, size_bytes=len(data), mime_type="image/png",
                              media_properties={"sha256": sha256(data).hexdigest(), "width": 320, "height": 320})
        return {"artifact_id": row.artifact_id, "role": role}, data

    def test_replaced_source_bytes_fail_checksum_before_provider_submission(self):
        with self.sessions() as db:
            ref, _ = self.private_png(db, "vehicle", "blue")
            db.get(Artifact, ref["artifact_id"]).sha256 = "0" * 64
            db.commit()
            request = MediaGenerationRequest(media_type="video", references=[ref], intent={"description": "Use the bus"})
            with self.assertRaisesRegex(MediaRequestValidationError, "checksum"):
                resolve_video_references(db, request, tenant_id="tenant-one", user_id="user-one",
                                         provider="alibaba", model="happywan", read_bytes=True)
        self.http.assert_not_called()

    def test_catalog_and_exact_explicit_duration(self):
        catalog = self.client.get("/v2/media/capabilities").json()
        video = next(item for item in catalog["media_types"] if item["id"] == "video")
        alibaba = next(provider for provider in video["providers"] if provider["id"] == "alibaba")
        self.assertEqual(alibaba["default_model"], "wan3.0-video")
        for model in ("happywan", "happywan-prime"):
            entry = next(item for item in alibaba["models"] if item["id"] == model)
            self.assertTrue(entry["available"])
            self.assertEqual(entry["capabilities"]["duration_seconds"], {"min": 2, "max": 45})
            for duration in (2, 5, 15, 30, 31, 45):
                response = self.submit_happywan(model=model, duration=duration)
                self.assertEqual(response.status_code, 202, response.text)
                with self.sessions() as db:
                    job = db.scalar(select(Job).where(Job.job_id == response.json()["job_id"]))
                    self.assertEqual(job.input_json["request"]["output"]["duration_seconds"], duration)
        for duration, model in ((1, "happywan"), (46, "happywan"), (46, "happywan-prime"), (31, "wan3.0-video")):
            self.assertEqual(self.submit_happywan(duration=duration, model=model).status_code, 400)
        self.http.assert_not_called()

    def test_reference_admission_denies_other_owners_and_mixed_roles(self):
        for artifact in (self.image_reference(user_id="user-two"), self.image_reference(tenant_id="tenant-two")):
            self.assertEqual(self.submit_happywan(references=[{"artifact_id": artifact, "role": "last_frame"}]).status_code, 400)
        first, another = self.image_reference(), self.image_reference()
        invalid = [{"artifact_id": first, "role": "first_frame"}, {"artifact_id": another, "role": "character"}]
        self.assertEqual(self.submit_happywan(references=invalid).status_code, 400)
        valid = [{"artifact_id": first, "role": "last_frame"}]
        response = self.submit_happywan(references=valid)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertIsNone(self.current_job()[1]["request"]["output"]["aspect_ratio"])
        self.http.assert_not_called()

    def test_public_workflow_retains_45_second_video_duration(self):
        from app.workflows import service
        self.enterContext(patch.object(service, "get_job_queue", return_value=self.queue))
        response = self.client.post("/v2/workflows", headers={"Idempotency-Key": "happywan-45"}, json={
            "preset": "single_generation", "operation": "text_to_video", "prompt": "Test shot",
            "duration_seconds": 45, "selection": {"provider": "alibaba", "model": "happywan"},
        })
        self.assertEqual(response.status_code, 202, response.text)
        with patch.object(service, "SessionLocal", self.sessions):
            service.advance_workflow(response.json()["workflow_id"])
        self.assertEqual(self.current_job()[1]["request"]["output"]["duration_seconds"], 45)
        self.http.assert_not_called()

    def test_ambiguous_submission_is_never_repeated(self):
        job_id = self.submit_happywan().json()["job_id"]
        self.http.side_effect = requests.ReadTimeout("potentially accepted")
        with self.assertRaises(VideoProviderError):
            execute_job(job_id)
        execute_job(job_id)
        self.http.assert_called_once()
        with self.sessions() as db:
            row = db.scalar(select(Job).where(Job.job_id == job_id))
            self.assertEqual(row.status, "failed")
            self.assertIn("VIDEO_SUBMISSION_UNCERTAIN", row.error_message)

    def test_real_45_second_artifact_job_seek_and_soundtrack(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        video = directory / "source.mp4"
        picture_mp4(video, 45, width=854, height=480)
        native = video.read_bytes()
        self.http.side_effect = [
            operation_response(),
            operation_response("RUNNING"),
            HTTPResponse({"output": {"task_id": TASK_ID, "task_status": "SUCCEEDED", "video_url": TEMP_VIDEO_URL},
                          "usage": {"output_video_duration": 45.01, "input_video_duration": 0,
                                    "fps": 24, "SR": 480, "ratio": "16:9"}}),
        ]
        self.download.return_value = HTTPResponse(chunks=[native], headers={"Content-Type": "video/mp4",
                                                                            "Content-Length": str(len(native))})
        with self.sessions() as db:
            fixtures = [self.private_png(db, role, color) for role, color in zip(
                ("character", "outfit", "environment", "object", "vehicle", "style"),
                ("yellow", "gray", "green", "blue", "silver", "white"))]
            db.commit()
        references = [ref for ref, _ in fixtures]
        prompt = "Show [[reference:1]] wearing [[reference:2]] in [[reference:3]], carrying [[reference:4]] beside [[reference:5]], in the style of [[reference:6]]."
        with patch("app.jobs.continuation.get_job_queue", return_value=self.queue):
            response = self.submit_happywan(references=references, prompt=prompt)
            self.assertEqual(response.status_code, 202, response.text)
            job_id = response.json()["job_id"]
            self.assertEqual(self.current_job()[1]["request"]["references"], references)
            anyio.run(process_job, {"job_id": job_id})
            execute_job(job_id)
            _, metadata = self.current_execution()
            continue_job(job_id, metadata["continuation"]["id"])
            _, metadata = self.current_execution()
            continue_job(job_id, metadata["continuation"]["id"])
            continue_job(job_id, metadata["continuation"]["id"])
        self.assertEqual([call.args[0] for call in self.http.call_args_list], ["POST", "GET", "GET"])
        self.assertTrue(all(call.args[1].endswith(f"/tasks/{TASK_ID}") for call in self.http.call_args_list[1:]))
        payload = self.http.call_args_list[0].kwargs["json"]
        self.assertEqual(payload["parameters"]["duration"], 45)
        self.assertEqual(payload["input"]["prompt"].splitlines()[0],
            "Show Image 1 wearing Image 2 in Image 3, carrying Image 4 beside Image 5, in the style of Image 6.")
        self.assertEqual([b64decode(entry["url"].split(",", 1)[1]) for entry in payload["input"]["media"]],
                         [data for _, data in fixtures])
        with self.sessions() as db:
            for ref, data in fixtures:
                source = db.get(Artifact, ref["artifact_id"])
                self.assertEqual(source.sha256, sha256(data).hexdigest())
                self.assertEqual(b"".join(self.store.iter_bytes(source.storage_uri)), data)
            execution = db.scalar(select(Execution).where(Execution.job_id == job_id))
            self.assertEqual(execution.status, "completed")
            artifact = db.get(Artifact, execution.metadata_json["artifact_id"])
            self.assertEqual((artifact.width, artifact.height, artifact.duration_seconds, artifact.fps), (854, 480, 45, 24))
            self.assertEqual(artifact.sha256, sha256(native).hexdigest())
            self.assertEqual(artifact.metadata_json["provider_metadata"]["usage"]["duration_seconds"], 45.01)
            self.assertEqual(artifact.metadata_json["provider_metadata"]["task_id"], TASK_ID)
            artifact_id = artifact.artifact_id

        details = self.client.get(f"/v2/artifacts/{artifact_id}").json()
        self.assertEqual(details["inputs"], [
            {**ref, "position": index, "strength": None, "relation": "reference"}
            for index, ref in enumerate(references)
        ])

        url = f"/v2/artifacts/{artifact_id}/content"
        def fetch(start, stop):
            part = self.client.get(url, headers={"Range": f"bytes={start}-{stop - 1}"})
            self.assertEqual(part.status_code, 206)
            self.assertEqual(part.content, native[start:stop])
            return part.content

        class RangeReader(RawIOBase):
            position = 0
            def readable(self):
                return True
            def seekable(self):
                return True
            def tell(self):
                return self.position
            def seek(self, offset, whence=0):
                self.position = (0, self.position, len(native))[whence] + offset
                return self.position
            def read(self, length=-1):
                stop = len(native) if length < 0 else min(self.position + length, len(native))
                if stop <= self.position:
                    return b""
                data = fetch(self.position, stop)
                self.position = stop
                return data

        with av.open(RangeReader()) as stream:
            video_track = stream.streams.video[0]
            self.assertEqual(stream.streams.audio[0].codec_context.name, "aac")
            stream.seek(int(40 / video_track.time_base), stream=video_track)
            self.assertTrue(any(frame.time >= 40 for frame in stream.decode(video=0)))
        self.assertEqual(self.client.get(f"/v2/artifacts/{artifact_id}/preview").status_code, 200)
        music, output = directory / "music.wav", directory / "composed.mp4"
        tone_wav(music, 2)
        composition = compose_soundtrack(video, music, output, SoundtrackPlan())
        self.assertEqual(composition["duration_seconds"], 45)
        self.assertTrue(composition["original_audio_mixed"])
        self.assertEqual(video.read_bytes(), native)


class HappyWanMediaFixtureTests(unittest.TestCase):
    def test_native_45_second_720p_and_1080p_metadata_and_contact_sheets(self):
        from ig_core.artifacts.decoder import run_video_decoder

        directory = Path(self.enterContext(TemporaryDirectory()))
        for width, height in ((1280, 720), (1920, 1080)):
            with self.subTest(width=width):
                video = directory / f"{width}.mp4"
                sheet = directory / f"{width}.webp"
                picture_mp4(video, 45, width=width, height=height)
                data = video.read_bytes()
                properties = inspect_media(data, "video")
                self.assertEqual((properties["width"], properties["height"], properties["duration_seconds"]), (width, height, 45))
                self.assertEqual(properties["sha256"], sha256(data).hexdigest())
                preview = run_video_decoder("contact_sheet", video, sheet, timeout=25)
                self.assertEqual(preview["frame_count"], 6)
                self.assertTrue(sheet.is_file())
