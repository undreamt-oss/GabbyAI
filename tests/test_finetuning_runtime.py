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

"""Tests for opt-in local PEFT inference boundaries and lifecycle."""

from __future__ import annotations

import builtins
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from gabby.config import ConfigError
from gabby.finetuning_runtime import (
    HuggingFacePeftProvider,
    _CancellationStoppingCriteria,
    _normalize_messages,
    _read_training_revision,
)
from gabby.models import ModelError, ModelResponseSizeError


def _adapter(tmp_path: Path) -> Path:
    path = tmp_path / "adapter"
    path.mkdir()
    (path / "adapter_config.json").write_text(
        '{"peft_type":"LORA","base_model_name_or_path":"org/model",'
        '"revision":"resolved-revision","r":8,"lora_alpha":16}',
        encoding="utf-8",
    )
    (path / "adapter_model.safetensors").write_bytes(b"safetensors")
    return path


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"model_id": " "}, "base model identifier"),
        ({"model_id": "org/model", "revision": " "}, "revision must be"),
        ({"model_id": "org/model", "device_map": " "}, "device map string"),
        ({"model_id": "org/model", "token_env": "bad-key"}, "environment variable name"),
        ({"model_id": "org/model", "dtype": "int8"}, "model.dtype"),
        ({"model_id": "org/model", "max_new_tokens": 0}, "max_new_tokens"),
    ],
)
def test_provider_rejects_invalid_constructor_options(
    tmp_path: Path, kwargs: dict[str, object], message: str
) -> None:
    values: dict[str, Any] = {"model_id": "org/model", "adapter_path": _adapter(tmp_path)}
    values.update(kwargs)
    with pytest.raises(ConfigError, match=message):
        HuggingFacePeftProvider(**values)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"model": "wrong/model"}, "request model does not match"),
        ({"tools": [{"type": "function"}]}, "without tools"),
        ({"response_format": {"type": "json_object"}}, "constrained response formats"),
        ({"timeout_seconds": 0}, "timeout_seconds"),
        ({"temperature": -1}, "temperature"),
        ({"top_p": 1.5}, "top_p"),
        ({"seed": -1}, "seed"),
        ({"max_response_bytes": 0}, "max_response_bytes"),
        ({"messages": []}, "non-empty chat message list"),
        ({"messages": [{"role": "tool", "content": "no"}]}, "only text"),
    ],
)
async def test_provider_rejects_unsupported_or_invalid_completion_options(
    tmp_path: Path, overrides: dict[str, object], message: str
) -> None:
    provider = HuggingFacePeftProvider(model_id="org/model", adapter_path=_adapter(tmp_path))
    values: dict[str, Any] = {
        "messages": [{"role": "user", "content": "hello"}],
        "tools": [],
        "model": "org/model",
    }
    values.update(overrides)
    with pytest.raises(ModelError, match=message):
        await provider.complete(**values)


@pytest.mark.asyncio
async def test_provider_returns_bounded_text_and_closes_loaded_references(tmp_path: Path) -> None:
    provider = HuggingFacePeftProvider(model_id="org/model", adapter_path=_adapter(tmp_path))
    provider._generate = lambda *_args: ("answer", 4, 2)  # type: ignore[method-assign]

    response = await provider.complete(
        messages=[{"role": "user", "content": "hello"}],
        tools=[],
        model="org/model",
        top_p=0.9,
        temperature=0.7,
        seed=4,
    )

    assert response.content == "answer"
    assert response.usage == {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}
    with pytest.raises(ModelResponseSizeError):
        await provider.complete(
            messages=[{"role": "user", "content": "hello"}],
            tools=[],
            model="org/model",
            max_response_bytes=2,
        )
    provider._model = object()
    provider._tokenizer = object()
    await provider.aclose()
    assert provider._model is None and provider._tokenizer is None


def test_provider_load_reports_missing_optional_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = HuggingFacePeftProvider(model_id="org/model", adapter_path=_adapter(tmp_path))
    original_import = builtins.__import__

    def missing_training_package(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "torch":
            raise ImportError("torch is absent")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_training_package)
    with pytest.raises(ModelError, match=r"gabby-ai\[finetuning\]"):
        provider._load()


def test_provider_from_config_requires_adapter_and_accepts_pinned_adapter(tmp_path: Path) -> None:
    adapter = _adapter(tmp_path)
    with pytest.raises(ConfigError, match="model.adapter_path"):
        HuggingFacePeftProvider.from_config({"model": "org/model"})

    provider = HuggingFacePeftProvider.from_config(
        {"model": "org/model", "adapter_path": str(adapter), "max_new_tokens": 32}
    )
    assert provider.revision == "resolved-revision"
    assert provider.max_new_tokens == 32


def test_provider_generate_uses_chat_template_and_normalizes_errors(tmp_path: Path) -> None:
    provider = HuggingFacePeftProvider(model_id="org/model", adapter_path=_adapter(tmp_path))
    seen: dict[str, Any] = {}

    class Encoded(dict[str, Any]):
        device = "cpu"

        def to(self, _device: str) -> Encoded:
            return self

        def __getitem__(self, key: object) -> Any:
            if key == (0, slice(2, None)):
                return GeneratedIds()
            return super().__getitem__(cast(str, key))

    class GeneratedIds:
        shape = (1, 1)

    class Model:
        device = "cpu"

        def generate(self, **kwargs: Any) -> Encoded:
            seen.update(kwargs)
            return Encoded(input_ids=InputIds())

    class InputIds:
        shape = (1, 2)
        device = "cpu"

    class Tokenizer:
        pad_token_id = 7

        def apply_chat_template(self, messages: list[dict[str, str]], **kwargs: Any) -> Encoded:
            seen["messages"] = messages
            seen["template_options"] = kwargs
            return Encoded(input_ids=InputIds())

        def decode(self, _ids: GeneratedIds, *, skip_special_tokens: bool) -> str:
            assert skip_special_tokens
            return "generated"

    provider._model = Model()
    provider._tokenizer = Tokenizer()
    provider._torch = SimpleNamespace()
    result = provider._generate(
        [{"role": "user", "content": "hello"}],
        None,
        0.8,
        None,
        threading.Event(),
    )
    assert result == ("generated", 2, 1)
    assert seen["do_sample"] is True and seen["top_p"] == 0.8
    assert seen["messages"] == [{"role": "user", "content": "hello"}]

    provider._model = SimpleNamespace(
        device="cpu",
        generate=lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("private model details")),
    )
    with pytest.raises(ModelError, match="generation failed") as error:
        provider._generate(
            [{"role": "user", "content": "hello"}], None, None, None, threading.Event()
        )
    assert error.value.__cause__ is None


def test_provider_load_sanitizes_model_load_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys
    from types import ModuleType

    provider = HuggingFacePeftProvider(model_id="org/model", adapter_path=_adapter(tmp_path))
    monkeypatch.setitem(
        sys.modules, "torch", SimpleNamespace(float16="f16", bfloat16="bf16", float32="f32")
    )
    peft = ModuleType("peft")
    peft.PeftModel = SimpleNamespace(from_pretrained=lambda *_args, **_kwargs: object())  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "peft", peft)
    transformers = ModuleType("transformers")

    class ModelLoader:
        @staticmethod
        def from_pretrained(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("remote model detail")

    transformers.AutoModelForCausalLM = ModelLoader  # type: ignore[attr-defined]
    transformers.AutoTokenizer = ModelLoader  # type: ignore[attr-defined]
    transformers.StoppingCriteriaList = list  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    with pytest.raises(ModelError, match="could not be loaded") as error:
        provider._load()
    assert error.value.__cause__ is None


def test_training_revision_manifest_is_checked_and_stopping_criteria_is_batched(
    tmp_path: Path,
) -> None:
    adapter = _adapter(tmp_path)
    assert _read_training_revision(adapter, "org/model") is None
    (adapter / "training-run.json").write_text(
        '{"version":1,"config":{"model":{"id":"org/model"}},'
        '"base_model_resolved_revision":"resolved"}',
        encoding="utf-8",
    )
    assert _read_training_revision(adapter, "org/model") == "resolved"

    class FakeTorch:
        bool = "bool"

        @staticmethod
        def full(
            shape: tuple[int], value: builtins.bool, *, dtype: object, device: str
        ) -> tuple[object, ...]:
            return (shape, value, dtype, device)

    criterion = _CancellationStoppingCriteria(FakeTorch, threading.Event())
    assert criterion(type("Ids", (), {"shape": (2, 3), "device": "cpu"})(), None) == (
        (2,),
        False,
        "bool",
        "cpu",
    )


@pytest.mark.parametrize(
    "messages",
    [
        [],
        ["bad"],
        [{"role": "tool", "content": "tool output"}],
        [{"role": "user", "content": 3}],
    ],
)
def test_normalize_messages_rejects_non_text_or_unsupported_roles(messages: list[Any]) -> None:
    with pytest.raises(ModelError):
        _normalize_messages(messages)
