# Seedance provider addition — planned

Owner-requested roadmap addition, 19 December 2026. No provider has been activated, no paid request made, and no model price is approved by this document.

## Scope and provider verification
- Evaluate official BytePlus ModelArk Seedance API (including Seedance 2.5, Flash variant if entitled; newer variants such as 2.6 only if confirmed in the actual account, API region and catalog). Dreamina/TikTok consumer subscriptions are not a commercial IG API integration.
- Verify regional availability, commercial/API terms and tenant credential entitlement, exact API endpoint/model IDs, rate limits, durations/resolutions/aspect ratios, input modes (text/image/video/reference, first/last frame, audio where supported), moderation, pricing units and outcome billing in current official provider docs and sandbox. Source: https://docs.byteplus.com/en/docs/ModelArk/ and https://www.byteplus.com/en/product/seedance . Treat examples as candidates, not fixed IDs. Localized availability can differ; actual tenant discovery and successful capability test govern enablement.
- Start with one verified model and supported video generation mode. Extend references/audio and additional variants after validation, not a launch blocker. Keep Wan/Kling available.

## IG implementation
- Register provider adapter and versioned model capabilities in the existing tenant-aware catalog and provider administration. Store credentials encrypted per tenant, never in client or source. Default disabled until authorized credential, rate card, entitlement and validation pass. No hard-coded model names in Studio selection logic.
- Keep generic discovery GET /v2/media/capabilities and submission POST /v2/media/generations; follow existing equivalent routes/contracts if versioned. Studio Easy -> automatic IG route selection; Advanced explicit override -> validated explicit/hard route; Advanced without override may retain auto. Reject unsupported/disabled model, operation, duration, resolution, references, output or over-budget request before cost/dispatch. No silent fallback for explicit selection.
- Normalize async task creation, provider task ID, status poll/webhooks only where supported, timeout/uncertain/reconcile semantics, idempotency and rate-limit handling. Recover and reconcile original operation before retry; never resubmit blindly. Copy temporary provider result to authorized artifact storage before source URL expires; persist media metadata, hash, provenance and canonical artifact/playback reference.
- Add provider-specific cost measurement, versioned effective tariffs and units; quote and cap before paid work, retain actual provider usage and actual cost for billing settlement. Never infer provider tariff from consumer subscription or mockup illustration. Studio owns customer credit/fiat policy and user approval; IG returns authorized estimate/actual metering and outcome. Retain correlation IDs and provider request IDs; do not leak credentials.
- Maintain model routing capability flags (e.g. Seedance planned, operational, disabled) rather than hard-wiring it as default. Plan and shot requirements determine Easy model; advanced may change video generation from Wan to Seedance when enabled. Price and capability changes invalidate affected quotes before dispatch. Existing image, voice and video endpoints remain backward-compatible.

## Acceptance checks
1. Document model eligibility, capability matrix and current verified rate card; disabled models do not appear as usable in discovery. Fake/sandbox adapter tests before any paid account trial.
2. Validate text/image/reference and resolution combinations; reject incompatible reference slots/tenant credentials; no leakage across tenants.
3. Async accepted, successful, failure, throttling, timeout/unknown, reconciliation, duplicate submit, callback/poll racing and artifact persistence tested; no duplicate spend.
4. Studio integration: Easy chooses validated routes; Advanced can choose operational Seedance; planned provider disabled in actual product. Quote and actual costs reconcile independently from customer credit tariff.
5. Owner-approved limited live experiment and acceptance before enabling any paid route or production deployment.

Related: [generic video generation](video-generation.md), [capabilities](media-capabilities.md), [Studio integration](sandcastle-integration.md), [Studio design](https://github.com/ywptr/sandcastle/blob/master/docs/v2/CREATIVE_ASSISTANT_GENERATION_REVIEW.md).
