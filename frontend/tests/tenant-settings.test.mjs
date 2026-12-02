import test from "node:test";
import assert from "node:assert/strict";
import { sourceURL } from "./import-source.mjs";
const api = await import(sourceURL("api/tenantSettings.ts"));
const { workspaceView, workspacePath } = await import(sourceURL("lib/settingsNavigation.ts"));
const { setEditorCredential } = await import(sourceURL("api/editorContext.ts"));
const json = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
function fakeFetch(t, handler) {
    const original = globalThis.fetch;
    t.after(() => { globalThis.fetch = original; setEditorCredential(null); });
    globalThis.fetch = async (url, options = {}) => handler(url, options);
}

test("settings deep links, OAuth return and back-navigation remain separate", () => {
    assert.equal(workspaceView({ pathname: "/settings/tenant", search: "" }), "settings");
    assert.equal(workspaceView({ pathname: "/settings/tenant/", search: "?storage=connected" }), "settings");
    assert.equal(workspaceView({ pathname: "/settings/me", search: "" }), "storage");
    assert.equal(workspaceView({ pathname: "/", search: "?storage=connected" }), "storage");
    assert.equal(workspaceView({ pathname: "/", search: "" }, "jobs"), "jobs");
    assert.equal(workspaceView({ pathname: "/", search: "" }, "settings"), "generate");
    assert.equal(workspacePath("settings"), "/settings/tenant");
    assert.equal(workspacePath("storage"), "/settings/me");
});

test("existing admin endpoints return independent backend-resolved retention policies", async t => {
    const calls = [];
    fakeFetch(t, (url, options) => {
        calls.push(url);
        assert.equal(options.credentials, "same-origin");
        return json({ generated_artifact_retention_enabled: !url.endsWith("external-retention"), generated_artifact_retention_days: 30, retention_policy_source: "storage_default" });
    });
    const [managed, external] = await Promise.all([api.getRetentionPolicy("managed"), api.getRetentionPolicy("external")]);
    assert.equal(managed.generated_artifact_retention_enabled, true);
    assert.equal(external.generated_artifact_retention_enabled, false);
    assert.equal(managed.retention_policy_source, "storage_default");
    assert.deepEqual(calls, ["/v2/tenant/settings/retention", "/v2/tenant/settings/external-retention"]);
});

test("retention saves target only the affected scope and accept authoritative response", async t => {
    const calls = [];
    fakeFetch(t, (url, options) => {
        calls.push(url);
        assert.equal(options.method, "PATCH");
        assert.deepEqual(JSON.parse(options.body), { generated_artifact_retention_enabled: false, generated_artifact_retention_days: 60 });
        return json({ generated_artifact_retention_enabled: false, generated_artifact_retention_days: 75, retention_policy_source: "tenant" });
    });
    const result = await api.saveRetentionPolicy("managed", false, "60");
    assert.equal(result.generated_artifact_retention_days, 75);
    await api.saveRetentionPolicy("external", false, "60");
    assert.deepEqual(calls, ["/v2/tenant/settings/retention", "/v2/tenant/settings/external-retention"]);
});

test("invalid retention durations never write to the server", async t => {
    fakeFetch(t, () => { throw new Error("unexpected network request"); });
    for (const value of ["", " ", "0", "-1", "3651", "2.5", "invalid"]) {
        assert.throws(() => api.saveRetentionPolicy("external", true, value), /whole number.*1 to 3650/);
    }
});

test("Drive governance saves only capability and uses the server response", async t => {
    fakeFetch(t, (url, options) => {
        assert.equal(url, "/v2/tenant/settings/storage");
        assert.deepEqual(JSON.parse(options.body), { google_drive_enabled: true });
        return json({ google_drive_enabled: false });
    });
    assert.equal((await api.saveDriveCapability(true)).google_drive_enabled, false);
});

test("forbidden admin responses and field validation remain actionable errors", async t => {
    fakeFetch(t, () => json({ detail: "Tenant admin access required" }, 403));
    await assert.rejects(api.getDriveCapability(), error => error.status === 403 && /Tenant admin/.test(error.message));
    globalThis.fetch = async () => json({ detail: [{ loc: ["body", "generated_artifact_retention_days"], msg: "Input should be greater than or equal to 1" }] }, 422);
    await assert.rejects(api.saveRetentionPolicy("managed", true, "30"), /greater than or equal to 1/);
});

test("model settings read the credential-free catalog rather than arbitrary provider config", async t => {
    const calls=[];
    const document={providers:[{id:"example",display_name:"Example",has_credentials:true,enabled:true,media:[]}]};
    fakeFetch(t, url => { calls.push(url); assert.equal(url,"/v2/tenant/model-governance");return json(document); });
    assert.deepEqual(await api.getModelGovernance(), document);
    assert.deepEqual(calls,["/v2/tenant/model-governance"]);
});

test("tenant context request is read-only and abortable", async t => {
    const controller = new AbortController();
    fakeFetch(t, (url, options) => {
        assert.equal(url, "/v2/tenant");
        assert.equal(options.signal, controller.signal);
        assert.equal(options.method, undefined);
        return json({ name: "Current tenant", slug: "current", tenant_id: "tenant", membership: { role: "admin" } });
    });
    assert.equal((await api.getTenantInfo(controller.signal)).name, "Current tenant");
});

test("editor context never converts scoped API denial into tenant admin access", async t => {
    setEditorCredential({ session: "editor-session", token: "editor-token" });
    fakeFetch(t, (url, options) => {
        assert.equal(options.credentials, "omit");
        assert.equal(new Headers(options.headers).get("X-IG-Editor-Session"), "editor-session");
        return json({ detail: { code: "EDITOR_ROUTE_FORBIDDEN" } }, 403);
    });
    await assert.rejects(api.getDriveCapability(), error => error.status === 403);
});

test("provider administration uses the registered catalog and omits untouched credentials", async t => {
    const catalog = { providers: [{
        id: "fixture", display_name: "Fixture", configured: false, enabled: false,
        has_credentials: false, credentials_supplied: false, locally_validated: false,
        credential_fields: [{ name: "token", label: "Token", required: true }],
        setting_fields: [], settings: {}, media: [],
    }] };
    fakeFetch(t, (url, options) => {
        if (url === "/v2/tenant/providers/catalog") {
            assert.equal(options.cache, "no-store");
            return json(catalog);
        }
        assert.equal(url, "/v2/tenant/providers/fixture");
        assert.equal(options.method, "PUT");
        assert.deepEqual(JSON.parse(options.body), {
            enabled: false, credentials: {}, config: {},
            model_policies: { image: { enabled_models: ["fixture-model"], default_model: "fixture-model" } },
        });
        return json({ provider: "fixture", enabled: false, has_credentials: true });
    });
    assert.deepEqual(await api.getProviderCatalog(), catalog);
    const saved = await api.saveProvider("fixture", {
        enabled: false, credentials: {}, config: {},
        model_policies: { image: { enabled_models: ["fixture-model"], default_model: "fixture-model" } },
    });
    assert.equal(saved.has_credentials, true);
});

test("tenant lookup preserves the renewable Nexus error code without using an external action", async t => {
    fakeFetch(t, () => json({ detail: { code: "NEXUS_REAUTHORIZATION_REQUIRED", authorize_path: "/v2/auth/nexus/authorize" } }, 403));
    await assert.rejects(api.getTenantInfo(), error => error.status === 403 && error.code === "NEXUS_REAUTHORIZATION_REQUIRED");
});
