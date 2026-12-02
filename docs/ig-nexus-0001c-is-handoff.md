# IG-NEXUS#0001C Consumer registration handoff to IS

**Registration blocked.** IG implements the dedicated Consumer callback, signing, encrypted grant custody, and request and worker checks. Production remains in ordinary IG tenancy mode. The real client assertion JWKS, `kid`, and RFC 7638 thumbprint are pending approved persistent custody and key generation or verified reuse. Production registration also needs the canonical application and Prime records and an accepted non-Production pilot.

| Registration field | Value |
| --- | --- |
| IG application key and environment | `ig`, `production`. Vercel maps the exact Origin below to the IG Production project. |
| Existing human OIDC callback | `https://ig-rust.vercel.app/v2/auth/is/callback` |
| Dedicated Consumer callback | `https://ig-rust.vercel.app/v2/auth/nexus/callback`. This is the exact HTTPS route implemented in IG source. It is pending deployment and IS registration approval. |
| BFF Origin | `https://ig-rust.vercel.app` |
| Canonical IS issuer | `https://auth.castleworld.app/api/auth` |
| Exact resource | `https://auth.castleworld.app/api/nexus/v1` |
| Human scopes | `nexus:tenants:read`, `nexus:membership:self`, `nexus:entitlements:read`, `nexus:access:evaluate` |
| Operation | `ig:tenant.access` |
| Profile | Confidential web BFF, authorization code, S256 PKCE, `private_key_jwt` with ES256, ES256 DPoP with code binding, explicit consent, public subject, one resource, up to 300 seconds per resource token. |
| IG public JWKS, `kid`, thumbprint | Pending real key material. Tool output includes `jwks.keys` with `kty`, `crv`, `x`, `y`, `use`, `alg`, and `kid`, plus `rfc7638_sha256`. IS's validator and JOSE implementation accepted and matched the synthetic export. |

The existing human callback handles the ordinary OIDC code exchange and expects an ID token. **It cannot complete Consumer authorization.** The reviewed IS resource grant rejects `openid`, `profile`, `email`, and `offline_access`. Use the dedicated callback in [app/api/auth_nexus.py](../app/api/auth_nexus.py) and the existing `/v2/(.*)` backend rewrite in [vercel.json](../vercel.json). Preserve the existing client registration and ordinary login. [Vercel Production deployment](https://vercel.com/team-sociosightid/ig/CCQ2HmLFdh16YkzqDeLEFU5W5AmR) · [IS discovery](https://auth.castleworld.app/api/auth/.well-known/openid-configuration)

## IG key custody

Keep the client assertion private P-256 key in the IG backend secret manager. `IG_NEXUS_ASSERTION_PKCS8` is a server-only Vercel Secret or an equivalent protected process setting containing a PKCS#8 PEM. Scope it to the exact IG client environment and restrict access to the backend deployment and its credential operators. The backend derives a stable `ig-consumer-<RFC 7638 SHA-256 thumbprint>` and emits an ES256 client assertion for the exact token endpoint with the client ID as issuer and subject, a new JWT ID, and at most 60 seconds of validity. The private signing key has no database column.

Prepare a real key in an IG-approved persistent, private location with the existing preparation tool. Export only public material from an authorized process where the signing key is already injected. Compare its thumbprint with an independent JOSE calculation and with the disabled IS registration read-back. Keep the original IG key custody and backups under IG control. [RFC 7638](https://www.rfc-editor.org/rfc/rfc7638.html) · [Vercel Secret variables](https://vercel.com/docs/environment-variables/sensitive-environment-variables)

```bash
python -m app.ops.nexus_consumer_keys configured
```

IS may receive the approved tuple, the public `jwks` object, `kid`, thumbprint and custody confirmation. Keep private PEMs, private JWK parameters, encryption keys and passphrases, sender private keys, tokens, PKCE verifiers and session cookies inside IG custody. Proofs and assertions are sent only in their intended HTTPS protocol requests. Keep them out of handoff files and logs.

Coordinate assertion-key rotation with IS. If the approved workflow supports overlap, register both public keys and verify read-back before switching the IG signer. Remove the old key from IS after the assertion lifetime and the in-flight deployment window. The reviewed dedicated Production IS workflow currently exposes provision, enable and disable actions. Obtain a reviewed Production rotation procedure before rollout. If compromise is suspected, coordinate the audited IS deny-generation and disable action, retire the signing key, and restart authorization with the replacement credential. IG backend nonce and grant state remains independently encrypted using a dedicated Fernet keyring, `IG_NEXUS_SESSION_ENCRYPTION_KEYS`. Put the new encryption key first and retain the old one until all old short-lived flows and grants have expired or been purged. For emergency revocation, remove the old encryption key and require fresh authorization.

## Session binding and enforcement

1. After ordinary human login, start Consumer authorization through a same-origin browser form POST to `/v2/auth/nexus/authorize`. IG requires its active session, the exact approved Origin, an IS identity linked to that exact session, and the selected local tenant mapped to the configured canonical pilot UUID. Sessions from older deployments without verified identity provenance sign in again through the existing OIDC route.
2. IG creates one authorization transaction per session with a ten-minute ceiling, random state and a separate Secure, HttpOnly browser nonce, S256 PKCE, and a new ES256 DPoP sender key. State and the browser nonce are hashed. IG encrypts the PKCE verifier and DPoP key server-side. The separate browser nonce binds the callback browser. The resource-only IS profile has no OIDC ID-token nonce. IG also validates and answers issuer/resource DPoP nonce challenges.
3. IG consumes a matching transaction before redeeming a code. It verifies the signed IS access token, exact issuer and resource, client, public subject, scope set, expiry and `cnf.jkt`. It serializes grant installation with logout and later authorization attempts. The encrypted grant binds to the delegated environment, exact IG session, user, issuer/subject, local tenant and canonical tenant. Reauthorization replaces the grant and DPoP key. A refresh token is outside this profile. Logout purges pending and active state. Expiry makes it unusable immediately, and the scheduled cleanup removes expired rows.
4. Protected routes use Nexus self-membership and a current `ig:tenant.access` decision, verify the exact application entitlement through the decision, then apply IG-local owner and tenant checks. Each DPoP proof has a fresh ID, method, URI and access-token hash. The current resource nonce is retained encrypted per grant and reused within the IS nonce lifecycle. Decisions are checked for identity, caller, operation, membership version and freshness. Denied or unavailable remote authority fails closed. Local membership management and legacy service/editor delegation are disabled in Consumer mode. Existing Drive writes retain their additional local storage ownership controls.
5. IG persists the originating session ID and canonical tenant UUID on jobs and workflows. Queue payloads carry ordinary work IDs. Workers recheck permissions before provider execution and continuation polling, before storing and publishing results, and when advancing workflows. Work with a stored Consumer origin requires Consumer mode. A denied or expired grant can stop work in progress, so rehearse reauthorization during long jobs during the pilot. Drain pre-cutover jobs and retire old workers that lack these fences before an approved changeover.

## Release prerequisites

- Apply Alembic revision `1a0020000020` on an isolated non-Production PostgreSQL instance and verify old login, previously stored ownership and concurrent grant/logout behavior before rolling out the source.
- Approve an isolated non-Production IS client, IG origin, callback, issuer, keys, canonical tenant and pilot users. Set `NEXUS_TENANCY_MODE=consumer` only on the pilot instance together with the `IG_NEXUS_*` profile and secret settings documented in [.env.example](../.env.example). Prove the real authorize/consent/redeem paths, resource DPoP nonce and replay behavior, and the job/video, artifact, and OIDC boundaries. Confirm the platform does not retain Consumer query credentials in access telemetry.
- Have IS confirm the immutable application UUID, actual Prime tenant UUID, verified owner/admin, active membership and explicit IG entitlement. The recovered `old-prime` record is a synthetic test fixture. Reconcile the verified local Prime tenant and hostname, then set its unique `Tenant.nexus_tenant_id` in the separately approved mapping. Preserve local `tenant_id` and ownership references.
- Obtain the real public-registration material, owner approval of the exact Consumer callback and Origin, and the IS Production journal and lifecycle approval. Production provisioning, secret installation, migration, deployment and activation remain separate release actions.

## Review and test evidence

The IG branch starts at `0870873c9cc36a5ad347be96f31a961f8b44fd17` and retains the earlier Nexus adapter. The IS contract reviewed is `68944a57290f958e3985c425a9616876d45ec2ac` on `feature/is-consumer-prod-0001a`. Vercel metadata showed zero hidden Production variables and no Consumer configuration entries when inspected.

- On Debian `5480-deb13`, 45 focused tests passed. They exercise fixture OAuth, the existing human callback in both modes, PKCE and nonce, ES256 assertion and DPoP binding, replay, wrong subject and tenant, logout and reauthorization, encryption rotation, fail-closed outage, asynchronous authorization, and artifact publication after denial.
- IS's 39 standalone credential and approval tests passed. The IS JOSE and Better Auth libraries accepted IG's synthetic public export and DPoP proof, independently matched the thumbprint, and rejected replay and an incorrect sender binding.
- The PostgreSQL 17 single-user migration rehearsal preserved existing fixture rows and confirmed flow/grant foreign-key cleanup. Browser and PostgreSQL integration suites were blocked by managed socket permissions. The frontend build and 79 non-browser tests passed.
