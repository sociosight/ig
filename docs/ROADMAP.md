# IG roadmap

Last updated: 2026-12-04

This is the living milestone and acceptance register for IG (AI Media Generation Control Plane). Update it when a milestone is planned, implemented, validated, released, deferred or superseded. Keep historical acceptance evidence distinct from plans and code-only completion. Detailed contracts and runbooks remain in their respective documents.

## Current checkpoint — Nexus reference implementation

**PASS: live interactive centralized tenancy and image generation on IG Preview (owner acceptance, 2026-12-04).**

- IG: `ig-rust.vercel.app`, branch `vercel-preview`, isolated Preview database and Blob storage.
- IS: `auth.castleworld.app`; Consumer registry environment `staging`; IG governance `enforce`.
- Ordinary IS login, dedicated Consumer OAuth consent, ES256 private-key authentication, DPoP nonce challenge/retry, canonical tenant mapping, membership, entitlement and effective operation authorization have been exercised successfully.
- Provider configuration and a successful image generation visible in IG Generations were reported by the owner.
- IS native administration regression suite: 111/111 passed before its latest release. Earlier compatibility, membership, lifecycle and Consumer runtime suites also passed.
- Live denial/revocation drills, long-running work, delegated service/editor authorization, and future IG Production acceptance remain separate gates. Do not equate the interactive reference implementation with complete retirement of legacy governance.
- Preserve the accepted code checkpoint before renewal changes. Suggested annotated tag: `ig-nexus-v1-validated` (tag publication not yet verified).

## Active priorities

| ID | Milestone | State | Next action / acceptance |
| --- | --- | --- | --- |
| IG-NEXUS#0001B–D | Consumer contract, OAuth integration, governance and provisioning | Implemented; live interactive path validated | Preserve the existing contracts and provisioning runbooks. |
| IG-NEXUS#0002 / #0002A | Live centralized tenancy and credential-safe diagnostics | PASS — interactive Preview reference | Record live negative/revocation drills and worker coverage separately. |
| IG-NEXUS#0003 | Automatic Consumer session continuation | Next — depends on IS renewal contract | IS to establish generic, secure renewal; IG to integrate server-side renewal without interrupting work. |
| TBD | Delegated service and embedded editor authorization | Pending IS delegation/actor-evidence contract | Preserve recipient, actor, tenant, operation and resource authorization; existing unsupported paths fail closed in enforce. |
| IG-DEPLOY#0001 | Permanent Preview/Production separation | Preview operational; Production deferred | Provision `ig.castleworld.app` with separate client/key/DB/storage; consider a fresh Production DB while preserving old data for rollback. Verify queue isolation and migrations before release. |
| TBD | Legacy tenancy retirement | Deferred | Only after accepted browser, worker, service/editor and revocation paths; preserve local resource IDs and application-specific permissions. |

### IG-NEXUS#0003 — automatic renewal

Current behavior: the resource-only Consumer profile issues an access token for at most 300 seconds; IG requires explicit reauthorization rather than accepting a refresh token. This interrupts active work.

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
| IG#0016 | Kling video adapter | Candidate/backlog; verify model capabilities and provider contract before implementation. |
| TBD | Deterministic soundtrack/audio composition | Design/investigation backlog; non-generative trim, fades, gain, mix/duck, mux, immutable output and selective revisions; validate execution environment before implementation. |
| TBD | Generic provider configuration UI | Deferred; retain shared backend configuration rules with provider-specific form extensions as needed. |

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
