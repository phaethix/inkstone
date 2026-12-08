"""Optional embedding backends for scene knowledge.

Keyword retrieval is the default and needs no network. This module makes the
existing ``KnowledgeStore.search(embed=...)`` hook usable by the CLI and the
director through explicit, operator-configured backends:

- ``http``: an OpenAI-compatible ``POST /embeddings`` endpoint.
- ``local``: a deterministic offline hashing embedder for tests and no-network
  practice. It is not a trained semantic model; it is a local lexical vector
  baseline and is labelled that way everywhere.

Nothing runs unless the environment says so:

    INKSTONE_KNOWLEDGE_EMBEDDINGS=local     # offline deterministic backend
    INKSTONE_EMBEDDINGS_BACKEND=local        # equivalent explicit selector

    INKSTONE_KNOWLEDGE_EMBEDDINGS=1         # HTTP backend
    INKSTONE_EMBEDDINGS_BASE_URL=https://host/v1
    INKSTONE_EMBEDDINGS_MODEL=text-embedding-...
    INKSTONE_EMBEDDINGS_API_KEY=...         # optional for a local server

No default endpoint, model or key is invented. A missing key is allowed for a
local server; a missing base URL/model on the HTTP backend is a configuration
error, not a silent keyword fallback. The caller decides how to report a failed
request.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import requests

ENV_EMBEDDINGS = "INKSTONE_KNOWLEDGE_EMBEDDINGS"
ENV_BACKEND = "INKSTONE_EMBEDDINGS_BACKEND"
ENV_BASE_URL = "INKSTONE_EMBEDDINGS_BASE_URL"
ENV_MODEL = "INKSTONE_EMBEDDINGS_MODEL"
ENV_API_KEY = "INKSTONE_EMBEDDINGS_API_KEY"
ENV_TIMEOUT = "INKSTONE_EMBEDDINGS_TIMEOUT"
DEFAULT_TIMEOUT = 20.0
LOCAL_DIMENSIONS = 256

Backend = Literal["http", "local"]
LOCAL_BACKENDS = frozenset({"local", "offline", "hash", "deterministic"})
HTTP_BACKENDS = frozenset({"1", "true", "yes", "on", "http", "remote", "openai"})


class EmbeddingError(RuntimeError):
    """The optional embedding backend is misconfigured or returned no vector."""


@dataclass(frozen=True)
class EmbeddingSettings:
    """Resolved optional backend settings. Secrets stay out of reprs/logs."""

    backend: Backend = "http"
    base_url: str = ""
    model: str = ""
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
        if self.backend == "local":
            return {"backend": "local", "model": self.model or "local-hash"}
        return {
            "backend": "http",
            "base_url": self.base_url,
            "model": self.model,
            "timeout": self.timeout,
        }


def _enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _backend_from_env(env: dict[str, str]) -> Backend | None:
    explicit = (env.get(ENV_BACKEND) or "").strip().lower()
    flag = (env.get(ENV_EMBEDDINGS) or "").strip().lower()
    selected = explicit or flag
    if not selected or selected in {"0", "false", "no", "off"}:
        return None
    if selected in LOCAL_BACKENDS:
        return "local"
    if selected in HTTP_BACKENDS:
        return "http"
    raise EmbeddingError(
        f"unknown embedding backend {selected!r}; use local or http "
        f"({ENV_EMBEDDINGS} or {ENV_BACKEND})"
    )


def settings_from_env(environ: dict[str, str] | None = None) -> EmbeddingSettings | None:
    """Return settings only when explicitly enabled; raise on an incomplete config."""
    env = os.environ if environ is None else environ
    backend = _backend_from_env(env)
    if backend is None:
        return None
    if backend == "local":
        model = (env.get(ENV_MODEL) or "").strip() or "local-hash"
        return EmbeddingSettings(backend="local", model=model)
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
        backend="http",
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


_LOCAL_TOKEN = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


class LocalHashEmbedder:
    """Deterministic offline lexical vector. No model, no network, no training.

    Tokens (Latin words and individual CJK characters) are hashed into a fixed
    number of buckets and L2-normalised. This is a cheap lexical baseline for
    offline practice and CI, not a semantic embedding model; the docs and status
    label it ``local-hash``.
    """

    model = "local-hash"

    def __init__(self, dimensions: int = LOCAL_DIMENSIONS) -> None:
        if dimensions < 8:
            raise EmbeddingError("local embedding dimensions must be >= 8")
        self.dimensions = dimensions

    def __call__(self, text: str) -> Sequence[float]:
        vector = [0.0] * self.dimensions
        for token in _LOCAL_TOKEN.findall((text or "").lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            vector[index] += 1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm <= 0:
            return vector
        return [value / norm for value in vector]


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


def embedder_from_env(
    environ: dict[str, str] | None = None,
) -> OpenAICompatibleEmbedder | LocalHashEmbedder | None:
    """The configured backend, or ``None`` when embeddings are off."""
    settings = settings_from_env(environ)
    if settings is None:
        return None
    if settings.backend == "local":
        return LocalHashEmbedder()
    return OpenAICompatibleEmbedder(settings)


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
    "ENV_BACKEND",
    "ENV_BASE_URL",
    "ENV_EMBEDDINGS",
    "ENV_MODEL",
    "ENV_TIMEOUT",
    "LOCAL_DIMENSIONS",
    "EmbeddingError",
    "EmbeddingSettings",
    "LocalHashEmbedder",
    "OpenAICompatibleEmbedder",
    "backend_status",
    "embedder_from_env",
    "settings_from_env",
]
