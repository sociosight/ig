# Tenant AI provider configuration

Use **Tenant Settings → AI Providers** for interactive administration. The
catalog includes OpenAI image and speech, Google image, Alibaba video and Kling
video. It shows the registered models, their lifecycle and the tenant's saved
policy. [Tenant Settings workflow](../tenant-settings.md#configure-a-provider)

## Administrative API

- `GET /v2/tenant/providers/catalog` returns the registered providers, supported
  media and model declarations, credential field definitions, supported settings
  and safe tenant configuration status. `configured` indicates a saved row.
  `has_credentials` indicates a stored encrypted payload. `credentials_supplied`
  and `locally_validated` indicate structural checks. No upstream checks occur.
- `PUT /v2/tenant/providers/{provider}` accepts `enabled`, write-only
  `credentials`, supported `config` fields and optional `model_policies` keyed
  by media type. Existing values are preserved when fields are omitted. Blank
  credential inputs preserve saved values. A complete set of required fields is
  needed to replace unreadable credentials or enable an unconfigured provider.
- `GET /v2/tenant/providers` lists configured rows. The existing per-provider
  GET and PUT responses contain allowlisted configuration and secret-presence
  status. The model-governance GET and PATCH remain available.

In a media policy, `enabled_models: null` allows catalog models, an empty array
allows none and a nonempty array restricts the tenant to those model IDs.
`default_model: null` selects automatic policy and clears an explicit override.
A default must be registered, enabled and current. Changes govern new requests
and capability discovery. Accepted Jobs keep their recorded selection.

Provider settings are validated against the registered adapter. Alibaba accepts
public workspace HTTPS origins in documented Model Studio regions. Kling uses
its fixed Singapore origin. Save performs no provider request. Model availability
in specific upstream accounts is verified outside the form.
[Model Studio origins](https://www.alibabacloud.com/help/en/model-studio/base-url)

The API resolves the tenant from the browser hostname and requires a tenant admin
session. Cross-origin writes and delegated service and editor sessions are denied.
Credentials are encrypted with `TENANT_SECRET_ENCRYPTION_KEY`, excluded from
responses and kept when a provider is disabled. Application logs record initial
configuration, credential changes, enablement changes and model-policy changes
using tenant, provider and actor identifiers.

## Operational CLI

Run the CLI from the configured development container for bootstrap or
operations. It uses the same validation and persistence as the administrative
API. Database target confirmation rules still apply.
[Database target safeguards](../database-operations.md)

```sh
docker compose -f compose.yaml -f compose.dev.yaml exec ig \
  python scripts/configure-tenant-provider.py --tenant-slug default --provider openai
```

Enter credentials at the hidden JSON prompt. Leave that prompt empty to keep
saved credentials. Enter non-secret settings and model policy as a JSON object.
Omitted keys preserve their saved values. Legacy `enabled_models` and
`default_models` objects can update individual media types. An explicitly empty
mapping clears that override map. A blank configuration prompt preserves the
policy. Pass `--disable` to disable generation while keeping credentials.
