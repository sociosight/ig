export type MediaKind = "text" | "image" | "video" | "audio";
export type GenerationOperation = "text_to_image" | "image_to_image" | "reference_image_conditioning"
    | "multi_reference_conditioning" | "text_to_video" | "image_to_video" | "image_editing"
    | "inpainting" | "variation" | "upscale" | "text_to_speech" | "text_to_music" | "image_audio_to_video" | "audio_to_video" | "reference_to_video";
export type ImageReferenceRole = "character" | "outfit" | "style" | "pose" | "composition"
    | "environment" | "object" | "vehicle" | "previous_output";
export type ReferenceStrength = "loose" | "normal" | "strong";
export interface ReferenceInputSlot {
    name: string;
    media_types: MediaKind[];
    mime_types: string[];
    roles: string[];
    min_count: number;
    max_count: number;
    max_bytes: number;
    max_total_bytes?: number;
    min_image_edge?: number;
    max_image_edge?: number;
    max_image_pixels?: number;
    min_image_aspect?: number;
    max_image_aspect?: number;
    exclusive_group?: string;
    prompt_label?: string;
    strengths: ReferenceStrength[];
}
export interface TechnicalCapabilities {
    version: 1;
    input_media: MediaKind[];
    output_media: MediaKind[];
    operations: GenerationOperation[];
    execution: {
        mode: "synchronous" | "asynchronous";
        polling_required: boolean;
        webhook_supported: boolean;
        cancellation: "none" | "queue_only" | "cooperative";
        provider_cancellation_supported: boolean;
    };
    reference_inputs?: ReferenceInputSlot[];
    max_total_reference_bytes?: number;
    reference_mime_types: string[];
    output_mime_types: string[];
    max_prompt_characters: number | null;
}
export type MediaType = "image" | "video" | "audio";
export type InterfaceLevel = "easy" | "medium" | "hard";
export type JobStatus = "queued" | "running" | "waiting" | "polling" | "cancel_requested" | "canceled" | "completed" | "failed";
export interface Range { min: number; max: number }
export interface GenerationCapabilities {
    text_to_media: boolean;
    reference_roles: string[];
    max_references: number;
    aspect_ratios: string[];
    resolutions: string[];
    duration_seconds: Range | null;
    audio: boolean;
    native_audio_required?: boolean;
    first_frame_aspect_from_source?: boolean;
    default_resolution?: string;
    higher_cost_resolutions?: string[];
    count: Range;
    layout_types: string[];
    quality_profiles: string[];
    styles: string[];
}
export interface SpeechOptions {
    voice?: string;
    output_format?: string;
    speaking_rate?: number;
    instructions?: string;
}
export interface SpeechCapabilities {
    voices: { id: string; label: string }[];
    default_voice: string;
    formats: { id: string; mime_type: string }[];
    default_format: string;
    max_text_characters: number;
    speaking_rate_range: [number, number] | null;
    max_instructions_characters: number | null;
}
export interface MusicOptions {
    instrumental?: boolean;
    duration_seconds?: number;
    lyrics?: string;
    mood?: string;
    style?: string;
    structure?: string;
    output_format?: "mp3" | "wav";
}
export interface MusicCapabilities {
    formats: ("mp3" | "wav")[];
    default_format: "mp3" | "wav";
    max_prompt_characters: number;
    vocals: boolean;
    max_lyrics_characters: number | null;
    max_target_duration_seconds: number | null;
    prompt_guided_structure: boolean;
}
export interface MediaModel {
    music?: MusicCapabilities;
    speech?: SpeechCapabilities;
    known?: boolean;
    automatic_selection?: boolean;
    enabled?: boolean;
    lifecycle?: { deprecated: boolean; sunset_at: string | null; replacement_model: string | null };
    usable: boolean;
    technical: TechnicalCapabilities | null;
    id: string;
    display_name: string;
    available: boolean;
    supported_interface_levels: InterfaceLevel[];
    selectable_in: InterfaceLevel[];
    capabilities: GenerationCapabilities;
    use_cases: string[];
}
export interface MediaProvider {
    id: string;
    display_name: string;
    configured: boolean;
    enabled: boolean;
    available: boolean;
    default_model: string | null;
    default_model_available: boolean;
    default_model_is_explicit?: boolean;
    models: MediaModel[];
}
export interface MediaCapability {
    id: string;
    available: boolean;
    default_provider: string | null;
    automatic_model?: ModelCandidate;
    providers: MediaProvider[];
    purposes: string[];
}
export interface MediaCapabilities {
    schema_version: 1;
    interface_levels: Record<InterfaceLevel, {
        explicit_provider_selection: boolean;
        explicit_model_selection: boolean;
    }>;
    media_types: MediaCapability[];
}
export interface ImageOutput {
    purpose?: string;
    aspect_ratio?: string;
    quality?: string;
    style?: string;
    count?: number;
}
export interface VideoOutput {
    aspect_ratio?: string | null;
    resolution?: string;
    duration_seconds?: number;
    audio: boolean;
}
export interface ModelCandidate { provider?: string | null; model: string }
export type ModelSelectionPolicy =
    | { mode: "AUTO" }
    | { mode: "LOCKED"; candidates: [{ provider: string; model: string }] }
    | { mode: "PREFERRED"; candidates: ModelCandidate[]; allow_fallback: boolean };
export interface ModelEligibility {
    candidate: ModelCandidate;
    eligible: boolean;
    available?: boolean;
    compatible?: boolean | null;
    reasons: {
        code: string;
        message: string;
        constraint?: {
            field: string;
            requested?: string | number | boolean;
            minimum?: number;
            maximum?: number;
            allowed?: string[];
        };
    }[];
}
export interface SelectionSnapshot {
    policy: ModelSelectionPolicy;
    selected: ModelCandidate | null;
    reason: string;
    fallback_used: boolean;
    rejected?: ModelEligibility[];
}
export interface ModelSelectionResult extends SelectionSnapshot {
    evaluations: ModelEligibility[];
}
export type MediaGenerationRequest = {
    selection_policy?: ModelSelectionPolicy;
    interface_level: InterfaceLevel;
    intent: { description: string };
    advanced?: { provider: string; model?: string };
    references?: { artifact_id: string; role: string; strength?: ReferenceStrength }[];
} & ({ media_type: "image"; output: ImageOutput } | { media_type: "video"; output: VideoOutput }
    | { media_type: "audio"; operation: "text_to_speech"; output: SpeechOptions }
    | { media_type: "audio"; operation: "text_to_music"; output: MusicOptions });
export interface MediaSubmission {
    media_type: MediaType;
    request_id: string;
    job_id?: string;
    status: JobStatus | "generating";
}
export interface GenerationSubmission extends MediaSubmission {
    submitted_at: string;
    prompt: string;
    purpose?: string;
}
export interface ArtifactPreview {
    status: "missing" | "processing" | "ready" | "failed" | "unsupported" | "deleted";
    kind: "thumbnail" | "contact_sheet" | null;
    version: number;
    url: string | null;
    mime_type: string | null;
    width: number | null;
    height: number | null;
    size_bytes: number | null;
    frame_count: number | null;
    positions: number[];
    error_code: string | null;
}
export type ArtifactProvenance = "unknown" | "generated" | "uploaded";
export interface ArtifactInput {
    artifact_id: string;
    position: number;
    relation: "reference";
    role: string;
    strength: string | null;
}
export interface ArtifactPage {
    items: Artifact[];
    next_cursor: string | null;
    has_more: boolean;
}
export interface Artifact {
    content_status?: "active" | "removing" | "removed";
    content_available?: boolean;
    content_removed_at?: string | null;
    content_removal_reason?: string | null;
    preview?: ArtifactPreview;
    provenance?: ArtifactProvenance;
    media_properties?: { width: number | null; height: number | null; duration_seconds: number | null; fps: number | null };
    sha256?: string | null;
    generation?: { job_id: string; execution_id: string } | null;
    inputs?: ArtifactInput[];
    artifact_id: string;
    media_type: MediaKind;
    mime_type: string | null;
    filename: string | null;
    size_bytes: number | null;
    created_at: string;
    metadata: Record<string, unknown> | null;
}
export interface GenerationResult {
    job_id: string;
    request_id?: string;
    media_type: MediaType;
    operation?: "text_to_music";
    status: JobStatus;
    prompt: string;
    provider: string | null;
    model: string | null;
    purpose: string | null;
    created_at: string;
    completed_at: string | null;
    error: string | null;
    artifact: Artifact | null;
}
