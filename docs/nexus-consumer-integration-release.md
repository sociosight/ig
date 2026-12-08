# IG Nexus Consumer production release

The shared callback and tenancy modes build on IG-NEXUS#0001B and the first 0001C checkpoint. This document supersedes the provisional separate callback in the earlier 0001C handoff. The prepared [production registration record](nexus-consumer-production-registration.json) is incomplete until IS confirms the application UUID and IG supplies the real public key. The existing IS OIDC login passed with the approved callback. The shared callback is implemented in IG source and still needs live Consumer acceptance.

| Item | Production value |
| --- | --- |
| Application and environment | `ig`, `production` |
| Issuer | `https://auth.castleworld.app/api/auth` |
| Resource | `https://auth.castleworld.app/api/nexus/v1` |
| Callback for both registrations | `https://ig-rust.vercel.app/v2/auth/is/callback` |
| Exact IG BFF Origin | `https://ig-rust.vercel.app` |
| Operation | `ig:tenant.access` |
| Scopes | `nexus:tenants:read`, `nexus:membership:self`, `nexus:entitlements:read`, `nexus:access:evaluate` |
| Client profile | Authorization Code, PKCE S256, ES256 `private_key_jwt`, ES256 DPoP with code binding, explicit consent, public subject, one resource, 300-second maximum access-token lifetime |
| IG public JWKS, `kid`, RFC 7638 thumbprint | Pending real key preparation or verified reuse in approved IG custody. Vercel metadata showed no existing Consumer configuration. |

## Shared callback

Start ordinary login using `GET /v2/auth/is/login`. Start the dedicated Consumer authorization with a same-origin browser form POST to `/v2/auth/nexus/authorize` after ordinary login. The enforced browser workspace offers an authorize or renew control. During shadow acceptance an operator can submit the same-origin form without changing legacy access. IG records the intended transaction when it starts, looks it up by the opaque state at the callback, and verifies its browser binding before exchanging the code. Ordinary login and link use the ordinary IS client and ID-token nonce. The ordinary link transaction also binds to the originating active IG session. The IS Consumer profile excludes OIDC scopes and supplies a resource access token, so that transaction uses its own Secure browser nonce and the existing verified IG identity. OAuth state is one use. Neither a callback query parameter nor an old flow cookie can select a client. The callback rejects ambiguous state/code inputs, and both flows redact callback query strings in IG logs.

The Consumer resource session uses an encrypted, per-grant P-256 DPoP private key. IG sends its RFC 7638 thumbprint in `dpop_jkt` when starting authorization and proves possession of the same key at redemption and on resource requests. Resource proofs include the access-token hash, exact method and URI, a fresh JWT ID, and the IS nonce when challenged. IG verifies the signed access token, audience, issuer, client, canonical public subject, scopes, expiry, and `cnf.jkt`. It uses reauthorization instead of a refresh token. Logout or expiry makes the grant unusable. A fresh grant on the same session can authorize later work while the original session and tenant mapping remain valid. [RFC 9449](https://www.rfc-editor.org/rfc/rfc9449.html)

## IG configuration and key custody

Keep existing `IS_OIDC_DISCOVERY_URL`, `IS_OIDC_CLIENT_ID`, `IS_OIDC_CLIENT_SECRET`, `IS_OIDC_REDIRECT_URI`, and `IS_OIDC_POST_LOGIN_REDIRECT` for ordinary login. Configure `IG_NEXUS_ISSUER`, `IG_NEXUS_BFF_ORIGIN`, `IG_NEXUS_ENVIRONMENT`, `IG_NEXUS_APPLICATION_ID`, `IG_NEXUS_CLIENT_ID` and `IG_NEXUS_CANONICAL_TENANT_ID` for the approved Consumer profile. Use the exact UUIDs and client ID from IS read-back. Keep `NEXUS_TENANCY_MODE=legacy` during release preparation. Configure separate non-Production issuer/client profile, BFF Origin, database, assertion key and grant keyring. No new runtime dependencies are needed.

Use an approved persistent, user-owned directory outside Git and a host terminal with the verified IG Vercel project and production environment selected. The generation command interactively prompts for a passphrase held in IG's approved secret manager and writes an encrypted PKCS#8 file. The JSON output contains only the public registration material. If an approved key already exists, use `inspect` instead of generation and compare its `kid` and thumbprint with existing records. The following writes are for the authorized IG operator during the agreed release window.

```bash
set -euo pipefail
umask 077
install -d -m 700 "$IG_APPROVED_PRIVATE_KEY_DIR"
python -m app.ops.nexus_consumer_keys generate "$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem" \
  > "$IG_APPROVED_PRIVATE_KEY_DIR/public-registration.json"
openssl pkey -in "$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem" \
  | vercel env add IG_NEXUS_ASSERTION_PKCS8 production --type secret
python -c 'from cryptography.fernet import Fernet; import sys; sys.stdout.buffer.write(Fernet.generate_key())' \
  | vercel env add IG_NEXUS_SESSION_ENCRYPTION_KEYS production --type secret
```

Repeat key preparation independently in the separately approved non-production custody and secret scope. The backend derives a stable `kid` as `ig-consumer-<RFC 7638 SHA-256 thumbprint>`. Check public export from an authorized configured backend with `python -m app.ops.nexus_consumer_keys configured` and compare it with independent JOSE thumbprint calculation and IS disabled-client read-back. Use production-scoped server secrets, with no public prefixes. Keep the assertion private key, PKCS#8 backup, passphrase, Fernet keyring, DPoP private keys, raw tokens, PKCE verifier, and IG session cookies exclusively inside IG custody. Assertions and proofs go only to their HTTPS protocol endpoints. Send the tuple, public JWKS, `kid`, thumbprint and custody confirmation to IS. [RFC 7638](https://www.rfc-editor.org/rfc/rfc7638.html) · [Vercel Secret variables](https://vercel.com/docs/environment-variables/sensitive-environment-variables)

For the independent calculation, run this from the IS checkout with Node and its installed JOSE library, passing only the public export path.

```bash
node --input-type=module - "$IG_APPROVED_PRIVATE_KEY_DIR/public-registration.json" <<'JS'
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { calculateJwkThumbprint } from "jose";
const { jwks, rfc7638_sha256 } = JSON.parse(readFileSync(process.argv[2], "utf8"));
assert.equal(jwks.keys.length, 1);
const [key] = jwks.keys;
assert.deepEqual(Object.keys(key).sort(), ["alg","crv","kid","kty","use","x","y"]);
assert.equal(await calculateJwkThumbprint(key, "sha256"), rfc7638_sha256);
assert.equal(key.kid, `ig-consumer-${rfc7638_sha256}`);
JS
```

For assertion-key rotation, obtain IS's Production rotation procedure before replacing the existing backend secret. Where approved, register both public keys temporarily, read back both fingerprints, deploy the new signer and remove the old public key after the maximum assertion lifetime and deployment overlap. If the key is compromised, use IS deny-generation and disable, retire the compromised key and require new authorization. For grant encryption rotation, prepend the new Fernet key in the comma-separated keyring, then remove the old key after all prior pending flows and tokens expire or are purged.

## Exact IS operator actions

1. Verify the IS release and migration ledger against IS-NEXUS#0001A. Resolve the canonical active application behind `ig` and the active canonical Prime UUID. Verify the pilot subject's active owner/admin membership and explicit IG entitlement through the approved IS operator tools. IG must receive authoritative IDs and evidence before changing local mappings.
2. Approve the tuple from the registration record with the actual public JWKS and thumbprint. Use the verified IS release and its separately approved gates `IDENTITY_NEXUS_CREDENTIALS_ENABLED`, `NEXUS_MEMBERSHIPS_ENABLED`, and `NEXUS_CONSUMER_API_ENABLED`. Set `NEXUS_CONSUMER_ENVIRONMENT=production`, `NEXUS_CONSUMER_RESOURCE=https://auth.castleworld.app/api/nexus/v1` and `NEXUS_CONSUMER_TRUSTED_ORIGINS=https://ig-rust.vercel.app` for the pilot. Leave `NEXUS_CONSUMER_DIRECT_HTTPS_ORIGIN` unset on Vercel. Reconcile the administration journal's environment constraint using the approved IS-NEXUS#0001A release procedure. If the canonical resource is absent, use the independently approved `resource` action.
3. For disabled provisioning, create `NEXUS_IG_CONSUMER_APPROVAL` with exactly the fields below. `IG_APPROVED_IS_ACTOR_ID` and `IG_APPROVED_NEXUS_APPLICATION_ID` must come from IS. `IG_PROVISION_REQUEST_ID` is the approved distinct request UUID v4. The reviewed IS workflow hard-codes the IG scopes and operation and records them in its receipt.

```bash
python - "$IG_APPROVED_PRIVATE_KEY_DIR/public-registration.json" \
    "$IG_APPROVED_IS_ACTOR_ID" "$IG_APPROVED_NEXUS_APPLICATION_ID" "$IG_PROVISION_REQUEST_ID" <<'PY_MANIFEST'
import json
import re
import sys
from pathlib import Path
from uuid import UUID

path, actor, application, request = sys.argv[1:]
if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", actor):
    raise SystemExit("Invalid approved IS actor ID")
if str(UUID(application)) != application or str(UUID(request, version=4)) != request:
    raise SystemExit("Use the verified application UUID and an approved UUID v4 request ID")
jwks = json.loads(Path(path).read_text())["jwks"]
if set(jwks) != {"keys"} or len(jwks["keys"]) != 1 or set(jwks["keys"][0]) != {
    "alg", "crv", "kid", "kty", "use", "x", "y",
}:
    raise SystemExit("Expected the independently verified public-only JWKS")
print(json.dumps({
    "action": "provision", "requestId": request, "actorId": actor, "applicationId": application,
    "issuer": "https://auth.castleworld.app/api/auth",
    "resource": "https://auth.castleworld.app/api/nexus/v1",
    "environment": "production",
    "callback": "https://ig-rust.vercel.app/v2/auth/is/callback",
    "jwks": jwks,
}, indent=2))
PY_MANIFEST
```

4. The approved IS operator uses an authenticated session and the exact IS Origin to invoke `POST /api/nexus/registry/applications/oauth/consumer/ig` with only `requestId` and the audit `reason` in the request body. Verify the returned client ID, disabled native record and generation, binding, environment, callback, scopes, operation, consent and DPoP policy, public keys and RFC 7638 thumbprint. Verify disabled issuance denial.
5. After independent enablement approval, use a new `enable` manifest with the exact read-back `clientId` and its own request UUID. Verify fresh authorization and remove the one-action approval setting. For rollback later, use a separately approved `disable` request with the same exact tuple, client ID and new request UUID. IS owns all provisioning and platform membership actions.

## Prime verification and rollout

The recovered `old-prime` and its Nexus UUID are fixture values. The read-only IG Production tenant check could not resolve the saved Neon target from the managed runner. No live local Prime row, mapping or local administrator count is verified. Using authorized IG database access, run [the local audit](../scripts/audit-tenancy.py) with the canonical IS issuer and inspect the exact Production hostname's `TenantDomain` and referenced `Tenant`. Compare active status, existing mapping, legacy administrator count for rollback, unique UUID and ownership of local jobs, executions, artifacts, provider credentials, connections and settings. Resolve conflicting or ambiguous records before writing. Once IS has verified the canonical Prime tuple, update only the selected local row's unique `nexus_tenant_id` under the approved change. Resource IDs and historical foreign keys stay intact. Source code avoids email-based account matching and never creates platform memberships.

Use the installed IG dependencies and the verified read-only connection for the inventory.

```bash
python scripts/audit-tenancy.py --is-issuer https://auth.castleworld.app/api/auth
```

After IS evidence and the approved local write, set the psql variables `local_tenant_id` and `canonical_prime_uuid` from the reviewed records. Check the returned row and its unchanged local ID before committing. A conflicting existing mapping or a hostname mismatch must stop the change.

```sql
BEGIN;
UPDATE tenants AS t
SET nexus_tenant_id = :'canonical_prime_uuid'
WHERE t.tenant_id = :'local_tenant_id'
  AND t.status = 'active'
  AND (t.nexus_tenant_id IS NULL OR t.nexus_tenant_id = :'canonical_prime_uuid')
  AND EXISTS (
      SELECT 1 FROM tenant_domains AS d
      WHERE d.hostname = 'ig-rust.vercel.app' AND d.tenant_id = t.tenant_id
  )
RETURNING t.tenant_id, t.slug, t.status, t.nexus_tenant_id;
```

1. Verify the release commit on the feature branch. Rehearse Alembic `1a0020000020` and `1a0021000021` on an isolated IG PostgreSQL database. Both are additive. Verify the migration head, ordinary sessions, resource ownership and duplicate callback fencing. Apply and verify the approved migrations on the IG Production database before merging to main. Use the exact verified direct endpoint and a backup under the established release workflow.
2. Use only isolated preview data. IS registers a disabled non-Production client and approves enabling it after read-back. Test legacy login, then shadow Consumer success, denial and outage. Verify the shared callback, nonce and replay, expired and revoked token handling, role differences, cross-tenant job/artifact denial, provider administration, and legacy service/editor continuity. Rehearse enforce in preview, including blocked unsupported callers and non-billable worker tests. Confirm callback query credentials are redacted in platform telemetry.
3. Deploy the reviewed Production source only after the migration in legacy mode. Old in-flight browser OAuth transactions started before the release may require restarting login. After IS confirms the separately approved Production registration, configure the approved IG profile and Prime mapping, and move the approved pilot to shadow. Observe access and role differences without affecting existing legacy permissions. Confirm pilot owner/admin, membership, active tenant, explicit IG entitlement, live `ig:tenant.access`, local resource isolation and ordinary login. Repeat denial and revocation drills in preview.
4. Drain legacy queued work before switching production to enforce and retire workers serving stale configuration. Confirm the operational impact of blocking unsupported service/editor access. Move to enforce only after Prime acceptance and approval. Verify healthy application, worker and access signals.
5. For planned rollback, freeze new generation and drain or quarantine work with persisted Consumer origins, then return tenancy to legacy and verify ordinary login and local governance. For suspected credential compromise, coordinate immediate IS disable and credential retirement. Leave both additive tables, mappings, and local ownership records in place. A worker running this release refuses to execute Consumer-origin work under legacy mode. Keep older workers that lack this fence off Consumer-origin queues.

## Authorization coverage

| Caller or path | Legacy and shadow | Enforce |
| --- | --- | --- |
| Browser and tenant/provider administration | Existing local membership and role checks. Shadow logs bounded allow/deny/unavailable and role comparison without changing access. | Current Nexus human membership and `ig:tenant.access` decision, then local resource checks. Local member-management routes close. |
| Artifact, job, execution, image, and workflow routes | Existing tenant and owner filtering. | Same local ownership filters after centralized authorization. Upload, worker result and continuation publication retain fresh checks. |
| Legacy service credentials and embedded editor | Existing exact route, service, tenant and actor checks. | Fail closed. IS needs a supported recipient-bound workload/delegation profile, live tenant/application/operation grants, and defined actor evidence for service operations and editor redemption. The human Consumer grant supplies none of these. |
| Workers and recoveries | Unpinned legacy work continues. | Persisted originating session and canonical tenant required for provider execution, continuation and result publication. Local housekeeping can still reconcile state. |

IG calls the shipped self-membership and access-decision endpoints with authenticated DPoP requests. The explicit local mapping selects the UUID. IS's live effective-context query checks the active initialized tenant, active human membership and enabled IG entitlement for both endpoints. The operation decision additionally checks the caller/environment/operation grant and is valid for at most five seconds. Each request obtains a fresh decision. Resource nonces are cached within their grant and every proof is fresh. IS returns a uniform 404 for hidden, unentitled or revoked membership contexts and a uniform denied decision. Expired credentials, throttling and dependency outages cannot authorize work in enforce.

## IG-NEXUS#0003 Preview preparation

The staging reference on `ig-rust.vercel.app` continues to use interactive Consumer reauthorization with `NEXUS_TENANCY_MODE=enforce`. The workspace's **Confirm access** or **Workspace access** control opens an explicit authorization in another tab. Return to the original tab and select **Check access** after completing consent. The original workspace, drafts and settings stay mounted. Rechecking access refreshes the Jobs feed with read-only requests. Use the view's refresh control if a capabilities or workflow read needs to be repeated. Terminal Nexus authorization failures pause active polling. Temporary service failures keep their distinct error message. Generation submissions require a fresh user action.

The current grant row holds one encrypted access token and DPoP sender key, a grant ID, an access expiry, and an encrypted resource nonce. The cleanup task removes rows at access expiry. Any renewable design needs a separate renewal deadline and durable ownership and revision state. It must keep renewable rows available after access expiry while coordinating cleanup and logout with renewal. Determine the additive Alembic revision and rehearse rolling deploy and rollback on disposable PostgreSQL once IS defines the contract. This preparation uses the existing grant schema and migrations.

Local checks covered the code-only profile rejecting an unsolicited refresh token while retaining the current grant, the distinct browser error cases, and the absence of generation submission replay. On 2026-12-07, 41 focused backend tests passed. The full backend suite had 618 passes and 53 skips. All 82 non-browser frontend tests, typecheck, build, lint and four installed-wheel import checks passed. Lint reported an existing `AuthScreen.tsx` warning. PostgreSQL integration and browser checks could not start because the sandbox denied local socket binds.

Browser requests and workers converge on `DatabaseEvidenceStore` through `NexusTenantAuthority`. Image and speech check before provider work. Video continuations check before polling their recorded operation and before publication. Workflows check before advancing, and artifact creation checks before publishing a storage locator. An expired Consumer credential therefore can stop execution even while the original IG session remains active. A later consent can authorize subsequent checks on the same session. It does not resume terminal work or create a new provider operation. A future worker renewal must retain the current job, operation ID, continuation fencing and ownership checks. `advance_workflow` currently holds a workflow row lock during its authorization check. Integrating renewal there requires a preflight outside that transaction and a fenced local recheck at the point of use.

## IS handoff for automatic Consumer renewal

The current IS client profile and issuance barrier authorize the code grant only. The global OAuth provider's grant metadata does not grant `refresh_token` to a registered Nexus Consumer. Provide an approved generic Consumer renewal profile and a staging registration read-back before IG can integrate. [IS Consumer provisioning](https://github.com/sociosight/is/blob/22c19db64311509d8a7c2627368890360bfc9238/src/lib/identity/administration.ts#L340) · [IS issuance integration](https://github.com/sociosight/is/blob/22c19db64311509d8a7c2627368890360bfc9238/src/lib/identity/consumer-integration.ts)

1. **Registration and request.** Define how Consumer deployments opt in to the standard `refresh_token` grant and how initial explicit consent authorizes bounded continuation. Document the form parameters, including how to supply the exact registered resource and the approved scopes. Use the pinned IS token endpoint, fresh ES256 `private_key_jwt` and a fresh DPoP proof with the original sender key. State which token-endpoint nonce challenges guarantee that the submitted credential was unconsumed. [RFC 9449](https://www.rfc-editor.org/rfc/rfc9449.html#section-5)
2. **Success schema.** Specify whether the initial opt-in code response supplies the first refresh token. A successful rotation must supply a new `refresh_token`, `access_token`, `token_type: DPoP` and `expires_in` bounded by 300 seconds. Define `scope` when present and how the authoritative absolute renewal deadline is conveyed. Supply signed access-token claim examples showing the exact issuer, single resource audience, approved scopes, client, verified public subject, session identifier, fresh token ID and unchanged `cnf.jkt`. Confirm how the IS session identifier stays bound across renewals. The ordinary OIDC login and the resource profile use separate credentials.
3. **Lifecycle.** Bind the refresh family to the live human IS session, client, application, environment, resource, consent, scopes and DPoP key. Specify idle and absolute expiry and revocation on IS logout, consent loss, client disablement, key retirement, and relevant credential generation changes. Confirm whether an authorized background worker may renew while the original human session and consent are current. Clarify how changes in membership, tenant entitlement, or operation grant are enforced on subsequent Nexus resource calls. IG will also fence its own session, local identity and canonical tenant mapping on claim and write-back.
4. **Rotation and recovery.** Document atomic single-use rotation, duplicate or replay handling, deterministic error/status semantics for permanent denial and retryable failure, and recovery after a lost response or client termination. If the outcome cannot be recovered, explicitly require new interactive consent. IG needs proof a credential was unconsumed or an approved recovery path before it can send that credential again. Include examples of revoked families, expired human sessions, disabled clients, wrong sender keys, nonce retries and consumed credentials. [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.14)
5. **Staging evidence.** Supply the approved contract revision, deployed IS commit, exact staging client profile and a sanitized end-to-end trace of code issuance, two rotations, concurrency and ambiguous-response recovery, resource denial and session revocation. Provide IS-side authorization and lifecycle test results. If workers require a different execution authorization profile, document that profile and its revocation and lifetime boundaries before IG wires it into continuations.

After approval, IG will acquire renewal authority durably per grant outside a network-spanning transaction, wait for the winning update within a bounded interval, and atomically install the validated rotated pair under the current grant revision and session bindings. A stale or interrupted owner cannot retry or write back without the approved recovery rule. The initial on-demand margin is approximately 30 seconds, subject to the IS contract. Each authorized action, including work started before renewal, still gets a fresh Nexus decision. Record safe renewal stages for required, started, already in progress, succeeded, denied, unavailable, uncertain, stale and interactive reauthorization. Current `nexus.authorization.result` events already distinguish `reauthorization_required`, `unavailable`, and `deny`.

### Preview release and acceptance

Create `feature/ig-nexus-0003-automatic-renewal` from the reviewed `origin/vercel-preview` commit. Review and test the changes there. On an authorized writable checkout, update `vercel-preview` with `git merge --ff-only origin/vercel-preview` followed by `git merge --ff-only feature/ig-nexus-0003-automatic-renewal`, then push `vercel-preview` without force. Verify the Vercel deployment targets Preview, carries that exact commit and is READY on `ig-rust.vercel.app`. For this preparation, keep the staging Consumer configuration, isolated Preview database and storage, and enforce mode.

The renewal acceptance run is gated on the IS handoff and IG implementation. After initial consent, inspect an existing provider and use the workspace for at least 15 minutes. Record two successful automatic renewals and uninterrupted capabilities, Jobs and Tenant Settings, draft preservation, one renewal for overlapping API calls, and revoked-access denial. Exercise a mocked or non-billable generation and a video continuation beyond one access lifetime with its original provider operation ID. Obtain operator approval for any paid generation. Record the results separately from the accepted IG-NEXUS#0002 reference.

## Validation evidence

The branch builds on `9131b51292cef3b09b9b70dd32b891a8bfe7996d` and retains the 0001B checkpoint `0870873c9cc36a5ad347be96f31a961f8b44fd17`. IS contract reference was `68944a57290f958e3985c425a9616876d45ec2ac`.

On `5480-deb13`, the 49 focused IG tests and full backend suite passed. The latter collected 666 tests with 613 passes and 53 skips. The frontend build and 80 non-browser tests passed. The 39 IS standalone tests passed, and IS's own validator, JOSE and DPoP libraries accepted the offline synthetic manifest and proof, verified the RFC 7638 thumbprint and rejected replay and a wrong binding. Public IS discovery confirmed S256, private-key client auth and ES256 DPoP. Both additive IG migrations ran in a disposable PostgreSQL 17 single-user rehearsal, which preserved existing fixture rows and rejected a repeated callback claim. Browser and full PostgreSQL integration were blocked by the managed socket policy. No dependency or extracted-package changes or paid generation calls were made.
