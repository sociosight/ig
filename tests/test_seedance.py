"""ModelArk integration with isolated storage, database and real codec fixtures."""
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import av
import requests
from sqlalchemy import func, select

from app.core.time import utc_now
from app.db.models import Artifact, ArtifactGeneration, ArtifactPreview, Execution, Job
from app.jobs.continuation import continue_job
from app.jobs.worker import execute_job
from app.tenancy.provider_configs import set_provider_config
from ig_core.artifacts.media_metadata import inspect_media
from ig_core.providers.byteplus.video import BASE_URL, FLASH, OUTPUT_HOST, STANDARD, TASKS
from ig_core.providers.video import VideoProviderError
from tests.test_artifact_previews import encoded_image
from tests.test_artifact_storage import install_storage
from tests.test_video_generation import VideoTestCase
from tests.video_support import HTTPResponse

TASK = "cgt-test-ark-01"
URL = f"https://{OUTPUT_HOST}/video.mp4?Signature=private"
WAN = {"provider": "alibaba", "model": "wan3.0-video"}


def hevc_fixture(path, width, height):
    """Five seconds of native Main 10 video and AAC, with a trailing index."""
    with av.open(str(path), "w", format="mp4") as output:
        video = output.add_stream("libx265", rate=24)
        video.width, video.height, video.pix_fmt = width, height, "yuv420p10le"
        video.codec_context.codec_tag = "hvc1"
        video.options = {"preset": "ultrafast", "x265-params": "pools=none:frame-threads=1:log-level=error:keyint=24"}
        audio = output.add_stream("aac", rate=48000)
        audio.layout = "stereo"
        frame = av.VideoFrame(width, height, "yuv420p10le")
        for index, plane in enumerate(frame.planes):
            plane.update((512 if index else 64).to_bytes(2, "little") * (plane.buffer_size // 2))
        sample = 0
        for index in range(120):
            frame.pts = index
            for packet in video.encode(frame):
                output.mux(packet)
            while sample < (index + 1) * 2000:
                block = av.AudioFrame(format="fltp", layout="stereo", samples=1024)
                block.sample_rate = 48000
                block.time_base = Fraction(1, 48000)
                block.pts = sample
                for plane in block.planes:
                    plane.update(bytes(plane.buffer_size))
                for packet in audio.encode(block):
                    output.mux(packet)
                sample += 1024
        for stream in (video, audio):
            for packet in stream.encode():
                output.mux(packet)
    return path.read_bytes()


class SeedanceIntegrationTests(VideoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with TemporaryDirectory() as directory:
            cls.hd = hevc_fixture(Path(directory) / "hd.mp4", 1920, 1080)
            cls.uhd = hevc_fixture(Path(directory) / "uhd.mp4", 3840, 2160)

    def configure_byteplus(self, config=None, *, enabled=True):
        self.configure(config={"base_url": "https://example.test"})
        with self.sessions() as db:
            set_provider_config(db, tenant_id="tenant-one", provider="byteplus", enabled=enabled,
                                credentials={"api_key": "test-only"}, config=config or {})

    @staticmethod
    def selection(model):
        return {"provider": "byteplus", "model": model}

    def test_preference_priority_and_explicit_selection(self):
        self.configure_byteplus()
        video = next(item for item in self.client.get("/v2/media/capabilities").json()["media_types"] if item["id"] == "video")
        default = self.selection(FLASH)
        self.assertEqual(video["automatic_model"], default)
        provider = next(item for item in video["providers"] if item["id"] == "byteplus")
        self.assertEqual(provider["display_name"], "BytePlus ModelArk")
        self.assertEqual(provider["models"][0]["capabilities"]["resolutions"], ["480p", "720p"])
        self.assertEqual(provider["models"][1]["capabilities"]["resolutions"], ["480p", "720p", "1080p", "4k"])
        self.assertEqual(provider["models"][1]["technical"]["output_frame_rate"], 24)

        def selected(**fields):
            response = self.submit_video(**fields)
            self.assertEqual(response.status_code, 202, response.text)
            with self.sessions() as db:
                return db.scalar(select(Job).where(Job.job_id == response.json()["job_id"])).input_json["selection"]

        self.assertEqual(selected(output={}), default)
        self.assertEqual(selected(output={}, selection_policy={"mode": "AUTO"}), default)
        self.configure(config={"base_url": "https://example.test", "default_models": {"video": "wan3.0-video"}})
        self.assertEqual(selected(output={}, selection_policy={"mode": "AUTO"}), WAN)
        self.assertEqual(selected(output={}), WAN)
        self.assertEqual(selected(output={"resolution": "4k"}, selection_policy={
            "mode": "LOCKED", "candidates": [self.selection(STANDARD)]}), self.selection(STANDARD))
        invalid = self.submit_video(output={"resolution": "4k"},
            selection_policy={"mode": "LOCKED", "candidates": [default]})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.submit_video(output={"resolution": "4k"}, selection_policy={"mode": "AUTO"}).status_code, 400)
        self.configure_byteplus({"enabled_models": {"video": [STANDARD]}})
        self.assertEqual(selected(output={}, selection_policy={"mode": "AUTO"}), WAN)
        self.http.assert_not_called()

    def test_first_frame_ownership_preflight_and_ambiguous_submission(self):
        self.configure_byteplus()
        self.references.iter_bytes.return_value = [encoded_image(size=(480, 360))]
        owned = self.image_reference()
        foreign = self.image_reference(tenant_id="tenant-two", user_id="user-two")
        reference = {"artifact_id": owned, "role": "first_frame"}
        selection = {"mode": "LOCKED", "candidates": [self.selection(FLASH)]}
        self.assertEqual(self.submit_video(output={}, references=[{"artifact_id": foreign, "role": "first_frame"}],
                                          selection_policy=selection).status_code, 400)
        self.assertEqual(self.submit_video(output={"aspect_ratio": "16:9"}, references=[reference],
                                          selection_policy=selection).status_code, 400)
        self.http.assert_not_called()
        valid = self.submit_video(output={"audio": True}, references=[reference], selection_policy=selection)
        self.assertEqual(valid.status_code, 202, valid.text)
        job_id = valid.json()["job_id"]
        self.http.side_effect = requests.Timeout("signed data withheld")
        with self.assertRaises(VideoProviderError):
            execute_job(job_id)
        execute_job(job_id)
        self.http.assert_called_once()
        payload = self.http.call_args.kwargs["json"]
        self.assertNotIn("ratio", payload)
        self.assertTrue(payload["generate_audio"])
        self.assertEqual(payload["content"][1]["role"], "first_frame")
        with self.sessions() as db:
            job = db.scalar(select(Job).where(Job.job_id == job_id))
            self.assertIsNone(job.input_json["request"]["output"]["aspect_ratio"])
            self.assertTrue(job.error_message.startswith("VIDEO_SUBMISSION_UNCERTAIN"))
            self.assertEqual(db.scalar(select(func.count()).select_from(ArtifactGeneration)), 0)

    def test_native_formats_and_rangeable_playback_copy(self):
        self.configure_byteplus()
        store = install_storage(self)
        selection = {"mode": "LOCKED", "candidates": [self.selection(STANDARD)]}
        for resolution, data, width, height in (("1080p", self.hd, 1920, 1080), ("4k", self.uhd, 3840, 2160)):
            with self.subTest(resolution=resolution):
                self.http.reset_mock()
                self.http.side_effect = [HTTPResponse({"id": TASK}), HTTPResponse({
                    "id": TASK, "model": STANDARD, "status": "succeeded", "resolution": resolution,
                    "duration": 5, "usage": {"total_tokens": 42000}, "content": {"video_url": URL},
                })]
                self.download.return_value = HTTPResponse(chunks=[data])
                response = self.submit_video(output={"resolution": resolution, "aspect_ratio": "16:9", "audio": True},
                                             selection_policy=selection)
                self.assertEqual(response.status_code, 202, response.text)
                job_id = response.json()["job_id"]
                execute_job(job_id)
                with self.sessions() as db:
                    execution = db.scalar(select(Execution).where(Execution.job_id == job_id))
                    token = execution.metadata_json["continuation"]["id"]
                    self.assertEqual(execution.metadata_json["provider_operation"]["operation_id"], TASK)
                continue_job(job_id, token)
                continue_job(job_id, token)
                self.assertEqual([call.args for call in self.http.call_args_list],
                    [("POST", BASE_URL + TASKS), ("GET", BASE_URL + TASKS + "/" + TASK)])
                with self.sessions() as db:
                    job = db.scalar(select(Job).where(Job.job_id == job_id))
                    self.assertEqual(job.status, "completed", job.error_message)
                    original = db.scalar(select(Artifact).join(ArtifactGeneration).where(ArtifactGeneration.job_id == job_id))
                    artifact_id = original.artifact_id
                    self.assertEqual((original.width, original.height, original.duration_seconds, original.fps),
                                     (width, height, 5.0, 24.0))
                    self.assertEqual(original.sha256, sha256(data).hexdigest())
                    self.assertEqual(original.metadata_json["codec"], "hevc")
                    self.assertEqual(original.metadata_json["pixel_format"], "yuv420p10le")
                    self.assertEqual(original.metadata_json["provider_metadata"]["usage"]["total_tokens"], 42000)
                    self.assertEqual(b"".join(store.iter_bytes(original.storage_uri)), data)
                url = f"/v2/artifacts/{artifact_id}"
                self.assertEqual(self.client.get(url + "/preview").status_code, 200)
                suffix = self.client.get(url + "/content", headers={"Range": "bytes=-128"})
                self.assertEqual((suffix.status_code, suffix.content), (206, data[-128:]))
                if resolution == "4k":
                    received = self.client.post(url + "/playback")
                    self.assertEqual(received.status_code, 200, received.text)
                    copy = self.client.get(url + "/playback").content
                    self.assertEqual(received.json()["sha256"], sha256(copy).hexdigest())
                    self.assertNotEqual(sha256(copy).hexdigest(), sha256(data).hexdigest())
                    self.assertEqual(self.client.get(url + "/playback", headers={"Range": "bytes=0-31"}).content, copy[:32])
                    self.assertEqual(self.client.get(url + "/content").content, data)
                    props = inspect_media(copy, "video")
                    self.assertEqual((props["codec"], props["width"], props["height"], props["duration_seconds"]),
                                     ("h264", 1280, 720, 5.0))
                    with av.open(BytesIO(copy)) as media:
                        self.assertEqual(media.streams.audio[0].codec_context.name, "aac")
                        target = int(4 / media.streams.video[0].time_base)
                        media.seek(target, stream=media.streams.video[0])
                        self.assertTrue(any(frame.pts >= target for frame in media.decode(video=0)))
                    self.assertEqual(self.client.post(url + "/playback").json()["sha256"], received.json()["sha256"])
                    self.user_id = "user-two"
                    self.assertEqual(self.client.get(url + "/playback").status_code, 404)
                    self.user_id = "user-one"
                    with self.sessions() as db:
                        db.get(Artifact, artifact_id).cleanup_started_at = utc_now()
                        db.commit()
                        row = db.get(ArtifactPreview, (artifact_id, "playback", 1))
                        self.assertEqual(row.status, "ready")
                    self.assertEqual(self.client.get(url + "/playback").status_code, 410)
