# IG-NEXUS#0001B Consumer registration handoff to IS

**Readiness: BLOCKED for registration.** The IG owner still needs to approve the Production Consumer tuple and confirm durable private-key custody. The current IG deployment supports ordinary IS login. The recovered IG-NEXUS#0001 adapter supports the choice-profile access-decision contract through injected session evidence and remains unwired to the OAuth callback and application routes.

## Registration record

| Field | Value and status |
| --- | --- |
| Nexus application key | `ig`. IS must resolve and confirm its canonical application UUID. |
| Environment | `production` is the verified IG deployment target and proposed IS registration value. Dedicated Consumer approval is pending. |
| Exact callback | `https://ig-rust.vercel.app/v2/auth/is/callback` is the existing Production IG OIDC callback. Approval and implementation for the dedicated Consumer at this URI are pending. |
| Exact BFF Origin | `https://ig-rust.vercel.app` is the verified Production HTTPS Origin. Approval as the IS Consumer trusted Origin is pending. |
| Canonical IS issuer | `https://auth.castleworld.app/api/auth`, verified in live discovery. |
| Canonical Nexus resource | `https://auth.castleworld.app/api/nexus/v1`, per IS-NEXUS#0001A. Use the exact value in authorization and redemption. |
| Approved workflow scope ceiling | `nexus:tenants:read`, `nexus:membership:self`, `nexus:entitlements:read`, `nexus:access:evaluate`. The recovered adapter itself calls only self-membership and access evaluation. |
| Operation | Exactly `ig:tenant.access`. IS provisions this single operation. IG contract tests send that exact value and deny the earlier synthetic `ig.job.read` and `ig.job.execute` operations under this profile. |
| Public JWKS, `kid` and RFC 7638 SHA-256 thumbprint | Pending real key custody and generation or verified reuse. Synthetic keys passed validation and are excluded from registration. |
| OAuth profile | Dedicated confidential human BFF web client with Authorization Code, PKCE S256, `private_key_jwt`, DPoP, explicit consent, one exact resource and a 300-second resource access token ceiling. |

Vercel maps `ig-rust.vercel.app` on project `prj_BASHWIjm1uv1QjdqpgE8bywEK7Vs` to READY Production deployment `dpl_CCQ2HmLFdh16YkzqDeLEFU5W5AmR`, `sociosight/ig main` at `3f8e65a9c37fb0f29a6799110681992c0b4fb69d`. The saved Production `IS_OIDC_REDIRECT_URI` and the live `/v2/auth/is/login` HTTP 302 both supply the exact callback. That redirect targets `auth.castleworld.app` and requests `openid profile email` with PKCE S256. The FastAPI router in [app/api/auth_is.py](../app/api/auth_is.py) is mounted under `/v2` in [app/main.py](../app/main.py), and [vercel.json](../vercel.json) forwards `/v2/(.*)` to that backend. Preserve the existing login registration and behavior. [Vercel Production deployment](https://vercel.com/team-sociosightid/ig/CCQ2HmLFdh16YkzqDeLEFU5W5AmR)

Live IS discovery returned the exact canonical issuer and token endpoint `https://auth.castleworld.app/api/auth/oauth2/token`. It advertised S256, `private_key_jwt`, and ES256 for client assertions and DPoP. The published IS JWKS returned a public key used by IS. IG's client assertion JWKS is a separate registration input. [IS discovery](https://auth.castleworld.app/api/auth/.well-known/openid-configuration) [IS issuer JWKS](https://auth.castleworld.app/api/auth/jwks)

IS source reviewed on `feature/is-consumer-prod-0001a` at `85ae3af`, including its local release runbook `docs/IS-NEXUS-0001A-IG-CONSUMER-RELEASE.md`, `src/lib/identity/ig-consumer-approval.ts`, `src/lib/identity/administration.ts` and the prepared IG protocol tests. The pinned release workflow accepts inline `{"keys":[...]}` with one or two public ES256 P-256 JWKs. Each JWK has exactly `kty`, `crv`, `x`, `y`, `alg`, `use`, and `kid`. Record the `kid` and RFC 7638 thumbprint from the actual public key after custody is established. IS must read those values back from the disabled native registration. [RFC 7638](https://www.rfc-editor.org/rfc/rfc7638.html)

## IG custody and key lifecycle

- **Client assertion key.** Long-lived per IG client and environment. IG sends short-lived, single-use ES256 assertions to the discovered IS token endpoint. `iss` and `sub` equal the Consumer client ID, `aud` is the exact token endpoint, and fresh `jti`, `iat` and `exp` accompany the registered `kid`. The existing IG OIDC flow already implements state, nonce and PKCE S256, but its exchange uses HTTP Basic client authentication and ordinary `openid profile email` scopes. It has no Consumer assertion signer, resource request or Consumer grant handling.
- **DPoP sender key.** Separate P-256 key per authorization grant, retained server-side for that grant and any bound credentials. Send its thumbprint as `dpop_jkt` on authorization, use the same key at redemption and for the token's lifetime, and present fresh proofs bound to `htm`, `htu`, `iat`, `jti`, and the server nonce when required. Resource proofs also carry `ath`, the access token hash. Rotating the assertion key leaves the DPoP binding intact. Replacing a DPoP key requires fresh authorization and a new bound token. The recovered [NexusHTTP](../app/tenancy/nexus.py) sends `Authorization: DPoP`, asks for a fresh proof on a single nonce retry, pins the resource and supplies the exact configured Origin for the POST. It has neither a DPoP key manager nor a concrete protected `SessionEvidenceStore` for cross-instance callback and session persistence.
- **Session linkage.** [`NexusTenantAuthority`](../app/tenancy/nexus.py) resolves an active IG session, checks exact issuer and subject through the trusted store contract, and sends `POST /api/nexus/v1/access-decisions` with `tenantId`, `applicationId` and `operation`. It checks effective membership, caller, actor, versions and the five-second deadline and fails closed on unavailable, denied, stale or mismatched evidence. The application still needs a server-side store that binds the verified OAuth credential, DPoP key and identity to the exact IG session, with expiry, revocation and resource-boundary enforcement. IS’s tested Consumer scope tuple does not itself establish an IG login. Use the independently verified ordinary OIDC identity and require the Consumer credential to match that identity and session, or obtain explicit approval and tests for a combined flow.
- **Smallest custody change.** Confirm an IG-owned durable private directory or secret manager for the retained key and separately protected passphrase. Then make a backend-only Vercel Secret scoped to that client’s environment available to the future IG signer. A dedicated setting such as `IG_NEXUS_CLIENT_ASSERTION_KEY` can hold PKCS#8 key material, with `kid` derived from the public key. Current tenant provider credentials use `app/security/secrets.py` and tenant database rows. They have a different owner and lifecycle from this app-level key. Native managed access has no approved writable persistent key path outside Git, and Production Vercel Secret changes require a separate release action. [Vercel Secret environment variables](https://vercel.com/docs/environment-variables/sensitive-environment-variables)
- **Rotation and revocation.** Review the Production IG-specific rotation path with IS first. The current dedicated endpoint supports `resource`, `provision`, `enable` and `disable`. The generic key maintenance path is Development-scoped and its rotation disables the native client. Agree on publication and read-back of both public keys if the approved workflow supports overlap, cut over IG's signer, and retire the old key after the maximum assertion lifetime and deployment propagation. Plan for a disabled window where the IS workflow requires it. On suspected compromise use the independently approved client deny-generation and disable action, invalidate affected grants as appropriate, replace the key and require fresh authorization before recovery. Clear the session-bound token and sender key on logout, expiry or revocation.

Once the custody location is approved, generate or inspect from the IG host terminal. Use a persistent, user-owned `0700` directory outside Git and keep the passphrase in IG's approved secret store. The helper writes an encrypted `0600` PKCS#8 file, refuses overwrites, and prints only the validated public JWKS and thumbprint.

```bash
python -m app.ops.nexus_consumer_keys generate "$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem"
python -m app.ops.nexus_consumer_keys inspect "$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem"
```

**Registration material IS may receive** includes the approved tuple, public `jwks` object, `kid`, thumbprint and a custody confirmation. **IG-only credentials** include private JWK fields such as `d`, the private PEM, its passphrase, the DPoP private key, session cookies, token values and PKCE verifier. Assertions and DPoP proof JWTs belong only in their live protocol requests. Keep all of these values out of the registration handoff, operator messages, tickets, Git and diagnostic logs.

## Prime reconciliation

The recovered [authority tests](../tests/test_nexus_authority.py) contain local `old-prime`, slug `prime`, and a synthetic canonical UUID. No verified live IG Prime local ID or Nexus Prime UUID was found in the reviewed source. Once IS confirms the actual Prime tenant key and UUID, an active platform-managed tenant, a verified active owner/admin and the explicit IG entitlement, the IG owner should independently inventory the matching local Prime row and hostname domains. Check for a unique match, existing conflicting mappings, and ownership of associated jobs, executions, image requests, artifacts, workflows, Drive/editor state and settings. After both owners approve, set only the verified local row’s nullable unique `Tenant.nexus_tenant_id` through the reviewed reconciliation. Keep local `tenant_id` and its foreign keys as the resource ownership references. No Prime mapping or ownership migration is part of this handoff.

## Required acceptance before release

1. Verify canonical HTTPS discovery and JWKS. Check exact redirect, explicit consent, state, PKCE S256 and authorization-code replay rejection. Check disabled client denial and preserve ordinary IG OIDC login. Check exact issuer, client, application, environment, resource and scopes.
2. Verify ES256 with the registered public JWK. Reject a wrong key, unknown/retired `kid`, token endpoint audience mismatch, replay and expired assertions. Verify read-back of the registration thumbprint and run the approved rotation and client-revocation drill.
3. Verify `dpop_jkt` binding through code redemption and resource `cnf.jkt`/`ath`. Reject missing, wrong-key, expired, replayed, wrong-method, wrong-URL and wrong-token proofs. Exercise nonce retry, an untrusted Origin and mismatch with the active IG session.
4. Exercise Prime member allowance for `ig:tenant.access`, a nonmember and another tenant, expiry, revoked membership or client generation, disabled entitlement, suspended tenant and dependency outage. Require the signed-off application UUID, canonical Prime UUID, pilot identities and approved non-Production environment for this acceptance.

The local operator handoff is incomplete until the callback and environment are signed off for the dedicated Consumer, the real public JWKS and thumbprint exist, IS resolves the application and Prime records, and the release teams complete Consumer session integration and acceptance. IS must separately reconcile the Production administration journal and its environment schema proposal before any approved provisioning. This task ends before Production provisioning or activation.

## Native runner evidence

Validation ran on `5480-deb13` with synthetic credentials and databases, Python 3.13.5, Node 24.22.0 and PostgreSQL 17.11. The original IG-NEXUS#0001 commit `07695c05ea7a8766089f798b9048952a41b6f28a` is the parent of this work. GitHub lookup of that parent returned HTTP 422 before publication.

| Check | Result |
| --- | --- |
| IG key, authority, OIDC callback and tenant-focused tests | 33 passed. Includes wrong key/audience, rotation overlap/removal and callback state, S256 and issuer/subject session regression. |
| IG backend discovery suite | 650 collected, 597 passed, 53 skipped. An external runner shim bounded the event-loop poll interval for the managed sandbox. |
| IG frontend | 79 non-browser tests passed. Production build passed. Browser suites require loopback listeners, which the managed sandbox rejects with `EPERM`. |
| IS public key interoperability | IS's `publicKeys` accepted a synthetic IG export. IS's JOSE library independently computed the same RFC 7638 thumbprint. |
| IS standalone credential and IG approval contracts | 39 passed, including DPoP key, token hash, method, URL, nonce and replay tests. |
| IS provider compatibility and Consumer lifecycle/administration suites | Blocked at PostgreSQL startup. The managed sandbox denied the disposable Unix socket bind with `Operation not permitted`. Run `npm run test:identity:compat` and `npm run test:identity:administration` in a native host shell with `IS_MEMBERSHIP_PG_BIN=/usr/lib/postgresql/17/bin`. |
