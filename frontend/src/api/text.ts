import { requestJSON } from "./client";

export type TextMode = "text" | "json";

export interface TextModel {
    id: string;
    display_name: string;
    min_output_tokens: number;
    max_output_tokens: number;
}

export interface TextCapabilities {
    default_model: string | null;
    default_source: "application" | "recommended";
    default_reasons: { code: string; message: string }[];
    models: TextModel[];
    limits: {
        max_task_bytes: number;
        max_context_bytes: number;
        default_output_tokens: number;
        default_timeout_seconds: number;
        min_timeout_seconds: number;
        max_timeout_seconds: number;
    };
    output_modes: { id: TextMode; label: string }[];
    schemas: { id: string; label: string; schema: Record<string, unknown> }[];
}

export interface TextSubmission {
    task_instructions: string;
    user_input: string;
    mode: TextMode;
    schema_id?: string;
    model?: string;
    max_output_tokens: number;
    timeout_seconds: number;
}

export interface TextResult {
    status: "completed";
    mode: TextMode;
    schema_id: string | null;
    output: string | Record<string, unknown>;
    provider: string;
    requested_model: string;
    actual_model: string | null;
    response_id: string | null;
    elapsed_ms: number;
    usage: {
        input_tokens: number | null;
        output_tokens: number | null;
        total_tokens: number | null;
        cached_input_tokens: number | null;
        reasoning_tokens: number | null;
    };
}

export async function getTextCapabilities(signal: AbortSignal) {
    const catalog = await requestJSON<TextCapabilities>("/v2/text/capabilities", { signal, cache: "no-store" });
    if (!Array.isArray(catalog?.models) || !Array.isArray(catalog?.schemas) || !Array.isArray(catalog?.output_modes) ||
        !Array.isArray(catalog?.default_reasons) || !catalog.limits) throw new Error("IG returned an unreadable text catalog.");
    return catalog;
}

export function submitText(body: TextSubmission, key: string) {
    return requestJSON<TextResult>("/v2/text/generations", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": key },
        cache: "no-store",
        redirect: "error",
        body: JSON.stringify(body),
    });
}
