"""core.api.chat_provider — Chat Provider abstraction for structured extraction.

Wraps the Agnes chat/function-calling endpoint so that M2's screenwriter,
storyboard, and consistency-prompt builders can pull structured JSON out of the
model through a single interface. Like the image layer, the free Agnes API is
the zero-config default, with any OpenAI-compatible chat endpoint as a fallback
to hedge the single-provider risk.

- ``ChatProvider``: abstract base class defining the ``chat_function_call`` contract.
- ``chat_tool_call``: optional companion that also reports which function the
  model selected; providers that cannot see the name keep the single forced
  ``decide`` contract.
- ``AgnesChatAPI``: default implementation (``agnes-3.0-flash``).
- ``OpenAICompatChatProvider``: fallback for OpenAI/compat chat endpoints.
- ``get_chat_provider``: factory that picks a provider from config / args.

Reliability (retry, exponential backoff + jitter, error collection) is shared
with the image layer via :mod:`core.api.retry` so their semantics never drift.
Chat and image traffic use **separate** rate-limiter buckets
(``bucket="chat"`` vs ``bucket="image"``) so neither starves the other, while
the error log still distinguishes them via the ``model_type`` tag
(``"chat"`` vs ``"image"``) in ``logs/``.
"""

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import NamedTuple

from requests import Response

from core.api.provider_error import provider_detail
from core.api.retry import collect_provider_error, retryable_post
from core.config import agnes_base_url
from core.schemas import decode_tool_arguments

logger = logging.getLogger(__name__)


class ToolCall(NamedTuple):
    """One function call: the selected name plus its parsed arguments.

    A named two-tuple so callers may use ``call.name`` / ``call.arguments`` or
    unpack ``name, arguments = call``.
    """

    name: str
    arguments: dict


class ToolNameUnavailable(RuntimeError):
    """The backend cannot report which tool the model selected.

    The director loop treats this as a capability signal and falls back to the
    legacy forced ``decide`` call; it is not a provider failure.
    """


class ToolArgumentsError(RuntimeError):
    """The selected tool's ``arguments`` blob could not be decoded.

    Kept distinct from transport errors so a malformed argument payload is an
    observation the director can recover from, not a run-level failure.
    """

    def __init__(self, message: str, *, tool: str = "") -> None:
        super().__init__(message)
        self.tool = tool


class ToolCallMissing(RuntimeError):
    """The reply carried no usable structured tool call.

    The message may be prose or an incomplete fragment (for example a
    ``<parameter=...>`` block with no function name). It is not a transport
    error: the loop may retry the decision and then pause on the checkpoint.
    """

    def __init__(self, message: str, *, content: str = "", tool: str = "") -> None:
        super().__init__(message)
        self.content = content
        self.tool = tool


_TOOL_CALL_BLOCK_RE = re.compile(r"(?is)<tool_call\b[^>]*>(.*?)</tool_call>")
_XML_FUNCTION_RE = re.compile(
    r"(?is)<function\s*(?:=\s*|name\s*=\s*[\"']?)([A-Za-z_][\w.-]*)[\"']?\s*/?>"
    r"(.*?)(?=</function>|</tool_call>|$)"
)
_XML_PARAMETER_RE = re.compile(
    r"(?is)<parameter\s*(?:=\s*|name\s*=\s*[\"']?)([A-Za-z_][\w.-]*)[\"']?\s*>"
    r"(.*?)</parameter>"
)
_PLAIN_FUNCTION_RE = re.compile(r"(?is)\bfunction\s*=\s*([A-Za-z_][\w.-]*)")


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                value = item.get("text")
                if isinstance(value, str):
                    parts.append(value)
        return "\n".join(parts)
    return ""


def _allowed_tool_names(tools: object) -> set[str]:
    names: set[str] = set()
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function") or {}
        if isinstance(function, dict):
            name = str(function.get("name") or "").strip()
            if name:
                names.add(name)
    try:
        # The agent's production registry is the source of truth for a call
        # recovered from prose; a fragment with no name is never guessed.
        from core.agent.toolset import PRODUCTION_ACTIONS, REPORT_DONE_TOOL_NAME

        names.update(PRODUCTION_ACTIONS)
        names.add(REPORT_DONE_TOOL_NAME)
    except Exception:  # pragma: no cover — a non-agent caller may not import it
        pass
    return names


def _normalized_tool_name(name: str, allowed: set[str]) -> str:
    tool = (name or "").strip()
    if tool.startswith("function="):
        tool = tool.split("=", 1)[1].strip()
    return tool if tool in allowed else ""


def _decode_parameter_value(raw: str) -> object:
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _xml_call(block: str, allowed: set[str]) -> ToolCall | None:
    match = _XML_FUNCTION_RE.search(block)
    if match is None:
        return None
    name = _normalized_tool_name(match.group(1), allowed)
    if not name:
        return None
    body = match.group(2) or ""
    parameters = _XML_PARAMETER_RE.findall(body)
    if parameters:
        arguments = {
            key.strip(): _decode_parameter_value(value) for key, value in parameters if key.strip()
        }
        return ToolCall(name=name, arguments=arguments)
    body = body.strip()
    if not body or body in {"/", ">"}:
        return ToolCall(name=name, arguments={})
    try:
        decoded = decode_tool_arguments(body)
    except RuntimeError:
        return None
    if isinstance(decoded, dict):
        return ToolCall(name=name, arguments=decoded)
    return None


def _json_call(value: object, allowed: set[str], *, top_level: bool = True) -> ToolCall | None:
    if isinstance(value, list):
        calls = [call for item in value if (call := _json_call(item, allowed, top_level=False))]
        return calls[0] if len(calls) == 1 else None
    if not isinstance(value, dict):
        return None
    if top_level and "tool" in value:
        from core.agent.toolset import PRODUCTION_ACTIONS

        name, arguments = value["tool"], value.get("arguments")
        if name not in PRODUCTION_ACTIONS or not isinstance(arguments, dict):
            return None
        if any(key in value for key in ("name", "function", "tool_calls", "function_call", "call")):
            return None
        return ToolCall(name=name, arguments=arguments)
    for key in ("tool_calls", "function_call", "call"):
        nested = value.get(key)
        if nested is not None:
            call = _json_call(nested, allowed, top_level=False)
            if call is not None:
                return call
    function = value.get("function")
    if isinstance(function, dict):
        name = str(function.get("name") or "")
        arguments = function.get("arguments", {})
    else:
        name = str(value.get("name") or "")
        arguments = value.get("arguments", {})
    tool = _normalized_tool_name(name, allowed)
    if not tool:
        return None
    if isinstance(arguments, str):
        try:
            arguments = decode_tool_arguments(arguments)
        except RuntimeError:
            return None
    if not isinstance(arguments, dict):
        return None
    return ToolCall(name=tool, arguments=arguments)


def recover_tool_call_from_content(content: object, tools: object = None) -> ToolCall | None:
    """Recover exactly one complete call, or return None.

    Prose and incomplete fragments are not calls. Only an explicit function
    block, a ``function=NAME`` form with a known name, or a JSON call object is
    considered.
    """
    allowed = _allowed_tool_names(tools)
    if not allowed:
        return None
    if isinstance(content, dict):
        return _json_call(content, allowed)
    text = _content_text(content).strip()
    if not text:
        return None
    candidates: list[ToolCall] = []

    blocks = _TOOL_CALL_BLOCK_RE.findall(text)
    for block in blocks:
        call = _xml_call(block, allowed)
        if call is not None:
            candidates.append(call)
    if not blocks and ("<function" in text or "<parameter" in text):
        call = _xml_call(text, allowed)
        if call is not None:
            candidates.append(call)

    # A plain "function=name" form is accepted only when the name is known.
    if not candidates:
        plain = _PLAIN_FUNCTION_RE.search(text)
        if plain is not None:
            name = _normalized_tool_name(plain.group(1), allowed)
            if name:
                tail = text[plain.end() :].strip()
                if tail.startswith("(") and tail.endswith(")"):
                    tail = tail[1:-1].strip()
                if not tail:
                    candidates.append(ToolCall(name=name, arguments={}))
                else:
                    try:
                        decoded = decode_tool_arguments(tail)
                    except RuntimeError:
                        decoded = None
                    if isinstance(decoded, dict):
                        candidates.append(ToolCall(name=name, arguments=decoded))

    if not candidates:
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.S).strip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                decoded = json.loads(stripped)
            except (TypeError, ValueError):
                decoded = None
            call = _json_call(decoded, allowed)
            if call is not None:
                candidates.append(call)
    return candidates[0] if len(candidates) == 1 else None


def supports_tool_selection(provider: object) -> bool:
    """Whether ``provider`` can tell the loop which of several tools was called.

    A provider may declare ``reports_tool_name`` explicitly. If it does not, a
    provider that overrides ``chat_tool_call`` is assumed capable; a provider
    that only implements ``chat_function_call`` is not. Wrappers forward the
    answer for their inner provider (see ``core.agent.budget.CountingChat``).
    """
    declared = getattr(provider, "reports_tool_name", None)
    if isinstance(declared, bool):
        return declared
    method = getattr(type(provider), "chat_tool_call", None)
    return method is not None and method is not ChatProvider.chat_tool_call


def _tools_with_choice(tools: list[dict], tool_choice: dict) -> list[dict]:
    """The offered tools plus the forced function name, for content recovery."""
    merged = list(tools or [])
    function = tool_choice.get("function", {}) if isinstance(tool_choice, dict) else {}
    name = str(function.get("name") or "").strip()
    if name and not any(
        str((tool.get("function") or {}).get("name") or "").strip() == name
        for tool in merged
        if isinstance(tool, dict)
    ):
        merged.append({"type": "function", "function": {"name": name}})
    return merged


def _tool_choice_for(tools: list[dict]) -> dict | str:
    """Force the only offered tool; otherwise let the model pick one."""
    if len(tools) == 1 and isinstance(tools[0], dict):
        name = str(tools[0].get("function", {}).get("name") or "")
        if name:
            return {"type": "function", "function": {"name": name}}
    return "auto"


class ChatProvider(ABC):
    """Chat Provider abstraction (the core abstraction of this module).

    All structured extraction (character / setting assets, storyboards) goes
    through ``chat_function_call``: callers pass a tool schema and force the
    model to emit its arguments via ``tool_choice``; they get back a parsed
    dict and never see raw chat plumbing.
    """

    # Subclasses declare the model identifier for config display.
    model: str = ""
    # ``None`` means "not declared": callers then check whether the subclass
    # overrides ``chat_tool_call``. A provider that parses the selected function
    # name sets this True; one that only returns arguments may set it False.
    reports_tool_name: bool | None = None

    @abstractmethod
    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        """Force a single function call and return its parsed arguments.

        Args:
            messages: Chat messages (system / user / assistant).
            tools: OpenAI-style tool schemas; the model must call one of them.
            tool_choice: Forced ``tool_choice`` (e.g.
                ``{"type": "function", "function": {"name": "extract"}}``).
            model: Override the provider's default model for this call.
            max_retries / retry_base_delay: Retry count and backoff base for
                transient errors (chat is fast, so the base is small).
        Returns:
            The tool's ``arguments`` parsed from JSON into a dict.
        """
        ...

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
        tool_choice: dict | str | None = None,
    ) -> ToolCall:
        """Return the selected function name and its parsed arguments.

        The base implementation only supports a single forced tool: it calls
        ``chat_function_call`` and takes the name from the one schema it was
        given. A provider that parses the name from a multi-tool response
        overrides this and sets ``reports_tool_name = True``. Providers that
        cannot do either keep the legacy single-``decide`` path.
        ``tool_choice`` is accepted so a retry can require a tool call.
        """
        if len(tools) != 1:
            raise ToolNameUnavailable(
                "this chat provider cannot report which of several tools was selected"
            )
        function = tools[0].get("function", {}) if isinstance(tools[0], dict) else {}
        name = str(function.get("name") or "")
        if not name:
            raise ToolNameUnavailable("the tool schema has no function name")
        arguments = await self.chat_function_call(
            messages,
            tools,
            {"type": "function", "function": {"name": name}},
            model=model,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
        )
        return ToolCall(name=name, arguments=arguments)


class AgnesChatAPI(ChatProvider):
    """Agnes chat API wrapper (forced function calling -> structured JSON)."""

    reports_tool_name = True

    def __init__(self, api_key: str, model: str = "agnes-3.0-flash"):
        self.api_key = api_key
        self.model = model
        self.base_url = agnes_base_url()
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
        }
        fn_name = (
            tool_choice.get("function", {}).get("name", "?")
            if tool_choice.get("type") == "function"
            else "?"
        )
        logger.info(f"[AgnesChat] function call -> {fn_name}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            # Same collection semantics as the image layer, tagged "chat".
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[AgnesChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return self._parse_tool_args(resp, tools=_tools_with_choice(tools, tool_choice))

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
        tool_choice: dict | str | None = None,
    ) -> ToolCall:
        """Let the model choose one of ``tools`` and report which it called."""
        choice = tool_choice if tool_choice is not None else _tool_choice_for(tools)
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": choice,
        }
        selected = choice if isinstance(choice, str) else choice["function"]["name"]
        logger.info(f"[AgnesChat] tool call -> {selected}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[AgnesChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return self._parse_tool_call(resp, tools=tools)

    @staticmethod
    def _parse_tool_call(resp: Response, tools: object = None) -> ToolCall:
        """Parse both the selected function name and its arguments."""
        result = resp.json()

        if "error" in result:
            raise RuntimeError(f"Agnes chat error: {provider_detail(resp)}")

        choices = result.get("choices", [])
        if not choices:
            raise RuntimeError("Agnes chat: no choices returned")
        msg = choices[0].get("message", {})
        calls = msg.get("tool_calls") or []
        if not calls:
            content = msg.get("content")
            recovered = recover_tool_call_from_content(content, tools)
            if recovered is not None:
                return recovered
            raise ToolCallMissing(
                f"Agnes chat: no usable tool call in response: {json.dumps(msg)[:300]}",
                content=_content_text(content),
            )
        function = calls[0].get("function") or {}
        name = str(function.get("name") or "")
        if not name:
            raise RuntimeError("Agnes chat: tool call has no function name")
        args_raw = function.get("arguments")
        try:
            arguments = decode_tool_arguments(args_raw)
        except RuntimeError as e:
            raise ToolArgumentsError(str(e).replace("chat:", "Agnes chat:", 1), tool=name) from e
        return ToolCall(name=name, arguments=arguments)

    @staticmethod
    def _parse_tool_args(resp: Response, tools: object = None) -> dict:
        result = resp.json()

        if "error" in result:
            raise RuntimeError(f"Agnes chat error: {provider_detail(resp)}")

        choices = result.get("choices", [])
        if not choices:
            raise RuntimeError("Agnes chat: no choices returned")
        msg = choices[0].get("message", {})
        calls = msg.get("tool_calls") or []
        if not calls:
            content = msg.get("content")
            recovered = recover_tool_call_from_content(content, tools)
            if recovered is not None:
                return recovered.arguments
            raise ToolCallMissing(
                f"Agnes chat: no tool call in response: {json.dumps(msg)[:300]}",
                content=_content_text(content),
            )
        args_raw = calls[0]["function"]["arguments"]
        try:
            return decode_tool_arguments(args_raw)
        except RuntimeError as e:
            # Preserve the legacy exception type and message; only the new
            # ``chat_tool_call`` path distinguishes undecodable arguments.
            raise RuntimeError(str(e).replace("chat:", "Agnes chat:", 1)) from e


class OpenAICompatChatProvider(ChatProvider):
    """OpenAI-compatible chat endpoint fallback (hedges Agnes single-provider risk).

    Targets any service exposing ``POST {base_url}/chat/completions`` that speaks
    the OpenAI tool-calling protocol (``tools`` + ``tool_choice``). Agnes and
    most compat gateways share this shape, which is exactly why the abstraction
    exists.
    """

    reports_tool_name = True

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    async def chat_function_call(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: dict,
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
    ) -> dict:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
        }
        fn_name = (
            tool_choice.get("function", {}).get("name", "?")
            if tool_choice.get("type") == "function"
            else "?"
        )
        logger.info(f"[OpenAICompatChat] function call -> {fn_name}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[OpenAICompatChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return AgnesChatAPI._parse_tool_args(resp, tools=_tools_with_choice(tools, tool_choice))

    async def chat_tool_call(
        self,
        messages: list[dict],
        tools: list[dict],
        *,
        model: str | None = None,
        max_retries: int = 3,
        retry_base_delay: float = 4.0,
        tool_choice: dict | str | None = None,
    ) -> ToolCall:
        """Let the model choose one of ``tools`` and report which it called."""
        choice = tool_choice if tool_choice is not None else _tool_choice_for(tools)
        payload = {
            "model": model or self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": choice,
        }
        selected = choice if isinstance(choice, str) else choice["function"]["name"]
        logger.info(f"[OpenAICompatChat] tool call -> {selected}")

        def _collect(*, status_code, response, attempt, exc=None, final=False):
            collect_provider_error(
                "",
                status_code=status_code,
                response=response,
                attempt=attempt,
                exc=exc,
                final=final,
                model_type="chat",
            )

        resp = await retryable_post(
            provider_tag="[OpenAICompatChat]",
            url=f"{self.base_url}/chat/completions",
            headers=self.headers,
            json_payload=payload,
            max_retries=max_retries,
            retry_base_delay=retry_base_delay,
            size=None,
            bucket="chat",
            collect=_collect,
        )
        return AgnesChatAPI._parse_tool_call(resp, tools=tools)


def get_chat_provider(
    provider: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    **_,
) -> ChatProvider:
    """Factory: return a chat Provider based on configuration.

    Precedence: explicit args > environment variables > default (agnes).
    Configuration is read centrally from :class:`core.config.ChatConfig`.

    Env (ordinary users only need ``AGNES_API_KEY``)::

        AGNES_API_KEY=sk-xxx
        PROVIDER=agnes                      # agnes | openai_compat
        AGNES_CHAT_MODEL=agnes-3.0-flash
        OPENAI_COMPAT_CHAT_BASE_URL=https://...
        OPENAI_COMPAT_CHAT_API_KEY=...
        OPENAI_COMPAT_CHAT_MODEL=...

    Default path: when ``PROVIDER`` is unset or empty => ``agnes``, using only
    ``AGNES_API_KEY`` — realizing the "fill one line and it just works" goal.
    """
    from core.config import ChatConfig

    cfg = ChatConfig()
    provider = (provider or cfg.provider or "agnes").lower()

    if provider == "agnes":
        key = api_key or cfg.agnes_api_key
        if not key:
            raise RuntimeError(
                "PROVIDER=agnes but no AGNES_API_KEY found (environment or repo-root .env)"
            )
        return AgnesChatAPI(api_key=key, model=model or cfg.agnes_chat_model)

    if provider in ("openai_compat", "openai-compatible", "openai", "gemini"):
        base_url = base_url or cfg.openai_compat_chat_base_url
        key = api_key or cfg.openai_compat_chat_api_key
        if not base_url or not key:
            raise RuntimeError(
                "PROVIDER=openai_compat requires OPENAI_COMPAT_CHAT_BASE_URL "
                "and OPENAI_COMPAT_CHAT_API_KEY"
            )
        return OpenAICompatChatProvider(
            api_key=key,
            base_url=base_url,
            model=model or cfg.openai_compat_chat_model or "gpt-4o-mini",
        )

    raise ValueError(f"Unknown PROVIDER={provider!r} (supported: agnes | openai_compat)")
