import { memo } from "react";
import { ArtifactVideoPlayback } from "./ArtifactVideoPlayback";
import { ArtifactAudio } from "./ArtifactAudio";
import { ArtifactPreviewImage } from "./ArtifactPreviewImage";
import { ArtifactLink } from "./ArtifactAsset";
import { artifactContentUrl } from "../api/artifacts";
import { safeMessage } from "../api/client";
import { humanize } from "../lib/generation";
import type { GenerationResult } from "../types/media";

function time(value: string) { return Number.isNaN(Date.parse(value)) ? "—" : new Date(value).toLocaleString(); }

export const MediaResultCard = memo(function MediaResultCard({ result }: { result: GenerationResult }) {
    const url = result.artifact ? artifactContentUrl(result.artifact.artifact_id) : null;
    const duration = result.artifact?.media_properties?.duration_seconds;
    const audioReady = result.media_type === "audio" && result.artifact?.content_available !== false;
    const nativeHevc = result.media_type === "video" && result.artifact?.metadata?.codec === "hevc";
    return <article className="media-result">
        <div className="result-heading"><strong>{result.operation === "text_to_music" ? "Music" : humanize(result.media_type)}</strong>
            <span className={`job-status ${result.status}`}>{humanize(result.status)}</span></div>
        {url && result.artifact ? result.media_type === "audio"
            ? <ArtifactAudio artifactId={result.artifact.artifact_id} />
            : <ArtifactPreviewImage key={result.artifact.artifact_id}
            artifactId={result.artifact.artifact_id} previewUrl={result.artifact.preview?.url}
            originalUrl={url} className="media-preview" alt={`${result.media_type} preview: ${result.prompt}`} />
            : <div className="media-placeholder">{result.status === "completed"
                ? "Output is not available yet." : result.status === "failed" ? "Generation failed"
                : result.status === "canceled" ? "Generation canceled" : result.status === "cancel_requested"
                ? "Cancellation requested" : "Generation in progress"}</div>}
        <p className="result-prompt">{result.prompt}</p>
        <dl className="result-meta">
            <div><dt>Provider</dt><dd>{result.provider ?? "Auto · awaiting resolution"}</dd></div>
            <div><dt>Model</dt><dd>{result.model ?? "—"}</dd></div>
            {audioReady && duration != null && <div><dt>Actual duration</dt><dd>{duration.toFixed(2)} s</dd></div>}
            {result.purpose && <div><dt>Purpose</dt><dd>{humanize(result.purpose)}</dd></div>}
            <div><dt>Created</dt><dd><time dateTime={result.created_at}>{time(result.created_at)}</time></dd></div>
            {result.completed_at && <div><dt>Finished</dt><dd><time dateTime={result.completed_at}>{time(result.completed_at)}</time></dd></div>}
        </dl>
        {result.error && <p className="error" role="alert">{safeMessage(result.error)}</p>}
        {nativeHevc && result.artifact && result.artifact.content_available !== false &&
            <ArtifactVideoPlayback key={result.artifact.artifact_id} artifactId={result.artifact.artifact_id} />}
        {url && <ArtifactLink href={url} target="_blank" rel="noreferrer">Open {result.media_type} output</ArtifactLink>}
        {url && audioReady && <ArtifactLink href={url} download={result.artifact?.filename ?? "audio"}>Download audio</ArtifactLink>}
        {url && nativeHevc && result.artifact?.content_available !== false &&
            <ArtifactLink href={url} download={result.artifact?.filename ?? "native-video.mp4"}>Download native MP4</ArtifactLink>}
    </article>;
});
