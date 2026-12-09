import { useEffect, useRef, useState, type FormEvent } from "react";
import { artifactContentUrl, getArtifact, listArtifactPage } from "../api/artifacts";
import { requestJSON, safeMessage } from "../api/client";
import { cancelJob, getJob, getJobExecutions } from "../api/jobs";
import type { Artifact, JobStatus } from "../types/media";
import { ArtifactVideoPlayback } from "./ArtifactVideoPlayback";

const endpoint = "/v2/media/compositions";

interface Capabilities {
    version: number;
    fit: string[];
    max_duration_ms: number;
    max_video_bytes: number;
    max_music_bytes: number;
}

const fitLabels: Record<string, string> = {
    trim: "Trim, then leave silence",
    loop: "Loop to fill",
    trim_or_loop: "Trim or loop to fill",
};
const terminal = new Set<JobStatus>(["completed", "failed", "canceled"]);

function parseDucking(value: string) {
    return value.split("\n").filter(line => line.trim()).map(line => {
        const fields = line.trim().split(/\s*,\s*/);
        if (fields.length !== 3 || !fields.every(field => /^-?\d+(?:\.\d+)?$/.test(field))) {
            throw new Error("Enter each ducking interval as start ms, end ms, gain dB.");
        }
        const [start_ms, end_ms, gain_db] = fields.map(Number);
        return { start_ms, end_ms, gain_db };
    });
}

function ArtifactChoice({ kind, artifacts, name, limit }: {
    kind: "Video" | "Music";
    artifacts: Artifact[];
    name: string;
    limit: number;
}) {
    return <label>{kind} Artifact
        <input name={name} list={name} maxLength={36} required autoComplete="off" />
        <datalist id={name}>
            {artifacts.filter(item => item.content_available !== false && !item.content_removed_at && (item.size_bytes ?? 0) <= limit).map(item =>
                <option value={item.artifact_id} label={item.filename ?? item.artifact_id} key={item.artifact_id} />)}
        </datalist>
    </label>;
}

export function CompositionLab() {
    const [capabilities, setCapabilities] = useState<Capabilities>();
    const [videos, setVideos] = useState<Artifact[]>([]);
    const [music, setMusic] = useState<Artifact[]>([]);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [status, setStatus] = useState<JobStatus>();
    const [pollFailed, setPollFailed] = useState(false);
    const [refresh, setRefresh] = useState(0);
    const [result, setResult] = useState<Artifact>();
    const [jobId, setJobId] = useState(() => new URLSearchParams(window.location.search).get("job") ?? "");
    const [sources, setSources] = useState<{ video: string; music: string }>();
    const lastSubmission = useRef<{ body: string; key: string }>(null);
    const active = Boolean(jobId && (!status || !terminal.has(status)));

    useEffect(() => {
        const controller = new AbortController();
        void Promise.all([
            requestJSON<Capabilities>(`${endpoint}/capabilities`, { signal: controller.signal }),
            listArtifactPage({ media_type: "video", page_size: 50 }, controller.signal),
            listArtifactPage({ media_type: "audio", page_size: 50 }, controller.signal),
        ]).then(([capability, videoPage, audioPage]) => {
            setCapabilities(capability);
            setVideos(videoPage.items);
            setMusic(audioPage.items.filter(item =>
                ["audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave"].includes(item.mime_type ?? "")));
        }).catch(failure => {
            if (!controller.signal.aborted) setError(safeMessage(failure.message));
        });
        return () => controller.abort();
    }, []);

    useEffect(() => {
        if (!jobId) return;
        const controller = new AbortController();
        let timer: ReturnType<typeof setTimeout> | undefined;

        async function poll() {
            try {
                const job = await getJob(jobId, controller.signal);
                if (controller.signal.aborted) return;
                if (job.capability !== "soundtrack.compose") throw new Error("This Job is not a soundtrack composition.");
                setStatus(job.status);
                const inputs = job.input.composition as { video_artifact_id: string; music_artifact_id: string };
                setSources({ video: inputs.video_artifact_id, music: inputs.music_artifact_id });
                if (!terminal.has(job.status)) {
                    timer = setTimeout(() => void poll(), 2000);
                    return;
                }
                if (job.status === "failed") setError(safeMessage(job.error_message));
                if (job.status === "completed") {
                    const executions = await getJobExecutions(jobId, controller.signal);
                    const artifactId = executions.find(item => item.status === "completed")?.metadata?.artifact_id;
                    if (!artifactId) throw new Error("The completed Job has no published Artifact.");
                    const artifact = await getArtifact(artifactId, controller.signal);
                    if (!controller.signal.aborted) setResult(artifact);
                }
            } catch (failure) {
                if (!controller.signal.aborted) {
                    setPollFailed(true);
                    setError(safeMessage(failure instanceof Error ? failure.message : null));
                }
            }
        }

        void poll();
        return () => { controller.abort(); clearTimeout(timer); };
    }, [jobId, refresh]);

    async function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (busy || !capabilities) return;
        const data = new FormData(event.currentTarget);
        setError("");
        setBusy(true);
        try {
            const video = String(data.get("video") ?? "").trim(), music = String(data.get("music") ?? "").trim();
            const body = JSON.stringify({
                video_artifact_id: video,
                music_artifact_id: music,
                plan: {
                    version: capabilities.version, fit: data.get("fit"), music_gain_db: Number(data.get("gain")),
                    fade_in_ms: Number(data.get("fade_in")), fade_out_ms: Number(data.get("fade_out")),
                    ducking: parseDucking(String(data.get("ducking") ?? "")),
                },
            });
            if (lastSubmission.current?.body !== body) lastSubmission.current = { body, key: crypto.randomUUID() };
            const accepted = await requestJSON<{ job_id: string; status: JobStatus }>(`${endpoint}/soundtrack`, {
                method: "POST", body,
                headers: { "Content-Type": "application/json", "Idempotency-Key": lastSubmission.current.key },
            });
            setSources({ video, music });
            if (jobId !== accepted.job_id) {
                setResult(undefined);
                setPollFailed(false);
                setJobId(accepted.job_id);
            }
            setStatus(accepted.status);
            const url = new URL(window.location.href);
            url.searchParams.set("job", accepted.job_id);
            window.history.replaceState(window.history.state, "", url);
            lastSubmission.current = null;
        } catch (failure) {
            setError(safeMessage(failure instanceof Error ? failure.message : null));
        } finally {
            setBusy(false);
        }
    }

    async function cancel() {
        if (!jobId) return;
        try {
            setStatus((await cancelJob(jobId)).status);
        } catch (failure) {
            setError(safeMessage(failure instanceof Error ? failure.message : null));
        }
    }

    return <section className="settings-card workflow-lab">
        <h1>Composition Lab</h1>
        {capabilities && <>
            <p>Choose or paste Artifact IDs for an MP4 video up to {capabilities.max_duration_ms / 1000} seconds and an MP3 or WAV track.</p>
            <form onSubmit={event => void submit(event)}>
                <ArtifactChoice kind="Video" name="video" artifacts={videos} limit={capabilities.max_video_bytes} />
                <ArtifactChoice kind="Music" name="music" artifacts={music} limit={capabilities.max_music_bytes} />
                <label>Duration fitting<select name="fit" defaultValue="trim_or_loop">
                    {capabilities.fit.map(fit => <option value={fit} key={fit}>{fitLabels[fit] ?? fit}</option>)}
                </select></label>
                <label>Music gain (dB)<input name="gain" type="number" min={-60} max={12} step={0.5} defaultValue={-16} required /></label>
                <label>Fade in (ms)<input name="fade_in" type="number" min={0} max={10000} defaultValue={0} required /></label>
                <label>Fade out (ms)<input name="fade_out" type="number" min={0} max={10000} defaultValue={0} required /></label>
                <label>Ducking intervals (optional)
                    <textarea name="ducking" rows={3} maxLength={1024} aria-describedby="ducking-format" />
                </label>
                <p id="ducking-format">One interval per line. Enter start ms, end ms, and reduction in dB, for example 2000, 3500, -12.</p>
                <button type="submit" className="primary-button" disabled={busy || active}>Compose soundtrack</button>
            </form>
        </>}
        {jobId && <p role="status">Job <code>{jobId}</code> · {status ?? "Loading"}{" "}
            {pollFailed && <button type="button" onClick={() => {
                setPollFailed(false);
                setError("");
                setRefresh(value => value + 1);
            }}>Check status</button>}
            {active && status !== "cancel_requested" && <button type="button" onClick={() => void cancel()}>Cancel</button>}
        </p>}
        {error && <p className="error" role="alert">{error}</p>}
        {sources && <p><a href={artifactContentUrl(sources.video)} download>Download source video</a>{" · "}
            <a href={artifactContentUrl(sources.music)} download>Download source music</a></p>}
        {result && <div>
            <video key={result.artifact_id} className="media-preview" aria-label="Composed video"
                controls preload="metadata" src={artifactContentUrl(result.artifact_id)} />
            {result.metadata?.codec === "hevc" && <ArtifactVideoPlayback key={result.artifact_id} artifactId={result.artifact_id} />}
            <p><a href={artifactContentUrl(result.artifact_id)} download>Download composed video</a></p>
        </div>}
    </section>;
}
