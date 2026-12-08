import { useState } from "react";
import { artifactPlaybackUrl, prepareArtifactPlayback } from "../api/artifacts";

export function ArtifactVideoPlayback({ artifactId }: { artifactId: string }) {
    const [status, setStatus] = useState<"idle" | "busy" | "processing" | "ready" | "failed">("idle");
    async function prepare() {
        setStatus("busy");
        try {
            setStatus((await prepareArtifactPlayback(artifactId)).status);
        } catch {
            setStatus("failed");
        }
    }
    if (status === "ready") return <video className="media-preview" aria-label="Compatible video playback"
        controls preload="metadata" src={artifactPlaybackUrl(artifactId)} />;
    return <div>
        <button type="button" className="secondary-button" disabled={status === "busy"} onClick={() => void prepare()}>
            {status === "busy" ? "Preparing playback…" : status === "processing" ? "Check compatible playback" : "Prepare compatible playback"}
        </button>
        {status === "processing" && <p role="status">A compatible copy is being prepared.</p>}
        {status === "failed" && <p role="status">Compatible playback is unavailable. The native video is available to download.</p>}
    </div>;
}
