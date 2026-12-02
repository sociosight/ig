# IG-NEXUS#0001D Production Consumer provisioning

Production registration is pending an approved IG signing key and authoritative IS registry inputs. The [public registration record](nexus-consumer-production-registration.json) has the verified tuple and leaves the application UUID, Prime UUID, JWKS, `kid`, and thumbprint empty. IS can review the record now. Complete the pending fields before requesting disabled provisioning.

## Verified source and Production target

| Item | Evidence |
| --- | --- |
| Reviewed implementation | Local `feature/ig-nexus-consumer-integration` at `c53caf527eb0bf0942bb24c0482bd55a0cbe7f54` |
| Remote feature branch | GitHub returned 404 for the exact feature ref and 422 for the expected commit. Native Git could not resolve `github.com` in the managed session. |
| Vercel ownership | Sociosight team `team-sociosightid`, project `ig` with ID `prj_BASHWIjm1uv1QjdqpgE8bywEK7Vs` |
| Active Production | `ig-rust.vercel.app` resolves to the READY Production deployment `dpl_CCQ2HmLFdh16YkzqDeLEFU5W5AmR`, from `sociosight/ig main` at `3f8e65a9c37fb0f29a6799110681992c0b4fb69d` |
| Governance | `legacy`. The deployed source defaults to `legacy` and its Vercel configuration has no `NEXUS_TENANCY_MODE` override. |

Use a normal terminal with authorized Git access to publish the verified feature branch once any automatic Preview for this branch is isolated or suppressed. The local branch already contains the reviewed commit. [Production deployment](https://vercel.com/team-sociosightid/ig/CCQ2HmLFdh16YkzqDeLEFU5W5AmR)

```bash
(
  set -euo pipefail
  cd /home/user/src/ig
  git switch feature/ig-nexus-consumer-integration
  test "$(git rev-parse HEAD)" = c53caf527eb0bf0942bb24c0482bd55a0cbe7f54
  git push -u origin feature/ig-nexus-consumer-integration
  git ls-remote --exit-code origin refs/heads/feature/ig-nexus-consumer-integration
)
```

## Public handoff for IS

Register application key `ig` in `production` with issuer `https://auth.castleworld.app/api/auth`, resource `https://auth.castleworld.app/api/nexus/v1`, Origin `https://ig-rust.vercel.app`, and exact callback `https://ig-rust.vercel.app/v2/auth/is/callback`. Authorize only operation `ig:tenant.access` with scopes `nexus:tenants:read`, `nexus:membership:self`, `nexus:entitlements:read`, and `nexus:access:evaluate`.

Use a dedicated confidential web client with Authorization Code, PKCE S256, ES256 `private_key_jwt`, a public subject, explicit consent, and a DPoP-bound resource token with a 300-second maximum lifetime. IG binds the code with `dpop_jkt` and uses a separate P-256 DPoP key for each grant, retaining it for redemption and the corresponding resource requests. Resource proofs bind method, URI and access-token hash, use fresh JWT IDs, and answer IS nonce challenges. Live discovery confirmed the canonical issuer, PKCE S256, private-key JWT client authentication, and ES256 DPoP support. [IS discovery](https://auth.castleworld.app/api/auth/.well-known/openid-configuration)

1. Independently verify the active canonical IG application UUID, canonical Prime tenant UUID, intended owner's exact issuer and public subject, active owner membership, and explicit IG entitlement. Return the approved identifiers and evidence through the agreed operator channel.
2. Receive the real public-only ES256/P-256 JWKS, stable `kid`, and RFC 7638 SHA-256 thumbprint after IG custody is established. Preserve the exact registered tuple. The values in the sample/test artifacts are synthetic.
3. Reconcile the IS Production administration journal and Consumer prerequisites under IS-NEXUS#0001A. Use a separately approved `resource` action if the canonical resource is missing. Use the reviewed [provision approval builder](nexus-consumer-integration-release.md#exact-is-operator-actions) and `POST /api/nexus/registry/applications/oauth/consumer/ig` with an approved authenticated operator and distinct request UUID. The native registration must start disabled.
4. Read back the client ID, disabled state and issuance denial, exact application/environment/origin/callback/resource, public key IDs and thumbprint, protocol requirements, scope and operation grants, and audit receipt. Return the client ID to IG. Obtain separate approval before any enable action.

## IG signing-key custody

Vercel's Production inventory contains no Consumer signing or grant-encryption secret, and the managed workspace has no approved persistent key directory or injected key. No Production signing key and no Production public export were generated here. An operator with an existing approved key should inspect it and compare its public fingerprint before considering generation. Keep the key and its passphrase exclusively in IG custody.

On the authorized native terminal, set `IG_APPROVED_PRIVATE_KEY_DIR` to the approved persistent user-owned directory outside Git. In the linked Sociosight IG checkout, reuse the existing generator. The passphrase prompt is interactive. Only public output is written to the JSON file.

```bash
(
  set +x
  set -euo pipefail
  umask 077
  : "${IG_APPROVED_PRIVATE_KEY_DIR:?Set to the approved persistent IG key directory outside Git}"
  install -d -m 700 "$IG_APPROVED_PRIVATE_KEY_DIR"
  ig_assertion_key="$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem"
  ig_public_export="$(mktemp "$IG_APPROVED_PRIVATE_KEY_DIR/public-registration.XXXXXX")"
  if [[ -e "$ig_assertion_key" || -L "$ig_assertion_key" ]]; then
    .venv/bin/python -m app.ops.nexus_consumer_keys inspect "$ig_assertion_key" > "$ig_public_export"
  else
    .venv/bin/python -m app.ops.nexus_consumer_keys generate "$ig_assertion_key" > "$ig_public_export"
  fi
  mv -T -- "$ig_public_export" "$IG_APPROVED_PRIVATE_KEY_DIR/public-registration.json"
)
```

Run the independent JOSE verification in the [existing custody runbook](nexus-consumer-integration-release.md#ig-configuration-and-key-custody) on this public file. It verifies the public field set and compares the P-256 JWK thumbprint with the export and `kid`. Copy only `jwks`, the public key's `kid`, and `rfc7638_sha256` into the pending public registration record. Use IS's verified UUID for `applicationId`. The IS approval builder emits the strict endpoint payload after those inputs are available. [RFC 7638](https://www.rfc-editor.org/rfc/rfc7638.html)

After authorizing Production secret installation, verify the link is Sociosight's `ig` project and check `vercel env ls production` for existing settings. Add each secret only when its slot is absent. The private key is decrypted directly into the Vercel CLI over stdin. The second pipeline produces a separate Fernet keyring for per-grant credentials. No decrypted key file is needed. [Vercel Secret variables](https://vercel.com/docs/environment-variables/sensitive-environment-variables)

```bash
(
  set +x
  set -euo pipefail
  openssl pkey -in "$IG_APPROVED_PRIVATE_KEY_DIR/client-assertion.pem" \
    | vercel env add IG_NEXUS_ASSERTION_PKCS8 production --type secret --scope team-sociosightid
  .venv/bin/python -c 'from cryptography.fernet import Fernet; import sys; sys.stdout.buffer.write(Fernet.generate_key())' \
    | vercel env add IG_NEXUS_SESSION_ENCRYPTION_KEYS production --type secret --scope team-sociosightid
)
```

If the signer is already injected into an approved backend runtime, use `.venv/bin/python -m app.ops.nexus_consumer_keys configured` in that runtime to export only public material. Retain the matching private key and arrange separately approved rotation for any existing key that actually needs replacing.

## IG Production environment reconciliation

This inventory uses Vercel metadata with decryption disabled. The existing OIDC and database settings are outside Consumer provisioning.

| Name | Purpose | Type | Production status | Operator action |
| --- | --- | --- | --- | --- |
| `IG_NEXUS_ISSUER` | Canonical issuer `https://auth.castleworld.app/api/auth` | Config | Absent | Set to the verified issuer. |
| `IG_NEXUS_BFF_ORIGIN` | Exact Origin `https://ig-rust.vercel.app` | Config | Absent | Set to the verified Origin. |
| `IG_NEXUS_ENVIRONMENT` | IS registry environment `production` | Config | Absent | Set for the Production client. |
| `IG_NEXUS_APPLICATION_ID` | Canonical IG application UUID | Config | Absent | Set after IS verification. |
| `IG_NEXUS_CLIENT_ID` | Dedicated OAuth Consumer client ID | Config | Absent | Set after disabled provisioning and read-back. |
| `IG_NEXUS_CANONICAL_TENANT_ID` | Approved Prime tenant UUID | Config | Absent | Set after IS verification and local mapping review. |
| `IG_NEXUS_ASSERTION_PKCS8` | P-256 private assertion signer | Secret | Absent | Install Production-only from approved custody. |
| `IG_NEXUS_SESSION_ENCRYPTION_KEYS` | Fernet grant, pending flow and nonce encryption | Secret | Absent | Install an independently generated Production-only value. |
| `NEXUS_TENANCY_MODE` | Selects the application authority | Config | No override, effective `legacy` | Keep `legacy`. An explicit `legacy` setting is optional. |
| `IS_OIDC_DISCOVERY_URL` | Existing human OIDC discovery | Config | Present | Preserve. |
| `IS_OIDC_CLIENT_ID` | Existing human OIDC client | Config | Present | Preserve. |
| `IS_OIDC_CLIENT_SECRET` | Existing human OIDC client authentication | Secret | Present | Preserve. |
| `IS_OIDC_REDIRECT_URI` | Shared browser callback for the existing OIDC client | Config | Present | Preserve the existing URI. |
| `IS_OIDC_POST_LOGIN_REDIRECT` | Ordinary login completion location | Config | Present | Preserve. |
| `DATABASE_URL` | IG runtime PostgreSQL | Secret | Present | Preserve Production. Verify Preview isolation independently. |
| `DATABASE_URL_UNPOOLED` | Direct PostgreSQL connection for the migration operator | Secret | Present | Verify the exact Production target before any later migration. |

The code derives the Nexus resource from the issuer's HTTPS Origin and the callback from the BFF Origin. There is no extra Consumer callback or resource environment variable. For the six non-secret Consumer entries, use `vercel env add VARIABLE production --type config --scope team-sociosightid` and enter the corresponding verified value from the table. Keep the separate ordinary OIDC client secret intact.

## Isolated Preview acceptance

Current Vercel metadata lists the same database setting entries against both Preview and Production. Confirm a dedicated Preview database and queue configuration before publishing a branch that could trigger Preview access. Use a fixed approved HTTPS staging Origin on a protected branch-specific Preview or isolated staging project. Register a separate IS client in the matching non-production IS environment. Its exact callback is that staging Origin plus `/v2/auth/is/callback`. Give it its own assertion key, grant-encryption key, ordinary OIDC credentials, trusted Origin, and pilot tenant and identity. Keep Production secrets scoped to Production. Approved testers should authenticate to the protected Preview before starting browser OAuth. After both migrations run on the isolated database, verify ordinary login and disabled issuance. For approved authenticated acceptance, enable the separate staging client after read-back and select `shadow` on that staging environment. Verify the callback, consent, DPoP, and Nexus decisions there. Production remains in legacy during these checks.

## Read-only Prime inventory

Both saved IG PostgreSQL endpoints failed DNS resolution before any connection. The Neon connector returned no match for the exact saved direct compute. The local tenant UUID, name, slug, canonical mapping, identity associations and administrator membership are therefore unverified. The following uses a PostgreSQL service configured for the verified IG Production direct endpoint, database, CA and SELECT-only role. Put authentication in approved local credential storage. Use the terminal output inside IG.

```bash
PGCONNECT_TIMEOUT=5 PGOPTIONS='-c default_transaction_read_only=on' \
  psql -X -v ON_ERROR_STOP=1 'service=ig-production-readonly' <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '5s';
SHOW transaction_read_only;
SELECT current_database(), current_user;
SELECT version_num FROM alembic_version ORDER BY version_num;

SELECT t.tenant_id, t.name, t.slug, t.status, t.nexus_tenant_id,
       d.hostname AS production_hostname
FROM tenants AS t
LEFT JOIN tenant_domains AS d
  ON d.tenant_id = t.tenant_id AND d.hostname = 'ig-rust.vercel.app'
WHERE d.hostname IS NOT NULL OR lower(t.slug) = 'prime'
ORDER BY t.tenant_id;

SELECT t.tenant_id, m.user_id, m.role, m.status, i.identity_id, i.issuer
FROM tenants AS t
JOIN tenant_memberships AS m ON m.tenant_id = t.tenant_id
LEFT JOIN user_identities AS i ON i.user_id = m.user_id
WHERE lower(t.slug) = 'prime' OR EXISTS (
  SELECT 1 FROM tenant_domains AS d
  WHERE d.tenant_id = t.tenant_id AND d.hostname = 'ig-rust.vercel.app'
)
ORDER BY t.tenant_id, m.role, m.status, m.user_id, i.identity_id;
ROLLBACK;
SQL
```

After IS returns the verified public subject, use an interactive `psql -X 'service=ig-production-readonly'` session to compare its exact issuer and subject to active local membership. Paste the subject at the prompt. This selects only local identifiers and role status.

```sql
\set ON_ERROR_STOP on
\prompt 'Verified IS public subject: ' approved_is_subject
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT d.tenant_id, i.user_id, i.identity_id, m.role, m.status
FROM tenant_domains AS d
JOIN tenant_memberships AS m ON m.tenant_id = d.tenant_id
JOIN user_identities AS i ON i.user_id = m.user_id
WHERE d.hostname = 'ig-rust.vercel.app'
  AND i.issuer = 'https://auth.castleworld.app/api/auth'
  AND i.subject = :'approved_is_subject'
  AND m.status = 'active';
ROLLBACK;
\unset approved_is_subject
```

Confirm the Production hostname and expected tenant identify the same reviewed row. Preserve identifiers and confirm active local administrator membership for the legacy rollback path. IS verifies Nexus owner membership independently. Keep `nexus_tenant_id` unchanged until the authoritative Prime UUID and owner identity are verified.

## Future migration and fast-forward release

Revision `1a0020000020` adds nullable columns to existing sessions, jobs and workflows, plus new Consumer flow and grant tables. Revision `1a0021000021` creates the ordinary OIDC transaction table and an index. Both upgrades are additive. The deployed legacy application uses its existing columns and can continue across the schema additions. No ID or ownership backfill is involved. Both upgrades ran in a disposable PostgreSQL 17 rehearsal. The fixture preserved existing rows, accepted legacy-shaped inserts, and returned the same Prime inventory before and after migration. Actual Production ledger and schema remain unverified. The first revision takes locks on existing tables. Rehearse with representative rows, verify a backup, and use a bounded lock timeout during the approved window. The new shared-callback release needs both revisions even with legacy mode selected.

Run the following only in the independently approved release, after isolated acceptance, publishing the reviewed feature SHA, confirming Production legacy mode, and verifying the direct IG migration endpoint and backup. Set `IG_APPROVED_DB_HOST` to the independently verified direct IG Production hostname. Supply the SQLAlchemy `postgresql+psycopg://` direct DSN at the hidden prompt. The command checks the host and TLS settings before connecting.

```bash
(
  set +x
  set -euo pipefail
  cd /home/user/src/ig
  git switch feature/ig-nexus-consumer-integration
  test "$(git rev-parse HEAD)" = "$IG_APPROVED_RELEASE_SHA"
  export PYTHON_DOTENV_DISABLED=1 PGSSLMODE=verify-full
  export PGSSLROOTCERT=/etc/ssl/certs/ca-certificates.crt
  export PGOPTIONS='-c lock_timeout=5s -c statement_timeout=300s'
  read -rs -p 'Verified direct IG Production migration DATABASE_URL: ' DATABASE_URL
  printf '\n' >&2
  : "${DATABASE_URL:?A verified direct migration DSN is required}"
  export DATABASE_URL
  : "${IG_APPROVED_DB_HOST:?Set to the verified direct IG Production hostname}"
  export IG_APPROVED_DB_HOST
  .venv/bin/python - <<'PY_CHECK_DSN'
import os
from sqlalchemy.engine import make_url

try:
    url = make_url(os.environ["DATABASE_URL"])
    if (
        url.drivername != "postgresql+psycopg"
        or url.host != os.environ["IG_APPROVED_DB_HOST"]
        or "-pooler." in url.host
        or url.query.get("sslmode", "verify-full") != "verify-full"
        or url.query.get("sslrootcert", os.environ["PGSSLROOTCERT"]) != os.environ["PGSSLROOTCERT"]
        or "host" in url.query
        or "hostaddr" in url.query
        or "service" in url.query
        or "options" in url.query
    ):
        raise ValueError
except Exception:
    raise SystemExit("Migration DSN did not match the reviewed direct IG TLS target") from None
PY_CHECK_DSN
  ig_current="$(.venv/bin/python -m alembic current)"
  case "$ig_current" in
    1a0014000014|1a0020000020|'1a0021000021 (head)'|1a0021000021) ;;
    *) printf '%s\n' 'Unexpected IG migration ledger. Reconcile the target before doing writes.' >&2; exit 1 ;;
  esac
  .venv/bin/python -m alembic upgrade 1a0021000021
  .venv/bin/python -m alembic current | grep -Ex '1a0021000021 \(head\)'
)
```

Verify the migrated schema and ordinary Production login on the deployed legacy version first. After separate approval, use this fast-forward release sequence from the normal terminal. If branch protection requires a pull request, use the approved equivalent that preserves the reviewed history.

```bash
(
  set -euo pipefail
  cd /home/user/src/ig
  git fetch origin
  test "$(git rev-parse origin/feature/ig-nexus-consumer-integration)" = "$IG_APPROVED_RELEASE_SHA"
  git merge-base --is-ancestor c53caf527eb0bf0942bb24c0482bd55a0cbe7f54 "$IG_APPROVED_RELEASE_SHA"
  git merge-base --is-ancestor origin/main "$IG_APPROVED_RELEASE_SHA"
  git switch main
  git merge --ff-only origin/main
  test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"
  git merge --ff-only "$IG_APPROVED_RELEASE_SHA"
  test "$(git rev-parse HEAD)" = "$IG_APPROVED_RELEASE_SHA"
  git push origin main
)
```

Verify the resulting Vercel deployment SHA, Production legacy mode, and ordinary OIDC login. Live Production authorization also needs a separately approved IS enable action, confirmed local Prime mapping, and a later approved Production shadow pilot. The Consumer authorization route is disabled while IG is in `legacy`. Enforcement activation is outside IG-NEXUS#0001D.
