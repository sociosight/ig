# IG#0024A — Multiple visual references for image generation

## Model limits

| Registered image model | Documented provider input count | IG before | IG after | IG per image / combined |
| --- | ---: | ---: | ---: | --- |
| `gpt-image-2` | 16 | 8 | 16 | 32 / 32 MiB |
| `gpt-image-2.5-flare` | 16 | 8 | 16 | 32 / 32 MiB |
| `gpt-image-2.5-sunburst` | 16 | 8 | 16 | 32 / 32 MiB |
| `gpt-image-2.6-flare` | 16 | 8 | 16 | 32 / 32 MiB |
| `gpt-image-2.6-sunburst` | 16 | 8 | 16 | 32 / 32 MiB |
| `gemini-3.1-flash-lite-image` | Numeric ceiling unpublished | 1 | 1 | 10 / 12 MiB |
| `gemini-3.1-flash-image` | 14 | — | 14 | 10 / 12 MiB |

OpenAI lists all five GPT Image model IDs on Images Edits and documents up to 16 input images. IG retains its multipart transfer. [OpenAI Images Edits](https://developers.openai.com/api/reference/resources/images/methods/edit)

Google documents 14 references for Gemini 3.1 Flash Image, with high-fidelity guidance for up to 10 objects and four characters. Those provider guidelines describe fidelity. IG uses a single ordered input slot and expresses every role, including style, through prompting. Google positions Flash-Lite for speed and cost and omits it from the multi-reference limit table. IG keeps its single-reference limit. [Gemini GenerateContent image guide](https://ai.google.dev/gemini-api/docs/generate-content/image-generation?hl=en#use-14-images) and [Flash-Lite model](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite-image)

IG caps image requests at 16 references before model validation. Each catalog slot publishes its actual count, per-image bytes, combined source bytes, 8,192-pixel maximum edge and 20-million-pixel maximum area. Gemini's 12 MiB source budget leaves room for Base64, prompt text and JSON under the documented 20 MB inline envelope. Both adapters validate the rendered prompt length before sending data. [Gemini inline inputs](https://aistudio.google.com/docs/image-understanding?generate-content=true#inline-image)

## Request and artifact behavior

Use `POST /v2/media/generations` with `media_type: "image"` and an ordered `references` array. Each entry contains an authorized `artifact_id`, a role and optional `strength`. Example role order for a six-image scene is `character`, `outfit`, `environment`, `object`, `vehicle`, `style`. Choose an eligible model with the existing locked model policy or explicit Hard mode selection. Flash-Lite remains Google's default. Tenant model governance controls availability.

The capability catalog publishes supported roles and strengths. Numbered prompt instructions identify each image by its submitted position. Generation Lab compiles selected Artifact mentions from their IDs against the current attachment order. Reordering updates the numbers, and removal unlinks the mention. A model switch preserves the list and blocks submission when inputs exceed the new limits. Attachment lists use authenticated thumbnails.

The Job and relational Artifact inputs retain submitted order, roles and strengths. IG looks up each input by tenant and user, checks declared media and size at admission, checks object size before using a buffered storage reader, bounds bytes consumed in the worker, then checks actual image format and dimensions before provider transfer. The requests carry original bytes in OpenAI multipart files or Gemini inline parts. Source Artifacts retain their original checksums. Roles and strengths are prompt guidance, and visual fidelity depends on the model and inputs.

## Preview acceptance

Local verification uses mocked provider responses and small generated image fixtures. Hosted checks require a Preview tenant member with access to six private image Artifacts and the chosen model. Confirm the deployed capability catalog, headings/counts, thumbnail-only attachment browsing, order changes, and refusal to submit a two-or-more-reference draft on Flash-Lite. With separately authorized provider calls, submit a six-reference scene on Gemini 3.1 Flash Image and an eligible OpenAI model. Confirm one completed image per job, ordered provenance including role and strength, unchanged source checksums, and acceptable visual fidelity. Verify provider/model access and inspect the job status before retrying any ambiguous submission.
