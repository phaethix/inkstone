"""Bounded provider diagnostics shared by chat, image generation and the run log."""

from __future__ import annotations

import re

import requests

_CREDENTIAL = re.compile(
    r"""(?ix)
    (?:proxy-)?authorization\b | (?:x-)?api[-_ ]?key\b | \bbearer\s+
    | \b(?:access[_-]?token|token|secret|password|cookie|signature)\s*["']?\s*[:=]
    | \bsk-[\w-]+ | https?://
    """
)


def _clean(text: str, headers) -> str:
    # Discard the suffix, including any quoted/multiline credentials or signed URL.
    text = " ".join(text.split())
    match = _CREDENTIAL.search(text)
    if match:
        text = text[: match.start()].rstrip(" ,;:'\"{") + " [redacted]"
    for name, value in headers.items():
        if _CREDENTIAL.search(f"{name}:") and isinstance(value, str) and value.strip():
            secret = value.split()[-1]
            text = text.replace(secret, "[redacted]")
    return text.strip()


def provider_detail(response, headers=None) -> str:
    """Allow only scalar error fields, never the request, headers or raw JSON."""
    if headers is None:
        headers = getattr(getattr(response, "request", None), "headers", None) or {}
    try:
        body = response.json()
    except (AttributeError, ValueError):
        body = response.text or ""
    if isinstance(body, dict):
        body = body.get("error", body)
    if isinstance(body, dict):
        parts = []
        for key in ("message", "code", "type"):
            value = body.get(key)
            if isinstance(value, (str, int)) and value:
                detail = _clean(str(value), headers)
                parts.append(detail[:220] if key == "message" else f"{key}={detail[:60]}")
        return "; ".join(parts)
    return _clean(body, headers)[:240] if isinstance(body, str) else ""


def _terminal(status: int, detail: str) -> bool:
    if status in (401, 402, 403):
        return True
    if status not in (400, 404):
        return False
    # Match structured error codes as well as the corresponding provider prose.
    text = re.sub(r"[_-]+", " ", detail.casefold())
    if re.search(
        r"\b(?:quota|insufficient (?:credits?|funds|balance)|billing|payment required|"
        r"model (?:access denied|not found|unavailable)|invalid model|unknown model)\b",
        text,
    ):
        return True
    # A provider can mention its model in an otherwise panel-local rejection.
    if re.search(r"\b(?:prompt|policy|content|image size|resolution|aspect ratio|format)\b", text):
        return False
    resource = r"\b(?:account|group|queue|model|deployment|subscription|organization)\b"
    denied = (
        r"\b(?:not (?:assigned|available|authorized|allowed|enabled|found|supported)|"
        r"does not exist|denied|forbidden|disabled|unavailable|unauthorized|suspended|"
        r"no access|not have access|cannot access|not permitted|no permission|"
        r"not entitled|not accessible|unassigned|not configured|not enabled)\b"
    )
    return bool(re.search(resource, text) and re.search(denied, text))


class ProviderHTTPError(requests.HTTPError):
    """Keep requests' response for existing policy checks but never print its URL."""

    def __init__(self, response, headers=None):
        self.status_code = response.status_code
        self.detail = provider_detail(response, headers)
        self.terminal = _terminal(self.status_code, self.detail)
        message = f"HTTP {self.status_code}"
        if self.detail:
            message += f": {self.detail}"
        super().__init__(message, response=response)
