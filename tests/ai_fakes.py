"""Test helpers for injecting a fake provider client at the gateway boundary."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from app.services.ai_model_gateway import AIModelGateway, set_ai_gateway
from app.settings import get_settings


def chat_completion(content: str | dict[str, Any], *, usage=None):
    if not isinstance(content, str):
        content = json.dumps(content)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=usage
        or SimpleNamespace(prompt_tokens=2, completion_tokens=3, total_tokens=5),
    )


class FakeChatClient:
    def __init__(self, content: str | dict[str, Any] | None = None, *, error: Exception | None = None):
        self.requests: list[dict[str, Any]] = []
        self._content = "{}" if content is None else content
        self._error = error
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self._error is not None:
            raise self._error
        return chat_completion(self._content)


class FakeEmbeddingClient:
    def __init__(
        self,
        vectors: list[list[float]] | None = None,
        *,
        error: Exception | None = None,
        side_effect=None,
    ):
        self.requests: list[dict[str, Any]] = []
        self._vectors = vectors
        self._error = error
        self._side_effect = list(side_effect) if side_effect is not None else None
        self.embeddings = SimpleNamespace(create=self.create)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **_k: chat_completion("{}")))

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self._error is not None:
            raise self._error
        if self._side_effect is not None:
            result = self._side_effect.pop(0)
            if isinstance(result, Exception):
                raise result
            vectors = result
        else:
            texts = kwargs.get("input")
            if isinstance(texts, str):
                texts = [texts]
            if self._vectors is not None:
                vectors = self._vectors
            else:
                dim = get_settings().openai_embedding_dimensions
                vectors = [[0.1] * dim for _ in texts]
        data = [
            SimpleNamespace(embedding=vector, index=index)
            for index, vector in enumerate(vectors)
        ]
        return SimpleNamespace(
            data=data,
            usage=SimpleNamespace(prompt_tokens=len(vectors), total_tokens=len(vectors)),
        )


def install_openai_client(client) -> AIModelGateway:
    gateway = AIModelGateway(get_settings(), client=client)
    set_ai_gateway(gateway)
    return gateway
