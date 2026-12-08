# IG#0017 Wan 3.0 duration investigation

Reviewed on 2026-12-08 against IG Preview commit `2d578f896d5626f390b73fee78547b65b368e141`. GitHub identifies the difference from the available local commit as roadmap-only. The feature checkout uses the matching source and verified current roadmap. Ordinary IS login and legacy tenancy are the operating baseline.

## Findings

**Confirmed defect in the Generation Lab.** The controlled input rendered `bounded()` on every keystroke. For Wan, clearing a two-second value restored two immediately, typing an initial `1` rendered `2`, and `31` silently became `30`. An untouched duration also serialized as two, overriding the backend's five-second default. A valid value entered in one edit already survived the old resolver when the current capability range admitted it. The observed behavior explains a route to requesting two seconds, but historical Job data is needed to establish whether it caused the reported Preview results.

The correction separates the untouched default from a blank or invalid draft. Five seconds is the generic default projected into the active capability range. An explicit duration remains unchanged while editing and across provider/model changes, attachment edits, and capability refresh. An unavailable duration must be corrected before request construction. The backend continues to enforce its per-model bounds.

| Boundary | Finding |
| --- | --- |
| Easy and Medium | Auto intersects eligible models' durations using the greatest minimum and smallest maximum. Wan alone offers 2–30. The stock Kling range is 3–30, so their intersection is 3–30 when both are eligible. |
| Hard | Explicit model uses its own bounds. Selecting a provider shows its shared controls. Selecting a model that excludes the current input leaves it visible and invalid until the user changes it. |
| Request and validation | `buildMediaRequest` writes `output.duration_seconds`. The public schema requires a strict integer and supplies five when omitted. Catalog validation rejects 1 and 31 for Wan, including first-frame requests. |
| Job and selection | Submission resolves provider/model before enqueue and stores the normalized request and pinned selection. Duration participates in model eligibility. No worker-side selection fallback is applied to an accepted Job. |
| Worker and provider | The worker rereads the Job's duration, validates it, and passes it unchanged to Wan's `parameters.duration`. Resolution is uppercased. The first-frame path adds only the approved typed image reference. |
| Continuation and recovery | A single POST creates the task. The checkpoint stores its identifier and the requested output. Polls and recovery use that identifier. Ambiguous submission remains non-retryable at the provider boundary. |
| Ingestion and playback | IG downloads and stores the original MP4 bytes. Provider usage duration is separate from `Artifact.duration_seconds`, which describes the inspected original stream and can be unavailable. The gallery uses a static contact sheet and opens the original MP4. No two-second playback or ingestion cap was found in the reviewed path. |

[Frontend form](../frontend/src/lib/generation.ts) · [Video submission](../app/media/video_service.py) · [Worker](../app/media/video_tasks.py) · [Wan adapter](../packages/ig-core/ig_core/providers/alibaba/video.py) · [Media inspection](../packages/ig-core/ig_core/artifacts/media_metadata.py)

## Preview evidence and account verification

Vercel reported the Preview deployment READY at the baseline commit. Its retained runtime search returned no matching video lifecycle logs in the checked window. The Neon connector identified the isolated project named `neon-db-ig-preview`, but the SQL call required approval that this session could not grant. The workspace had no existing connection matching that Preview compute. Therefore no live Job, operation ID, provider errors, duration measurements, or tenant provider settings were verified. The actual tenant workspace, region, activated deployment scope, account balance and free seconds remain open. There were no provider submissions.

The local installed `ig-core==0.2.0` adapter, schemas, validation and inspection source matched the reviewed baseline. Its Wan catalog was 2–30 and its schema default was five. Vercel's public deployment metadata and build event access did not establish the installed worker file hash. The isolated rebuilt `0.2.1` wheel matched the updated adapter and duration contract. Verify the worker's dependency installation for the new deployment before a hosted test.

On the approved Preview connection, confirm the original tenant using `tenant_domains.hostname`, inspect the Alibaba provider catalog/configuration without retrieving credentials, then use the following bounded projection for historical Jobs. It excludes prompts, URLs, payloads, credentials, user identity and raw error text.

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';

SELECT j.job_id, j.created_at, j.status AS job_status,
       j.input_json::jsonb #>> '{request,output,duration_seconds}' AS requested_seconds,
       j.input_json::jsonb #>> '{request,output,resolution}' AS resolution,
       j.input_json::jsonb #>> '{request,output,aspect_ratio}' AS aspect_ratio,
       (SELECT array_agg(ref->>'role')
          FROM jsonb_array_elements(
            CASE WHEN jsonb_typeof(j.input_json::jsonb #> '{request,references}') = 'array'
                 THEN j.input_json::jsonb #> '{request,references}' ELSE '[]'::jsonb END
          ) AS ref) AS reference_roles,
       j.input_json::jsonb #>> '{selection,provider}' AS selected_provider,
       j.input_json::jsonb #>> '{selection,model}' AS selected_model,
       e.execution_id, e.status AS execution_status, e.provider, e.model,
       e.metadata_json::jsonb #>> '{video_lifecycle,phase}' AS submission_phase,
       e.metadata_json::jsonb #>> '{provider_operation,operation_id}' AS operation_id,
       e.metadata_json::jsonb ->> 'error_code' AS ig_error_code,
       a.artifact_id, a.duration_seconds AS inspected_mp4_seconds,
       a.metadata_json::jsonb #>> '{provider_metadata,request_id}' AS completion_request_id,
       a.metadata_json::jsonb #>> '{provider_metadata,usage,duration_seconds}' AS provider_output_seconds
FROM jobs AS j
JOIN tenant_domains AS d ON d.tenant_id = j.tenant_id AND d.hostname = 'ig-rust.vercel.app'
LEFT JOIN LATERAL (
    SELECT execution_id, tenant_id, user_id, status, provider, model, metadata_json
    FROM executions AS e
    WHERE e.job_id = j.job_id AND e.tenant_id = j.tenant_id AND e.user_id = j.user_id
    ORDER BY e.attempt DESC, e.created_at DESC
    LIMIT 1
) AS e ON true
LEFT JOIN artifacts AS a ON a.artifact_id = e.metadata_json::jsonb ->> 'artifact_id'
                        AND a.tenant_id = j.tenant_id AND a.user_id = j.user_id
WHERE j.capability = 'video.generate'
  AND (j.input_json::jsonb #>> '{selection,model}' = 'wan3.0-video' OR e.model = 'wan3.0-video')
ORDER BY j.created_at DESC
LIMIT 50;

COMMIT;
```

A request absent from Jobs calls for browser and submission-layer evidence. A Job without a provider operation may have failed before submission, been rejected by Alibaba, or have an ambiguous submit outcome. Check the execution phase and logs. A task with a terminal provider failure has a provider operation ID. A successful Job with a short original needs the provider usage, artifact stream duration and original bytes compared separately.

## Provider contract and diagnostics

Alibaba documents `wan3.0-video` at 30 fps in 480P, 720P or 1080P, with integer durations 2–30 and default five without input video. Generation is asynchronous. The Workspace endpoint, model and API key must belong to the same region. The Singapore International free offer is 30 total input/output video seconds, subject to the account's eligibility, remaining quota and validity. The pricing page gives no two-second per-task restriction. [Wan API reference](https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference/) · [Model Studio pricing](https://www.alibabacloud.com/help/en/model-studio/model-pricing#wan3.0-video-generation)

Existing successful metadata records the request ID and a few numeric usage fields. Rejected submissions and failed tasks were largely indistinguishable from the sanitized Job error alone. The adapter emits `video.wan.response` for submit and poll, with HTTP status, UUID-shaped provider request and task IDs, known task state, requested model, submitted duration/resolution and bounded usage. It classifies only recognized error codes. Quota, rate limit, balance, authentication, model, parameters, access and transient server errors have separate categories. Unknown codes remain unclassified. HTTP status and the existing exception types retain their handling and replay behavior. The event omits response messages and raw bodies, request headers, URLs, prompts and references. [Alibaba error codes](https://www.alibabacloud.com/help/en/model-studio/error-code)

## Controlled Preview acceptance

1. In the actual Model Studio workspace, verify `wan3.0-video` activation, endpoint region and deployment scope, the workspace permissions for the configured key, and the quota or available balance. For Singapore International 480P text-to-video, five successful output seconds list at **US$0.25** before eligible free quota or discounts. The published Singapore Global list price is about **US$0.2063** for the same request and has no free quota. Confirm the applicable price in the console and obtain explicit operator approval for any billable run.
2. On the reviewed Preview build in legacy mode, use the existing authorized tenant. Select Alibaba and `wan3.0-video` explicitly in Hard mode, then 480p, 16:9, five seconds, and zero references. Submit once. Record the Job ID, persisted non-sensitive output options and resolved model.
3. Follow the existing operation via Jobs and Executions. Confirm every poll uses the first checkpointed task ID. If normal recovery is needed, verify it resumes that same ID. An ambiguous submit requires reconciliation with Alibaba before any replacement request.
4. Compare the requested five seconds with `usage.output_video_duration`, IG's measured Artifact duration, and the original MP4. Download through the authorized Artifact content route. Use `ffprobe -v error -select_streams v:0 -show_entries stream=duration,avg_frame_rate -of json downloaded.mp4`, or the existing IG media inspector.
5. Record one outcome, including safe provider code and request ID if applicable. A second billable request requires a new decision.

## IG#0017A Preview release

No migration is needed. The backend pins `ig-core==0.2.1` and `uv.lock` resolves it from `packages/ig-core`. The exported `requirements.txt` references that same versioned source directory. The Vercel Python service defines both the FastAPI entry point and the `ig-jobs` subscriber in the same `pyproject.toml`. The local package's uv cache keys include its metadata and Python sources. The release check built a wheel with caches disabled, compared all 35 installed Python sources byte-for-byte, and imported both entry points against the installed wheel.

1. Confirm `origin/vercel-preview` still matches the reviewed parent. Fast-forward the branch to the reviewed release commit and push only `vercel-preview`. Before the Git-triggered build, set `VERCEL_FORCE_NO_BUILD_CACHE=1` for Preview scoped to `vercel-preview`. Keep `NEXUS_TENANCY_MODE=legacy` and use the existing isolated Preview database and Blob storage.
2. Check the deployment target, branch, and exact Git commit in Vercel. Inspect the backend build for the fresh local `ig-core==0.2.1` install and confirm discovery of the `app.jobs.vercel_subscriber` queue subscriber from the same Python service. Verify the deployment is READY and `ig-rust.vercel.app` points to that commit. Check `/health` before opening Generation Lab. [Vercel build cache controls](https://vercel.com/docs/deployments/troubleshoot-a-build#managing-build-cache)
3. Record the deployment ID and package-install evidence separately from the operator's live acceptance. Hosted acceptance starts after the package and deployment checks pass.

### Operator checklist

1. Sign in to IG Preview, choose video and select Alibaba Wan 3.0 in Hard mode to exercise the full Wan range. Confirm the untouched duration defaults to five seconds. Clear the field, type 2, 5, 10, 15 and 30, and confirm the input stays editable. Check that a blank, 1, 31 or a fractional value blocks submission before an API request.
2. Enter a valid explicit duration and change references, then change to a model that supports that duration. Confirm the input retains the explicit value. For a narrower model, an out-of-range value should remain visible with a validation error.
3. Confirm the authorized Singapore workspace has model access and check remaining free seconds, balance and current pricing. When ready, follow the controlled test above for **one** five-second, 480p text-to-video submission. Confirm one Job and one provider task ID across continuation and any normal recovery. Keep the browser Network panel or Job ID for correlating the submission.
4. Compare the measured original MP4 video-stream duration with five seconds. The IG acceptance tolerance is one nominal 30 fps frame (about 0.033 seconds), measured before any rounding for display. Record provider-reported `usage.output_video_duration` and the measured Artifact duration separately. If timing is missing from the stream, inspect the original with the existing media inspector before recording a result.
5. If Alibaba rejects the operation, look for `video.wan.response` in the Preview subscriber runtime logs during the Job's execution. Correlate by the provider request ID or task ID when present. Record the HTTP status, allowlisted provider code and category, task status, model, requested duration and resolution, and any safe usage fields. Resolve an ambiguous submission before considering another request.

## Regression results

- 93 focused backend tests passed. The full backend suite recorded 619 passes and 53 skips. The length regression covered 2, 5, 10, 15 and 30 seconds in both input modes, plus 1 and 31 rejected before enqueue in both modes. A deliberate provider-usage/MP4 mismatch verified that the Artifact's measured duration remains separate.
- 17 standalone installed-wheel tests and 81 non-browser frontend tests passed. Typecheck, build and lint passed with the existing `AuthScreen.tsx` lint warning. The browser test was blocked by the sandbox's localhost bind restriction.
- The read-only Job evidence SQL was validated using disposable PostgreSQL with fixture rows. Hosted Job analysis, worker build provenance and live acceptance are still pending.
