# IG#0017B Video Artifact delivery and inspection

## Preview evidence

The accepted IG#0017A deployment `dpl_B7giRB97rQcwKdwBW12zjuEzT3xo` was READY at commit `f06bce21fdf046b20d0d460e4b0bff733950e2b6`. The operator verified the original five-second Alibaba Wan first-frame video with native audio. No new provider request is needed.

| Evidence | Value |
| --- | --- |
| Artifact | `2eb51c61-7677-4559-8a23-e5da57b3f08f` |
| Job | `5e8fea05-4cbb-4944-9624-39fe2ba78f5c` |
| Alibaba task | `1aeb3f84-89ab-413f-a005-2dbd446165c8` |
| Original | 3,838,543 bytes, valid trailing `moov` at offset 3,830,684 |
| Video | H.264 High `avc1`, yuv420p, 480 × 854, 5.000 s, 30 fps, 150 frames |
| Audio | AAC LC stereo, 44.1 kHz. Total container duration about 5.038 s. |
| SHA-256 | `751b0a4b1437e935a5e1f6c65ff2e8242baddb5bb76028a910154087ff0df332` |

The operator reported the original-content route returned 200 and `video/mp4` without `Content-Length`, and direct Chrome playback was stuck at 0:00. The route ignored `Range`. That is a confirmed HTTP delivery defect for clients that need random access to the original's trailing MP4 index or media bytes when seeking. Authenticated browser request headers could not be captured in this session, so the exact hosted Chrome request sequence is unverified.

Subscriber logs for the Artifact show `stage=decode`, `DecoderProcessError` and return code 1. That is the parent fallback when it receives no usable child exception record. The prior worker stripped the inherited environment and launched `python -m` from the app directory while its installed modules could live on separate package roots. The local split-install reproduction exited 1 with empty stdout at the worker import. Its metadata subprocess found the worker when started from the package root, then failed to import the separately installed codec. The original logs did not report the failing hosted stage. The reproduction establishes a packaging defect, and the exact hosted failure still needs confirmation. [Vercel Python builder changes](https://github.com/vercel/vercel/blob/main/packages/python/CHANGELOG.md)

## Correction

The authenticated original endpoint serves complete responses with a known length and announces byte ranges. Closed, open-ended and suffix ranges return `206` and the exact byte slice. Valid non-overlapping requests return `416` and `Content-Range: bytes */<size>`. Malformed syntax, unsupported units, multipart requests and requests with `If-Range` receive the full representation. Full and partial original responses use `private, no-store`. Tenant and user ownership and the retention fence are checked before storage access.

Local reads seek directly. Private Blob and Drive range reads send a single upstream range and validate its status and offsets before forwarding bytes. The Blob adapter targets only the bound store's private endpoint and rejects redirects. It does not use the pinned SDK's full-buffer read for a range. The established complete-download path remains available. No remuxing or original-byte changes are needed. [Vercel Blob range examples](https://vercel.com/docs/vercel-blob/examples) · [Google Drive media downloads](https://developers.google.com/workspace/drive/api/guides/manage-downloads)

Metadata and preview use the same isolated decoder launcher. It passes the installed `ig_core`, PyAV and Pillow package roots explicitly without forwarding credentials or relying on the current working directory. The child retains the original address-space, CPU, output-file, descriptor and core-dump limits. The parent retains timed process-group termination. PyAV still opens only local MP4 data and the derivative remains a deterministic WebP contact sheet. On failure, look for `artifact_video_metadata` or `artifact_preview` with the stage, safe exception class and child return code. Child stderr and exception messages are discarded.

## Targeted recovery on isolated Preview

Use a release checkout with the fresh `ig-core==0.2.2` and `ig-storage==0.1.1` wheels. Use an authorized operations process with the isolated Preview database and private storage credentials already configured. Resolve the actual tenant and owner from the existing authorized Artifact record. Obtain the safe database target label with the existing database safety check. The command first verifies the row's recorded hash and then streams the existing original through a SHA-256 check and bounded inspection. It fills only missing media properties and reuses the current preview lease and publication fences. A ready derivative is reused. The original ID, storage locator, timestamp, lineage, and retention state are preserved.

```sh
python scripts/retry-artifact-preview.py \
  --artifact-id 2eb51c61-7677-4559-8a23-e5da57b3f08f \
  --tenant-id "$IG_PREVIEW_TENANT_ID" --user-id "$IG_PREVIEW_OWNER_ID" \
  --repair-video \
  --expected-sha256 751b0a4b1437e935a5e1f6c65ff2e8242baddb5bb76028a910154087ff0df332
```

The command above inspects the selected row without writes. For the authorized repair, append `--execute --allow-production-write --confirm-database-target "$IG_ISOLATED_PREVIEW_DB_TARGET"`. The legacy flag name is required by the existing guard for every remote database. Use the exact isolated Preview target only. Video repair rejects runtimes explicitly labeled Production. Success reports the measured properties and `preview_status=ready`. A failure leaves the original intact. Confirm the reported cause before running again.

## Hosted acceptance

1. Build the reviewed candidate for Preview with the build cache disabled. Verify the exact Git commit, both package versions, and subscriber discovery. Keep legacy tenancy. No database migration is required.
2. Before repairing the preview, open the original as its owner. In Chrome DevTools Network, capture only the method, `Range`, status, `Content-Range` and `Content-Length`. Compare a complete GET, `bytes=0-1`, `bytes=-7859`, and `bytes=3838543-`. Expected responses are 200, 206, 206, and 416, respectively. Both ranges must match the corresponding slices of the full download. The suffix starts at the trailing `moov` atom. Do not capture cookies, authorization headers or storage URLs.
3. Play the original directly, play it from the existing IG Generations result via **Open video output**, and seek forward and backward. Check that playback advances beyond 0:00 and that audio is audible. Download and hash the full original to verify the checksum above.
4. Repair the selected Artifact and confirm its API reports width 480, height 854, video-stream duration 5.0 and fps 30. The version-one preview should be ready with three positions at 0.5, 2.5 and 4.5 seconds. Verify a ready contact sheet appears in Generations.
5. Confirm the existing Job, original Artifact and Alibaba task IDs are unchanged and no additional Job or provider operation was submitted. Hosted playback, private Blob range behavior, and repair remain pending until this checklist is run.

Local tests use both leading- and trailing-`moov` H.264/AAC fixtures. They cover exact delivery slices, forward and backward PyAV seeks over authenticated HTTP ranges, authorization and retention denial, original hash preservation, stream metadata, deterministic contact sheets, and repeat repair. The hosted storage transport contracts were exercised with mocks. Authenticated Preview access and local Chromium execution were unavailable in the test session.

The final backend suite recorded 624 passes and 53 skips. The fresh installed wheels passed 24 standalone tests and loaded from both FastAPI and the Vercel Queue subscriber entry points. All 81 non-browser frontend tests, typecheck and build passed. Lint reported the existing `AuthScreen.tsx` warning.
