# IG roadmap

Last updated: 2026-12-14

This is the living milestone and acceptance register for IG (AI Media Generation Control Plane). Update it when a milestone is planned, implemented, validated, released, deferred or superseded. Keep historical acceptance evidence distinct from plans and code-only completion. Detailed contracts and runbooks remain in their respective documents.

## Current direction — legacy tenancy for faster MVP delivery (2026-12-08)

**Owner decision: defer centralized Nexus tenancy indefinitely; it is not a dependency for SandcastleV2 / CastleWorld Studio MVP or IG media development.** The earlier Nexus reference remains a successful historical milestone, not the current operating mode.

- IG uses IS for ordinary OIDC/SSO authentication and `NEXUS_TENANCY_MODE=legacy` for local tenant membership, roles and resource authorization. No separate Nexus verification or renewal is required for legacy users.
- Restore explicitly approved local memberships for existing IS-linked users on the exact local tenant. Verify the issuer/subject and hostname-to-local-tenant mapping before writing `tenant_memberships`; use least privilege, preserve existing records, and keep self-registration policy unchanged. Do not substitute a Nexus UUID for the local tenant ID or automatically copy Nexus memberships.
- Preserve existing Nexus code, additive schema, mappings, tests, runbooks, and accepted tag `ig-nexus-v1-validated` (reported published at `1ef61fb`). Retain #0003/#0003A preparation patches and IS handoffs for possible future resumption; do not integrate unaccepted renewal changes just to close the milestone.
- Mode changes are an explicit operator decision, never an automatic fallback on authorization failure. Nexus-origin work already queued under enforce must be drained before a planned switch or quarantined/reconciled afterward; legacy workers must not resume those operations or duplicate billable submissions. Verify fresh ordinary login, local tenant/member/admin isolation, provider configuration and legacy-origin generation/continuations.
- **Immediate priority (owner direction, 2026-12-14) — IG#0026C, Structured Text capacity and transport reliability.** IG#0026A and IG#0026B have passed technical acceptance. IG#0024E-1 is published at `f23daf18513b78337133896055cf57e1601bff1e`. Mixed-media references remain next in the media roadmap. IG#0024B is published at `497d20843a174daa1c3491a2fbbad1d3171f02e4` with hosted acceptance pending. IG#0026 passed technical acceptance, was published at `6a4946355a2cc819ca33625f02dcc01354bc831d`, and was handed off to CastleWorld. Its live provider acceptance remains separate from IG media development. IG#0024A is implemented and owner reports Preview live. Hosted multi-reference acceptance remains pending. IG#0018 Seedance and IG#0021 HappyWan hosted acceptance remain separate. IG#0017B and IG#0020 are owner accepted. The owner confirmed live Lyria generation. IG#0022 and IG#0023 remain deferred. CastleWorld application implementation stays in its own project.
- Revisit centralized tenancy only after explicit reprioritization; no committed completion date. Preserve tenant and resource IDs and the ability to migrate deliberately later.

## Historical checkpoint — Nexus reference implementation

**PASS: live interactive centralized tenancy and image generation on IG Preview (owner acceptance, 2026-12-04).**

- IG: `ig-rust.vercel.app`, branch `vercel-preview`, isolated Preview database and Blob storage.
- IS: `auth.castleworld.app`; Consumer registry environment `staging`; IG governance `enforce` at the time of acceptance (superseded as the active development mode on 2026-12-08).
- Ordinary IS login, dedicated Consumer OAuth consent, ES256 private-key authentication, DPoP nonce challenge/retry, canonical tenant mapping, membership, entitlement and effective operation authorization have been exercised successfully.
- Provider configuration and a successful image generation visible in IG Generations were reported by the owner.
- IS native administration regression suite: 111/111 passed before its latest release. Earlier compatibility, membership, lifecycle and Consumer runtime suites also passed.
- Live denial/revocation drills, long-running work, delegated service/editor authorization, and future IG Production acceptance remain separate gates. Do not equate the interactive reference implementation with complete retirement of legacy governance.
- Preserve the accepted code checkpoint before renewal changes. Annotated tag `ig-nexus-v1-validated` was reported published at `1ef61fb` by the #0003 audit; preserve it.

## Active priorities

| ID | Milestone | State | Next action / acceptance |
| --- | --- | --- | --- |
| IG#0026C | Structured Text capacity and transport reliability | Implemented in `ig-core==0.13.0`. | Explicit budgets up to 128,000 where supported and native transport redaction. CastleWorld adoption and live acceptance are separate. [Release and upgrade](ig-0026c-structured-text-capacity.md) |
| IG#0026A | Text model governance and Generation Lab | TECH_PASS in `ig-core==0.11.0`; hosted acceptance pending. | Luna recommendation, tenant opt-in and default overrides, standalone resolution and synchronous Text Lab. [Contract and acceptance](ig-0026a-text-generation-lab.md) |
| IG#0026B | Structured Text failure diagnostics and usage | Technical acceptance in `ig-core==0.12.0`. CastleWorld adoption pending. | Stable failure stages, sanitized validation issues and available usage on rejected output. [Release, acceptance and consumer handoff](ig-0026b-structured-text-diagnostics.md) |
| IG#0026 (`IG-TEXT-001`) | Reusable structured LLM text generation | TECH_PASS, published in `ig-core==0.8.0`, handed off to CastleWorld. Live provider acceptance pending. | Standalone OpenAI Responses adapter with strict Structured Outputs, local validation, bounded execution, normalized errors and usage. [Contract, installation and acceptance](ig-0026-structured-text.md) |
| IG-NEXUS#0001B–D | Consumer contract, OAuth integration, governance and provisioning | Implemented; live interactive path validated | Preserve the existing contracts and provisioning runbooks. |
| IG-NEXUS#0002 / #0002A | Live centralized tenancy and credential-safe diagnostics | PASS — interactive Preview reference | Record live negative/revocation drills and worker coverage separately. |
| IG-NEXUS#0003 | Automatic Consumer session continuation | Backlog — blocked on IS renewal contract | Preparation patch only; reported 618 backend passes / 53 skips and 82 non-browser frontend passes; native PostgreSQL/browser tests and hosted acceptance incomplete. |
| IG-NEXUS#0003A | Authorization dependency audit and simplification | Audit complete; patch deferred | No existing check safely removable under v1; reported 621 backend passes / 53 skips and 82 frontend passes. Preserve audit and IS handoffs; hosted acceptance pending. |
| IG-NEXUS#0004 | Transparent initial Consumer authorization | Backlog | Requires approved generic IS consent/session-reuse policy. |
| IG-NEXUS#0005 | Unified single-request admission | Backlog | Requires versioned same-snapshot IS decision including authoritative role. |
| IG#0017 | Wan 3.0 duration investigation | LIVE PASS — five-second generation and original integrity | Historical failure attribution and account quota remain unverified; do not require further paid probes. [Investigation](ig-0017-wan-duration.md) |
| IG#0017A | Wan Preview integration and acceptance | Preview READY at `f06bce2` | Operator verified the Wan duration control, provider generation and original five-second video. Hosted playback and inspection moved to IG#0017B. |
| IG#0017B | Video Artifact playback and hosted inspection | OWNER_ACCEPTED — Preview `23d30a5` | Closed by explicit owner decision. Exact post-deploy range response, hosted decoder execution and existing Artifact metadata/contact-sheet recovery are not separately evidenced; retain runbook for optional repair. [Evidence and recovery](ig-0017b-video-playback.md) |
| IG#0018 | BytePlus ModelArk Seedance adapter | Implemented locally. Preview acceptance pending. | Flash preferred for eligible automatic requests. Standard native 4K is explicit. Activate both models, verify installed wheels and approve each hosted run separately. [Contract and acceptance](ig-0018-byteplus-seedance.md) |
| IG#0019 | Generic music generation / Google Lyria 3.5 | Preview deployed with owner-confirmed live Lyria generation | Detailed instrumental and separate vocal acceptance remain unverified. [Contract and acceptance](ig-0019-google-lyria.md) |
| IG#0019A | Preview integration and deployment | READY at `de4dbad85b48bf892619b993694cd8c93df4ac02` | `dpl_6V9zf6rFRrtFPj4JRSoc3JMx7EE5` was verified on `ig-rust.vercel.app` before IG#0020 integration. |
| IG#0020 | Deterministic soundtrack composition | Preview deployed at `c106b0ab778911038e3d8fec41eedd3d9427fde0`. OWNER_ACCEPTED | Up to 60 seconds, 60 fps, 1080p pixel budget, 64 MiB video, 40 MiB music and 68 MiB output. [Contract and acceptance](ig-0020-soundtrack-composition.md) |
| IG#0021 | Alibaba HappyWan and HappyWan Prime | Implemented with native 2–45-second duration | 480p, 720p and 1080p. Text, first and/or last frame, and ordered reference images. Separately authorized hosted acceptance pending. [Contract and acceptance](ig-0021-happywan.md) |
| IG#0024A | Multiple visual references for image generation | Implemented. Hosted acceptance pending. | Ordered Artifact inputs, object and vehicle roles, model limits and Generation Lab controls. [Contract and acceptance](ig-0024a-image-references.md) |
| IG#0024B | Multiple visual references for video generation | Published in `ig-core==0.9.0`. Hosted acceptance pending. | HappyWan and Kling role expansion, capability-driven draft validation, bounded private input delivery and verified prompt-to-Artifact mapping. [Contract and acceptance](ig-0024b-video-references.md) |
| IG#0024E-1 | Reusable capability resolver | P0 foundation. Implemented in `ig-core==0.10.0`. | Shared technical evaluation, model selection and bounded partial planning for IG and CastleWorld. [Contract and standalone example](ig-0024e1-capability-resolver.md) |
| IG#0024C | Mixed-media reference conditioning | After IG#0026A | Support eligible combinations of image, video and audio conditioning. |
| IG#0024D | Expanded Seedance and Kling reference capabilities | After IG#0024C | Verify and expose supported provider modes through generic reference slots. |
| IG#0024E-2 | Adaptive UI and advanced reference workflows | After IG#0024D | Integrate intent-first compatibility, structured reasons and compatible model suggestions into adaptive controls and reference workflow bindings using the shared resolver. |
| IG#0025 | Multi-input deterministic composition and video assembly | After IG#0024E-2 | Assemble authorized media using deterministic plans and preserve input lineage. |
| TBD | Delegated service and embedded editor authorization | Nexus-specific replacement deferred; legacy contract retained | Preserve recipient, actor, tenant, operation and resource authorization; existing unsupported paths fail closed in enforce. |
| IG-DEPLOY#0001 | Permanent Preview/Production separation | Preview operational; Production deferred | Provision `ig.castleworld.app` with separate client/key/DB/storage; consider a fresh Production DB while preserving old data for rollback. Verify queue isolation and migrations before release. |
| TBD | Legacy tenancy retirement | Not planned under current direction | Legacy is the supported active development mode. Revisit only by explicit owner decision. |

### IG-NEXUS#0003 — automatic renewal (deferred design)

Historical enforce-mode behavior: the resource-only Consumer profile issues an access token for at most 300 seconds; IG requires explicit reauthorization rather than accepting a refresh token. This interrupts active work.

Proposed direction (not an implemented protocol): prefer standard, session-bound, DPoP-protected rotating refresh credentials if the IS provider and credential registry support them safely. Initial consent remains explicit. Do not extend access-token lifetime or grant unrestricted offline access merely to improve UX.

- IS owns the generic renewal contract, token-family lifecycle, revocation, bounded human-session lifetime and replay/reuse handling. No application-specific exceptions.
- IG owns encrypted server-side custody, durable single-flight renewal across concurrent requests/workers, safe handling of rotation ambiguity, and proactive/on-demand renewal near expiry. Do not introduce idle renewal loops.
- Preserve unsaved prompts, workflow state and navigation. Interactive authorization remains the fallback when genuinely needed.
- Verify live membership, entitlement and operation enforcement, logout/revocation, disabled client, expired session, wrong sender key, concurrent renewals, interrupted rotation, and failure recovery.
- Define authorization for long-running jobs and workflows explicitly; do not permit indefinite execution after session or grant revocation. Preserve worker fences and avoid duplicate paid submissions.
- Keep the accepted authorization-code-only path compatible until the IS renewal contract and IG implementation pass hosted acceptance.

## Media control plane roadmap

Historical IDs are retained. Implemented means present in code/docs or reported implementation; it does not imply fresh live acceptance on the new Preview environment.

| ID | Capability | State / remaining work |
| --- | --- | --- |
| IG#0000 | Immutable artifact storage keys and isolation | Implemented. |
| IG#0001 | Delegated service access and generation idempotency | Implemented legacy contract; Nexus enforce delegation pending. |
| IG#0002 | Durable asynchronous video recovery | Implemented; prioritize hosted video/continuation under legacy; Nexus acceptance deferred. |
| IG#0003 | Artifact library, provenance and typed references | Implemented. |
| IG#0004 | Reference picker/upload and capability-aware inputs | Implemented. |
| IG#0005 | ID-backed artifact mentions | Implemented. |
| IG#0006 | Artifact retention and tombstones | Implemented; verify scheduled recovery/retention isolation on new deployments. |
| IG#0007 | Google Drive storage | Implemented; real account acceptance outstanding or not reverified. |
| IG#0007A/B/C | Tenant Settings, model governance, provider administration and package compatibility | Implemented; live provider setup and image generation accepted on Preview. Generic frontend provider forms are a later improvement, not a release blocker. |
| IG#0008 | Google Photos import/export | Deferred. |
| IG#0009 | Deterministic lightweight previews | Implemented; targeted retry administration remains backlog. |
| IG#0010 | Embedded advanced generation editor | Implemented legacy contract; Nexus enforcement compatibility pending. |
| IG#0011 | Internal Python integration client | Implemented; align with future recipient-bound delegation. |
| IG#0012 | Reusable ig-core package | Implemented. |
| IG#0013 | Reusable queue/storage infrastructure | ig-queue and ig-storage present per package architecture documentation; verify both backend paths for changes. |
| IG#0014 | Ordered media workflow contracts and coordinator | Implemented per current package architecture documentation; prioritize hosted workflow acceptance under legacy; Nexus acceptance deferred. |
| IG#0015 | Speech/voice generation | OpenAI speech adapter documented in current README; additional providers/voice capabilities and hosted acceptance pending verification. |
| IG#0016 | Kling video adapter | Implemented in Preview source (Kling registered in video provider registry); live generation acceptance not verified. |
| IG#0017 | Wan 3.0 duration investigation | Confirmed the duration field defaulted to two and clamped while typing. Correction deployed; five-second generation and original integrity accepted. Historical failure attribution and account quota not independently verified. |
| IG#0018 | Seedance video adapter | Local routing, task lifecycle, original ingestion and playback-copy regressions pass. Both Seedance 2.5 models are in `ig-core==0.3.0`. Preview and live provider results remain pending. |
| IG#0019 | Music generation | Implemented in `ig-core==0.4.0` with Google Lyria 3.5, instrumental default, song lyrics, prompt-guided duration and original audio artifacts. Non-billable regressions and installed FastAPI and queue subscriber checks passed. Preview deployment and owner-confirmed live Lyria generation are recorded in IG#0019A. Detailed instrumental and vocal acceptance remain open. |
| IG#0020 | Deterministic soundtrack/audio composition | OWNER_ACCEPTED following hosted composition. Independent hosted worker runtime, largest input sizes, memory and resource-limit measurements remain open. |
| IG#0021 | Alibaba HappyWan and HappyWan Prime | Native 2–45-second generation. Paid Preview acceptance requires separate authorization. [Contract and acceptance](ig-0021-happywan.md) |
| IG#0022 (proposed) | Stable Audio music and SFX | Deferred backlog; verify current API, commercial terms and distinct operation support. |
| IG#0023 (proposed) | ACE-Step self-hosted evaluation | Deferred backlog; benchmark compute, quality, licensing and integration. |
| TBD | Eleven Music / MiniMax Music | Backlog; licensing and API-access gates respectively. |
| TBD | Generic provider configuration UI | Deferred; retain shared backend configuration rules with provider-specific form extensions as needed. |

## IG#0017–0018 — video provider follow-up (2026-12-07)

Current sequence: IG#0017B explicitly accepted by owner on 2026-12-08. Proceed with Seedance using the existing provider-neutral async video path in legacy tenancy mode. Hosted inspection/old Artifact repair evidence remains unrecorded, not a release gate for the accepted milestone. Nexus refresh acceptance is no longer a prerequisite; do not mix changes into the deferred Nexus renewal branch.

The IG#0017 correction preserves explicit duration choices and defaults an untouched video duration to five within the active range. The IG#0017A candidate was reviewed against Preview commit `2d578f896d5626f390b73fee78547b65b368e141`. A fresh `ig-core==0.2.1` wheel passed local tests through both the FastAPI and Vercel Queue subscriber entry points. No migration is needed.

Preview is READY at `f06bce2`. The operator verified the Wan controls, provider output and downloaded original in legacy mode. The original H.264/AAC Artifact `2eb51c61-7677-4559-8a23-e5da57b3f08f` matched its stored SHA-256 and had a 480 × 854 video stream at 30 fps for exactly 5.000 seconds. Browser playback was stuck at 0:00. An authenticated request for bytes 0–1023 returned all 3,838,543 bytes with HTTP 200 and no range or length headers. Media properties were empty and the contact-sheet worker exited with code 1. [Wan duration investigation](ig-0017-wan-duration.md)

IG#0017B adds authenticated byte-range delivery and a shared decoder launcher that resolves installed package roots explicitly while keeping decoder limits. Local fixtures verify delivery and recovery for valid H.264/AAC MP4s with leading and trailing index atoms. The correction requires `ig-core==0.2.2` and `ig-storage==0.1.1`, with no schema change. The old contact-sheet launch failed before the worker entry point in a reproduction of Vercel package placement. The split-layout metadata launch failed importing the codec. Both pass with the corrected launcher. Preview deployment `23d30a572891faf98eaf45c015459b5e944e7b96` is READY (alias `ig-rust.vercel.app`; clean build and lockfile installation verified). Owner reports playback checks well and explicitly accepts IG#0017B on 2026-12-08. Exact runtime package versions, post-deploy range headers, hosted decoder execution and existing Artifact metadata/contact-sheet recovery have not been independently verified. [Playback evidence, recovery and acceptance](ig-0017b-video-playback.md)

- Wan: trace selected duration, capability catalog, frontend request, persisted job selection, resolved worker request, provider parameters, provider output usage and inspected MP4 duration. Check model/region/workspace, actual account quota, and sanitized provider error codes. No documented 2-second free-tier per-request cap; Singapore free quota is 30 combined input/output seconds per official pricing. Do not assume quota is the cause. No automatic paid retry or provider submission without explicit operator approval.
- Seedance: target official international BytePlus ModelArk API, initial Dreamina Seedance 2.5 standard and Flash text-to-video and first-frame image-to-video, MP4, native audio toggle where supported, exact documented controls. Prefer shared ig-core catalog/adapter contracts, ig-queue delivery and IG artifact ingestion. Add tenant-specific credentials and model selection; reuse existing UI/config services. Expand references, last-frame, editing and extension only after the basic path is accepted. Verify portrait/reference asset restrictions; do not publish private artifacts to bypass provider requirements. Preserve submitted task identity, bounded download, safe output host validation, and ambiguous-submission fencing. Validate mock contracts and installed wheels before hosted smoke tests.
- Official sources checked 2026-12-07: [Wan API](https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference/), [Wan pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing), [ModelArk create video task](https://docs.byteplus.com/en/docs/modelark/create-video-generation-task-api), [ModelArk retrieve video task](https://docs.byteplus.com/en/docs/modelark/get-video-generation-task-api). The accepted Wan provider operation exercised the Preview tenant. Remaining quota and billing status were not verified here.

### IG#0018 — initial Seedance scope (2026-12-08)

Use `byteplus` as provider identifier and the official international ModelArk API. The current [model catalog](https://docs.byteplus.com/en/docs/modelark/model-list) lists `dreamina-seedance-2-5-260628` and `dreamina-seedance-2-5-flash-261115`. Documented explicit output duration is 4–30 seconds. Initial scope: single MP4, text or first-frame image input, explicit duration, supported ratio/resolution and optional native audio. Flash is the preferred automatic video default in IG when configured, enabled and compatible, subject to explicit tenant preferences and request selection; use 720p, 5 seconds, 16:9 and audio off for untouched controls where supported. Standard must expose 480p/720p/1080p/native 4k. Official model catalog and [Seedance 2.5 tutorial](https://docs.byteplus.com/en/docs/modelark/seedance-2-5) confirm 4–30 seconds, 24 fps, Flash 480p/720p 8-bit, Standard 1080p/4k 10-bit HEVC. 4K is an explicit high-quality choice, never an automatic paid upgrade or downscale. Verify exact combinations, artifact size/runtime limits, decoder/preview compatibility and browser playback. Preserve original HEVC bytes; if needed, implement an authorized bounded deterministic browser-compatible playback derivative, with separate provenance/checksum. If any hosted limits block native 4K, report and resolve them explicitly; do not silently omit 4K or claim unvalidated support. Keep existing providers and tenant preferences intact. Keep advanced reference modes, draft/final workflow, editing and extension deferred. Do not auto-submit a second paid task. Model/account activation and pricing remain operator checks. Preserve the latest range-delivery and isolated decoder fixes; validate new artifacts; old Wan Artifact repair is optional and must not regenerate it. No Nexus work or Production rollout.


Local acceptance covers real 1080p and 4K Main 10 HEVC/AAC originals, private byte-range delivery, measured duration and native format, deterministic contact sheets and a separately checksummed H.264/AAC playback copy. Flash defaults respect explicit request and tenant model preferences. The 100 MiB native ingress cap remains and no database migration is required. The 30-second local 4K fixture passed within the dedicated playback-copy budget. Preview package installation, actual provider output sizes, browser playback and each approved provider submission remain to be verified. [Seedance release and acceptance](ig-0018-byteplus-seedance.md)

## IG#0019–0020 — music and prompt-driven post-production (2026-12-08)

Owner direction: start with Google Lyria 3.5 because IG already has the Google provider. Use the existing `google` provider identity and encrypted tenant configuration; do not assume an existing key has music access. Music uses the dedicated audio operation `text_to_music`. IG#0018 hosted Seedance acceptance remains outstanding; do not mix unreviewed Seedance or Nexus work into music integration.

- IG#0019: verify `lyria-3.5` and the current Gemini Interactions API contract, model access, response format, latency, output size, safety/rights and billing. [Official pricing](https://ai.google.dev/gemini-api/docs/pricing) lists $0.08 per full song, no free tier. [Music generation guide](https://ai.google.dev/gemini-api/docs/music-generation) documents the Lyria family; verify the exact 3.5 version, since older examples can show legacy model IDs. Instrumental default for BGM, optional vocals/lyrics for songs; prompt-guided duration/structure must not be advertised as guaranteed. Preserve actual measured audio properties, immutable originals and provider provenance. Reuse existing durable jobs, queue abstraction, storage, authorized audio retrieval and capability discovery. Handle bounded synchronous/async execution per documented behavior and ambiguous paid submissions safely. No speculative retries or paid calls without explicit approval. Preserve speech, image and video behavior.
- IG#0020: `soundtrack.compose` accepts pinned authorized source Artifacts and a versioned technical plan. The worker applies gain, fades, trim or looping, explicit ducking and peak management, then copies the native picture into an immutable MP4 with AAC. CastleFlow supplies dialogue intervals. [Composition contract](ig-0020-soundtrack-composition.md)
- CastleWorld decides episode-level musical direction and timing, normally one coherent score or a few motivated cues rather than one unrelated song per short clip. Its prompt-first UX compiles user intentions into typed edit plans and preview/refine/export. Users may download original clips, assembled cuts, music and captions where available for CapCut, Instagram Edits or another external editor. No mandatory timeline or external editing, and no new editor integration promised. See [Sandcastle design notes](https://github.com/ywptr/sandcastle/blob/master/docs/v2/ig-media-workflow-integration.md#prompt-first-post-production-and-episode-scoring--owner-direction-2026-12-08).
- Further candidates: Stable Audio (IG#0022 proposed), ACE-Step self-hosted (IG#0023 proposed), Eleven Music pending multi-provider SaaS/film-use licensing clarification, MiniMax pending supported API access. Neither additional music providers nor GPU hosting are prerequisites for the first soundtrack workflow. Sound effects are a distinct audio operation to plan separately.

## IG#0026 — structured LLM text generation (2026-12-10)

Source: CastleWorld / SandcastleV2 development handoff, provisional `IG-TEXT-001`, after SCV2-F4-STORY-01A. This is the immediate P0 dependency for AI Creative Direction. Keep existing milestone IDs intact.

- Released package target: `ig-core==0.8.0`. The standalone `ig_core.text` contract uses `ProviderRuntimeConfig` and the existing Pydantic and OpenAI SDK dependencies. See [IG#0026](ig-0026-structured-text.md) for the consumer example and live acceptance gate.
- Deliver an additive provider-neutral structured text contract and one OpenAI adapter in the existing standalone `ig-core` wheel. Prefer the Responses API with native strict structured outputs and independent local validation against a caller-owned schema. A caller-supplied Pydantic model is sufficient for v1; document schema subset and reject incompatible schemas rather than silently weakening them. Keep trusted system/developer instructions separate from bounded user data. Configure model, output token cap and timeout in trusted server code; return validated data and provider/model, response ID and usage when available.
- Reuse the trusted runtime credential pattern; no client-provided credentials or arbitrary endpoints. Disable implicit paid retries and fallback models; distinguish invalid input/schema, refusal, incomplete/truncated output, invalid output, access/rate-limit and timeout/uncertain submission. Use bounded sanitized errors; do not log prompts, private output or secrets. Request stateless invocation (`store: false`) where supported; no promise of zero provider retention. No tools or autonomous actions.
- CastleWorld owns project authorization, prompt templates, domain schema, creative decisions, revisions, Propose → Use → Refine, persistence and explicit acceptance of suggestions. Core must not import either application's ORM, authentication, queue or storage code. Return suggestions only; never overwrite creator content. No CastleWorld code changes in IG.
- Acceptance: deterministic mocked success/error cases, local schema validation, refusal/truncation/invalid JSON, bounded input/output and timeout, normalized token usage, no implicit retries, media regression tests, fresh wheel import and consumer-style example outside IG checkout, pinned package version and lockfile. Publish reviewed changes immediately by fast-forward to `vercel-preview`; verify exact deployment if triggered. Document exact wheel build/install or pinned source dependency for CastleWorld. A separately approved live OpenAI structured-output smoke test is a distinct acceptance gate; no paid provider calls during development without explicit approval.
- Non-goals: IG chatbot, new HTTP service or text Jobs, queue orchestration, multi-agent framework, RAG, embeddings/vector DB, additional providers, new auth/tenancy, broad IG/F3 work. IG#0024B resumes media development after the technical handoff; Stable Audio and ACE-Step stay in backlog. OpenAI API contract reference: [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs).

## Architectural and release rules

- `ig-core` provides recommended defaults and technical model capability resolution. Each consuming application controls model enablement, default overrides, authorization and economic policy.
- Provider-specific technical knowledge and capability resolution belong to `ig-core`. IG and CastleWorld consume the same resolver. Each host owns authorization, availability and economic policy. CastleWorld also owns creative decisions and production strategy. Frontends consume generic capability contracts and preserve user choices when switching models. Backend validation remains authoritative.

- IS owns shared identity and authentication. In active legacy mode, IG owns local tenant admission, membership and roles as well as application records, resource access, provider credentials, jobs, artifacts, workflow state and application-specific permissions. Nexus remains an optional deferred centralized authority under its separate enforce contract. Never infer identity from email or canonical tenant mapping from a local ID.
- Reusable `ig-core`, `ig-queue`, and `ig-storage` remain independent of application ORM/auth; PostgreSQL is authoritative for durable work. Support local RQ and hosted Vercel Queue through the queue abstraction.
- Lists use deterministic thumbnails; fetch original assets only on explicit open. No LLM-generated thumbnails.
- Use shared media/provider contracts; creative story reasoning remains in the consuming application.
- Feature changes → `vercel-preview` → hosted acceptance → reviewed Production DB migration if required → fast-forward `main` → Production deployment. Do not promote unaccepted code or assume a diagnostic-only patch means the entire release has no migrations.
- Separate Preview and Production credentials, DB, storage and queue/recovery scope. No production keys or sensitive values in documentation.
- Prefer early isolated hosted integration once foundational tests pass; do not weaken security to pass tests. Avoid unnecessary transition layers in empty pre-production environments.
- Update this roadmap in the same reviewed change as milestone completion or a material roadmap decision. Record exact environment, acceptance scope, outstanding blockers and source evidence when available. Do not mark a milestone released just because a patch was implemented.

## References

- [IG overview](../README.md)
- [Package architecture](ig-core-architecture.md)
- [Media workflows](media-workflows.md)
- [Nexus integration and release](nexus-consumer-integration-release.md)
- [Consumer production provisioning](nexus-consumer-production-provisioning.md) — historical provisioning details; verify current origin/environment before applying.
- [Tenant Settings](tenant-settings.md)
- [Service access](service-access.md)
- [Embedded editor](embedded-editor.md)
