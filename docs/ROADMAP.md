# IG roadmap

Last updated: 2026-12-07

This is the living milestone and acceptance register for IG (AI Media Generation Control Plane). Update it when a milestone is planned, implemented, validated, released, deferred or superseded. Keep historical acceptance evidence distinct from plans and code-only completion. Detailed contracts and runbooks remain in their respective documents.

## Current checkpoint — Nexus reference implementation

**PASS: live interactive centralized tenancy and image generation on IG Preview (owner acceptance, 2026-12-04).**

- IG: `ig-rust.vercel.app`, branch `vercel-preview`, isolated Preview database and Blob storage.
- IS: `auth.castleworld.app`; Consumer registry environment `staging`; IG governance `enforce`.
- Ordinary IS login, dedicated Consumer OAuth consent, ES256 private-key authentication, DPoP nonce challenge/retry, canonical tenant mapping, membership, entitlement and effective operation authorization have been exercised successfully.
- Provider configuration and a successful image generation visible in IG Generations were reported by the owner.
- IS native administration regression suite: 111/111 passed before its latest release. Earlier compatibility, membership, lifecycle and Consumer runtime suites also passed.
- Live denial/revocation drills, long-running work, delegated service/editor authorization, and future IG Production acceptance remain separate gates. Do not equate the interactive reference implementation with complete retirement of legacy governance.
- The published `ig-nexus-v1-validated` tag resolves to `1ef61fb40dc56d6dc50ac0f084f68ac3bdcc7c7e`.

## Active priorities

| ID | Milestone | State | Next action / acceptance |
| --- | --- | --- | --- |
| IG-NEXUS#0001B–D | Consumer contract, OAuth integration, governance and provisioning | Implemented; live interactive path validated | Preserve the existing contracts and provisioning runbooks. |
| IG-NEXUS#0002 / #0002A | Live centralized tenancy and credential-safe diagnostics | PASS — interactive Preview reference | Record live negative/revocation drills and worker coverage separately. |
| IG-NEXUS#0003 | Automatic Consumer session continuation | Blocked on IS renewal contract. Interactive UX preparation only. | Publish and validate the staging Consumer renewal contract, including worker eligibility and recovery after rotation ambiguity. |
| IG-NEXUS#0003A | Authorization dependency audit and simplification | Audit complete. Workspace copy and regression preparation pending review. | Keep both v1 calls and the current operation check. See the [unified admission and initial authorization handoffs](nexus-authorization-dependency-audit.md). |
| IG#0017 | Wan 3.0 duration investigation | Next after Nexus renewal; investigation only | Trace requested duration through UI, selection, job, worker, provider usage and actual MP4. Verify account quota separately; no paid probes without approval. |
| IG#0018 | BytePlus ModelArk Seedance adapter | Next after Wan investigation | Implement Seedance 2.5 via shared video contracts; verify exact model activation and capabilities, then hosted acceptance. |
| TBD | Delegated service and embedded editor authorization | Pending IS delegation/actor-evidence contract | Preserve recipient, actor, tenant, operation and resource authorization; existing unsupported paths fail closed in enforce. |
| IG-DEPLOY#0001 | Permanent Preview/Production separation | Preview operational; Production deferred | Provision `ig.castleworld.app` with separate client/key/DB/storage; consider a fresh Production DB while preserving old data for rollback. Verify queue isolation and migrations before release. |
| TBD | Legacy tenancy retirement | Deferred | Only after accepted browser, worker, service/editor and revocation paths; preserve local resource IDs and application-specific permissions. |

### IG-NEXUS#0003 — automatic renewal

On 2026-12-07, GitHub `vercel-preview` and the READY IG Preview deployment both pointed at `e662d79056426d10beee596c19b3dd922d1df977`. IS `master` and its READY deployment pointed at `22c19db64311509d8a7c2627368890360bfc9238`. The deployed IS Consumer provisioning and verification still require `authorization_code` only. IS issues a resource access token for at most 300 seconds. IG rejects responses with a `refresh_token` and requires interactive consent after expiry. [IS Consumer provisioning](https://github.com/sociosight/is/blob/22c19db64311509d8a7c2627368890360bfc9238/src/lib/identity/administration.ts#L340) · [IS Consumer contract](https://github.com/sociosight/is/blob/22c19db64311509d8a7c2627368890360bfc9238/docs/NEXUS-CONSUMER-API-CONTRACT.md#L119)

- The IG preparation opens explicit authorization in a separate tab to keep the original draft and navigation in memory. The UI distinguishes authorization required, denial, and temporary unavailability. Active polling stops on a terminal authorization error, and resuming the workspace uses read-only checks.
- Automatic renewal and its 15-minute hosted acceptance are pending. The IG-NEXUS#0002 owner acceptance above remains the live reference. The preparation requires no database migration. A future migration depends on the approved renewal profile and its rotation recovery rules.
- Local preparation checks passed on 2026-12-07 with 41 focused backend tests, 618 passing and 53 skipped in the full backend suite, 82 non-browser frontend tests, typecheck, build and four installed-wheel import checks. Lint passed with an existing `AuthScreen.tsx` warning. The sandbox blocked local PostgreSQL and browser socket startup.
- Image, speech, video continuations, workflows, recovery and artifact publication still use the originating IG session and canonical tenant. An expired grant can stop work at a current-authorization boundary. Worker renewal must be explicitly covered by the IS session policy. A separate execution-authorization contract is required if IS excludes background callers.
- The IS handoff specifies the token response, human-session bounds, rotation and recovery guarantees, and staging evidence IG needs before implementing server-side renewal. [IS renewal handoff](nexus-consumer-integration-release.md#is-handoff-for-automatic-consumer-renewal)

### IG-NEXUS#0003A — scope and authorization boundaries

The existing operation grant is part of the deployed v1 Consumer contract. The IS target design prefers trusted application API access with coarse scopes and live tenant admission. IG must retain the operation check until IS deploys an accepted equivalent. The current decision also lacks the authoritative role supplied by self-membership. The audit proposes a versioned one-request response and records the separate first-consent and renewal dependencies. The reviewed IG patch keeps the #0003 draft-preserving fallback and uses plain workspace-access language. Local checks passed with 44 focused backend tests, 621 full-suite passes and 53 skips, and 82 non-browser frontend tests. Hosted acceptance is pending. [Dependency matrix, handoffs and validation](nexus-authorization-dependency-audit.md)

## Media control plane roadmap

Historical IDs are retained. Implemented means present in code/docs or reported implementation; it does not imply fresh live acceptance on the new Preview environment.

| ID | Capability | State / remaining work |
| --- | --- | --- |
| IG#0000 | Immutable artifact storage keys and isolation | Implemented. |
| IG#0001 | Delegated service access and generation idempotency | Implemented legacy contract; Nexus enforce delegation pending. |
| IG#0002 | Durable asynchronous video recovery | Implemented; revalidate hosted video/continuation under Nexus. |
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
| IG#0014 | Ordered media workflow contracts and coordinator | Implemented per current package architecture documentation; hosted workflow acceptance under Nexus remains pending. |
| IG#0015 | Speech/voice generation | OpenAI speech adapter documented in current README; additional providers/voice capabilities and hosted acceptance pending verification. |
| IG#0016 | Kling video adapter | Implemented in Preview source (Kling registered in video provider registry); live generation acceptance not verified. |
| IG#0017 | Wan 3.0 duration investigation | Planned after Nexus renewal. Reported inability to generate beyond 2 seconds; official API and existing catalog support 2–30 seconds without video input. Root cause unverified. |
| IG#0018 | Seedance video adapter | Planned. BytePlus ModelArk Dreamina Seedance 2.5 first; verify exact model IDs, mode constraints, region/activation and safe artifact transport. |
| TBD | Deterministic soundtrack/audio composition | Design/investigation backlog; non-generative trim, fades, gain, mix/duck, mux, immutable output and selective revisions; validate execution environment before implementation. |
| TBD | Generic provider configuration UI | Deferred; retain shared backend configuration rules with provider-specific form extensions as needed. |

## IG#0017–0018 — video provider follow-up (2026-12-07)

Sequence after Nexus refresh acceptance: investigate and correct Wan duration, then implement Seedance using the existing provider-neutral async video path. Read-only diagnosis and public API research may proceed in parallel; do not mix changes into the Nexus renewal branch.

- Wan: trace selected duration, capability catalog, frontend request, persisted job selection, resolved worker request, provider parameters, provider output usage and inspected MP4 duration. Check model/region/workspace, actual account quota, and sanitized provider error codes. No documented 2-second free-tier per-request cap; Singapore free quota is 30 combined input/output seconds per official pricing. Do not assume quota is the cause. No automatic paid retry or provider submission without explicit operator approval.
- Seedance: target official international BytePlus ModelArk API, initial Dreamina Seedance 2.5 text-to-video and first-frame image-to-video, MP4, native audio toggle where supported, exact documented controls. Prefer shared ig-core catalog/adapter contracts, ig-queue delivery and IG artifact ingestion. Add tenant-specific credentials and model selection; reuse existing UI/config services. Expand references, last-frame, editing and extension only after the basic path is accepted. Verify portrait/reference asset restrictions; do not publish private artifacts to bypass provider requirements. Preserve submitted task identity, bounded download, safe output host validation, and ambiguous-submission fencing. Validate mock contracts and installed wheels before hosted smoke tests.
- Official sources checked 2026-12-07: [Wan API](https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference/), [Wan pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing), [ModelArk create video task](https://docs.byteplus.com/en/docs/modelark/create-video-generation-task-api), [ModelArk retrieve video task](https://docs.byteplus.com/en/docs/modelark/get-video-generation-task-api). Actual tenant/account activation and paid generation have not been verified.

## Architectural and release rules

- IS/Nexus owns shared identity, centralized tenant membership/lifecycle, entitlements and operation decisions; IG owns local application records, resource access, provider credentials, jobs, artifacts, workflow state and application-specific permissions. Never infer identity from email or canonical tenant mapping from a local ID.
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
