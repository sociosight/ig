# Unified tenancy: Phase 1

Historical `Tenant.tenant_id` values and all resource foreign keys remain intact.
`nexus_tenant_id` is an optional unique indexed mapping. Apply the new Alembic
migration through the normal release process; this change does not populate it.
A missing mapping stays missing: lookup helpers never infer canonical identity
from a local ID. Mapping lookups do not authorize access or replace hostname routing.

Legacy remains the default. The [Consumer integration release](nexus-consumer-integration-release.md)
documents shadow comparison, enforced authorization, and the production prerequisites.
Local hostname routing and resource ownership checks still apply in all modes.

Run the read-only report from the repository root, with the intended database
configured and the migration applied:

```sh
docker compose -f compose.yaml -f compose.dev.yaml exec -T ig \
  python scripts/audit-tenancy.py --is-issuer https://verified-is-issuer.example
```

The report includes mapping readiness, UUID validity, missing domains, orphaned
tenant references in all registered tenant-scoped models, duplicate identity-key
counts, and users needing identity review. It emits IDs, never credential fields
or external identity subjects. Use a database account with SELECT-only privileges
for operational audits. The script issues SELECTs and rolls back its transaction.
An active membership is only a candidate for identity review, not proof that the
user has authenticated through IS. No identity is inferred from email.

Local constraints establish mapping uniqueness; correctness against Nexus and
complete membership/entitlement reconciliation still require authoritative Nexus
data. There is no automatic correction or live identifier rewrite.

The mapped human profile uses Nexus self-membership and access decisions. Shadow
keeps legacy permission and role behavior. Enforce fails closed on unavailable or
denied Nexus authority and blocks legacy service/editor paths until an approved
delegation contract is available. Preserve local memberships for rollback.
