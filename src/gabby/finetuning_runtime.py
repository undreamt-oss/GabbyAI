# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Copyright 2026-present Gabby Contributors.

"""Opt-in local Transformers inference with a trusted PEFT LoRA adapter."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import stat
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .config import ConfigError, validate_model_credentials
from .finetuning_adapter import FineTuningAdapterError, inspect_finetuning_adapter
from .models import ModelError, ModelResponse, ModelResponseSizeError

_MAX_LOCAL_GENERATION_TOKENS = 8192
_MAX_RUN_MANIFEST_BYTES = 1024 * 1024
_SUPPORTED_DTYPES = frozenset({"auto", "float16", "bfloat16", "float32"})


class HuggingFacePeftProvider:
    """Load a local LoRA adapter on its declared base model for text-only inference.

    The optional training dependencies are imported only on first use. Adapter metadata is
    inspected before any model download, and only safetensors adapter weights are loaded.
    Generation is serialized per provider because a single in-memory model is not assumed to be
    safe for concurrent calls.
    """

    name = "huggingface_peft"

    def __init__(
        self,
        *,
        model_id: str,
        adapter_path: str | Path,
        revision: str | None = None,
        device_map: str = "auto",
        dtype: str = "auto",
        max_new_tokens: int = 512,
        token_env: str = "HF_TOKEN",
    ) -> None:
        if not isinstance(model_id, str) or not model_id.strip():
            raise ConfigError("model.model must be a non-empty base model identifier")
        if revision is not None and (not isinstance(revision, str) or not revision.strip()):
            raise ConfigError("model.revision must be a non-empty string when provided")
        if not isinstance(device_map, str) or not device_map.strip():
            raise ConfigError("model.device_map must be a non-empty device map string")
        if not isinstance(token_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env):
            raise ConfigError("model.api_key_env must be an environment variable name")
        if not isinstance(dtype, str) or dtype not in _SUPPORTED_DTYPES:
            raise ConfigError("model.dtype must be auto, float16, bfloat16, or float32")
        if (
            isinstance(max_new_tokens, bool)
            or not isinstance(max_new_tokens, int)
            or not 1 <= max_new_tokens <= _MAX_LOCAL_GENERATION_TOKENS
        ):
            raise ConfigError(
                f"model.max_new_tokens must be from 1 through {_MAX_LOCAL_GENERATION_TOKENS}"
            )
        try:
            inspection = inspect_finetuning_adapter(adapter_path)
        except FineTuningAdapterError as exc:
            raise ConfigError(f"model.adapter_path is not a valid PEFT adapter: {exc}") from None
        if inspection.base_model_id != model_id:
            raise ConfigError("model.model must match the PEFT adapter's declared base model")
        if inspection.weight_file != "adapter_model.safetensors":
            raise ConfigError("local runtime requires adapter_model.safetensors")
        manifest_revision = _read_training_revision(inspection.adapter_dir, model_id)
        recorded_revision = manifest_revision or inspection.base_model_revision
        if revision is not None and recorded_revision is not None and revision != recorded_revision:
            raise ConfigError("model.revision must match the PEFT adapter's base-model revision")
        resolved_revision = revision or recorded_revision
        if resolved_revision is None:
            raise ConfigError(
                "adapter has no pinned base-model revision; set model.revision explicitly"
            )

        self.model_id = model_id
        self.adapter_path = inspection.adapter_dir
        self.revision = resolved_revision
        self.device_map = device_map
        self.dtype = dtype
        self.max_new_tokens = max_new_tokens
        self.token_env = token_env
        self._model: Any | None = None
        self._tokenizer: Any | None = None
        self._torch: Any | None = None
        self._stopping_criteria_list: Any | None = None
        self._generation_lock = threading.Lock()

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> HuggingFacePeftProvider:
        """Construct from an agent model mapping without loading framework dependencies."""
        validate_model_credentials(config, provider="huggingface_peft")
        adapter_path = config.get("adapter_path")
        if not isinstance(adapter_path, str) or not adapter_path.strip():
            raise ConfigError("model.adapter_path is required for provider huggingface_peft")
        revision = config.get("revision")
        if revision is not None and (not isinstance(revision, str) or not revision.strip()):
            raise ConfigError("model.revision must be a non-empty string when provided")
        device_map = config.get("device_map", "auto")
        dtype = config.get("dtype", "auto")
        max_new_tokens = config.get("max_new_tokens", 512)
        return cls(
            model_id=config.get("model", ""),
            adapter_path=adapter_path,
            revision=revision,
            device_map=device_map,
            dtype=dtype,
            max_new_tokens=max_new_tokens,
            token_env=config.get("api_key_env", "HF_TOKEN"),
        )

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        temperature: float | None = None,
        top_p: float | None = None,
        seed: int | None = None,
        timeout_seconds: float = 120,
        max_response_bytes: int = 4 * 1024 * 1024,
        response_format: Mapping[str, Any] | None = None,
    ) -> ModelResponse:
        """Generate one bounded text completion; tool and constrained JSON modes are unsupported."""
        if model != self.model_id:
            raise ModelError("request model does not match the loaded PEFT base model")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ModelError("timeout_seconds must be a finite positive number")
        if tools:
            raise ModelError(
                "local PEFT inference currently supports text-only agents without tools"
            )
        if response_format is not None:
            raise ModelError("local PEFT inference does not support constrained response formats")
        if temperature is not None and (
            isinstance(temperature, bool)
            or not isinstance(temperature, (int, float))
            or not math.isfinite(temperature)
            or temperature < 0
        ):
            raise ModelError("temperature must be a finite non-negative number")
        if top_p is not None and (
            isinstance(top_p, bool)
            or not isinstance(top_p, (int, float))
            or not math.isfinite(top_p)
            or not 0 <= top_p <= 1
        ):
            raise ModelError("top_p must be a finite number from 0 through 1")
        if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or seed < 0):
            raise ModelError("seed must be a non-negative integer")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or max_response_bytes < 1
        ):
            raise ModelError("max_response_bytes must be a positive integer")
        normalized_messages = _normalize_messages(messages)
        cancellation = threading.Event()
        generation = asyncio.create_task(
            asyncio.to_thread(
                self._generate,
                normalized_messages,
                temperature,
                top_p,
                seed,
                cancellation,
            )
        )
        try:
            content, prompt_tokens, completion_tokens = await asyncio.wait_for(
                generation, timeout=timeout_seconds
            )
        except BaseException:
            cancellation.set()
            raise
        if len(content.encode("utf-8")) > max_response_bytes:
            raise ModelResponseSizeError("local PEFT completion exceeded max_response_bytes")
        return ModelResponse(
            content=content,
            usage={
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        )

    def _generate(
        self,
        messages: list[dict[str, str]],
        temperature: float | None,
        top_p: float | None,
        seed: int | None,
        cancellation: threading.Event,
    ) -> tuple[str, int, int]:
        with self._generation_lock:
            self._load()
            if cancellation.is_set():
                return "", 0, 0
            assert self._model is not None
            assert self._tokenizer is not None
            assert self._torch is not None
            try:
                encoded = self._tokenizer.apply_chat_template(
                    messages,
                    add_generation_prompt=True,
                    return_tensors="pt",
                    return_dict=True,
                )
                encoded = encoded.to(self._model.device)
                input_ids = encoded["input_ids"]
                prompt_tokens = int(input_ids.shape[-1])
                options: dict[str, Any] = {
                    "max_new_tokens": self.max_new_tokens,
                    "do_sample": (temperature is not None and temperature > 0) or top_p is not None,
                    "pad_token_id": self._tokenizer.pad_token_id,
                }
                if options["do_sample"]:
                    if temperature is not None and temperature > 0:
                        options["temperature"] = temperature
                    if top_p is not None:
                        options["top_p"] = top_p
                if seed is not None:
                    generator = self._torch.Generator(device=input_ids.device)
                    generator.manual_seed(seed)
                    options["generator"] = generator
                if self._stopping_criteria_list is not None:
                    options["stopping_criteria"] = self._stopping_criteria_list(
                        [_CancellationStoppingCriteria(self._torch, cancellation)]
                    )
                output_ids = self._model.generate(**encoded, **options)
                generated_ids = output_ids[0, prompt_tokens:]
                content = self._tokenizer.decode(generated_ids, skip_special_tokens=True)
                return content, prompt_tokens, int(generated_ids.shape[-1])
            except ModelError:
                raise
            except Exception:
                raise ModelError("local PEFT generation failed") from None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from peft import PeftModel
            from transformers import AutoModelForCausalLM, AutoTokenizer, StoppingCriteriaList

            dtype = {
                "auto": "auto",
                "float16": torch.float16,
                "bfloat16": torch.bfloat16,
                "float32": torch.float32,
            }[self.dtype]
            token = os.environ.get(self.token_env)
            tokenizer = AutoTokenizer.from_pretrained(
                self.model_id,
                revision=self.revision,
                trust_remote_code=False,
                token=token,
            )
            base_model = AutoModelForCausalLM.from_pretrained(
                self.model_id,
                revision=self.revision,
                torch_dtype=dtype,
                device_map=self.device_map,
                trust_remote_code=False,
                token=token,
            )
            model = PeftModel.from_pretrained(
                base_model,
                str(self.adapter_path),
                is_trainable=False,
                use_safetensors=True,
            )
            model.eval()
            self._torch = torch
            self._tokenizer = tokenizer
            self._model = model
            self._stopping_criteria_list = StoppingCriteriaList
        except ImportError:
            raise ModelError(
                "local PEFT inference requires `pip install 'gabby-ai[finetuning]'`"
            ) from None
        except Exception:
            raise ModelError(
                "local Hugging Face base model or PEFT adapter could not be loaded"
            ) from None

    async def aclose(self) -> None:
        """Release references to the loaded model and tokenizer."""
        await asyncio.to_thread(self._generation_lock.acquire)
        try:
            self._model = None
            self._tokenizer = None
            self._torch = None
            self._stopping_criteria_list = None
        finally:
            self._generation_lock.release()


def _normalize_messages(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not isinstance(messages, list) or not messages:
        raise ModelError("local PEFT inference requires a non-empty chat message list")
    normalized: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise ModelError("local PEFT inference received a malformed chat message")
        role = message.get("role")
        content = message.get("content")
        if (
            not isinstance(role, str)
            or role not in {"system", "user", "assistant"}
            or not isinstance(content, str)
        ):
            raise ModelError(
                "local PEFT inference supports only text system/user/assistant messages"
            )
        normalized.append({"role": role, "content": content})
    return normalized


def _read_training_revision(adapter_dir: Path, model_id: str) -> str | None:
    """Read the resolved base-model revision from a Gabby training run manifest, if present."""
    path = adapter_dir / "training-run.json"
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise ConfigError("adapter training manifest is unavailable") from None
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_RUN_MANIFEST_BYTES:
        raise ConfigError("adapter training manifest must be a bounded regular file")
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_RUN_MANIFEST_BYTES + 1)
        if len(raw) > _MAX_RUN_MANIFEST_BYTES:
            raise ConfigError("adapter training manifest exceeds its size limit")
        manifest = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except ConfigError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ConfigError("adapter training manifest is invalid") from None
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("version")) is not int
        or manifest.get("version") != 1
    ):
        raise ConfigError("adapter training manifest has an unsupported format")
    config = manifest.get("config")
    saved_model = config.get("model") if isinstance(config, dict) else None
    if not isinstance(saved_model, dict) or saved_model.get("id") != model_id:
        raise ConfigError("adapter training manifest does not match the configured base model")
    revision = manifest.get("base_model_resolved_revision")
    if revision is not None and (
        not isinstance(revision, str) or not revision.strip() or len(revision) > 512
    ):
        raise ConfigError("adapter training manifest has an invalid resolved model revision")
    return revision


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("adapter training manifest contains duplicate JSON keys")
        result[key] = value
    return result


class _CancellationStoppingCriteria:
    """Ask Transformers to end generation when the awaiting request is cancelled."""

    def __init__(self, torch: Any, cancellation: threading.Event) -> None:
        self._torch = torch
        self._cancellation = cancellation

    def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> Any:
        del scores, kwargs
        return self._torch.full(
            (input_ids.shape[0],),
            self._cancellation.is_set(),
            dtype=self._torch.bool,
            device=input_ids.device,
        )
