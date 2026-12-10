import { useRef, useState, type FormEvent } from "react";
import { ApiError, safeMessage } from "../api/client";
import { submitText, type TextCapabilities, type TextMode, type TextResult } from "../api/text";

const utf8 = new TextEncoder();

export function TextGenerationPanel({ capabilities }: { capabilities: TextCapabilities }) {
    const [model, setModel] = useState("");
    const [task, setTask] = useState("");
    const [input, setInput] = useState("");
    const [mode, setMode] = useState<TextMode>("text");
    const [schemaId, setSchemaId] = useState("");
    const [tokens, setTokens] = useState<string>();
    const [timeout, setTimeout] = useState<string>();
    const [loading, setLoading] = useState(false);
    const [result, setResult] = useState<TextResult | null>(null);
    const [error, setError] = useState("");
    const [copyMessage, setCopyMessage] = useState("");
    const inFlight = useRef(false);
    const { limits } = capabilities;
    const selectedModel = capabilities.models.find(item => item.id === (model || capabilities.default_model));
    const schema = capabilities.schemas.find(item => item.id === schemaId) ?? (schemaId ? undefined : capabilities.schemas[0]);
    const outputTokens = tokens === undefined ? limits.default_output_tokens : Number(tokens);
    const timeoutSeconds = timeout === undefined ? limits.default_timeout_seconds : Number(timeout);
    const modelError = !selectedModel && (model ? "The selected model is no longer available."
        : capabilities.default_reasons[0]?.message ?? "The default model is unavailable.");
    const tokenError = selectedModel && (!Number.isInteger(outputTokens) || outputTokens < selectedModel.min_output_tokens
        || outputTokens > selectedModel.max_output_tokens)
        ? `Maximum output tokens must be between ${selectedModel.min_output_tokens} and ${selectedModel.max_output_tokens}.` : "";
    const timeoutError = !Number.isInteger(timeoutSeconds) || timeoutSeconds < limits.min_timeout_seconds
        || timeoutSeconds > limits.max_timeout_seconds
        ? `Timeout must be between ${limits.min_timeout_seconds} and ${limits.max_timeout_seconds} seconds.` : "";
    const inputError = utf8.encode(task).length > limits.max_task_bytes
        ? `Task instructions exceed ${limits.max_task_bytes} UTF-8 bytes.`
        : utf8.encode(input).length > limits.max_context_bytes ? `User input exceeds ${limits.max_context_bytes} UTF-8 bytes.` : "";
    const schemaError = mode === "json" && !schema ? "Select an available JSON schema." : "";
    const submitBlocked = !task.trim() || modelError || tokenError || timeoutError || inputError || schemaError;

    async function generate(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (inFlight.current || submitBlocked) return;
        inFlight.current = true;
        setLoading(true);
        setError("");
        setResult(null);
        setCopyMessage("");
        try {
            setResult(await submitText({
                task_instructions: task, user_input: input, mode,
                schema_id: mode === "json" ? schema?.id : undefined, model: model || undefined,
                max_output_tokens: outputTokens, timeout_seconds: timeoutSeconds,
            }, crypto.randomUUID()));
        } catch (failure) {
            setError(failure instanceof ApiError && (failure.code || failure.status < 500)
                ? safeMessage(failure.message, "Text generation failed.")
                : "IG could not confirm the outcome. Check provider usage before submitting again.");
        } finally {
            inFlight.current = false;
            setLoading(false);
        }
    }

    const output = result ? (typeof result.output === "string" ? result.output : JSON.stringify(result.output, null, 2)) : "";
    async function copy() {
        try {
            await navigator.clipboard.writeText(output);
            setCopyMessage("Result copied.");
        } catch {
            setCopyMessage("Copy was unavailable. You can select or download the result.");
        }
    }
    function download() {
        const json = result?.mode === "json";
        const url = URL.createObjectURL(new Blob([output], { type: json ? "application/json" : "text/plain;charset=utf-8" }));
        const link = document.createElement("a");
        link.href = url;
        link.download = json ? "generation.json" : "generation.txt";
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    return <>
        <form className="lab-form text-generation-form" onSubmit={event => void generate(event)}>
            <fieldset className="lab-fieldset" disabled={loading}>
                <legend className="sr-only">Text generation request</legend>
                <label>Text model
                    <select value={model} onChange={event => setModel(event.target.value)}>
                        <option value="">{capabilities.default_source === "application" ? "Tenant default" : "Recommended default"}{capabilities.default_model ? ` · ${capabilities.default_model}` : ""}</option>
                        {model && !capabilities.models.some(item => item.id === model) &&
                            <option value={model} disabled>{model} · unavailable</option>}
                        {capabilities.models.map(item => <option value={item.id} key={item.id}>{item.display_name}</option>)}
                    </select>
                </label>
                <label>Task instructions
                    <textarea value={task} onChange={event => setTask(event.target.value)} maxLength={limits.max_task_bytes} required />
                </label>
                <label>User input or context
                    <textarea value={input} onChange={event => setInput(event.target.value)} maxLength={limits.max_context_bytes} />
                </label>
                <label>Output format
                    <select value={mode} onChange={event => setMode(event.target.value as TextMode)}>
                        {capabilities.output_modes.map(item => <option value={item.id} key={item.id}>{item.label}</option>)}
                    </select>
                </label>
                {mode === "json" && <>
                    <label>JSON schema
                        <select value={schema?.id ?? schemaId} onChange={event => setSchemaId(event.target.value)}>
                            {schemaError && <option value={schemaId} disabled>Unavailable schema</option>}
                            {capabilities.schemas.map(item => <option value={item.id} key={item.id}>{item.label}</option>)}
                        </select>
                    </label>
                    {schema && <details><summary>View JSON schema</summary>
                        <pre className="text-generation-output">{JSON.stringify(schema.schema, null, 2)}</pre>
                    </details>}
                </>}
                {selectedModel && <details><summary>Advanced text settings</summary>
                    <label>Maximum output tokens
                        <input type="number" value={tokens ?? limits.default_output_tokens} min={selectedModel.min_output_tokens}
                            max={selectedModel.max_output_tokens} onChange={event => setTokens(event.target.value)} />
                    </label>
                    <label>Timeout in seconds
                        <input type="number" value={timeout ?? limits.default_timeout_seconds} min={limits.min_timeout_seconds}
                            max={limits.max_timeout_seconds} onChange={event => setTimeout(event.target.value)} />
                    </label>
                </details>}
                {(modelError || tokenError || timeoutError || inputError || schemaError) &&
                    <p className="lab-help" role="status">{modelError || tokenError || timeoutError || inputError || schemaError}</p>}
                <button className="generate-button" disabled={loading || !!submitBlocked}>{loading ? "Generating text…" : "Generate text"}</button>
            </fieldset>
        </form>
        {loading && <p className="generation-status" role="status">Generating text…</p>}
        {error && <p className="error" role="alert">{error}</p>}
        {result && <section className="lab-results" aria-label="Generated text">
            <div className="section-heading"><h2>Generated output</h2><span className="job-status succeeded">Completed</span></div>
            <pre className="text-generation-output">{output}</pre>
            <div className="lab-segments">
                <button type="button" onClick={() => void copy()}>Copy result</button>
                <button type="button" onClick={download}>Download {result.mode === "json" ? "JSON" : "TXT"}</button>
            </div>
            {copyMessage && <p role="status">{copyMessage}</p>}
            <dl className="text-generation-metadata">
                <dt>Requested model</dt><dd>{result.requested_model}</dd>
                <dt>Actual model</dt><dd>{result.actual_model ?? "Unknown"}</dd>
                <dt>Provider response ID</dt><dd>{result.response_id ?? "Unknown"}</dd>
                <dt>Input tokens</dt><dd>{result.usage.input_tokens ?? "Unknown"}</dd>
                <dt>Output tokens</dt><dd>{result.usage.output_tokens ?? "Unknown"}</dd>
                <dt>Total tokens</dt><dd>{result.usage.total_tokens ?? "Unknown"}</dd>
                {result.usage.cached_input_tokens != null && <><dt>Cached input tokens</dt><dd>{result.usage.cached_input_tokens}</dd></>}
                {result.usage.reasoning_tokens != null && <><dt>Reasoning tokens</dt><dd>{result.usage.reasoning_tokens}</dd></>}
                <dt>Execution duration</dt><dd>{(result.elapsed_ms / 1000).toFixed(2)} s</dd>
            </dl>
        </section>}
    </>;
}
