from collections.abc import Sequence

from app.services.ai_model_gateway import get_ai_gateway
from app.settings import get_settings


class EmbeddingService:
    @staticmethod
    def create_embeddings(
        texts: Sequence[str],
        *,
        timeout_seconds: float | None = None,
        gateway=None,
    ) -> list[list[float]]:
        resolved = gateway or get_ai_gateway()
        if timeout_seconds is None:
            timeout_seconds = get_settings().embedding_timeout_seconds
        return resolved.create_embeddings(
            texts,
            timeout_seconds=timeout_seconds,
        )

    @staticmethod
    def create_embedding(
        text: str,
        *,
        timeout_seconds: float | None = None,
        gateway=None,
    ) -> list[float]:
        resolved = gateway or get_ai_gateway()
        if timeout_seconds is None:
            timeout_seconds = get_settings().embedding_timeout_seconds
        return resolved.create_embedding(
            text,
            timeout_seconds=timeout_seconds,
        )
