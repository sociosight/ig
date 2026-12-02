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


## Validation evidence

The branch builds on `9131b51292cef3b09b9b70dd32b891a8bfe7996d` and retains the 0001B checkpoint `0870873c9cc36a5ad347be96f31a961f8b44fd17`. IS contract reference was `68944a57290f958e3985c425a9616876d45ec2ac`.

On `5480-deb13`, the 49 focused IG tests and full backend suite passed. The latter collected 666 tests with 613 passes and 53 skips. The frontend build and 80 non-browser tests passed. The 39 IS standalone tests passed, and IS's own validator, JOSE and DPoP libraries accepted the offline synthetic manifest and proof, verified the RFC 7638 thumbprint and rejected replay and a wrong binding. Public IS discovery confirmed S256, private-key client auth and ES256 DPoP. Both additive IG migrations ran in a disposable PostgreSQL 17 single-user rehearsal, which preserved existing fixture rows and rejected a repeated callback claim. Browser and full PostgreSQL integration were blocked by the managed socket policy. No dependency or extracted-package changes or paid generation calls were made.
