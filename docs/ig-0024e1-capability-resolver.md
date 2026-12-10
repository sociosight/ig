# IG#0024E-1 — Reusable capability resolver

`ig-core` is the technical authority for provider and model compatibility.
IG and CastleWorld use the same resolver. The host supplies authorized model
and Artifact metadata and decides availability, default preference, ranking,
billing policy and whether to execute. CastleWorld owns creative intent,
quality and production strategy. The resolver is synchronous and deterministic.
It reads the supplied declarations and snapshots without accessing credentials,
storage, application data or provider APIs.

## Install

Build from the IG#0024E-1 release checkout and install in a Python 3.11+
consumer environment.

```sh
uv build --wheel --out-dir dist packages/ig-core
python -m pip install /absolute/path/to/ig/dist/ig_core-0.10.0-py3-none-any.whl
python -c 'from importlib.metadata import version; assert version("ig-core") == "0.10.0"'
```

## Public Python interfaces

| Import path | Interface |
| --- | --- |
| `ig_core.media.resolver` | `ModelAvailability`, `ExecutionRequirements`, `evaluate_models(request, models, *, references=...)`, `resolve_model_selection(request, models, *, policy=..., references=...)` |
| `ig_core.media.resolver` | `MediaPlanningRequest`, `plan_media_capabilities(requirements, models, *, references=...)`, `ModelCapabilityPlan`, `OperationControls` |
| `ig_core.media.selection` | `ModelCandidate`, `ModelSelectionPolicy`, `ModelEligibility`, `EligibilityReason`, `CapabilityConstraint`, `ModelSelectionResult`, `SelectionSnapshot` |
| `ig_core.media.schemas` | `MediaGenerationRequest` |
| `ig_core.media.catalog` and `ig_core.media.technical` | `ModelMetadata`, `TechnicalCapabilities`, `ReferenceMetadata` |

Provide one `ModelAvailability` for each provider/model pair. Set
`configured`, `enabled` and `lifecycle_available` from trusted host state.
`provider_enabled` gives the provider-level state. Use `default_preference`
for an ordinary or explicit default and `priority` for the host's increasing
sort key. Equal priorities retain supplied order. An optional
`automatic_selection` override controls admission to AUTO or authorized
fallback. Without an override, model opt-ins stay excluded unless the host
names an explicit default. `ExecutionRequirements` can constrain execution
mode and whether polling is supported or required. A pure `validate_options`
hook can apply an adapter's additional complete-request checks.

## Complete requests and decisions

The evaluator returns every supplied model in supplied order.
`available` describes host configuration, authorization restrictions and
lifecycle. `compatible` describes the technical fit and is `None` when
measurements are still needed. `eligible` is the decision gate for selection.
A configured model's access and quota require separate provider verification.

Reference metadata carries a host-authorized source ID, media type, MIME
type, size and available measured dimensions. Pass it separately from the
request. The request array defines the reference order. An omitted metadata
snapshot yields a conditional result. A supplied snapshot without a referenced
ID yields `REFERENCE_INCOMPATIBLE` with no source ID or ownership details.
An incomplete authorized snapshot stays conditional. A host can explicitly use
`allow_unverified_references=True` for sources with known media and MIME
types when it guarantees a final byte-level validation gate. IG uses this for
older Artifacts with incomplete size or dimension metadata. A known constraint
failure remains ineligible.

`LOCKED` checks one exact provider/model. `PREFERRED` uses the first eligible
explicit candidate and enters the host's automatic order only with
`allow_fallback=True`. `AUTO` considers the host's eligible automatic list.
Unknown or ambiguous model-only candidates produce structured reasons. A
successful result contains the original policy and selected pair.
`result.snapshot()` preserves the accepted decision for durable work.
Selection never changes input references, resolution or duration. Workers keep
their existing validation, task identity and fencing after admission.

Reasons include `DURATION_UNSUPPORTED`, `RESOLUTION_UNSUPPORTED`,
`ASPECT_RATIO_UNSUPPORTED`, `OPERATION_UNSUPPORTED`,
`REFERENCE_COUNT_UNSUPPORTED`, `REFERENCE_SLOT_UNSUPPORTED`,
`REFERENCE_STRENGTH_UNSUPPORTED`, `REFERENCE_SIZE_UNSUPPORTED`,
`REFERENCE_MIME_UNSUPPORTED`, `REFERENCE_DIMENSIONS_UNSUPPORTED`,
`REFERENCE_METADATA_REQUIRED`, `NATIVE_AUDIO_REQUIRED`,
`EXECUTION_UNSUPPORTED`, `PROVIDER_NOT_CONFIGURED`, `MODEL_DISABLED` and
`MODEL_SUNSET`. An optional `constraint` provides technical fields such as
`field`, `requested`, `minimum`, `maximum` or `allowed`. Use the reason code and
constraint fields for application logic.

## Partial requests

`MediaPlanningRequest` takes a media type with optional operation, interface
level, prompt, requested input media, output fields, and references. An omitted
output field does not become a requirement. An omitted reference list leaves
references open. An explicit list, including an empty list, is the complete
proposed set. Supply one availability item for model-first planning or a catalog
for intent-first planning.

Each surviving model returns separate operation options with controls, reference
slots, limits, execution requirements and native format metadata. A frame
operation that uses the source aspect ratio advertises that behavior. Model and
slot bounds apply to each option, so a duration from one model and a resolution
from another do not create a compatible choice. `requires` identifies pending
planning information or a complete-request adapter check. A plan never marks a
model eligible for execution. Use `resolve_model_selection` with a complete
request before admission. Planning covers the operations expressible in IG's
current generation contract. Adaptive interaction and advanced reference
workflows are IG#0024E-2 work.

## Standalone consumer example

The following example evaluates a 45-second HappyWan request against the same
declarations used by IG. Its reference metadata is a synthetic, authorized
consumer fixture. It makes no provider call.

```python
from ig_core.media.resolver import (
    MediaPlanningRequest, ModelAvailability, evaluate_models,
    plan_media_capabilities, resolve_model_selection,
)
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.selection import ModelCandidate, ModelSelectionPolicy
from ig_core.media.technical import ReferenceMetadata
from ig_core.providers.alibaba.video import AlibabaWanVideoProvider

catalog = {model.id: model for model in AlibabaWanVideoProvider.CAPABILITIES.models}
models = [
    ModelAvailability(provider="alibaba", metadata=catalog[model_id],
        configured=True, enabled=True, lifecycle_available=True)
    for model_id in ("wan3.0-video", "happywan")
]
references = [
    ReferenceMetadata(artifact_id="vehicle-example", media_type="image",
        mime_type="image/png", size_bytes=64000, width=640, height=480),
]
request = MediaGenerationRequest.model_validate({
    "media_type": "video",
    "intent": {"description": "Follow [[reference:1]] along the road."},
    "output": {"duration_seconds": 45, "resolution": "720p", "aspect_ratio": "16:9"},
    "references": [{"artifact_id": "vehicle-example", "role": "vehicle"}],
})
evaluations = evaluate_models(request, models, references=references)
assert [item.compatible for item in evaluations] == [False, True]
print([reason.model_dump(mode="json") for reason in evaluations[0].reasons])

policy = ModelSelectionPolicy(
    mode="LOCKED", candidates=(ModelCandidate(provider="alibaba", model="happywan"),),
)
selection = resolve_model_selection(request, models, policy=policy, references=references)
assert selection.selected == policy.candidates[0]

draft = MediaPlanningRequest(media_type="video", operation="reference_to_video",
                             output={"duration_seconds": 45})
plans = plan_media_capabilities(draft, models)
option, = plans[1].options
assert "vehicle" in option.controls.reference_roles
assert option.max_total_reference_bytes == 8 * 1024 * 1024
print(option.controls.resolutions, option.requires)
```

## IG integration

IG projects configured tenant policy and scoped Artifact snapshots into the
resolver. The existing selection and capability endpoints keep their current
purposes. IG retains credential access and the legacy tenant defaults,
including Seedance Flash's automatic precedence and explicit defaults ahead of
it. Job and workflow selection snapshots preserve existing fences. The resolver
does not load media or replace execution-time validation of checksums, decoded
image dimensions or actual stored bytes. Live provider access, quota, cost
ranking and CastleWorld adoption are separate from technical compatibility.
