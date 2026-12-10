import { compilePrompt, type ArtifactMention } from "./mentions";
import { referenceErrors, sharedReferenceSlots, structuredReferences, type Attachment, type ReferenceLimits } from "./references";
import type { ModelSelectionPolicy, Artifact, GenerationCapabilities, GenerationResult, GenerationSubmission, InterfaceLevel,
    MediaCapabilities, MediaCapability, MediaGenerationRequest, MediaModel, MediaType, MusicOptions, SpeechCapabilities, SpeechOptions } from "../types/media";
import type { JobDetail } from "../types/Job";
import type { JobExecution } from "../api/executions";

export const POLL_INTERVAL_MS = 3000;
export function isActiveStatus(status: string) { return ["queued", "running", "waiting", "polling", "cancel_requested"].includes(status); }
export function humanize(value: string) { return value.replaceAll("_", " ").replace(/\b\w/g, c => c.toUpperCase()); }
function record(value: unknown): Record<string, unknown> { return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {}; }
function text(value: unknown): string | null { return typeof value === "string" && value.length > 0 ? value : null; }
export function generationMediaType(capability: string): MediaType | null {
    return capability === "image.generate" ? "image" : capability === "video.generate" ? "video" : capability === "audio.generate" ? "audio" : null;
}

export function modelSelectionPolicy(provider?: string, model?: string): ModelSelectionPolicy {
    return provider && model ? { mode: "LOCKED", candidates: [{ provider, model }] } : { mode: "AUTO" };
}

export function videoOperation(references: Attachment[]) {
    if (references.some(ref => ref.role === "voice_track")) {
        return references.some(ref => ref.role !== "voice_track") ? "image_audio_to_video" : "audio_to_video";
    }
    if (references.some(ref => ref.role !== "first_frame" && ref.role !== "last_frame")) return "reference_to_video";
    return references.length ? "image_to_video" : "text_to_video";
}

export interface LabForm {
    speech?: SpeechOptions;
    audioOperation?: "text_to_speech" | "text_to_music";
    music?: MusicOptions;
    mentions: ArtifactMention[];
    references: Attachment[];
    mode: InterfaceLevel; media: MediaType; prompt: string; purpose: string;
    provider: string; model: string; aspect: string; quality: string; style: string;
    resolution: string; duration?: number | null; audio: boolean; audioExplicit?: boolean; count: number | null;
}
export const INITIAL_FORM: LabForm = {
    mentions: [], references: [],
    mode: "easy", media: "image", prompt: "", purpose: "general", provider: "", model: "",
    aspect: "", quality: "", style: "", resolution: "", audio: false, count: null,
};

export function eligibleModels(media: MediaCapability, mode: InterfaceLevel): MediaModel[] {
    return media.providers.filter(provider => provider.available).flatMap(provider => provider.models)
        .filter(model => model.available && model.usable !== false && model.enabled !== false && model.supported_interface_levels.includes(mode)
            && model.capabilities.text_to_media && model.capabilities.layout_types.includes("single"));
}
export function availableMedia(capabilities: MediaCapabilities, mode: InterfaceLevel) {
    return capabilities.media_types.filter(media => (media.id === "image" || media.id === "video" || media.id === "audio")
        && media.available && eligibleModels(media, mode).length > 0);
}

export function sharedControls(models: MediaModel[]): GenerationCapabilities | null {
    if (!models.length) return null;
    const controls = models.map(model => model.capabilities);
    const first = controls[0];
    const common = (key: "aspect_ratios" | "resolutions" | "quality_profiles" | "styles" | "layout_types") =>
        first[key].filter(value => controls.every(control => control[key].includes(value)));
    const count = { min: Math.max(...controls.map(c => c.count.min)), max: Math.min(...controls.map(c => c.count.max)) };
    if (count.min > count.max) return null;
    const durations = controls.map(c => c.duration_seconds);
    const duration = durations.every(value => value !== null)
        ? { min: Math.max(...durations.map(value => value!.min)), max: Math.min(...durations.map(value => value!.max)) } : null;
    if (duration && duration.min > duration.max) return null;
    return { ...first, count, duration_seconds: duration, audio: controls.every(c => c.audio),
        native_audio_required: controls.every(c => c.native_audio_required),
        first_frame_aspect_from_source: controls.every(c => c.first_frame_aspect_from_source),
        aspect_ratios: common("aspect_ratios"), resolutions: common("resolutions"),
        quality_profiles: common("quality_profiles"), styles: common("styles"), layout_types: common("layout_types") };
}

function choice(current: string, options: string[], preferred = "") {
    return options.includes(current) ? current : options.includes(preferred) ? preferred : options[0] ?? "";
}
function bounded(value: number | null, range: { min: number; max: number } | null) {
    return range ? Math.max(range.min, Math.min(range.max, Number.isFinite(value) && value !== null ? Math.round(value) : range.min)) : null;
}

function videoDurationError(value: number | null, range: { min: number; max: number } | null, explicit: boolean) {
    if (!range) return explicit ? "Choose a model that supports a video duration." : null;
    if (value === null || !Number.isInteger(value) || value < range.min || value > range.max) {
        return `Enter a whole number between ${range.min} and ${range.max} seconds.`;
    }
    return null;
}

export function resolveLabForm(capabilities: MediaCapabilities, form: LabForm) {
    const mediaOptions = availableMedia(capabilities, form.mode);
    const media = form.media === "audio"
        ? capabilities.media_types.find(item => item.id === "audio")
        : mediaOptions.find(item => item.id === form.media) ?? mediaOptions[0];
    const rules = capabilities.interface_levels[form.mode];
    const eligible = media ? eligibleModels(media, form.mode) : [];
    const audioOperations = [
        ...(eligible.some(model => model.speech) ? ["text_to_speech" as const] : []),
        ...(eligible.some(model => model.music) ? ["text_to_music" as const] : []),
    ];
    const audioOperation = form.audioOperation ?? audioOperations[0] ?? "text_to_speech";
    const matchesAudioOperation = (model: MediaModel) => media?.id !== "audio"
        || (audioOperation === "text_to_music" ? !!model.music : !!model.speech);
    const available = eligible.filter(matchesAudioOperation);
    const providers = media?.providers.filter(provider => provider.available && provider.models.some(model =>
        available.includes(model) && model.selectable_in.includes(form.mode))) ?? [];
    const provider = rules.explicit_provider_selection ? providers.find(item => item.id === form.provider) : undefined;
    const models = provider?.models.filter(model => model.available && model.usable !== false && model.enabled !== false && model.supported_interface_levels.includes(form.mode)
        && model.selectable_in.includes(form.mode) && model.capabilities.text_to_media && model.capabilities.layout_types.includes("single")
        && matchesAudioOperation(model)) ?? [];
    const selectedModel = rules.explicit_model_selection ? models.find(model => model.id === form.model) : undefined;
    const declaredDefault = media?.automatic_model;
    const automatic = !provider && declaredDefault ? media?.providers
        .find(item => item.id === declaredDefault.provider)?.models.find(item => item.id === declaredDefault.model && available.includes(item)) : undefined;
    const providerDefault = models.find(model => model.id === provider?.default_model
        && (model.automatic_selection !== false || provider?.default_model_is_explicit));
    const preferred = selectedModel ?? (media?.id === "video" ? (providerDefault ?? automatic) : undefined);
    const fallbackModels = media?.id === "video" ? available.filter(model => model.automatic_selection !== false) : available;
    const controls = sharedControls(preferred ? [preferred] : provider ? models : fallbackModels);
    const referenceModels = preferred ? [preferred] : provider ? models.filter(model => model.id === provider.default_model) : fallbackModels;
    const referenceSlots = sharedReferenceSlots(referenceModels.map(model => model.technical?.reference_inputs ?? []));
    const declaredCountLimits = referenceModels.flatMap(model => model.capabilities.max_references ?? []);
    const declaredByteLimits = referenceModels.flatMap(model => model.technical?.max_total_reference_bytes ?? []);
    const referenceLimits: ReferenceLimits | undefined = media?.id === "video" && referenceModels.length ? {
        maxCount: declaredCountLimits.length ? Math.min(...declaredCountLimits) : undefined,
        maxBytes: declaredByteLimits.length ? Math.min(...declaredByteLimits) : undefined,
    } : undefined;
    const validDefault = !provider || !!(provider.default_model_available && providerDefault);
    const sourceAspect = media?.id === "video" && !!controls?.first_frame_aspect_from_source && videoOperation(form.references) === "image_to_video";
    const videoControlError = media?.id !== "video" ? null :
        sourceAspect && form.aspect ? "Use the source aspect ratio or choose a model that supports the selected ratio." :
        controls?.native_audio_required && form.audioExplicit && !form.audio ? "This model requires native audio. Enable it or choose another model." :
        form.resolution && !controls?.resolutions.includes(form.resolution) ? "Choose a resolution supported by the selected model." :
        !sourceAspect && form.aspect && !controls?.aspect_ratios.includes(form.aspect) ? "Choose an aspect ratio supported by the selected model." :
        form.audio && !controls?.audio ? "Choose a model that supports audio, or turn audio off." : null;
    const audioProvider = media?.providers.find(item => item.default_model_is_explicit &&
        item.models.some(model => model.id === item.default_model && available.includes(model)))
        ?? media?.providers.find(item => item.id === media.default_provider &&
            item.models.some(model => model.id === item.default_model && available.includes(model)))
        ?? media?.providers.find(item => item.models.some(model => available.includes(model)));
    const audioModel = media?.id === "audio" ? (selectedModel ?? (provider ? providerDefault :
        audioProvider?.models.find(model => model.id === audioProvider.default_model && available.includes(model))
        ?? available[0])) : undefined;
    const speech = audioModel?.speech;
    const music = audioModel?.music;
    const target = form.music?.duration_seconds;
    const musicError = music && target !== undefined && (!music.max_target_duration_seconds
        || !Number.isInteger(target) || target < 1 || target > music.max_target_duration_seconds)
        ? "Choose a supported target duration for this music model." : null;
    const durationRange = controls?.duration_seconds ?? null;
    // Undefined is an untouched choice. Null is an empty field while editing.
    const duration = durationRange ? (form.duration === undefined ? bounded(5, durationRange) : form.duration) : null;
    const durationError = media?.id === "video"
        ? videoDurationError(duration, durationRange, form.duration != null) : null;
    const values = { ...form, media: (media?.id ?? form.media) as MediaType,
        provider: provider?.id ?? "", model: selectedModel?.id ?? "",
        purpose: choice(form.purpose, media?.purposes ?? [], "general"),
        aspect: sourceAspect ? "" : (media?.id === "video" && form.aspect) || choice(form.aspect, controls?.aspect_ratios ?? []),
        quality: choice(form.quality, controls?.quality_profiles ?? [], "standard"),
        style: choice(form.style, controls?.styles ?? [], "auto"),
        resolution: (media?.id === "video" && form.resolution) || choice(form.resolution, controls?.resolutions ?? [], controls?.default_resolution),
        duration,
        count: bounded(form.count, controls?.count ?? null), audio: media?.id === "video" ? (form.audio || !!controls?.native_audio_required) : false,
    };
    return { mediaOptions, media, providers, provider, models, controls, values, referenceSlots, referenceLimits,
        audioOperations, audioOperation, speech, music, musicError, durationError, videoControlError, sourceAspect,
        preferredName: automatic?.display_name ?? audioModel?.display_name, providerDefaultAvailable: validDefault,
        usable: !!media && !!controls && (!!selectedModel || validDefault) && (media.id !== "audio" || !!audioModel) };
}

export function resolveSpeechOptions(capabilities: SpeechCapabilities, options?: SpeechOptions): SpeechOptions {
    return {
        voice: capabilities.voices.some(voice => voice.id === options?.voice) ? options?.voice : capabilities.default_voice,
        output_format: capabilities.formats.some(format => format.id === options?.output_format) ? options?.output_format : capabilities.default_format,
    };
}

export function buildMediaRequest(capabilities: MediaCapabilities, form: LabForm): MediaGenerationRequest {
    const { values, usable, controls, referenceSlots, referenceLimits, speech, music, musicError, durationError, videoControlError } = resolveLabForm(capabilities, form);
    if (!usable) throw new Error("Choose an available media type and a supported model or default.");
    if (durationError || videoControlError) throw new Error(durationError || videoControlError || "Unsupported video option");
    if (musicError) throw new Error(musicError);
    if (!values.prompt.trim()) throw new Error("Describe what you want to generate.");
    const errors = referenceErrors(form.references, referenceSlots, referenceLimits);
    if (errors.length) throw new Error(errors[0]);
    const base = { ...(form.references.length ? { references: structuredReferences(form.references) } : {}), interface_level: values.mode, intent: { description: compilePrompt(form, referenceSlots, values.media === "video") },
        ...(values.provider ? { advanced: { provider: values.provider, ...(values.model ? { model: values.model } : {}) } } : {}) };
    if (values.media === "audio" && speech) return {
        ...base, media_type: "audio", operation: "text_to_speech", output: resolveSpeechOptions(speech, values.speech),
    };
    if (values.media === "audio" && music) {
        const { lyrics, ...options } = values.music ?? {};
        return { ...base, media_type: "audio", operation: "text_to_music",
            output: { instrumental: true, ...options, ...(lyrics?.trim() ? { lyrics: lyrics.trim() } : {}) } };
    }
    const aspect = values.aspect ? { aspect_ratio: values.aspect } : {};
    if (values.media === "image") return { ...base, media_type: "image", output: {
        ...aspect, ...(values.purpose ? { purpose: values.purpose } : {}),
        ...(values.count !== null ? { count: values.mode === "easy" ? controls!.count.min : values.count } : {}),
        ...(values.mode !== "easy" ? { ...(values.quality ? { quality: values.quality } : {}), ...(values.style ? { style: values.style } : {}) } : {}),
    } };
    return { ...base, media_type: "video", output: { ...aspect, audio: values.audio,
        ...(values.resolution ? { resolution: values.resolution } : {}),
        ...(values.duration !== null ? { duration_seconds: values.duration } : {}),
    } };
}

export function latestExecution(executions: JobExecution[]) {
    return executions.reduce<JobExecution | undefined>((latest, current) => !latest || current.attempt > latest.attempt ? current : latest, undefined);
}
export function executionArtifactId(execution?: JobExecution): string | null {
    return execution?.status === "completed" ? text(execution.metadata?.artifact_id) : null;
}
export function resultFromJob(job: JobDetail, execution?: JobExecution, artifact: Artifact | null = null): GenerationResult {
    const media = generationMediaType(job.capability);
    if (!media) throw new Error("This Job is not a supported media generation.");
    const request = media === "image" ? job.input : record(job.input.request);
    const selection = record(job.input.selection);
    const output = record(request.output);
    const metadata = artifact?.metadata ?? {};
    return { job_id: job.job_id, request_id: text(job.input.request_id) ?? undefined, media_type: media,
        ...(media === "audio" && request.operation === "text_to_music" ? { operation: "text_to_music" as const } : {}),
        status: job.status, prompt: text(record(request.intent).description) ?? text(job.input.prompt) ?? "Prompt unavailable",
        provider: execution?.provider ?? text(metadata.provider) ?? text(selection.provider),
        model: execution?.model ?? text(metadata.model) ?? text(selection.model),
        purpose: media === "image" ? text(selection.purpose) ?? text(output.purpose) : null,
        created_at: job.created_at, completed_at: job.completed_at,
        error: job.error_message ?? execution?.error_message ?? null, artifact };
}
export function matchesSubmission(result: GenerationResult, receipt: GenerationSubmission) {
    return receipt.job_id ? result.job_id === receipt.job_id
        : receipt.media_type === "image" && !!receipt.request_id && result.media_type === "image" && result.request_id === receipt.request_id;
}
export function pendingReceipt(receipt: GenerationSubmission, results: GenerationResult[], now = Date.now()) {
    return !results.some(result => matchesSubmission(result, receipt)) && now - Date.parse(receipt.submitted_at) < 60_000;
}
