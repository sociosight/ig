import { ArtifactPromptEditor } from "./ArtifactPromptEditor";
import { mentionErrors, updateAttachments } from "../lib/mentions";
import { ReferenceAttachments } from "./ReferenceAttachments";
import { referenceErrors } from "../lib/references";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { getMediaCapabilities, inspectMediaSelection, submitMedia } from "../api/media";
import { ApiError, safeMessage } from "../api/client";
import { buildMediaRequest, humanize, INITIAL_FORM, matchesSubmission, modelSelectionPolicy, pendingReceipt, resolveLabForm, resolveSpeechOptions, videoOperation, type LabForm } from "../lib/generation";
import type { GenerationResult, GenerationSubmission, InterfaceLevel, MediaCapabilities, MediaType } from "../types/media";
import { SpeechControls } from "./SpeechControls";
import { GenerationControls } from "./GenerationControls";
import { MediaResultCard } from "./MediaResultCard";
import { LegacyImageHistory } from "./LegacyImageHistory";
import { editorFormErrors, restrictedCapabilities, type EditorPolicy } from "../lib/editor";
import type { MediaGenerationRequest, ModelSelectionResult } from "../types/media";

import { getTextCapabilities, type TextCapabilities } from "../api/text";
import { TextGenerationPanel } from "./TextGenerationPanel";

interface Props {
    results: GenerationResult[]; receipts: GenerationSubmission[]; loading: boolean;
    error: string | null; onRefresh: () => void; onAccepted: (receipt: GenerationSubmission) => void;
    editor?: { initialForm: LabForm; policy: EditorPolicy; draftErrors: string[];
        submit: (request: MediaGenerationRequest, signal?: AbortSignal) => Promise<GenerationSubmission> };
}
export function GenerationLab({ results, receipts, loading, error, onRefresh, onAccepted, editor }: Props) {
    const [capabilities, setCapabilities] = useState<MediaCapabilities | null>(null);
    const [textCapabilities, setTextCapabilities] = useState<TextCapabilities | null>(null);
    const [textSelected, setTextSelected] = useState(false);
    const [textCapabilityError, setTextCapabilityError] = useState("");
    const [capLoading, setCapLoading] = useState(true);
    const [capError, setCapError] = useState<string | null>(null);
    const [revision, setRevision] = useState(0);
    const [form, setForm] = useState<LabForm>(editor?.initialForm ?? INITIAL_FORM);
    const [draftTouched, setDraftTouched] = useState(false);
    const [submitting, setSubmitting] = useState(false);
    const [submitError, setSubmitError] = useState<string | null>(null);
    const [acceptedMessage, setAcceptedMessage] = useState(false);
    const [eligibility, setEligibility] = useState<ModelSelectionResult | null>(null);
    const [selectionError, setSelectionError] = useState("");
    const checkingSelection = useRef<AbortController | null>(null);
    const submittingRequest = useRef<AbortController | null>(null);
    useEffect(() => {
        const controller = new AbortController();
        void getMediaCapabilities(controller.signal).then(value => {
            if (!controller.signal.aborted) { setCapabilities(editor ? restrictedCapabilities(value, editor.policy) : value); setCapError(null); }
        }).catch(error => { if (!controller.signal.aborted) setCapError(safeMessage(error instanceof Error ? error.message : null)); })
            .finally(() => { if (!controller.signal.aborted) setCapLoading(false); });
        return () => controller.abort();
    }, [revision, editor]);
    useEffect(() => {
        if (editor) return;
        const controller = new AbortController();
        void getTextCapabilities(controller.signal).then(value => {
            if (!controller.signal.aborted) { setTextCapabilities(value); setTextCapabilityError(""); }
        }).catch(() => {
            if (!controller.signal.aborted) setTextCapabilityError("Unable to refresh text capabilities.");
        });
        return () => controller.abort();
    }, [revision, editor]);
    useEffect(() => () => {
        submittingRequest.current?.abort();
        checkingSelection.current?.abort();
    }, []);
    const resolved = capabilities ? resolveLabForm(capabilities, form) : null;
    const attachmentErrors = resolved ? [...referenceErrors(form.references, resolved.referenceSlots, resolved.referenceLimits), ...mentionErrors(form, resolved.referenceSlots)] : [];
    const preservedErrors = editor && capabilities ? editorFormErrors(capabilities, form) : [];
    const operation = form.media === "audio" ? (resolved?.audioOperation ?? "text_to_speech") : form.media === "video" ? videoOperation(form.references) : (form.references.length ? "reference_image_conditioning" : "text_to_image");
    if (editor?.policy.allowed_operations.length && !editor.policy.allowed_operations.includes(operation)) preservedErrors.push("This operation is excluded by the editor policy.");
    function update(patch: Partial<LabForm>) {
        setDraftTouched(true);
        checkingSelection.current?.abort();
        setEligibility(null);
        setSelectionError("");
        setForm(previous => ({ ...(!editor && capabilities ? resolveLabForm(capabilities, previous).values : previous),
            ...(previous.media === "video" ? { aspect: previous.aspect, resolution: previous.resolution, audio: previous.audio } : {}),
            duration: previous.duration, ...patch }));
    }
    function requestForSubmission(catalog: MediaCapabilities): MediaGenerationRequest {
        const request = buildMediaRequest(catalog, form);
        if (editor) return request;
        const model = request.advanced?.model ?? resolved?.provider?.default_model;
        return { ...request, advanced: undefined, selection_policy: modelSelectionPolicy(request.advanced?.provider, model ?? undefined) };
    }
    async function checkSelection() {
        if (!capabilities) return;
        checkingSelection.current?.abort();
        const controller = new AbortController();
        checkingSelection.current = controller;
        setSelectionError("");
        try {
            const result = await inspectMediaSelection(requestForSubmission(capabilities), controller.signal);
            if (!controller.signal.aborted) setEligibility(result);
        } catch (failure) {
            if (!controller.signal.aborted) setSelectionError(safeMessage(failure instanceof Error ? failure.message : null));
        }
    }
    async function generate(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (!capabilities || submittingRequest.current) return;
        const controller = new AbortController();
        submittingRequest.current = controller;
        setSubmitting(true); setSubmitError(null); setAcceptedMessage(false);
        try {
            const receipt = await (editor?.submit ?? submitMedia)(requestForSubmission(capabilities), controller.signal);
            if (!controller.signal.aborted) { onAccepted(receipt); setAcceptedMessage(true); }
        } catch (error) {
            if (!controller.signal.aborted) {
                const uncertain = !(error instanceof ApiError) || error.status >= 500;
                setSubmitError(safeMessage(error instanceof Error ? error.message : null)
                    + (uncertain ? " Submission may have been accepted. Check Jobs before submitting again." : ""));
                onRefresh();
            }
        } finally {
            submittingRequest.current = null;
            if (!controller.signal.aborted) setSubmitting(false);
        }
    }
    const unmatched = receipts.filter(receipt => !results.some(result => matchesSubmission(result, receipt)));
    return <>
        <div className="lab-heading"><div><h1>{editor ? "Advanced Generation Editor" : "Generation Lab"}</h1><p>Generate through your tenant’s available capabilities.</p></div>
            <button type="button" className="secondary-button" disabled={capLoading} onClick={() => { checkingSelection.current?.abort(); setEligibility(null); setSelectionError(""); setCapLoading(true); setCapError(null); setRevision(value => value + 1); }}>Refresh capabilities</button></div>
        {capLoading && <p role="status">Loading generation capabilities…</p>}
        {capError && <div className="error" role="alert">{capError} You can still use Jobs and Executions.</div>}
        {editor && !draftTouched && editor.draftErrors.map(message => <p key={message} role="alert" className="error">{message}</p>)}
        {preservedErrors.map(message => <p key={message} role="alert" className="error">{message}</p>)}
        {editor && preservedErrors.length > 0 && <p className="lab-help">Preserved selection: {form.media} · {form.provider || "Auto provider"} · {form.model || "Auto model"} · {form.aspect} · {form.resolution} {form.duration != null ? `· ${form.duration}s` : ""}</p>}
        {!capLoading && !capError && resolved && capabilities && <form className="lab-form" onSubmit={generate}>
            <fieldset hidden={textSelected} disabled={submitting || editor?.policy.model_switching === false} className="lab-fieldset"><legend>Mode</legend><div className="lab-segments">
                {(Object.keys(capabilities.interface_levels).filter(mode => ["easy", "medium", "hard"].includes(mode)) as InterfaceLevel[]).map(mode => <button type="button" key={mode}
                    aria-pressed={form.mode === mode} onClick={() => update({ mode, provider: "", model: "" })}>{humanize(mode)}</button>)}
            </div></fieldset>
            {resolved.mediaOptions.length === 0 && !textCapabilities ? <p className="empty">No media generation capabilities are available in this mode for your tenant.</p> : <>
                <fieldset disabled={submitting} className="lab-fieldset"><legend>Media</legend><div className="lab-segments">
                    {capabilities.media_types.filter(media => media.id === "image" || media.id === "video" || (media.id === "audio" && resolved.mediaOptions.includes(media))).map(media => <button type="button" key={media.id}
                        disabled={!resolved.mediaOptions.includes(media)} aria-pressed={!textSelected && resolved.values.media === media.id}
                        onClick={() => {
                            setTextSelected(false);
                            if (!textSelected || resolved.values.media !== media.id) update({ media: media.id as MediaType, provider: "", model: "" });
                        }}>
                        {humanize(media.id)}{!resolved.mediaOptions.includes(media) ? " · unavailable" : ""}</button>)}
                    {textCapabilities && <button type="button" aria-pressed={textSelected}
                        onClick={() => setTextSelected(true)}>Text</button>}
                </div></fieldset>
                {!textSelected && resolved.mediaOptions.length > 0 && <fieldset disabled={submitting} className="lab-fieldset">
                    <legend className="sr-only">Generation request</legend>
                    {resolved.values.media === "audio" && <fieldset className="lab-fieldset"><legend>Audio type</legend>
                        <div className="lab-segments">
                            {(["text_to_speech", "text_to_music"] as const).map(operation => <button type="button" key={operation}
                                disabled={!resolved.audioOperations.includes(operation)} aria-pressed={resolved.audioOperation === operation}
                                onClick={() => update({ audioOperation: operation, provider: "", model: "" })}>
                                {operation === "text_to_music" ? "Music" : "Speech"}
                            </button>)}
                        </div>
                    </fieldset>}
                    {resolved.values.media === "audio" ? <label>{resolved.audioOperation === "text_to_music" ? "Music description" : "Speech text"}
                        <textarea value={form.prompt}
                        maxLength={resolved.music?.max_prompt_characters ?? resolved.speech?.max_text_characters}
                        onChange={event => update({ prompt: event.target.value })} /></label>
                        : <ArtifactPromptEditor draft={form} slots={editor?.policy.reference_editing === false ? [] : resolved.referenceSlots} limits={resolved.referenceLimits} onChange={update} />}
                    {capabilities.interface_levels[form.mode].explicit_provider_selection ? <fieldset disabled={editor?.policy.model_switching === false} className="lab-controls provider-controls">
                        <label>Provider<select value={editor ? form.provider : resolved.values.provider} onChange={event => update({ provider: event.target.value, model: "" })}>
                            <option value="">Auto</option>{resolved.providers.map(provider => <option key={provider.id} value={provider.id}>{provider.display_name}</option>)}
                        </select></label>
                        {resolved.provider && capabilities.interface_levels[form.mode].explicit_model_selection && <label>Model
                            <select value={editor ? form.model : resolved.values.model} onChange={event => update({ model: event.target.value })}>
                                <option value="" disabled={!resolved.providerDefaultAvailable}>Auto · provider default</option>
                                {resolved.models.map(model => {
                                    const assessment = eligibility?.evaluations.find(item =>
                                        item.candidate.provider === resolved.provider?.id && item.candidate.model === model.id);
                                    return <option key={model.id} value={model.id} disabled={assessment?.eligible === false}>
                                        {model.display_name}{model.lifecycle?.deprecated ? " (deprecated)" : ""}{assessment && !assessment.eligible ? " · incompatible" : ""}
                                    </option>;
                                })}
                            </select></label>}
                    </fieldset> : <p className="lab-help">Provider / model: <strong>Auto</strong></p>}
                    {resolved.speech && <SpeechControls capabilities={resolved.speech}
                        values={resolveSpeechOptions(resolved.speech, form.speech)} onChange={speech => update({ speech })} />}
                    {resolved.music && <div className="lab-controls">
                        {resolved.music.vocals && <label>Composition
                            <select value={form.music?.instrumental === false ? "song" : "instrumental"}
                                onChange={event => update({ music: { ...form.music, instrumental: event.target.value === "instrumental",
                                    ...(event.target.value === "instrumental" ? { lyrics: undefined } : {}) } })}>
                                <option value="instrumental">Instrumental</option>
                                <option value="song">Song with vocals</option>
                            </select>
                        </label>}
                        {resolved.music.max_target_duration_seconds && <label>Target duration in seconds (optional)
                            <input type="number" min={1} max={resolved.music.max_target_duration_seconds} step={1}
                                value={form.music?.duration_seconds ?? ""} onChange={event => update({ music: {
                                    ...form.music, duration_seconds: event.target.value ? Number(event.target.value) : undefined,
                                } })} />
                            <span className="lab-help">The generated track may have a different duration.</span>
                        </label>}
                        {form.music?.instrumental === false && !!resolved.music.max_lyrics_characters && <label>Original lyrics (optional)
                            <textarea maxLength={resolved.music.max_lyrics_characters} value={form.music.lyrics ?? ""}
                                onChange={event => update({ music: { ...form.music, lyrics: event.target.value || undefined } })} />
                        </label>}
                        {form.mode === "hard" && <label>Audio format
                            <select value={form.music?.output_format ?? resolved.music.default_format}
                                onChange={event => update({ music: { ...form.music, output_format: event.target.value as "mp3" | "wav" } })}>
                                {resolved.music.formats.map(format => <option key={format} value={format}>{format.toUpperCase()}</option>)}
                            </select>
                        </label>}
                    </div>}
                    {!!resolved.musicError && <p className="error" role="alert">{resolved.musicError}</p>}
                    {resolved.values.media !== "audio" && resolved.controls && resolved.media && <GenerationControls media={resolved.values.media} controls={resolved.controls}
                        purposes={resolved.media.purposes} values={editor ? form : { ...resolved.values, audio: form.audio }}
                        sourceAspect={resolved.sourceAspect} explicitAspect={!!form.aspect} onChange={update} />}
                    {(resolved.videoControlError || resolved.durationError) && <p className="error" role="alert">{resolved.videoControlError || resolved.durationError}</p>}
                    {!resolved.usable && <p className="error">No usable shared controls or provider default. Choose an available model in Hard mode.</p>}
                    <p className="lab-help">{resolved.values.provider ? "Using the selected provider’s generic controls." : resolved.preferredName ? `Auto prefers ${resolved.preferredName} for compatible requests.` : "IG chooses a compatible provider and model."}
                        {form.mode === "easy" && resolved.values.media === "image" ? " Medium and Hard add quality and style controls." : ""}</p>
                    {(resolved.values.media !== "audio" || form.references.length > 0) && <fieldset disabled={editor?.policy.reference_editing === false} className="lab-fieldset">
                        <ReferenceAttachments key={JSON.stringify(resolved.referenceSlots)} references={form.references} slots={resolved.referenceSlots} limits={resolved.referenceLimits}
                            allowUpload={editor?.policy.upload ?? true} onChange={references => update(updateAttachments(form, references))} />
                    </fieldset>}
                    {attachmentErrors.length > 0 && <p className="error" role="alert">{attachmentErrors[0]}</p>}
                    {!editor && <button type="button" className="secondary-button" disabled={!form.prompt.trim() || attachmentErrors.length > 0}
                        onClick={() => void checkSelection()}>Check model eligibility</button>}
                    {selectionError && <p role="alert">{selectionError}</p>}
                    {eligibility && <div aria-live="polite">
                        <p>{eligibility.selected ? `IG selected ${eligibility.selected.provider} / ${eligibility.selected.model}` : "No eligible model for these inputs."}</p>
                        <ul>{eligibility.evaluations.filter(item => item.eligible || item.candidate.provider === resolved.values.provider).map(item =>
                            <li key={`${item.candidate.provider}/${item.candidate.model}`}>{item.candidate.model} · {item.eligible ? "Eligible" : item.reasons.map(reason => reason.message).join(", ")}</li>)}</ul>
                    </div>}
                    <button className="generate-button" type="submit" disabled={(eligibility !== null && eligibility.selected === null) || !resolved.usable || !form.prompt.trim() || (!!resolved.speech && form.prompt.trim().length > resolved.speech.max_text_characters) || submitting || attachmentErrors.length > 0 || preservedErrors.length > 0 || !!resolved.videoControlError || !!resolved.durationError || !!resolved.musicError
                        || (!!resolved.music && form.prompt.trim().length > resolved.music.max_prompt_characters)}>
                        {submitting ? "Submitting…" : `Generate ${resolved.music ? "music" : resolved.values.media}`}</button>
                </fieldset>}
            </>}
        </form>}
        {textSelected && textCapabilityError && <p className="error" role="alert">{textCapabilityError}</p>}
        {textCapabilities && <div hidden={!textSelected}>
            <TextGenerationPanel capabilities={textCapabilities} />
        </div>}
        {!textSelected && submitError && <p className="error" role="alert">{submitError}</p>}
        {!textSelected && acceptedMessage && <p className="generation-status" role="status">Generation accepted. Follow its progress below; you can submit another request.</p>}
        {!textSelected && <section className="lab-results" aria-label="Recent generations"><div className="section-heading"><h2>Recent generations</h2>
            <button type="button" className="secondary-button" onClick={onRefresh} disabled={loading}>{loading ? "Refreshing…" : "Refresh results"}</button></div>
            {error && <p className="error" role="alert">{error}</p>}
            {!loading && !results.length && !unmatched.length && <p className="empty">No recent generation Jobs.</p>}
            <div className="media-results">
                {unmatched.map(receipt => <article className="media-result" key={receipt.job_id ?? receipt.request_id}>
                    <div className="result-heading"><strong>{humanize(receipt.media_type)}</strong><span className="job-status queued">Accepted</span></div>
                    <p>{receipt.prompt}</p><p className="lab-help">{pendingReceipt(receipt, results) ? "Finding the accepted Job…"
                        : "Accepted, but not found in the recent Job window. Refresh Jobs before submitting again."}</p>
                </article>)}
                {results.map(result => <MediaResultCard key={result.job_id} result={result} />)}
            </div>
        </section>}
        {!editor && !textSelected && <LegacyImageHistory />}
    </>;
}
