from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import base64
import json
import wave

import anyio
from cryptography.fernet import Fernet
import requests
from sqlalchemy import select

from tests import test_media_job_contracts as fixtures
from app.core.time import utc_now
from app.db.models import Artifact, ArtifactGeneration, Execution, Job
from app.jobs.music_lifecycle import recover_stale_music
from app.jobs.queue import QueueCancellation
from app.jobs.worker import execute_job
from app.jobs.vercel_subscriber import process_job
from app.tenancy.provider_configs import get_provider_config, set_provider_config
from ig_core.providers.google.music import MODEL
from ig_storage import LocalConfig, LocalStore


BODY = {"media_type": "audio", "operation": "text_to_music",
        "intent": {"description": "Gentle piano and warm strings"},
        "output": {"duration_seconds": 60, "output_format": "wav"}}


class MusicGenerationTests(fixtures.MediaJobTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", {"TENANT_SECRET_ENCRYPTION_KEY": Fernet.generate_key().decode()}))
        self.enterContext(patch("app.jobs.service.get_job_queue",
                                return_value=Mock(cancel=Mock(return_value=QueueCancellation(False, 0, "DB fence")))))
        for target in ("app.jobs.worker", "app.media.music", "app.artifacts.service"):
            self.enterContext(patch(target + ".SessionLocal", self.sessions))
        store = LocalStore(LocalConfig(Path(self.enterContext(TemporaryDirectory()))))
        for target in ("app.jobs.worker.artifact_store", "app.api.artifacts.artifact_store"):
            self.enterContext(patch(target, store))
        with self.sessions() as db:
            set_provider_config(db, tenant_id="tenant-one", provider="google", enabled=True, administrative=True,
                                credentials={"api_key": "existing-image-key"})
        self.post = self.enterContext(patch("ig_core.providers.google.music.requests.post"))
        buffer = BytesIO()
        with wave.open(buffer, "wb") as audio:
            audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
            audio.writeframes(bytes(44100 * 4))
        self.audio = buffer.getvalue()

    def enable_music(self):
        with self.sessions() as db:
            row = get_provider_config(db, tenant_id="tenant-one", provider="google")
            previous_secret = row.encrypted_credentials
            row = set_provider_config(db, tenant_id="tenant-one", provider="google", enabled=None,
                                      administrative=True, credentials={},
                                      config={"enabled_models": {"audio": [MODEL]}, "default_models": {"audio": MODEL}})
            self.assertEqual(row.encrypted_credentials, previous_secret)

    def use_success_response(self):
        response = self.post.return_value.__enter__.return_value
        response.headers = {"Content-Type": "application/json"}
        response.status_code = 200
        response.raw = BytesIO(json.dumps({
            "status": "completed", "model": MODEL, "id": "test-123",
            "steps": [{"type": "model_output", "content": [{"type": "audio", "mime_type": "audio/wav",
                       "data": base64.b64encode(self.audio).decode()}]}],
        }).encode())

    def submit(self, body=BODY):
        response = self.client.post("/v2/media/generations", json=body)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["job_id"]

    def test_google_audio_is_opt_in_and_separate_from_image_and_speech(self):
        def google_media(media):
            capabilities = self.client.get("/v2/media/capabilities").json()
            audio = next(item for item in capabilities["media_types"] if item["id"] == media)
            return next(provider for provider in audio["providers"] if provider["id"] == "google")

        before = google_media("image")
        self.assertTrue(before["available"])
        self.assertFalse(google_media("audio")["available"])
        self.assertEqual(self.client.post("/v2/media/generations", json=BODY).status_code, 400)
        self.enable_music()
        self.assertEqual(google_media("image"), before)
        audio = google_media("audio")
        self.assertTrue(audio["available"])
        self.assertEqual(audio["default_model"], MODEL)
        self.assertIsNone(audio["models"][0].get("speech"))
        self.assertEqual(audio["models"][0]["technical"]["operations"], ["text_to_music"])
        policy = {"mode": "LOCKED", "candidates": [{"provider": "google", "model": MODEL}]}
        speech = {**BODY, "operation": "text_to_speech", "output": {}, "selection_policy": policy}
        self.assertEqual(self.client.post("/v2/media/generations", json=speech).status_code, 400)
        self.post.assert_not_called()

    def test_one_submission_private_delivery_and_provenance(self):
        self.enable_music()
        self.use_success_response()
        job_id = self.submit({**BODY, "selection_policy": {"mode": "AUTO"}})
        def duplicate_delivery(*args, **kwargs):
            execute_job(job_id)
            return self.post.return_value

        self.post.side_effect = duplicate_delivery
        anyio.run(process_job, {"job_id": job_id})
        execute_job(job_id)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.kwargs["headers"]["x-goog-api-key"], "existing-image-key")
        with self.sessions() as db:
            job = db.scalar(select(Job).where(Job.job_id == job_id))
            execution = db.scalar(select(Execution).where(Execution.job_id == job_id))
            artifact = db.scalar(select(Artifact))
            self.assertEqual((job.status, execution.status), ("completed", "completed"))
            self.assertEqual((execution.provider, execution.model), ("google", MODEL))
            self.assertEqual(execution.metadata_json["provider_evidence"]["interaction_id"], "test-123")
            self.assertEqual(artifact.sha256, sha256(self.audio).hexdigest())
            self.assertEqual(artifact.duration_seconds, 1)
            self.assertEqual(artifact.metadata_json["requested_music"]["duration_seconds"], 60)
            self.assertEqual(artifact.metadata_json["channels"], 2)
            self.assertEqual(artifact.metadata_json["sample_rate"], 44100)
            self.assertEqual(artifact.provenance.value, "generated")
            artifact_id = artifact.artifact_id
            self.assertEqual(db.get(ArtifactGeneration, artifact_id).job_id, job_id)
        path = f"/v2/artifacts/{artifact_id}/content"
        partial = self.client.get(path, headers={"Range": "bytes=0-31"})
        self.assertEqual((partial.status_code, partial.content), (206, self.audio[:32]))
        self.assertEqual(partial.headers["content-type"], "audio/wav")
        download = self.client.get(path)
        self.assertEqual(download.content, self.audio)
        self.assertIn(".wav", download.headers["content-disposition"])
        self.assertEqual(self.client.get("http://other.test" + path).status_code, 404)
        self.user_id = "user-two"
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_ambiguous_submission_and_stale_worker_recovery(self):
        self.enable_music()
        self.post.side_effect = requests.ReadTimeout("private")
        job_id = self.submit()
        execute_job(job_id)
        execute_job(job_id)
        self.post.assert_called_once()
        with self.sessions() as db:
            job = db.scalar(select(Job).where(Job.job_id == job_id))
            self.assertEqual(job.status, "failed")
            self.assertIn("MUSIC_SUBMISSION_UNCERTAIN", job.error_message)
            self.assertNotIn("private", job.error_message)

        class WorkerDied(BaseException):
            pass

        self.post.side_effect = WorkerDied
        job_id = self.submit()
        with self.assertRaises(WorkerDied):
            execute_job(job_id)
        with self.sessions() as db:
            job = db.scalar(select(Job).where(Job.job_id == job_id))
            job.started_at = utc_now() - timedelta(minutes=12)
            db.commit()
            recover_stale_music(db)
            self.assertEqual(job.status, "failed")
            self.assertIn("MUSIC_SUBMISSION_UNCERTAIN", job.error_message)
        execute_job(job_id)
        self.assertEqual(self.post.call_count, 2)

    def test_revoked_model_and_cancellation(self):
        self.enable_music()
        job_id = self.submit()
        with self.sessions() as db:
            set_provider_config(db, tenant_id="tenant-one", provider="google", enabled=True, administrative=True,
                                config={"enabled_models": {"audio": []}, "default_models": {}})
        execute_job(job_id)
        self.post.assert_not_called()
        self.enable_music()
        self.use_success_response()
        job_id = self.submit()

        cancellation_status = []

        def cancel_after_submission(*args, **kwargs):
            cancellation_status.append(self.client.post(f"/v2/jobs/{job_id}/cancel").status_code)
            return self.post.return_value

        self.post.side_effect = cancel_after_submission
        execute_job(job_id)
        execute_job(job_id)
        self.post.assert_called_once()
        self.assertEqual(cancellation_status, [200])
        with self.sessions() as db:
            self.assertEqual(db.scalar(select(Job.status).where(Job.job_id == job_id)), "canceled")
            self.assertIsNone(db.scalar(select(Artifact)))
