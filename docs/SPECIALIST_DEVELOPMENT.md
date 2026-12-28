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

# Develop a specialist with Gabby

A specialist is an agent definition with deployment-owned model configuration, optional knowledge
sources, skills, tools, and evaluation data. Gabby provides local workflows for evaluating retrieval,
preparing and training supported adapters, packaging specialist configuration, and resolving that
configuration at runtime. Providers, credentials, and knowledge storage remain host-configured.

## Start from a specialist definition

Install the package and choose an existing starter template:

```sh
pip install "gabby-ai[server]"
mkdir -p ./specialist/knowledge
gabby specialist init ./specialist/agent.yaml \
  --template research \
  --model-provider openai_compatible \
  --model your-model-id
```

`gabby specialist init` is a developer-oriented alias for `gabby init`. It writes one YAML file,
never overwrites an existing file, and does not download a model or create a trained specialist
package. Set the configured credential environment variable in your shell or secret manager; never
put secret values in YAML.

For a version-controlled starting layout with knowledge and evaluation placeholders, use
`--project` and choose a path that does not already exist:

```sh
gabby specialist init ./specialist \
  --project \
  --template research \
  --model-provider openai_compatible \
  --model your-model-id
```

The scaffold contains `agent.yaml`, `knowledge/`, example agent and retrieval JSONL datasets under
`evaluations/`, an SFT example under `finetuning/`, a `.gitignore` for local state, and a README
with next steps. Replace the example rows before treating a report as meaningful evidence. The
generated README includes commands to index, inspect, search, evaluate, and validate SFT data.

## Prepare and validate evaluation data

Before running an evaluation, validate each edited JSONL file against the same schema used by the
evaluation commands:

```sh
gabby specialist dataset validate agent ./specialist/evaluations/agent.jsonl
gabby specialist dataset validate retrieval ./specialist/evaluations/retrieval.jsonl
```

Agent cases need at least one expected output, expected phrase, expected error, tool expectation,
or structured/verification expectation. Retrieval cases need a query and one or more exact relevant
source names. Keep datasets version controlled and review them for sensitive data before committing.
Evaluation validation checks existing cases; it does not synthesize expected results. SFT data has
separate validation, fingerprint, and split commands in the next section. For experiment records,
print a stable digest of the exact dataset bytes after schema validation:

```sh
gabby specialist dataset fingerprint agent ./specialist/evaluations/agent.jsonl
```

Record the reported SHA-256 together with the model identifier, provider configuration, and
evaluation command. Reformatting JSONL changes the digest even if the parsed cases remain equivalent.

## Prepare conversational SFT data

The dataset validator accepts bounded JSONL conversations in the
[Hugging Face TRL conversational SFT format](https://huggingface.co/docs/trl/en/dataset_formats).
Each row may have a unique `id` and must contain a `messages` array with an optional leading system
message, alternating user/assistant messages, and a final assistant response:

```jsonl
{"id":"refund-example","messages":[{"role":"system","content":"Answer using the policy."},{"role":"user","content":"When will my refund arrive?"},{"role":"assistant","content":"Most refunds arrive within five business days."}]}
```

Validate the schema and fingerprint the exact file bytes before recording a dataset revision:

```sh
gabby specialist dataset validate sft ./specialist/finetuning/sft.jsonl
gabby specialist dataset fingerprint sft ./specialist/finetuning/sft.jsonl
gabby specialist dataset split sft ./specialist/finetuning/sft.jsonl \
  --output-dir ./specialist/finetuning/split \
  --validation-fraction 0.1 \
  --seed 42
```

The split command writes `train.jsonl`, `validation.jsonl`, and `manifest.json` into a new
directory, refusing to overwrite an existing path. A fixed seed and content-based grouping keep
identical conversations in the same partition; the actual validation fraction can therefore differ
slightly from the requested value. The manifest records the source and output SHA-256 digests and
split parameters.

These commands validate and split ordinary text conversations. They do not tokenize examples,
check model chat-template compatibility, or start a training job. Tool-call and multimodal datasets
are not accepted by this schema.

## Describe an SFT/LoRA job

The generated project includes `finetuning/training.yaml`, a version-1 declarative config with a
LoRA starter and paths to the split datasets. Replace the foundation model placeholder, split the
dataset, and validate the training configuration:

```sh
gabby specialist finetune validate ./specialist/finetuning/training.yaml
```

The config captures model ID/revision/dtype, dataset files, output directory, training
hyperparameters (including optional gradient checkpointing), and PEFT LoRA settings (`r`,
`lora_alpha`, `lora_dropout`, and target modules). Change `method` to
`qlora` to opt into 4-bit quantization; its optional `quantization` block supports NF4/FP4, double
quantization, and compute dtype. Training fields follow common
[TRL SFTTrainer settings](https://huggingface.co/docs/trl/sft_trainer). See the
[PEFT LoRA configuration](https://huggingface.co/docs/peft/package_reference/lora) and
[quantization guide](https://huggingface.co/docs/peft/developer_guides/quantization) for
model-specific details.

To train locally, install the optional framework set and invoke the explicit training command:

```sh
uv pip install -e '.[finetuning]'
gabby specialist finetune train ./specialist/finetuning/training.yaml
```

For QLoRA, install `uv pip install -e '.[qlora]'` instead. The runner loads the existing model,
applies a PEFT LoRA adapter, evaluates the validation split at each epoch, and saves the adapter,
tokenizer, metrics, trainer state, dataset fingerprints, and checkpoints under `output_dir`. It
never uploads to a model hub or enables third-party experiment tracking. A new run requires a new
output directory. Hub authentication and model access follow the local Hugging Face tooling.

To resume, pass a trusted `checkpoint-N` directly inside that run's configured output directory:

```sh
gabby specialist finetune train ./specialist/finetuning/training.yaml \
  --resume-from-checkpoint ./specialist/finetuning/output/checkpoint-100
```

The runner verifies the checkpoint files and compares `training-run.json` against the current
config, dataset fingerprints, and installed framework versions before asking TRL to resume. This
manifest is written by new runs; older output folders without it cannot be resumed through this
command. Keep the original config/data and use only checkpoints you trust; the optimizer state is
loaded by the training framework. Completed outputs cannot be resumed in place—choose a new output
directory for a new run.

Inspect a finished adapter without loading the base model or reading tensor contents:

```sh
gabby specialist adapter inspect ./specialist/finetuning/output
```

The report checks the local PEFT LoRA config and presence of one supported weight file, fingerprints
the weight bytes, and checks recorded training provenance against the PEFT base-model metadata when
available. It does not deserialize `.bin` weights, load a model, verify licensing, or prove that
the adapter works with a particular base-model checkout. PEFT artifacts contain adapter weights
and config rather than the full foundation model; keep the recorded base model available when
using an adapter. See the [PEFT checkpoint format](https://huggingface.co/docs/peft/main/en/developer_guides/checkpoint).

Validation is offline: it checks the YAML schema and both SFT datasets, then reports their exact
digests. It does not resolve or download the model, verify licensing or chat templates, inspect GPU
VRAM, or launch Transformers/TRL training. Preflight reports local resources but cannot establish
that a specific model will fit; check model access, terms, template compatibility, and hardware
requirements before starting a run.

Inspect the local environment before preparing a training run:

```sh
gabby specialist finetune preflight ./specialist/finetuning/training.yaml
```

Preflight reports installed versions of the local training packages, detected CPU/CUDA/MPS devices,
CUDA device memory when available, host memory when the operating system exposes it, and free space
at the configured output directory (or its nearest existing parent). It does not install packages,
contact a model hub, load model weights, or start training. `model_fit_confirmed` is always false:
the model's size, architecture, kernels, sequence-length activations, and runtime overhead are not
known from local hardware inspection alone.

## Add local knowledge

Index supported text and documentation files into a local SQLite FTS5 store, then connect that store
to the agent's `knowledge` configuration:

```sh
gabby knowledge ingest ./specialist/knowledge \
  --database ./.gabby/specialist.db
gabby knowledge status --database ./.gabby/specialist.db
gabby validate ./specialist/agent.yaml \
  --knowledge-db ./.gabby/specialist.db
gabby run ./specialist/agent.yaml "Answer using the indexed material" \
  --knowledge-db ./.gabby/specialist.db
```

Supported ingestion formats, bounds, metadata, and retrieval behavior are documented in the
[knowledge guide](README_GUIDE.md#knowledge-and-retrieval). `knowledge status` prints
machine-readable totals and per-source document and generation counts; it does not modify the
index. SQLite is a local single-host option.
The default paragraph chunker needs no extra dependencies. To use LlamaIndex's sentence-aware
token chunker, install `gabby-ai[llama-index]` and pass `--chunker llamaindex` to `knowledge ingest`;
the ingestion report records the strategy and configured chunk sizes.
For embeddings or external vector databases, use the documented provider and store interfaces.
Adding or updating knowledge does not require model training; knowledge stores remain independent
of model-provider and fine-tuning choices.

Use named knowledge bases when a project needs independent corpora or chunking settings. Each name
has its own source directory, backend configuration, and retrieval evaluation target; the catalog
is independent of the selected model:

```sh
gabby knowledge base init product-docs --root ./knowledge/product
gabby knowledge base init support-policy --root ./knowledge/support \
  --chunker llamaindex --chunk-size 512 --chunk-overlap 64
gabby knowledge base list
gabby knowledge base ingest product-docs
gabby knowledge base search product-docs "refund window"
gabby knowledge base evaluate product-docs --dataset ./evaluations/product-retrieval.jsonl
gabby knowledge base delete product-docs retired-policy.md
gabby run ./specialist/agent.yaml "Answer using product documentation" \
  --knowledge-base product-docs
```

The default catalog is `./.gabby/knowledge-bases`. `show NAME` displays the configuration;
`forget NAME` removes the catalog entry but never deletes the source directory or indexed data.
SQLite FTS5 is built in. Install a store plugin that declares a `gabby.knowledge_backends` Python
entry point to add a remote backend; its synchronous factory accepts a `KnowledgeBaseDefinition`
and returns a `KnowledgeStore` implementing `retrieve`, `ingest`, `replace_source`, and
`delete_source`:

```toml
[project.entry-points."gabby.knowledge_backends"]
company_search = "company_gabby:make_knowledge_store"
```

```json
{"endpoint":"https://search.example.invalid","collection":"product-docs","api_key_env":"COMPANY_SEARCH_TOKEN"}
```

```sh
gabby knowledge base backends
gabby knowledge base init product-docs --root ./knowledge/product \
  --backend company_search --backend-config ./knowledge-backend.json
gabby knowledge base ingest product-docs
gabby run ./specialist/agent.yaml "Answer using product documentation" \
  --knowledge-base product-docs
```

Backend settings are stored in the local catalog, so store only non-secret values and environment
variable names such as `api_key_env`; put the credential itself in the host environment. Installed
plugins are trusted Python code and are imported when their backend is used. A backend may expose an
optional `summary()` method for `knowledge base status`; without it, status identifies the backend
and reports that no summary is available. Provider/model choice remains independent from the
knowledge backend. Host integrations can also pass custom `FileParser` and `TextChunker`
implementations to `FileIngestor` for additional source formats and connector-managed ingestion.

## Check local readiness

Run a local configuration check before a model call:

```sh
gabby specialist doctor ./specialist/agent.yaml
```

The command reports the configured provider and model, checks whether the configured credential
environment variable is present without displaying its value, and returns a nonzero status when
the model identifier is still a starter placeholder or the configured credential is unset. It does
not make a network request, prove that the key is accepted, or check model license, provider quota,
hardware, or remote service health.

## Evaluate changes

Keep representative requests in a version-controlled JSONL dataset, run retrieval evaluation for
ranking changes, and run agent evaluation for end-to-end behavior:

```sh
gabby knowledge evaluate --dataset ./specialist/retrieval.jsonl \
  --database ./.gabby/specialist.db
gabby evaluate ./specialist/agent.yaml \
  --dataset ./specialist/evaluation.jsonl \
  --baseline ./specialist/baseline.json \
  --max-regression 0.05 \
  --knowledge-db ./.gabby/specialist.db
```

Evaluation results are evidence for the tested dataset and configuration, not a guarantee of
general answer quality, faithfulness, or production readiness. Compare runs using the same dataset
and record provider/model revisions and configuration alongside the results.

To run one end-to-end dataset against several configurations, create a comparison manifest. Paths
are relative to the manifest; each variant can point to a different agent definition and optionally
select a named knowledge base or SQLite database. Keep the cases, provider/model revisions, and
index snapshots fixed when you want an interpretable comparison:

```yaml
format: gabby-evaluation-comparison/v1
dataset: ./evaluation.jsonl
retrieval_dataset: ./retrieval.jsonl
repeat: 2
variants:
  - id: base
    agent: ./base-agent.yaml
  - id: rag
    agent: ./base-agent.yaml
    knowledge_base: product-docs
  - id: fine-tuned
    agent: ./fine-tuned-agent.yaml
  - id: fine-tuned-rag
    agent: ./fine-tuned-agent.yaml
    knowledge_base: product-docs
```

Run the matrix and save its machine-readable report:

```sh
gabby compare ./comparison.yaml --output ./comparison-report.json
```

The report includes the golden dataset SHA-256, per-variant pass rate and delta against the first
variant, consistency, errors, latency, tokens, and (when a retrieval dataset and knowledge database
are both supplied) source-ranking precision, recall, reciprocal rank, and NDCG. Evaluation cases
can also include human-reviewed `expected_citations` source labels. The agent must emit each as
`[source:LABEL]`, and that label must be present in the run's retrieval trace; reports summarize
citation precision and recall and fail cases with missing, unexpected, or not-retrieved citations.
These labels provide auditable support evidence, not an automatic semantic judgment of every claim.
A failed case in any variant returns a nonzero exit status after all variants are reported.
Comparison executes each configured agent as-is; a fine-tuned variant is still one model
configuration, optionally paired with the same model's knowledge base.

Use a labeled retrieval dataset to compare chunk size, overlap, and retrieval depth (`top-k`)
candidates. Each chunking pair is ingested into an isolated temporary index, then its `top-k`
values are measured against the same judgments. This does not alter the active SQLite database;
review the ranked report and selected config before applying the chunking values when you next
ingest the knowledge sources:

```sh
gabby knowledge optimize ./specialist/knowledge \
  --dataset ./specialist/evaluations/retrieval.jsonl \
  --chunker paragraph \
  --chunk-sizes 256 512 1024 \
  --chunk-overlaps 0 64 \
  --top-k 3 5 10 \
  --output ./.gabby/chunk-optimization.json
```

This first-party sweep measures chunking and retrieval-depth configurations against the supplied
judgments, with a combined limit of 64 candidates. The selected config and candidate reports
include evaluation scores and indexing/evaluation timings. It is not the full AutoRAG experiment
runner: embedding, reranking, and query-transformation candidate orchestration remain future work.

### Run the upstream AutoRAG search-space optimizer

For full embedding/retrieval/reranking/query-expansion search spaces, install the upstream AutoRAG
CLI separately and prepare its QA/corpus Parquet data and experiment YAML using its
[setup and configuration guide](https://pypi.org/project/AutoRAG/). Gabby forwards arguments to the
`autorag` executable without a shell and does not add AutoRAG's framework/deep-learning dependencies
to the core package:

```sh
gabby knowledge autorag evaluate \
  --config ./specialist/autorag.yaml \
  --qa-data ./specialist/autorag/qa.parquet \
  --corpus-data ./specialist/autorag/corpus.parquet \
  --project-dir ./.gabby/autorag/product-docs
gabby knowledge autorag summary ./.gabby/autorag/product-docs/0/summary.csv
gabby knowledge autorag extract-best \
  --trial-path ./.gabby/autorag/product-docs/0 \
  --output-path ./specialist/rag-selected.yaml
```

AutoRAG owns the candidate search and its metrics/configuration. `summary` converts a bounded
`summary.csv` into JSON without changing metric values. Keep the selected config and its evaluation
artifacts with the specialist version; use a separate project directory for independent runs.

## Version and package a specialist

`gabby specialist init --project` now creates a `specialist.yaml` manifest alongside the agent,
knowledge and evaluation starters. The manifest has its own format version and specialist SemVer;
it references a single agent/model and can list multiple knowledge bases independently of that
model. Knowledge entries record a backend/reference and optional embedding and retrieval settings.
Evaluation datasets are validated against their declared kind.

Validate the manifest and create/inspect a deterministic, checksummed `.gabsp` archive:

```sh
gabby specialist package validate ./specialist/specialist.yaml
gabby specialist package pack ./specialist/specialist.yaml \
  --output ./dist/customer-support.gabsp
gabby specialist package inspect ./dist/customer-support.gabsp
```

The archive contains the manifest, referenced `agent.yaml`, and evaluation datasets. Foundation
weights, PEFT adapter weights, and knowledge-base data remain external, avoiding a second copy of
large or deployment-owned artifacts. Resolve those references and provide credentials at the
deployment host. Resolve the manifest or checksummed `.gabsp` archive directly for a stateless run.
The CLI resolves each `knowledge_bases[].uri` as a named catalog entry and checks that its backend
matches the manifest:

```sh
gabby specialist run ./specialist/specialist.yaml \
  "Answer using the product documentation" \
  --knowledge-base-catalog ./.gabby/knowledge-bases
```

The Python API accepts an explicit resolver so an application can map package references to its
own local or remote stores without a global registry or session state:

```python
from gabby import create_knowledge_store, load_knowledge_base, resolve_specialist

def resolve_reference(reference):
    base = load_knowledge_base(reference.uri)
    if base.backend != reference.backend:
        raise ValueError("specialist backend does not match the configured knowledge base")
    return create_knowledge_store(base)

specialist = resolve_specialist(
    "./dist/customer-support.gabsp", knowledge_resolver=resolve_reference
)
with specialist:
    result = specialist.agent.run("Answer using the product documentation")
```

The resolver applies the packaged model, policy, persona, verification, environment, and tools
from `agent.yaml`; it combines resolved knowledge retrievers in stable round-robin order. A custom
resolver receives each reference's backend, URI, embedding settings, and retrieval settings. The
checksummed `.gabsp` archive is materialized in a temporary directory and removed when the
`ResolvedSpecialist` context closes; use `async with` and `await specialist.agent.arun(...)` in an
async host. Injected retrievers remain owned by the host. Package signatures and publisher
authentication are not provided.

## Current support and planned integrations

| Goal area | Available today | Not yet supplied as a first-party workflow |
| --- | --- | --- |
| Knowledge integration | Bounded local file ingestion, named independent SQLite FTS5 knowledge bases, per-base LlamaIndex sentence chunking, pluggable retrievers/vector stores, embedding providers, retrieval evaluation | LlamaIndex connector/catalog integration and managed lifecycle for remote/vector-store knowledge bases |
| RAG optimization | Retrieval and embedding evaluation, measured local chunk-size/overlap/top-k sweeps, and an optional upstream AutoRAG CLI bridge for configured search-space evaluation and best-config export | A unified Gabby-native search-space schema across local and remote providers |
| Fine-tuning | Host-configured inference, bounded SFT validation/fingerprinting and splits, versioned SFT/LoRA/QLoRA config validation, local environment preflight, optional local SFT LoRA/QLoRA training with checkpoint resume, read-only adapter inspection, and local text-only PEFT adapter inference | Adapter merging, tool-calling inference for local adapters, and model-specific hardware-fit estimation |
| Packaging | Versioned specialist manifests, stateless runtime resolution of one agent/model plus explicit knowledge references, and checksummed `.gabsp` archives for transport; signed skill packages | Publisher authentication for specialist archives |

`huggingface_peft` loads a trusted local LoRA adapter with its declared base model for text-only
inference. It requires the optional `finetuning` dependencies and safetensors adapter weights; it
does not support local tool calls or adapter merging. Fine-tuning applies to one existing foundation
model per run; foundation-model training from scratch and architecture changes are outside the
supported workflow. Framework integrations should remain optional and replaceable, with evaluation
evidence attached to any optimization recommendation.

## CLI map

- `gabby specialist init`: create a specialist-oriented agent definition.
- `gabby specialist init --project`: scaffold a project directory with evaluation starters.
- `gabby specialist dataset validate agent|retrieval|sft PATH`: validate evaluation or conversational SFT data.
- `gabby specialist dataset fingerprint agent|retrieval|sft PATH`: validate and identify exact dataset bytes.
- `gabby specialist dataset split sft PATH --output-dir DIR`: create reproducible train/validation JSONL files and a manifest.
- `gabby specialist finetune validate CONFIG.yaml`: validate an offline SFT/LoRA/QLoRA job config and its datasets.
- `gabby specialist finetune preflight CONFIG.yaml`: inspect local fine-tuning dependencies and available resources without loading a model or starting training.
- `gabby specialist finetune train CONFIG.yaml [--resume-from-checkpoint DIR]`: train an SFT LoRA/QLoRA adapter locally or resume a trusted compatible checkpoint using the optional Hugging Face training extras.
- `gabby specialist adapter inspect DIR`: inspect and fingerprint a local PEFT LoRA adapter bundle without loading model weights.
- `gabby specialist package validate MANIFEST.yaml`, `pack MANIFEST.yaml --output FILE.gabsp`, and `inspect FILE.gabsp`: validate, create, or inspect a versioned specialist configuration bundle.
- `gabby specialist run MANIFEST.yaml INPUT`: resolve model/governance configuration and host-owned knowledge references, then run one stateless task.
- `gabby specialist doctor AGENT.yaml`: check local model configuration and credential presence.
- `gabby validate` and `gabby inspect`: check configuration and resolved resources.
- `gabby knowledge status|ingest|search|delete|evaluate|optimize`: inspect, manage, and evaluate a
  local knowledge store and compare measured chunking and retrieval-depth candidates.
- `gabby knowledge base init|list|show|ingest|status|search|delete|evaluate|forget`: manage independent,
  named local knowledge bases without tying them to a model provider.
- `gabby knowledge autorag evaluate|summary|extract-best`: run upstream AutoRAG optimization,
  inspect its bounded summary, and export the selected pipeline config.
- `gabby embeddings evaluate`: evaluate configured embedding behavior on a dataset.
- `gabby evaluate`: run end-to-end agent regression cases.
- `gabby skill`: package and manage reusable signed skills.

See the [full user guide](README_GUIDE.md), [feature catalog](FEATURES.md), and [architecture
decisions](architecture/adr/README.md) for details and implementation boundaries.
