import { useEffect, useState } from "react";
import {
    getProviderCatalog, saveProvider,
    type AdminProvider, type GovernedMedia, type ModelPolicyUpdate, type ProviderCatalog,
} from "../api/tenantSettings";
import { safeMessage } from "../api/client";

function ModelPolicyFields({ media, policy, onChange }: {
    media: GovernedMedia;
    policy: ModelPolicyUpdate;
    onChange: (policy: ModelPolicyUpdate) => void;
}) {
    const text = media.media_type === "text";
    const selected = policy.enabled_models;
    const defaultModels = media.models.filter(model => model.supported && model.enabled_by_default !== false).map(model => model.id);
    const eligible = (id: string) => (selected ?? defaultModels).includes(id);

    function changeModels(models: string[] | null) {
        const current = media.models.find(model => model.id === policy.default_model);
        onChange({
            enabled_models: models,
            default_model: text ? policy.default_model
                : current?.supported && (models ?? defaultModels).includes(current.id) ? current.id : null,
        });
    }

    return <fieldset className="settings-fields">
        <legend>{text ? "Text" : media.media_type} models</legend>
        <p>Saved default: {media.models.find(model => model.id === media.default_model)?.display_name ?? "None"}</p>
        {media.configuration_error && <p role="alert">{media.configuration_error}</p>}
        {!text && media.models.some(model => model.enabled_by_default === false) &&
            <p>Check Gemini project billing and music model access before enabling music generation.</p>}
        {text && <p>Enable each text model this tenant may use. Text generation uses the saved provider credential.</p>}
        {!text && <label className="settings-check">
            <input type="checkbox" checked={selected !== null} onChange={event => changeModels(event.target.checked
                ? defaultModels : null)} />
            Restrict enabled models
        </label>}
        {media.models.map(model => <label className="settings-check" key={model.id}>
            <input type="checkbox" disabled={(!selected && model.enabled_by_default !== false) || !model.supported} checked={model.supported && eligible(model.id)}
                onChange={event => changeModels(event.target.checked
                    ? [...(selected ?? defaultModels), model.id]
                    : (selected ?? defaultModels).filter(id => id !== model.id))} />
            {model.display_name}
            {model.recommended && <span>Recommended</span>}
            {text && model.eligibility?.reasons.filter(reason => reason.code !== "MODEL_DISABLED").map(reason =>
                <span key={reason.code}>{reason.message}</span>)}
            {model.lifecycle.deprecated && <span>
                Deprecated{model.lifecycle.sunset_at ? ` · Sunset ${model.lifecycle.sunset_at}` : ""}
            </span>}
        </label>)}
        <label>Default {media.media_type} model
            <select value={policy.default_model ?? ""} onChange={event => onChange({ ...policy, default_model: event.target.value || null })}>
                <option value="">{text ? "Use recommended model" : "Automatic"}</option>
                {media.models.map(model => <option key={model.id} value={model.id} disabled={!model.supported || !eligible(model.id)}>
                    {model.display_name}
            {model.recommended && <span>Recommended</span>}
            {text && model.eligibility?.reasons.filter(reason => reason.code !== "MODEL_DISABLED").map(reason =>
                <span key={reason.code}>{reason.message}</span>)}
                </option>)}
            </select>
        </label>
        {text && policy.default_model && !eligible(policy.default_model) &&
            <p role="status">The configured default is disabled. Default requests will be rejected until it is enabled or replaced.</p>}
    </fieldset>;
}

export function ProviderForm({ provider, onSaved }: { provider: AdminProvider; onSaved: () => Promise<void> }) {
    const [enabledDraft, setEnabledDraft] = useState<boolean>();
    const enabled = enabledDraft ?? provider.enabled;
    const [policies, setPolicies] = useState<Record<string, ModelPolicyUpdate>>({});
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState("");
    const [message, setMessage] = useState("");

    async function save(event: React.SubmitEvent<HTMLFormElement>) {
        event.preventDefault();
        const form = event.currentTarget;
        const values = new FormData(form);
        const credentials = Object.fromEntries(provider.credential_fields.flatMap(field => {
            const value = String(values.get(`credential-${field.name}`) ?? "");
            const input = form.elements.namedItem(`credential-${field.name}`) as HTMLInputElement;
            input.value = "";
            return value === "" ? [] : [[field.name, value]];
        }));
        const config = Object.fromEntries(provider.setting_fields.flatMap(field => {
            const stored = provider.settings[field.name] ?? null;
            const value = String(values.get(`setting-${field.name}`) ?? "") || null;
            return value === stored ? [] : [[field.name, value]];
        }));
        setSaving(true);
        setError("");
        setMessage("");
        try {
            await saveProvider(provider.id, {
                enabled: provider.configured && enabled === provider.enabled ? undefined : enabled,
                credentials, config, model_policies: policies,
            });
            setEnabledDraft(undefined);
            setPolicies({});
            try {
                await onSaved();
                setMessage("Provider settings saved.");
            } catch {
                setError("Settings were saved. Reload Tenant Settings to refresh the provider status.");
            }
        } catch (error) {
            setError(safeMessage(error instanceof Error ? error.message : null, "Unable to save provider settings."));
        } finally {
            setSaving(false);
        }
    }

    return <form className="provider-settings-form" aria-label={`${provider.display_name} settings`} onSubmit={event => void save(event)}>
        <h3>{provider.display_name}</h3>
        <p>{provider.configured ? "Configured" : "Unconfigured"} · {provider.enabled ? "Enabled" : "Disabled"}
            {" · "}{provider.credentials_supplied ? "Required credentials supplied" : "Required credentials missing"}</p>
        {provider.configured && <p>{provider.locally_validated ? "Locally validated" : "Local validation incomplete"}</p>}
        <fieldset disabled={saving} className="settings-fields">
            <label className="settings-check">
                <input type="checkbox" checked={enabled} onChange={event => setEnabledDraft(event.target.checked)} />
                Enable provider
            </label>
            {provider.has_credentials && <p>Leave credential fields blank to keep saved credentials.</p>}
            {provider.credential_fields.map(field => <label className="provider-setting-field" key={field.name}>
                {field.label}
                <input type="password" name={`credential-${field.name}`} autoComplete="new-password" maxLength={4096}
                    required={enabled && !provider.has_credentials && field.required} />
            </label>)}
            {provider.setting_fields.map(field => <label className="provider-setting-field" key={field.name}>
                {field.label}
                {field.choices.length > 0
                    ? <select name={`setting-${field.name}`} defaultValue={provider.settings[field.name] ?? ""}>
                        <option value="">Adapter default</option>
                        {field.choices.map(choice => <option key={choice} value={choice}>{choice}</option>)}
                    </select>
                    : <input name={`setting-${field.name}`} type={field.input_type} placeholder={field.example ?? undefined} defaultValue={provider.settings[field.name] ?? ""}
                        required={enabled && field.required} />}
            </label>)}
            {provider.media.map(media => <ModelPolicyFields key={media.media_type} media={media}
                policy={policies[media.media_type] ?? {
                    enabled_models: media.restricted ? media.models.filter(model => model.enabled).map(model => model.id) : null,
                    default_model: media.default_override,
                }}
                onChange={policy => setPolicies(current => ({ ...current, [media.media_type]: policy }))} />)}
            <button type="submit" className="secondary-button">{saving ? "Saving…" : "Save provider settings"}</button>
        </fieldset>
        {error && <p className="settings-error" role="alert">{error}</p>}
        {message && <p role="status">{message}</p>}
    </form>;
}

export function ProviderSettings() {
    const [catalog, setCatalog] = useState<ProviderCatalog | null>(null);
    const [error, setError] = useState("");

    useEffect(() => {
        const controller = new AbortController();
        void getProviderCatalog(controller.signal).then(value => {
            if (!controller.signal.aborted) setCatalog(value);
        }).catch(error => {
            if (!controller.signal.aborted) setError(safeMessage(error.message, "Unable to load the provider catalog."));
        });
        return () => controller.abort();
    }, []);

    async function refresh(providerId: string) {
        const updated = await getProviderCatalog();
        setCatalog(current => current && {
            providers: current.providers.map(provider => provider.id === providerId
                ? updated.providers.find(entry => entry.id === providerId) ?? provider : provider),
        });
    }

    return <section className="settings-card" aria-labelledby="provider-settings-title">
        <h2 id="provider-settings-title">AI Providers</h2>
        <p>Manage credentials, availability and default models for this tenant. Saving checks settings locally.</p>
        {error && <p role="alert">{error}</p>}
        {!catalog && !error && <p role="status">Loading provider catalog…</p>}
        {catalog?.providers.map(provider => <ProviderForm key={provider.id} provider={provider} onSaved={() => refresh(provider.id)} />)}
    </section>;
}
