import test from "node:test";
import assert from "node:assert/strict";
import { sourceURL } from "./import-source.mjs";
const { INITIAL_FORM, buildMediaRequest, resolveLabForm, isActiveStatus, executionArtifactId, latestExecution,
    matchesSubmission, pendingReceipt, resultFromJob } = await import(sourceURL("lib/generation.ts"));

const controls = { text_to_media: true, reference_roles: [], max_references: 0, aspect_ratios: ["1:1", "16:9"],
    resolutions: [], duration_seconds: null, audio: false, count: { min: 1, max: 1 }, layout_types: ["single"],
    quality_profiles: ["draft", "standard", "high"], styles: ["auto", "illustration"] };
const model = (id, capabilities = controls) => ({ id, display_name: `Display ${id}`, available: true,
    supported_interface_levels: ["easy", "medium", "hard"], selectable_in: ["hard"], capabilities, use_cases: [] });
const provider = (id, models) => ({ id, display_name: `Provider ${id}`, available: true, configured: true, enabled: true,
    default_model: models[0].id, default_model_available: true, models });
function capabilities() { return {
    interface_levels: Object.fromEntries(["easy", "medium", "hard"].map(level => [level, {
        explicit_provider_selection: level === "hard", explicit_model_selection: level === "hard",
    }])),
    media_types: [{ id: "image", available: true, purposes: ["general", "thumbnail"], default_provider: "alpha",
        providers: [provider("alpha", [model("a")]), provider("beta", [model("b")])] },
    { id: "video", available: true, purposes: [], default_provider: "motion", providers: [provider("motion", [model("v", {
        ...controls, aspect_ratios: ["16:9", "9:16", "1:1"], resolutions: ["480p", "720p"],
        duration_seconds: { min: 2, max: 30 }, audio: true, quality_profiles: [], styles: [],
    })])] }],
}; }
const form = patch => ({ ...INITIAL_FORM, prompt: "  A lighthouse  ", ...patch });

test("all four active states poll; terminal states stop", () => {
    for (const status of ["queued", "running", "waiting", "polling"]) assert.equal(isActiveStatus(status), true);
    for (const status of ["completed", "failed", "generating", "unknown"]) assert.equal(isActiveStatus(status), false);
});
test("easy image uses generic purpose and no explicit selection or hidden advanced controls", () => {
    const request = buildMediaRequest(capabilities(), form({ purpose: "thumbnail", provider: "beta", model: "b", quality: "high", style: "illustration" }));
    assert.equal(request.media_type, "image"); assert.equal(request.output.purpose, "thumbnail");
    assert.equal(request.intent.description, "A lighthouse"); assert.equal(request.output.count, 1);
    assert.equal(request.advanced, undefined); assert.equal(request.output.quality, undefined); assert.equal(request.output.style, undefined);
});
test("medium exposes generic quality/style but still sends no provider", () => {
    const request = buildMediaRequest(capabilities(), form({ mode: "medium", provider: "beta", model: "b", quality: "high", style: "illustration" }));
    assert.equal(request.advanced, undefined); assert.equal(request.output.quality, "high"); assert.equal(request.output.style, "illustration");
});
test("hard supports Auto, provider default, or explicit stable IDs", () => {
    assert.equal(buildMediaRequest(capabilities(), form({ mode: "hard" })).advanced, undefined);
    assert.deepEqual(buildMediaRequest(capabilities(), form({ mode: "hard", provider: "beta" })).advanced, { provider: "beta" });
    assert.deepEqual(buildMediaRequest(capabilities(), form({ mode: "hard", provider: "beta", model: "b" })).advanced, { provider: "beta", model: "b" });
});
test("unavailable defaults require a supported explicit model", () => {
    const caps = capabilities(); caps.media_types[0].providers[1].default_model_available = false;
    assert.throws(() => buildMediaRequest(caps, form({ mode: "hard", provider: "beta" })), /available/);
    assert.equal(buildMediaRequest(caps, form({ mode: "hard", provider: "beta", model: "b" })).advanced.model, "b");
});
test("video starts at five seconds bounded by available models", () => {
    const caps = capabilities();
    const draft = form({ media: "video", purpose: "thumbnail" });
    assert.deepEqual(buildMediaRequest(caps, draft).output,
        { aspect_ratio: "16:9", audio: false, resolution: "480p", duration_seconds: 5 });
    const video = caps.media_types[1].providers[0].models[0];
    video.capabilities.duration_seconds = { min: 2, max: 4 };
    assert.equal(buildMediaRequest(caps, draft).output.duration_seconds, 4);
});
test("incomplete or invalid duration remains visible and cannot be silently submitted", () => {
    const caps = capabilities();
    for (const duration of [null, 1, 31, 2.5]) {
        const draft = form({ media: "video", duration });
        assert.equal(resolveLabForm(caps, draft).values.duration, duration);
        assert.throws(() => buildMediaRequest(caps, draft), /between 2 and 30 seconds/);
    }
});
test("explicit Wan durations survive mode, model, references and capability refresh", () => {
    const caps = capabilities();
    const video = caps.media_types[1];
    const slot = { name: "first_frame", roles: ["first_frame"], media_types: ["image"],
        mime_types: ["image/png"], min_count: 0, max_count: 1, max_bytes: 1024, strengths: [] };
    const wan = video.providers[0].models[0];
    wan.technical = { reference_inputs: [slot] };
    wan.capabilities.max_references = 1;
    const reference = { artifact_id: "fixture-frame", role: "first_frame",
        artifact: { artifact_id: "fixture-frame", media_type: "image", mime_type: "image/png", size_bytes: 64 } };
    for (const mode of ["easy", "medium", "hard"]) {
        for (const duration of [2, 5, 10, 15, 30]) {
            const draft = form({ media: "video", mode, duration, provider: "motion", model: "v" });
            for (const references of [[], [reference]]) {
                const request = buildMediaRequest(structuredClone(caps), { ...draft, references });
                assert.equal(request.output.duration_seconds, duration);
                assert.equal(request.references?.length ?? 0, references.length);
            }
        }
    }
    const other = { ...model("other-video", { ...wan.capabilities, duration_seconds: { min: 5, max: 20 } }), technical: wan.technical };
    video.providers.push(provider("other", [other]));
    const draft = form({ media: "video", mode: "hard", duration: 15, provider: "other", model: "other-video" });
    assert.equal(buildMediaRequest(caps, draft).output.duration_seconds, 15);
    assert.equal(buildMediaRequest(caps, { ...draft, provider: "motion", model: "v" }).output.duration_seconds, 15);
    const invalid = { ...draft, duration: 30 };
    assert.equal(resolveLabForm(caps, invalid).values.duration, 30);
    assert.throws(() => buildMediaRequest(caps, invalid), /between 5 and 20 seconds/);
    assert.equal(buildMediaRequest(caps, { ...invalid, provider: "motion", model: "v" }).output.duration_seconds, 30);
});
test("switching media never submits a provider or model from the other media type", () => {
    const request = buildMediaRequest(capabilities(), form({ mode: "hard", media: "video", provider: "beta", model: "b" }));
    assert.equal(request.advanced, undefined);
});
test("Auto uses shared controls without reproducing purpose routing", () => {
    const caps = capabilities();
    caps.media_types[0].providers[1].models[0].capabilities = { ...controls, aspect_ratios: ["16:9"], quality_profiles: ["standard"] };
    const resolved = resolveLabForm(caps, form({ purpose: "thumbnail", quality: "high" }));
    assert.deepEqual(resolved.controls.aspect_ratios, ["16:9"]);
    assert.equal(resolved.values.quality, "standard"); assert.equal(resolved.values.provider, "");
});
test("unavailable media and models do not become selector options", () => {
    const caps = capabilities(); caps.media_types[0].available = false;
    assert.equal(resolveLabForm(caps, form()).values.media, "video");
    caps.media_types[1].providers[0].models[0].available = false;
    assert.equal(resolveLabForm(caps, form()).usable, false);
    assert.throws(() => buildMediaRequest(caps, form()), /available/);
});
test("image correlation is exact request identity, never prompt or timestamp", () => {
    const result = resultFromJob({ job_id: "job-1", capability: "image.generate", status: "completed", created_at: "2026-01-01",
        completed_at: "2026-01-02", error_message: null, input: { request_id: "request-1", intent: { description: "Same prompt" },
            selection: { provider: "beta", model: "b", purpose: "thumbnail" } } });
    assert.equal(matchesSubmission(result, { media_type: "image", request_id: "request-1" }), true);
    assert.equal(matchesSubmission(result, { media_type: "image", request_id: "request-2", prompt: "Same prompt" }), false);
    assert.equal(result.purpose, "thumbnail"); assert.equal(result.provider, "beta");
});
test("video correlation uses job ID and generic persisted request", () => {
    const result = resultFromJob({ job_id: "video-job", capability: "video.generate", status: "waiting", created_at: "2026-01-01",
        completed_at: null, error_message: null, input: { request: { intent: { description: "Moving lighthouse" } }, selection: { provider: "motion", model: "v" } } });
    assert.equal(result.prompt, "Moving lighthouse"); assert.equal(result.media_type, "video");
    assert.equal(matchesSubmission(result, { media_type: "video", job_id: "video-job" }), true);
    assert.equal(matchesSubmission(result, { media_type: "video", job_id: "different" }), false);
});
test("only the latest completed Execution's explicit artifact link is used", () => {
    const first = { attempt: 1, status: "completed", metadata: { artifact_id: "artifact-1" } };
    const latest = { attempt: 2, status: "failed", metadata: { artifact_id: "not-an-output" } };
    assert.equal(executionArtifactId(latestExecution([first, latest])), null);
    assert.equal(executionArtifactId(first), "artifact-1");
    assert.equal(executionArtifactId({ status: "completed", metadata: { artifact_id: { url: "wrong" } } }), null);
});
test("unmatched accepted receipts stop polling after a bounded recovery window", () => {
    const receipt = { media_type: "image", request_id: "request-1", submitted_at: "2026-01-01T00:00:00Z" };
    assert.equal(pendingReceipt(receipt, [], Date.parse(receipt.submitted_at) + 10_000), true);
    assert.equal(pendingReceipt(receipt, [], Date.parse(receipt.submitted_at) + 61_000), false);
    assert.equal(pendingReceipt(receipt, [{ media_type: "image", request_id: "request-1" }], Date.parse(receipt.submitted_at)), false);
});

test("speech discovery drives the request and Job result without provider assumptions", async () => {
    const { INITIAL_FORM, buildMediaRequest, resolveLabForm, resultFromJob } = await import(sourceURL("lib/generation.ts"));
    const speech = {
        voices: [{ id: "opaque:one", label: "Studio One" }, { id: "opaque:two", label: "Studio Two" }],
        formats: [{ id: "mp3", mime_type: "audio/mpeg" }, { id: "wav", mime_type: "audio/wav" }],
        default_voice: "opaque:one", default_format: "mp3", max_text_characters: 500,
    };
    const capabilities = {
        interface_levels: { hard: { explicit_provider_selection: true, explicit_model_selection: true } },
        media_types: [{ id: "audio", available: true, default_provider: "voice-studio", purposes: [], providers: [{
            id: "voice-studio", available: true, default_model: "studio-beta", default_model_available: true,
            models: [{
                id: "studio-beta", available: true, usable: true, selectable_in: ["hard"],
                supported_interface_levels: ["hard"], speech, capabilities: {
                    text_to_media: true, aspect_ratios: [], resolutions: [], styles: [], quality_profiles: [],
                    layout_types: ["single"], duration_seconds: null, count: { min: 1, max: 1 },
                },
            }],
        }] }],
    };
    const form = { ...INITIAL_FORM, mode: "hard", media: "audio", provider: "voice-studio", model: "studio-beta",
        prompt: "A line to speak.", speech: { voice: "opaque:two", output_format: "wav" } };
    assert.equal(resolveLabForm(capabilities, form).speech, speech);
    const request = buildMediaRequest(capabilities, form);
    assert.deepEqual(request, { media_type: "audio", operation: "text_to_speech", interface_level: "hard",
        advanced: { provider: "voice-studio", model: "studio-beta" }, intent: { description: "A line to speak." },
        output: { voice: "opaque:two", output_format: "wav" } });
    const result = resultFromJob({ capability: "audio.generate", input: { request, selection: request.advanced }, status: "completed" });
    assert.equal(result.media_type, "audio");
    assert.equal(result.prompt, "A line to speak.");
    assert.equal(result.model, "studio-beta");
});

test("a discovered native-audio video model sends its required audio and supported controls", () => {
    const caps = capabilities();
    const video = caps.media_types[1];
    video.providers.push(provider("cinema", [model("native-video", {
        ...controls, aspect_ratios: ["21:9"], resolutions: ["4k"], audio: true,
        native_audio_required: true, duration_seconds: { min: 3, max: 30 },
    })]));
    const draft = form({ media: "video", mode: "hard", provider: "cinema", model: "native-video", audio: false });
    const resolved = resolveLabForm(caps, draft);
    assert.equal(resolved.controls.native_audio_required, true);
    assert.deepEqual(buildMediaRequest(caps, draft).output, {
        aspect_ratio: "21:9", audio: true, resolution: "4k", duration_seconds: 5,
    });
    assert.equal(buildMediaRequest(caps, form({ media: "video", audio: false })).output.audio, false);
});


test("Lab selection defaults to AUTO and a complete model choice is exact", async () => {
    const { modelSelectionPolicy } = await import(sourceURL("lib/generation"));
    assert.deepEqual(modelSelectionPolicy(), { mode: "AUTO" });
    assert.deepEqual(modelSelectionPolicy("studio"), { mode: "AUTO" });
    assert.deepEqual(modelSelectionPolicy("studio", "model-a"), {
        mode: "LOCKED", candidates: [{ provider: "studio", model: "model-a" }],
    });
});

test("advertised automatic video model supplies safe defaults and Standard is explicit", () => {
    const caps = capabilities();
    const video = caps.media_types[1];
    const basic = {...video.providers[0].models[0].capabilities, default_resolution: "720p",
        first_frame_aspect_from_source: true, max_references: 1, reference_roles: ["first_frame"],
        duration_seconds: {min: 4, max: 30}};
    const flash = model("flash", basic);
    const standard = {...model("standard", {...basic, resolutions: ["480p", "720p", "1080p", "4k"],
        higher_cost_resolutions: ["1080p", "4k"]}), automatic_selection: false};
    const slot = {name: "first_frame", media_types: ["image"], mime_types: ["image/png"],
        roles: ["first_frame"], min_count: 0, max_count: 1, max_bytes: 10000, strengths: []};
    flash.technical = {reference_inputs: [slot]};
    standard.technical = flash.technical;
    video.providers.push(provider("ark", [flash, standard]));
    video.automatic_model = {provider: "ark", model: "flash"};
    const initial = form({media: "video"});
    const resolved = resolveLabForm(caps, initial);
    assert.equal(resolved.preferredName, "Display flash");
    assert.deepEqual(buildMediaRequest(caps, initial).output, {
        aspect_ratio: "16:9", resolution: "720p", duration_seconds: 5, audio: false,
    });
    const explicit = form({media: "video", mode: "hard", provider: "ark", model: "standard",
        resolution: "4k", duration: 15, audio: true});
    const highQuality = buildMediaRequest(caps, explicit);
    assert.deepEqual(highQuality.advanced, {provider: "ark", model: "standard"});
    assert.deepEqual(highQuality.output, {aspect_ratio: "16:9", resolution: "4k", duration_seconds: 15, audio: true});
    const changed = {...explicit, model: "flash"};
    assert.equal(resolveLabForm(caps, changed).values.resolution, "4k");
    assert.throws(() => buildMediaRequest(caps, changed), /resolution/);
    const attached = {...explicit, references: [{artifact_id: "frame", role: "first_frame",
        artifact: {artifact_id: "frame", media_type: "image", mime_type: "image/png", size_bytes: 100}}]};
    assert.equal(resolveLabForm(caps, attached).sourceAspect, true);
    assert.deepEqual(buildMediaRequest(caps, attached).output, {resolution: "4k", duration_seconds: 15, audio: true});
});

test("music uses its own capability, defaults to instrumental, and preserves target seconds", () => {
    const caps = capabilities();
    const speech = { ...model("speech"), speech: {
        voices: [{ id: "coral", label: "Coral" }], default_voice: "coral",
        formats: [{ id: "mp3", mime_type: "audio/mpeg" }], default_format: "mp3", max_text_characters: 4096,
    } };
    const music = { ...model("music"), music: {
        formats: ["mp3", "wav"], default_format: "mp3", vocals: true,
        max_prompt_characters: 8192, max_lyrics_characters: 8192, max_target_duration_seconds: 180,
    } };
    const audio = { id: "audio", available: true, purposes: [], default_provider: "speech-provider",
        providers: [provider("speech-provider", [speech]), provider("music-provider", [music])] };
    caps.media_types.push(audio);
    const draft = form({ media: "audio", audioOperation: "text_to_music" });
    assert.deepEqual(buildMediaRequest(caps, draft).output, { instrumental: true });
    assert.equal(buildMediaRequest(caps, draft).operation, "text_to_music");
    assert.equal(buildMediaRequest(caps, form({ media: "audio" })).operation, "text_to_speech");

    const song = { instrumental: false, lyrics: "Light on the water", duration_seconds: 60 };
    const hard = { ...draft, mode: "hard", provider: "music-provider", model: "music", music: song };
    assert.deepEqual(buildMediaRequest(caps, hard).output, song);
    assert.deepEqual(buildMediaRequest(caps, hard).advanced, { provider: "music-provider", model: "music" });
    assert.deepEqual(resolveLabForm(caps, hard).providers.map(item => item.id), ["music-provider"]);
    assert.throws(() => buildMediaRequest(caps, { ...hard, music: { duration_seconds: 181 } }), /target duration/);

    audio.providers = [provider("music-provider", [music])];
    assert.equal(buildMediaRequest(caps, form({ media: "audio" })).operation, "text_to_music");
});

test("explicit 45-second models keep their duration when selected and flag incompatible switches", () => {
    const catalog = capabilities();
    const provider = catalog.media_types.find(item => item.id === "video").providers[0];
    for (const id of ["happywan", "happywan-prime"]) {
        provider.models.push(model(id, { ...provider.models[0].capabilities, duration_seconds: { min: 2, max: 45 } }));
        const base = form({ media: "video", mode: "hard", provider: "motion", model: id });
        assert.equal(resolveLabForm(catalog, base).values.duration, 5);
        assert.equal(buildMediaRequest(catalog, { ...base, duration: 45 }).output.duration_seconds, 45);
        assert.throws(() => buildMediaRequest(catalog, { ...base, duration: 46 }), /2 and 45/);
        const changed = resolveLabForm(catalog, { ...base, model: "v", duration: 45 });
        assert.equal(changed.values.duration, 45);
        assert.match(changed.durationError, /2 and 30/);
    }
});
