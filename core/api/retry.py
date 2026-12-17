"""core.api.retry — shared retry / backoff / error-collection for image providers.

Both ``AgnesImageAPI`` and ``OpenAICompatProvider`` funnel their HTTP retry loop
through :func:`retryable_post` so that retry semantics, the backoff policy
(exponential, capped at 30s, with jitter), and error collection stay identical
across providers.

Previously the ~100-line retry block was copy-pasted into each provider with
*different* error-collection behavior; that duplication is gone now.
"""

import asyncio
import logging
import random

import requests

from core.api.provider_error import ProviderHTTPError, provider_detail

logger = logging.getLogger(__name__)

# Exponential backoff, capped at 30s, with full jitter.
# A 120s cap sounds patient but is counter-productive: the free tier often
# recovers within 20-30s, and if the service is truly down for 2+ minutes,
# waiting another 2 minutes per retry only burns time.  A 30s cap keeps the
# worst-case retry cycle under ~1.5 minutes instead of ~4 minutes per attempt.
BACKOFF_CAP_SECONDS = 30.0

# Image generation is a long-running task: the free upstream often needs
# 60-150s for the first call (queueing / load). A short read timeout just
# trips a pointless retry that re-queues a fresh generation, so we use a
# fixed, generous read timeout instead of growing it per attempt.
# Reduced from 300s to 180s — if the API hasn't responded in 3 minutes,
# the upstream is likely stuck; a fresh request is typically faster.
CONNECT_TIMEOUT_SECONDS = 30.0
READ_TIMEOUT_SECONDS = 180.0

# Transient statuses worth retrying (shared by both providers).
# 520–524 are Cloudflare gateway failures (origin empty/down/timeout) that
# Agnes free tier surfaces frequently; treat them like other 5xx.
RETRYABLE_STATUS = (429, 500, 502, 503, 504, 520, 521, 522, 523, 524)


def upstream_session() -> requests.Session:
    """A ``requests`` Session that ignores ``HTTP(S)_PROXY`` from the shell.

    ``trust_env`` is a *Session attribute*, not a request kwarg — passing it to
    ``requests.get``/``post`` raises ``TypeError``. Sessions are the only way to
    opt out of the ambient proxy, and a stale one turns every upstream attempt
    into ``ProxyError`` (see ``comic_out/1f61fb46a59a``, which retried for 18
    minutes against a dead local proxy).

    ``INKSTONE_HTTP_PROXY`` is still honoured when set explicitly: routing
    through a proxy is a deliberate choice, inheriting one from the shell is not.
    """
    from core.config import http_proxy

    session = requests.Session()
    # Keep the module's retry budget semantics: no implicit proxy discovery.
    session.trust_env = False
    proxy = http_proxy()
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    return session


def upstream_post(url: str, **kwargs) -> requests.Response:
    """POST through the hardened session.

    Thin seam so tests can substitute a fake transport without patching the
    real ``requests`` module, and so the session's proxy decision cannot be
    bypassed by a caller that reaches for ``requests.post`` directly.
    """
    return upstream_session().post(url, **kwargs)


def compute_backoff(attempt: int, base_delay: float, cap: float = BACKOFF_CAP_SECONDS) -> float:
    """Exponential backoff with a hard cap and full jitter.

    ``attempt`` is 0-based (the current retry index). The raw delay grows as
    ``base_delay * 2**attempt``, is clamped to ``cap`` (30s by default), then
    multiplied by a uniform random factor in ``[0.5, 1.0]`` so that many
    clients do not synchronize their retries into a collective spike.
    """
    raw = base_delay * (2**attempt)
    capped = min(raw, cap)
    return capped * random.uniform(0.5, 1.0)


def collect_provider_error(
    prompt: str,
    *,
    status_code: int | None,
    response: "requests.Response | None" = None,
    attempt: int = 0,
    exc: "Exception | None" = None,
    final: bool = False,
    model_type: str = "image",
) -> None:
    """Record a transient/terminal failure identically for every provider.

    ``model_type`` labels the failure in the error log (e.g. ``"image"`` vs
    ``"chat"``) so chat and image calls share one collection path without
    cross-contaminating their records.

    Synchronous: :func:`retryable_post` invokes this via ``asyncio.to_thread``
    so the disk write never blocks the event loop.
    """
    from core.api.error_collector import (
        collect_error,
        collect_error_from_exception,
    )

    if exc is not None:
        collect_error_from_exception(
            model_type,
            "generate_single_image" if model_type == "image" else "chat",
            exc,
            prompt=prompt,
            retry_count=attempt + 1,
        )
        return

    error_type = (
        "RateLimit429" if status_code == 429 else "HTTPError" if final else f"HTTP{status_code}"
    )
    collect_error(
        model_type,
        "generate_single_image",
        prompt=prompt,
        error_type=error_type,
        error_message=f"HTTP {status_code}"
        + (": max retries exceeded" if final else ": retryable error"),
        status_code=status_code,
        response_body=provider_detail(response) if response is not None else "",
        retry_count=attempt + 1,
    )


async def retryable_post(
    *,
    provider_tag: str,
    url: str,
    headers: dict,
    json_payload: dict,
    max_retries: int,
    retry_base_delay: float,
    size: str | None = None,
    bucket: str = "image",
    collect: "callable | None" = None,
) -> "requests.Response":
    """Retryable async ``POST`` to an image-generation endpoint.

    - Acquires the (size-aware) global rate limiter before each attempt.
    - Retries on transport errors (``ConnectionError`` / ``Timeout``) and on
      retryable HTTP statuses (429 / 5xx) with exponential + jitter backoff.
    - ``collect`` (sync callable) is invoked on every retryable failure via
      ``asyncio.to_thread`` so both providers record errors with identical
      semantics without blocking the event loop.
    - Raises the underlying error after exhaustion, or ``RuntimeError`` if no
      response was ever obtained.

    The ``requests`` call and the error-collection disk write are both pushed
    off the event loop via ``asyncio.to_thread``.
    """
    from core.api.rate_limiter import get_rate_limiter

    resp: requests.Response | None = None
    for attempt in range(max_retries):
        await asyncio.to_thread(get_rate_limiter(size, bucket=bucket).acquire)
        try:
            resp = await asyncio.to_thread(
                upstream_post,
                url,
                headers=headers,
                json=json_payload,
                timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
            )
        except (requests.ConnectionError, requests.Timeout) as e:
            if collect is not None:
                await asyncio.to_thread(
                    collect,
                    status_code=None,
                    response=None,
                    attempt=attempt,
                    exc=e,
                )
            if attempt < max_retries - 1:
                delay = compute_backoff(attempt, retry_base_delay)
                logger.info(
                    f"{provider_tag} {type(e).__name__}, "
                    f"retry {attempt + 1}/{max_retries} in {delay:.1f}s..."
                )
                await asyncio.sleep(delay)
                continue
            raise

        if resp.status_code in RETRYABLE_STATUS and attempt < max_retries - 1:
            if collect is not None:
                await asyncio.to_thread(
                    collect,
                    status_code=resp.status_code,
                    response=resp,
                    attempt=attempt,
                )
            delay = compute_backoff(attempt, retry_base_delay)
            logger.info(
                f"{provider_tag} HTTP {resp.status_code}, "
                f"retry {attempt + 1}/{max_retries} in {delay:.1f}s..."
            )
            await asyncio.sleep(delay)
            continue

        # Retryable status but no attempts left: give up with a clear error
        # (instead of leaking the raw 5xx/429 as if it were a terminal failure).
        if resp.status_code in RETRYABLE_STATUS:
            if collect is not None:
                await asyncio.to_thread(
                    collect,
                    status_code=resp.status_code,
                    response=resp,
                    attempt=attempt,
                    final=True,
                )
            raise RuntimeError(
                f"{provider_tag} max retries ({max_retries}) exceeded, "
                f"last status {resp.status_code}"
            )

        # Success or a hard (non-retryable) failure: surface it to the caller.
        try:
            resp.raise_for_status()
        except requests.HTTPError:
            error = ProviderHTTPError(resp, headers)
            if collect is not None:
                await asyncio.to_thread(
                    collect,
                    status_code=resp.status_code,
                    response=resp,
                    attempt=attempt,
                    exc=error,
                    final=True,
                )
            raise error from None
        return resp

    # Only reachable on an edge case (e.g. max_retries <= 1 with a retryable
    # status that fell through). Surface it clearly.
    last_status = resp.status_code if resp is not None else None
    raise RuntimeError(
        f"{provider_tag} max retries ({max_retries}) exceeded"
        + (f", last status {last_status}" if last_status is not None else " with no response")
    )
