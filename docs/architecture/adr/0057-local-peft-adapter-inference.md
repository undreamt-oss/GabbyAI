<!--
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

     https://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
Copyright 2026-present Gabby Contributors.
-->

# ADR 0057: Optional local Hugging Face PEFT adapter inference

**Status:** Proposed.

**Date:** 2026-12-28.

## Context

The local fine-tuning workflow can produce a PEFT LoRA adapter, but the runtime previously had no
built-in path to apply that artifact. Hugging Face documents loading a base Transformers model and
then applying a local adapter with `PeftModel.from_pretrained`. This has different dependency,
resource, and ownership behavior from Gabby's hosted Hugging Face Inference Providers adapter.

## Decision

- Add a separately named `huggingface_peft` model provider that loads a local PEFT LoRA directory
  with its declared base model on first inference use.
- Keep Transformers, PyTorch, Accelerate, and PEFT optional through the existing `finetuning` extra.
- Require the configured model ID to match the adapter metadata, require safetensors adapter
  weights, and disable remote custom model code (`trust_remote_code=False`).
- Pin the base model to the resolved revision recorded by Gabby's run manifest, the revision in
  adapter metadata, or an explicit `model.revision`; reject an adapter with no reproducible pin.
- Keep one loaded model per provider instance, serialize generation through that model, and release
  model references on agent close. Run generation off the event loop and signal cancellation through
  a Transformers stopping criterion. Model loading and training remain separate activities.
- Limit this increment to text-only inference. The provider does not claim local tool calling,
  constrained response formats, or streaming support.
- Host operators remain responsible for model terms, hardware fit, gated-model credentials, local
  artifact trust, and deployment capacity.

## Consequences

Agent definitions can directly refer to a local adapter directory, while hosted providers and
injected providers remain unchanged. The model and adapter are loaded into the Gabby process, so
memory usage and model-download behavior are local runtime concerns. `device_map` and `dtype` are
explicit configuration choices; they are not hardware-fit guarantees. Only safetensors adapter
weights are accepted by this built-in loader.

## Alternatives considered

- **Keep adapters host-injected only:** preserves a narrow runtime but leaves the first-party local
  training output unusable without custom integration code.
- **Load adapter identifiers through the hosted router:** provider-specific support and artifact
  semantics are not consistent enough for a local PEFT directory contract.
- **Merge adapters during training:** changes the training artifact and makes adapter lifecycle,
  comparison, and reuse less flexible.

## Compatibility and evidence

This is an additive provider; existing provider configurations are unchanged. The optional
dependencies are imported only on first generation. PEFT documents `PeftModel.from_pretrained` for
local inference, and Transformers documents tokenizer chat templates for formatting conversational
messages:

- [PEFT model loading](https://huggingface.co/docs/peft/en/package_reference/peft_model)
- [Transformers chat templates](https://huggingface.co/docs/transformers/main/chat_templating)

Local hardware/model compatibility and model quality require validation with the selected model,
adapter, and host. No live model generation is performed by ordinary config validation.
