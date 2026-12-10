# IG#0024B — Multiple visual references for video

IG#0024B extends the asynchronous video Job with private, ordered images.
The backend capability catalog drives input roles, formats, counts, dimensions,
combined source bytes and mutually exclusive slots. Generation Lab uses the
existing authenticated thumbnails, role picker, reordering, removal and Artifact
mentions. Model switches preserve the draft and block incompatibilities. The
Lab uses the advertised controls and existing tenant routing policy.

## Capability audit

Provider counts and bytes refer to native modes and documented units. IG bounds
apply to its private inline API and use binary MiB.

| Model | Provider-native visual inputs and combinations | IG before → after | IG per input / combined source bytes |
| --- | --- | --- | --- |
| HappyWan | First, last, or both frames, or up to 50 reference images. Frame and reference-image modes are mutually exclusive. Images up to 30 MB. Alibaba recommends using smaller files for Base64. An aggregate inline body ceiling is unverified. | Text, frame modes and eight images with existing roles → same modes and count plus object and vehicle role guidance and a model-wide byte bound. | 1 / 8 MiB |
| HappyWan Prime | Same native inputs and limits as HappyWan. | Same change as HappyWan. Prime is available by explicit selection or tenant default. | 1 / 8 MiB |
| Wan 3.0 | First or first + last frames, or up to ten reference images at 20 MB each. Frames and semantic references are mutually exclusive. An aggregate inline body ceiling is unverified. | Text and one first frame → same inputs, with first-frame mention translation. Broader Wan modes are deferred. | 10 MiB for the single frame |
| Kling 4.0 | Omni documents ten images at 30 MB each and fifteen assets across media types. Kling documents up to ten keyframes on the separate image-to-video endpoint. An aggregate inline body ceiling is unverified. | Text, optional first frame, and character/style/composition references → same Omni inputs plus outfit/environment/object/vehicle/pose, with a combined pre-read byte check. Up to ten visual inputs total, including a first frame. Last and middle frames and provider elements are deferred to IG#0024D. | 10 / 30 MiB |
| Seedance 2.5 Flash | First or first + last frames, or up to ten semantic images. Individual image under 30 MB, body up to 64 MB. Native frame roles and Omni reference roles are separate modes. | Text and one first frame → same inputs, with first-frame mention translation. Expanded modes are deferred to IG#0024D. | 10 MiB for the single frame |
| Seedance 2.5 Standard | First or first + last frames, or up to 30 semantic images. Same per-image and body bounds and separate frame and Omni modes as Flash. | Same scope as Flash. Standard is available by explicit selection or tenant default. | 10 MiB for the single frame |

Official API references. [HappyWan and Prime](https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference) · [Wan 3.0](https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference/) · [Kling 4.0 Omni](https://kling.ai/document-api/api/video/4-0) · [Kling 4.0 manual](https://kling.ai/document-api/api/usage-guide/kling-4-0) · [ModelArk task API](https://docs.byteplus.com/en/docs/ModelArk/create-video-generation-task-api) · [Seedance 2.5](https://docs.byteplus.com/en/docs/ModelArk/seedance-2-5)

HappyWan accepts PNG, JPEG and WebP on IG's inline path, with edges
240–8,000 pixels and aspect ratios from 1:8 to 8:1. Kling accepts PNG and JPEG,
with edges of at least 300 pixels, an IG edge cap of 8,192 pixels, and aspect
ratios from 2:5 to 5:2. Both have a 20-million-pixel per-image cap.
Seedance's PNG, JPEG and WebP first-frame bounds are 300–6,000 pixels per side
and 2:5 to 5:2. Wan retains its existing PNG, JPEG or WebP first-frame path.

For an image of `n` bytes, the wire uses `4 × ceil(n / 3)` Base64 characters.
At maximum counts and bytes, HappyWan uses about 10.67 MiB of Base64 and Kling
about 40 MiB. Adding the data URI or image ID fields, JSON and at most 25,000 or
11,000 translated prompt characters keeps these payloads under 12 MiB and
42 MiB respectively, including worst-case JSON Unicode escaping. Higher counts
would increase worker memory and wire size. The retained counts cover the
representative six-reference scene.

## Roles, prompt association and provenance

Use `POST /v2/media/generations` with ordered `references` containing private
Artifact IDs and roles. HappyWan and Prime's `character`, `outfit`,
`environment`, `object`, `vehicle`, `style`, `pose`, `composition`, `reference`
and `previous_output` use `reference_image`. Kling's eight named semantic
roles use `refer_image`. Semantic roles give the model prompt guidance. First
and last frames use native controls where supported. Both adapters omit reference
strength. Use `environment` for a location or setting.

Generation Lab compiles selected Artifact mentions against the final attachment
order as `[[reference:N]]`. Python callers can use the same 1-based syntax.
The integration client forwards the prompt and ordered array unchanged, and the
Job keeps their order. Unknown ordinals fail validation before submission.
Existing caller-authored native prompt references still work.

- HappyWan translates `[[reference:4]]` to `Image 4` in semantic mode. The
  native `media` array stays in submitted order. A frame mention uses its
  Artifact's `first frame` or `last frame` role.
- Kling assigns `Image1`, `Image2` and so on from original attachment order
  and translates mentions to `@ImageN`. The adapter sends any first frame
  first with its assigned ID. For `[style, first_frame, vehicle]`, wire order is
  `[Image2, Image1, Image3]`. The prompt still maps `@Image1` to style,
  `@Image2` to the first frame and `@Image3` to the vehicle.
- Wan and Seedance resolve their only supported image mention to `first frame`.
  Reordering or deleting an attachment updates the ordinal for remaining linked
  mentions. Removing an attachment unlinks its text.

Admission checks ownership, slot shape, MIME and declared sizes. The worker
rechecks scoped rows, preflights buffered object sizes before downloading
originals, bounds bytes read and verifies stored SHA-256 values where
available. HappyWan and Kling verify image format and dimensions from the bytes.
The output records ordered original Artifact IDs and roles. Polling,
cancellation and duplicate-delivery fencing use the existing task lifecycle.

## Explicit image preparation

IG#0024B sends original bytes and rejects incompatible images. An opt-in
preparation contract is deferred. It needs an immutable derivative record
with its authorized original, original and derivative checksums, format,
pixel bounds, encoder parameters and preparation policy version. Keep the
original as lineage and record the derivative as actual provider input.

A deterministic implementation can use the existing Pillow workers with
checked decode and pixel limits, `ImageOps.exif_transpose`, aspect-preserving
downscaling and a finite encoding or quality ladder. The caller must approve
the policy, minimum acceptable size and quality. A derivative that fails
either caller or provider bounds should fail visibly. Cropping, stretching
and regeneration require separate authorization.

## Preview acceptance

Select Alibaba HappyWan explicitly in Hard mode with six private Artifacts
owned by the test actor. Arrange the existing images in this order.

| Ordinal | Role | Suggested reference |
| --- | --- | --- |
| 1 | `character` | Recognizable fictional character |
| 2 | `outfit` | Distinct clothing or accessories |
| 3 | `environment` | Identifiable location |
| 4 | `object` | Recognizable held prop |
| 5 | `vehicle` | Distinctive stationary vehicle |
| 6 | `style` | Image demonstrating the desired visual treatment |

Choose 5 seconds, 480p and 16:9. Use the mention picker for each image while
writing this prompt, substituting the selected Artifact mentions for the
numbered labels.

> Show Image 1 wearing Image 2 in Image 3. They carry Image 4 as they walk
> toward the parked Image 5. Follow the visual treatment of Image 6.

Verify thumbnail browsing, roles, count and mention numbering after moving
and restoring one image. Check the private source checksums. The separately
authorized live run should create one provider task, finish through same-task
polling, and publish one playable five-second original. Check measured duration,
playback, ordered lineage and source checksums. The owner evaluates visual
adherence for all six roles.
