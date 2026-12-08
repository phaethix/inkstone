"""Optional embedding backend for scene knowledge.

Keyword retrieval is the default and needs no network. This module makes the
already-existing ``KnowledgeStore.search(embed=...)`` hook usable by the CLI and
the director with an explicit, operator-configured OpenAI-compatible
``/embeddings`` endpoint. Nothing here runs unless the environment says so:

    INKSTONE_KNOWLEDGE_EMBEDDINGS=1
    INKSTONE_EMBEDDINGS_BASE_URL=https://host/v1
    INKSTONE_EMBEDDINGS_MODEL=text-embedding-...
    INKSTONE_EMBEDDINGS_API_KEY=...        # optional for a local server

No default endpoint, model or key is invented. A missing key is allowed for a
local server; a missing base URL or model is a configuration error, not a silent
keyword fallback. The caller decides how to report a failed request.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass

import requests

ENV_EMBEDDINGS = "INKSTONE_KNOWLEDGE_EMBEDDINGS"
ENV_BASE_URL = "INKSTONE_EMBEDDINGS_BASE_URL"
ENV_MODEL = "INKSTONE_EMBEDDINGS_MODEL"
ENV_API_KEY = "INKSTONE_EMBEDDINGS_API_KEY"
ENV_TIMEOUT = "INKSTONE_EMBEDDINGS_TIMEOUT"
DEFAULT_TIMEOUT = 20.0


class EmbeddingError(RuntimeError):
    """The optional embedding backend is misconfigured or returned no vector."""


@dataclass(frozen=True)
class EmbeddingSettings:
    """Resolved optional backend settings. Secrets stay out of reprs/logs."""

    base_url: str
    model: str
    api_key: str = ""
    timeout: float = DEFAULT_TIMEOUT

    @property
    def endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/embeddings"):
            return base
        return f"{base}/embeddings"

    def public_dict(self) -> dict[str, str | float]:
        """The non-secret fields for status output and docs."""
        return {"base_url": self.base_url, "model": self.model, "timeout": self.timeout}


def _enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def settings_from_env(environ: dict[str, str] | None = None) -> EmbeddingSettings | None:
    """Return settings only when explicitly enabled; raise on an incomplete config."""
    env = os.environ if environ is None else environ
    if not _enabled(env.get(ENV_EMBEDDINGS)):
        return None
    base_url = (env.get(ENV_BASE_URL) or "").strip()
    model = (env.get(ENV_MODEL) or "").strip()
    if not base_url:
        raise EmbeddingError(f"{ENV_EMBEDDINGS}=1 needs {ENV_BASE_URL}")
    if not model:
        raise EmbeddingError(f"{ENV_EMBEDDINGS}=1 needs {ENV_MODEL}")
    raw_timeout = (env.get(ENV_TIMEOUT) or "").strip()
    try:
        timeout = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT
    except ValueError as exc:
        raise EmbeddingError(f"{ENV_TIMEOUT} must be a number, got {raw_timeout!r}") from exc
    if timeout <= 0:
        raise EmbeddingError(f"{ENV_TIMEOUT} must be > 0")
    return EmbeddingSettings(
        base_url=base_url,
        model=model,
        api_key=(env.get(ENV_API_KEY) or "").strip(),
        timeout=timeout,
    )


class OpenAICompatibleEmbedder:
    """Call an OpenAI-compatible ``POST /embeddings`` endpoint."""

    def __init__(self, settings: EmbeddingSettings) -> None:
        self.settings = settings
        self.model = settings.model

    def __call__(self, text: str) -> Sequence[float]:
        headers = {"Content-Type": "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        try:
            response = requests.post(
                self.settings.endpoint,
                json={"model": self.settings.model, "input": text},
                headers=headers,
                timeout=self.settings.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise EmbeddingError(f"embedding request failed: {exc}") from exc
        except ValueError as exc:
            raise EmbeddingError("embedding endpoint returned non-JSON") from exc
        vector = _vector_from_payload(payload)
        if vector is None:
            raise EmbeddingError("embedding endpoint returned no usable vector")
        return vector


def _vector_from_payload(payload: object) -> list[float] | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, list) or not data:
        return None
    first = data[0]
    if not isinstance(first, dict):
        return None
    raw = first.get("embedding")
    if not isinstance(raw, list) or not raw:
        return None
    vector: list[float] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        vector.append(float(value))
    return vector


def embedder_from_env(environ: dict[str, str] | None = None) -> OpenAICompatibleEmbedder | None:
    """The configured backend, or ``None`` when embeddings are off."""
    settings = settings_from_env(environ)
    return None if settings is None else OpenAICompatibleEmbedder(settings)


def backend_status(environ: dict[str, str] | None = None) -> dict[str, object]:
    """Non-secret status for `inkstone knowledge`/docs. Never raises."""
    try:
        settings = settings_from_env(environ)
    except EmbeddingError as exc:
        return {"enabled": True, "configured": False, "error": str(exc)}
    if settings is None:
        return {"enabled": False, "configured": False, "mode": "keyword"}
    return {"enabled": True, "configured": True, "mode": "embedding", **settings.public_dict()}


__all__ = [
    "DEFAULT_TIMEOUT",
    "ENV_API_KEY",
    "ENV_BASE_URL",
    "ENV_EMBEDDINGS",
    "ENV_MODEL",
    "ENV_TIMEOUT",
    "EmbeddingError",
    "EmbeddingSettings",
    "OpenAICompatibleEmbedder",
    "backend_status",
    "embedder_from_env",
    "settings_from_env",
]
