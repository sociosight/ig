# IG-NEXUS#0001 tenant authority preparation

IG baseline: `sociosight/ig main` at `3f8e65a9c37fb0f29a6799110681992c0b4fb69d`.
The existing OIDC owner acceptance establishes identity login. This increment
adds an independently tested adapter for the Nexus human Consumer v1 choice
profile. The deployed IG authorization path continues to use the legacy
governance mode until the prerequisites and entry-point coverage below pass.
No migration, provider registration, production activation, fixture write, or
historical IG user-ID restoration is part of this change.

## Dependency audit

| Surface and code | Current behavior | Target classification |
| --- | --- | --- |
| `scripts/bootstrap-tenant.py`, `app/tenancy/bootstrap.py` | Creates the local tenant and domains and can promote a first admin. No public tenant deletion endpoint was found. | Nexus owns creation, lifecycle and tenant roles. Retire local creation and admin promotion as sources of access after cutover. Keep a controlled projection provisioning path. |
| `app/tenancy/membership.py`, `governance.py`, `invitations.py`, tenant member/invitation APIs | Local membership decides admission and admin role. Invites and legacy registration can write membership. | Replace with canonical membership, lifecycle and entitlement. Retire local writes after live acceptance. Keep tables during rollback window. |
| `app/api/auth_is.py`, `app/auth/{is_oidc,session,dependencies}.py`, `UserIdentity` | OIDC maps exact issuer and subject, then legacy admission can JIT-enroll in the hostname tenant. The IG session stores an IG user, with no selected tenant, verified identity lineage, or Consumer grant attached to the session. Identity linking is an existing separate action. | IG owns authentication sessions and local identity mapping. Bind the verified OIDC identity and compatible Consumer credential to the exact session. Retire local JIT membership and deprecate legacy password/Google as tenant admission paths. |
| `app/tenancy/{dependencies,service,context}.py`, `TenantDomain` | Browser context is selected by normalized Host and active local domain mapping. An unmapped host is rejected. There is no browser tenant picker, automatic membership-based switch, or default-tenant admission. The provider CLI can infer a target only when exactly one local row exists. | Host lookup is routing. Require effective Nexus authorization for the explicitly associated canonical tenant. No authority from host, email, singleton tenant, or local role. |
| `Tenant.nexus_tenant_id`, `app/tenancy/reconciliation.py`, `scripts/audit-tenancy.py` | Nullable unique canonical mapping and read-only readiness tooling already exist. | Verified local projection. Preserve local `tenant_id` and map explicitly to the Nexus UUID. |
| `Job`, `Execution`, `ImageRequest`, `Artifact`, `Workflow`, storage and editor records | Local tenant foreign keys and user/owner checks underpin generation, references, artifact reads, workflows, and storage. | Retain foreign keys and IG resource checks. Check Nexus before invoking them, and again at consequential execution boundaries. |
| `TenantSettings`, `TenantProviderConfig`, `TenantAuthProvider`, retention and storage policies | Tenant-local settings govern credential use, models, Drive and retention. Local registration and legacy auth toggles affect admission today. | Retain operational settings, quotas and encrypted credentials. Retire admission-related toggles when their legacy paths close. No Nexus entitlement is inferred from configuration or quotas. |
| `app/auth/service_access.py`, `app/editor.py`, `app/storage_integrations/connections.py` | Service/editor principals can short-circuit browser tenant context. Drive connection logic also consults local membership. | These paths need explicit boundary review before enforcement. IG resource/session logic stays local. No Sandcastle delegation implementation in this increment. |

The schema also ties tenant IDs to invitations, settings, provider configuration,
domains and service-access records. The projection transition does not rewrite
foreign keys or transfer artifact ownership. Existing maintenance and recovery
actors require a separately reviewed operation policy. A missing human decision
cannot be substituted with an internal worker identity.

## Adapter contract

`NexusTenantAuthority.authorize` accepts an IG session cookie token and a local
tenant selected by trusted IG routing. It resolves the active IG session and exact
issuer/subject through a server-owned `SessionEvidenceStore`. The evidence store
has no deployment implementation in this increment. Its contract requires a
verified OIDC session binding and a currently usable human Consumer credential
with a vetted sender-proof implementation. A legacy session or a local identity
row on its own is insufficient.

The adapter resolves the explicit mapping, obtains effective self membership
from `GET /api/nexus/v1/tenants/{tenantId}/membership`, then calls
`POST /api/nexus/v1/access-decisions`. The live decision must match issuer,
subject, application, environment, client, tenant, operation and membership
version. The version ties the separately returned role to the current decision.
The transport pins the HTTPS origin and resource path, uses DPoP with a single
nonce retry, rejects redirects, and bounds response size and time. Each check
gets a new decision and fails closed on denial, mismatch, expiry or outage.
Nexus authorization expires within five seconds and is capped by the IG session
and Consumer evidence. IG keeps resource-level checks independent.

`authorize_session` is the corresponding trusted execution entry point. Workers
must get the origin session ID from an immutable IG job record and independently
check resource ownership and the required operation. Do not put bearer values,
DPoP keys or cookies into job payloads. The API and queue workers are not wired to
this adapter yet. In particular, the domain admission receipt profile, browser
selection, durable credential storage, callback integration and queue enforcement
are deferred. The existing `NEXUS_TENANCY_MODE` continues to reject any mode other
than `legacy`.

## IS readiness and canonical Prime mapping

The connected GitHub provider resolved IS `master` to
`6dafe41dddb7c23acc18dd7fca4380966b35c67c`. The local IS source also has
`f7e774af938ed025d7cc74af52e564dd6841e2d5`, a production Consumer readiness
checkpoint. The latter describes a different production alias and a design-only
production provisioning workflow. The current Consumer administration POST in
that source is development-only, even if its gate is configured. It provides no
evidence that the requested Castleworld issuer is running that workflow.

Read-only probes from this environment could not resolve
`auth.castleworld.app`. The external reader could not retrieve those endpoints
either. The deployed route status and effective admission or domain feature
gates are unverified. No application UUID, Prime tenant UUID, active test
membership, entitlement, or Consumer client was verified. Values in the
contract tests are synthetic. No Nexus database tables were accessed.

For the choice profile, the IS owner must provide an approved active IG
application UUID, canonical Prime UUID, active owner/admin/member test
identities, IG entitlement, and the dedicated human Consumer registration.
Verify the deployed issuer, exact resource URI, callback, environment, client
ID, allowed operations, trusted BFF Origin and scope ceiling
(`nexus:membership:self` and `nexus:access:evaluate`, optionally
`nexus:tenants:read` for an explicit future selector). Supported issuance requires
the approved private-key client, PKCE and DPoP. Consumer dependencies include
`IDENTITY_NEXUS_CREDENTIALS_ENABLED`, `NEXUS_MEMBERSHIPS_ENABLED`,
`NEXUS_CONSUMER_API_ENABLED`, the canonical resource/environment settings and
`NEXUS_CONSUMER_TRUSTED_ORIGINS`. Verify the actual deployment, schema, grants,
operator provisioning and client binding before switching IG traffic.

The choice profile does not require IS-ADMISSION-2 or IS-DOMAIN#0001. A domain
client needs independently approved admission and domain state, the exact
verified callback-origin binding, `IS_ADMISSION_ENABLED`,
`IS_ADMISSION_CLIENT_IDS`, and `IS_DOMAIN_ADMISSION_ENABLED`.
`NEXUS_DOMAIN_BINDINGS_ENABLED` gates binding management. Its continued access
route is `POST /api/nexus/v1/domain-access-decisions`, which requires the signed
admission receipt and original sender-bound credential. The choice adapter
cannot authorize a domain client. Domain acceptance and role reconciliation
need a separate implementation and live verification.

Reconcile the Prime local-to-canonical mapping with the owners before writing
it. Keep existing local IDs if the resources belong to the approved canonical
tenant. Re-create explicitly approved disposable fixtures when no valid identity
exists. Reject incomplete, mismatched, duplicate or stale mappings and avoid
defaulting to Prime. Do not import historical local test memberships into
production. Nexus owns Prime lifecycle and ownership. IG retains operational
settings on the mapped local row.

## Cutover and rollback

1. Have IS verify the real production issuer and activate the approved pilot
   Consumer profile. Get a live allow for Prime and denials for a nonmember,
   another tenant, revocation, disabled entitlement, suspension and expiry.
2. Implement session-bound credential issuance, protected storage, rotation and
   revocation, then wire every browser, artifact, Drive and asynchronous boundary
   that currently reads legacy membership. Establish an auditable origin-session
   pointer for queued operations and validate again before consequential provider
   calls and output publication. Recheck local owner and tenant on each resource.
3. Verify identity continuity for new OIDC users and prove the new mode rejects
   legacy sessions, stale projections, outages and unmatched routes. Quarantine
   any service/editor path without a verified policy. Require signed-off live
   acceptance before enabling enforcement or removing legacy writes.
4. Roll back by freezing affected tenant operations and stopping consequential
   worker actions. Retain canonical mappings, revocation state, audit history,
   local foreign keys and tables. Restore compatible code without using old local
   membership to authorize a user already cut over to Nexus.

IG-NEXUS#0002 remains blocked on live IS registration and authority evidence,
the session/credential integration, boundary wiring, and an approved Prime
mapping. This checkpoint alone does not establish production readiness.
