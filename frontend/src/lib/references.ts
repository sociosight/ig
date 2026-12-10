import type { Artifact, ReferenceInputSlot, ReferenceStrength } from "../types/media";

export interface Attachment { source?: "mention"; artifact: Artifact; artifact_id: string; role: string; strength?: ReferenceStrength }
export interface ReferenceLimits { maxCount?: number; maxBytes?: number }

function combinedBytes(references: Attachment[]) {
    return references.reduce((total, ref) => total + (ref.artifact.size_bytes ?? 0), 0);
}

export function compatible(artifact: Artifact, slot: ReferenceInputSlot) {
    const { width, height } = artifact.media_properties ?? {};
    const dimensionsMatch = artifact.media_type !== "image" || width == null || height == null
        || (width > 0 && height > 0
            && Math.min(width, height) >= (slot.min_image_edge ?? 0)
            && Math.max(width, height) <= (slot.max_image_edge ?? Infinity)
            && width * height <= (slot.max_image_pixels ?? Infinity)
            && width / height >= (slot.min_image_aspect ?? 0)
            && width / height <= (slot.max_image_aspect ?? Infinity));
    return dimensionsMatch && slot.media_types.includes(artifact.media_type) && slot.mime_types.includes(artifact.mime_type ?? "")
        && (artifact.size_bytes === null || (artifact.size_bytes > 0 && artifact.size_bytes <= slot.max_bytes));
}
function upperBound(slots: ReferenceInputSlot[], field: "max_total_bytes" | "max_image_edge" | "max_image_pixels" | "max_image_aspect") {
    const limits = slots.flatMap(slot => slot[field] ?? []);
    return limits.length ? Math.min(...limits) : undefined;
}
function referenceBytes(references: Attachment[], slot: ReferenceInputSlot) {
    return references.filter(ref => slot.roles.includes(ref.role))
        .reduce((total, ref) => total + (ref.artifact.size_bytes ?? 0), 0);
}
// Auto is conservative across every possible model, without predicting routing.
export function sharedReferenceSlots(groups: ReferenceInputSlot[][]): ReferenceInputSlot[] {
    if (!groups.length) return [];
    return groups[0].flatMap(slot => {
        const roles = slot.roles.filter(role => groups.every(group => group.some(other => other.roles.includes(role))));
        if (!roles.length) return [];
        // Match by role rather than slot name; preserve aggregate count bounds.
        const others = groups.flatMap(group => group.filter(other => other.roles.some(role => roles.includes(role))));
        const media_types = slot.media_types.filter(media => others.every(other => other.media_types.includes(media)));
        const mime_types = slot.mime_types.filter(mime => others.every(other => other.mime_types.includes(mime)));
        if (!media_types.length || !mime_types.length) return [];
        return [{ ...slot, roles, media_types, mime_types, min_count: Math.max(...others.map(s => s.min_count)),
            max_count: Math.min(...others.map(s => s.max_count)), max_bytes: Math.min(...others.map(s => s.max_bytes)),
            max_total_bytes: upperBound(others, "max_total_bytes"),
            max_image_edge: upperBound(others, "max_image_edge"),
            max_image_pixels: upperBound(others, "max_image_pixels"),
            min_image_edge: Math.max(...others.map(s => s.min_image_edge ?? 0)) || undefined,
            min_image_aspect: Math.max(...others.map(s => s.min_image_aspect ?? 0)) || undefined,
            max_image_aspect: upperBound(others, "max_image_aspect"),
            strengths: slot.strengths.filter(strength => others.every(other => other.strengths.includes(strength))) }];
    });
}
export function attachmentError(reference: Attachment, slots: ReferenceInputSlot[]): string | null {
    const slot = slots.find(slot => slot.roles.includes(reference.role));
    if (!slot) return "This role is unavailable for the current selection. Change the role or remove this reference.";
    if (!compatible(reference.artifact, slot)) return "This artifact’s media, MIME type, dimensions or size is incompatible. Remove this reference.";
    if (reference.strength !== undefined && !slot.strengths.includes(reference.strength)) return "This strength is unavailable. Clear or change it.";
    return null;
}
export function referenceErrors(references: Attachment[], slots: ReferenceInputSlot[], limits?: ReferenceLimits): string[] {
    const errors = references.flatMap(ref => { const error = attachmentError(ref, slots); return error ? [error] : []; });
    const groups = new Set(references.flatMap(ref => {
        const group = slots.find(slot => slot.roles.includes(ref.role))?.exclusive_group;
        return group ? [group] : [];
    }));
    if (groups.size > 1) errors.push("Frame inputs and reference images must be submitted separately.");
    if (limits?.maxCount !== undefined && references.length > limits.maxCount)
        errors.push(`This model accepts up to ${limits.maxCount} video references. Remove extras or change models.`);
    if (limits?.maxBytes !== undefined && combinedBytes(references) > limits.maxBytes)
        errors.push(`Combined references exceed ${limits.maxBytes / 1024 / 1024} MiB. Remove references or change models.`);
    for (const slot of slots) {
        const count = references.filter(ref => slot.roles.includes(ref.role)).length;
        if (count < slot.min_count) errors.push(`${slot.name}: attach at least ${slot.min_count} reference(s).`);
        if (count > slot.max_count) errors.push(`This selection supports up to ${slot.max_count} references for ${slot.name.replaceAll("_", " ")}. ${count} attached. Remove extras or change models.`);
        if (slot.max_total_bytes !== undefined && referenceBytes(references, slot) > slot.max_total_bytes)
            errors.push(`Combined references exceed ${slot.max_total_bytes / 1024 / 1024} MiB. Remove references or change models.`);
    }
    return errors;
}
export function referenceSlotConflict(slot: ReferenceInputSlot, references: Attachment[], slots: ReferenceInputSlot[]) {
    return !!slot.exclusive_group && slots.some(other => other.exclusive_group
        && other.exclusive_group !== slot.exclusive_group && references.some(ref => other.roles.includes(ref.role)));
}
export function canAttach(artifact: Artifact, references: Attachment[], slot: ReferenceInputSlot, limits?: ReferenceLimits) {
    return compatible(artifact, slot) && !references.some(ref => ref.artifact_id === artifact.artifact_id)
        && references.filter(ref => slot.roles.includes(ref.role)).length < slot.max_count
        && references.length < (limits?.maxCount ?? Infinity)
        && combinedBytes(references) + (artifact.size_bytes ?? 0) <= (limits?.maxBytes ?? Infinity)
        && referenceBytes(references, slot) + (artifact.size_bytes ?? 0) <= (slot.max_total_bytes ?? Infinity);
}
export function attachArtifact(artifact: Artifact, references: Attachment[], slot: ReferenceInputSlot, role = slot.roles[0], limits?: ReferenceLimits): Attachment[] {
    if (!slot.roles.includes(role) || !canAttach(artifact, references, slot, limits)) throw new Error("This artifact cannot be attached to the selected input.");
    return [...references, { artifact, artifact_id: artifact.artifact_id, role,
        ...(slot.strengths.length ? { strength: slot.strengths.includes("normal") ? "normal" as const : slot.strengths[0] } : {}) }];
}
export function removeAttachment(references: Attachment[], id: string) { return references.filter(ref => ref.artifact_id !== id); }
export function moveAttachment(references: Attachment[], index: number, direction: -1 | 1): Attachment[] {
    const target = index + direction;
    if (index < 0 || index >= references.length || target < 0 || target >= references.length) return references;
    const reordered = [...references];
    [reordered[index], reordered[target]] = [reordered[target], reordered[index]];
    return reordered;
}
export function structuredReferences(references: Attachment[]) {
    return references.map(({ artifact_id, role, strength }) => ({ artifact_id, role, ...(strength !== undefined ? { strength } : {}) }));
}
export const UPLOAD_MIMES = ["image/png", "image/jpeg", "image/webp"];
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export function validateUpload(file: Pick<File, "type" | "size">, slot: ReferenceInputSlot, references: Attachment[] = [], limits?: ReferenceLimits) {
    if (!UPLOAD_MIMES.includes(file.type) || !slot.mime_types.includes(file.type) || !slot.media_types.includes("image"))
        throw new Error("Choose a supported PNG, JPEG or WebP image for this input.");
    if (!file.size) throw new Error("The file is empty.");
    if (limits?.maxCount !== undefined && references.length >= limits.maxCount)
        throw new Error(`This model accepts up to ${limits.maxCount} video references.`);
    if (limits?.maxBytes !== undefined && combinedBytes(references) + file.size > limits.maxBytes)
        throw new Error(`Combined references would exceed ${limits.maxBytes / 1024 / 1024} MiB.`);
    if (slot.max_total_bytes !== undefined && referenceBytes(references, slot) + file.size > slot.max_total_bytes)
        throw new Error(`Combined references would exceed ${slot.max_total_bytes / 1024 / 1024} MiB.`);
    if (file.size > Math.min(MAX_UPLOAD_BYTES, slot.max_bytes)) throw new Error(`The file exceeds the ${Math.min(MAX_UPLOAD_BYTES, slot.max_bytes) / 1024 / 1024} MiB limit.`);
}
